"""Offline fixture-only exercise of snapshot, safety and research components."""
from __future__ import annotations

import copy
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from broker.snapshot_evidence import (
    ACTIVE_ORDERS_ROUTE, HISTORY_ROUTE, POSITIONS_ROUTE, SUMMARY_ROUTE,
    EndpointCapture, ManualAssertions,
)
from broker_mapping import MappingContext
from broker_mapping.fixtures import SYNTHETIC_ACCOUNT_SUMMARY, SYNTHETIC_OPEN_POSITIONS
from integration.offline_research_safety import run_synthetic_research_review
from integration.offline_safety_review import review_offline_safety
from integration.snapshot_gap_report import build_gap_report
from operator_latch import OperatorLatch
from reader.demo_snapshot import DemoSnapshotCollector, SnapshotError
from research.costed_holdout import TradingCosts
from safety.preflight_evidence import GATE_BINDINGS

NOW = datetime(2026, 12, 27, 19, 0, tzinfo=timezone.utc)
ACCOUNT_ID = 987654321
SCENARIO = "e2e-fixture-account-history-001"


class Clock:
    def __init__(self): self.now = NOW
    def __call__(self): return self.now


class FixtureTransport:
    """Only returns invented copies; the orders method is read-only."""
    def __init__(self, summary=None, positions=None):
        self.summary = copy.deepcopy(summary or SYNTHETIC_ACCOUNT_SUMMARY)
        self.positions = copy.deepcopy(positions or SYNTHETIC_OPEN_POSITIONS)
        self.calls = []
    def get_summary(self):
        self.calls.append("summary")
        return copy.deepcopy(self.summary)
    def get_positions(self):
        self.calls.append("positions")
        return copy.deepcopy(self.positions)
    def get_orders(self):
        self.calls.append("orders_read_only")
        return []


def collect(transport=None):
    clock, transport = Clock(), transport or FixtureTransport()
    reader = DemoSnapshotCollector(transport, expected_account_id=ACCOUNT_ID, clock=clock)
    progress = reader.collect()
    while progress.status == "WAITING":
        clock.now = progress.wait_until
        progress = reader.collect()
    return progress.snapshot, transport, clock


def validation(at):
    """Fabricated input assertions, never independently authenticated."""
    return {
        "context": MappingContext("demo", ACCOUNT_ID, True),
        "assertions": ManualAssertions(True, True, True, True, True),
        "summary": EndpointCapture(SUMMARY_ROUTE, at, True, copy.deepcopy(SYNTHETIC_ACCOUNT_SUMMARY)),
        "positions": EndpointCapture(POSITIONS_ROUTE, at, True, copy.deepcopy(SYNTHETIC_OPEN_POSITIONS)),
        "active_orders": EndpointCapture(ACTIVE_ORDERS_ROUTE, at, True, []),
        "history": EndpointCapture(HISTORY_ROUTE, at, True, [], pages_seen=1),
        "evaluated_at": at, "max_age": timedelta(minutes=1),
        "max_capture_skew": timedelta(seconds=10),
    }


def safety(snapshot, clock, bundle=None):
    return review_offline_safety(
        snapshot, snapshot_validation=bundle or validation(clock.now),
        preflight_evidence=None, assessment_id=SCENARIO, as_of=clock.now,
        expected_bindings={}, now_utc=clock.now,
    )


def bars():
    first = date(2025, 1, 2)
    closes = (10.0, 10.2, 10.1, 10.4, 10.3)
    return {"SYN": [{"date": (first + timedelta(days=i)).isoformat(),
                     "open": c, "high": c + .1, "low": c - .1, "close": c}
                    for i, c in enumerate(closes)]}


