from datetime import date, timedelta
import math
from research.prototype import Candidate, ResearchError, _simulate, default_candidates
from research_test_support import ResearchTestCase, synthetic_bars


class ResearchSimulationTests(ResearchTestCase):
        def test_no_same_close_lookahead_and_fill_uses_next_open(self):
            assets, _ = synthetic_bars(20)
            # Prior close is positive momentum; execution bar closes at a collapse.
            entry_bar = assets["ALPHA"][5]
            entry_bar["low"] = 1.0
            entry_bar["close"] = 1.0
            result = _simulate(assets, Candidate(2, 0.5), 5, 7, 500.0, 0.005, 0.2)
            self.assertEqual(result["entries"][0][0], assets["ALPHA"][5]["date"])
            self.assertEqual(result["entries"][0][2], assets["ALPHA"][5]["open"])
            self.assertEqual(result["exits"][0][3], "stop_touch")

        def test_gap_stop_fills_at_exact_open_and_marks_exited_position(self):
            assets, _ = synthetic_bars(20)
            entry = assets["ALPHA"][5]
            entry.update(open=100.0, high=110.0, low=90.0, close=105.0)
            gap = assets["ALPHA"][6]
            gap.update(open=40.0, high=80.0, low=35.0, close=70.0)
            result = _simulate(assets, Candidate(2, 0.5), 5, 6, 500.0, 0.005, 0.2)
            self.assertEqual(result["entries"][0][2], 100.0)
            self.assertEqual(result["exits"], ((gap["date"], "ALPHA", 40.0, "stop_gap"),))
            # q=.05; opening-gap mark is £2, while prior-bar high marked £5.50.
            self.assertAlmostEqual(result["max_position_gbp"], 5.5)
            self.assertGreater(result["max_exposure_fraction"], 0.0)

        def test_intraday_stop_fills_at_exact_stop_and_counts_immediate_position(self):
            assets, _ = synthetic_bars(20)
            stop_bar = assets["ALPHA"][5]
            stop_bar.update(open=100.0, high=120.0, low=49.0, close=105.0)
            result = _simulate(assets, Candidate(2, 0.5), 5, 6, 500.0, 0.005, 0.2)
            self.assertEqual(result["entries"][0][2], 100.0)
            self.assertEqual(result["exits"][0],
                             (stop_bar["date"], "ALPHA", 50.0, "stop_touch"))
            # Newly opened q=.05 is stopped intraday, but the high-water mark is
            # retained: £6 position value and 6/(£495 cash + £6) exposure.
            self.assertAlmostEqual(result["max_position_gbp"], 6.0)
            self.assertAlmostEqual(result["max_exposure_fraction"], 6.0 / 501.0)
            self.assertAlmostEqual(result["final_equity"], 497.5)

        def test_intraday_stop_blocks_immediate_next_open_reentry(self):
            assets, _ = synthetic_bars(20)
            stop_bar = assets["ALPHA"][5]
            stop_bar["low"] = 40.0
            result = _simulate(assets, Candidate(2, 0.5), 5, 8, 500.0, 0.005, 0.2)
            entry_dates = [entry[0] for entry in result["entries"]]
            self.assertNotIn(assets["ALPHA"][6]["date"], entry_dates)
            self.assertIn(assets["ALPHA"][7]["date"], entry_dates)
            self.assertIn("stop_touch", [exit_event[3] for exit_event in result["exits"]])

        def test_final_open_position_is_marked_to_market_not_phantom_cash(self):
            assets, _ = synthetic_bars(20)
            result = _simulate(assets, Candidate(2, 0.5), 5, 6, 500.0, 0.005, 0.2)
            entry_day, symbol, entry_price = result["entries"][0]
            quantity = 500.0 * 0.005 / (entry_price * 0.5)
            expected = 500.0 - quantity * entry_price + quantity * assets[symbol][6]["close"]
            self.assertEqual(entry_day, assets[symbol][5]["date"])
            self.assertEqual(result["exits"], ())
            self.assertAlmostEqual(result["final_equity"], expected)
            self.assertAlmostEqual(result["return"], expected / 500.0 - 1.0)

        def test_finite_extreme_prices_cannot_return_nonfinite_simulation_metrics(self):
            prices = [1e-308, 1.1e-308, 1.2e-308, 1.3e-308,
                      1.4e-308, 1.5e-308, 1.6e-308, 1.7e-308]
            bars = [{
                "date": (date(2024, 1, 1) + timedelta(days=index)).isoformat(),
                "open": price, "high": 1e308 if index == 3 else price,
                "low": price, "close": price,
            } for index, price in enumerate(prices)]
            with self.assertRaisesRegex(ResearchError, "non-finite results"):
                _simulate({"EXTREME": bars}, Candidate(2, 0.05),
                          3, 7, 500.0, 0.02, 1.0)

        def test_finite_extreme_benchmark_prices_cannot_return_infinity(self):
            assets, benchmark = synthetic_bars(100)
            for bar in benchmark[70:]:
                bar.update(open=1e-308, high=1e-308, low=1e-308, close=1e-308)
            benchmark[-1].update(open=1e308, high=1e308, low=1e308, close=1e308)
            with self.assertRaisesRegex(ResearchError, "benchmark produced non-finite return"):
                self.run_fixture(assets, benchmark)

        def test_public_research_rejects_overflowed_momentum_ratio(self):
            assets, benchmark = synthetic_bars(100)
            for index, bar in enumerate(assets["ALPHA"]):
                price = (1e-308 if index < 3 else
                         1e308 if index == 3 else 10.0 + index)
                bar.update(open=price, high=price, low=price, close=price)
            with self.assertRaisesRegex(ResearchError, "invalid relative price"):
                self.run_fixture(
                    assets, benchmark, candidates=(Candidate(2, 0.05),))

        def test_public_research_rejects_unrepresentable_tiny_stop(self):
            assets, benchmark = synthetic_bars(100)
            for index, bar in enumerate(assets["ALPHA"]):
                price = (1.0 + index * 0.01) * 1e-100
                bar.update(open=price, high=price, low=price, close=price)
            with self.assertRaisesRegex(ResearchError, "stop is not representable"):
                self.run_fixture(
                    assets, benchmark, candidates=(Candidate(2, 5e-324),))
