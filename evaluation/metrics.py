from __future__ import annotations
from datetime import datetime, timedelta
from decimal import Context, Decimal, DecimalException, localcontext
from typing import Sequence
from .core import (EvaluationError, Observation, Window, EvaluationCriteria, WindowMetrics, EvaluationReport, _decimal, _validate_series, _validate_windows, _max_drawdown)

def _annualized_return(values: Sequence[Decimal], timestamps: Sequence[datetime],
                       periods_per_year: int | None) -> Decimal | None:
    if periods_per_year is None:
        return None
    if any((later - earlier) != (timestamps[1] - timestamps[0])
           for earlier, later in zip(timestamps, timestamps[1:])):
        return None
    periods = len(values) - 1
    try:
        exponent = Decimal(periods_per_year) / Decimal(periods)
        ratio = values[-1] / values[0]
        growth = (ratio.ln() * exponent).exp()
        value = growth - 1
    except (ArithmeticError, DecimalException, OverflowError, ValueError) as exc:
        raise EvaluationError("annualized return is outside supported numeric range") from exc
    if not growth.is_finite() or growth <= 0 or not value.is_finite():
        raise EvaluationError("annualized return is outside supported numeric range")
    return value


def _window_metrics(name: str, indices: tuple[int, ...],
                    strategy: tuple[Observation, ...],
                    benchmark: tuple[Observation, ...],
                    costs: tuple[Decimal, ...],
                    periods_per_year: int | None) -> WindowMetrics:
    # Use an explicit, isolated precision: caller-modified global Decimal
    # precision/traps must not silently change evaluation results.
    try:
        with localcontext(Context(prec=50)):
            gross = [strategy[i].equity for i in indices]
            bench = [benchmark[i].equity for i in indices]
            net = [gross[0]]
            explicit_cost_total = Decimal("0")
            for local_index, (before, after) in enumerate(zip(gross, gross[1:])):
                global_index = indices[local_index]
                cost = costs[global_index]
                explicit_cost_total += cost
                net.append(net[-1] * (after / before) - cost)
                if net[-1] <= 0:
                    raise EvaluationError(f"explicit costs exhaust net equity in {name}")
            gross_return = gross[-1] / gross[0] - 1
            net_return = net[-1] / net[0] - 1
            benchmark_return = bench[-1] / bench[0] - 1
            point_times = [strategy[i].timestamp for i in indices]
            return WindowMetrics(
                name=name,
                observation_count=len(indices),
                period_count=len(indices) - 1,
                gross_return=gross_return,
                net_return=net_return,
                benchmark_return=benchmark_return,
                net_excess_return=net_return - benchmark_return,
                gross_max_drawdown=_max_drawdown(gross),
                net_max_drawdown=_max_drawdown(net),
                explicit_cost_total=explicit_cost_total,
                annualized_gross_return=_annualized_return(gross, point_times, periods_per_year),
                annualized_net_return=_annualized_return(net, point_times, periods_per_year),
            )
    except DecimalException as exc:
        raise EvaluationError(f"numeric range or precision failure in {name} window") from exc


def _validate_criteria(criteria: EvaluationCriteria | None) -> EvaluationCriteria | None:
    if criteria is None:
        return None
    if not isinstance(criteria, EvaluationCriteria):
        raise EvaluationError("criteria must be EvaluationCriteria or None")
    if criteria.min_net_return is not None:
        _decimal(criteria.min_net_return, "criteria.min_net_return")
    if criteria.max_net_drawdown is not None:
        value = _decimal(criteria.max_net_drawdown, "criteria.max_net_drawdown", nonnegative=True)
        if value >= 1:
            raise EvaluationError("criteria.max_net_drawdown must be below 1")
    if criteria.min_excess_return is not None:
        _decimal(criteria.min_excess_return, "criteria.min_excess_return")
    return criteria


