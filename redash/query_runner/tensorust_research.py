"""Scheduled public research samples with stable item and coverage fields."""

import re
from datetime import datetime

import yaml

from redash.query_runner import (
    TYPE_BOOLEAN,
    TYPE_DATETIME,
    TYPE_INTEGER,
    TYPE_STRING,
    BaseHTTPQueryRunner,
    register,
)

API = "https://tools.tensorust.com/research-feeds/"
SOURCE_FIELDS = {
    "linkedin-jobs": ("keywords", "location"),
    "instagram-posts": ("target",),
}
COMMON_COLUMNS = (
    ("id", TYPE_STRING),
    ("url", TYPE_STRING),
    ("title", TYPE_STRING),
    ("product", TYPE_STRING),
    ("sample_id", TYPE_STRING),
    ("observed_at", TYPE_DATETIME),
    ("published_at", TYPE_DATETIME),
    ("description", TYPE_STRING),
)
SOURCE_COLUMNS = {
    "linkedin-jobs": (
        ("employer", TYPE_STRING),
        ("location", TYPE_STRING),
        ("salary", TYPE_STRING),
    ),
    "instagram-posts": (
        ("profile", TYPE_STRING),
        ("likes", TYPE_INTEGER),
        ("comments", TYPE_INTEGER),
    ),
}
COVERAGE_COLUMNS = (
    ("id", TYPE_STRING),
    ("product", TYPE_STRING),
    ("observed_at", TYPE_DATETIME),
    ("item_count", TYPE_INTEGER),
    ("cap_reached", TYPE_BOOLEAN),
    ("warnings", TYPE_STRING),
    ("review_url", TYPE_STRING),
    ("upgrade_url", TYPE_STRING),
)


def validate_record(record, columns):
    """Check non-null feed values against the types Redash exposes to charts."""
    for name, column_type in columns:
        value = record.get(name)
        if value is None:
            continue
        if column_type == TYPE_DATETIME:
            datetime.fromisoformat(value)
        elif column_type == TYPE_INTEGER:
            # JSON booleans are int subclasses in Python.
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError()
        elif column_type == TYPE_BOOLEAN:
            if not isinstance(value, bool):
                raise ValueError()
        elif column_type == TYPE_STRING and not isinstance(value, str):
            raise ValueError()


def parse_research_query(query):
    try:
        options = yaml.safe_load(query)
    except yaml.YAMLError as exc:
        raise ValueError("Query must be a YAML mapping.") from exc
    if not isinstance(options, dict):
        raise ValueError("Query must be a YAML mapping.")

    source = options.get("source")
    if not isinstance(source, str) or source not in SOURCE_FIELDS:
        raise ValueError("Choose source: linkedin-jobs or source: instagram-posts.")

    fields = SOURCE_FIELDS[source]
    if set(options) - {"source", "view", *fields}:
        raise ValueError("Only source, view and the selected source's search fields are supported.")
    view = options.get("view", "items")
    if view not in ("items", "coverage"):
        raise ValueError("View must be items or coverage.")

    params = {"format": "json", "channel": "redash"}
    for field in fields:
        value = options.get(field)
        limit = 350 if field == "target" else 100
        if not isinstance(value, str):
            raise ValueError(f'Provide {field} as text. Quote YAML values such as "ON" or "01234".')
        if not value.strip() or len(value) > limit or re.search(r"[\x00-\x1f]", value):
            raise ValueError(f"Provide a public {field} value of at most {limit} characters.")
        params[field] = value.strip()

    return source, view, params


class TensorustResearch(BaseHTTPQueryRunner):
    """Query Tensorust's public sample on demand or in a scheduled Redash query.

    LinkedIn example:
        source: linkedin-jobs
        keywords: software engineer
        location: United States

    Instagram example:
        source: instagram-posts
        target: nasa

    Use view: coverage to see the observation timestamp, count and sample cap.
    Quote values such as "ON" and "01234" to preserve the original text in YAML.
    """

    requires_url = False

    @classmethod
    def name(cls):
        return "Tensorust Public Research"

    @classmethod
    def type(cls):
        return "tensorust_research"

    @classmethod
    def configuration_schema(cls):
        return {"type": "object", "properties": {}}

    def __init__(self, configuration):
        super().__init__(configuration)
        self.syntax = "yaml"

    def test_connection(self):
        # Public queries need no credentials; collecting requires explicit query inputs.
        pass

    def run_query(self, query, user):
        try:
            source, view, params = parse_research_query(query)
        except ValueError as exc:
            return None, str(exc)

        response, error = self.get_response(API + source, params=params, timeout=25, allow_redirects=False)
        if error is not None:
            # Transport exception text can include the full URL and query fields.
            if response is None:
                return None, "Public research feed is unavailable. Check network access to tools.tensorust.com."
            status = response.status_code
            if 300 <= status < 400:
                return None, f"Public research feed redirected (HTTP {status}). Redirects are disabled."
            if status == 429 or status >= 500:
                return None, f"Public research feed unavailable (HTTP {status}). Retry on a later refresh."
            if status < 300:
                return None, f"Unexpected public research feed status (HTTP {status})."
            return None, f"Public research feed rejected the request (HTTP {status}). Check the query fields."
        try:
            data = response.json()
            items, coverage = data["items"], data["sample_status"]
            if not isinstance(items, list) or not isinstance(coverage, dict):
                raise ValueError()
            if (
                coverage.get("product") != source
                or not isinstance(coverage.get("id"), str)
                or not isinstance(coverage.get("observed_at"), str)
                or coverage.get("item_count") != len(items)
                or coverage.get("cap_reached") is None
                or any(
                    not isinstance(item, dict)
                    or not isinstance(item.get("id"), str)
                    or item.get("product") != source
                    or item.get("sample_id") != coverage["id"]
                    or item.get("observed_at") != coverage["observed_at"]
                    for item in items
                )
                or len({item["id"] for item in items}) != len(items)
            ):
                raise ValueError()
            warnings = coverage.get("warnings", [])
            if not isinstance(warnings, list) or not all(isinstance(warning, str) for warning in warnings):
                raise ValueError()
            coverage = {**coverage, "warnings": " ".join(warnings)}
            validate_record(coverage, COVERAGE_COLUMNS)
            for item in items:
                validate_record(item, COMMON_COLUMNS + SOURCE_COLUMNS[source])
        except (AttributeError, KeyError, TypeError, ValueError):
            return None, "Invalid public research feed response."

        if view == "coverage":
            columns = COVERAGE_COLUMNS
            records = [coverage]
        else:
            columns = COMMON_COLUMNS + SOURCE_COLUMNS[source]
            records = items

        return {
            "columns": self.fetch_columns(columns),
            "rows": [{name: record.get(name) for name, _ in columns} for record in records],
        }, None


register(TensorustResearch)
