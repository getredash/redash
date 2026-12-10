from funcy import pairwise

from redash import redis_connection
from redash.handlers.databricks import _databases_key, _tables_key
from redash.models import DataSource
from redash.utils.configuration import ConfigurationContainer
from tests import BaseTestCase


class TestDataSourceGetSchema(BaseTestCase):
    def test_fails_if_user_doesnt_belong_to_org(self):
        other_user = self.factory.create_user(org=self.factory.create_org())
        response = self.make_request(
            "get",
            "/api/data_sources/{}/schema".format(self.factory.data_source.id),
            user=other_user,
        )
        self.assertEqual(response.status_code, 404)

        other_admin = self.factory.create_admin(org=self.factory.create_org())
        response = self.make_request(
            "get",
            "/api/data_sources/{}/schema".format(self.factory.data_source.id),
            user=other_admin,
        )
        self.assertEqual(response.status_code, 404)


class TestDataSourceListGet(BaseTestCase):
    def test_returns_each_data_source_once(self):
        group = self.factory.create_group()
        self.factory.user.group_ids.append(group.id)
        self.factory.data_source.add_group(group)
        self.factory.data_source.add_group(self.factory.org.default_group)
        response = self.make_request("get", "/api/data_sources", user=self.factory.user)

        self.assertEqual(len(response.json), 1)

    def test_returns_data_sources_ordered_by_id(self):
        self.factory.create_data_source(group=self.factory.org.default_group)
        self.factory.create_data_source(group=self.factory.org.default_group)
        response = self.make_request("get", "/api/data_sources", user=self.factory.user)
        ids = [datasource["id"] for datasource in response.json]
        self.assertTrue(all(left <= right for left, right in pairwise(ids)))


class DataSourceTypesTest(BaseTestCase):
    def test_returns_data_for_admin(self):
        admin = self.factory.create_admin()
        rv = self.make_request("get", "/api/data_sources/types", user=admin)
        self.assertEqual(rv.status_code, 200)

    def test_returns_403_for_non_admin(self):
        rv = self.make_request("get", "/api/data_sources/types")
        self.assertEqual(rv.status_code, 403)


class TestDataSourceResourceGet(BaseTestCase):
    def setUp(self):
        super(TestDataSourceResourceGet, self).setUp()
        self.path = "/api/data_sources/{}".format(self.factory.data_source.id)

    def test_returns_all_data_for_admins(self):
        admin = self.factory.create_admin()
        rv = self.make_request("get", self.path, user=admin)
        self.assertEqual(rv.status_code, 200)
        self.assertIn("view_only", rv.json)
        self.assertIn("options", rv.json)

    def test_returns_only_view_only_for_users_without_list_permissions(self):
        group = self.factory.create_group(permissions=[])
        data_source = self.factory.create_data_source(group=group, view_only=True)
        user = self.factory.create_user(group_ids=[group.id])

        rv = self.make_request("get", "/api/data_sources/{}".format(data_source.id), user=user)
        self.assertEqual(rv.status_code, 200)
        self.assertEqual(rv.json, {"view_only": True})

    def test_returns_limited_data_for_non_admin_in_the_default_group(self):
        user = self.factory.create_user()
        self.assertTrue(user.has_permission("list_data_sources"))

        rv = self.make_request("get", self.path, user=user)
        self.assertEqual(rv.status_code, 200)
        self.assertNotIn("options", rv.json)
        self.assertIn("view_only", rv.json)

    def test_returns_403_for_non_admin_in_group_without_permission(self):
        group = self.factory.create_group()
        user = self.factory.create_user(group_ids=[group.id])
        rv = self.make_request("get", self.path, user=user)
        self.assertEqual(rv.status_code, 403)


