"""Offline invariant tests for the one-shot exploratory SP500 study."""
from __future__ import annotations

import importlib.util
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "research" / "exploratory_sp500_2023_2025.py"
SPEC = importlib.util.spec_from_file_location("exploratory_sp500", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


class ExploratorySP500Tests(unittest.TestCase):
    def test_import_has_no_network_io(self) -> None:
        # Load a fresh module with network access patched before its definitions run.
        with patch("urllib.request.urlopen", side_effect=AssertionError("network on import")):
            fresh_spec = importlib.util.spec_from_file_location("exploratory_sp500_fresh", SCRIPT)
            assert fresh_spec is not None and fresh_spec.loader is not None
            fresh_module = importlib.util.module_from_spec(fresh_spec)
            fresh_spec.loader.exec_module(fresh_module)
        self.assertEqual(fresh_module.SERIES_ID, "SP500")

    def test_csv_parser_skips_blank_calendar_rows(self) -> None:
        raw = (
            b"observation_date,SP500\n"
            b"2022-11-01,3856.10\n"
            b"2022-11-02,3759.69\n"
            b"2022-11-03,\n"
            b"2026-01-02,6858.47\n"
        )
        parsed = module.parse_csv(raw)
        self.assertEqual(parsed, [(date(2022, 11, 1), 3856.10), (date(2022, 11, 2), 3759.69)])

    def test_sma_is_trailing_inclusive(self) -> None:
        closes = [float(n) for n in range(1, 22)]
        signals = module.moving_average_signals(closes, lookback=20)
        self.assertEqual(signals[:19], [None] * 19)
        self.assertEqual(signals[19], 1)  # 20 > mean(1..20)=10.5
        self.assertEqual(signals[20], 1)  # 21 > mean(2..21)=11.5

    def test_next_close_fill_delay_and_turnover_cost(self) -> None:
        closes = [100.0, 110.0, 100.0, 120.0, 120.0]
        signals = [1, 0, 1, 0, 0]
        fee = 10.0 / 10_000.0

        # The return ending at index 2 uses the signal from index 0, not 1 or 2.
        strategy_r, benchmark_r, position, turnover = module.interval_result(
            closes, signals, 2, fee
        )
        gross = 100.0 / 110.0 - 1.0
        self.assertEqual((position, turnover), (1, 1))
        self.assertAlmostEqual(benchmark_r, gross)
        self.assertAlmostEqual(strategy_r, (1.0 + gross) * (1.0 - fee) - 1.0)

        # At endpoint 3, signal[1] has filled one close later; a 1->0 trade costs 10bp.
        strategy_r, benchmark_r, position, turnover = module.interval_result(
            closes, signals, 3, fee
        )
        self.assertEqual((position, turnover), (0, 1))
        self.assertAlmostEqual(benchmark_r, 0.2)
        self.assertAlmostEqual(strategy_r, (1.0 - fee) - 1.0)

    def test_cost_bps_rejects_invalid_values(self) -> None:
        rows = [(date(2022, 11, day), 100.0 + day) for day in range(1, 26)]
        for invalid in (-1, float("nan"), float("inf")):
            with self.subTest(cost_bps=invalid), self.assertRaises(ValueError):
                module.calculate_metrics(rows, one_way_cost_bps=invalid)

    def test_metrics_validate_direct_input_and_initial_drawdown(self) -> None:
        warmup = [(date(2022, 11, day), 100.0 + day) for day in range(1, 21)]
        rows = warmup + [
            (date(2022, 12, 30), 120.0),
            (date(2023, 1, 3), 110.0),
            (date(2025, 12, 31), 100.0),
        ]
        metrics = module.calculate_metrics(rows)
        self.assertEqual(metrics["baseline_close_date"], "2022-12-30")
        self.assertEqual(metrics["close_to_close_intervals"], 2)
        benchmark = metrics["price_index_buy_hold_benchmark"]
        self.assertAlmostEqual(benchmark["max_drawdown_pct"], (100.0 / 120.0 - 1.0) * 100.0)

        with self.assertRaisesRegex(ValueError, "strictly date-sorted"):
            module.calculate_metrics([rows[1], rows[0], *rows[2:]])
        bad_close = rows.copy()
        bad_close[0] = (bad_close[0][0], float("nan"))
        with self.assertRaisesRegex(ValueError, "finite and positive"):
            module.calculate_metrics(bad_close)

    def test_sma_rejects_nonfinite_or_nonpositive_closes(self) -> None:
        for bad in (float("nan"), float("inf"), 0.0, -1.0):
            with self.subTest(close=bad), self.assertRaisesRegex(ValueError, "finite and positive"):
                module.moving_average_signals([100.0, bad], lookback=1)


if __name__ == "__main__":
    unittest.main()
