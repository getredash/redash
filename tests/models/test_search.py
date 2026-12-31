import threading

from sqlalchemy import func

from redash.models import Alert, DataSource, Query, SearchDocument, Widget, db
from tests import BaseTestCase


def found_by(term):
    """The items whose document has this word or phrase, and its weight."""
    query = func.phraseto_tsquery("pg_catalog.simple", term)
    documents = SearchDocument.query.filter(SearchDocument.search_vector.op("@@")(query))
    return {(d.object_type, d.object_id) for d in documents}


def document_of(object_type, object_id):
    db.session.expire_all()
    return SearchDocument.query.get((object_type, object_id))


def weights_of(object_type, object_id, term):
    vector = document_of(object_type, object_id).search_vector
    (entry,) = [word for word in vector.split(" ") if word.startswith(f"'{term}'")]
    # D is the default weight, and isn't printed.
    return {position[-1] if position[-1].isalpha() else "D" for position in entry.split(":")[1].split(",")}


class TestQueryDocuments(BaseTestCase):
    def test_indexes_new_queries(self):
        query = self.factory.create_query(
            name="Weekly revenue", description="By region", tags=["finance"], query_text="SELECT * FROM orders"
        )

        for term in ("weekly", "region", "finance", "orders"):
            self.assertEqual({("query", query.id)}, found_by(term), term)
        document = SearchDocument.query.one()
        self.assertEqual("Weekly revenue", document.title)
        self.assertEqual(query.org_id, document.org_id)
        self.assertEqual(query.updated_at, document.updated_at)

    def test_weights(self):
        query = self.factory.create_query(name="one", description="two", tags=["three"], query_text="four")

        self.assertEqual(
            [{"A"}, {"B"}, {"B"}, {"D"}], [weights_of("query", query.id, t) for t in ("one", "two", "three", "four")]
        )

    def test_splits_on_punctuation(self):
        query = self.factory.create_query(
            query_text="""SELECT u.email FROM public.users u JOIN "app"."dim_accounts" USING(account_id) -- a/b.sql"""
        )

        for term in ("users", "public users", "email", "dim accounts", "accounts", "account id", "b"):
            self.assertEqual({("query", query.id)}, found_by(term), term)

    def test_updates_document(self):
        query = self.factory.create_query(name="old", description="old", query_text="old", tags=["old"])

        query.name = "name"
        query.description = "description"
        query.query_text = "text"
        query.tags = ["tag"]
        db.session.commit()

        self.assertEqual(set(), found_by("old"))
        for term in ("name", "description", "text", "tag"):
            self.assertEqual({("query", query.id)}, found_by(term), term)

    def test_updates_document_when_tags_change_in_place(self):
        query = self.factory.create_query(tags=["old"])

        query.tags.append("new")
        db.session.commit()

        self.assertEqual({("query", query.id)}, found_by("new"))

    def test_updated_at_follows_the_query(self):
        query = self.factory.create_query(is_draft=True)

        query.is_draft = False
        db.session.commit()

        self.assertEqual(query.updated_at, SearchDocument.query.one().updated_at)

    def test_handles_empty_fields(self):
        query = self.factory.create_query(name="name", description=None, tags=None)

        self.assertEqual({("query", query.id)}, found_by("name"))

    def test_archiving_removes_document(self):
        query = self.factory.create_query()

        query.archive(self.factory.user)
        db.session.commit()

        self.assertEqual(0, SearchDocument.query.count())

    def test_unarchiving_adds_document(self):
        query = self.factory.create_query(is_archived=True)
        self.assertEqual(0, SearchDocument.query.count())

        query.is_archived = False
        db.session.commit()

        self.assertEqual(1, SearchDocument.query.count())

    def test_deleting_removes_document(self):
        query = self.factory.create_query()

        db.session.delete(query)
        db.session.commit()

        self.assertEqual(0, SearchDocument.query.count())

    def test_fork_has_its_own_document(self):
        query = self.factory.create_query(name="Revenue")

        fork = query.fork(self.factory.user)
        db.session.commit()

        self.assertEqual({("query", query.id), ("query", fork.id)}, found_by("revenue"))

    def test_new_results_dont_write_documents(self):
        query = self.factory.create_query()
        indexed_at = SearchDocument.query.one().indexed_at
        result = self.factory.create_query_result(
            query_hash=query.query_hash, data_source=query.data_source, query_text=query.query_text
        )

        self.assertEqual([query.id], Query.update_latest_result(result))
        db.session.commit()
        db.session.expire_all()
        self.assertEqual(indexed_at, SearchDocument.query.one().indexed_at)

        # The instance was saved with skip_updated_at, and still has it.
        query.name = "Changed"
        db.session.commit()
        self.assertEqual({("query", query.id)}, found_by("changed"))

    def test_rolled_back_save_leaves_no_document(self):
        query = self.factory.create_query(name="old")

        query.name = "new"
        self.factory.user  # Commits when created.
        db.session.add(Query(name="another", query_text="", user=self.factory.user, org=self.factory.org))
        query.description = "rolled back"
        db.session.flush()
        self.assertEqual(1, len(found_by("another")))
        db.session.rollback()

        self.assertEqual(set(), found_by("another"))
        self.assertEqual(set(), found_by("rolled back"))
        self.assertEqual(1, SearchDocument.query.count())

    def test_deleting_data_source_keeps_queries_saveable(self):
        query = self.factory.create_query()
        data_source = DataSource.query.get(query.data_source_id)

        data_source.delete()
        db.session.expire_all()
        query.name = "Detached"
        db.session.commit()

        self.assertEqual({("query", query.id)}, found_by("detached"))


