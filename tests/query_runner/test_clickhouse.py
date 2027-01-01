import json
from unittest import TestCase
from unittest.mock import Mock, patch

from redash.query_runner import TYPE_INTEGER, TYPE_STRING
from redash.query_runner.clickhouse import (
    AGGREGATE_STATE_PLACEHOLDER,
    ClickHouse,
    split_multi_query,
)

split_multi_query_samples = [
    # Regular query
    ("SELECT 1", ["SELECT 1"]),
    # Multiple data queries inlined
    ("SELECT 1; SELECT 2;", ["SELECT 1", "SELECT 2"]),
    # Multiline data queries
    (
        """
SELECT 1;
SELECT 2;
""",
        ["SELECT 1", "SELECT 2"],
    ),
    # Commented data queries
    (
        """
-- First query single-line commentary
SELECT 1;

/**
 * Second query multi-line commentary
 */
SELECT 2;

-- Tail single-line commentary

/**
 * Tail multi-line commentary
 */
""",
        [
            "-- First query single-line commentary\nSELECT 1",
            "/**\n * Second query multi-line commentary\n */\nSELECT 2",
        ],
    ),
    # Should skip empty statements
    (
        """
;;;
;
SELECT 1;
""",
        ["SELECT 1"],
    ),
]


class TestClickHouseQueriesSplit(TestCase):
    def test_split(self):
        for sample in split_multi_query_samples:
            query, expected = sample

            self.assertEqual(split_multi_query(query), expected)


simple_query_response = {
    "meta": [
        {"name": "1", "type": "UInt8"},
    ],
    "data": [
        {"1": 1},
    ],
    "rows": 1,
    "statistics": {"elapsed": 0.0001278, "rows_read": 1, "bytes_read": 1},
}


aggregate_state_response = {
    "meta": [
        {"name": "bucket", "type": "String"},
        {"name": "total_state", "type": "AggregateFunction(sum, UInt64)"},
        {"name": "users_state", "type": "AggregateFunction(uniq, String)"},
        {"name": "states", "type": "Array(AggregateFunction(sum, UInt64))"},
        {"name": "simple", "type": "SimpleAggregateFunction(max, String)"},
    ],
    "data": [
        {
            "bucket": "alpha",
            "total_state": "<\u0000\u0000",
            "users_state": "\u0002\ufffd\u04db",
            "states": ["<\u0000"],
            "simple": "x",
        },
        {
            "bucket": "beta",
            "total_state": "\u000f\u0000",
            "users_state": "\u0002\ufffd\u000b",
            "states": ["\u000f\u0000"],
            "simple": "y",
        },
    ],
    "totals": {"bucket": "", "total_state": "K\u0000", "users_state": "\u0004\ufffd", "states": [], "simple": "y"},
    "rows": 2,
}