class TestDataSourceResourcePost(BaseTestCase):
    def setUp(self):
        super(TestDataSourceResourcePost, self).setUp()
        self.path = "/api/data_sources/{}".format(self.factory.data_source.id)

    def test_returns_400_when_configuration_invalid(self):
        admin = self.factory.create_admin()
        rv = self.make_request(
            "post",
            self.path,
            data={"name": "DS 1", "type": "pg", "options": {}},
            user=admin,
        )

        self.assertEqual(rv.status_code, 400)

    def test_updates_data_source(self):
        admin = self.factory.create_admin()
        new_name = "New Name"
        new_options = {"dbname": "newdb"}
        rv = self.make_request(
            "post",
            self.path,
            data={"name": new_name, "type": "pg", "options": new_options},
            user=admin,
        )

        self.assertEqual(rv.status_code, 200)
        data_source = DataSource.query.get(self.factory.data_source.id)

        self.assertEqual(data_source.name, new_name)
        self.assertEqual(data_source.options.to_dict(), new_options)

    def test_updates_and_clears_query_time_limit(self):
        admin = self.factory.create_admin()
        data = {"name": "DS 1", "type": "pg", "options": {"dbname": "redash"}}

        rv = self.make_request("post", self.path, data=dict(data, query_time_limit=45), user=admin)
        self.assertEqual(rv.status_code, 200)
        self.assertEqual(rv.json["query_time_limit"], 45)
        self.assertEqual(DataSource.query.get(self.factory.data_source.id).query_time_limit, 45)

        # omitting the field leaves it untouched, null clears it
        rv = self.make_request("post", self.path, data=data, user=admin)
        self.assertEqual(DataSource.query.get(self.factory.data_source.id).query_time_limit, 45)
        rv = self.make_request("post", self.path, data=dict(data, query_time_limit=None), user=admin)
        self.assertEqual(rv.status_code, 200)
        self.assertIsNone(DataSource.query.get(self.factory.data_source.id).query_time_limit)

    def test_rejects_invalid_query_time_limit(self):
        admin = self.factory.create_admin()
        for bad in (0, -5, "abc", 1.5, True, 2**31):
            rv = self.make_request(
                "post",
                self.path,
                data={"name": "DS 1", "type": "pg", "options": {"dbname": "redash"}, "query_time_limit": bad},
                user=admin,
            )
            self.assertEqual(rv.status_code, 400, bad)

    def test_clears_databricks_schema_cache(self):
        admin = self.factory.create_admin()
        options = {
            "host": "example.cloud.databricks.com",
            "http_path": "/sql/1.0/warehouses/abc",
            "http_password": "token",
            "catalog": "samples",
        }
        data_source = self.factory.create_data_source(type="databricks", options=ConfigurationContainer(options))
        other_data_source = self.factory.create_data_source(type="databricks")

        databases_key = _databases_key(data_source)
        cached_keys = [databases_key, _tables_key(data_source, "default"), _tables_key(data_source, "nyctaxi")]
        other_keys = [_databases_key(other_data_source), _tables_key(other_data_source, "default")]
        for key in cached_keys + other_keys:
            redis_connection.set(key, "[]")

        rv = self.make_request(
            "post",
            "/api/data_sources/{}".format(data_source.id),
            data={"name": data_source.name, "type": "databricks", "options": dict(options, catalog="system")},
            user=admin,
        )

        self.assertEqual(rv.status_code, 200)
        for key in cached_keys:
            self.assertFalse(redis_connection.exists(key))
        for key in other_keys:
            self.assertTrue(redis_connection.exists(key))

        # A job that started before the change writes its result after the cache was cleared.
        redis_connection.set(databases_key, '["nyctaxi"]')

        rv = self.make_request("get", "/api/databricks/databases/{}".format(data_source.id), user=admin)
        self.assertIn("job", rv.json)

    def test_databricks_schema_cache_key_changes_with_access_token(self):
        options = {"host": "example.cloud.databricks.com", "http_path": "/sql/1.0/warehouses/abc"}
        data_source = self.factory.create_data_source(
            type="databricks", options=ConfigurationContainer(dict(options, http_password="old-token"))
        )
        old_key = _databases_key(data_source)

        data_source.options = ConfigurationContainer(dict(options, http_password="new-token"))

        self.assertNotEqual(_databases_key(data_source), old_key)
        self.assertNotIn("token", old_key)