class TestDashboardDocuments(BaseTestCase):
    def test_indexes_name_tags_and_text_boxes(self):
        dashboard = self.factory.create_dashboard(name="one", tags=["two"])
        self.factory.create_widget(dashboard=dashboard, visualization=None, text="## three")

        self.assertEqual(
            [{"A"}, {"B"}, {"C"}], [weights_of("dashboard", dashboard.id, term) for term in ("one", "two", "three")]
        )

    def test_huge_text_box_can_be_saved(self):
        dashboard = self.factory.create_dashboard()
        text = " ".join(str(n) for n in range(300000))
        self.factory.create_widget(dashboard=dashboard, visualization=None, text=text)

        self.assertEqual({("dashboard", dashboard.id)}, found_by("123"))

    def test_doesnt_index_queries_and_hidden_text(self):
        dashboard = self.factory.create_dashboard()
        query = self.factory.create_query(name="secret", query_text="secret")
        visualization = self.factory.create_visualization(query_rel=query, name="secret")
        self.factory.create_widget(dashboard=dashboard, visualization=visualization, text="hidden")

        self.assertEqual({("query", query.id)}, found_by("secret"))
        self.assertEqual(set(), found_by("hidden"))

    def test_updates_document(self):
        dashboard = self.factory.create_dashboard(name="old", tags=["old"])

        dashboard.name = "name"
        dashboard.tags = ["tag"]
        db.session.commit()

        self.assertEqual(set(), found_by("old"))
        self.assertEqual({("dashboard", dashboard.id)}, found_by("name"))
        self.assertEqual({("dashboard", dashboard.id)}, found_by("tag"))

    def test_text_box_changes(self):
        dashboard = self.factory.create_dashboard()
        widget = self.factory.create_widget(dashboard=dashboard, visualization=None, text="old")
        self.assertEqual({("dashboard", dashboard.id)}, found_by("old"))

        widget.text = "new"
        db.session.commit()
        self.assertEqual(set(), found_by("old"))
        self.assertEqual({("dashboard", dashboard.id)}, found_by("new"))

        db.session.delete(widget)
        db.session.commit()
        self.assertEqual(set(), found_by("new"))

    def test_moving_a_text_box_between_dashboards(self):
        source, target = self.factory.create_dashboard(), self.factory.create_dashboard()
        widget = self.factory.create_widget(dashboard=source, visualization=None, text="moved")

        widget.dashboard = target
        db.session.commit()

        self.assertEqual({("dashboard", target.id)}, found_by("moved"))

    def test_resizing_a_text_box_doesnt_write_documents(self):
        widget = self.factory.create_widget(visualization=None, text="text")
        indexed_at = document_of("dashboard", widget.dashboard_id).indexed_at

        widget.options = {"position": {"col": 1}}
        db.session.commit()

        self.assertEqual(indexed_at, document_of("dashboard", widget.dashboard_id).indexed_at)

    def test_archive_and_unarchive(self):
        dashboard = self.factory.create_dashboard(name="name")

        dashboard.is_archived = True
        db.session.commit()
        self.assertEqual(set(), found_by("name"))

        dashboard.is_archived = False
        db.session.commit()
        self.assertEqual({("dashboard", dashboard.id)}, found_by("name"))

    def test_text_box_of_archived_dashboard(self):
        dashboard = self.factory.create_dashboard(is_archived=True)

        self.factory.create_widget(dashboard=dashboard, visualization=None, text="text")

        self.assertEqual(set(), found_by("text"))

    def test_fork_includes_text_boxes(self):
        dashboard = self.factory.create_dashboard()
        self.factory.create_widget(dashboard=dashboard, visualization=None, text="text")

        # Same as the API does it.
        fork = dashboard.fork(self.factory.user)
        db.session.commit()

        self.assertEqual({("dashboard", dashboard.id), ("dashboard", fork.id)}, found_by("text"))

    def test_concurrent_text_box_changes(self):
        dashboard = self.factory.create_dashboard()
        first = self.factory.create_widget(dashboard=dashboard, visualization=None, text="a")
        second = self.factory.create_widget(dashboard=dashboard, visualization=None, text="b")
        first.text = "first"
        db.session.flush()

        def change_second():
            with self.app.app_context():
                Widget.query.get(second.id).text = "second"
                db.session.commit()

        thread = threading.Thread(target=change_second)
        thread.start()
        # It has to wait for the first change to be committed.
        thread.join(0.5)
        self.assertTrue(thread.is_alive())
        db.session.commit()
        thread.join(10)
        self.assertFalse(thread.is_alive())

        self.assertEqual({("dashboard", dashboard.id)}, found_by("first second"))


