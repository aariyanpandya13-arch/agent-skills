from datetime import date, timedelta
import math
from research.prototype import Candidate, ResearchError, _simulate, default_candidates
from research_test_support import ResearchTestCase, synthetic_bars


class ResearchLedgerTests(ResearchTestCase):
        def test_trial_budget_is_persistent_and_failed_reservation_is_atomic(self):
            first_grid = tuple(Candidate(i, 0.05) for i in range(2, 14))
            self.run_fixture(candidates=first_grid)
            self.assertEqual(self.run_fixture().trial_budget_used, 14)
            over_cap = tuple(Candidate(i, 0.06) for i in range(2, 10))
            with self.assertRaisesRegex(ResearchError, "persistent trial budget exhausted"):
                self.run_fixture(candidates=over_cap)
            # Rejected reservation did not consume any of the remaining six slots.
            final_grid = tuple(Candidate(i, 0.07) for i in range(2, 8))
            result = self.run_fixture(candidates=final_grid)
            self.assertEqual(result.trial_budget_used, 20)
            with self.assertRaisesRegex(ResearchError, "persistent trial budget exhausted"):
                self.run_fixture(candidates=(Candidate(2, 0.09),))
