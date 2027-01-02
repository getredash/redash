from unittest import TestCase, mock

from botocore.credentials import Credentials

from redash.query_runner.amazon_elasticsearch import AmazonElasticsearchService
from redash.query_runner.elasticsearch2 import ElasticSearch2


class TestAmazonElasticsearch(TestCase):
    def setUp(self):
        self.configuration = {
            "server": "https://search-example.us-east-1.es.amazonaws.com",
            "region": "us-east-1",
            "access_key": "test-access-key",
            "secret_key": "test-secret-key",
        }
        patcher = mock.patch("redash.query_runner.requests_session.request")
        self.request = patcher.start()
        self.addCleanup(patcher.stop)
        self.request.return_value.status_code = 200

    def test_connection_uses_saved_endpoint_and_aws_auth(self):
        runner = AmazonElasticsearchService(self.configuration)
        runner.test_connection()
        self.request.assert_called_once_with(
            "get",
            self.configuration["server"] + "/_cluster/health",
            auth=runner.get_auth(),
            headers={"Accept": "application/json"},
        )
        self.assertNotIn("url", self.configuration)

    def test_query_uses_saved_endpoint(self):
        runner = AmazonElasticsearchService(self.configuration)
        self.request.return_value.json.return_value = {"hits": {"hits": []}}
        data, error = runner.run_query('{"index": "logs", "query": {"match_all": {}}}', None)
        self.assertIsNone(error)
        self.assertEqual(data, {"columns": [], "rows": []})
        self.request.assert_called_once_with(
            "post",
            self.configuration["server"] + "/logs/_search",
            auth=runner.get_auth(),
            headers={"Accept": "application/json"},
            json={"query": {"match_all": {}}},
        )

    def test_schema_uses_saved_endpoint(self):
        runner = AmazonElasticsearchService(self.configuration)
        self.request.return_value.json.return_value = {}
        self.assertEqual(runner.get_schema(), [])
        self.assertEqual(self.request.call_args.args[1], self.configuration["server"] + "/_mappings")

    @mock.patch("redash.query_runner.amazon_elasticsearch.credentials.get_credentials")
    def test_iam_profile_uses_saved_endpoint(self, get_credentials):
        get_credentials.return_value = Credentials("profile-key", "profile-secret", "profile-token")
        configuration = {
            "server": self.configuration["server"],
            "region": "us-east-1",
            "use_aws_iam_profile": True,
        }
        runner = AmazonElasticsearchService(configuration)
        runner.test_connection()
        get_credentials.assert_called_once()
        self.assertEqual(self.request.call_args.args[1], configuration["server"] + "/_cluster/health")
        self.assertIs(self.request.call_args.kwargs["auth"], runner.get_auth())

    def test_standard_elasticsearch_keeps_url_configuration(self):
        runner = ElasticSearch2({"url": "https://elasticsearch.example.com"})
        runner.test_connection()
        self.assertEqual(self.request.call_args.args[1], "https://elasticsearch.example.com/_cluster/health")
