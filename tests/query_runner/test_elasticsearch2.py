from unittest import TestCase, mock

from redash.query_runner.elasticsearch2 import (
    ElasticSearch2,
    XPackSQLElasticSearch,
)
from redash.utils.requests_session import requests_or_ssrf


class TestElasticSearch(TestCase):
    @mock.patch("redash.query_runner.requests_session.request")
    def test_run_query_returns_connection_error(self, request):
        request.side_effect = requests_or_ssrf.RequestException("Connection refused")
        runner = ElasticSearch2({"url": "https://elasticsearch.example.com"})

        data, error = runner.run_query('{"index": "logs"}', None)

        self.assertIsNone(data)
        self.assertEqual(error, "Connection refused")

    @mock.patch("redash.query_runner.requests_session.request")
    def test_run_query_preserves_http_error_with_invalid_json(self, request):
        response = request.return_value
        response.status_code = 503
        response.raise_for_status.side_effect = requests_or_ssrf.HTTPError("Service unavailable")
        response.json.side_effect = ValueError("HTML error page is not JSON")
        runner = ElasticSearch2({"url": "https://elasticsearch.example.com"})

        data, error = runner.run_query('{"index": "logs"}', None)

        self.assertIsNone(data)
        self.assertIn("Failed to execute query", error)
        response.json.assert_called_once_with()

    @mock.patch("redash.query_runner.requests_session.request")
    def test_run_query_preserves_elasticsearch_error_details(self, request):
        response = request.return_value
        response.status_code = 400
        response.raise_for_status.side_effect = requests_or_ssrf.HTTPError("Bad request")
        response.json.return_value = {"error": "Unknown field in query"}
        runner = ElasticSearch2({"url": "https://elasticsearch.example.com"})

        with self.assertRaisesRegex(Exception, "Unknown field in query"):
            runner.run_query('{"index": "logs"}', None)

    @mock.patch("redash.query_runner.requests_session.request")
    def test_run_query_preserves_http_error_without_elasticsearch_error(self, request):
        response = request.return_value
        response.status_code = 503
        response.raise_for_status.side_effect = requests_or_ssrf.HTTPError("Service unavailable")
        runner = ElasticSearch2({"url": "https://elasticsearch.example.com"})

        for body in ({"message": "Service unavailable"}, [], {"hits": {"hits": []}}):
            with self.subTest(body=body):
                response.json.return_value = body
                data, error = runner.run_query('{"index": "logs"}', None)
                self.assertIsNone(data)
                self.assertIn("Failed to execute query", error)

    @mock.patch("redash.query_runner.requests_session.request")
    def test_get_schema_preserves_connection_error(self, request):
        request.side_effect = requests_or_ssrf.RequestException("Connection refused")
        runner = ElasticSearch2({"url": "https://elasticsearch.example.com"})

        with self.assertRaisesRegex(Exception, "Connection refused"):
            runner.get_schema()

    @mock.patch("redash.query_runner.requests_session.request")
    def test_get_schema_does_not_parse_failed_http_response(self, request):
        response = request.return_value
        response.status_code = 503
        response.raise_for_status.side_effect = requests_or_ssrf.HTTPError("Service unavailable")
        response.json.side_effect = ValueError("HTML error page is not JSON")
        runner = ElasticSearch2({"url": "https://elasticsearch.example.com"})

        with self.assertRaisesRegex(Exception, "Failed to execute query"):
            runner.get_schema()
        response.json.assert_not_called()

    @mock.patch("redash.query_runner.requests_session.request")
    def test_run_query_parses_successful_response(self, request):
        response = request.return_value
        response.status_code = 200
        response.json.return_value = {"hits": {"hits": [{"_source": {"message": "hello"}}]}}
        runner = ElasticSearch2({"url": "https://elasticsearch.example.com"})

        data, error = runner.run_query('{"index": "logs"}', None)

        self.assertIsNone(error)
        self.assertEqual(data["rows"], [{"message": "hello"}])

    def test_parse_mappings(self):
        mapping_data = {
            "bank": {
                "mappings": {
                    "properties": {
                        "account_number": {"type": "long"},
                        "balance": {"type": "long"},
                        "city": {"fields": {"keyword": {"ignore_above": 256, "type": "keyword"}}, "type": "text"},
                        "geo": {"properties": {"lat": {"type": "long"}, "long": {"type": "long"}}},
                    }
                }
            }
        }
        expected = {
            "bank": {
                "account_number": "integer",
                "balance": "integer",
                "city": "string",
                "geo.lat": "integer",
                "geo.long": "integer",
            }
        }
        self.assertDictEqual(ElasticSearch2._parse_mappings(mapping_data), expected)

    def test_parse_aggregation(self):
        response = {
            "took": 3,
            "timed_out": False,
            "_shards": {"total": 1, "successful": 1, "skipped": 0, "failed": 0},
            "hits": {"total": {"value": 1001, "relation": "eq"}, "max_score": None, "hits": []},
            "aggregations": {
                "group_by_state": {
                    "doc_count_error_upper_bound": 0,
                    "sum_other_doc_count": 743,
                    "buckets": [
                        {"key": "TX", "doc_count": 30},
                        {"key": "MD", "doc_count": 28},
                        {"key": "ID", "doc_count": 27},
                    ],
                }
            },
        }
        expected = {
            "columns": [
                {"friendly_name": "group_by_state", "name": "group_by_state", "type": "string"},
                {"friendly_name": "group_by_state.doc_count", "name": "group_by_state.doc_count", "type": "integer"},
            ],
            "rows": [
                {
                    "group_by_state": "TX",
                    "group_by_state.doc_count": 30,
                },
                {
                    "group_by_state": "MD",
                    "group_by_state.doc_count": 28,
                },
                {
                    "group_by_state": "ID",
                    "group_by_state.doc_count": 27,
                },
            ],
        }
        fields = ["group_by_state", "group_by_state.doc_count"]
        self.assertDictEqual(ElasticSearch2._parse_results(fields, response), expected)

    def test_parse_sub_aggregation(self):
        response = {
            "took": 2,
            "timed_out": False,
            "_shards": {"total": 1, "successful": 1, "skipped": 0, "failed": 0},
            "hits": {"total": {"value": 1001, "relation": "eq"}, "max_score": None, "hits": []},
            "aggregations": {
                "group_by_state": {
                    "doc_count_error_upper_bound": -1,
                    "sum_other_doc_count": 828,
                    "buckets": [
                        {"key": "CO", "doc_count": 14, "average_balance": {"value": 32460.35714285714}},
                        {"key": "AZ", "doc_count": 14, "average_balance": {"value": 31634.785714285714}},
                    ],
                }
            },
        }
        expected = {
            "columns": [
                {"friendly_name": "group_by_state", "name": "group_by_state", "type": "string"},
                {
                    "friendly_name": "group_by_state.average_balance.value",
                    "name": "group_by_state.average_balance.value",
                    "type": "float",
                },
            ],
            "rows": [
                {
                    "group_by_state": "CO",
                    "group_by_state.average_balance.value": 32460.35714285714,
                },
                {
                    "group_by_state": "AZ",
                    "group_by_state.average_balance.value": 31634.785714285714,
                },
            ],
        }
        fields = ["group_by_state", "group_by_state.average_balance.value"]
        self.assertDictEqual(ElasticSearch2._parse_results(fields, response), expected)