class TestClickHouse(TestCase):
    def test_get_tables_excludes_inner_tables(self):
        query_runner = ClickHouse({"url": "http://clickhouse:8123", "dbname": "default"})
        query_runner.run_query = Mock(
            return_value=(
                {
                    "rows": [
                        {"database": "analytics", "table": "events", "name": "id", "data_type": "UInt64"},
                        {"database": "analytics", "table": "events", "name": "name", "data_type": "String"},
                    ]
                },
                None,
            )
        )
        schema = {}

        query_runner._get_tables(schema)

        query, user = query_runner.run_query.call_args.args
        self.assertIn("AND NOT startsWith(table, '.inner_id.')", query)
        self.assertIsNone(user)
        self.assertEqual(
            schema,
            {
                "analytics.events": {
                    "name": "analytics.events",
                    "columns": [
                        {"name": "id", "type": "UInt64"},
                        {"name": "name", "type": "String"},
                    ],
                },
            },
        )

    @patch("requests.post")
    def test_send_single_query(self, post_request):
        query_runner = ClickHouse({"url": "http://clickhouse:8123", "dbname": "system", "timeout": 60})

        response = Mock()
        response.status_code = 200
        response.text = json.dumps(simple_query_response)
        response.json.return_value = simple_query_response
        post_request.return_value = response

        data, error = query_runner.run_query("SELECT 1", None)

        self.assertIsNone(error)
        self.assertEqual(
            data,
            {
                "columns": [
                    {"name": "1", "friendly_name": "1", "type": TYPE_INTEGER},
                ],
                "rows": [
                    {"1": 1},
                ],
            },
        )

        (url,), kwargs = post_request.call_args
        self.assertEqual(url, "http://clickhouse:8123")
        self.assertEqual(kwargs["data"], b"SELECT 1\nFORMAT JSON")
        self.assertEqual(
            kwargs["params"],
            {
                "user": "default",
                "password": "",
                "database": "system",
                "default_format": "JSON",
            },
        )
        self.assertEqual(kwargs["timeout"], 60)

    @patch("requests.post")
    def test_send_multi_query(self, post_request):
        query_runner = ClickHouse({"url": "http://clickhouse:8123", "dbname": "system", "timeout": 60})

        create_table_response = Mock()
        create_table_response.status_code = 200
        create_table_response.text = ""

        select_response = Mock()
        select_response.status_code = 200
        select_response.text = json.dumps(simple_query_response)
        select_response.json.return_value = simple_query_response

        post_request.side_effect = [create_table_response, select_response]

        data, error = query_runner.run_query(
            """
CREATE
TEMPORARY TABLE test AS
SELECT 1;
SELECT * FROM test;
        """,
            None,
        )

        self.assertIsNone(error)
        self.assertEqual(
            data,
            {
                "columns": [
                    {"name": "1", "friendly_name": "1", "type": TYPE_INTEGER},
                ],
                "rows": [
                    {"1": 1},
                ],
            },
        )

        (url,), kwargs = post_request.call_args_list[0]
        self.assertEqual(url, "http://clickhouse:8123")
        self.assertEqual(
            kwargs["data"],
            b"""CREATE
TEMPORARY TABLE test AS
SELECT 1
FORMAT JSON""",
        )
        self.assert_session_params(kwargs, expected_check="0", expected_timeout=60)

        session_id = kwargs["params"]["session_id"]

        (url,), kwargs = post_request.call_args_list[1]
        self.assertEqual(url, "http://clickhouse:8123")
        self.assertEqual(
            kwargs["data"],
            b"""SELECT * FROM test
FORMAT JSON""",
        )

        self.assert_session_params(kwargs, expected_check="1", expected_timeout=60, expected_id=session_id)

    @patch("requests.post")
    def test_aggregate_function_state_is_replaced(self, post_request):
        query_runner = ClickHouse({"url": "http://clickhouse:8123", "dbname": "system", "timeout": 60})

        response = Mock()
        response.status_code = 200
        response.text = json.dumps(aggregate_state_response)
        response.json.return_value = json.loads(json.dumps(aggregate_state_response))
        post_request.return_value = response

        data, error = query_runner.run_query("SELECT * FROM aggregate_states WITH TOTALS", None)

        self.assertIsNone(error)
        self.assertEqual(
            data["columns"],
            [
                {"name": "bucket", "friendly_name": "bucket", "type": TYPE_STRING},
                {"name": "total_state", "friendly_name": "total_state", "type": TYPE_STRING},
                {"name": "users_state", "friendly_name": "users_state", "type": TYPE_STRING},
                {"name": "states", "friendly_name": "states", "type": TYPE_STRING},
                {"name": "simple", "friendly_name": "simple", "type": TYPE_STRING},
            ],
        )
        self.assertEqual(
            data["rows"],
            [
                {
                    "bucket": "alpha",
                    "total_state": AGGREGATE_STATE_PLACEHOLDER,
                    "users_state": AGGREGATE_STATE_PLACEHOLDER,
                    "states": AGGREGATE_STATE_PLACEHOLDER,
                    "simple": "x",
                },
                {
                    "bucket": "beta",
                    "total_state": AGGREGATE_STATE_PLACEHOLDER,
                    "users_state": AGGREGATE_STATE_PLACEHOLDER,
                    "states": AGGREGATE_STATE_PLACEHOLDER,
                    "simple": "y",
                },
                {
                    "bucket": "Total",
                    "total_state": AGGREGATE_STATE_PLACEHOLDER,
                    "users_state": AGGREGATE_STATE_PLACEHOLDER,
                    "states": AGGREGATE_STATE_PLACEHOLDER,
                    "simple": "Total",
                },
            ],
        )

    def assert_session_params(self, kwargs, expected_check, expected_timeout, expected_id=None):
        self.assertEqual(kwargs["params"]["session_check"], expected_check)
        self.assertEqual(kwargs["params"]["session_timeout"], expected_timeout)

        session_id = kwargs["params"]["session_id"]
        self.assertRegex(session_id, r"redash_[a-f0-9]+")

        if expected_id:
            self.assertEqual(kwargs["params"]["session_id"], session_id)
