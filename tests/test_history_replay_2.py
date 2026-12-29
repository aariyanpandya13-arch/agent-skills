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


    def test_unanchored_ticker_and_ending_mismatch_block(self):
        t = datetime(2026, 12, 20, 9, tzinfo=UTC)
        f = (fill("new", 1, t, "BUY", 1, ticker="NEW"),)
        self.assertIn("unanchored_inventory", self.codes(inp(fills=f, ending=())))
        f = (fill("buy", 1, t, "BUY", 1),)
        self.assertIn("ending_inventory_mismatch", self.codes(inp(fills=f, ending=(OpeningPosition("ABC", D(12)),))))
        self.assertIn("unanchored_inventory", self.codes(inp(ending=(OpeningPosition("NEW", D(0)),))))


    def test_unsupported_splits_transfers_and_nonpositive_fills_block(self):
        t = datetime(2026, 12, 20, 9, tzinfo=UTC)
        for action in ("SPLIT", "TRANSFER_IN", "UNKNOWN"):
            f = (fill("x", 1, t, action, 1),)
            self.assertIn("unsupported_action", self.codes(inp(fills=f)))
        self.assertIn("invalid_fill_quantity", self.codes(inp(fills=(fill("z", 1, t, "BUY", 0),))))


    def test_stale_or_naive_times_block(self):
        x = inp()
        self.assertIn("stale_snapshot", self.codes(replace(x, max_age=timedelta(seconds=1))))
        self.assertIn("invalid_timestamp", self.codes(replace(x, evaluated_at=datetime(2026, 12, 22, 16))))
        naive = (fill("n", 1, datetime(2026, 12, 20, 9), "BUY", 1),)
        self.assertIn("invalid_fill_timestamp", self.codes(inp(fills=naive)))


    def test_hostile_decimal_context_cannot_round_replay(self):
        fs = (fill("a", 1, datetime(2026, 12, 20, 9, tzinfo=UTC), "BUY", "0.01"),
              fill("b", 2, datetime(2026, 12, 20, 10, tzinfo=UTC), "BUY", "0.02"))
        x = inp(fills=fs, ending=(OpeningPosition("ABC", D("10.03")),))
        with localcontext() as ctx:
            ctx.prec = 1
            ctx.traps[Inexact] = True
            r = replay(x)
        self.assertTrue(r.consistent)


    def test_pass_is_only_a_caller_claim_not_verification_or_authority(self):
        x = inp(ending=(OpeningPosition("ABC", D(10)),))
        r = replay(x)
        self.assertTrue(r.consistent)
        self.assertFalse(r.broker_verified)
        self.assertFalse(r.order_authorized)
        self.assertFalse(r.trade_permission)
        self.assertEqual("SYNTHETIC/UNVERIFIED", r.label)
        self.assertIn("Caller-supplied", r.warning)
        self.assertIn("chronology", r.warning)


    def test_arbitrary_bounded_fill_amounts_preserve_exact_inventory(self):
        # Integer hundredths span tiny fractions through the accepted 100-digit
        # coefficient limit; replay must conserve inventory without rounding.
        rng = random.Random(20261222)
        cases = (1, 99, 10**20 + 37, 10**98 + 12345) + tuple(
            rng.randrange(1, 10**98) for _ in range(64))
        when = datetime(2026, 12, 20, 9, tzinfo=UTC)
        for seed in cases:
            start_units = seed * 7 + 13
            buy_units = seed * 3 + 1
            sell_units = seed * 2 + 1
            opening_qty = D(f"{start_units}E-2")
            buy_qty = D(f"{buy_units}E-2")
            sell_qty = D(f"{sell_units}E-2")
            with localcontext() as ctx:
                ctx.prec = 512
                expected = opening_qty + buy_qty - sell_qty
            fs = (LedgerFill("buy", 1, when, "ABC", "BUY", buy_qty),
                  LedgerFill("sell", 2, when, "ABC", "SELL", sell_qty))
            x = inp(opening=(OpeningPosition("ABC", opening_qty),), fills=fs,
                    ending=(OpeningPosition("ABC", expected),))
            with self.subTest(seed=seed):
                r = replay(x)
                self.assertTrue(r.consistent, r.discrepancies)
                self.assertEqual(expected, r.computed_ending[0].quantity)


    def test_malformed_sequence_bools_decimals_and_missing_snapshots_fail_closed(self):
        when = datetime(2026, 12, 20, 9, tzinfo=UTC)
        good = fill("ok", 1, when, "BUY", 1)
        x = inp(fills=(good,), ending=(OpeningPosition("ABC", D(11)),))
        mutations = (
            replace(x, fills=(replace(good, sequence=True),)),
            replace(x, sequence_first=True),
            replace(x, sequence_last=True),
            replace(x, opening_inventory=None),
            replace(x, ending_inventory=None),
            replace(x, fills=None),
            replace(x, opening_inventory=(OpeningPosition("ABC", D("NaN")),)),
            replace(x, ending_inventory=(OpeningPosition("ABC", D("Infinity")),)),
            replace(x, opening_inventory=(OpeningPosition("ABC", D("1E101")),)),
            replace(x, fills=(replace(good, quantity=D("1E-101")),)),
        )
        for bad in mutations:
            with self.subTest(bad=bad):
                report = replay(bad)
                self.assertFalse(report.consistent)
                self.assertEqual((), report.computed_ending)


    def test_unsupported_transfers_never_get_arithmetic_credit(self):
        when = datetime(2026, 12, 20, 9, tzinfo=UTC)
        for action in ("TRANSFER", "TRANSFER_IN", "TRANSFER_OUT", "DEPOSIT", "WITHDRAWAL"):
            with self.subTest(action=action):
                f = fill("x", 1, when, action, 1)
                r = replay(inp(fills=(f,), ending=(OpeningPosition("ABC", D(10)),)))
                self.assertFalse(r.consistent)
                self.assertEqual((), r.computed_ending)
                self.assertIn("unsupported_action", {d.code for d in r.discrepancies})


