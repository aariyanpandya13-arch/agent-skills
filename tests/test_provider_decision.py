import json
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from budget.guard import Holding
from research.hypothetical_decision import FrozenParameters, NormalizedAccountSnapshot, Quote
from research.models import ResearchError
from research.provider_decision import assess_provider_research

UTC = timezone.utc
NOW = datetime.now(UTC).replace(microsecond=0)
PARAMS = FrozenParameters("frozen-demo", 2, Decimal("0.05"))
ASSET_SYMBOLS = ("AAA", "BBB")
BENCHMARK = "IDX"
UNITS = {"AAA": "GBP", "BBB": "GBX", "IDX": "GBP"}


def _response(symbol, closes, days=None):
    days = days or [date.today() - timedelta(days=n) for n in (3, 2, 1)]
    rows = {}
    for day, close in zip(days, closes):
        rows[day.isoformat()] = {
            "1. open": str(close), "2. high": str(close + 1),
            "3. low": str(close - 1), "4. close": str(close),
        }
    return json.dumps({"Meta Data": {"2. Symbol": symbol},
                       "Time Series (Daily)": rows}).encode()


def inputs():
    assets = {
        "AAA": _response("AAA", (100, 101, 102)),
        "BBB": _response("BBB", (100, 103, 110)),
    }
    benchmark = _response("IDX", (200, 201, 202))
    return assets, benchmark


def account(**changes):
    base = NormalizedAccountSnapshot(
        scope="offline-demo", captured_at=NOW, equity_gbp=Decimal("500"),
        day_open_equity_gbp=Decimal("500"), peak_equity_gbp=Decimal("500"),
        daily_realized_pnl_gbp=Decimal("0"), consecutive_losses=0,
        trading_day_utc=NOW.date(), account_scope_confirmed=True, complete=True,
        clock_trusted=True, equity_scope_confirmed=True, fx_conversion_confirmed=True,
        holdings_scope_confirmed=True, holdings_complete=True, holdings=(),
        orders_complete=True, orders=(), state_consistent=True,
        drawdown_halt_latched=False, manual_reset_approved=False,
    )
    return replace(base, **changes)


def assess(assets=None, benchmark=None, units=None, confirmed=True, acct=None,
           quote=None, params=PARAMS, now=NOW):
    defaults = inputs()
    assets = defaults[0] if assets is None else assets
    benchmark = defaults[1] if benchmark is None else benchmark
    return assess_provider_research(
        assets, benchmark, benchmark_symbol=BENCHMARK,
        price_unit_by_symbol=UNITS if units is None else units,
        unit_mapping_confirmed=confirmed, parameters=params,
        account=acct or account(),
        quote=quote or Quote("BBB", Decimal("777"), now - timedelta(seconds=1)),
        now_utc=now, trusted_utc=now,
    )