class OfflineEndToEndTests(unittest.TestCase):
    def test_synthetic_account_and_history_stay_review_only(self):
        snapshot, transport, clock = collect()
        review = safety(snapshot, clock)
        self.assertEqual(transport.calls.count("summary"), 2)
        self.assertEqual(transport.calls.count("positions"), 2)
        self.assertEqual(transport.calls.count("orders_read_only"), 2)
        self.assertEqual(set(transport.calls), {"summary", "positions", "orders_read_only"})
        self.assertEqual(review.status, "REVIEW_ONLY")
        self.assertEqual(review.snapshot_gap_status, "GAPS_FOUND")
        self.assertTrue(review.snapshot_capture_locally_plausible)
        self.assertNotIn("snapshot_unavailable_or_invalid", review.blockers)
        self.assertIn("snapshot_is_unverified", review.blockers)
        self.assertEqual(review.snapshot_evidence_status, "CONSISTENT_UNVERIFIED")
        self.assertTrue(all(x.endswith("=missing") for x in review.preflight_gate_statuses))
        self.assertEqual(len(review.preflight_gate_statuses), len(GATE_BINDINGS))
        self.assertFalse(review.actual_state_verified or review.evidence_claims_verified)
        self.assertFalse(review.trading_enabled or review.orders_allowed)

        history = bars()
        with tempfile.TemporaryDirectory() as tmp:
            report = run_synthetic_research_review(
                scenario_id=SCENARIO,
                data_provenance={"source": "offline fixture",
                                 "dataset_ref": SCENARIO + ":bars-v1", "synthetic_only": True},
                bars=history,
                signals={history["SYN"][0]["date"]: "SYN", history["SYN"][2]["date"]: None},
                costs=TradingCosts(spread_bps=8, slippage_bps=5, commission_bps=2),
                assessment_at=clock.now.isoformat(), initial_cash_gbp=500.0,
                operator_latch=OperatorLatch(Path(tmp)),
            )
        self.assertEqual(report["run_mode"], "synthetic_offline_research_review_only")
        self.assertEqual(report["simulation_status"], "completed_research_only")
        self.assertEqual(report["history_status"], "structure_checked_source_unverified")
        self.assertFalse(report["data_provenance"]["independently_verified"])
        self.assertFalse(report["data_provenance"]["source_quality_established"])
        self.assertEqual(report["simulation"]["history"]["sessions"], 5)
        self.assertEqual(report["simulation"]["initial_cash_gbp"], 500.0)
        self.assertGreater(len(report["simulation"]["simulated_trades"]), 0)
        self.assertTrue(report["safety"]["risk_status"]["blocks_action"])
        self.assertFalse(report["safety"]["actionable"] or report["safety"]["orders_allowed"]
                         or report["safety"]["trading_enabled"])
        self.assertEqual(snapshot.status, "UNVERIFIED")
        self.assertFalse(snapshot.demo_identity_verified or snapshot.history_complete
                         or snapshot.orders_authorized)

    def test_inconsistent_account_capture_is_rejected(self):
        summary = copy.deepcopy(SYNTHETIC_ACCOUNT_SUMMARY)
        summary["id"] = ACCOUNT_ID + 1
        transport, clock = FixtureTransport(summary=summary), Clock()
        reader = DemoSnapshotCollector(transport, expected_account_id=ACCOUNT_ID, clock=clock)
        self.assertEqual(reader.collect().status, "WAITING")
        clock.now = NOW + timedelta(seconds=5)
        with self.assertRaises(SnapshotError) as caught: reader.collect()
        self.assertEqual(caught.exception.code, "invalid_account_or_positions")
        self.assertEqual(transport.calls.count("orders_read_only"), 2)

    def test_review_blocks_malformed_stale_too_fast_and_incomplete_snapshots(self):
        snapshot, _, clock = collect()
        checks = []
        checks.append((None, clock.now))
        checks.append((snapshot, clock.now + timedelta(seconds=20)))
        reversed_times = list(snapshot.captured_at)
        reversed_times[3] = reversed_times[0] - timedelta(seconds=1)
        checks.append((replace(snapshot, captured_at=tuple(reversed_times)), clock.now))
        fast_times = list(snapshot.captured_at)
        for i in range(3): fast_times[i + 3] = fast_times[i] + timedelta(seconds=1)
        checks.append((replace(snapshot, captured_at=tuple(fast_times)), clock.now))
        checks.append((replace(snapshot, account=replace(snapshot.account, total_value=None)), clock.now))
        for candidate, at in checks:
            with self.subTest(candidate=candidate, at=at):
                result = review_offline_safety(
                    candidate, snapshot_validation=validation(clock.now),
                    preflight_evidence=None, assessment_id=SCENARIO, as_of=at,
                    expected_bindings={}, now_utc=at,
                )
                self.assertIn("snapshot_unavailable_or_invalid", result.blockers)
                self.assertFalse(result.actual_state_verified or result.trading_enabled
                                 or result.orders_allowed)

    def test_research_cash_is_not_a_verified_account_join(self):
        # A scenario label does not join fabricated account and history evidence.
        snapshot, _, clock = collect()
        result = safety(snapshot, clock)
        self.assertTrue(result.snapshot_remains_unverified)
        self.assertIn("research_is_separate", {
            finding.code for finding in build_gap_report(snapshot, now_utc=clock.now).findings
        })
