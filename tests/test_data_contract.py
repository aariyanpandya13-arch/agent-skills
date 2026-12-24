"""Tests for the caller-supplied offline research data contract."""
import csv
import json
import tempfile
import unittest
from unittest import mock

import research.data_contract as data_contract
from datetime import date, timedelta
from pathlib import Path

from research.data_contract import load_research_data
from research.models import Candidate, ResearchError
from research.prototype import run_research


class DataContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manifest = self.root / "manifest.json"
        self.entries = [
            {"symbol": "AAA", "name": "Example asset", "currency": "GBP",
             "price_convention": "unadjusted", "corporate_action_convention": "none",
             "file": "aaa.csv"},
            {"symbol": "UKX", "name": "Example benchmark", "currency": "GBP",
             "price_convention": "unadjusted", "corporate_action_convention": "none",
             "file": "ukx.csv"},
        ]
        self.data = {
            "schema_version": 1,
            "currency": "GBP",
            "provenance": {"provider": "caller", "dataset": "sample", "retrieved_at": "2026-01-01",
                           "notes": "caller supplied local sample"},
            "universe": {"description": "one sample asset", "membership_basis": "caller selected",
                         "as_of": "2026-01-01"},
            "price_convention": "unadjusted",
            "corporate_action_convention": "none",
            "benchmark": self.entries[1],
            "assets": [self.entries[0]],
        }
        self.write_bars("aaa.csv")
        self.write_bars("ukx.csv")
        self.write_manifest()

    def tearDown(self):
        self.tmp.cleanup()

    def write_bars(self, filename, *, count=40, dates=None, values=None, header=None):
        if dates is None:
            dates = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(count)]
        with (self.root / filename).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(header or ["date", "open", "high", "low", "close"])
            for i, day in enumerate(dates):
                row = values[i] if values and i < len(values) else (100 + i, 102 + i, 99 + i, 101 + i)
                writer.writerow([day, *row])

    def write_manifest(self):
        self.manifest.write_text(json.dumps(self.data), encoding="utf-8")

    def test_loads_strict_aligned_gbp_bars_and_is_run_research_compatible(self):
        loaded = load_research_data(self.manifest)
        self.assertEqual(list(loaded.series), ["AAA"])
        self.assertEqual(loaded.assertions["benchmark_symbol"], "UKX")
        self.assertTrue(loaded.assertions["metadata_is_caller_asserted_unverified"])
        with tempfile.TemporaryDirectory() as ledger_dir:
            result = run_research(
                loaded.series, loaded.benchmark, candidates=[Candidate(2, 0.05)],
                trial_ledger_path=Path(ledger_dir) / "ledger.sqlite3",
            )
        self.assertEqual(result.holdout_end, "2025-02-09")

    def test_rejects_non_gbp_without_implicit_fx(self):
        self.data["assets"][0]["currency"] = "USD"
        self.write_manifest()
        with self.assertRaisesRegex(ResearchError, "FX conversion is unsupported"):
            load_research_data(self.manifest)

    def test_rejects_duplicate_dates(self):
        days = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(40)]
        days[3] = days[2]
        self.write_bars("aaa.csv", dates=days)
        with self.assertRaisesRegex(ResearchError, "strictly increasing"):
            load_research_data(self.manifest)

    def test_rejects_misaligned_series(self):
        days = [(date(2025, 1, 2) + timedelta(days=i)).isoformat() for i in range(40)]
        self.write_bars("ukx.csv", dates=days)
        with self.assertRaisesRegex(ResearchError, "exactly align"):
            load_research_data(self.manifest)

    def test_rejects_large_missing_data_gap(self):
        dates = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(40)]
        dates[10:] = [(date(2025, 1, 20) + timedelta(days=i)).isoformat() for i in range(30)]
        self.write_bars("aaa.csv", dates=dates)
        with self.assertRaisesRegex(ResearchError, "gap"):
            load_research_data(self.manifest)

    def test_rejects_nonfinite_and_ambiguous_boolean_like_values(self):
        self.write_bars("aaa.csv", values=[(100, "NaN", 99, 101)] + [(100, 102, 99, 101)] * 39)
        with self.assertRaisesRegex(ResearchError, "finite positive decimal"):
            load_research_data(self.manifest)
        self.write_bars("aaa.csv", values=[(100, "True", 99, 101)] + [(100, 102, 99, 101)] * 39)
        with self.assertRaisesRegex(ResearchError, "finite positive decimal"):
            load_research_data(self.manifest)

    def test_rejects_inconsistent_ohlc(self):
        self.write_bars("aaa.csv", values=[(100, 100, 99, 101)] + [(100, 102, 99, 101)] * 39)
        with self.assertRaisesRegex(ResearchError, "inconsistent OHLC"):
            load_research_data(self.manifest)

    def test_rejects_unsupported_conventions_and_metadata_mismatch(self):
        self.data["corporate_action_convention"] = "unknown"
        self.write_manifest()
        with self.assertRaisesRegex(ResearchError, "unsupported or inconsistent"):
            load_research_data(self.manifest)
        self.data["corporate_action_convention"] = "none"
        self.data["benchmark"]["price_convention"] = "split_adjusted"
        self.write_manifest()
        with self.assertRaisesRegex(ResearchError, "unsupported or inconsistent"):
            load_research_data(self.manifest)

    def test_rejects_duplicate_json_keys(self):
        self.manifest.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
        with self.assertRaisesRegex(ResearchError, "duplicate JSON key"):
            load_research_data(self.manifest)

    def test_rejects_path_escape(self):
        self.data["assets"][0]["file"] = "../outside.csv"
        self.write_manifest()
        with self.assertRaisesRegex(ResearchError, "parent traversal|relative .csv paths"):
            load_research_data(self.manifest)

    def test_rejects_extra_csv_fields_and_missing_headers(self):
        self.write_bars("aaa.csv", header=["date", "open", "high", "low", "close", "volume"])
        with self.assertRaisesRegex(ResearchError, "header must be exactly"):
            load_research_data(self.manifest)


    def test_rejects_csv_symlink_created_in_open_race_window(self):
        outside = self.root.parent / (self.root.name + "-outside.csv")
        self.write_bars(str(outside))
        original = self.root / "aaa.csv"
        saved = self.root / "aaa-original.csv"
        real_open = data_contract._open_relative_file
        changed = False

        def swap_then_open(root_fd, filename):
            nonlocal changed
            if filename == "aaa.csv" and not changed:
                original.rename(saved)
                original.symlink_to(outside)
                changed = True
            return real_open(root_fd, filename)

        try:
            with mock.patch.object(data_contract, "_open_relative_file", side_effect=swap_then_open):
                with self.assertRaisesRegex(ResearchError, "symlink"):
                    load_research_data(self.manifest)
            self.assertTrue(changed)
        finally:
            if original.is_symlink():
                original.unlink()
            if saved.exists():
                saved.rename(original)
            outside.unlink(missing_ok=True)

    def test_rejects_manifest_symlink_and_symlinked_parent(self):
        linked_manifest = self.root / "linked-manifest.json"
        linked_manifest.symlink_to(self.manifest)
        with self.assertRaisesRegex(ResearchError, "symlink"):
            load_research_data(linked_manifest)

        linked_dir = self.root.parent / (self.root.name + "-link")
        linked_dir.symlink_to(self.root, target_is_directory=True)
        try:
            with self.assertRaisesRegex(ResearchError, "symlink"):
                load_research_data(linked_dir / "manifest.json")
        finally:
            linked_dir.unlink()

    def test_rejects_benchmark_and_asset_same_file_with_dot_alias(self):
        self.data["benchmark"]["file"] = "./aaa.csv"
        self.write_manifest()
        with self.assertRaisesRegex(ResearchError, "alias the same underlying file"):
            load_research_data(self.manifest)

    def test_rejects_hard_link_aliases(self):
        hard_link = self.root / "other.csv"
        hard_link.hardlink_to(self.root / "aaa.csv")
        self.data["benchmark"]["file"] = "other.csv"
        self.write_manifest()
        with self.assertRaisesRegex(ResearchError, "alias the same underlying file"):
            load_research_data(self.manifest)

    def test_rejects_deeply_nested_json_cleanly(self):
        nested = '{"x":' + '[' * 60_000 + '0' + ']' * 60_000 + '}'
        self.assertLess(len(nested.encode("utf-8")), data_contract.MANIFEST_MAX_BYTES)
        self.manifest.write_text(nested, encoding="utf-8")
        with self.assertRaisesRegex(ResearchError, "nesting exceeds"):
            load_research_data(self.manifest)

    def test_rejects_bool_gap_parameter(self):
        with self.assertRaisesRegex(ResearchError, "max_gap_days"):
            load_research_data(self.manifest, max_gap_days=True)


if __name__ == "__main__":
    unittest.main()
