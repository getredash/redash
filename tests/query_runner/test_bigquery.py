import unittest
from base64 import b64encode
from unittest.mock import patch

from redash.query_runner.big_query import BigQuery
from redash.utils.configuration import ConfigurationContainer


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


class TestBigQueryAuthentication(unittest.TestCase):
    target = "reader@example.iam.gserviceaccount.com"
    scopes = ["https://www.googleapis.com/auth/bigquery", "https://www.googleapis.com/auth/drive"]

    def setUp(self):
        self.build = self.patch_runner("build")
        self.adc = self.patch_runner("google.auth.default")
        self.key_credentials = self.patch_runner("Credentials.from_service_account_info")
        self.impersonate = self.patch_runner("impersonated_credentials.Credentials")

    def patch_runner(self, name):
        patcher = patch("redash.query_runner.big_query." + name)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_json_key_does_not_require_adc(self):
        encoded = b64encode(b'{"type":"service_account"}').decode()
        BigQuery({"jsonKeyFile": encoded})._get_bigquery_service()
        self.key_credentials.assert_called_once_with({"type": "service_account"}, scopes=self.scopes)
        self.assertIs(self.build.call_args.kwargs["credentials"], self.key_credentials.return_value)
        self.adc.assert_not_called()
        self.impersonate.assert_not_called()

    def test_plain_adc_without_target(self):
        self.adc.return_value = (object(), "project")
        for config in ({}, {"impersonatedServiceAccount": ""}):
            with self.subTest(config=config):
                BigQuery(config)._get_bigquery_service()
                self.adc.assert_called_with(scopes=self.scopes)
                self.assertIs(self.build.call_args.kwargs["credentials"], self.adc.return_value[0])
        self.impersonate.assert_not_called()

    def test_adc_impersonates_each_data_source_account(self):
        source = object()
        self.adc.return_value = (source, "project")
        for target in (self.target, "another@example.iam.gserviceaccount.com"):
            with self.subTest(target=target):
                config = ConfigurationContainer(
                    {"projectId": "project", "impersonatedServiceAccount": target}, BigQuery.configuration_schema()
                )
                config.validate()
                BigQuery(config)._get_bigquery_service()
                self.adc.assert_called_with(scopes=["https://www.googleapis.com/auth/cloud-platform"])
                self.impersonate.assert_called_with(
                    source_credentials=source, target_principal=target, target_scopes=self.scopes
                )
                self.assertIs(self.build.call_args.kwargs["credentials"], self.impersonate.return_value)
        self.key_credentials.assert_not_called()

    def test_conflicting_credentials_are_rejected(self):
        options = {"projectId": "project", "jsonKeyFile": "--------", "impersonatedServiceAccount": self.target}
        self.assertFalse(ConfigurationContainer(options, BigQuery.configuration_schema()).is_valid())
        with self.assertRaisesRegex(ValueError, "JSON key"):
            BigQuery(options)._get_bigquery_service()
        self.adc.assert_not_called()
        self.build.assert_not_called()

    def test_invalid_target_is_rejected(self):
        for target in (" ", "not-an-email", "user@example.com"):
            config = {"projectId": "project", "impersonatedServiceAccount": target}
            self.assertFalse(ConfigurationContainer(config, BigQuery.configuration_schema()).is_valid())

    def test_impersonation_failure_does_not_fall_back_to_adc(self):
        self.adc.return_value = (object(), "project")
        self.impersonate.side_effect = ValueError("invalid target")
        with self.assertRaisesRegex(ValueError, "invalid target"):
            BigQuery({"impersonatedServiceAccount": self.target})._get_bigquery_service()
        self.build.assert_not_called()

    def test_migrate_saved_key_without_changing_unrelated_options(self):
        config = ConfigurationContainer(
            {"projectId": "project", "location": "US", "jsonKeyFile": "original"}, BigQuery.configuration_schema()
        )
        masked = config.to_dict(mask_secrets=True)
        config.update({**masked, "impersonatedServiceAccount": ""})
        self.assertEqual(config["jsonKeyFile"], "original")

        del masked["jsonKeyFile"]
        config.update({**masked, "impersonatedServiceAccount": self.target})
        self.assertNotIn("jsonKeyFile", config)
        self.assertEqual(config["impersonatedServiceAccount"], self.target)
        self.assertEqual(config["location"], "US")
