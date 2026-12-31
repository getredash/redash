"""Global search: finds queries, dashboards and alerts in the search_documents table.

See redash.models.search for how the table is kept up to date.
"""

import re
from collections import namedtuple

from sqlalchemy import and_, func, literal, or_, select, tuple_
from sqlalchemy import text as sql_text

from redash.models import (
    Alert,
    ApiKey,
    Dashboard,
    DataSource,
    DataSourceGroup,
    Query,
    SearchDocument,
    User,
    Visualization,
    Widget,
    db,
)
from redash.models.search import (
    ALERT,
    DASHBOARD,
    MAX_INDEXED_LENGTH,
    PUNCTUATION,
    QUERY,
    SEARCH_CONFIG,
    has_title_index,
    has_trigram_extension,
    text_boxes,
)

# The same permissions as the list pages need.
PERMISSIONS = {
    QUERY: "view_query",
    DASHBOARD: "list_dashboards",
    ALERT: "list_alerts",
}

MAX_TERMS = 20
# Postgres refuses to search for words that are much longer.
MAX_WORD_LENGTH = 255

# How similar a word in the title has to be, from 0 to 1. The default of Postgres, 0.6, misses most typos.
TYPO_SIMILARITY = 0.4

SNIPPET_LENGTH = 200
SNIPPET_LENGTH_BEFORE_MATCH = 60

# Control characters too, as Postgres doesn't accept all of them.
_SEPARATORS = str.maketrans({char: " " for char in PUNCTUATION + "".join(map(chr, range(32))) + "\x7f"})

_TOKEN = re.compile(r'(-?)(?:"([^"]*)"|(\S+))')


class Term(namedtuple("Term", ["words", "is_exact", "is_excluded"])):
    """Words that have to be next to each other. Unless it's exact, the last one can be the start of a word."""

    def to_tsquery(self):
        # There's no quote or backslash to escape, as these are punctuation.
        words = " <-> ".join(f"'{word}'" for word in self.words)
        return "{}({}{})".format("!" if self.is_excluded else "", words, "" if self.is_exact else ":*")

    def to_regex(self):
        # Only letters and digits are part of a word here, unlike \w.
        words = r"[\W_]+".join(re.escape(word) for word in self.words)
        return r"(?<![^\W_])" + words + (r"(?![^\W_])" if self.is_exact else "")


def parse(text):
    """Parse what the user searched for into alternatives, each being a list of terms that all have to match.

    Supports "quoted text", -excluded and `or`, like the search in the list of queries.
    """
    alternatives = [[]]
    for minus, quoted, unquoted in _TOKEN.findall(text)[:MAX_TERMS]:
        if unquoted.lower() == "or" and not minus:
            alternatives.append([])
            continue
        words = [word[:MAX_WORD_LENGTH] for word in (quoted or unquoted).translate(_SEPARATORS).split()]
        if words:
            alternatives[-1].append(Term(words, is_exact=bool(quoted), is_excluded=bool(minus)))

    # Without anything to look for, it would find everything that doesn't have the excluded terms.
    return [terms for terms in alternatives if not all(term.is_excluded for term in terms)]


def _in_groups(data_source_id, user):
    return (
        select(DataSourceGroup.id)
        .where(DataSourceGroup.data_source_id == data_source_id, DataSourceGroup.group_id.in_(user.group_ids or []))
        .exists()
    )


def _visible_queries(user):
    if user.is_api_user():
        # An API key gives access to one query, or to the ones on a shared dashboard, and not to
        # everything in their data sources.
        on_shared_dashboard = (
            select(ApiKey.id)
            .join(Widget, Widget.dashboard_id == ApiKey.object_id)
            .join(Visualization, Visualization.id == Widget.visualization_id)
            .where(
                ApiKey.object_type == Dashboard.__tablename__,
                ApiKey.api_key == user.id,
                ApiKey.active.is_(True),
                Visualization.query_id == Query.id,
            )
            .exists()
        )
        return and_(Query.is_draft.is_(False), or_(Query.api_key == user.id, on_shared_dashboard))

    return and_(
        or_(Query.is_draft.is_(False), Query.user_id == user.id),
        _in_groups(Query.data_source_id, user),
    )


