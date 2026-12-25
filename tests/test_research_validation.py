from datetime import date, timedelta
import math
from research.prototype import Candidate, ResearchError, _simulate, default_candidates
from research_test_support import ResearchTestCase, synthetic_bars


class ResearchValidationTests(ResearchTestCase):
        def test_missing_ohlc_and_misaligned_series_rejected(self):
            assets, benchmark = synthetic_bars(30)
            del assets["ALPHA"][4]["open"]
            with self.assertRaisesRegex(ResearchError, "open must be finite and positive"):
                self.run_fixture(assets, benchmark)
    
            assets, benchmark = synthetic_bars(30)
            assets["ALPHA"][0]["date"] = (date.fromisoformat(assets["ALPHA"][0]["date"])
                                             - timedelta(days=1)).isoformat()
            with self.assertRaisesRegex(ResearchError, "dates must exactly align"):
                self.run_fixture(assets, benchmark)
            self.assertFalse(self.ledger.exists())

        def test_per_call_cap_and_duplicate_candidates_rejected(self):
            with self.assertRaisesRegex(ResearchError, "per-call cap"):
                self.run_fixture(candidates=tuple(Candidate(i, 0.05) for i in range(2, 24)))
            with self.assertRaisesRegex(ResearchError, "cannot contain duplicates"):
                self.run_fixture(candidates=(Candidate(5, 0.05), Candidate(5, 0.05)))
            self.assertFalse(self.ledger.exists())

        def test_invalid_data_and_insufficient_history_fail_closed(self):
            assets, benchmark = synthetic_bars(30)
            assets["ALPHA"][4]["close"] = float("nan")
            with self.assertRaisesRegex(ResearchError, "finite and positive"):
                self.run_fixture(assets, benchmark)
            assets, benchmark = synthetic_bars(12)
            with self.assertRaisesRegex(ResearchError, "insufficient data"):
                self.run_fixture(assets, benchmark, candidates=(Candidate(8, 0.05),))
            self.assertFalse(self.ledger.exists())

        def test_stale_gap_rejected(self):
            assets, benchmark = synthetic_bars(30)
            for bars in [*assets.values(), benchmark]:
                bars[2]["date"] = (date.fromisoformat(bars[1]["date"]) + timedelta(days=9)).isoformat()
            with self.assertRaisesRegex(ResearchError, "stale/missing-data gap"):
                self.run_fixture(assets, benchmark)
            self.assertFalse(self.ledger.exists())
