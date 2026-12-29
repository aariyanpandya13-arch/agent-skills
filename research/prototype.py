"""Offline-only, educational strategy-research prototype.

Input bars are aligned daily OHLC mappings: {symbol: [{date, open, high,
low, close}, ...]}, plus matching benchmark bars. This module deliberately has
no broker, network, persistence of market data, or order-submission interface.
Prices are assumed to be GBP-compatible for budget arithmetic. FX, fees, spread,
tax, corporate actions, survivorship, liquidity, and realistic execution are
not modelled. Stop fills are idealized: a gap through a stop fills at the open;
otherwise a touched stop fills at its stop. Real fills can be worse.

Signals use the preceding completed close and execute no earlier than the next
bar's open. Results are educational software checks, not evidence of an edge,
actual protection, or a deployable strategy.
"""

from __future__ import annotations
from datetime import date
import math
from pathlib import Path
from typing import Mapping, Sequence

from .models import (
    TRIAL_CAP_ASSUMPTION, DEFAULT_BUDGET_GBP, DEFAULT_RISK_FRACTION,
    DEFAULT_MAX_POSITION_FRACTION, DEFAULT_LOOKBACKS, DEFAULT_STOP_FRACTIONS,
    MAX_STALE_GAP_DAYS, ResearchError, Candidate, ResearchResult,
)
from .validation import _as_date, _finite_positive, _validate_inputs, _validate_candidate
from .simulation import _leader, _simulate
from .ledger import _reserve_trials


def default_candidates() -> tuple[Candidate, ...]:
    return tuple(Candidate(lookback, stop) for lookback in DEFAULT_LOOKBACKS
                 for stop in DEFAULT_STOP_FRACTIONS)