def _visible_dashboards(user):
    has_visible_widget = (
        select(Widget.id)
        .join(Visualization, Visualization.id == Widget.visualization_id)
        .join(Query, Query.id == Visualization.query_id)
        .where(Widget.dashboard_id == Dashboard.id, _in_groups(Query.data_source_id, user))
        .exists()
    )
    return or_(Dashboard.user_id == user.id, and_(Dashboard.is_draft.is_(False), has_visible_widget))


def _visible_documents(object_type, org, user, *entities):
    """Selects from the documents of the items that this user can open.

    Always checks the items themselves, as search_documents doesn't know who can access what.
    """
    statement = select(*entities).where(SearchDocument.object_type == object_type, SearchDocument.org_id == org.id)

    if object_type == QUERY:
        return statement.join(Query, Query.id == SearchDocument.object_id).where(
            Query.org_id == org.id, Query.is_archived.is_(False), _visible_queries(user)
        )
    elif object_type == DASHBOARD:
        return statement.join(Dashboard, Dashboard.id == SearchDocument.object_id).where(
            Dashboard.org_id == org.id, Dashboard.is_archived.is_(False), _visible_dashboards(user)
        )
    elif object_type == ALERT:
        return (
            statement.join(Alert, Alert.id == SearchDocument.object_id)
            .join(Query, Query.id == Alert.query_id)
            .where(Query.org_id == org.id, _in_groups(Query.data_source_id, user))
        )
    raise ValueError(f"Unknown type: {object_type}")


def _find(object_types, org, user, condition, rank, limit):
    """The (type, id) of the best matches, best first."""
    matches = []
    # One type at a time, as Postgres is much slower at checking access to all types together.
    for object_type in object_types:
        statement = (
            _visible_documents(
                object_type,
                org,
                user,
                SearchDocument.object_type,
                SearchDocument.object_id,
                SearchDocument.updated_at,
                rank.label("rank"),
            )
            .where(condition)
            .order_by(rank.desc(), SearchDocument.updated_at.desc(), SearchDocument.object_id.desc())
            .limit(limit)
        )
        matches.extend(db.session.execute(statement))

    matches.sort(key=lambda match: (match.rank, match.updated_at), reverse=True)
    return [(match.object_type, match.object_id) for match in matches[:limit]]


def _find_words(alternatives, object_types, org, user, limit):
    text = " | ".join("({})".format(" & ".join(term.to_tsquery() for term in terms)) for terms in alternatives)
    query = func.to_tsquery(SEARCH_CONFIG, text)
    condition = SearchDocument.search_vector.op("@@")(query)
    return _find(object_types, org, user, condition, func.ts_rank(SearchDocument.search_vector, query), limit)


def _can_use_trigrams():
    connection = db.session.connection()
    return has_trigram_extension(connection) and has_title_index(connection)


def _get_plain_words(alternatives):
    """The words to look for inside of other words, or None if the search asks for something more specific."""
    if len(alternatives) > 1 or any(term.is_exact or term.is_excluded for term in alternatives[0]):
        return None
    words = [word for term in alternatives[0] for word in term.words]
    # One or two letters are a part of almost anything, but can be a whole word in Chinese or Japanese.
    if all(len(word) < 3 and word.isascii() for word in words):
        return None
    return words


def _find_parts_of_words(words, object_types, org, user, limit, exclude):
    title = SearchDocument.title
    condition = and_(*[title.ilike(f"%{word}%") for word in words])
    if exclude:
        condition = and_(condition, tuple_(SearchDocument.object_type, SearchDocument.object_id).not_in(exclude))
    return _find(object_types, org, user, condition, func.word_similarity(" ".join(words), title), limit)


