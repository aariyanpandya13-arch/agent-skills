"""Synthetic-only tests for the cost-aware frozen holdout evaluator."""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
import unittest

from research.costed_holdout import TradingCosts, run_costed_holdout
from research.models import Candidate, ResearchError


class CostedHoldoutTests(unittest.TestCase):
    @staticmethod
    def data(count: int = 64):
        bars = []
        start = date(2024, 1, 1)
        for i in range(count):
            close = 100.0 + i
            opened = close - 0.25
            bars.append({
                "date": (start + timedelta(days=i)).isoformat(),
                "open": opened,
                "high": close + 0.1,
                "low": opened - 0.1,
                "close": close,
            })
        return {"SYNTH": bars}, bars

    def run_eval(self, series, benchmark, costs=TradingCosts()):
        return run_costed_holdout(
            series, benchmark,
            training_end=40, holdout_start=40, holdout_end=60,
            candidates=(Candidate(3, 0.15), Candidate(5, 0.20)),
            costs=costs,
        )

    def test_costs_are_charged_and_reduce_synthetic_trend_return(self):
        series, benchmark = self.data()
        free = self.run_eval(series, benchmark)
        charged = self.run_eval(
            series, benchmark,
            TradingCosts(spread_bps=20, slippage_bps=10, commission_bps=5),
        )
        self.assertGreater(charged.holdout_cost_gbp, 0)
        self.assertLess(charged.holdout_net_return, free.holdout_net_return)
        self.assertLess(charged.holdout_benchmark_net_return,
                        free.holdout_benchmark_net_return)
        self.assertEqual(charged.costs.spread_bps, 20)
        self.assertEqual(charged.holdout_end, series["SYNTH"][59]["date"])

    def test_cost_adjusted_stop_loss_stays_within_configured_risk_budget(self):
        series, benchmark = self.data()
        # Force a stop on the first holdout bar after entering at its open.
        series["SYNTH"][40]["low"] = 1.0
        result = run_costed_holdout(
            series, benchmark,
            training_end=40, holdout_start=40, holdout_end=42,
            candidates=(Candidate(3, 0.15),),
            costs=TradingCosts(spread_bps=500, slippage_bps=500,
                               commission_bps=100),
            risk_fraction=0.02, max_position_fraction=1.0,
        )
        # Risk sizing includes modeled entry and stop-exit costs. Gap risk is
        # deliberately excluded; this bar opens above the stop.
        self.assertAlmostEqual(result.holdout_net_return, -0.02, places=12)

    def test_holdout_mutation_cannot_change_frozen_choice_or_training_scores(self):
        series, benchmark = self.data()
        baseline = self.run_eval(series, benchmark)
        altered = deepcopy(series)
        altered_benchmark = deepcopy(benchmark)
        for bars in (altered["SYNTH"], altered_benchmark):
            for i in range(40, 60):
                old = bars[i]
                new_close = old["close"] * (0.60 if i == 40 else 0.999)
                new_open = new_close + 0.2
                bars[i] = {
                    "date": old["date"], "open": new_open,
                    "high": new_open + 0.1, "low": new_close - 0.1,
                    "close": new_close,
                }
        mutated = self.run_eval(altered, altered_benchmark)
        self.assertEqual(mutated.selected, baseline.selected)
        self.assertEqual(mutated.training_scores, baseline.training_scores)
        self.assertNotEqual(mutated.holdout_net_return, baseline.holdout_net_return)

    def test_split_must_be_chronological_and_use_holdout_bars(self):
        series, benchmark = self.data()
        common = dict(candidates=(Candidate(3, 0.1),), costs=TradingCosts())
        for kwargs in (
            {"training_end": 40, "holdout_start": 39, "holdout_end": 60},
            {"training_end": 40, "holdout_start": 40, "holdout_end": 41},
            {"training_end": True, "holdout_start": 40, "holdout_end": 60},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ResearchError):
                run_costed_holdout(series, benchmark, **common, **kwargs)

    def test_invalid_costs_grid_and_nonfinite_values_rejected(self):
        series, benchmark = self.data()
        with self.assertRaises(ResearchError):
            self.run_eval(series, benchmark, TradingCosts(spread_bps=-1))
        with self.assertRaises(ResearchError):
            self.run_eval(series, benchmark, TradingCosts(spread_bps=float("nan")))
        with self.assertRaises(ResearchError):
            self.run_eval(series, benchmark, TradingCosts(spread_bps=10**400))
        with self.assertRaises(ResearchError):
            self.run_eval(series, benchmark,
                          TradingCosts(spread_bps=10000, slippage_bps=10000))
        with self.assertRaises(ResearchError):
            run_costed_holdout(
                series, benchmark, training_end=40, holdout_start=40,
                holdout_end=60, candidates=(), costs=TradingCosts(),
            )
        with self.assertRaises(ResearchError):
            run_costed_holdout(
                series, benchmark, training_end=40, holdout_start=40,
                holdout_end=60,
                candidates=tuple(Candidate(3 + i, 0.1) for i in range(21)),
                costs=TradingCosts(),
            )


if __name__ == "__main__":
    unittest.main()
