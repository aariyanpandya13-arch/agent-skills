import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

from risk.engine import AccountState, Intent, assess

UTC = timezone.utc
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=UTC)

def good_intent(**changes):
    return replace(Intent("TEST", D("100"), D("99"), NOW), **changes)

def good_account(**changes):
    base = AccountState(
        equity=D("500"), day_open_equity=D("500"), peak_equity=D("500"),
        daily_realized_pnl=D("0"), consecutive_losses=0, positions=(),
        captured_at=NOW, trading_day_utc=date(2026, 12, 22),
        account_scope_confirmed=True, holdings_scope_confirmed=True,
        broker_state_matches=True, drawdown_halt_latched=False)
    return replace(base, **changes)

class RiskEngineTests(unittest.TestCase):
    def plan(self, intent=None, account=None, now=NOW, trusted=NOW):
        return assess(intent or good_intent(), account or good_account(),
                      now_utc=now, trusted_utc=trusted)

    def test_valid_plan_uses_exact_decimal_risk_and_budget_caps(self):
        p = self.plan()
        self.assertTrue(p.approved, p.reasons)
        self.assertEqual(p.quantity, D("2.500"))
        self.assertEqual(p.notional_gbp, D("250.000"))
        self.assertEqual(p.planned_stop_risk_gbp, D("2.500"))
        self.assertEqual(p.risk_limit_gbp, D("2.500"))

    def test_budget_is_hard_cap_and_risk_scales_with_equity(self):
        p = self.plan(good_intent(stop=D("99.5")))
        self.assertEqual(p.quantity, D("5.000"))
        self.assertEqual(p.notional_gbp, D("500.000"))
        p = self.plan(account=good_account(equity=D("100"), day_open_equity=D("100"), peak_equity=D("100")))
        self.assertEqual(p.risk_limit_gbp, D("0.500"))
        self.assertEqual(p.planned_stop_risk_gbp, D("0.500"))

    def test_daily_loss_threshold_is_inclusive(self):
        p = self.plan(account=good_account(daily_realized_pnl=D("-10")))
        self.assertIn("daily_loss_limit_reached", p.reasons)
        self.assertFalse(p.approved)

    def test_unrealized_equity_fall_trips_daily_halt_even_when_realized_zero(self):
        p = self.plan(account=good_account(equity=D("485"), daily_realized_pnl=D("0")))
        self.assertFalse(p.approved)
        self.assertIn("daily_loss_limit_reached", p.reasons)
        p = self.plan(account=good_account(equity=D("490"), daily_realized_pnl=D("0")))
        self.assertIn("daily_loss_limit_reached", p.reasons)
        p = self.plan(account=good_account(equity=D("490.01"), daily_realized_pnl=D("0")))
        self.assertTrue(p.approved, p.reasons)

    def test_peak_must_not_be_below_current_or_day_open_equity(self):
        for account in (good_account(equity=D("501"), peak_equity=D("500")),
                        good_account(day_open_equity=D("501"), peak_equity=D("500"))):
            p = self.plan(account=account)
            self.assertFalse(p.approved)
            self.assertIn("inconsistent_peak_equity", p.reasons)

    def test_extreme_finite_decimals_are_bounded_and_fail_closed(self):
        huge = D("1E+999999999")
        tiny = D("1E-999999999")
        for intent, account in (
            (good_intent(entry=huge), good_account()),
            (good_intent(stop=tiny), good_account()),
            (good_intent(), good_account(equity=huge)),
            (good_intent(), good_account(daily_realized_pnl=huge)),
        ):
            p = self.plan(intent=intent, account=account)
            self.assertFalse(p.approved)
            self.assertIsNone(p.quantity)

    def test_three_consecutive_losses_halts(self):
        self.assertIn("consecutive_loss_limit_reached",
                      self.plan(account=good_account(consecutive_losses=3)).reasons)

    def test_hard_peak_drawdown_and_manual_reset_latch(self):
        p = self.plan(account=good_account(equity=D("450")))
        self.assertIn("hard_peak_drawdown_reached", p.reasons)
        p = self.plan(account=good_account(drawdown_halt_latched=True))
        self.assertIn("manual_reset_required", p.reasons)
        p = self.plan(account=good_account(drawdown_halt_latched=True,
                                           manual_reset_approved=True))
        self.assertTrue(p.approved, p.reasons)

    def test_missing_scope_holdings_and_broker_mismatch_fail_closed(self):
        cases = [
            (good_account(equity=None), "missing_equity_scope"),
            (good_account(positions=None), "holdings_scope_unknown"),
            (good_account(holdings_scope_confirmed=None), "holdings_scope_unconfirmed"),
            (good_account(account_scope_confirmed=False), "account_scope_unconfirmed"),
            (good_account(broker_state_matches=False), "broker_state_mismatch_or_unknown"),
            (good_account(broker_state_matches=None), "broker_state_mismatch_or_unknown"),
            (good_account(drawdown_halt_latched=None), "invalid_drawdown_latch"),
            (good_account(positions=("OTHER",)), "position_limit_reached"),
        ]
        for account, reason in cases:
            with self.subTest(reason=reason):
                p = self.plan(account=account)
                self.assertFalse(p.approved)
                self.assertIn(reason, p.reasons)
                self.assertIsNone(p.quantity)

    def test_data_freshness_alignment_and_clock_drift_fail_closed(self):
        cases = [
            (good_intent(quote_at=NOW-timedelta(seconds=6)), good_account(), NOW, NOW, "stale_or_future_quote"),
            (good_intent(quote_at=NOW+timedelta(seconds=3)), good_account(), NOW, NOW, "stale_or_future_quote"),
            (good_intent(quote_at=NOW-timedelta(seconds=5)), good_account(), NOW, NOW+timedelta(seconds=3), "implausible_clock_drift"),
            (good_intent(quote_at=NOW), good_account(captured_at=NOW-timedelta(seconds=31)), NOW, NOW, "stale_or_future_account_state"),
            (good_intent(quote_at=NOW), good_account(captured_at=NOW-timedelta(seconds=6)), NOW, NOW, "misaligned_snapshots"),
            (good_intent(), good_account(trading_day_utc=date(2026, 12, 21)), NOW, NOW, "trading_day_mismatch"),
        ]
        for intent, account, now, trusted, reason in cases:
            with self.subTest(reason=reason):
                p = self.plan(intent=intent, account=account, now=now, trusted=trusted)
                self.assertFalse(p.approved)
                self.assertIn(reason, p.reasons)

    def test_non_utc_or_missing_timestamps_fail_closed(self):
        local = NOW.astimezone(timezone(timedelta(hours=1)))
        for intent, account in [
            (good_intent(quote_at=local), good_account()),
            (good_intent(), good_account(captured_at=None)),
        ]:
            self.assertFalse(self.plan(intent, account).approved)

    def test_invalid_or_nonpositive_price_and_stop_fail_closed(self):
        for bad in (D("NaN"), D("Infinity"), D("-1"), D("0")):
            with self.subTest(value=bad):
                self.assertFalse(self.plan(good_intent(entry=bad)).approved)
                self.assertFalse(self.plan(good_intent(stop=bad)).approved)
        self.assertIn("stop_must_be_below_entry",
                      self.plan(good_intent(stop=D("100"))).reasons)
        self.assertIn("stop_must_be_below_entry",
                      self.plan(good_intent(stop=D("101"))).reasons)
        self.assertFalse(self.plan(good_intent(entry=100.0)).approved)

    def test_invalid_account_numbers_and_counts_fail_closed(self):
        for bad in (D("NaN"), D("Infinity"), D("0"), D("-1")):
            with self.subTest(equity=bad):
                self.assertFalse(self.plan(account=good_account(equity=bad)).approved)
        self.assertIn("missing_or_invalid_daily_pnl",
                      self.plan(account=good_account(daily_realized_pnl=D("NaN"))).reasons)
        self.assertIn("missing_or_invalid_loss_count",
                      self.plan(account=good_account(consecutive_losses=-1)).reasons)
        self.assertFalse(self.plan(good_intent(demo_only=False)).approved)

    def test_too_small_quantity_denied_and_threshold_below_is_allowed(self):
        p = self.plan(good_intent(entry=D("1000000"), stop=D("999999")))
        self.assertFalse(p.approved)
        self.assertIn("no_positive_feasible_quantity", p.reasons)
        self.assertTrue(self.plan(account=good_account(daily_realized_pnl=D("-9.99"))).approved)
        self.assertTrue(self.plan(account=good_account(consecutive_losses=2)).approved)
