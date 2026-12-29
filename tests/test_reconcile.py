"""Tests use synthetic records only; no broker I/O or schema claims."""
import sys, unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reconcile.types import (Position, Order, Intent, PositionSnapshot, OrderSnapshot,
    HistorySnapshot, IntentSnapshot, ReconcileInput)
from reconcile.snapshot import reconcile
T = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)

def base(active=(), intents=(), positions=(), history=(), prior=False):
    return ReconcileInput("DEMO", "synthetic-scope", T+timedelta(seconds=1), timedelta(minutes=2),
        PositionSnapshot(T, True, tuple(positions)), OrderSnapshot(T, True, tuple(active)),
        HistorySnapshot(T, tuple(history), 1, True), IntentSnapshot(T, True, tuple(intents)), prior)

def sample():
    o=Order("o1","ABC","BUY",D(5),D(2),D(3),D(0),"PARTIALLY_FILLED")
    i=Intent("o1","ABC","BUY",D(5),D(2),D(3),D(0),"PARTIALLY_FILLED",D(7))
    return o,i

class ReconciliationTests(unittest.TestCase):
    def codes(self,x): return {d.code for d in reconcile(x).discrepancies}
    def test_partial_fill_and_nonbot_holdings(self):
        o,i=sample(); r=reconcile(base([o],[i],[Position("ABC",D(9)),Position("OTHER",D(40))]))
        self.assertFalse(r.discrepancies); self.assertFalse(r.trade_permission)
    def test_buy_and_sell_fully_filled(self):
        for side, before, after in (("BUY",12,15),("SELL",5,2)):
            o=Order("x","ABC",side,D(3),D(3),D(0),D(0),"FILLED")
            i=Intent("x","ABC",side,D(3),D(3),D(0),D(0),"FILLED",D(before))
            self.assertFalse(reconcile(base(intents=[i],positions=[Position("ABC",D(after))],history=[o])).discrepancies)
    def test_partial_fill_then_cancel_or_expire_accounts_for_unfilled(self):
        for status in ("CANCELLED","EXPIRED"):
            o=Order("c","ABC","BUY",D(5),D(2),D(0),D(3),status)
            i=Intent("c","ABC","BUY",D(5),D(2),D(0),D(3),status,D(7))
            r=reconcile(base(intents=[i],positions=[Position("ABC",D(9))],history=[o]))
            self.assertFalse(r.discrepancies)
        # A filled terminal order cannot retain cancelled/unfilled units.
        o=Order("c","ABC","BUY",D(5),D(2),D(0),D(3),"FILLED")
        i=Intent("c","ABC","BUY",D(5),D(2),D(0),D(3),"FILLED",D(7))
        self.assertIn("invalid_status_quantities",self.codes(base(intents=[i],positions=[Position("ABC",D(9))],history=[o])))
    def test_side_is_required_and_matched_even_when_other_fields_match(self):
        o,i=sample(); opp=replace(o,side="SELL")
        self.assertIn("order_mismatch",self.codes(base([opp],[i],[Position("ABC",D(9))])))
        self.assertIn("invalid_side",self.codes(base([replace(o,side="BUY-ish")],[i],[Position("ABC",D(9))])))
    def test_empty_records_and_fake_pagination_are_never_verified(self):
        x=base(); r=reconcile(x)
        self.assertFalse(r.discrepancies)
        self.assertEqual("SYNTHETIC/UNVERIFIED",r.label); self.assertFalse(r.broker_verified)
        self.assertFalse(r.trade_permission)
        self.assertIn("provenance",r.warning); self.assertIn("completeness",r.warning)
        # Claimed complete page count with no records passes consistency only, not verification.
        fake=replace(x,history=replace(x.history,pages_seen=999,all_pages_complete=True))
        r=reconcile(fake); self.assertFalse(r.discrepancies); self.assertFalse(r.broker_verified)
        self.assertEqual("SYNTHETIC/UNVERIFIED",r.label)
    def test_false_or_missing_completeness_blocks_empty_snapshot(self):
        x=base()
        self.assertIn("incomplete_history",self.codes(replace(x,history=replace(x.history,all_pages_complete=False))))
        self.assertIn("incomplete_active_orders",self.codes(replace(x,active_orders=replace(x.active_orders,complete=False))))
        self.assertIn("incomplete_positions",self.codes(replace(x,positions=replace(x.positions,complete=False))))
    def test_scope_time_and_environment_fail_closed(self):
        x=base()
        self.assertIn("wrong_environment",self.codes(replace(x,environment="LIVE")))
        self.assertIn("missing_account_scope",self.codes(replace(x,account_scope=" ")))
        old=T-timedelta(minutes=5)
        stale=replace(x,positions=replace(x.positions,captured_at=old),active_orders=replace(x.active_orders,captured_at=old),history=replace(x.history,captured_at=old),intents=replace(x.intents,captured_at=old))
        self.assertIn("stale_snapshot",self.codes(stale))
        self.assertIn("timestamp_misalignment",self.codes(replace(x,history=replace(x.history,captured_at=T+timedelta(seconds=1)))))
        self.assertIn("invalid_timestamp",self.codes(replace(x,evaluated_at=datetime(2026,5,1,12))))
    def test_missing_unknown_duplicate_and_latched(self):
        o,i=sample(); self.assertIn("unknown_active_order",self.codes(base([o])))
        self.assertIn("missing_order_record",self.codes(base(intents=[i])))
        self.assertIn("duplicate_order_id",self.codes(base([o,o],[i],[Position("ABC",D(9))])))
        self.assertIn("prior_unresolved_latch",self.codes(base(prior=True)))
    def test_quantities_status_positions_and_uncertainty(self):
        o,i=sample()
        self.assertIn("position_mismatch",self.codes(base([o],[i],[Position("ABC",D(8))])))
        bad=replace(o,quantity=D("NaN")); self.assertIn("invalid_order_quantity",self.codes(base([bad],[i],[Position("ABC",D(9))])))
        self.assertIn("invalid_position",self.codes(base(positions=[Position("ABC",D("Infinity"))])))
        self.assertIn("quantity_conservation",self.codes(base([replace(o,remaining=D(2))],[i],[Position("ABC",D(9))])))
        self.assertIn("uncertain_intent",self.codes(base([o],[replace(i,certainty="UNCERTAIN")],[Position("ABC",D(9))])))

if __name__ == "__main__": unittest.main()