class TestDataSourceResourceDelete(BaseTestCase):
    def test_deletes_the_data_source(self):
        data_source = self.factory.create_data_source()
        admin = self.factory.create_admin()

        rv = self.make_request("delete", "/api/data_sources/{}".format(data_source.id), user=admin)

        self.assertEqual(204, rv.status_code)
        self.assertIsNone(DataSource.query.get(data_source.id))


class TestDataSourceListResourcePost(BaseTestCase):
    def test_returns_400_when_missing_fields(self):
        admin = self.factory.create_admin()
        rv = self.make_request("post", "/api/data_sources", user=admin)
        self.assertEqual(rv.status_code, 400)

        rv = self.make_request("post", "/api/data_sources", data={"name": "DS 1"}, user=admin)

        self.assertEqual(rv.status_code, 400)

    def test_returns_400_when_configuration_invalid(self):
        admin = self.factory.create_admin()
        rv = self.make_request(
            "post",
            "/api/data_sources",
            data={"name": "DS 1", "type": "pg", "options": {}},
            user=admin,
        )

        self.assertEqual(rv.status_code, 400)

    def test_creates_data_source(self):
        admin = self.factory.create_admin()
        rv = self.make_request(
            "post",
            "/api/data_sources",
            data={"name": "DS 1", "type": "pg", "options": {"dbname": "redash"}},
            user=admin,
        )

        self.assertEqual(rv.status_code, 200)

        self.assertIsNotNone(DataSource.query.get(rv.json["id"]))

    def test_creates_data_source_with_query_time_limit(self):
        admin = self.factory.create_admin()
        rv = self.make_request(
            "post",
            "/api/data_sources",
            data={"name": "DS 1", "type": "pg", "options": {"dbname": "redash"}, "query_time_limit": 30},
            user=admin,
        )

        self.assertEqual(rv.status_code, 200)
        self.assertEqual(DataSource.query.get(rv.json["id"]).query_time_limit, 30)


class TestDataSourcePausePost(BaseTestCase):
    def test_pauses_data_source(self):
        admin = self.factory.create_admin()
        rv = self.make_request(
            "post",
            "/api/data_sources/{}/pause".format(self.factory.data_source.id),
            user=admin,
        )
        self.assertEqual(rv.status_code, 200)
        self.assertEqual(DataSource.query.get(self.factory.data_source.id).paused, True)

    def test_pause_sets_reason(self):
        admin = self.factory.create_admin()
        rv = self.make_request(
            "post",
            "/api/data_sources/{}/pause".format(self.factory.data_source.id),
            user=admin,
            data={"reason": "testing"},
        )
        self.assertEqual(rv.status_code, 200)
        self.assertEqual(DataSource.query.get(self.factory.data_source.id).paused, True)
        self.assertEqual(DataSource.query.get(self.factory.data_source.id).pause_reason, "testing")

        rv = self.make_request(
            "post",
            "/api/data_sources/{}/pause?reason=test".format(self.factory.data_source.id),
            user=admin,
        )
        self.assertEqual(DataSource.query.get(self.factory.data_source.id).pause_reason, "test")

    def test_requires_admin(self):
        rv = self.make_request("post", "/api/data_sources/{}/pause".format(self.factory.data_source.id))
        self.assertEqual(rv.status_code, 403)


class TestDataSourcePauseDelete(BaseTestCase):
    def test_resumes_data_source(self):
        admin = self.factory.create_admin()
        self.factory.data_source.pause()
        rv = self.make_request(
            "delete",
            "/api/data_sources/{}/pause".format(self.factory.data_source.id),
            user=admin,
        )
        self.assertEqual(rv.status_code, 200)
        self.assertEqual(DataSource.query.get(self.factory.data_source.id).paused, False)

    def test_requires_admin(self):
        rv = self.make_request("delete", "/api/data_sources/{}/pause".format(self.factory.data_source.id))
        self.assertEqual(rv.status_code, 403)
