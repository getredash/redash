"""The table behind global search, and keeping it up to date.

There's a row in search_documents for every query, dashboard and alert that isn't archived. The
app writes it in the same transaction as the item itself, so neither can be saved without the other.

It only holds what's needed to find an item. Who can see it, and whether it's a draft, always comes
from the live tables when searching.
"""

import logging
from datetime import datetime

from sqlalchemy import and_, delete, func, literal, literal_column, or_, select, text
from sqlalchemy.dialects.postgresql import TSVECTOR, aggregate_order_by, insert
from sqlalchemy.event import listens_for
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, object_session

from redash import redis_connection
from redash.models import Alert, Dashboard, Query, Widget
from redash.models.base import Column, db, key_type

logger = logging.getLogger(__name__)

# The parser of Postgres keeps things like "public.users" and "a/b.sql" as one word. Punctuation is
# replaced with spaces first, both here and in what users search for, so each part is a word.
PUNCTUATION = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"

SEARCH_CONFIG = literal_column("'pg_catalog.simple'::regconfig")

# A tsvector can't be larger than 1MB, and going over that is an error that would fail the save.
MAX_INDEXED_LENGTH = 200000

REBUILD_KEY = "search_index:rebuild_requested_at"
COMPLETE_KEY = "search_index:complete"

QUERY = "query"
DASHBOARD = "dashboard"
ALERT = "alert"


class SearchDocument(db.Model):
    object_type = Column(db.String(32), primary_key=True)
    object_id = Column(key_type("SearchDocument"), primary_key=True, autoincrement=False)
    org_id = Column(key_type("Organization"), db.ForeignKey("organizations.id"))
    title = Column(db.Text)
    # Not a TSVectorType, as sqlalchemy-searchable would add a trigger for it.
    search_vector = Column(TSVECTOR)
    # When the item was updated.
    updated_at = Column(db.DateTime(True))
    # When this row was written.
    indexed_at = Column(db.DateTime(True))

    __tablename__ = "search_documents"
    __table_args__ = (db.Index("search_documents_search_vector", "search_vector", postgresql_using="gin"),)

    def __repr__(self):
        return f"<SearchDocument {self.object_type} {self.object_id}>"


def _vector(column, weight):
    value = func.left(func.coalesce(column, ""), MAX_INDEXED_LENGTH)
    words = func.translate(value, PUNCTUATION, " " * len(PUNCTUATION))
    return func.setweight(func.to_tsvector(SEARCH_CONFIG, words), literal_column(f"'{weight}'"))


def _tags(model):
    return func.array_to_string(model.tags, " ")


def text_boxes():
    # A widget with a visualization can have a text too, but it's not shown to users who can't access
    # the visualization's query. The names of queries aren't here for the same reason.
    return (
        select(func.string_agg(Widget.text, aggregate_order_by(literal(" "), Widget.id)))
        .where(Widget.dashboard_id == Dashboard.id, Widget.visualization_id.is_(None))
        .scalar_subquery()
    )


class _Source:
    """How to make the documents of one type of item."""

    def __init__(self, model, columns, vector, org_id=None, is_live=None, join=None):
        self.model = model
        # Changing any of these changes the document.
        self.columns = columns
        self.vector = vector
        self.org_id = model.org_id if org_id is None else org_id
        self.is_live = literal(True) if is_live is None else is_live
        self.join = join

    def select(self, *entities):
        statement = select(*entities).select_from(self.model)
        if self.join is not None:
            statement = statement.join(self.join)
        return statement.where(self.is_live)


SOURCES = {
    QUERY: _Source(
        Query,
        columns=("org_id", "name", "description", "tags", "query_text", "is_archived"),
        vector=_vector(Query.name, "A")
        .concat(_vector(Query.description, "B"))
        .concat(_vector(_tags(Query), "B"))
        .concat(_vector(Query.query_text, "D")),
        is_live=Query.is_archived.is_(False),
    ),
    DASHBOARD: _Source(
        Dashboard,
        columns=("org_id", "name", "tags", "is_archived"),
        vector=_vector(Dashboard.name, "A").concat(_vector(_tags(Dashboard), "B")).concat(_vector(text_boxes(), "C")),
        is_live=Dashboard.is_archived.is_(False),
    ),
    ALERT: _Source(
        Alert,
        columns=("name", "query_id"),
        vector=_vector(Alert.name, "A"),
        org_id=Query.org_id,
        join=Alert.query_rel,
    ),
}


