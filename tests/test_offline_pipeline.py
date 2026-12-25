"""End-to-end tests for the local-only offline research driver."""
import csv
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from research.models import ResearchError
from research.offline_pipeline import run_offline_pipeline


class OfflinePipelineTests(unittest.TestCase):
    def test_real_local_manifest_and_csvs_produce_json_report_for_every_fold(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dates = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(40)]
            for filename, base in (("aaa.csv", 50.0), ("index.csv", 100.0)):
                with (root / filename).open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(("date", "open", "high", "low", "close"))
                    for ix, day in enumerate(dates):
                        price = base + ix * (0.25 if filename == "aaa.csv" else 0.1)
                        writer.writerow((day, price, price + 0.2, price - 0.2, price + 0.1))
            instrument = {
                "symbol": "AAA", "name": "Example Company", "currency": "GBP",
                "price_convention": "unadjusted", "corporate_action_convention": "none",
                "file": "aaa.csv",
            }
            benchmark = {
                "symbol": "UKX", "name": "Example Index", "currency": "GBP",
                "price_convention": "unadjusted", "corporate_action_convention": "none",
                "file": "index.csv",
            }
            manifest = {
                "schema_version": 1,
                "currency": "GBP",
                "provenance": {"provider": "local test fixture", "dataset": "synthetic",
                               "retrieved_at": "2025-02-09", "notes": "test-only synthetic bars"},
                "universe": {"description": "one test instrument", "membership_basis": "fixture",
                             "as_of": "2025-02-09"},
                "price_convention": "unadjusted",
                "corporate_action_convention": "none",
                "benchmark": benchmark,
                "assets": [instrument],
            }
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            config = {
                "folds": [
                    {"train_end": 20, "test_start": 20, "test_end": 30},
                    {"train_end": 30, "test_start": 30, "test_end": 40},
                ],
                "candidates": [{"lookback": 5, "stop_fraction": 0.05}],
                "budget_gbp": 1000.0,
                "risk_fraction": 0.01,
                "max_position_fraction": 0.25,
                "trial_cap": 2,
                "max_gap_days": 1,
            }

            report = run_offline_pipeline(str(manifest_path), config=config)
            encoded = json.dumps(report, allow_nan=False)
            decoded = json.loads(encoded)

            self.assertEqual(decoded["run_mode"], "offline_research_only")
            self.assertFalse(decoded["broker_accessed"])
            self.assertFalse(decoded["network_accessed"])
            self.assertFalse(decoded["orders_submitted"])
            self.assertTrue(decoded["data_source_assertions"][
                "provenance_and_universe_are_caller_asserted_not_independently_verified"])
            self.assertEqual(decoded["data_source_assertions"]["manifest_metadata"]["asset_symbols"], ["AAA"])
            self.assertEqual(decoded["data_summary"]["bar_count_per_series"], 40)
            self.assertEqual(decoded["walk_forward"]["trials_run"], 2)
            folds = decoded["walk_forward"]["folds"]
            self.assertEqual(len(folds), 2)
            self.assertEqual([f["fold_number"] for f in folds], [1, 2])
            for fold in folds:
                self.assertEqual(len(fold["candidate_training_scores"]), 1)
                self.assertIn("test_return", fold)
                self.assertIn("test_benchmark_return", fold)
                self.assertIn("selected_parameters_for_research_only", fold)

    def test_config_is_exact_and_errors_are_not_swallowed(self):
        with self.assertRaisesRegex(ResearchError, "unsupported surprise"):
            run_offline_pipeline("missing.json", config={
                "folds": [], "candidates": [], "budget_gbp": 1,
                "risk_fraction": 0.01, "max_position_fraction": 1,
                "trial_cap": 1, "max_gap_days": 1, "surprise": True,
            })

    def test_missing_local_manifest_error_propagates(self):
        config = {
            "folds": [{"train_end": 10, "test_start": 10, "test_end": 12}],
            "candidates": [{"lookback": 2, "stop_fraction": 0.05}],
            "budget_gbp": 1000.0, "risk_fraction": 0.01,
            "max_position_fraction": 0.25, "trial_cap": 1, "max_gap_days": 5,
        }
        with self.assertRaises(ResearchError):
            run_offline_pipeline("/definitely/missing/manifest.json", config=config)


if __name__ == "__main__":
    unittest.main()
