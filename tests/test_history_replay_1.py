import random
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, Inexact, localcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from history_replay import LedgerFill, OpeningPosition, ReplayInput, replay

UTC = timezone.utc
OPEN = datetime(2026, 12, 20, 8, tzinfo=UTC)
END = datetime(2026, 12, 21, 10, tzinfo=UTC)
CAPTURE = datetime(2026, 12, 22, 16, 0, tzinfo=UTC)
EVAL = CAPTURE + timedelta(minutes=2)


def inp(opening=(OpeningPosition("ABC", D("10")),), fills=(), ending=(), **kw):
    defaults = dict(opening_at=OPEN, opening_anchor="caller-anchor-7",
        opening_inventory_complete=True, opening_inventory=opening, fills=fills,
        pages_seen=1, all_pages_complete=True, sequence_complete=True,
        sequence_first=1 if fills else None, sequence_last=len(fills) if fills else None,
        ending_at=END, ending_inventory_complete=True, ending_inventory=ending,
        captured_at=CAPTURE, evaluated_at=EVAL, max_age=timedelta(minutes=5))
    defaults.update(kw)
    return ReplayInput(**defaults)


def fill(trade_id, seq, when, action, qty, ticker="ABC"):
    return LedgerFill(trade_id, seq, when, ticker, action, D(str(qty)))


class HistoryReplayTests(unittest.TestCase):
    def codes(self, data):
        return {d.code for d in replay(data).discrepancies}


    def test_buy_and_full_sale_replay_to_zero(self):
        fs = (fill("trade-1", 1, datetime(2026, 12, 20, 9, tzinfo=UTC), "BUY", 3),
              fill("trade-2", 2, datetime(2026, 12, 20, 10, tzinfo=UTC), "SELL", 13))
        r = replay(inp(fills=fs, ending=()))
        self.assertTrue(r.consistent)
        self.assertEqual((OpeningPosition("ABC", D(0)),), r.computed_ending)


    def test_timezone_offsets_compare_as_instants(self):
        fs = (fill("t1", 1, datetime(2026, 12, 20, 11, tzinfo=timezone(timedelta(hours=2))), "BUY", 1),
              fill("t2", 2, datetime(2026, 12, 20, 9, 30, tzinfo=UTC), "SELL", 1))
        self.assertTrue(replay(inp(fills=fs, ending=(OpeningPosition("ABC", D(10)),))).consistent)


    def test_manual_inventory_and_empty_ledger_are_preserved(self):
        inv = (OpeningPosition("ABC", D(10)), OpeningPosition("MANUAL", D("2.50")))
        r = replay(inp(opening=inv, ending=inv))
        self.assertTrue(r.consistent)


    def test_padded_ticker_alias_cannot_hide_duplicate_position(self):
        t = datetime(2026, 12, 20, 9, tzinfo=UTC)
        fs = (fill("a", 1, t, "SELL", 1, ticker="ABC"),
              fill("b", 2, t, "SELL", 1, ticker="ABC "))
        report = replay(inp(
            opening=(OpeningPosition("ABC", D(1)), OpeningPosition("ABC ", D(1))),
            fills=fs,
            ending=(),
        ))
        self.assertFalse(report.consistent)
        self.assertIn("invalid_opening_position", {d.code for d in report.discrepancies})
        self.assertEqual((), report.computed_ending)


    def test_padded_trade_identity_fails_closed(self):
        t = datetime(2026, 12, 20, 9, tzinfo=UTC)
        fs = (fill("same-id", 1, t, "BUY", 1),
              fill(" same-id ", 2, t, "SELL", 1))
        report = replay(inp(fills=fs, ending=(OpeningPosition("ABC", D(10)),)))
        self.assertFalse(report.consistent)
        self.assertIn("invalid_trade_id", {d.code for d in report.discrepancies})
        self.assertEqual((), report.computed_ending)


    def test_incomplete_pages_and_sequence_fail_closed(self):
        x = inp()
        self.assertIn("incomplete_history_pages", self.codes(replace(x, all_pages_complete=False)))
        self.assertIn("incomplete_history_pages", self.codes(replace(x, pages_seen=0)))
        fs = (fill("a", 1, datetime(2026, 12, 20, 9, tzinfo=UTC), "BUY", 1),
              fill("b", 3, datetime(2026, 12, 20, 10, tzinfo=UTC), "SELL", 1))
        self.assertIn("sequence_gap_or_order", self.codes(inp(fills=fs, ending=(OpeningPosition("ABC", D(10)),))))
        self.assertIn("incomplete_sequence", self.codes(replace(x, sequence_complete=False)))


    def test_timestamp_order_and_inventory_claims_fail_closed(self):
        t1 = datetime(2026, 12, 20, 10, tzinfo=UTC)
        t2 = datetime(2026, 12, 20, 9, tzinfo=UTC)
        fs = (fill("a", 1, t1, "BUY", 1), fill("b", 2, t2, "SELL", 1))
        self.assertIn("timestamp_order_mismatch", self.codes(inp(fills=fs, ending=(OpeningPosition("ABC", D(10)),))))
        x = inp()
        self.assertIn("unanchored_inventory", self.codes(replace(x, opening_inventory_complete=False)))
        self.assertIn("unanchored_inventory", self.codes(replace(x, opening_anchor=" ")))
        self.assertIn("incomplete_ending_inventory", self.codes(replace(x, ending_inventory_complete=False)))


    def test_duplicate_ids_and_unknown_record_type_fail_closed(self):
        t = datetime(2026, 12, 20, 9, tzinfo=UTC)
        fs = (fill("same", 1, t, "BUY", 1), fill("same", 2, t, "SELL", 1))
        x = inp(fills=fs, ending=(OpeningPosition("ABC", D(10)),))
        self.assertIn("duplicate_trade_id", self.codes(x))
        self.assertIn("invalid_fill", self.codes(replace(x, fills=(object(),))))


    def test_full_sale_ok_but_oversell_and_negative_holdings_block(self):
        f = (fill("sale", 1, datetime(2026, 12, 20, 9, tzinfo=UTC), "SELL", 10),)
        self.assertTrue(replay(inp(fills=f, ending=())).consistent)
        over = (fill("over", 1, datetime(2026, 12, 20, 9, tzinfo=UTC), "SELL", 11),)
        self.assertIn("negative_holding", self.codes(inp(fills=over)))
        self.assertIn("invalid_opening_position", self.codes(inp(opening=(OpeningPosition("ABC", D(-1)),))))
        self.assertIn("invalid_ending_position", self.codes(inp(ending=(OpeningPosition("ABC", D(-1)),))))


