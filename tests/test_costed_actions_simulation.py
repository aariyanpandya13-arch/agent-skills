"""Synthetic-only tests for corporate-action accounting and costed replay."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
import unittest

from research.corporate_actions import CashDividend, Split
from research.costed_actions_simulation import run_costed_actions_simulation
from research.costed_holdout import TradingCosts
from research.models import ResearchError


class CostedActionsSimulationTests(unittest.TestCase):
    @staticmethod
    def bars(prices: list[float], symbol: str = "SYN"):
        start = date(2024, 1, 1)
        result = []
        for i, price in enumerate(prices):
            result.append({
                "date": (start + timedelta(days=i)).isoformat(),
                "open": price, "high": price + 0.1,
                "low": price - 0.1, "close": price,
            })
        return result

    def test_split_fractional_shares_and_dividend_receivable_payment(self):
        # The 1.5-for-1 split changes quantity only; the test supplies the
        # corresponding synthetic raw post-split price path explicitly.
        prices = [10.0, 10.0, 6.6666666667, 6.6666666667, 6.6666666667]
        bars = {"SYN": self.bars(prices)}
        actions = (
            CashDividend("SYN", "2024-01-04", "2024-01-05", 1.0),
            Split("SYN", "2024-01-03", 1.5),
        )
        result = run_costed_actions_simulation(
            bars, {"2024-01-01": "SYN"}, actions,
            costs=TradingCosts(), initial_cash_gbp=100.0,
        )
        self.assertEqual(result.ending_symbol, "SYN")
        self.assertAlmostEqual(result.ending_shares, 15.0)
        self.assertAlmostEqual(result.dividends_entitled_gbp, 15.0)
        self.assertAlmostEqual(result.dividends_paid_gbp, 15.0)
        self.assertAlmostEqual(result.ending_cash_gbp, 15.0)
        self.assertAlmostEqual(result.ending_receivable_gbp, 0.0)
        self.assertAlmostEqual(result.equity_curve[1].equity_gbp, 100.0, places=7)
        self.assertAlmostEqual(result.equity_curve[2].equity_gbp, 100.0, places=7)
        self.assertAlmostEqual(result.ending_equity_gbp, 115.0, places=7)
        self.assertAlmostEqual(result.net_return, 0.15, places=7)

    def test_unpaid_dividend_is_receivable_not_early_cash(self):
        bars = {"SYN": self.bars([10.0, 10.0, 10.0, 10.0])}
        result = run_costed_actions_simulation(
            bars, {"2024-01-01": "SYN"},
            (CashDividend("SYN", "2024-01-03", "2024-02-01", 0.5),),
            costs=TradingCosts(), initial_cash_gbp=100.0,
        )
        self.assertAlmostEqual(result.ending_cash_gbp, 0.0)
        self.assertAlmostEqual(result.ending_receivable_gbp, 5.0)
        self.assertAlmostEqual(result.ending_equity_gbp, 105.0)
        self.assertEqual(result.dividends_paid_gbp, 0.0)

    def test_pay_date_between_sessions_is_paid_on_next_supplied_session(self):
        bars = {"SYN": self.bars([10.0, 10.0, 10.0, 10.0])}
        bars["SYN"][2]["date"] = "2024-01-04"
        bars["SYN"][3]["date"] = "2024-01-06"
        result = run_costed_actions_simulation(
            bars, {"2024-01-01": "SYN"},
            (CashDividend("SYN", "2024-01-04", "2024-01-05", 0.5),),
            costs=TradingCosts(), initial_cash_gbp=100.0,
        )
        self.assertAlmostEqual(result.dividends_entitled_gbp, 5.0)
        self.assertAlmostEqual(result.dividends_paid_gbp, 5.0)
        self.assertAlmostEqual(result.ending_receivable_gbp, 0.0)
        self.assertAlmostEqual(result.ending_cash_gbp, 5.0)

    def test_ex_date_entitlement_uses_previous_close_even_when_selling_at_ex_open(self):
        # The Jan 2 close signal sells at Jan 3's ex-date open, but entitlement
        # belongs to the shares carried through Jan 2 close, not the ex-open lot.
        bars = {"SYN": self.bars([10.0, 10.0, 9.0, 9.0])}
        result = run_costed_actions_simulation(
            bars,
            {"2024-01-01": "SYN", "2024-01-02": None},
            (CashDividend("SYN", "2024-01-03", "2024-02-01", 0.5),),
            costs=TradingCosts(), initial_cash_gbp=100.0,
        )
        self.assertEqual([trade.date for trade in result.trades], ["2024-01-02", "2024-01-03"])
        self.assertAlmostEqual(result.trades[1].quantity, 10.0)
        self.assertAlmostEqual(result.dividends_entitled_gbp, 5.0)
        self.assertAlmostEqual(result.ending_cash_gbp, 90.0)
        self.assertAlmostEqual(result.ending_receivable_gbp, 5.0)
        self.assertAlmostEqual(result.ending_equity_gbp, 95.0)

    def test_opening_on_ex_date_does_not_receive_previous_close_entitlement(self):
        # A prior-close buy signal first fills at the ex-date open; it cannot
        # retroactively earn a dividend whose entitlement is already fixed.
        bars = {"SYN": self.bars([10.0, 10.0, 9.0, 9.0])}
        result = run_costed_actions_simulation(
            bars, {"2024-01-02": "SYN"},
            (CashDividend("SYN", "2024-01-03", "2024-02-01", 0.5),),
            costs=TradingCosts(), initial_cash_gbp=100.0,
        )
        self.assertEqual(result.trades[0].date, "2024-01-03")
        self.assertAlmostEqual(result.dividends_entitled_gbp, 0.0)
        self.assertAlmostEqual(result.ending_receivable_gbp, 0.0)
        self.assertAlmostEqual(result.ending_shares, 100.0 / 9.0)

    def test_exact_turnover_and_two_sided_cost_arithmetic(self):
        bars = {"SYN": self.bars([10.0, 10.0, 12.0])}
        result = run_costed_actions_simulation(
            bars, {"2024-01-01": "SYN", "2024-01-02": None},
            costs=TradingCosts(slippage_bps=100, commission_bps=100),
            initial_cash_gbp=100.0,
        )
        buy_notional = 100.0 / 1.02
        sell_notional = buy_notional * 1.2
        expected_cash = sell_notional * 0.98
        self.assertAlmostEqual(result.buy_turnover_gbp, buy_notional)
        self.assertAlmostEqual(result.sell_turnover_gbp, sell_notional)
        self.assertAlmostEqual(result.total_turnover_gbp, buy_notional + sell_notional)
        self.assertAlmostEqual(result.impact_cost_gbp, (buy_notional + sell_notional) * 0.01)
        self.assertAlmostEqual(result.commission_gbp, (buy_notional + sell_notional) * 0.01)
        self.assertAlmostEqual(result.ending_cash_gbp, expected_cash)
        self.assertEqual([trade.side for trade in result.trades], ["BUY", "SELL"])

    def test_deterministic_replay_and_action_order_independence(self):
        bars = {"B": self.bars([20, 20, 20]), "A": self.bars([10, 10, 10])}
        first_actions = [
            CashDividend("A", "2024-01-03", "2024-01-04", 0.25),
            Split("B", "2024-01-02", 2),
        ]
        second_actions = list(reversed(first_actions))
        kwargs = dict(signals={"2024-01-01": "A"}, costs=TradingCosts())
        one = run_costed_actions_simulation(bars, actions=first_actions, **kwargs)
        two = run_costed_actions_simulation(bars, actions=second_actions, **kwargs)
        self.assertEqual(one, two)
        self.assertEqual(one, run_costed_actions_simulation(bars, actions=first_actions, **kwargs))

    def test_later_signal_cannot_change_earlier_execution_or_equity(self):
        bars = {"SYN": self.bars([10.0, 10.0, 10.0, 10.0])}
        common = dict(costs=TradingCosts(), initial_cash_gbp=100.0)
        baseline = run_costed_actions_simulation(
            bars, {"2024-01-01": "SYN"}, **common)
        later_change = run_costed_actions_simulation(
            bars, {"2024-01-01": "SYN", "2024-01-03": None}, **common)
        self.assertEqual(baseline.trades[0].date, "2024-01-02")
        self.assertEqual(later_change.trades[0], baseline.trades[0])
        self.assertEqual(later_change.equity_curve[:3], baseline.equity_curve[:3])
        self.assertEqual(later_change.trades[-1].date, "2024-01-04")

    def test_rejects_duplicate_and_any_same_symbol_same_day_actions(self):
        bars = {"SYN": self.bars([10, 10, 10])}
        duplicate = Split("SYN", "2024-01-02", 2)
        same_day_mix = [duplicate, CashDividend("SYN", "2024-01-02", "2024-01-03", 1)]
        for actions in ([duplicate, duplicate], same_day_mix):
            with self.subTest(actions=actions), self.assertRaises(ResearchError):
                run_costed_actions_simulation(bars, {}, actions, costs=TradingCosts())

    def test_fails_closed_on_invalid_actions_inputs_and_missing_data(self):
        bars = {"SYN": self.bars([10, 10, 10])}
        invalid_actions = (
            [Split("SYN", "2024-01-02", 1)],
            [Split("SYN", "2024-01-02", float("nan"))],
            [Split("UNKNOWN", "2024-01-02", 2)],
            [Split("SYN", "2024-01-04", 2)],
            [CashDividend("SYN", "2024-01-02", "2024-01-02", 1)],
            [CashDividend("SYN", "2024-01-02", "2024-01-03", 0)],
        )
        for actions in invalid_actions:
            with self.subTest(actions=actions), self.assertRaises(ResearchError):
                run_costed_actions_simulation(bars, {}, actions, costs=TradingCosts())
        with self.assertRaises(ResearchError):
            run_costed_actions_simulation(bars, {}, costs=TradingCosts(), currency="USD")
        with self.assertRaises(ResearchError):
            run_costed_actions_simulation(bars, {"2024-01-03": "SYN"}, costs=TradingCosts())
        with self.assertRaises(ResearchError):
            run_costed_actions_simulation(bars, {"2024-01-01": "MISSING"}, costs=TradingCosts())
        malformed = deepcopy(bars)
        malformed["SYN"][1]["close"] = float("nan")
        with self.assertRaises(ResearchError):
            run_costed_actions_simulation(malformed, {}, costs=TradingCosts())
        with self.assertRaises(ResearchError):
            run_costed_actions_simulation(
                bars, {}, costs=TradingCosts(slippage_bps=-1.0))

    def test_multi_asset_dates_must_align_and_gaps_fail_closed(self):
        one = self.bars([10, 10, 10])
        other = self.bars([20, 20, 20])
        other[1]["date"] = "2024-01-04"
        with self.assertRaises(ResearchError):
            run_costed_actions_simulation({"A": one, "B": other}, {}, costs=TradingCosts())
        gap = self.bars([10, 10, 10])
        gap[1]["date"] = "2024-01-20"
        with self.assertRaises(ResearchError):
            run_costed_actions_simulation({"A": gap}, {}, costs=TradingCosts())


if __name__ == "__main__":
    unittest.main()
