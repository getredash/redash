import datetime
import logging
import time

import yaml

from redash.query_runner import BaseQueryRunner, register
from redash.utils import parse_human_time

try:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import ParamValidationError  # noqa: F401

    enabled = True
except ImportError:
    enabled = False

logger = logging.getLogger(__name__)

POLL_INTERVAL = 3
TIMEOUT = 180
ENDED_STATUSES = ("Complete", "Failed", "Timeout", "Cancelled")


def parse_response(response):
    results = response["results"]
    rows = []
    field_orders = {}

    for row in results:
        record = {}
        rows.append(record)

        for order, col in enumerate(row):
            if col["field"] == "@ptr":
                continue
            field = col["field"]
            record[field] = col["value"]
            field_orders[field] = max(field_orders.get(field, -1), order)

    fields = sorted(field_orders, key=lambda f: field_orders[f])
    cols = [
        {
            "name": f,
            "type": "datetime" if f == "@timestamp" else "string",
            "friendly_name": f,
        }
        for f in fields
    ]
    return {
        "columns": cols,
        "rows": rows,
        "metadata": {"data_scanned": response["statistics"]["bytesScanned"]},
    }


def parse_query(query):
    query = yaml.safe_load(query)

    for timeKey in ["startTime", "endTime"]:
        if isinstance(query.get(timeKey), str):
            query[timeKey] = int(parse_human_time(query[timeKey]).timestamp())
    if not query.get("endTime"):
        query["endTime"] = int(datetime.datetime.now().timestamp())

    return query


class CloudWatchInsights(BaseQueryRunner):
    should_annotate_query = False

    @classmethod
    def name(cls):
        return "Amazon CloudWatch Logs Insights"

    @classmethod
    def type(cls):
        return "cloudwatch_insights"

    @classmethod
    def configuration_schema(cls):
        return {
            "type": "object",
            "properties": {
                "region": {"type": "string", "title": "AWS Region"},
                "aws_access_key": {"type": "string", "title": "AWS Access Key"},
                "aws_secret_key": {"type": "string", "title": "AWS Secret Key"},
            },
            "required": ["region", "aws_access_key", "aws_secret_key"],
            "order": ["region", "aws_access_key", "aws_secret_key"],
            "secret": ["aws_secret_key"],
        }

    @classmethod
    def enabled(cls):
        return enabled

    def __init__(self, configuration):
        super(CloudWatchInsights, self).__init__(configuration)
        self.syntax = "yaml"

    def test_connection(self):
        self.get_schema()

    def _get_client(self, config=None):
        cloudwatch = boto3.client(
            "logs",
            region_name=self.configuration.get("region"),
            aws_access_key_id=self.configuration.get("aws_access_key"),
            aws_secret_access_key=self.configuration.get("aws_secret_key"),
            config=config,
        )
        return cloudwatch

    def get_schema(self, get_stats=False):
        client = self._get_client()

        log_groups = []
        paginator = client.get_paginator("describe_log_groups")

        for page in paginator.paginate():
            for group in page["logGroups"]:
                group_name = group["logGroupName"]
                fields = client.get_log_group_fields(logGroupName=group_name)
                log_groups.append(
                    {
                        "name": group_name,
                        "columns": [field["name"] for field in fields["logGroupFields"]],
                    }
                )

        return log_groups

    def run_query(self, query, user):
        logs = self._get_client()

        query = parse_query(query)
        query_id = logs.start_query(**query)["queryId"]

        elapsed = 0
        status = None
        try:
            while True:
                result = logs.get_query_results(queryId=query_id)
                status = result["status"]
                if status == "Complete":
                    data = parse_response(result)
                    break
                if status in ("Failed", "Timeout", "Unknown", "Cancelled"):
                    raise Exception("CloudWatch Insights Query Execution Status: {}".format(status))
                elif elapsed > TIMEOUT:
                    raise Exception("Request exceeded timeout.")
                else:
                    time.sleep(POLL_INTERVAL)
                    elapsed += POLL_INTERVAL
        except BaseException:  # RQ's ShutDownImminentException is not an Exception
            if status not in ENDED_STATUSES:
                self._stop_query(query_id)
            raise

        return data, None

    def _stop_query(self, query_id):
        try:
            # The worker kills a job 15 seconds after its time limit, so don't wait or retry for long.
            config = Config(connect_timeout=5, read_timeout=5, retries={"total_max_attempts": 1})
            self._get_client(config).stop_query(queryId=query_id)
        except BaseException:  # a worker shutdown here must not replace the error that ended the query
            logger.warning("Failed to stop CloudWatch Logs Insights query %s", query_id, exc_info=True)


register(CloudWatchInsights)
