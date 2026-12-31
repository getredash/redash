import datetime
import decimal
import sqlite3
from unittest import TestCase

import mock
import pytest

from redash.query_runner.query_results import (
    CreateTableError,
    PermissionError,
    Results,
    _load_query,
    _without_comments,
    create_table,
    extract_cached_query_ids,
    extract_query_ids,
    extract_query_params,
    fix_column_name,
    get_query_results,
    prepare_parameterized_query,
)
from tests import BaseTestCase


class TestExtractQueryIds(TestCase):
    def test_works_with_simple_query(self):
        query = "SELECT 1"
        self.assertEqual([], extract_query_ids(query))

    def test_finds_queries_to_load(self):
        query = "SELECT * FROM query_123"
        self.assertEqual([123], extract_query_ids(query))

    def test_finds_queries_in_joins(self):
        query = "SELECT * FROM query_123 JOIN query_4566"
        self.assertEqual([123, 4566], extract_query_ids(query))

    def test_finds_queries_with_whitespace_characters(self):
        query = "SELECT * FROM    query_123 a JOIN\tquery_4566 b ON a.id=b.parent_id JOIN\r\nquery_78 c ON b.id=c.parent_id"
        self.assertEqual([123, 4566, 78], extract_query_ids(query))

    def test_ignores_commented_out_queries(self):
        query = "SELECT *\n-- FROM query_123\nFROM query_124"
        self.assertEqual([124], extract_query_ids(query))

    def test_unclosed_tokens_consume_the_rest_of_the_input(self):
        for prefix in ("SELECT [[", "FROM param_query_1_{name=param_query_2_{"):
            query = prefix + "-- FROM query_1"
            self.assertEqual(query, _without_comments(query))

    def test_comments_between_tokens_act_as_whitespace(self):
        query = "SELECT '--' FROM/* source */query_1 JOIN -- second source\nquery_2"
        self.assertEqual([1, 2], extract_query_ids(query))


class TestResults(TestCase):
    @mock.patch("redash.query_runner.query_results.get_query_results")
    def test_only_loads_active_queries(self, load):
        load.return_value = {"columns": [{"name": "id"}], "rows": [{"id": 42}]}
        query = """
            SELECT '/*' AS marker, id FROM param_query_1_{name=a--b}
            /* JOIN cached_query_2
               JOIN param_query_3_{name=c} */
            -- JOIN query_4
        """
        result, error = Results({}).run_query(query, None)

        self.assertIsNone(error)
        self.assertEqual([{"marker": "/*", "id": 42}], result["rows"])
        load.assert_called_once_with(None, "1", False, "name=a--b")