class TestXPackSQL(TestCase):
    def test_parse_results(self):
        response = {
            "columns": [
                {"name": "account_number", "type": "long"},
                {"name": "firstname", "type": "text"},
                {"name": "geo.lat", "type": "long"},
                {"name": "geo.long", "type": "long"},
            ],
            "rows": [[1000, "Nicolas", 2423, 7654], [999, "Dorothy", None, None]],
        }
        expected = {
            "columns": [
                {"friendly_name": "account_number", "name": "account_number", "type": "integer"},
                {"friendly_name": "firstname", "name": "firstname", "type": "string"},
                {"friendly_name": "geo.lat", "name": "geo.lat", "type": "integer"},
                {"friendly_name": "geo.long", "name": "geo.long", "type": "integer"},
            ],
            "rows": [
                {"account_number": 1000, "firstname": "Nicolas", "geo.lat": 2423, "geo.long": 7654},
                {"account_number": 999, "firstname": "Dorothy", "geo.lat": None, "geo.long": None},
            ],
        }
        self.assertDictEqual(XPackSQLElasticSearch._parse_results(None, response), expected)


class TestElasticSearch2(TestCase):
    @mock.patch("redash.query_runner.elasticsearch2.ElasticSearch2.__init__", return_value=None)
    def test_build_query(self, mock_init):
        query_runner = ElasticSearch2()
        query_str = '{"index": "test_index", "result_fields": ["field1", "field2"]}'
        query_dict, url, result_fields = query_runner._build_query(query_str)
        self.assertEqual(query_dict, {})
        self.assertEqual(url, "/test_index/_search")
        self.assertEqual(result_fields, ["field1", "field2"])
