from unittest import TestCase
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError
from rq.exceptions import ShutDownImminentException

from redash.query_runner import InterruptException, JobTimeoutException
from redash.query_runner.cloudwatch_insights import CloudWatchInsights

QUERY = """
logGroupName: /ecs/app
startTime: 1
endTime: 2
queryString: fields @message
"""
RUNNING = {"status": "Running"}
COMPLETE = {
    "status": "Complete",
    "results": [[{"field": "@message", "value": "hello"}, {"field": "@ptr", "value": "abc"}]],
    "statistics": {"bytesScanned": 10.0},
}


def client_error(code, operation):
    return ClientError({"Error": {"Code": code, "Message": "message"}}, operation)


class TestCloudWatchInsightsRunQuery(TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.start_query.return_value = {"queryId": "query-id"}
        self.client.get_query_results.return_value = RUNNING

        boto3_client = patch("redash.query_runner.cloudwatch_insights.boto3.client", return_value=self.client)
        sleep = patch("redash.query_runner.cloudwatch_insights.time.sleep")
        self.boto3_client = boto3_client.start()
        self.sleep = sleep.start()
        self.addCleanup(boto3_client.stop)
        self.addCleanup(sleep.stop)

    def run_query(self):
        return CloudWatchInsights({"region": "us-east-1"}).run_query(QUERY, None)

    def assert_stopped_once(self):
        self.client.stop_query.assert_called_once_with(queryId="query-id")

    def test_does_not_stop_completed_query(self):
        self.client.get_query_results.side_effect = [RUNNING, COMPLETE]

        data, error = self.run_query()

        self.assertIsNone(error)
        self.assertEqual(data["rows"], [{"@message": "hello"}])
        self.client.stop_query.assert_not_called()

    def test_does_not_stop_completed_query_with_unexpected_response(self):
        self.client.get_query_results.return_value = {"status": "Complete"}

        with self.assertRaises(KeyError):
            self.run_query()

        self.client.stop_query.assert_not_called()

    def test_does_not_stop_query_that_already_ended(self):
        for status in ("Failed", "Timeout", "Cancelled"):
            with self.subTest(status=status):
                self.client.get_query_results.side_effect = [RUNNING, {"status": status}]

                with self.assertRaisesRegex(Exception, f"Execution Status: {status}"):
                    self.run_query()

                self.client.stop_query.assert_not_called()

    def test_does_not_stop_query_that_failed_to_start(self):
        self.client.start_query.side_effect = client_error("LimitExceededException", "StartQuery")

        with self.assertRaisesRegex(ClientError, "LimitExceededException"):
            self.run_query()

        self.client.stop_query.assert_not_called()

    def test_stops_query_with_unknown_status(self):
        self.client.get_query_results.return_value = {"status": "Unknown"}

        with self.assertRaisesRegex(Exception, "Execution Status: Unknown"):
            self.run_query()

        self.assert_stopped_once()

    def test_stops_query_on_timeout(self):
        with self.assertRaisesRegex(Exception, "Request exceeded timeout."):
            self.run_query()

        self.assert_stopped_once()

    def test_stops_query_on_poll_error(self):
        self.client.get_query_results.side_effect = [RUNNING, client_error("ThrottlingException", "GetQueryResults")]

        with self.assertRaisesRegex(ClientError, "ThrottlingException"):
            self.run_query()

        self.assert_stopped_once()

    def test_stops_query_when_job_is_interrupted(self):
        for exception in (InterruptException(), JobTimeoutException(), ShutDownImminentException("shutdown", {})):
            with self.subTest(exception=exception):
                self.client.stop_query.reset_mock()
                self.sleep.side_effect = exception

                with self.assertRaises(type(exception)):
                    self.run_query()

                self.assert_stopped_once()

    def test_failure_to_stop_is_logged_and_keeps_the_first_error(self):
        denied = client_error("AccessDeniedException", "StopQuery")
        shutdown = ShutDownImminentException("shutdown", {})
        for stop_error in (denied, InterruptException(), JobTimeoutException(), shutdown):
            with self.subTest(stop_error=stop_error):
                self.client.stop_query.reset_mock()
                self.client.stop_query.side_effect = stop_error

                with self.assertLogs("redash.query_runner.cloudwatch_insights", "WARNING") as logs:
                    with self.assertRaisesRegex(Exception, "Request exceeded timeout."):
                        self.run_query()

                self.assertIn("query-id", logs.output[0])
                self.assert_stopped_once()

    def test_stop_request_is_short_and_not_retried(self):
        with self.assertRaisesRegex(Exception, "Request exceeded timeout."):
            self.run_query()

        config = self.boto3_client.call_args.kwargs["config"]
        self.assertEqual(config.retries, {"total_max_attempts": 1})
        # The worker kills a job that is still running 15 seconds after its time limit.
        self.assertLess(config.connect_timeout + config.read_timeout, 15)
