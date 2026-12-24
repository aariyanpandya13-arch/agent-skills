"""Cost-aware, frozen-candidate holdout evaluation; offline research only."""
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
from .validation import _validate_candidate, _validate_inputs


@dataclass(frozen=True)
class TradingCosts:
    """Explicit user-supplied costs, all in basis points.

    ``spread_bps`` is the full quoted spread, so half is charged on each side.
    Slippage is an additional adverse per-side price impact; commission is a
    separate per-side notional charge. These are assumptions, not broker or
    market estimates.
    """

    spread_bps: float = 0.0
    slippage_bps: float = 0.0
    commission_bps: float = 0.0


@dataclass(frozen=True)
class TrainingScore:
    candidate: Candidate
    net_return: float
    estimated_cost_gbp: float
    selected: bool


@dataclass(frozen=True)
class CostedHoldoutResult:
    selected: Candidate
    training_end: str
    holdout_start: str
    holdout_end: str
    training_scores: tuple[TrainingScore, ...]
    training_net_return: float
    holdout_net_return: float
    holdout_benchmark_net_return: float
    holdout_excess_net_return: float
    holdout_cost_gbp: float
    trials_run: int
    trial_cap: int
    budget_gbp: float
    risk_fraction: float
    max_position_fraction: float
    costs: TradingCosts
    caveats: tuple[str, ...]


def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ResearchError(f"{name} must be a finite number")
    try:
        value = float(value)
    except (OverflowError, ValueError) as exc:
        raise ResearchError(f"{name} must be a finite number") from exc
    if not math.isfinite(value):
        raise ResearchError(f"{name} must be a finite number")
    return value


def _check_costs(costs: TradingCosts) -> tuple[float, float]:
    if not isinstance(costs, TradingCosts):
        raise ResearchError("costs must be a TradingCosts value")
    spread = _number(costs.spread_bps, "spread_bps")
    slippage = _number(costs.slippage_bps, "slippage_bps")
    commission = _number(costs.commission_bps, "commission_bps")
    if min(spread, slippage, commission) < 0:
        raise ResearchError("trading costs cannot be negative")
    # A full spread is paid half on either side; the remaining terms are
    # adverse per-side rates. Reject pathological settings that erase proceeds.
    impact_rate = spread / 20_000.0 + slippage / 10_000.0
    commission_rate = commission / 10_000.0
    if impact_rate + commission_rate >= 1.0:
        raise ResearchError("combined per-side costs must be below 100%")
    return impact_rate, commission_rate


from ._costed_simulation import _simulate_costed


