"""Chronological offline walk-forward candidate selection and evaluation.

This module is research-only. It does not connect to a broker, send orders,
fetch data, or persist candidate state. See ``docs/WALK_FORWARD.md`` for the
split contract and simulator limitations.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Mapping, Sequence

from .models import (
    DEFAULT_BUDGET_GBP,
    DEFAULT_MAX_POSITION_FRACTION,
    DEFAULT_RISK_FRACTION,
    MAX_STALE_GAP_DAYS,
    TRIAL_CAP_ASSUMPTION,
    Candidate,
    ResearchError,
)
from .simulation import _simulate
from .validation import _validate_candidate, _validate_inputs


@dataclass(frozen=True)
class WalkForwardFold:
    """Half-open index boundaries for one expanding-history fold.

    Training uses bars ``[0, train_end)``; evaluation uses
    ``[test_start, test_end)``. Therefore ``train_end <= test_start`` is
    required, and training cannot see any bar from its evaluation period.
    Indexes refer to the same aligned bar sequence validated for all assets.
    """

    train_end: int
    test_start: int
    test_end: int


@dataclass(frozen=True)
class CandidateScore:
    candidate: Candidate
    training_return: float
    selected: bool


@dataclass(frozen=True)
class FoldResult:
    fold_number: int
    training_start: str
    training_end: str
    test_start: str
    test_end: str
    selected: Candidate
    candidate_scores: tuple[CandidateScore, ...]
    test_return: float
    test_benchmark_return: float
    test_excess_return: float
    test_final_equity_gbp: float


@dataclass(frozen=True)
class WalkForwardResult:
    folds: tuple[FoldResult, ...]
    trials_run: int
    trial_cap: int
    budget_gbp: float
    risk_fraction: float
    max_position_fraction: float
    caveats: tuple[str, ...]


def _finite_number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ResearchError(f"{name} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ResearchError(f"{name} must be a finite number")
    return number


def _validate_folds(folds: Sequence[WalkForwardFold], count: int,
                    max_lookback: int) -> tuple[WalkForwardFold, ...]:
    if (not isinstance(folds, Sequence) or isinstance(folds, (str, bytes))
            or not folds):
        raise ResearchError("at least one explicit walk-forward fold is required")
    checked: list[WalkForwardFold] = []
    previous: WalkForwardFold | None = None
    for number, fold in enumerate(folds, start=1):
        if not isinstance(fold, WalkForwardFold):
            raise ResearchError("folds must be WalkForwardFold values")
        boundaries = (fold.train_end, fold.test_start, fold.test_end)
        if any(isinstance(value, bool) or not isinstance(value, int)
               for value in boundaries):
            raise ResearchError(f"fold {number}: boundaries must be integer indexes")
        if not (max_lookback + 3 <= fold.train_end <= fold.test_start
                < fold.test_end <= count):
            raise ResearchError(
                f"fold {number}: invalid split, insufficient lookback, or out-of-range boundary"
            )
        # _simulate requires at least two execution bars and a start strictly
        # after the candidate lookback; training uses a common start below.
        if fold.train_end - (max_lookback + 1) < 2:
            raise ResearchError(f"fold {number}: insufficient training history")
        if previous is not None:
            if (fold.train_end <= previous.train_end
                    or fold.test_start < previous.test_end
                    or fold.test_end <= previous.test_end):
                raise ResearchError(
                    f"fold {number}: folds must progress strictly forward without overlapping tests"
                )
        checked.append(fold)
        previous = fold
    return tuple(checked)


def run_walk_forward(
    series: Mapping[str, Sequence[Mapping[str, object]]],
    benchmark: Sequence[Mapping[str, object]],
    *,
    folds: Sequence[WalkForwardFold],
    candidates: Sequence[Candidate],
    budget_gbp: float = DEFAULT_BUDGET_GBP,
    risk_fraction: float = DEFAULT_RISK_FRACTION,
    max_position_fraction: float = DEFAULT_MAX_POSITION_FRACTION,
    trial_cap: int = TRIAL_CAP_ASSUMPTION,
    max_gap_days: int = MAX_STALE_GAP_DAYS,
) -> WalkForwardResult:
    """Select on each expanding training history, then score its unseen test.

    The caller must supply all splits explicitly. Every training score and
    evaluation starts a fresh simulated account; the next fold's expanding
    training history may include bars from completed prior test folds. Candidate
    selection maximizes training return; ties are resolved by smaller lookback
    then smaller stop fraction. All candidate training scores are returned.
    """
    dates = _validate_inputs(series, benchmark, max_gap_days=max_gap_days)
    if not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes)) or not candidates:
        raise ResearchError("candidate grid cannot be empty")
    grid = tuple(candidates)
    for candidate in grid:
        _validate_candidate(candidate)
    if len(set(grid)) != len(grid):
        raise ResearchError("candidate grid cannot contain duplicates")
    if isinstance(trial_cap, bool) or not isinstance(trial_cap, int) or not 1 <= trial_cap <= TRIAL_CAP_ASSUMPTION:
        raise ResearchError(f"trial_cap must be 1..{TRIAL_CAP_ASSUMPTION}")
    max_lookback = max(candidate.lookback for candidate in grid)
    checked_folds = _validate_folds(folds, len(dates), max_lookback)
    total_trials = len(grid) * len(checked_folds)
    if total_trials > trial_cap:
        raise ResearchError(
            f"walk-forward run requires {total_trials} candidate trials; cap is {trial_cap}"
        )

    budget = _finite_number(budget_gbp, "budget_gbp")
    risk = _finite_number(risk_fraction, "risk_fraction")
    max_position = _finite_number(max_position_fraction, "max_position_fraction")
    if budget <= 0:
        raise ResearchError("budget_gbp must be finite and positive")
    if not 0 < risk <= 0.02:
        raise ResearchError("risk_fraction must be in (0, 0.02]")
    if not 0 < max_position <= 1:
        raise ResearchError("max_position_fraction must be in (0, 1]")

    results: list[FoldResult] = []
    for fold_number, fold in enumerate(checked_folds, start=1):
        training_start_index = max_lookback + 1
        training_end_index = fold.train_end - 1
        test_end_index = fold.test_end - 1
        scored: list[tuple[Candidate, float]] = []
        for candidate in grid:
            metrics = _simulate(series, candidate, training_start_index,
                                training_end_index, budget, risk, max_position)
            score = _finite_number(metrics.get("return"), "training return")
            _finite_number(metrics.get("final_equity"), "training final equity")
            scored.append((candidate, score))
        ranked = sorted(scored, key=lambda item: (
            -item[1], item[0].lookback, float(item[0].stop_fraction)))
        selected = ranked[0][0]
        score_records = tuple(
            CandidateScore(candidate=candidate, training_return=score,
                           selected=(candidate == selected))
            for candidate, score in scored
        )

        test_metrics = _simulate(series, selected, fold.test_start,
                                test_end_index, budget, risk, max_position)
        test_return = _finite_number(test_metrics.get("return"), "test return")
        final_equity = _finite_number(test_metrics.get("final_equity"), "test final equity")
        benchmark_start = _finite_number(benchmark[fold.test_start].get("open"),
                                         "benchmark test open")
        benchmark_end = _finite_number(benchmark[test_end_index].get("close"),
                                       "benchmark test close")
        benchmark_return = benchmark_end / benchmark_start - 1.0
        excess = test_return - benchmark_return
        if not all(math.isfinite(value) for value in (benchmark_return, excess)):
            raise ResearchError("nonfinite evaluation result")
        results.append(FoldResult(
            fold_number=fold_number,
            training_start=dates[training_start_index],
            training_end=dates[training_end_index],
            test_start=dates[fold.test_start],
            test_end=dates[test_end_index],
            selected=selected,
            candidate_scores=score_records,
            test_return=test_return,
            test_benchmark_return=benchmark_return,
            test_excess_return=excess,
            test_final_equity_gbp=final_equity,
        ))

    return WalkForwardResult(
        folds=tuple(results),
        trials_run=total_trials,
        trial_cap=trial_cap,
        budget_gbp=budget,
        risk_fraction=risk,
        max_position_fraction=max_position,
        caveats=(
            "Offline research only; no broker, network, credentials, or order-submission path.",
            "Candidate selection uses only bars before that fold's test period; do not retune against reported test results.",
            "Each candidate training score and each test evaluation resets to the configured budget; there is no continuous portfolio carry.",
            "Next-open signals and OHLC stop fills are idealized; gaps/slippage, fees, spread, FX, taxes, corporate actions, liquidity, and survivorship bias are not modelled.",
            "The 20-trial ceiling is an implementation limit, not a statistically justified threshold or user-approved risk limit.",
            "Historical/synthetic simulation scores are not evidence of profitability, an edge, protection, or readiness to trade.",
        ),
    )
