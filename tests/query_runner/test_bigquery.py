import unittest
from unittest import mock

from redash.query_runner.big_query import BigQuery


class TestBigQueryQueryRunner(unittest.TestCase):
    def test_annotate_query_with_use_query_annotation_option(self):
        query_runner = BigQuery({"useQueryAnnotation": True})

        self.assertTrue(query_runner.should_annotate_query)

        metadata = {
            "user_id": 42,
            "query_id": "adhoc",
            "Job ID": "12345678-1234-1234-1234-123456789abc",
            "Query Hash": "0123456789abcdef0123456789abcdef",
            "Scheduled": False,
        }

        query = "SELECT a FROM tbl"
        expect = (
            "/* user_id: 42, query_id: adhoc, "
            "Query Hash: 0123456789abcdef0123456789abcdef, "
            "Scheduled: False */ SELECT a FROM tbl"
        )

        self.assertEqual(query_runner.annotate_query(query, metadata), expect)

    def test_annotate_query_without_use_query_annotation_option(self):
        query_runner = BigQuery({"useQueryAnnotation": False})

        self.assertFalse(query_runner.should_annotate_query)

        metadata = {
            "user_id": 42,
            "query_id": "adhoc",
            "Job ID": "12345678-1234-1234-1234-123456789abc",
            "Query Hash": "0123456789abcdef0123456789abcdef",
            "Scheduled": False,
        }

        query = "SELECT a FROM tbl"
        expect = query

        self.assertEqual(query_runner.annotate_query(query, metadata), expect)

    def test_get_schema_marks_partition_and_clustering_columns(self):
        query_runner = BigQuery({"loadSchema": True, "projectId": "project"})
        datasets = [{"datasetReference": {"datasetId": "dataset"}, "location": "US"}]
        columns = {
            "rows": [
                {
                    "table_schema": "dataset",
                    "table_name": "orders",
                    "field_path": "order_date",
                    "data_type": "DATE",
                    "description": None,
                    "is_partitioning_column": "YES",
                    "clustering_ordinal_position": None,
                },
                {
                    "table_schema": "dataset",
                    "table_name": "orders",
                    "field_path": "customer_id",
                    "data_type": "INT64",
                    "description": None,
                    "is_partitioning_column": "NO",
                    "clustering_ordinal_position": 1,
                },
                {
                    "table_schema": "dataset",
                    "table_name": "orders",
                    "field_path": "address.city",
                    "data_type": "STRING",
                    "description": None,
                    "is_partitioning_column": None,
                    "clustering_ordinal_position": None,
                },
            ]
        }

        with mock.patch.object(query_runner, "_get_project_datasets", return_value=datasets), mock.patch.object(
            query_runner, "run_query", side_effect=[(columns, None), ({"rows": []}, None)]
        ) as run_query:
            schema = query_runner.get_schema()

        columns_query = run_query.call_args_list[0].args[0]
        self.assertIn("LEFT JOIN `dataset`.INFORMATION_SCHEMA.COLUMNS", columns_query)
        self.assertEqual(
            [(column["name"], column["type"]) for column in schema[0]["columns"]],
            [("order_date", "DATE · partition"), ("customer_id", "INT64 · cluster 1"), ("address.city", "STRING")],
        )
