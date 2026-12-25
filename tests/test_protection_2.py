import sys
import unittest
from decimal import Decimal as D, Inexact, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protection import (  # noqa: E402
    DuplicateStopRequest,
    EntryFill,
    EventError,
    ExposureStatus,
    ProtectionModel,
    StopAccepted,
    StopDelayed,
    StopFill,
    StopRejected,
    StopRequest,
    StopTimeout,
)


class ProtectionModelTests(unittest.TestCase):
    def setUp(self):
        self.model = ProtectionModel(D("5"))


    def test_hypothetical_gap_fill_can_exceed_planned_risk(self):
        self.model.apply(EntryFill("e1", 1, D("2"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("2"), D("95")))
        self.model.apply(StopAccepted("r2", 3, "s1", D("2")))
        snap = self.model.apply(StopFill("f1", 4, "s1", D("2"), D("90")))
        self.assertEqual(snap.realized_loss, D("20"))
        self.assertEqual(snap.planned_risk, D("10"))
        self.assertTrue(snap.realized_loss_exceeds_planned_risk)
        self.assertEqual(snap.exposure_status, ExposureStatus.FLAT)


    def test_repeated_request_id_rejected_without_state_change(self):
        self.model.apply(StopRequest("r1", 1, "same", D("1"), D("95")))
        before = self.model.snapshot()
        with self.assertRaises(EventError):
            self.model.apply(StopRequest("r2", 2, "same", D("1"), D("95")))
        self.assertEqual(self.model.snapshot(), before)


    def test_stale_sequence_and_duplicate_event_id_are_rejected(self):
        self.model.apply(EntryFill("e1", 2, D("1"), D("100")))
        before = self.model.snapshot()
        with self.assertRaises(EventError):
            self.model.apply(EntryFill("e2", 2, D("1"), D("100")))
        with self.assertRaises(EventError):
            self.model.apply(EntryFill("e1", 3, D("1"), D("100")))
        self.assertEqual(self.model.snapshot(), before)


    def test_decimal_trap_during_fill_arithmetic_leaves_state_unchanged(self):
        self.model.apply(EntryFill("e1", 1, D("1"), D("0.5")))
        self.model.apply(EntryFill("e2", 2, D("2"), D("0.25")))
        self.model.apply(StopRequest("r1", 3, "s1", D("3"), D("1")))
        self.model.apply(StopAccepted("a1", 4, "s1", D("3")))
        before = self.model.snapshot()
        with localcontext() as context:
            context.prec = 3
            context.traps[Inexact] = True
            with self.assertRaises(Inexact):
                self.model.apply(StopFill("f1", 5, "s1", D("1"), D("2")))
        self.assertEqual(self.model.snapshot(), before)
        self.assertEqual(len(self.model.history), 4)


    def test_low_ambient_precision_cannot_round_unresolved_quantity_into_coverage(self):
        with localcontext() as context:
            context.prec = 3
            self.model.apply(EntryFill("e1", 1, D("999999999999"), D("1")))
            self.model.apply(EntryFill("e2", 2, D("0.000000000001"), D("1")))
            self.model.apply(StopRequest("r1", 3, "s1", D("999999999999"), D("1")))
            snap = self.model.apply(StopAccepted("a1", 4, "s1", D("999999999999")))
        self.assertEqual(snap.position_quantity, D("999999999999.000000000001"))
        self.assertEqual(snap.stop_covered_quantity, D("999999999999"))
        self.assertEqual(snap.exposure_status, ExposureStatus.UNPROTECTED)


    def test_smallest_supported_coverage_gap_survives_low_ambient_precision(self):
        # Both quantities are supported (<=28 significant digits, >=1e-12),
        # but differ by only 1e-39. Precision 3 would round the position to
        # the accepted amount and falsely report matched coverage.
        position = D("2.000000000000000000000000001e-12")
        accepted = D("2e-12")
        with localcontext() as context:
            context.prec = 3
            self.model.apply(EntryFill("e1", 1, position, D("1")))
            self.model.apply(StopRequest("r1", 2, "s1", position, D("1")))
            snap = self.model.apply(StopAccepted("a1", 3, "s1", accepted))
        self.assertEqual(snap.position_quantity, position)
        self.assertEqual(snap.stop_covered_quantity, accepted)
        self.assertEqual(snap.exposure_status, ExposureStatus.UNPROTECTED)
        self.assertFalse(snap.authorized)


    def test_out_of_domain_decimal_exponents_and_digits_fail_without_commit(self):
        for bad in (D("1e13"), D("1e-13"), D("1.0000000000000000000000000001")):
            with self.subTest(bad=bad), self.assertRaises(EventError):
                self.model.apply(EntryFill("e1", 1, bad, D("1")))
            self.assertEqual(self.model.snapshot().exposure_status, ExposureStatus.FLAT)
            self.assertEqual(self.model.snapshot().sequence, 0)
            self.assertEqual(len(self.model.history), 0)


    def test_maximum_supported_cost_ledger_does_not_round_coverage(self):
        self.model.apply(EntryFill("e1", 1, D("1e12"), D("1e12")))
        self.model.apply(StopRequest("r1", 2, "s1", D("1e12"), D("1")))
        with localcontext() as context:
            context.prec = 1
            snap = self.model.apply(StopAccepted("a1", 3, "s1", D("1e12")))
        self.assertEqual(snap.position_quantity, D("1e12"))
        self.assertEqual(snap.stop_covered_quantity, D("1e12"))
        self.assertEqual(snap.exposure_status, ExposureStatus.COVERAGE_MATCHED)


    def test_non_decimal_and_non_finite_values_rejected(self):
        for bad in (1, "1", 1.0, D("NaN"), D("Infinity"), D("0")):
            with self.subTest(bad=bad):
                with self.assertRaises(EventError):
                    ProtectionModel(bad)
        with self.assertRaises(EventError):
            self.model.apply(EntryFill("e1", 1, 1, D("100")))
        self.assertEqual(self.model.snapshot().position_quantity, D("0"))


    def test_unknown_and_inconsistent_events_are_rejected(self):
        with self.assertRaises(EventError):
            self.model.apply(object())
        self.model.apply(EntryFill("e1", 1, D("1"), D("100")))
        with self.assertRaises(EventError):
            self.model.apply(StopAccepted("a1", 2, "missing", D("1")))
        self.assertEqual(self.model.snapshot().position_quantity, D("1"))
        self.assertEqual(self.model.snapshot().sequence, 1)


    def test_accepted_coverage_cannot_exceed_position(self):
        self.model.apply(EntryFill("e1", 1, D("1"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("2"), D("95")))
        with self.assertRaises(EventError):
            self.model.apply(StopAccepted("r2", 3, "s1", D("2")))
        self.assertEqual(self.model.snapshot().stop_covered_quantity, D("0"))
        self.assertEqual(self.model.snapshot().sequence, 2)


    def test_fill_exceeding_accepted_quantity_is_rejected(self):
        self.model.apply(EntryFill("e1", 1, D("2"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("2"), D("95")))
        self.model.apply(StopAccepted("r2", 3, "s1", D("1")))
        with self.assertRaises(EventError):
            self.model.apply(StopFill("f1", 4, "s1", D("2"), D("94")))
        self.assertEqual(self.model.snapshot().position_quantity, D("2"))
        self.assertEqual(self.model.snapshot().sequence, 3)


    def test_snapshots_are_recorded_after_each_valid_event(self):
        first = self.model.apply(EntryFill("e1", 1, D("1"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("1"), D("95")))
        self.assertEqual(len(self.model.history), 2)
        self.assertEqual(self.model.history[0], first)
        self.assertEqual(self.model.history[0].exposure_status, ExposureStatus.UNPROTECTED)
        self.assertTrue(all(not item.authorized for item in self.model.history))


    def test_every_exposure_classification_is_unauthorized(self):
        self.model.apply(EntryFill("e1", 1, D("1"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("1"), D("95")))
        self.model.apply(StopAccepted("r2", 3, "s1", D("1")))
        self.model.apply(DuplicateStopRequest("r3", 4, "s1"))
        self.assertEqual(self.model.snapshot().exposure_status, ExposureStatus.UNCERTAIN)
        self.assertTrue(all(not item.authorized for item in self.model.history))


