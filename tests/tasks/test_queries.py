from mock import Mock, patch
from rq.exceptions import NoSuchJobError

from redash import models, rq_redis_connection
from redash.query_runner.pg import PostgreSQL
from redash.tasks import Job
from redash.tasks.queries.execution import (
    QueryExecutionError,
    enqueue_query,
    execute_query,
)
from tests import BaseTestCase


def fetch_job(*args, **kwargs):
    if any(args):
        job_id = args[0] if isinstance(args[0], str) else args[0].id
    else:
        job_id = create_job().id

    result = Mock()
    result.id = job_id
    result.is_cancelled = False

    return result


def create_job(*args, **kwargs):
    return Job(connection=rq_redis_connection)


@patch("redash.tasks.queries.execution.Job.fetch", side_effect=fetch_job)
@patch("redash.tasks.queries.execution.Queue.enqueue", side_effect=create_job)
class TestEnqueueTask(BaseTestCase):
    def _job_timeout(self, enqueue, data_source_limit, global_limit):
        query = self.factory.create_query(query_text="select %s, %s" % (data_source_limit, global_limit))
        query.data_source.query_time_limit = data_source_limit
        enqueue.reset_mock()
        with patch("redash.settings.ADHOC_QUERY_TIME_LIMIT", global_limit):
            enqueue_query(
                query.query_text,
                query.data_source,
                query.user_id,
                False,
                None,
                {"Username": "x", "query_id": query.id},
            )
        return enqueue.call_args.kwargs["job_timeout"]

    def test_data_source_time_limit_applies_when_no_global_limit(self, enqueue, _):
        self.assertEqual(self._job_timeout(enqueue, 30, -1), 30)

    def test_data_source_time_limit_cannot_loosen_global_limit(self, enqueue, _):
        self.assertEqual(self._job_timeout(enqueue, 300, 60), 60)
        self.assertEqual(self._job_timeout(enqueue, 10, 60), 10)

    def test_no_data_source_time_limit_keeps_global_limit(self, enqueue, _):
        self.assertEqual(self._job_timeout(enqueue, None, 60), 60)
        self.assertEqual(self._job_timeout(enqueue, None, -1), -1)

    def test_multiple_enqueue_of_same_query(self, enqueue, _):
        query = self.factory.create_query()

        enqueue_query(
            query.query_text,
            query.data_source,
            query.user_id,
            False,
            query,
            {"Username": "Arik", "query_id": query.id},
        )
        enqueue_query(
            query.query_text,
            query.data_source,
            query.user_id,
            False,
            query,
            {"Username": "Arik", "query_id": query.id},
        )
        enqueue_query(
            query.query_text,
            query.data_source,
            query.user_id,
            False,
            query,
            {"Username": "Arik", "query_id": query.id},
        )

        self.assertEqual(1, enqueue.call_count)

    def test_multiple_enqueue_of_expired_job(self, enqueue, fetch_job):
        query = self.factory.create_query()

        enqueue_query(
            query.query_text,
            query.data_source,
            query.user_id,
            False,
            query,
            {"Username": "Arik", "query_id": query.id},
        )

        # "expire" the previous job
        fetch_job.side_effect = NoSuchJobError

        enqueue_query(
            query.query_text,
            query.data_source,
            query.user_id,
            False,
            query,
            {"Username": "Arik", "query_id": query.id},
        )

        self.assertEqual(2, enqueue.call_count)

    def test_reenqueue_during_job_cancellation(self, enqueue, my_fetch_job):
        query = self.factory.create_query()

        enqueue_query(
            query.query_text,
            query.data_source,
            query.user_id,
            False,
            query,
            {"Username": "Arik", "query_id": query.id},
        )

        # "cancel" the previous job
        def cancel_job(*args, **kwargs):
            job = fetch_job(*args, **kwargs)
            job.is_cancelled = True
            return job

        my_fetch_job.side_effect = cancel_job

        enqueue_query(
            query.query_text,
            query.data_source,
            query.user_id,
            False,
            query,
            {"Username": "Arik", "query_id": query.id},
        )

        self.assertEqual(2, enqueue.call_count)

    @patch("redash.settings.dynamic_settings.query_time_limit", return_value=60)
    def test_limits_query_time(self, _, enqueue, __):
        query = self.factory.create_query()

        enqueue_query(
            query.query_text,
            query.data_source,
            query.user_id,
            False,
            query,
            {"Username": "Arik", "query_id": query.id},
        )

        _, kwargs = enqueue.call_args
        self.assertEqual(60, kwargs.get("job_timeout"))

    def test_multiple_enqueue_of_different_query(self, enqueue, _):
        query = self.factory.create_query()

        enqueue_query(
            query.query_text,
            query.data_source,
            query.user_id,
            False,
            None,
            {"Username": "Arik", "query_id": query.id},
        )
        enqueue_query(
            query.query_text + "2",
            query.data_source,
            query.user_id,
            False,
            None,
            {"Username": "Arik", "query_id": query.id},
        )
        enqueue_query(
            query.query_text + "3",
            query.data_source,
            query.user_id,
            False,
            None,
            {"Username": "Arik", "query_id": query.id},
        )

        self.assertEqual(3, enqueue.call_count)