class ProviderDecisionTests(unittest.TestCase):
    def test_mult_asset_conversion_delegates_to_existing_hypothetical_guards(self):
        out = assess()
        self.assertEqual(out.assessment.status, "ASSESSED_HYPOTHETICALLY")
        self.assertEqual(out.assessment.symbol, "BBB")
        self.assertEqual(out.asset_symbols, ASSET_SYMBOLS)
        self.assertEqual(out.benchmark_symbol, BENCHMARK)
        self.assertTrue(out.research_only)
        self.assertFalse(out.actionable)
        self.assertFalse(out.provider_provenance_verified)
        self.assertFalse(out.account_provenance_verified)
        self.assertIs(out.assessment.broker_verified, False)
        self.assertIs(out.assessment.order_authorized, False)
        self.assertFalse(hasattr(out, "quantity"))
        self.assertFalse(hasattr(out.assessment, "quantity"))
        self.assertFalse(hasattr(out.assessment, "notional_gbp"))
        with self.assertRaises(TypeError):
            replace(out, actionable=True)

    def test_gbx_asset_is_scaled_through_explicit_mapping(self):
        out = assess()
        self.assertEqual(out.assessment.status, "ASSESSED_HYPOTHETICALLY")

    def test_same_day_history_is_not_a_completed_daily_calendar(self):
        assets = {
            "AAA": _response("AAA", (100, 101, 102),
                             [date.today() - timedelta(days=n) for n in (2, 1, 0)]),
            "BBB": _response("BBB", (100, 103, 110),
                             [date.today() - timedelta(days=n) for n in (2, 1, 0)]),
        }
        bench = _response("IDX", (200, 201, 202),
                          [date.today() - timedelta(days=n) for n in (2, 1, 0)])
        out = assess(assets=assets, benchmark=bench)
        self.assertEqual(out.assessment.status, "BLOCKED")
        self.assertFalse(out.assessment.risk_guard_approved)
        self.assertFalse(out.assessment.budget_guard_approved)
        self.assertFalse(out.actionable)

    def test_asset_calendar_mismatch_fails_closed(self):
        assets, bench = inputs()
        shifted = [date.today() - timedelta(days=n) for n in (4, 2, 1)]
        assets["BBB"] = _response("BBB", (100, 103, 110), shifted)
        with self.assertRaisesRegex(ResearchError, "exactly matching dates"):
            assess(assets=assets, benchmark=bench)

    def test_benchmark_calendar_mismatch_fails_closed(self):
        assets, bench = inputs()
        shifted = [date.today() - timedelta(days=n) for n in (4, 2, 1)]
        bench = _response("IDX", (200, 201, 202), shifted)
        with self.assertRaisesRegex(ResearchError, "exactly matching dates"):
            assess(assets=assets, benchmark=bench)

    def test_incomplete_unit_mapping_rejected(self):
        units = {"AAA": "GBP", "BBB": "GBX"}
        with self.assertRaisesRegex(ResearchError, "cover each asset and benchmark"):
            assess(units=units)

    def test_extra_unit_key_rejected(self):
        units = dict(UNITS, OTHER="GBP")
        with self.assertRaisesRegex(ResearchError, "cover each asset and benchmark"):
            assess(units=units)

    def test_unsupported_unit_rejected(self):
        units = dict(UNITS, BBB="USD")
        with self.assertRaisesRegex(ResearchError, "GBP or GBX"):
            assess(units=units)

    def test_non_confirmed_unit_mapping_rejected(self):
        with self.assertRaisesRegex(ResearchError, "explicitly confirm"):
            assess(confirmed=False)

    def test_duplicate_asset_benchmark_symbol_rejected(self):
        assets, bench = inputs()
        with self.assertRaisesRegex(ResearchError, "must be unique"):
            assess_provider_research(
                assets, bench, benchmark_symbol="AAA", price_unit_by_symbol=UNITS,
                unit_mapping_confirmed=True, parameters=PARAMS, account=account(),
                quote=Quote("BBB", Decimal("777"), NOW - timedelta(seconds=1)),
                now_utc=NOW, trusted_utc=NOW,
            )

    def test_response_symbol_crosswalk_mismatch_rejected(self):
        assets, bench = inputs()
        assets["BBB"] = _response("OTHER", (100, 103, 110))
        with self.assertRaises(ResearchError):
            assess(assets=assets, benchmark=bench)

    def test_historical_close_cannot_be_reused_as_quote(self):
        # Latest BBB close is GBX 110, or GBP 1.10 after the declared unit conversion.
        q = Quote("BBB", Decimal("1.1"), NOW - timedelta(seconds=1))
        with self.assertRaisesRegex(ResearchError, "must not reuse"):
            assess(quote=q)

    def test_quote_reuse_is_caught_after_float_precision_loss(self):
        # The converter's research rows are floats, so this source close rounds
        # to 110.0 GBX / 1.1 GBP. Exact Decimal comparison against that float
        # would miss the same caller-supplied close and let it appear distinct.
        assets, bench = inputs()
        assets["BBB"] = _response(
            "BBB", (Decimal("100"), Decimal("103"), Decimal("110.00000000000000001"))
        )
        quote = Quote(
            "BBB", Decimal("1.1000000000000000001"), NOW - timedelta(seconds=1)
        )
        with self.assertRaisesRegex(ResearchError, "must not reuse"):
            assess(assets=assets, benchmark=bench, quote=quote)

    def test_quote_for_non_selected_symbol_is_blocked(self):
        out = assess(quote=Quote("AAA", Decimal("777"), NOW - timedelta(seconds=1)))
        self.assertEqual(out.assessment.status, "BLOCKED")
        self.assertIn("quote_symbol_mismatch", out.assessment.reasons)

    def test_stale_separate_quote_is_blocked(self):
        out = assess(quote=Quote("BBB", Decimal("777"), NOW - timedelta(days=1)))
        self.assertEqual(out.assessment.status, "BLOCKED")
        self.assertIn("missing_stale_or_misaligned_quote", out.assessment.reasons)

    def test_false_or_unconfirmed_account_flags_are_never_repaired(self):
        flags = ("account_scope_confirmed", "complete", "clock_trusted",
                 "equity_scope_confirmed", "fx_conversion_confirmed",
                 "holdings_scope_confirmed", "holdings_complete", "orders_complete",
                 "state_consistent")
        for flag in flags:
            with self.subTest(flag=flag):
                out = assess(acct=account(**{flag: False}))
                self.assertEqual(out.assessment.status, "BLOCKED")
                self.assertFalse(out.account_provenance_verified)
                self.assertFalse(out.actionable)

    def test_frozen_parameters_are_required_and_not_tuned(self):
        out = assess(params=PARAMS)
        self.assertEqual(out.assessment.status, "ASSESSED_HYPOTHETICALLY")
        out = assess(params=FrozenParameters("", 2, Decimal("0.05")))
        self.assertEqual(out.assessment.status, "BLOCKED")
        self.assertIn("validation_or_guard_exception_fail_closed", out.assessment.reasons)

    def test_non_quote_object_is_rejected(self):
        with self.assertRaisesRegex(ResearchError, "caller-supplied Quote"):
            assess(quote={"symbol": "BBB", "price_gbp": "777"})

    def test_no_positive_momentum_returns_non_actionable_block(self):
        assets, bench = inputs()
        assets["BBB"] = _response("BBB", (110, 105, 100))
        assets["AAA"] = _response("AAA", (100, 99, 98))
        out = assess(assets=assets, benchmark=bench)
        self.assertEqual(out.assessment.status, "BLOCKED")
        self.assertIn("no_positive_momentum", out.assessment.reasons)
        self.assertFalse(out.actionable)


if __name__ == "__main__":
    unittest.main()
