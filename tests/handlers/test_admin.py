from mock import patch

from redash.models import db, search
from tests import BaseTestCase


class TestRebuildSearchIndex(BaseTestCase):
    def test_starts_rebuilding(self):
        admin = self.factory.create_admin()
        self.factory.create_query()

        with patch("redash.handlers.admin.fill_search_index.delay") as delay:
            rv = self.make_request("post", "/api/admin/search_index/rebuild", org=False, user=admin)

        self.assertEqual(200, rv.status_code)
        self.assertEqual({"total": 1, "indexed": 0}, rv.json)
        delay.assert_called_once_with()

    def test_only_for_super_admins(self):
        db.session.commit()
        with patch("redash.handlers.admin.fill_search_index.delay") as delay:
            rv = self.make_request("post", "/api/admin/search_index/rebuild", org=False)

        self.assertEqual(403, rv.status_code)
        delay.assert_not_called()

    def test_status_includes_progress(self):
        self.factory.create_query()

        rv = self.make_request("get", "/status.json", org=False, user=self.factory.create_admin(), is_json=False)

        self.assertEqual(search.get_progress(), rv.json["search_index"])
        self.assertEqual({"total": 1, "indexed": 1}, rv.json["search_index"])