class TestAlertDocuments(BaseTestCase):
    def test_create_update_and_delete(self):
        alert = self.factory.create_alert(name="old")
        self.assertEqual({("alert", alert.id)}, found_by("old"))
        document = document_of("alert", alert.id)
        self.assertEqual(alert.query_rel.org_id, document.org_id)

        alert.name = "new"
        db.session.commit()
        self.assertEqual(set(), found_by("old"))
        self.assertEqual({("alert", alert.id)}, found_by("new"))

        db.session.delete(alert)
        db.session.commit()
        self.assertEqual(set(), found_by("new"))

    def test_archiving_the_query_removes_its_alerts(self):
        alert = self.factory.create_alert(name="alert")
        visualization = self.factory.create_visualization(query_rel=alert.query_rel)
        dashboard = self.factory.create_dashboard()
        self.factory.create_widget(dashboard=dashboard, visualization=visualization)

        alert.query_rel.archive(self.factory.user)
        db.session.commit()

        self.assertEqual(0, Alert.query.count())
        self.assertIsNone(document_of("alert", alert.id))
        self.assertIsNone(document_of("query", alert.query_id))
        self.assertIsNotNone(document_of("dashboard", dashboard.id))


class TestSavingWithTheApi(BaseTestCase):
    def test_query(self):
        data_source = self.factory.create_data_source(group=self.factory.default_group)
        created = self.make_request(
            "post",
            "/api/queries",
            data={"name": "created", "query": "SELECT 1", "data_source_id": data_source.id, "schedule": None},
        ).json
        self.assertEqual({("query", created["id"])}, found_by("created"))

        self.make_request("post", f"/api/queries/{created['id']}", data={"name": "changed"})
        self.assertEqual({("query", created["id"])}, found_by("changed"))

        self.make_request("delete", f"/api/queries/{created['id']}")
        self.assertEqual(set(), found_by("changed"))

    def test_dashboard(self):
        dashboard_id = self.make_request("post", "/api/dashboards", data={"name": "created"}).json["id"]
        item = {("dashboard", dashboard_id)}
        self.assertEqual(item, found_by("created"))

        self.make_request("post", f"/api/dashboards/{dashboard_id}", data={"name": "changed"})
        self.assertEqual(item, found_by("changed"))

        widget = {"dashboard_id": dashboard_id, "text": "box", "options": {}, "width": 1}
        widget_id = self.make_request("post", "/api/widgets", data=widget).json["id"]
        self.assertEqual(item, found_by("box"))

        self.make_request("post", f"/api/widgets/{widget_id}", data={"text": "edited", "options": {}})
        self.assertEqual(item, found_by("edited"))

        self.make_request("delete", f"/api/widgets/{widget_id}")
        self.assertEqual(set(), found_by("edited"))

        self.make_request("delete", f"/api/dashboards/{dashboard_id}")
        self.assertEqual(set(), found_by("changed"))

    def test_alert(self):
        data_source = self.factory.create_data_source(group=self.factory.default_group)
        query = self.factory.create_query(data_source=data_source)
        alert_id = self.make_request(
            "post", "/api/alerts", data={"name": "created", "options": {}, "query_id": query.id}
        ).json["id"]
        self.assertEqual({("alert", alert_id)}, found_by("created"))

        self.make_request("post", f"/api/alerts/{alert_id}", data={"name": "changed"})
        self.assertEqual({("alert", alert_id)}, found_by("changed"))

        self.make_request("delete", f"/api/alerts/{alert_id}")
        self.assertEqual(set(), found_by("changed"))