def _find_typos(words, object_types, org, user, limit):
    title = SearchDocument.title
    # Only until the end of the transaction.
    db.session.execute(sql_text(f"SET LOCAL pg_trgm.word_similarity_threshold = {TYPO_SIMILARITY}"))
    condition = and_(
        *[
            # Three letters or less aren't enough to tell a typo from another word.
            or_(title.ilike(f"%{word}%"), literal(word).op("<%")(title)) if len(word) > 3 else title.ilike(f"%{word}%")
            for word in words
        ]
    )
    return _find(object_types, org, user, condition, func.word_similarity(" ".join(words), title), limit)


def _make_snippet(texts, alternatives):
    """The part of the first text that matches, or None if it's only the name or tags that do."""
    terms = [term.to_regex() for terms in alternatives for term in terms if not term.is_excluded]
    pattern = re.compile("|".join(terms), re.IGNORECASE)
    for text in texts:
        text = (text or "")[:MAX_INDEXED_LENGTH]
        match = pattern.search(text)
        if match:
            start = max(0, match.start() - SNIPPET_LENGTH_BEFORE_MATCH)
            end = start + SNIPPET_LENGTH
            snippet = " ".join(text[start:end].split())
            return ("…" if start > 0 else "") + snippet + ("…" if end < len(text) else "")
    return None


def _load(object_type, ids):
    """What to show for each result."""
    if object_type == QUERY:
        model = Query
        columns = [Query.tags, Query.is_draft, Query.description.label("text"), Query.query_text.label("sql")]
    elif object_type == DASHBOARD:
        model = Dashboard
        columns = [Dashboard.tags, Dashboard.is_draft, text_boxes().label("text"), literal(None).label("sql")]
    else:
        model = Alert
        columns = [
            literal(None).label("tags"),
            literal(False).label("is_draft"),
            literal(None).label("text"),
            literal(None).label("sql"),
        ]

    columns += [model.id, model.name, model.updated_at, User.id.label("user_id"), User.name.label("user_name")]
    statement = select(*columns).select_from(model).join(User, User.id == model.user_id).where(model.id.in_(ids))
    if model is not Dashboard:
        statement = statement.add_columns(
            DataSource.id.label("data_source_id"), DataSource.name.label("data_source_name")
        )
        if model is Alert:
            statement = statement.join(Query, Query.id == Alert.query_id)
        statement = statement.join(DataSource, DataSource.id == Query.data_source_id)
    else:
        statement = statement.add_columns(literal(None).label("data_source_id"))
    return {row.id: row for row in db.session.execute(statement)}


def _serialize(object_type, row, alternatives):
    return {
        "type": object_type,
        "id": row.id,
        "name": row.name,
        "snippet": _make_snippet([row.text, row.sql], alternatives),
        "tags": row.tags or [],
        "is_draft": row.is_draft,
        "user": {"id": row.user_id, "name": row.user_name},
        "data_source": (
            {"id": row.data_source_id, "name": row.data_source_name} if row.data_source_id is not None else None
        ),
        "updated_at": row.updated_at,
    }


def search(text, org, user, object_types=None, limit=20):
    """Search for items that this user can open, best matches first.

    Types that the user isn't allowed to list are left out.
    """
    object_types = [
        object_type
        for object_type, permission in PERMISSIONS.items()
        if (not object_types or object_type in object_types) and user.has_permission(permission)
    ]
    alternatives = parse(text)
    if not alternatives:
        return []

    found = _find_words(alternatives, object_types, org, user, limit)
    if len(found) < limit:
        words = _get_plain_words(alternatives)
        if words and _can_use_trigrams():
            found += _find_parts_of_words(words, object_types, org, user, limit - len(found), exclude=found)
            # These are guesses, so only when there's nothing better.
            if not found:
                found = _find_typos(words, object_types, org, user, limit)

    rows = {
        object_type: _load(object_type, [object_id for found_type, object_id in found if found_type == object_type])
        for object_type in {object_type for object_type, _ in found}
    }
    return [
        _serialize(object_type, rows[object_type][object_id], alternatives)
        for object_type, object_id in found
        if object_id in rows[object_type]
    ]
