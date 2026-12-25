from decimal import Decimal as D
from pathlib import Path
import ast
import unittest

from lifecycle import Event, evaluate


def e(sequence, kind, quantity=None, order_id="demo-synthetic-1"):
    return Event(sequence, order_id, kind, quantity)


class LifecycleModelTests(unittest.TestCase):
    def test_open_order_is_unresolved_and_never_authorizes(self):
        result = evaluate((e(1, "ORDER_OPENED", D("5")),))
        self.assertEqual(result.entry_state, "OPEN")
        self.assertEqual(result.remaining_quantity, D("5"))
        self.assertTrue(result.halt_latched)
        self.assertIn("entry_still_open", {issue.code for issue in result.issues})
        self.assertFalse(result.trade_permission)
        self.assertFalse(result.broker_verified)

    def test_partial_fill_reports_uncovered_quantity_and_latches(self):
        result = evaluate((e(1, "ORDER_OPENED", D("5")),
                           e(2, "ENTRY_FILL", D("2"))))
        self.assertEqual(result.entry_state, "PARTIALLY_FILLED")
        self.assertEqual(result.filled_quantity, D("2"))
        self.assertEqual(result.remaining_quantity, D("3"))
        self.assertEqual(result.coverage_gap, D("2"))
        self.assertEqual(result.protection_status, "NOT_REPORTED")
        self.assertTrue({"uncovered_fill", "entry_still_open"} <= {i.code for i in result.issues})
        self.assertTrue(result.halt_latched)

    def test_separate_later_protection_report_never_clears_fill_halt(self):
        result = evaluate((e(1, "ORDER_OPENED", D("3")),
                           e(2, "ENTRY_FILL", D("1")),
                           e(3, "PROTECTION_COVERAGE", D("1"))))
        self.assertEqual(result.filled_quantity, D("1"))
        self.assertIsNone(result.reported_protected_quantity)
        self.assertEqual(result.coverage_gap, D("1"))
        self.assertEqual(result.protection_status, "NOT_REPORTED")
        self.assertIn("events_ignored_after_halt", {i.code for i in result.issues})
        self.assertTrue(result.halt_latched)
        self.assertFalse(result.trade_permission)

    def test_full_fill_then_equal_protection_is_reported_but_not_approved(self):
        result = evaluate((e(1, "ORDER_OPENED", D("2")),
                           e(2, "ENTRY_FILL", D("2")),
                           e(3, "PROTECTION_COVERAGE", D("2"))))
        self.assertEqual(result.entry_state, "FILLED")
        self.assertEqual(result.remaining_quantity, D("0"))
        self.assertEqual(result.protection_status, "NOT_REPORTED")
        self.assertEqual(result.coverage_gap, D("2"))
        self.assertIsNone(result.reported_protected_quantity)
        self.assertIn("events_ignored_after_halt", {i.code for i in result.issues})
        self.assertTrue(result.halt_latched)
        self.assertFalse(result.trade_permission)

    def test_zero_fill_rejection_is_terminal_but_not_permission(self):
        result = evaluate((e(1, "ORDER_OPENED", D("4")),
                           e(2, "ENTRY_REJECTED")))
        self.assertEqual(result.entry_state, "REJECTED")
        self.assertEqual(result.filled_quantity, D("0"))
        self.assertEqual(result.remaining_quantity, D("0"))
        self.assertEqual(result.issues, ())
        self.assertFalse(result.halt_latched)
        self.assertFalse(result.trade_permission)

    def test_rejection_after_partial_fill_is_ambiguous_and_refused(self):
        result = evaluate((e(1, "ORDER_OPENED", D("4")),
                           e(2, "ENTRY_FILL", D("1")),
                           e(3, "ENTRY_REJECTED")))
        self.assertEqual(result.entry_state, "PARTIALLY_FILLED")
        self.assertEqual(result.filled_quantity, D("1"))
        self.assertTrue(result.halt_latched)
        self.assertIn("events_ignored_after_halt", {i.code for i in result.issues})

    def test_timeout_is_unknown_sticky_and_has_no_inferred_remaining(self):
        result = evaluate((e(1, "ORDER_OPENED", D("4")),
                           e(2, "ENTRY_TIMEOUT")))
        self.assertEqual(result.entry_state, "TIMED_OUT_UNKNOWN")
        self.assertIsNone(result.remaining_quantity)
        self.assertIsNone(result.coverage_gap)
        self.assertEqual(result.protection_status, "UNVERIFIABLE_AFTER_TIMEOUT")
        self.assertTrue(result.halt_latched)
        self.assertIn("timeout_ambiguous", {i.code for i in result.issues})

    def test_later_coverage_after_timeout_does_not_resolve_uncertainty(self):
        result = evaluate((e(1, "ORDER_OPENED", D("4")),
                           e(2, "ENTRY_TIMEOUT"),
                           e(3, "PROTECTION_COVERAGE", D("0"))))
        self.assertEqual(result.entry_state, "TIMED_OUT_UNKNOWN")
        self.assertEqual(result.protection_status, "UNVERIFIABLE_AFTER_TIMEOUT")
        self.assertTrue(result.halt_latched)
        self.assertIn("events_ignored_after_halt", {i.code for i in result.issues})

    def test_fill_after_timeout_is_contradictory_and_not_applied(self):
        result = evaluate((e(1, "ORDER_OPENED", D("4")),
                           e(2, "ENTRY_TIMEOUT"),
                           e(3, "ENTRY_FILL", D("1"))))
        self.assertEqual(result.entry_state, "TIMED_OUT_UNKNOWN")
        self.assertEqual(result.filled_quantity, D("0"))
        self.assertTrue(result.halt_latched)
        self.assertIn("events_ignored_after_halt", {i.code for i in result.issues})

    def test_overfill_is_refused_without_mutating_fill_total(self):
        result = evaluate((e(1, "ORDER_OPENED", D("2")),
                           e(2, "ENTRY_FILL", D("3"))))
        self.assertEqual(result.filled_quantity, D("0"))
        self.assertTrue(result.halt_latched)
        self.assertIn("overfill", {i.code for i in result.issues})

    def test_protection_above_known_fills_is_contradictory(self):
        result = evaluate((e(1, "ORDER_OPENED", D("3")),
                           e(2, "PROTECTION_COVERAGE", D("1"))))
        self.assertIsNone(result.reported_protected_quantity)
        self.assertTrue(result.halt_latched)
        self.assertIn("protection_exceeds_known_fill", {i.code for i in result.issues})

    def test_later_protection_shortfall_latches(self):
        result = evaluate((e(1, "ORDER_OPENED", D("3")),
                           e(2, "ENTRY_FILL", D("1")),
                           e(3, "PROTECTION_COVERAGE", D("0"))))
        self.assertEqual(result.coverage_gap, D("1"))
        self.assertEqual(result.protection_status, "NOT_REPORTED")
        self.assertIsNone(result.reported_protected_quantity)
        self.assertIn("events_ignored_after_halt", {i.code for i in result.issues})
        self.assertTrue(result.halt_latched)

    def test_unknown_or_contradictory_events_fail_closed(self):
        cases = (
            ((e(1, "ORDER_OPENED", D("2")), e(3, "ENTRY_FILL", D("1")),), "sequence_gap_or_conflict"),
            ((e(1, "ORDER_OPENED", D("2")), e(2, "MAYBE_FILLED")), "unknown_event"),
            ((e(1, "ENTRY_FILL", D("1")),), "event_before_open"),
            ((e(1, "ORDER_OPENED", D("2")), e(2, "ORDER_OPENED", D("2"))), "duplicate_open"),
            ((e(1, "ORDER_OPENED", D("2")), e(2, "ENTRY_FILL", D("1"), "other")), "multiple_order_ids"),
        )
        for events, expected in cases:
            with self.subTest(expected=expected):
                result = evaluate(events)
                self.assertTrue(result.halt_latched)
                self.assertIn(expected, {issue.code for issue in result.issues})
                self.assertFalse(result.trade_permission)

    def test_prior_halt_is_sticky_even_for_empty_tuple(self):
        result = evaluate((), prior_halt=True)
        self.assertTrue(result.halt_latched)
        self.assertFalse(result.trade_permission)

    def test_non_tuple_feed_and_invalid_prior_latch_are_refused(self):
        self.assertTrue(evaluate(iter(())).halt_latched)
        self.assertTrue(evaluate((), prior_halt=1).halt_latched)

    def test_nonpositive_or_non_decimal_quantities_fail_closed(self):
        for quantity in (D("0"), D("-1"), D("NaN"), D("1E101"), D("1E-101"), 1):
            with self.subTest(quantity=quantity):
                result = evaluate((e(1, "ORDER_OPENED", quantity),))
                self.assertTrue(result.halt_latched)
                self.assertIn("invalid_quantity", {i.code for i in result.issues})

    def test_late_sequence_conflict_is_detected_without_advancing_state(self):
        result = evaluate((e(1, "ORDER_OPENED", D("5")),
                           e(2, "ENTRY_FILL", D("1")),
                           e(4, "PROTECTION_COVERAGE", D("1"))))
        self.assertEqual(result.entry_state, "NOT_SEEN")
        self.assertEqual(result.filled_quantity, D("0"))
        self.assertTrue(result.halt_latched)
        self.assertIn("sequence_gap_or_conflict", {i.code for i in result.issues})

    def test_unhashable_malformed_kind_fails_closed_without_raising(self):
        result = evaluate((e(1, "ORDER_OPENED", D("2")),
                           Event(2, "demo-synthetic-1", [], None)))
        self.assertTrue(result.halt_latched)
        self.assertIn("invalid_event_kind", {i.code for i in result.issues})

    def test_protection_is_separate_and_never_counts_as_a_fill(self):
        result = evaluate((e(1, "ORDER_OPENED", D("2")),
                           e(2, "PROTECTION_COVERAGE", D("0"))))
        self.assertEqual(result.filled_quantity, D("0"))
        self.assertEqual(result.reported_protected_quantity, D("0"))
        self.assertEqual(result.entry_state, "OPEN")
        self.assertFalse(result.trade_permission)

    def test_duplicate_fill_without_source_identity_is_rejected_preflight(self):
        result = evaluate((e(1, "ORDER_OPENED", D("5")),
                           e(2, "ENTRY_FILL", D("1")),
                           e(3, "ENTRY_FILL", D("1"))))
        self.assertEqual(result.entry_state, "NOT_SEEN")
        self.assertEqual(result.filled_quantity, D("0"))
        self.assertTrue(result.halt_latched)
        self.assertIn("ambiguous_duplicate_event", {i.code for i in result.issues})

    def test_duplicate_source_event_id_is_rejected(self):
        result = evaluate((Event(1, "demo-synthetic-1", "ORDER_OPENED", D("2"), "evt-1"),
                           Event(2, "demo-synthetic-1", "PROTECTION_COVERAGE", D("0"), "evt-2"),
                           Event(3, "demo-synthetic-1", "PROTECTION_COVERAGE", D("0"), "evt-2")))
        self.assertTrue(result.halt_latched)
        self.assertIn("duplicate_event", {i.code for i in result.issues})

    def test_post_halt_events_do_not_change_snapshot(self):
        before = evaluate((e(1, "ORDER_OPENED", D("5")), e(2, "ENTRY_FILL", D("2"))))
        after = evaluate((e(1, "ORDER_OPENED", D("5")), e(2, "ENTRY_FILL", D("2")),
                           e(3, "PROTECTION_COVERAGE", D("2"))))
        self.assertEqual(after.filled_quantity, before.filled_quantity)
        self.assertEqual(after.reported_protected_quantity, before.reported_protected_quantity)
        self.assertEqual(after.coverage_gap, before.coverage_gap)
        self.assertEqual(after.entry_state, before.entry_state)
        self.assertTrue(after.halt_latched)

    def test_decimal_arithmetic_ignores_hostile_precision_context(self):
        from decimal import localcontext
        with localcontext() as context:
            context.prec = 1
            result = evaluate((e(1, "ORDER_OPENED", D("2.5")),
                               e(2, "ENTRY_FILL", D("1.2"))))
        self.assertEqual(result.filled_quantity, D("1.2"))
        self.assertEqual(result.remaining_quantity, D("1.3"))

    def test_event_id_must_be_plain_nonempty_text(self):
        result = evaluate((Event(1, "demo-synthetic-1", "ORDER_OPENED", D("2"), " "),))
        self.assertTrue(result.halt_latched)
        self.assertIn("invalid_event_id", {i.code for i in result.issues})

    def test_module_has_no_network_or_broker_write_imports(self):
        source = Path(__file__).parents[1].joinpath("lifecycle", "model.py").read_text()
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.add((node.module or "").split(".")[0])
        self.assertLessEqual(imports, {"dataclasses", "decimal", "typing"})
        self.assertFalse(any(word in source.lower() for word in ("requests.", "urllib.", "socket.", "httpx.")))


if __name__ == "__main__":
    unittest.main()
