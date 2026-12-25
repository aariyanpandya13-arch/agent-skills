import sys
import unittest
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D, localcontext
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shadow import run as shadow
from budget import guard
from reconcile import snapshot
from reconcile.types import Position, PositionSnapshot, Order, Intent, OrderSnapshot, HistorySnapshot, IntentSnapshot

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)


class DeceptiveEnvironment:
    """Non-string input that claims equality with the DEMO marker."""
    def __eq__(self, other):
        return other == "DEMO"

    def __ne__(self, other):
        return not self.__eq__(other)


def valid():
    return shadow.example_input(NOW)


def with_account(data, **kw):
    return replace(data, account=replace(data.account, **kw))


class ShadowRunTests(unittest.TestCase):
    def test_valid_fully_synthetic_empty_account(self):
        result = shadow.run_shadow(valid())
        self.assertTrue(result.input_passed)
        self.assertTrue(result.reconciliation_passed)
        self.assertTrue(result.budget_passed)
        self.assertTrue(result.hypothetical_passed)
        self.assertFalse(result.broker_verified)
        self.assertFalse(result.order_authorized)
        payload = result.as_dict()
        self.assertFalse(payload["broker_verified"])
        self.assertFalse(payload["order_authorized"])
        self.assertIn("SYNTHETIC", payload["label"])


    def test_unknown_or_naive_time_fails_closed(self):
        data = replace(valid(), now_utc=None, trusted_utc=None)
        result = shadow.run_shadow(data)
        self.assertFalse(result.budget_passed)
        self.assertTrue(any("invalid_utc_clock" in r for r in result.budget_reasons))
        naive = NOW.replace(tzinfo=None)
        result = shadow.run_shadow(replace(valid(), now_utc=naive, trusted_utc=naive))
        self.assertFalse(result.hypothetical_passed)


    def test_stale_snapshot_fails_reconciliation_and_budget(self):
        old = NOW - timedelta(seconds=31)
        data = valid()
        data = replace(data, account=replace(data.account, captured_at=old),
                       plan=replace(data.plan, quote_at=old),
                       reconciliation=replace(data.reconciliation, evaluated_at=NOW,
                           positions=replace(data.reconciliation.positions, captured_at=old),
                           active_orders=replace(data.reconciliation.active_orders, captured_at=old),
                           history=replace(data.reconciliation.history, captured_at=old),
                           intents=replace(data.reconciliation.intents, captured_at=old)))
        result = shadow.run_shadow(data)
        self.assertFalse(result.reconciliation_passed)
        self.assertTrue(any("stale_snapshot" in r for r in result.reconciliation_reasons))
        self.assertFalse(result.budget_passed)


    def test_absent_holding_is_explicitly_empty_not_missing(self):
        result = shadow.run_shadow(valid())
        self.assertTrue(result.reconciliation_passed)
        self.assertEqual(result.budget_result.holdings_value_gbp, D("0"))
        self.assertEqual(result.budget_result.budget_used_gbp, D("100"))


    def test_manual_holding_and_reconciliation_position_block_proposal(self):
        data = valid()
        h = guard.Holding("OLD", D("1"), D("40"), "GBP", D("1"), NOW, True)
        rec = data.reconciliation
        rec = replace(rec, positions=PositionSnapshot(NOW, True, (Position("OLD", D("1")),)))
        data = replace(data, account=replace(data.account, holdings=(h,)), reconciliation=rec)
        result = shadow.run_shadow(data)
        self.assertTrue(result.reconciliation_passed)
        self.assertFalse(result.budget_passed)
        self.assertTrue(any("existing_position_blocks_new_position" in r for r in result.budget_reasons))


    def test_pending_open_order_blocks_even_when_reconciliation_is_consistent(self):
        data = valid()
        o = Order("oid", "SYNTH", "BUY", D("1"), D("0"), D("1"), D("0"), "OPEN")
        i = Intent("oid", "SYNTH", "BUY", D("1"), D("0"), D("1"), D("0"), "OPEN", D("0"))
        rec = replace(data.reconciliation,
            active_orders=OrderSnapshot(NOW, True, (o,)),
            intents=IntentSnapshot(NOW, True, (i,)))
        data = replace(data, account=replace(data.account, orders=("OPEN",)), reconciliation=rec)
        result = shadow.run_shadow(data)
        self.assertTrue(result.reconciliation_passed)
        self.assertFalse(result.budget_passed)
        self.assertTrue(any("pending_or_unknown_order_blocks_new_position" in r for r in result.budget_reasons))


    def test_open_order_without_matching_local_intent_is_reconcile_failure_no_false_green(self):
        data = valid()
        o = Order("oid", "SYNTH", "BUY", D("1"), D("0"), D("1"), D("0"), "OPEN")
        rec = replace(data.reconciliation, active_orders=OrderSnapshot(NOW, True, (o,)))
        data = replace(data, account=replace(data.account, orders=("OPEN",)), reconciliation=rec)
        result = shadow.run_shadow(data)
        self.assertFalse(result.reconciliation_passed)
        self.assertFalse(result.budget_passed)
        self.assertFalse(result.hypothetical_passed)
        self.assertIn("reconcile:unknown_active_order", result.reconciliation_reasons)


    def test_broker_local_divergence_is_not_green(self):
        data = valid()
        rec = replace(data.reconciliation, positions=PositionSnapshot(NOW, True, (Position("OTHER", D("1")),)))
        result = shadow.run_shadow(replace(data, reconciliation=rec))
        self.assertFalse(result.input_passed)
        self.assertFalse(result.reconciliation_passed)
        self.assertFalse(result.hypothetical_passed)
        self.assertIn("typed_holdings_position_mismatch", result.input_reasons)


    def test_inconsistent_return_claims_fail_closed(self):
        fake = replace(snapshot.reconcile(valid().reconciliation), broker_verified=True)
        with patch.object(shadow.reconcile_snapshot, "reconcile", return_value=fake):
            result = shadow.run_shadow(valid())
        self.assertFalse(result.reconciliation_passed)
        self.assertIn("unsafe_reconciliation_verification_claim", result.reconciliation_reasons)
        self.assertFalse(result.hypothetical_passed)


    def test_budget_denial_without_reason_cannot_become_false_green(self):
        fake = guard.Result(False, (), D("0"), D("100"), D("100"), D("5"), D("5"))
        with patch.object(shadow.guard, "assess", return_value=fake):
            result = shadow.run_shadow(valid())
        self.assertFalse(result.budget_passed)
        self.assertFalse(result.hypothetical_passed)
        self.assertIn("budget_assessment_denied_without_reason", result.budget_reasons)


