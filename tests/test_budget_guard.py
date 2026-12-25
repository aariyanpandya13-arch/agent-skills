import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal, localcontext

from budget.guard import Account, Holding, Plan, assess

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)
D = Decimal

def account(**kw):
    base = Account("demo-1", True, True, NOW, True, D("1000"), True, True,
                   True, (), True, (), True)
    return replace(base, **kw)

def plan(**kw):
    base = Plan("SYN", D("100"), D("99"), D("2"), NOW)
    return replace(base, **kw)

class BudgetGuardTests(unittest.TestCase):
    def check_deny(self, a, p=None, code=None):
        r = assess(a, p or plan(), now_utc=NOW, trusted_utc=NOW)
        self.assertFalse(r.allowed_for_hypothetical_analysis)
        self.assertFalse(r.order_authorized)
        if code: self.assertIn(code, r.reasons)
        return r

    def test_explicit_complete_empty_account_passes_hypothetical_only(self):
        r = assess(account(), plan(), now_utc=NOW, trusted_utc=NOW)
        self.assertTrue(r.allowed_for_hypothetical_analysis)
        self.assertEqual(r.holdings_value_gbp, D("0"))
        self.assertEqual(r.proposed_notional_gbp, D("200"))
        self.assertEqual(r.planned_stop_risk_gbp, D("2"))
        self.assertFalse(r.broker_verified); self.assertFalse(r.order_authorized)

    def test_absent_or_incomplete_data_not_treated_as_empty(self):
        self.check_deny(account(holdings=None), code="holdings_missing_or_incomplete")
        self.check_deny(account(holdings_complete=False), code="holdings_missing_or_incomplete")
        self.check_deny(account(orders=None), code="orders_missing_or_incomplete")
        self.check_deny(account(complete=False), code="account_snapshot_incomplete")

    def test_any_holding_blocks_and_all_gbp_values_are_counted(self):
        h1 = Holding("A", D("1"), D("100"), "USD", D("0.8"), NOW, True)
        h2 = Holding("B", D("2"), D("50"), "EUR", D("0.9"), NOW, True)
        r = self.check_deny(account(holdings=(h1, h2)), code="existing_position_blocks_new_position")
        self.assertEqual(r.holdings_value_gbp, D("150"))
        self.assertEqual(r.budget_used_gbp, D("350"))

    def test_pending_or_unknown_orders_block(self):
        self.check_deny(account(orders=("PENDING",)), code="pending_or_unknown_order_blocks_new_position")
        self.check_deny(account(orders=("UNKNOWN",)), code="pending_or_unknown_order_blocks_new_position")

    def test_1_5_percent_stop_risk_rejected(self):
        # £15 risk / £1,000 equity = 1.5%; limit is £5.
        self.check_deny(account(), plan(entry_gbp=D("100"), stop_gbp=D("85"), quantity=D("1")),
                        "planned_stop_risk_exceeds_0_5pct_equity")

    def test_notional_budget_counts_holdings_even_before_position_block(self):
        h = Holding("A", D("1"), D("450"), "GBP", D("1"), NOW, True)
        r = self.check_deny(account(holdings=(h,)), plan(quantity=D("1")), "account_wide_notional_budget_exceeded")
        self.assertEqual(r.budget_used_gbp, D("550"))

    def test_currency_and_scope_confirmation_required(self):
        self.check_deny(account(fx_conversion_confirmed=False), code="equity_currency_conversion_unconfirmed")
        self.check_deny(account(equity_scope_confirmed=False), code="equity_scope_unconfirmed")
        h = Holding("A", D("1"), D("100"), "USD", D("0.8"), NOW, False)
        self.check_deny(account(holdings=(h,)), code="holding_conversion_unconfirmed")

    def test_decimal_float_nonfinite_and_bad_values_fail_closed(self):
        self.check_deny(account(equity_gbp=1000.0), code="invalid_gbp_equity")
        self.check_deny(account(equity_gbp=D("NaN")), code="invalid_gbp_equity")
        self.check_deny(account(), plan(quantity=1.0), "invalid_plan_decimal")

    def test_freshness_clock_and_consistency(self):
        self.check_deny(account(captured_at=NOW-timedelta(seconds=31)), code="account_snapshot_stale_or_invalid_time")
        self.check_deny(account(state_consistent=False), code="account_state_inconsistent_or_unknown")
        self.check_deny(account(clock_trusted=False), code="clock_not_trusted")
        self.check_deny(account(), plan(quote_at=NOW-timedelta(seconds=6)), "plan_quote_stale_or_invalid_time")
        # Known terminal history does not block, but anything ambiguous does.
        ok = assess(account(orders=("FILLED",)), plan(), now_utc=NOW, trusted_utc=NOW)
        self.assertTrue(ok.allowed_for_hypothetical_analysis)
        self.check_deny(account(orders=("MAYBE",)), code="pending_or_unknown_order_blocks_new_position")
        r = assess(account(), plan(), now_utc=NOW, trusted_utc=NOW+timedelta(seconds=3))
        self.assertIn("untrusted_clock_drift", r.reasons)

    def test_holdings_need_fresh_market_value_and_valid_utc_timestamp(self):
        old = Holding("A", D("1"), D("10"), "GBP", D("1"), NOW-timedelta(seconds=31), True)
        self.check_deny(account(holdings=(old,)), code="holding_market_value_stale_or_invalid_time")
        bad = replace(old, valued_at=datetime(2026, 12, 22, 15, 0))
        self.check_deny(account(holdings=(bad,)), code="holding_market_value_stale_or_invalid_time")
        skewed = replace(old, valued_at=NOW-timedelta(seconds=10))
        r = self.check_deny(account(holdings=(skewed,)), code="holding_snapshot_skew")

    def test_threshold_is_inclusive_at_exact_half_percent(self):
        # Exact £5 stop risk on £1,000 equity is allowed (subject to other gates).
        r = assess(account(), plan(entry_gbp=D("100"), stop_gbp=D("95"), quantity=D("1")),
                   now_utc=NOW, trusted_utc=NOW)
        self.assertTrue(r.allowed_for_hypothetical_analysis)
        self.assertEqual(r.risk_limit_gbp, D("5.000"))

    def test_unknown_currency_and_inconsistent_gbp_rate_block(self):
        unknown = Holding("A", D("1"), D("100"), "XYZ", D("1"), NOW, True)
        self.check_deny(account(holdings=(unknown,)), code="ambiguous_holding_identity_or_currency")
        bad_gbp = Holding("A", D("1"), D("100"), "GBP", D("0.9"), NOW, True)
        self.check_deny(account(holdings=(bad_gbp,)), code="invalid_gbp_holding_fx_rate")

    def test_malformed_asset_scope_and_short_holding_block(self):
        self.check_deny(account(), plan(asset="AAPL\\n"), "missing_or_invalid_plan_asset")
        self.check_deny(account(scope="   "), code="account_scope_unconfirmed")
        short = Holding("A", D("-1"), D("100"), "GBP", D("1"), NOW, True)
        r = self.check_deny(account(holdings=(short,)), code="invalid_holding_quantity_or_gbp_value")
        self.assertIn("existing_position_blocks_new_position", r.reasons)

    def test_broken_tzinfo_fails_closed_without_escaping(self):
        class BrokenTZ(tzinfo):
            def utcoffset(self, dt):
                raise RuntimeError("untrusted tzinfo")
        bad_time = datetime(2026, 12, 22, 15, 0, tzinfo=BrokenTZ())
        r = assess(account(captured_at=bad_time), plan(), now_utc=NOW, trusted_utc=NOW)
        self.assertFalse(r.allowed_for_hypothetical_analysis)
        self.assertIn("arithmetic_or_validation_error_fail_closed", r.reasons)
        self.assertIsNone(r.proposed_notional_gbp)

    def test_spoofed_builtin_subclasses_cannot_hide_orders_or_values(self):
        class SpoofStatus(str):
            def upper(self):
                return "FILLED"
        class SpoofDecimal(D):
            def is_finite(self):
                return True
            def copy_abs(self):
                return D("1")
            def as_tuple(self):
                return D("1").as_tuple()
            def __gt__(self, other):
                return True
        class SpoofTuple(tuple):
            def __iter__(self):
                return iter(())
            def __bool__(self):
                return False

        self.check_deny(account(orders=(SpoofStatus("PENDING"),)),
                        code="pending_or_unknown_order_blocks_new_position")
        self.check_deny(account(orders=SpoofTuple(("PENDING",))),
                        code="orders_missing_or_incomplete")
        holding = Holding("A", D("1"), D("100"), "GBP", D("1"), NOW, True)
        self.check_deny(account(holdings=SpoofTuple((holding,))),
                        code="holdings_missing_or_incomplete")
        self.check_deny(account(), plan(quantity=SpoofDecimal("0")),
                        "invalid_plan_decimal")

    def test_decimal_arithmetic_isolated_from_hostile_context(self):
        with localcontext() as ctx:
            ctx.prec = 3
            ctx.Emax = 9
            ctx.Emin = -9
            r = assess(account(equity_gbp=D("1000000000000")),
                       plan(entry_gbp=D("1000000000000"), stop_gbp=D("999999999999"), quantity=D("2")),
                       now_utc=NOW, trusted_utc=NOW)
        self.assertFalse(r.allowed_for_hypothetical_analysis)
        self.assertEqual(r.proposed_notional_gbp, D("2000000000000"))
        self.assertIn("proposed_notional_exceeds_500_gbp", r.reasons)

if __name__ == "__main__":
    unittest.main()