def write_documents(connection, object_type, ids):
    """Bring the documents of these items up to date, removing those of archived and deleted ones.

    The items have to be locked already. Otherwise, of two transactions that change the same item,
    the one that writes the document last might not see what the other one changed.
    """
    source = SOURCES[object_type]
    document = SearchDocument.__table__

    connection.execute(
        delete(document).where(
            document.c.object_type == object_type,
            document.c.object_id.in_(ids),
            document.c.object_id.not_in(source.select(source.model.id).where(source.model.id.in_(ids))),
        )
    )

    values = {
        "object_type": literal(object_type),
        "object_id": source.model.id,
        "org_id": source.org_id,
        "title": source.model.name,
        "search_vector": source.vector,
        "updated_at": source.model.updated_at,
        "indexed_at": func.clock_timestamp(),
    }
    statement = insert(document).from_select(
        list(values),
        source.select(*values.values()).where(source.model.id.in_(ids)).order_by(source.model.id),
    )
    connection.execute(
        statement.on_conflict_do_update(
            index_elements=[document.c.object_type, document.c.object_id],
            set_={name: statement.excluded[name] for name in values if name not in ("object_type", "object_id")},
        )
    )


def _has_changes(target, columns):
    state = db.inspect(target)
    return any(state.attrs[column].history.has_changes() for column in columns)


def _mark_changed(target, object_type, object_id):
    if object_id is not None:
        changed = object_session(target).info.setdefault("search_changes", {})
        changed.setdefault(object_type, set()).add(object_id)


def _track_item(object_type, source):
    @listens_for(source.model, "after_insert")
    @listens_for(source.model, "after_delete")
    def saved(mapper, connection, target):
        _mark_changed(target, object_type, target.id)

    @listens_for(source.model, "after_update")
    def updated(mapper, connection, target):
        # New query results are saved with skip_updated_at, possibly for many queries at a time. Any
        # other change also changes updated_at.
        if not hasattr(target, "skip_updated_at") or _has_changes(target, source.columns):
            _mark_changed(target, object_type, target.id)


for _object_type, _source in SOURCES.items():
    _track_item(_object_type, _source)


@listens_for(Widget, "after_insert")
@listens_for(Widget, "after_delete")
def _text_box_saved(mapper, connection, target):
    if target.visualization_id is None:
        _mark_changed(target, DASHBOARD, target.dashboard_id)


@listens_for(Widget, "after_update")
def _widget_updated(mapper, connection, target):
    # Widgets are also saved when they're moved or resized.
    if _has_changes(target, ("text", "visualization_id", "dashboard_id")):
        _mark_changed(target, DASHBOARD, target.dashboard_id)
        for dashboard_id in db.inspect(target).attrs.dashboard_id.history.deleted or ():
            _mark_changed(target, DASHBOARD, dashboard_id)


@listens_for(Session, "before_flush")
def _forget_failed_flush(session, flush_context, instances):
    session.info.pop("search_changes", None)


@listens_for(Session, "after_flush")
def _write_changed_documents(session, flush_context):
    changes = session.info.pop("search_changes", {})
    for object_type, ids in sorted(changes.items()):
        model = SOURCES[object_type].model
        # Saving a text box doesn't lock its dashboard. It has to be a separate statement, for the
        # next ones to see what was committed while waiting for the lock.
        lock = select(model.id).where(model.id.in_(ids)).order_by(model.id).with_for_update(key_share=True)
        session.connection().execute(lock).all()
        write_documents(session.connection(), object_type, ids)


