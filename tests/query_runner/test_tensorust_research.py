from unittest import TestCase
from unittest.mock import Mock, patch

from redash.query_runner.tensorust_research import API, TensorustResearch


def sample(product="linkedin-jobs", fields=None, empty=False):
    observed = "2026-12-19T12:00:00Z"
    sample_id = f"{product}:{observed}"
    items = (
        []
        if empty
        else [
            {
                "id": "example:42",
                "url": "https://example.com/42",
                "title": "Public sample",
                "product": product,
                "sample_id": sample_id,
                "observed_at": observed,
                "published_at": None,
                "description": "Example",
                **(fields or {}),
            }
        ]
    )
    return {
        "items": items,
        "sample_status": {
            "id": sample_id,
            "product": product,
            "observed_at": observed,
            "item_count": len(items),
            "cap_reached": True,
            "warnings": ["Limited public sample."],
            "review_url": "https://tools.tensorust.com/linkedin-jobs",
            "upgrade_url": "https://tools.tensorust.com/linkedin-jobs#intent=expand",
        },
    }


class TestTensorustResearch(TestCase):
    def setUp(self):
        self.runner = TensorustResearch({})
        self.query = "source: linkedin-jobs\nkeywords: engineer\nlocation: United States"

    def run_mocked(self, data, query=None):
        response = Mock()
        response.json.return_value = data
        with patch.object(self.runner, "get_response", return_value=(response, None)) as request:
            result, error = self.runner.run_query(query or self.query, None)
        return result, error, request

    def test_linkedin_typed_data(self):
        result, error, request = self.run_mocked(sample(fields={"salary": None, "employer": "Example"}))
        self.assertIsNone(error)
        request.assert_called_once_with(
            API + "linkedin-jobs",
            params={"format": "json", "channel": "redash", "keywords": "engineer", "location": "United States"},
            timeout=25,
            allow_redirects=False,
        )
        self.assertEqual(result["rows"][0]["employer"], "Example")
        self.assertIsNone(result["rows"][0]["salary"])
        self.assertEqual(next(c["type"] for c in result["columns"] if c["name"] == "observed_at"), "datetime")

    def test_instagram_unknown_count(self):
        data = sample("instagram-posts", {"likes": 0, "comments": None, "profile": "example"})
        result, error, _ = self.run_mocked(data, "source: instagram-posts\ntarget: example")
        self.assertIsNone(error)
        self.assertEqual(result["rows"][0]["likes"], 0)
        self.assertIsNone(result["rows"][0]["comments"])
        self.assertEqual(next(c["type"] for c in result["columns"] if c["name"] == "comments"), "integer")

    def test_coverage_handoff(self):
        result, error, _ = self.run_mocked(sample(), self.query + "\nview: coverage")
        self.assertIsNone(error)
        self.assertTrue(result["rows"][0]["cap_reached"])
        self.assertIn("intent=expand", result["rows"][0]["upgrade_url"])
        self.assertEqual(result["rows"][0]["warnings"], "Limited public sample.")

    def test_empty_response_has_columns(self):
        result, error, _ = self.run_mocked(sample(empty=True))
        self.assertIsNone(error)
        self.assertEqual(result["rows"], [])
        self.assertTrue(result["columns"])

    def test_invalid_configuration_never_fetches(self):
        with patch.object(self.runner, "get_response") as request:
            for query in ("source: evil", self.query + "\nurl: https://example.com", "source: instagram-posts"):
                result, error = self.runner.run_query(query, None)
                self.assertIsNone(result)
                self.assertIsNotNone(error)
            request.assert_not_called()

    def test_mismatched_snapshot_rejected(self):
        data = sample()
        data["items"][0]["sample_id"] = "different"
        result, error, _ = self.run_mocked(data)
        self.assertIsNone(result)
        self.assertIsNotNone(error)

    def test_duplicate_ids_rejected(self):
        data = sample()
        data["items"].append(data["items"][0].copy())
        data["sample_status"]["item_count"] = 2
        result, error, _ = self.run_mocked(data)
        self.assertIsNone(result)
        self.assertIsNotNone(error)

    def test_unavailable_source(self):
        with patch.object(self.runner, "get_response", return_value=(None, "503")):
            result, error = self.runner.run_query(self.query, None)
        self.assertIsNone(result)
        self.assertIn("unavailable", error)