class TestCreateTable(TestCase):
    def test_creates_table_with_colons_in_column_name(self):
        connection = sqlite3.connect(":memory:")
        results = {
            "columns": [{"name": "ga:newUsers"}, {"name": "test2"}],
            "rows": [{"ga:newUsers": 123, "test2": 2}],
        }
        table_name = "query_123"
        create_table(connection, table_name, results)
        connection.execute("SELECT 1 FROM query_123")

    def test_creates_table_with_double_quotes_in_column_name(self):
        connection = sqlite3.connect(":memory:")
        results = {
            "columns": [{"name": "ga:newUsers"}, {"name": '"test2"'}],
            "rows": [{"ga:newUsers": 123, '"test2"': 2}],
        }
        table_name = "query_123"
        create_table(connection, table_name, results)
        connection.execute("SELECT 1 FROM query_123")

    def test_creates_table(self):
        connection = sqlite3.connect(":memory:")
        results = {"columns": [{"name": "test1"}, {"name": "test2"}], "rows": []}
        table_name = "query_123"
        create_table(connection, table_name, results)
        connection.execute("SELECT 1 FROM query_123")

    def test_creates_table_with_missing_columns(self):
        connection = sqlite3.connect(":memory:")
        results = {
            "columns": [{"name": "test1"}, {"name": "test2"}],
            "rows": [{"test1": 1, "test2": 2}, {"test1": 3}],
        }
        table_name = "query_123"
        create_table(connection, table_name, results)
        connection.execute("SELECT 1 FROM query_123")

    def test_creates_table_with_spaces_in_column_name(self):
        connection = sqlite3.connect(":memory:")
        results = {
            "columns": [{"name": "two words"}, {"name": "test2"}],
            "rows": [{"two words": 1, "test2": 2}, {"test1": 3}],
        }
        table_name = "query_123"
        create_table(connection, table_name, results)
        connection.execute("SELECT 1 FROM query_123")

    def test_creates_table_with_dashes_in_column_name(self):
        connection = sqlite3.connect(":memory:")
        results = {
            "columns": [{"name": "two-words"}, {"name": "test2"}],
            "rows": [{"two-words": 1, "test2": 2}],
        }
        table_name = "query_123"
        create_table(connection, table_name, results)
        connection.execute("SELECT 1 FROM query_123")
        connection.execute('SELECT "two-words" FROM query_123')

    def test_creates_table_with_non_ascii_in_column_name(self):
        connection = sqlite3.connect(":memory:")
        results = {
            "columns": [{"name": "\xe4"}, {"name": "test2"}],
            "rows": [{"\xe4": 1, "test2": 2}],
        }
        table_name = "query_123"
        create_table(connection, table_name, results)
        connection.execute("SELECT 1 FROM query_123")

    def test_creates_table_with_decimal_and_timedelta_in_column_value(self):
        connection = sqlite3.connect(":memory:")
        results = {
            "columns": [{"name": "test1"}, {"name": "test2"}, {"name": "test3"}],
            "rows": [{"test1": 1, "test2": decimal.Decimal(2), "test3": datetime.timedelta(seconds=3)}],
        }
        table_name = "query_123"
        create_table(connection, table_name, results)
        connection.execute("SELECT 1 FROM query_123")

    def test_shows_meaningful_error_on_failure_to_create_table(self):
        connection = sqlite3.connect(":memory:")
        results = {"columns": [], "rows": []}
        table_name = "query_123"
        with pytest.raises(CreateTableError):
            create_table(connection, table_name, results)

    def test_loads_results(self):
        connection = sqlite3.connect(":memory:")
        rows = [{"test1": 1, "test2": "test"}, {"test1": 2, "test2": "test2"}]
        results = {"columns": [{"name": "test1"}, {"name": "test2"}], "rows": rows}
        table_name = "query_123"
        create_table(connection, table_name, results)
        self.assertEqual(len(list(connection.execute("SELECT * FROM query_123"))), 2)

    def test_loads_list_and_dict_results(self):
        connection = sqlite3.connect(":memory:")
        rows = [{"test1": [1, 2, 3]}, {"test2": {"a": "b"}}]
        results = {"columns": [{"name": "test1"}, {"name": "test2"}], "rows": rows}
        table_name = "query_123"
        create_table(connection, table_name, results)
        self.assertEqual(len(list(connection.execute("SELECT * FROM query_123"))), 2)


class TestGetQuery(BaseTestCase):
    # test query from different account
    def test_raises_exception_for_query_from_different_account(self):
        query = self.factory.create_query()
        user = self.factory.create_user(org=self.factory.create_org())

        self.assertRaises(PermissionError, lambda: _load_query(user, query.id))

    def test_raises_exception_for_query_with_different_groups(self):
        ds = self.factory.create_data_source(group=self.factory.create_group())
        query = self.factory.create_query(data_source=ds)
        user = self.factory.create_user()

        self.assertRaises(PermissionError, lambda: _load_query(user, query.id))

    def test_returns_query(self):
        query = self.factory.create_query()
        user = self.factory.create_user()

        loaded = _load_query(user, query.id)
        self.assertEqual(query, loaded)

    def test_returns_query_when_user_has_view_only_access(self):
        ds = self.factory.create_data_source(group=self.factory.org.default_group, view_only=True)
        query = self.factory.create_query(data_source=ds)
        user = self.factory.create_user()

        loaded = _load_query(user, query.id)
        self.assertEqual(query, loaded)


class TestExtractCachedQueryIds(TestCase):
    def test_works_with_simple_query(self):
        query = "SELECT 1"
        self.assertEqual([], extract_cached_query_ids(query))

    def test_finds_queries_to_load(self):
        query = "SELECT * FROM cached_query_123"
        self.assertEqual([123], extract_cached_query_ids(query))

    def test_finds_queries_in_joins(self):
        query = "SELECT * FROM cached_query_123 JOIN cached_query_4566"
        self.assertEqual([123, 4566], extract_cached_query_ids(query))

    def test_finds_queries_with_whitespace_characters(self):
        query = "SELECT * FROM    cached_query_123 a JOIN\tcached_query_4566 b ON a.id=b.parent_id JOIN\r\ncached_query_78 c ON b.id=c.parent_id"
        self.assertEqual([123, 4566, 78], extract_cached_query_ids(query))


