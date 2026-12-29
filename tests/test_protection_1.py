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


    def test_entry_fill_with_no_stop_is_unprotected(self):
        snap = self.model.apply(EntryFill("e1", 1, D("2"), D("100")))
        self.assertEqual(snap.position_quantity, D("2"))
        self.assertEqual(snap.stop_covered_quantity, D("0"))
        self.assertEqual(snap.exposure_status, ExposureStatus.UNPROTECTED)


    def test_entry_filled_then_separate_stop_rejected(self):
        self.model.apply(EntryFill("e1", 1, D("1"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("1"), D("95")))
        snap = self.model.apply(StopRejected("r2", 3, "s1"))
        self.assertEqual(snap.position_quantity, D("1"))
        self.assertEqual(snap.stop_covered_quantity, D("0"))
        self.assertEqual(snap.exposure_status, ExposureStatus.UNPROTECTED)


    def test_delayed_protection_does_not_count_as_coverage(self):
        self.model.apply(StopRequest("r1", 1, "s1", D("1"), D("95")))
        snap = self.model.apply(EntryFill("e1", 2, D("1"), D("100")))
        self.assertEqual(snap.stop_covered_quantity, D("0"))
        self.assertEqual(snap.exposure_status, ExposureStatus.UNCERTAIN)
        snap = self.model.apply(StopDelayed("r2", 3, "s1"))
        self.assertEqual(snap.exposure_status, ExposureStatus.UNCERTAIN)


    def test_ambiguous_timeout_has_no_assumed_coverage_then_late_acceptance(self):
        self.model.apply(EntryFill("e1", 1, D("1"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("1"), D("95")))
        snap = self.model.apply(StopTimeout("r2", 3, "s1"))
        self.assertEqual(snap.stop_covered_quantity, D("0"))
        self.assertEqual(snap.exposure_status, ExposureStatus.UNCERTAIN)
        snap = self.model.apply(StopAccepted("r3", 4, "s1", D("1")))
        self.assertEqual(snap.stop_covered_quantity, D("1"))
        self.assertEqual(snap.exposure_status, ExposureStatus.COVERAGE_MATCHED)


    def test_late_rejection_resolves_ambiguous_timeout(self):
        self.model.apply(EntryFill("e1", 1, D("1"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("1"), D("95")))
        timed_out = self.model.apply(StopTimeout("r2", 3, "s1"))
        self.assertEqual(timed_out.exposure_status, ExposureStatus.UNCERTAIN)
        snap = self.model.apply(StopRejected("r3", 4, "s1"))
        self.assertEqual(snap.stop_covered_quantity, D("0"))
        self.assertEqual(snap.exposure_status, ExposureStatus.UNPROTECTED)


    def test_duplicate_request_is_uncertain_not_assumed_deduplicated(self):
        self.model.apply(EntryFill("e1", 1, D("1"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("1"), D("95")))
        self.model.apply(StopAccepted("r2", 3, "s1", D("1")))
        snap = self.model.apply(DuplicateStopRequest("r3", 4, "s1"))
        self.assertEqual(snap.stop_covered_quantity, D("1"))
        self.assertEqual(snap.exposure_status, ExposureStatus.UNCERTAIN)
        with self.assertRaises(EventError):
            self.model.apply(DuplicateStopRequest("r4", 5, "s1"))


    def test_partial_entry_coverage_is_unprotected_by_remaining_quantity(self):
        self.model.apply(EntryFill("e1", 1, D("3"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("3"), D("95")))
        snap = self.model.apply(StopAccepted("r2", 3, "s1", D("2")))
        self.assertEqual(snap.position_quantity, D("3"))
        self.assertEqual(snap.stop_covered_quantity, D("2"))
        self.assertEqual(snap.exposure_status, ExposureStatus.UNPROTECTED)


    def test_partial_stop_fill_reduces_position_and_coverage(self):
        self.model.apply(EntryFill("e1", 1, D("3"), D("100")))
        self.model.apply(StopRequest("r1", 2, "s1", D("3"), D("95")))
        self.model.apply(StopAccepted("r2", 3, "s1", D("3")))
        snap = self.model.apply(StopFill("f1", 4, "s1", D("1"), D("94")))
        self.assertEqual(snap.position_quantity, D("2"))
        self.assertEqual(snap.stop_covered_quantity, D("2"))
        self.assertEqual(snap.exposure_status, ExposureStatus.COVERAGE_MATCHED)
        self.assertEqual(snap.realized_loss, D("6"))


    def test_full_close_uses_remaining_basis_without_rounding_drift(self):
        self.model.apply(EntryFill("e1", 1, D("1"), D("1")))
        self.model.apply(EntryFill("e2", 2, D("2"), D("2")))
        self.model.apply(StopRequest("r1", 3, "s1", D("3"), D("1")))
        self.model.apply(StopAccepted("a1", 4, "s1", D("3")))
        self.model.apply(StopFill("f1", 5, "s1", D("1"), D("2")))
        snap = self.model.apply(StopFill("f2", 6, "s1", D("2"), D("2")))
        self.assertEqual(snap.realized_pnl, D("1"))
        self.assertEqual(snap.position_quantity, D("0"))
        self.assertEqual(snap.exposure_status, ExposureStatus.FLAT)


