from sqlalchemy import text

from redash.models import db, search
from redash.worker import get_job_logger, job

logger = get_job_logger(__name__)

BATCH_SIZE = 500
TIMEOUT = 3600


@job("periodic", timeout=TIMEOUT)
def fill_search_index():
    """Add items that are missing from the search table, and write all of them again after asked to rebuild.

    What's left to do always comes from the table itself. If this is interrupted, the next run continues
    from there, and it's fine for two of them to run at the same time.
    """
    # In case the extension was installed after upgrading. This has to wait for saves in progress, and
    # others wait for it meanwhile. Better to give up soon and leave it for the next run.
    db.session.execute(text("SET LOCAL lock_timeout = '2s'"))
    search.create_title_index(db.session.connection())
    db.session.commit()

    count = 0
    for object_type in search.SOURCES:
        last_id = search.fill_batch(object_type, None, BATCH_SIZE)
        while last_id is not None:
            db.session.commit()
            count += 1
            last_id = search.fill_batch(object_type, last_id, BATCH_SIZE)

    search.delete_orphans()
    db.session.commit()
    search.update_completeness()

    if count:
        logger.info("Updated the search index in %d batches.", count)