@patch("redash.tasks.queries.execution.get_current_job", side_effect=fetch_job)
class QueryExecutorTests(BaseTestCase):
    def test_legacy_api_job_uses_query_identity_label(self, _):
        query = self.factory.create_query(query_text="SELECT 1")
        api_key = query.api_key
        with patch.object(PostgreSQL, "run_query", return_value=({"columns": [], "rows": []}, None)) as runner:
            execute_query(
                query.query_text,
                query.data_source.id,
                {"query_id": query.id},
                user_id=api_key,
                is_api_key=True,
            )
        sql = runner.call_args[0][0]
        self.assertIn("user_id: <ApiKey: Query {}>".format(query.id), sql)

    def test_preserves_provided_api_identity_label(self, _):
        query = self.factory.create_query(query_text="SELECT 1")
        identity = "<ApiKey: 9>"
        with patch.object(PostgreSQL, "run_query", return_value=({"columns": [], "rows": []}, None)) as runner:
            execute_query(
                query.query_text,
                query.data_source.id,
                {"query_id": query.id, "user_id": identity},
                user_id=query.api_key,
                is_api_key=True,
            )
        self.assertIn("user_id: {}".format(identity), runner.call_args[0][0])

    def test_success(self, _):
        """
        ``execute_query`` invokes the query runner and stores a query result.
        """
        with patch.object(PostgreSQL, "run_query") as qr:
            query_result_data = {"columns": [], "rows": []}
            qr.return_value = (query_result_data, None)
            result_id = execute_query("SELECT 1, 2", self.factory.data_source.id, {})
            self.assertEqual(1, qr.call_count)
            result = models.QueryResult.query.get(result_id)
            self.assertEqual(result.data, query_result_data)

    def test_success_scheduled(self, _):
        """
        Scheduled queries remember their latest results.
        """
        q = self.factory.create_query(query_text="SELECT 1, 2", schedule={"interval": 300})
        with patch.object(PostgreSQL, "run_query") as qr:
            qr.return_value = (
                {
                    "columns": [
                        {"name": "_col0", "friendly_name": "_col0", "type": "integer"},
                        {"name": "_col1", "friendly_name": "_col1", "type": "integer"},
                    ],
                    "rows": [{"_col0": 1, "_col1": 2}],
                },
                None,
            )
            result_id = execute_query(
                "SELECT 1, 2",
                self.factory.data_source.id,
                {"query_id": q.id},
                scheduled_query_id=q.id,
            )
            q = models.Query.get_by_id(q.id)
            self.assertEqual(q.schedule_failures, 0)
            result = models.QueryResult.query.get(result_id)
            self.assertEqual(q.latest_query_data, result)

    def test_failure_scheduled(self, _):
        """
        Scheduled queries that fail have their failure recorded.
        """
        q = self.factory.create_query(query_text="SELECT 1, 2", schedule={"interval": 300})
        with patch.object(PostgreSQL, "run_query") as qr:
            qr.side_effect = ValueError("broken")

            result = execute_query(
                "SELECT 1, 2",
                self.factory.data_source.id,
                {"query_id": q.id},
                scheduled_query_id=q.id,
            )
            self.assertTrue(isinstance(result, QueryExecutionError))
            q = models.Query.get_by_id(q.id)
            self.assertEqual(q.schedule_failures, 1)

            result = execute_query(
                "SELECT 1, 2",
                self.factory.data_source.id,
                {"query_id": q.id},
                scheduled_query_id=q.id,
            )
            self.assertTrue(isinstance(result, QueryExecutionError))
            q = models.Query.get_by_id(q.id)
            self.assertEqual(q.schedule_failures, 2)

    def test_success_after_failure(self, _):
        """
        Query execution success resets the failure counter.
        """
        q = self.factory.create_query(query_text="SELECT 1, 2", schedule={"interval": 300})
        with patch.object(PostgreSQL, "run_query") as qr:
            qr.side_effect = ValueError("broken")
            result = execute_query(
                "SELECT 1, 2",
                self.factory.data_source.id,
                {"query_id": q.id},
                scheduled_query_id=q.id,
            )
            self.assertTrue(isinstance(result, QueryExecutionError))
            q = models.Query.get_by_id(q.id)
            self.assertEqual(q.schedule_failures, 1)

        with patch.object(PostgreSQL, "run_query") as qr:
            qr.return_value = (
                {
                    "columns": [
                        {"name": "_col0", "friendly_name": "_col0", "type": "integer"},
                        {"name": "_col1", "friendly_name": "_col1", "type": "integer"},
                    ],
                    "rows": [{"_col0": 1, "_col1": 2}],
                },
                None,
            )
            execute_query(
                "SELECT 1, 2",
                self.factory.data_source.id,
                {"query_id": q.id},
                scheduled_query_id=q.id,
            )
            q = models.Query.get_by_id(q.id)
            self.assertEqual(q.schedule_failures, 0)

    def test_adhoc_success_after_scheduled_failure(self, _):
        """
        Query execution success resets the failure counter, even if it runs as an adhoc query.
        """
        q = self.factory.create_query(query_text="SELECT 1, 2", schedule={"interval": 300})
        with patch.object(PostgreSQL, "run_query") as qr:
            qr.side_effect = ValueError("broken")
            result = execute_query(
                "SELECT 1, 2",
                self.factory.data_source.id,
                {"query_id": q.id},
                scheduled_query_id=q.id,
                user_id=self.factory.user.id,
            )
            self.assertTrue(isinstance(result, QueryExecutionError))
            q = models.Query.get_by_id(q.id)
            self.assertEqual(q.schedule_failures, 1)

        with patch.object(PostgreSQL, "run_query") as qr:
            qr.return_value = (
                {
                    "columns": [
                        {"name": "_col0", "friendly_name": "_col0", "type": "integer"},
                        {"name": "_col1", "friendly_name": "_col1", "type": "integer"},
                    ],
                    "rows": [{"_col0": 1, "_col1": 2}],
                },
                None,
            )
            execute_query(
                "SELECT 1, 2",
                self.factory.data_source.id,
                {"query_id": q.id},
                user_id=self.factory.user.id,
            )
            q = models.Query.get_by_id(q.id)
            self.assertEqual(q.schedule_failures, 0)