def evaluate_equity_series(
    strategy: Sequence[Observation],
    benchmark: Sequence[Observation] | None,
    windows: Sequence[Window],
    *,
    costs_per_interval: Sequence[Decimal] | None = None,
    periods_per_year: int | None = None,
    max_gap: timedelta | None = None,
    criteria: EvaluationCriteria | None = None,
) -> EvaluationReport:
    """Evaluate already-existing observations; never creates a backtest.

    Cost element ``i`` is an amount paid at the end of the interval from
    strategy observation ``i`` to ``i + 1``. Costs are deducted once from a
    recursively compounded net-equity path; gross input equity is never
    modified. The sequence has one fewer cost than observations. Nonzero costs
    for intervals crossing declared window boundaries are rejected: those
    boundary intervals and their returns are excluded from all window metrics.
    The strategy input is assumed to be pre-cost; if it already reflects costs,
    do not supply those costs again (this evaluator cannot infer the basis).

    Annualization is returned only when the caller supplies a positive integer
    ``periods_per_year`` and all timestamps within that window are exactly
    equally spaced. No cadence is inferred from dates.
    """
    points = _validate_series(strategy, "strategy")
    if benchmark is None:
        raise EvaluationError("a benchmark series is required")
    bench = _validate_series(benchmark, "benchmark")
    if len(points) != len(bench) or tuple(p.timestamp for p in points) != tuple(p.timestamp for p in bench):
        raise EvaluationError("benchmark observations must be present and timestamp-aligned")

    if periods_per_year is not None and (isinstance(periods_per_year, bool)
                                         or not isinstance(periods_per_year, int)
                                         or periods_per_year <= 0):
        raise EvaluationError("periods_per_year must be a positive integer or None")
    if max_gap is not None and (not isinstance(max_gap, timedelta) or max_gap <= timedelta(0)):
        raise EvaluationError("max_gap must be a positive timedelta or None")
    timestamps = tuple(point.timestamp for point in points)
    if max_gap is not None and any(b - a > max_gap for a, b in zip(timestamps, timestamps[1:])):
        raise EvaluationError("observation gap exceeds configured max_gap; stale/missing data suspected")

    if costs_per_interval is None:
        costs = tuple(Decimal("0") for _ in range(len(points) - 1))
    else:
        if isinstance(costs_per_interval, (str, bytes)) or not isinstance(costs_per_interval, Sequence):
            raise EvaluationError("costs_per_interval must be a sequence of finite Decimals")
        if len(costs_per_interval) != len(points) - 1:
            raise EvaluationError("costs_per_interval must contain one amount per adjacent observation pair")
        costs = tuple(_decimal(cost, f"costs_per_interval[{i}]", nonnegative=True)
                      for i, cost in enumerate(costs_per_interval))

    validated_criteria = _validate_criteria(criteria)
    assigned = _validate_windows(windows, timestamps)
    window_by_observation = {
        index: window.name
        for window, indices in assigned
        for index in indices
    }
    for index, cost in enumerate(costs):
        if (cost != 0
                and window_by_observation[index] != window_by_observation[index + 1]):
            raise EvaluationError(
                f"costs_per_interval[{index}] is nonzero for an interval crossing "
                "a window boundary; boundary returns/costs are excluded"
            )
    metrics = tuple(_window_metrics(window.name, indices, points, bench, costs,
                                    periods_per_year)
                    for window, indices in assigned)
    if validated_criteria is None or all(getattr(validated_criteria, field) is None
                                         for field in ("min_net_return", "max_net_drawdown", "min_excess_return")):
        status = "not_evaluated"
    else:
        holdout = metrics[-1]
        checks: list[bool] = []
        if validated_criteria.min_net_return is not None:
            checks.append(holdout.net_return >= validated_criteria.min_net_return)
        if validated_criteria.max_net_drawdown is not None:
            checks.append(holdout.net_max_drawdown <= validated_criteria.max_net_drawdown)
        if validated_criteria.min_excess_return is not None:
            checks.append(holdout.net_excess_return >= validated_criteria.min_excess_return)
        status = "criteria_met" if all(checks) else "criteria_not_met"
    return EvaluationReport(windows=metrics, criteria_status=status)