def run_costed_holdout(
    series: Mapping[str, Sequence[Mapping[str, object]]],
    benchmark: Sequence[Mapping[str, object]],
    *,
    training_end: int,
    holdout_start: int,
    holdout_end: int,
    candidates: Sequence[Candidate],
    costs: TradingCosts,
    budget_gbp: float = DEFAULT_BUDGET_GBP,
    risk_fraction: float = DEFAULT_RISK_FRACTION,
    max_position_fraction: float = DEFAULT_MAX_POSITION_FRACTION,
    trial_cap: int = TRIAL_CAP_ASSUMPTION,
    max_gap_days: int = MAX_STALE_GAP_DAYS,
) -> CostedHoldoutResult:
    """Choose on a historical prefix, freeze that choice, then test once.

    Boundaries are integer bar indexes: training includes ``[0, training_end)``;
    holdout execution/valuation uses ``[holdout_start, holdout_end)``. A gap is
    allowed, but the periods may not overlap. Candidate ranking sees training
    bars only. The chosen candidate is evaluated once on holdout; holdout results
    are never used to choose or rerank candidates. The caller is responsible
    for pre-registering boundaries and not retuning after seeing this output.
    """
    dates = _validate_inputs(series, benchmark, max_gap_days=max_gap_days)
    if not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes)) or not candidates:
        raise ResearchError("candidate grid cannot be empty")
    grid = tuple(candidates)
    for candidate in grid:
        try:
            _validate_candidate(candidate)
        except (OverflowError, ValueError) as exc:
            raise ResearchError("candidate contains an invalid numeric value") from exc
    if len(set(grid)) != len(grid):
        raise ResearchError("candidate grid cannot contain duplicates")
    if isinstance(trial_cap, bool) or not isinstance(trial_cap, int) or not 1 <= trial_cap <= TRIAL_CAP_ASSUMPTION:
        raise ResearchError(f"trial_cap must be 1..{TRIAL_CAP_ASSUMPTION}")
    if len(grid) > trial_cap:
        raise ResearchError(f"candidate grid has {len(grid)} trials; cap is {trial_cap}")
    max_lookback = max(candidate.lookback for candidate in grid)
    boundaries = (training_end, holdout_start, holdout_end)
    if any(isinstance(value, bool) or not isinstance(value, int) for value in boundaries):
        raise ResearchError("split boundaries must be integer indexes")
    if not (max_lookback + 3 <= training_end <= holdout_start
            and holdout_start > max_lookback
            and holdout_start + 2 <= holdout_end <= len(dates)):
        raise ResearchError("invalid chronological split, insufficient history, or out-of-range boundary")

    budget = _number(budget_gbp, "budget_gbp")
    risk = _number(risk_fraction, "risk_fraction")
    max_position = _number(max_position_fraction, "max_position_fraction")
    if budget <= 0:
        raise ResearchError("budget_gbp must be finite and positive")
    if not 0 < risk <= 0.02:
        raise ResearchError("risk_fraction must be in (0, 0.02]")
    if not 0 < max_position <= 1:
        raise ResearchError("max_position_fraction must be in (0, 1]")
    impact_rate, commission_rate = _check_costs(costs)

    train_end_index = training_end - 1
    training_rows: list[tuple[Candidate, float, float]] = []
    # Deliberately limit both the simulated interval and its end to the
    # training prefix. Holdout prices cannot affect candidate scores/selection.
    for candidate in grid:
        score, modeled_cost = _simulate_costed(
            series, candidate, max_lookback + 1, train_end_index,
            budget, risk, max_position, impact_rate, commission_rate,
        )
        training_rows.append((candidate, score, modeled_cost))
    ranked = sorted(training_rows, key=lambda row: (
        -row[1], row[0].lookback, float(row[0].stop_fraction)))
    selected = ranked[0][0]
    training_scores = tuple(TrainingScore(
        candidate=candidate, net_return=score,
        estimated_cost_gbp=modeled_cost, selected=(candidate == selected),
    ) for candidate, score, modeled_cost in training_rows)

    holdout_net, holdout_cost = _simulate_costed(
        series, selected, holdout_start, holdout_end - 1,
        budget, risk, max_position, impact_rate, commission_rate,
    )
    # Buy-and-hold benchmark buys at the first holdout open and liquidates at
    # the last holdout close, charging the same modeled two-sided rates.
    benchmark_buy = _number(benchmark[holdout_start].get("open"), "benchmark holdout open")
    benchmark_sell = _number(benchmark[holdout_end - 1].get("close"), "benchmark holdout close")
    benchmark_factor = (benchmark_sell * (1.0 - impact_rate - commission_rate)
                        / (benchmark_buy * (1.0 + impact_rate + commission_rate)))
    benchmark_net = benchmark_factor - 1.0
    excess = holdout_net - benchmark_net
    if not all(math.isfinite(v) for v in (holdout_net, holdout_cost, benchmark_net, excess)):
        raise ResearchError("holdout produced non-finite results")

    return CostedHoldoutResult(
        selected=selected,
        training_end=dates[train_end_index],
        holdout_start=dates[holdout_start],
        holdout_end=dates[holdout_end - 1],
        training_scores=training_scores,
        training_net_return=next(score for candidate, score, _ in training_rows
                                 if candidate == selected),
        holdout_net_return=holdout_net,
        holdout_benchmark_net_return=benchmark_net,
        holdout_excess_net_return=excess,
        holdout_cost_gbp=holdout_cost,
        trials_run=len(grid),
        trial_cap=trial_cap,
        budget_gbp=budget,
        risk_fraction=risk,
        max_position_fraction=max_position,
        costs=costs,
        caveats=(
            "Offline simulation only: no broker, network, account access, or orders.",
            "Spread, slippage, and commission are configurable assumptions, not measured or realistic actual estimates.",
            "This function selects on the supplied training prefix and tests the frozen selection once; it cannot prevent the caller from retuning after inspecting holdout results or reusing the same holdout.",
            "The holdout is not globally reserved, immutable, or statistically independent; pre-register split and candidate grid before viewing it.",
            "Next-open signals and daily OHLC stop triggers are simplified; liquidity, market impact beyond the supplied rate, changing spreads, taxes, FX, dividends/corporate actions, and survivorship bias are not fully represented.",
            "Historical or synthetic net returns do not prove profitability, an edge, protection, or readiness to trade.",
        ),
    )