class TestExtractParamQueryIds(TestCase):
    def test_works_with_simple_query(self):
        query = "SELECT 1"
        self.assertEqual([], extract_query_params(query))

    def test_ignores_non_param_queries(self):
        query = "SELECT * FROM query_123"
        self.assertEqual([], extract_query_params(query))

    def test_ignores_cached_queries_to_load(self):
        query = "SELECT * FROM cached_query_123"
        self.assertEqual([], extract_query_params(query))

    def test_finds_queries_to_load(self):
        query = "SELECT * FROM param_query_123_{token=test}"
        self.assertEqual([("123", "token=test")], extract_query_params(query))

    def test_finds_queries_in_joins(self):
        query = "SELECT * FROM param_query_123_{token1=test1} JOIN param_query_456_{token2=test2}"
        self.assertEqual([("123", "token1=test1"), ("456", "token2=test2")], extract_query_params(query))


class TestPrepareParameterizedQuery(TestCase):
    def test_param_query_replacement(self):
        result = prepare_parameterized_query("SELECT * FROM param_query_123_{token=test}", [("123", "token=test")])
        self.assertEqual("SELECT * FROM query_123_1c5f1acad40f99b968836273d74baa89", result)


class TestFixColumnName(TestCase):
    def test_fix_column_name(self):
        self.assertEqual('"a_b_c_d"', fix_column_name("a:b.c d"))


class TestGetQueryResult(BaseTestCase):
    def test_cached_query_result(self):
        query_result = self.factory.create_query_result()
        query = self.factory.create_query(latest_query_data=query_result)

        self.assertEqual(query_result.data, get_query_results(self.factory.user, query.id, True))

    def test_non_cached_query_result(self):
        query_result = self.factory.create_query_result()
        query = self.factory.create_query(latest_query_data=query_result)

        from redash.query_runner.pg import PostgreSQL

        with mock.patch.object(PostgreSQL, "run_query") as qr:
            query_result_data = {"columns": [], "rows": []}
            qr.return_value = (query_result_data, None)
            self.assertEqual(query_result_data, get_query_results(self.factory.user, query.id, False))

    def test_parameterized_query_applies_via_parameterized_query(self):
        """Parameters are applied using ParameterizedQuery which validates against schema."""
        query = self.factory.create_query(
            query_text="SELECT {{val}}",
            options={"parameters": [{"name": "val", "type": "number", "title": "val"}]},
        )

        from redash.query_runner.pg import PostgreSQL

        with mock.patch.object(PostgreSQL, "run_query") as qr:
            query_result_data = {"columns": [], "rows": []}
            qr.return_value = (query_result_data, None)
            get_query_results(self.factory.user, query.id, False, "val=42")
            qr.assert_called_once()
            executed_query = qr.call_args[0][0]
            self.assertEqual("SELECT 42", executed_query)

    def test_parameterized_query_rejects_invalid_params(self):
        """Parameters that don't match the schema are rejected."""
        from redash.models.parameterized_query import InvalidParameterError

        query = self.factory.create_query(
            query_text="SELECT {{val}}",
            options={"parameters": [{"name": "val", "type": "number", "title": "val"}]},
        )

        with self.assertRaises(InvalidParameterError):
            get_query_results(self.factory.user, query.id, False, "val=1 UNION SELECT version()")

    def test_parameterized_query_blocks_view_only_user_with_text_params(self):
        """View-only users cannot use queries with text parameters."""
        ds = self.factory.create_data_source(group=self.factory.org.default_group, view_only=True)
        query = self.factory.create_query(
            data_source=ds,
            query_text="SELECT {{val}}",
            options={"parameters": [{"name": "val", "type": "text", "title": "val"}]},
        )
        user = self.factory.create_user()

        with self.assertRaises(PermissionError):
            get_query_results(user, query.id, False, "val=test")

    def test_parameterized_query_allows_full_access_user_with_text_params(self):
        """Users with full access can use queries with text parameters."""
        query = self.factory.create_query(
            query_text="SELECT {{val}}",
            options={"parameters": [{"name": "val", "type": "text", "title": "val"}]},
        )

        from redash.query_runner.pg import PostgreSQL

        with mock.patch.object(PostgreSQL, "run_query") as qr:
            query_result_data = {"columns": [], "rows": []}
            qr.return_value = (query_result_data, None)
            get_query_results(self.factory.user, query.id, False, "val=test")
            qr.assert_called_once()
