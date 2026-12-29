"""Shared constants and result types for offline research."""
from __future__ import annotations
from dataclasses import dataclass

TRIAL_CAP_ASSUMPTION = 20  # Persistent lifetime budget per ledger, not per call.
DEFAULT_BUDGET_GBP = 500.0
DEFAULT_RISK_FRACTION = 0.005
DEFAULT_MAX_POSITION_FRACTION = 0.20
DEFAULT_LOOKBACKS = (20, 40, 60, 90, 120)
DEFAULT_STOP_FRACTIONS = (0.03, 0.05, 0.08, 0.10)
MAX_STALE_GAP_DAYS = 7

class ResearchError(ValueError):
    """Invalid inputs, exhausted research budget, or insufficient history."""

@dataclass(frozen=True)
class Candidate:
    lookback: int
    stop_fraction: float

    @property
    def name(self) -> str:
        return f"momentum_{self.lookback}d_stop_{self.stop_fraction:.0%}"

@dataclass(frozen=True)
class ResearchResult:
    selected: Candidate
    training_return: float
    holdout_return: float
    holdout_benchmark_return: float
    holdout_excess_return: float
    training_end: str
    holdout_start: str
    holdout_end: str
    trials_run: int
    trial_cap_assumption: int
    trial_budget_used: int
    budget_gbp: float
    max_exposure_fraction: float
    max_position_gbp: float
    max_planned_risk_fraction: float
    caveats: tuple[str, ...]
