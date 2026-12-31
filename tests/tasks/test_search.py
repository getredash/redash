import threading

from mock import patch
from sqlalchemy import text

from redash.models import Query, SearchDocument, db, search
from redash.tasks import fill_search_index, periodic_job_definitions
from tests import BaseTestCase


def titles():
    return sorted(document.title for document in SearchDocument.query)


class TestFillSearchIndex(BaseTestCase):
    def setUp(self):
        super().setUp()
        # Creates the user.
        self.factory.user

    def empty_table(self):
        """As it is after upgrading."""
        db.session.execute(text("DELETE FROM search_documents"))
        db.session.commit()

    def test_is_scheduled(self):
        self.assertIn(fill_search_index, [job["func"] for job in periodic_job_definitions()])

    def test_fills_table_in_batches(self):
        query = self.factory.create_query(name="query 1")
        for number in range(2, 6):
            self.factory.create_query(name=f"query {number}")
        dashboard = self.factory.create_dashboard(name="dashboard")
        self.factory.create_query(name="archived", is_archived=True)
        self.factory.create_alert(name="alert", query_rel=query)
        expected = titles()
        self.assertIn("query 5", expected)
        self.assertNotIn("archived", expected)
        self.empty_table()
        self.assertEqual({"total": len(expected), "indexed": 0}, search.get_progress())

        with patch("redash.tasks.search.BATCH_SIZE", 2):
            fill_search_index()

        self.assertEqual(expected, titles())
        self.assertEqual({"total": len(expected), "indexed": len(expected)}, search.get_progress())
        self.assertEqual(dashboard.org_id, SearchDocument.query.get(("dashboard", dashboard.id)).org_id)

    def test_continues_after_being_interrupted(self):
        for number in range(1, 6):
            self.factory.create_query(name=f"query {number}")
        self.empty_table()

        fill_batch = search.fill_batch
        with patch("redash.tasks.search.BATCH_SIZE", 2):
            with patch("redash.models.search.fill_batch", side_effect=[fill_batch("query", None, 2), RuntimeError]):
                with self.assertRaises(RuntimeError):
                    fill_search_index()
            db.session.rollback()
            self.assertEqual(["query 1", "query 2"], titles())
            indexed_at = SearchDocument.query.get(("query", 1)).indexed_at

            fill_search_index()

        db.session.expire_all()
        self.assertEqual([f"query {number}" for number in range(1, 6)], titles())
        self.assertEqual(indexed_at, SearchDocument.query.get(("query", 1)).indexed_at)

    def test_only_writes_whats_missing(self):
        self.factory.create_query()

        with patch("redash.models.search.write_documents") as write_documents:
            fill_search_index()

        write_documents.assert_not_called()

    def test_doesnt_overwrite_a_save_in_progress(self):
        # The job tries to add the missing index too, and can't during the save.
        search.install_trigram_extension(db.session.connection())
        query = self.factory.create_query(name="old")
        self.empty_table()
        query.name = "new"
        db.session.flush()

        def fill():
            with self.app.app_context():
                fill_search_index()

        # Another connection. It doesn't wait for the save either.
        thread = threading.Thread(target=fill)
        thread.start()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        db.session.commit()

        self.assertEqual(["new"], titles())

    def test_save_while_filling_wins(self):
        query = self.factory.create_query(name="old")
        self.empty_table()
        search.fill_batch("query", None, 10)

        def save():
            with self.app.app_context():
                Query.query.get(query.id).name = "new"
                db.session.commit()

        thread = threading.Thread(target=save)
        thread.start()
        thread.join(0.5)
        self.assertTrue(thread.is_alive())
        db.session.commit()
        thread.join(10)

        db.session.expire_all()
        self.assertEqual(["new"], titles())

    def test_deletes_documents_without_an_item(self):
        query = self.factory.create_query(name="deleted")
        self.factory.create_query(name="kept")
        db.session.execute(text("DELETE FROM queries WHERE id = :id"), {"id": query.id})
        db.session.commit()

        fill_search_index()

        self.assertEqual(["kept"], titles())

    def test_rebuild(self):
        query = self.factory.create_query(name="right")
        db.session.execute(text("UPDATE search_documents SET title = 'wrong'"))
        db.session.commit()
        fill_search_index()
        db.session.expire_all()
        self.assertEqual(["wrong"], titles())

        search.request_rebuild()
        self.assertEqual({"total": 1, "indexed": 0}, search.get_progress())
        fill_search_index()

        db.session.expire_all()
        self.assertEqual(["right"], titles())
        self.assertEqual({"total": 1, "indexed": 1}, search.get_progress())
        self.assertEqual(query.id, SearchDocument.query.one().object_id)

    def test_completeness(self):
        self.factory.create_query()
        self.assertFalse(search.is_complete())

        fill_search_index()
        self.assertTrue(search.is_complete())

        # The current documents can still be searched.
        search.request_rebuild()
        self.assertTrue(search.is_complete())

        self.empty_table()
        search.update_completeness()
        self.assertFalse(search.is_complete())