def _outdated_documents(source, object_type):
    """The join to an item's document, and the condition for it being missing or due for a rebuild."""
    join = and_(SearchDocument.object_type == object_type, SearchDocument.object_id == source.model.id)
    outdated = SearchDocument.object_id.is_(None)
    requested_at = redis_connection.get(REBUILD_KEY)
    if requested_at:
        outdated = or_(outdated, SearchDocument.indexed_at < datetime.fromisoformat(requested_at))
    return join, outdated


def fill_batch(object_type, after_id, size):
    """Write the documents of the next items that need it, and return the last item's id.

    Needs to be committed after each batch, as it locks the items. Being locked, they can't change
    until their documents are saved, so newer text is never replaced with older one. Items that
    someone else has locked are skipped: they're either being saved, which writes the document too, or
    done by another run of the job.
    """
    source = SOURCES[object_type]
    model = source.model
    join, outdated = _outdated_documents(source, object_type)
    statement = source.select(model.id).outerjoin(SearchDocument, join).where(outdated)
    if after_id is not None:
        statement = statement.where(model.id > after_id)
    statement = statement.order_by(model.id).limit(size).with_for_update(key_share=True, skip_locked=True, of=model)

    ids = db.session.scalars(statement).all()
    if not ids:
        return None
    write_documents(db.session.connection(), object_type, ids)
    return ids[-1]


def delete_orphans():
    """Delete documents without an item, for example after changing the database directly."""
    for object_type, source in SOURCES.items():
        live = source.select(source.model.id).where(source.model.id == SearchDocument.object_id)
        db.session.execute(
            delete(SearchDocument).where(SearchDocument.object_type == object_type, ~live.exists()),
            execution_options={"synchronize_session": False},
        )


def request_rebuild():
    """Have the background job write all documents again. The current ones can be searched until then."""
    # The time of the database, as it's compared to indexed_at.
    now = db.session.scalar(text("SELECT clock_timestamp()"))
    redis_connection.set(REBUILD_KEY, now.isoformat())


def get_progress():
    total = indexed = 0
    for object_type, source in SOURCES.items():
        join, outdated = _outdated_documents(source, object_type)
        counts = source.select(func.count(), func.count().filter(~outdated)).outerjoin(SearchDocument, join)
        type_total, type_indexed = db.session.execute(counts).one()
        total += type_total
        indexed += type_indexed
    return {"total": total, "indexed": indexed}


def update_completeness():
    """Remember whether any documents are missing, as it's too slow to check in every search."""
    for object_type, source in SOURCES.items():
        document = select(SearchDocument.object_id).where(
            SearchDocument.object_type == object_type, SearchDocument.object_id == source.model.id
        )
        if db.session.scalar(source.select(source.model.id).where(~document.exists()).limit(1)) is not None:
            redis_connection.delete(COMPLETE_KEY)
            return
    redis_connection.set(COMPLETE_KEY, 1)


def is_complete():
    return bool(redis_connection.exists(COMPLETE_KEY))


def _try_to_execute(connection, statement):
    try:
        with connection.begin_nested():
            connection.execute(text(statement))
    except DBAPIError as e:
        logger.warning("Search won't find typos and parts of words: %s", e.orig)


def install_trigram_extension(connection):
    """Install pg_trgm if possible. It comes with Postgres, but some installs don't have it or don't allow it."""
    _try_to_execute(connection, "CREATE EXTENSION IF NOT EXISTS pg_trgm")


def has_trigram_extension(connection):
    # Only when it can be used without its schema.
    return connection.scalar(text("SELECT to_regproc('word_similarity') IS NOT NULL"))


def has_title_index(connection):
    return connection.scalar(text("SELECT to_regclass('search_documents_title_trigram') IS NOT NULL"))


def create_title_index(connection):
    """Create the index that finds typos and parts of words in titles, if the extension is there.

    It isn't part of the model, as creating the tables would fail without the extension.
    """
    if has_trigram_extension(connection) and not has_title_index(connection):
        _try_to_execute(
            connection,
            "CREATE INDEX IF NOT EXISTS search_documents_title_trigram"
            " ON search_documents USING gin (title gin_trgm_ops)",
        )