def run_research(
    series: Mapping[str, Sequence[Mapping[str, object]]],
    benchmark: Sequence[Mapping[str, object]], *,
    candidates: Sequence[Candidate] | None = None,
    budget_gbp: float = DEFAULT_BUDGET_GBP,
    risk_fraction: float = DEFAULT_RISK_FRACTION,
    max_position_fraction: float = DEFAULT_MAX_POSITION_FRACTION,
    train_fraction: float = 0.70,
    trial_cap: int = TRIAL_CAP_ASSUMPTION,
    max_gap_days: int = MAX_STALE_GAP_DAYS,
    trial_ledger_path: str | Path | None = None,
) -> ResearchResult:
    """Select on a chronological training slice and evaluate once on holdout.

    Candidate attempts are charged to a concurrency-safe local SQLite ledger
    before any scoring. The default ledger is ``research/.trial_budget.sqlite3``
    beside this module. This is only a local convenience guardrail: the file is
    deletable/editable, and passing a distinct ``trial_ledger_path`` creates an
    independent budget, so it is not a robust cross-experiment constraint.
    Training selection and holdout evaluation each start with a fresh budget;
    holdout uses the supplied £500 (or ``budget_gbp``) with no training carryover.
    """
    dates = _validate_inputs(series, benchmark, max_gap_days=max_gap_days)
    grid = tuple(default_candidates() if candidates is None else candidates)
    if not grid:
        raise ResearchError("candidate grid cannot be empty")
    if isinstance(trial_cap, bool) or not isinstance(trial_cap, int) or not 1 <= trial_cap <= TRIAL_CAP_ASSUMPTION:
        raise ResearchError(f"trial_cap must be 1..{TRIAL_CAP_ASSUMPTION}")
    if len(grid) > trial_cap:
        raise ResearchError(f"candidate grid has {len(grid)} trials; per-call cap is {trial_cap}")
    for candidate in grid:
        _validate_candidate(candidate)
    if len(set(grid)) != len(grid):
        raise ResearchError("candidate grid cannot contain duplicates")
    for value, label in ((budget_gbp, "budget_gbp"), (risk_fraction, "risk_fraction"),
                         (max_position_fraction, "max_position_fraction"),
                         (train_fraction, "train_fraction")):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ResearchError(f"{label} must be a finite number")
    if budget_gbp <= 0:
        raise ResearchError("budget_gbp must be finite and positive")
    if not 0 < risk_fraction <= 0.02:
        raise ResearchError("risk_fraction must be in (0, 0.02]")
    if not 0 < max_position_fraction <= 1:
        raise ResearchError("max_position_fraction must be in (0, 1]")
    if not 0.5 <= train_fraction <= 0.85:
        raise ResearchError("train_fraction must be between 0.5 and 0.85")

    split = int(len(dates) * train_fraction)
    max_lookback = max(c.lookback for c in grid)
    train_start = max_lookback + 1
    train_end = split - 1
    holdout_start = split
    if train_end <= train_start or len(dates) - holdout_start < 3:
        raise ResearchError("insufficient data for lookback, training, and holdout periods")

    ledger = (Path(__file__).with_name(".trial_budget.sqlite3")
              if trial_ledger_path is None else Path(trial_ledger_path))
    used = _reserve_trials(ledger, len(grid))

    scored: list[tuple[float, int, float, Candidate, dict[str, object]]] = []
    for candidate in grid:
        metrics = _simulate(series, candidate, train_start, train_end,
                            float(budget_gbp), float(risk_fraction),
                            float(max_position_fraction))
        scored.append((float(metrics["return"]), candidate.lookback,
                       float(candidate.stop_fraction), candidate, metrics))
    scored.sort(key=lambda row: (-row[0], row[1], row[2]))
    training_return, _, _, selected, training_metrics = scored[0]

    holdout_metrics = _simulate(series, selected, holdout_start, len(dates) - 1,
                                float(budget_gbp), float(risk_fraction),
                                float(max_position_fraction))
    # Both the cash strategy and benchmark begin at the holdout bar's open;
    # benchmark P/L runs from that executable starting mark to final close.
    benchmark_start = float(benchmark[holdout_start]["open"])
    benchmark_end = float(benchmark[-1]["close"])
    benchmark_return = benchmark_end / benchmark_start - 1.0
    if not math.isfinite(benchmark_return):
        raise ResearchError("benchmark produced non-finite return")
    return ResearchResult(
        selected=selected,
        training_return=training_return,
        holdout_return=float(holdout_metrics["return"]),
        holdout_benchmark_return=benchmark_return,
        holdout_excess_return=float(holdout_metrics["return"]) - benchmark_return,
        training_end=dates[train_end],
        holdout_start=dates[holdout_start],
        holdout_end=dates[-1],
        trials_run=len(grid),
        trial_cap_assumption=TRIAL_CAP_ASSUMPTION,
        trial_budget_used=used,
        budget_gbp=float(budget_gbp),
        max_exposure_fraction=max(float(holdout_metrics["max_exposure_fraction"]),
                                  float(training_metrics["max_exposure_fraction"])),
        max_position_gbp=max(float(holdout_metrics["max_position_gbp"]),
                             float(training_metrics["max_position_gbp"])),
        max_planned_risk_fraction=max(float(holdout_metrics["max_planned_risk_fraction"]),
                                      float(training_metrics["max_planned_risk_fraction"])),
        caveats=(
            "Offline research only; no broker, network, or order-submission path.",
            "Signal at a close trades no earlier than next bar's open; OHLC stop fills are idealized.",
            "Gap/slippage, fees, spread, FX, taxes, corporate actions, liquidity, and survivorship bias are not modelled.",
            f"Long-only cash sizing; each new position is capped at {max_position_fraction:.1%} of current available equity and at the initial budget.",
            "Trial ledger is local and deletable; a different ledger path gets a separate budget, so this is not a robust cross-experiment cap.",
            "Each holdout run starts with a fresh £500 (or configured budget); no training-period cash or positions carry over.",
            "Synthetic fixtures are software checks, not performance evidence or an edge claim.",
            "Candidate selection uses training data only; holdout is evaluation-only and must not be retuned on.",
        ),
    )
