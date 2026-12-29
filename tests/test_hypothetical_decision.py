import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from budget import guard
from research.hypothetical_decision import (
    FrozenParameters, NormalizedAccountSnapshot, Quote, assess_hypothetical,
)

D = Decimal
UTC = timezone.utc
NOW = datetime(2026, 12, 24, 21, 10, tzinfo=UTC)
PARAMS = FrozenParameters("frozen-v1", 20, D("0.05"))


def bars(now=NOW, growth=D("0.01"), n=21):
    last = now.date() - timedelta(days=1)
    rows = []
    for i in range(n):
        close = D("100") * (D(1) + growth) ** i
        rows.append({"date": (last - timedelta(days=n - 1 - i)).isoformat(),
                     "open": float(close), "high": float(close * D("1.01")),
                     "low": float(close * D("0.99")), "close": float(close)})
    return rows


def data(series=None, now=NOW):
    series = series or {"AAA": bars(now)}
    bench = bars(now, D("0.002"), len(next(iter(series.values()))))
    return series, bench


def snapshot(now=NOW, **changes):
    base = NormalizedAccountSnapshot(
        scope="offline-demo", captured_at=now, equity_gbp=D("500"),
        day_open_equity_gbp=D("500"), peak_equity_gbp=D("500"),
        daily_realized_pnl_gbp=D("0"), consecutive_losses=0,
        trading_day_utc=now.date(), account_scope_confirmed=True, complete=True,
        clock_trusted=True, equity_scope_confirmed=True, fx_conversion_confirmed=True,
        holdings_scope_confirmed=True, holdings_complete=True, holdings=(),
        orders_complete=True, orders=(), state_consistent=True,
        drawdown_halt_latched=False, manual_reset_approved=False,
    )
    return replace(base, **changes)


def quote(symbol="AAA", price="777", when=None):
    return Quote(symbol, D(price), when or NOW - timedelta(seconds=1))


def run(series=None, bench=None, account=None, q=None, params=PARAMS, now=NOW):
    if series is None or bench is None:
        series, bench = data(series, now)
    return assess_hypothetical(series, bench, params, account or snapshot(now),
                               q or quote(), now_utc=now, trusted_utc=now)


