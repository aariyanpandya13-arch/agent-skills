"""Synthetic, fully offline tests for the in-memory provider bridge."""
import json
import unittest
from dataclasses import FrozenInstanceError
from datetime import date, timedelta

from research.costed_holdout import TradingCosts
from research.models import Candidate, ResearchError
from research.provider_bridge import (
    CallerAssertions, CostedHoldoutConfig, evaluate_prepared_holdout,
    prepare_provider_holdout,
)


class ProviderBridgeTests(unittest.TestCase):
    def setUp(self):
        self.symbol = "SYNTH.LON"
        self.benchmark_symbol = "INDEX.LON"
        self.days = [(date.today() - timedelta(days=23 - i)).isoformat() for i in range(24)]
        self.asset_rows = self.rows(50.0, 0.6)
        self.benchmark_rows = self.rows(100.0, 0.25)
        self.assertions = CallerAssertions(True, True, True)
        self.config = self.config_for()

    @staticmethod
    def rows(base, step):
        result = {}
        for i, day in enumerate([(date.today() - timedelta(days=23 - j)).isoformat()
                                 for j in range(24)]):
            close = base + step * i
            result[day] = {"1. open": str(close - 0.1), "2. high": str(close + 0.2),
                           "3. low": str(close - 0.2), "4. close": str(close)}
        return result

    def raw(self, symbol, rows):
        return json.dumps({"Meta Data": {"2. Symbol": symbol},
                           "Time Series (Daily)": rows}).encode()

    def config_for(self, **changes):
        values = dict(training_end=12, holdout_start=12, holdout_end=20,
                      candidates=(Candidate(2, 0.05),),
                      costs=TradingCosts(spread_bps=10, slippage_bps=5, commission_bps=2),
                      budget_gbp=500.0, risk_fraction=0.005,
                      max_position_fraction=0.2, trial_cap=2, max_gap_days=7)
        values.update(changes)
        return CostedHoldoutConfig(**values)

    def prepare(self, **changes):
        args = dict(
            raw_asset_json=self.raw(self.symbol, self.asset_rows),
            raw_benchmark_json=self.raw(self.benchmark_symbol, self.benchmark_rows),
            symbol=self.symbol, benchmark_symbol=self.benchmark_symbol,
            asset_unit="GBP", benchmark_unit="GBP", assertions=self.assertions,
            config=self.config,
        )
        args.update(changes)
        return prepare_provider_holdout(**args)

    def test_prepares_immutable_aligned_gbp_data_and_runs_costed_holdout(self):
        prepared = self.prepare()
        self.assertEqual(tuple(prepared.series), (self.symbol,))
        self.assertEqual(len(prepared.series[self.symbol]), 24)
        self.assertEqual(prepared.series[self.symbol][0]["date"], self.days[0])
        self.assertEqual([b["date"] for b in prepared.benchmark], self.days)
        with self.assertRaises(TypeError):
            prepared.series[self.symbol][0]["close"] = 999
        with self.assertRaises(TypeError):
            prepared.series["OTHER"] = ()
        result = evaluate_prepared_holdout(prepared)
        self.assertEqual(result.trials_run, 1)
        self.assertEqual(result.costs, self.config.costs)
        self.assertEqual(result.holdout_start, self.days[12])
        self.assertTrue(any("do not prove profitability" in caveat for caveat in result.caveats))

    def test_gbx_is_explicitly_scaled_to_gbp(self):
        prepared = self.prepare(asset_unit="GBX", benchmark_unit="GBX")
        self.assertAlmostEqual(prepared.series[self.symbol][0]["close"], 0.5)
        self.assertAlmostEqual(prepared.benchmark[0]["close"], 1.0)

    def test_requires_all_caller_attestations(self):
        for assertions in (None, CallerAssertions(False, True, True),
                           CallerAssertions(True, False, True),
                           CallerAssertions(True, True, False)):
            with self.subTest(assertions=assertions), self.assertRaises(ResearchError):
                self.prepare(assertions=assertions)

    def test_rejects_unknown_non_gbp_units_and_allows_explicit_prior_conversion(self):
        with self.assertRaisesRegex(ResearchError, "explicitly converted"):
            self.prepare(asset_unit="USD")
        converted = CallerAssertions(True, True, True, external_gbp_conversion_checked=True)
        prepared = self.prepare(asset_unit="PRECONVERTED_GBP", assertions=converted)
        self.assertEqual(prepared.series[self.symbol][0]["close"], 50.0)
        with self.assertRaises(ResearchError):
            self.prepare(asset_unit="PRECONVERTED_GBP")

    def test_rejects_case_insensitive_symbol_collision_and_metadata_mismatch(self):
        with self.assertRaisesRegex(ResearchError, "distinct"):
            self.prepare(benchmark_symbol=self.symbol.lower())
        with self.assertRaisesRegex(ResearchError, "does not exactly match"):
            self.prepare(raw_asset_json=self.raw("OTHER", self.asset_rows))

    def test_rejects_misaligned_dates_missing_bars_and_missing_ohlc_keys(self):
        fewer = dict(self.benchmark_rows)
        fewer.pop(self.days[7])
        with self.assertRaisesRegex(ResearchError, "exactly aligned"):
            self.prepare(raw_benchmark_json=self.raw(self.benchmark_symbol, fewer))
        bad_rows = {d: dict(v) for d, v in self.asset_rows.items()}
        del bad_rows[self.days[3]]["4. close"]
        with self.assertRaisesRegex(ResearchError, "exactly OHLC"):
            self.prepare(raw_asset_json=self.raw(self.symbol, bad_rows))

    def test_rejects_ambiguous_duplicate_json_keys(self):
        raw = (b'{"Meta Data":{"2. Symbol":"SYNTH.LON"},"Time Series (Daily)":'
               b'{"2026-01-01":{"1. open":"1","1. open":"1"}}}')
        with self.assertRaisesRegex(ResearchError, "duplicate JSON key"):
            self.prepare(raw_asset_json=raw)

    def test_rejects_configured_stale_gaps(self):
        sparse_days = [(date.today() - timedelta(days=2 * (11 - i))).isoformat()
                       for i in range(12)]
        def sparse(base):
            return {d: {"1. open": str(base+i), "2. high": str(base+i+1),
                        "3. low": str(base+i-1), "4. close": str(base+i)}
                    for i, d in enumerate(sparse_days)}
        with self.assertRaisesRegex(ResearchError, "configured max_gap_days"):
            self.prepare(raw_asset_json=self.raw(self.symbol, sparse(30)),
                         raw_benchmark_json=self.raw(self.benchmark_symbol, sparse(80)),
                         config=self.config_for(training_end=5, holdout_start=5,
                                                holdout_end=9, max_gap_days=1))

    def test_costs_and_configuration_are_frozen_and_invalid_costs_fail_closed(self):
        with self.assertRaises(FrozenInstanceError):
            self.config.training_end = 5
        with self.assertRaisesRegex(ResearchError, "TradingCosts"):
            self.config_for(costs=None)
        invalid = self.prepare(config=self.config_for(
            costs=TradingCosts(spread_bps=-1), trial_cap=2))
        with self.assertRaisesRegex(ResearchError, "cannot be negative"):
            evaluate_prepared_holdout(invalid)


if __name__ == "__main__":
    unittest.main()
