from unittest import TestCase

from redash.models import OPERATORS, Alert
from redash.models import next_state as real_next_state
from tests import BaseTestCase

TRIGGERED = Alert.TRIGGERED_STATE
OK = Alert.OK_STATE
UNKNOWN = Alert.UNKNOWN_STATE

# (operator, value, threshold, expected state). Every expected state was worked out by hand
# from the alert's meaning, not by running next_state(). The threshold is usually a string,
# because that is what the alert editor saves.
NEXT_STATE_CASES = [
    # Each ordering operator at, just below and just above the threshold.
    (">", 6, "5", TRIGGERED),
    (">", 5, "5", OK),
    (">", 4, "5", OK),
    (">=", 6, "5", TRIGGERED),
    (">=", 5, "5", TRIGGERED),
    (">=", 4.999, "5", OK),
    ("<", 4, "5", TRIGGERED),
    ("<", 5, "5", OK),
    ("<", 6, "5", OK),
    ("<=", 4, "5", TRIGGERED),
    ("<=", 5, "5", TRIGGERED),
    ("<=", 5.001, "5", OK),
    ("==", 5, "5", TRIGGERED),
    ("==", 5, "6", OK),
    ("!=", 5, "5", OK),
    ("!=", 5, "6", TRIGGERED),
    # Numbers that arrive as strings are compared as numbers: "10" > "9" is false as text.
    (">", "10", "9", TRIGGERED),
    ("<", "10", "9", OK),
    ("<", "-1", "0", TRIGGERED),
    (">", "1e3", "999", TRIGGERED),
    ("==", "5", "5.0", TRIGGERED),
    ("==", 5, "5.00", TRIGGERED),
    (">=", 5, " 5 ", TRIGGERED),
    # A threshold saved as a JSON number behaves like the same number as a string.
    (">", 6, 5, TRIGGERED),
    ("<=", 5, 5, TRIGGERED),
    ("==", "5", 5, TRIGGERED),
    # A numeric value with a threshold that is not a number cannot be evaluated.
    ("==", 5, "five", UNKNOWN),
    (">", 5, "", UNKNOWN),
    # String values: only equality is meaningful, and it is exact and case sensitive.
    ("==", "abc", "abc", TRIGGERED),
    ("==", "ABC", "abc", OK),
    ("!=", "abc", "abc", OK),
    ("!=", "abc", "xyz", TRIGGERED),
    ("==", "", "", TRIGGERED),
    ("<", "test", "1", UNKNOWN),
    # Booleans are compared as lower case "true" / "false", never as 1 / 0.
    ("==", True, "true", TRIGGERED),
    ("==", False, "false", TRIGGERED),
    ("==", True, "True", OK),
    ("==", True, "1", OK),
    ("!=", True, "false", TRIGGERED),
    # Operator names kept for alerts saved by older versions.
    ("greater than", 6, "5", TRIGGERED),
    ("greater than", 5, "5", OK),
    ("less than", 4, "5", TRIGGERED),
    ("less than", 5, "5", OK),
    ("equals", 5, "5", TRIGGERED),
    ("equals", "abc", "abc", TRIGGERED),
]


def disagreements(next_state, operators):
    """Return the table rows whose result differs from the hand-computed state."""
    failed = []
    for op_name, value, threshold, expected in NEXT_STATE_CASES:
        try:
            actual = next_state(operators[op_name], value, threshold)
        except Exception as e:
            actual = type(e).__name__
        if actual != expected:
            failed.append((op_name, value, threshold, expected, actual))
    return failed


class TestNextStateTable(TestCase):
    def test_table(self):
        for op_name, value, threshold, expected in NEXT_STATE_CASES:
            with self.subTest(op=op_name, value=value, threshold=threshold):
                self.assertEqual(expected, real_next_state(OPERATORS[op_name], value, threshold))


