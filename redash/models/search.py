"""The table behind global search, and keeping it up to date.

There's a row in search_documents for every query, dashboard and alert that isn't archived. The
app writes it in the same transaction as the item itself, so neither can be saved without the other.

It only holds what's needed to find an item. Who can see it, and whether it's a draft, always comes
from the live tables when searching.
"""

from sqlalchemy import delete, func, literal, literal_column, select
from sqlalchemy.dialects.postgresql import TSVECTOR, aggregate_order_by, insert
from sqlalchemy.event import listens_for
from sqlalchemy.orm import Session, object_session

from redash.models import Alert, Dashboard, Query, Widget
from redash.models.base import Column, db, key_type

# The parser of Postgres keeps things like "public.users" and "a/b.sql" as one word. Punctuation is
# replaced with spaces first, both here and in what users search for, so each part is a word.
PUNCTUATION = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"

SEARCH_CONFIG = literal_column("'pg_catalog.simple'::regconfig")

# A tsvector can't be larger than 1MB, and going over that is an error that would fail the save.
MAX_INDEXED_LENGTH = 200000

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


def _vector(text, weight):
    text = func.left(func.coalesce(text, ""), MAX_INDEXED_LENGTH)
    words = func.translate(text, PUNCTUATION, " " * len(PUNCTUATION))
    return func.setweight(func.to_tsvector(SEARCH_CONFIG, words), literal_column(f"'{weight}'"))


def _tags(model):
    return func.array_to_string(model.tags, " ")


def _text_boxes():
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
        vector=_vector(Dashboard.name, "A").concat(_vector(_tags(Dashboard), "B")).concat(_vector(_text_boxes(), "C")),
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
