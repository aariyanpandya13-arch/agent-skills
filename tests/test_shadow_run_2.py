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
    def test_reconciliation_exception_isolated_and_fails_closed(self):
        with patch.object(shadow.reconcile_snapshot, "reconcile", side_effect=RuntimeError("x")):
            result = shadow.run_shadow(valid())
        self.assertFalse(result.reconciliation_passed)
        self.assertFalse(result.budget_passed)
        self.assertIn("reconciliation_exception_fail_closed", result.reconciliation_reasons)
        self.assertIn("budget:account_state_inconsistent_or_unknown", result.budget_reasons)


    def test_budget_exception_isolated_and_fails_closed(self):
        with patch.object(shadow.guard, "assess", side_effect=RuntimeError("x")):
            result = shadow.run_shadow(valid())
        self.assertTrue(result.reconciliation_passed)
        self.assertFalse(result.budget_passed)
        self.assertIn("budget_exception_fail_closed", result.budget_reasons)


    def test_fail_each_subsystem_including_adapter_missing_data(self):
        data = with_account(valid(), holdings_complete=False)
        result = shadow.run_shadow(data)
        self.assertFalse(result.input_passed)
        self.assertFalse(result.reconciliation_passed)
        self.assertFalse(result.budget_passed)
        self.assertIn("all_account_holdings_claim_missing", result.input_reasons)


    def test_missing_or_unsupported_snapshot_input_fails_closed(self):
        data = valid()
        broken = replace(data.reconciliation, positions=None)
        result = shadow.run_shadow(replace(data, reconciliation=broken))
        self.assertFalse(result.input_passed)
        self.assertFalse(result.reconciliation_passed)
        self.assertFalse(result.hypothetical_passed)
        self.assertIn("typed_adapter_exception_fail_closed", result.input_reasons)


    def test_unexpected_reconciliation_result_type_fails_closed(self):
        with patch.object(shadow.reconcile_snapshot, "reconcile", return_value=object()):
            result = shadow.run_shadow(valid())
        self.assertFalse(result.reconciliation_passed)
        self.assertIn("unexpected_reconciliation_result_type", result.reconciliation_reasons)


    def test_environment_must_be_exact_demo_string(self):
        data = valid()
        rec = replace(data.reconciliation, environment=DeceptiveEnvironment())
        result = shadow.run_shadow(replace(data, reconciliation=rec))
        self.assertFalse(result.input_passed)
        self.assertFalse(result.hypothetical_passed)
        self.assertIn("synthetic_environment_not_demo", result.input_reasons)


    def test_hostile_decimal_context_cannot_round_invalid_terminal_order_green(self):
        data = valid()
        # Exact total is 1000.00000001, but a precision-1 global context rounds
        # the baseline reconciler's sums/subtractions to 1000.
        order = Order("bad-ledger", "SYNTH", "BUY", D("1000"), D("0.00000001"),
                      D("0"), D("1000"), "CANCELLED")
        rec = replace(data.reconciliation,
                      history=HistorySnapshot(NOW, (order,), 1, True))
        data = replace(data, account=replace(data.account, orders=("CANCELLED",)),
                       reconciliation=rec)
        with localcontext() as ctx:
            ctx.prec = 1
            result = shadow.run_shadow(data)
        self.assertFalse(result.reconciliation_passed)
        self.assertFalse(result.budget_passed)
        self.assertFalse(result.hypothetical_passed)


    def test_unlinked_filled_history_repro_cannot_pass_hypothetically(self):
        data = valid()
        # Filled manual BUY is in complete history, but the synthetic current
        # holdings/positions are empty and there is no local intent.
        order = Order("manual-1", "SYNTH", "BUY", D("1"), D("1"), D("0"),
                      D("0"), "FILLED")
        rec = replace(data.reconciliation,
                      history=HistorySnapshot(NOW, (order,), 1, True))
        data = replace(data, account=replace(data.account, orders=("FILLED",)),
                       reconciliation=rec)
        result = shadow.run_shadow(data)
        self.assertFalse(result.input_passed)
        self.assertFalse(result.reconciliation_passed)
        self.assertFalse(result.hypothetical_passed)
        self.assertIn("executed_history_chronology_unverified", result.input_reasons)


    def test_even_linked_completed_fill_is_blocked_without_replay_provenance(self):
        data = valid()
        order = Order("linked-1", "SYNTH", "BUY", D("1"), D("1"), D("0"),
                      D("0"), "FILLED")
        intent = Intent("linked-1", "SYNTH", "BUY", D("1"), D("1"), D("0"),
                        D("0"), "FILLED", D("0"))
        rec = replace(data.reconciliation,
                      positions=PositionSnapshot(NOW, True, (Position("SYNTH", D("1")),)),
                      history=HistorySnapshot(NOW, (order,), 1, True),
                      intents=IntentSnapshot(NOW, True, (intent,)))
        holding = guard.Holding("SYNTH", D("1"), D("100"), "GBP", D("1"), NOW, True)
        data = replace(data, account=replace(data.account, holdings=(holding,),
                                             orders=("FILLED",)),
                       reconciliation=rec)
        result = shadow.run_shadow(data)
        self.assertFalse(result.hypothetical_passed)
        self.assertIn("executed_history_chronology_unverified", result.input_reasons)


    def test_malformed_history_filled_quantity_fails_closed(self):
        data = valid()
        order = Order("bad-fill", "SYNTH", "BUY", D("1"), D("NaN"), D("0"),
                      D("0"), "FILLED")
        rec = replace(data.reconciliation,
                      history=HistorySnapshot(NOW, (order,), 1, True))
        data = replace(data, account=replace(data.account, orders=("FILLED",)),
                       reconciliation=rec)
        result = shadow.run_shadow(data)
        self.assertFalse(result.hypothetical_passed)
        self.assertIn("history_filled_quantity_invalid", result.input_reasons)


