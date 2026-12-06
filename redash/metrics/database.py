import logging
import time

from flask import g, has_request_context
from sqlalchemy.engine import Engine
from sqlalchemy.event import listens_for
from sqlalchemy.sql.selectable import AliasedReturnsRows, CompoundSelect, Join, Select

from redash import statsd_client

metrics_logger = logging.getLogger("metrics")

_NOT_FOUND = object()


def _table_name_from_select_element(elt):
    t = elt.get_final_froms()[0]

    while True:
        if isinstance(t, Join):
            t = t.left
        elif isinstance(t, AliasedReturnsRows):  # aliases and subqueries
            t = t.element
        elif isinstance(t, Select):
            t = t.get_final_froms()[0]
        elif isinstance(t, CompoundSelect):  # UNION etc.
            t = t.selects[0]
        else:
            return t.name


def _select_table_name(elt, result):
    # get_final_froms() builds a compile state on every call. SQLAlchemy reuses one Compiled for every
    # statement of the same structure, so name the table once per Compiled.
    compiled = getattr(result.context, "compiled", None)
    name = getattr(compiled, "_redash_table_name", _NOT_FOUND)
    if name is _NOT_FOUND:
        name = _table_name_from_select_element(elt)
        if compiled is not None:
            compiled._redash_table_name = name
    return name


@listens_for(Engine, "before_execute")
def before_execute(conn, elt, multiparams, params):
    conn.info.setdefault("query_start_time", []).append(time.time())


@listens_for(Engine, "after_execute")
def after_execute(conn, elt, multiparams, params, result):
    duration = 1000 * (time.time() - conn.info["query_start_time"].pop(-1))
    action = elt.__class__.__name__

    if action == "Select":
        name = "unknown"
        try:
            name = _select_table_name(elt, result)
        except Exception:
            logging.exception("Failed finding table name.")
    elif action in ["Update", "Insert", "Delete"]:
        name = elt.table.name
    else:
        # create/drop tables, sqlalchemy internal schema queries, etc
        return

    action = action.lower()

    statsd_client.timing("db.{}.{}".format(name, action), duration)
    metrics_logger.debug("table=%s query=%s duration=%.2f", name, action, duration)

    if has_request_context():
        g.setdefault("queries_count", 0)
        g.setdefault("queries_duration", 0)
        g.queries_count += 1
        g.queries_duration += duration

    return result
