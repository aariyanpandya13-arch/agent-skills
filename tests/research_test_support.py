"""Shared synthetic fixtures for research tests."""
from datetime import date, timedelta
import math
import tempfile
import unittest
from pathlib import Path
from research.prototype import Candidate, run_research


def synthetic_bars(count=100):
    first = date(2025, 1, 1)
    days = [(first + timedelta(days=i)).isoformat() for i in range(count)]

    def make_series(price_fn):
        bars = []
        for i, day in enumerate(days):
            close = float(price_fn(i))
            opening = close - 0.5
            bars.append({
                "date": day,
                "open": opening,
                "high": max(opening, close) + 0.25,
                "low": min(opening, close) - 0.25,
                "close": close,
            })
        return bars

    assets = {
        "ALPHA": make_series(lambda i: 100 + i * 0.8 + 2 * math.sin(i / 5)),
        "BETA": make_series(lambda i: 80 + i * 0.25 + 1.5 * math.cos(i / 7)),
    }
    benchmark = make_series(lambda i: 200 + i * 0.3 + 2 * math.sin(i / 9))
    return assets, benchmark


class ResearchTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Path(self.tmp.name) / "trials.sqlite3"
        self.assets, self.benchmark = synthetic_bars()
        self.grid = (Candidate(5, 0.05), Candidate(8, 0.08))

    def tearDown(self):
        self.tmp.cleanup()

    def run_fixture(self, assets=None, benchmark=None, **kwargs):
        return run_research(
            self.assets if assets is None else assets,
            self.benchmark if benchmark is None else benchmark,
            candidates=kwargs.pop("candidates", self.grid),
            trial_ledger_path=kwargs.pop("trial_ledger_path", self.ledger),
            **kwargs,
        )