class HypotheticalDecisionTests(unittest.TestCase):
    def test_happy_path_uses_independent_quote_and_is_non_actionable(self):
        rows = bars()
        out = run({"AAA": rows})
        self.assertEqual(out.status, "ASSESSED_HYPOTHETICALLY")
        self.assertEqual(out.symbol, "AAA")
        self.assertEqual(out.quote_price_gbp, D("777"))
        self.assertTrue(out.risk_guard_approved and out.budget_guard_approved)
        self.assertTrue(out.non_actionable and out.hypothetical_only)
        self.assertIs(out.broker_verified, False)
        self.assertIs(out.order_authorized, False)
        self.assertFalse(hasattr(out, "quantity"))
        self.assertFalse(hasattr(out, "notional_gbp"))
        self.assertNotEqual(out.quote_price_gbp, D(str(rows[-1]["close"])))

    def test_deterministic_lexical_tie_break(self):
        out = run({"ZZZ": bars(), "AAA": bars()})
        self.assertEqual(out.symbol, "AAA")

    def test_no_positive_momentum_means_no_selection(self):
        out = run({"AAA": bars(growth=D("-0.01"))})
        self.assertEqual(out.status, "BLOCKED")
        self.assertIsNone(out.symbol)
        self.assertIn("no_positive_momentum", out.reasons)

    def test_quote_for_old_symbol_blocks_when_universe_selects_new_symbol(self):
        rows = {"AAA": bars(growth=D("0.005")), "BBB": bars(growth=D("0.02"))}
        out = run(rows, q=quote("AAA"))
        self.assertEqual(out.symbol, "BBB")
        self.assertIn("quote_symbol_mismatch", out.reasons)
        self.assertFalse(out.risk_guard_approved)
        self.assertFalse(out.budget_guard_approved)

    def test_quote_must_be_fresh_separate_and_aligned(self):
        out = run(q=quote(when=NOW - timedelta(seconds=6)))
        self.assertEqual(out.status, "BLOCKED")
        self.assertIn("missing_stale_or_misaligned_quote", out.reasons)

    def test_stale_and_current_incomplete_history_fail_closed(self):
        s = {"AAA": bars(now=NOW - timedelta(days=5))}
        bench = bars(now=NOW - timedelta(days=5))
        out = run(s, bench, now=NOW)
        self.assertEqual(out.status, "BLOCKED")
        self.assertIn("validation_or_guard_exception_fail_closed", out.reasons)

        today_s, today_b = data(now=NOW)
        today_s = {"AAA": [dict(x) for x in today_s["AAA"]]}
        today_b = [dict(x) for x in today_b]
        for row in (today_s["AAA"][-1], today_b[-1]):
            row["date"] = NOW.date().isoformat()
        out2 = run(today_s, today_b)
        self.assertEqual(out2.status, "BLOCKED")

    def test_inconsistent_equity_state_denied_by_both_guards(self):
        out = run(account=snapshot(peak_equity_gbp=D("490")))
        self.assertEqual(out.status, "BLOCKED")
        self.assertFalse(out.risk_guard_approved)
        self.assertFalse(out.budget_guard_approved)

    def test_existing_position_is_cross_mapped_and_blocks_both_guards(self):
        holding = guard.Holding("HOLD", D("1"), D("100"), "GBP", D("1"), NOW, True)
        out = run(account=snapshot(holdings=(holding,)))
        self.assertEqual(out.status, "BLOCKED")
        self.assertFalse(out.risk_guard_approved)
        self.assertFalse(out.budget_guard_approved)
        self.assertIn("position_limit_reached", out.reasons)
        self.assertIn("existing_position_blocks_new_position", out.reasons)

    def test_pending_order_blocks_budget_even_if_risk_engine_would_approve(self):
        out = run(account=snapshot(orders=("OPEN",)))
        self.assertEqual(out.status, "BLOCKED")
        self.assertIs(out.risk_guard_approved, True)
        self.assertIs(out.budget_guard_approved, False)
        self.assertIn("pending_or_unknown_order_blocks_new_position", out.reasons)

    def test_scope_equity_and_timestamp_unknown_or_malformed_fails_closed(self):
        cases = [snapshot(account_scope_confirmed=False),
                 snapshot(equity_scope_confirmed=False),
                 snapshot(captured_at=NOW - timedelta(seconds=31)),
                 snapshot(equity_gbp=D("NaN")),
                 snapshot(holdings=None),
                 snapshot(orders=None),
                 snapshot(clock_trusted=False),
                 snapshot(fx_conversion_confirmed=False)]
        for acct in cases:
            with self.subTest(account=acct):
                out = run(account=acct)
                self.assertEqual(out.status, "BLOCKED")
                self.assertTrue(not out.risk_guard_approved or not out.budget_guard_approved)

    def test_account_quote_skew_blocks_even_with_fresh_quote(self):
        acct = snapshot(captured_at=NOW - timedelta(seconds=7))
        out = run(account=acct, q=quote(when=NOW - timedelta(seconds=1)))
        self.assertEqual(out.status, "BLOCKED")

    def test_guard_exceptions_fail_closed(self):
        with patch("research.hypothetical_decision.budget_guard.assess",
                   side_effect=RuntimeError("simulated guard failure")):
            out = run()
        self.assertEqual(out.status, "BLOCKED")
        self.assertEqual(out.reasons, ("validation_or_guard_exception_fail_closed",))
        self.assertIs(out.broker_verified, False)
        self.assertIs(out.order_authorized, False)


if __name__ == "__main__":
    unittest.main()