class TestNextStateTableControls(TestCase):
    """Each control swaps in a plausible wrong implementation and checks that the table
    rejects it. If a control passes, the table has lost the rows that tell the two apart."""

    def assert_table_rejects(self, next_state=real_next_state, **operator_overrides):
        operators = dict(OPERATORS, **operator_overrides)
        self.assertNotEqual([], disagreements(next_state, operators))

    def test_rejects_greater_or_equal_written_as_greater(self):
        self.assert_table_rejects(**{">=": lambda v, t: v > t})

    def test_rejects_less_than_written_as_less_or_equal(self):
        self.assert_table_rejects(**{"<": lambda v, t: v <= t})

    def test_rejects_legacy_greater_than_mapped_to_greater_or_equal(self):
        self.assert_table_rejects(**{"greater than": lambda v, t: v >= t})

    def test_rejects_text_ordering_of_numbers(self):
        self.assert_table_rejects(**{">": lambda v, t: str(v) > str(t), "<": lambda v, t: str(v) < str(t)})

    def test_rejects_skipping_the_numeric_cast(self):
        def no_cast(op, value, threshold):
            return TRIGGERED if op(value, threshold) else OK

        self.assert_table_rejects(next_state=no_cast)

    def test_rejects_python_bool_spelling(self):
        def python_bool(op, value, threshold):
            if isinstance(value, bool):
                return TRIGGERED if op(str(value), threshold) else OK
            return real_next_state(op, value, threshold)

        self.assert_table_rejects(next_state=python_bool)

    def test_rejects_case_insensitive_equality(self):
        def case_insensitive(op, value, threshold):
            if isinstance(value, str) and isinstance(threshold, str):
                value, threshold = value.lower(), threshold.lower()
            return real_next_state(op, value, threshold)

        self.assert_table_rejects(next_state=case_insensitive)

    def test_rejects_bad_threshold_treated_as_ok(self):
        def bad_threshold_ok(op, value, threshold):
            state = real_next_state(op, value, threshold)
            return OK if state == UNKNOWN else state

        self.assert_table_rejects(next_state=bad_threshold_ok)

    def test_accepts_the_real_implementation(self):
        self.assertEqual([], disagreements(real_next_state, OPERATORS))


class TestAlertEvaluateSelectorTable(BaseTestCase):
    """Alert.evaluate() picks one value from the result with the selector, then compares it.
    The rows are chosen so that each selector picks a different value."""

    ROWS = [{"foo": 50}, {"foo": 10}, {"foo": 90}]

    # (selector, op, threshold, expected): first = 50, min = 10, max = 90.
    CASES = [
        ("first", ">", "40", TRIGGERED),
        ("first", ">", "50", OK),
        ("first", ">=", "50", TRIGGERED),
        ("min", "<", "20", TRIGGERED),
        ("min", "<", "10", OK),
        ("min", "<=", "10", TRIGGERED),
        ("max", ">", "80", TRIGGERED),
        ("max", ">", "90", OK),
        ("max", ">=", "90", TRIGGERED),
        ("max", "==", "90", TRIGGERED),
        ("min", "==", "50", OK),
    ]

    def create_alert(self, rows, selector, op, threshold, column="foo"):
        result = self.factory.create_query_result(data={"rows": rows, "columns": [{"name": "foo", "type": "INTEGER"}]})
        query = self.factory.create_query(latest_query_data_id=result.id)
        return self.factory.create_alert(
            query_rel=query, options={"selector": selector, "op": op, "column": column, "value": threshold}
        )

    def test_selector_table(self):
        for selector, op, threshold, expected in self.CASES:
            with self.subTest(selector=selector, op=op, threshold=threshold):
                alert = self.create_alert(self.ROWS, selector, op, threshold)
                self.assertEqual(expected, alert.evaluate())

    def test_min_and_max_of_numbers_returned_as_strings(self):
        # As text, max("9", "10") is "9" and min("9", "10") is "10".
        rows = [{"foo": "9"}, {"foo": "10"}]
        self.assertEqual(TRIGGERED, self.create_alert(rows, "max", ">", "9.5").evaluate())
        self.assertEqual(TRIGGERED, self.create_alert(rows, "min", "<", "9.5").evaluate())

    def test_unknown_when_nothing_to_evaluate(self):
        for selector in ["first", "min", "max"]:
            with self.subTest(selector=selector, case="no rows"):
                self.assertEqual(UNKNOWN, self.create_alert([], selector, ">", "0").evaluate())
            with self.subTest(selector=selector, case="column not in result"):
                self.assertEqual(UNKNOWN, self.create_alert(self.ROWS, selector, ">", "0", column="bar").evaluate())
