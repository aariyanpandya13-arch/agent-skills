"""Offline, framework-agnostic metrics for supplied synthetic equity observations.

This module computes descriptive metrics only. It does not simulate a strategy,
select parameters, fetch data, infer fills, or authorize trading. See README.md for
input conventions and limitations.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Context, Decimal, DecimalException, localcontext
from typing import Sequence


class EvaluationError(ValueError):
    """Invalid or incomplete evaluation inputs."""


@dataclass(frozen=True)
class Observation:
    timestamp: datetime
    equity: Decimal


@dataclass(frozen=True)
class Window:
    name: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class EvaluationCriteria:
    """Optional user-supplied holdout checks; unset values are not evaluated."""

    min_net_return: Decimal | None = None
    max_net_drawdown: Decimal | None = None
    min_excess_return: Decimal | None = None


@dataclass(frozen=True)
class WindowMetrics:
    name: str
    observation_count: int
    period_count: int
    gross_return: Decimal
    net_return: Decimal
    benchmark_return: Decimal
    net_excess_return: Decimal
    gross_max_drawdown: Decimal
    net_max_drawdown: Decimal
    explicit_cost_total: Decimal
    annualized_gross_return: Decimal | None
    annualized_net_return: Decimal | None


@dataclass(frozen=True)
class EvaluationReport:
    windows: tuple[WindowMetrics, ...]
    criteria_status: str
    # A supplied series cannot prove that the caller did not inspect/select on
    # holdout. This explicit status is intentionally not a pass/fail assertion.
    holdout_selection_audit: str = "not_verifiable_from_supplied_series"
    limitations: tuple[str, ...] = (
        "Synthetic/manual observations only; this is not a backtest or evidence of strategy edge.",
        "No price fills, slippage, spread, taxes, FX, liquidity, corporate actions, or market data are modelled.",
        "Decimal arithmetic uses an isolated 50-digit context; annualized values are numeric approximations.",
        "Strategy equity must be pre-cost for supplied costs to yield a valid net path; already-net inputs cannot be detected.",
        "Only explicit per-interval costs are deducted; omitted costs are not estimated.",
        "Holdout non-inspection, cherry-picking, and lookahead/leakage in supplied-data construction cannot be verified from values alone.",
        "No acceptance defaults are set; even criteria met is not a profitability claim or trade authorization.",
    )


def _decimal(value: object, label: str, *, positive: bool = False,
             nonnegative: bool = False) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise EvaluationError(f"{label} must be a finite Decimal")
    if positive and value <= 0:
        raise EvaluationError(f"{label} must be positive")
    if nonnegative and value < 0:
        raise EvaluationError(f"{label} cannot be negative")
    return value


def _utc(value: object, label: str) -> datetime:
    if not isinstance(value, datetime):
        raise EvaluationError(f"{label} must be a timezone-aware UTC datetime")
    try:
        tz = value.tzinfo
        if tz is None:
            raise EvaluationError(f"{label} must be a timezone-aware UTC datetime")
        offset = value.utcoffset()
        zone_name = getattr(tz, "key", None) or value.tzname()
        normalized = value.astimezone(timezone.utc)
        is_utc = offset == timedelta(0) and zone_name in (
            "UTC", "Etc/UTC", "GMT", "UTC+00:00")
        if not isinstance(normalized, datetime) or normalized.tzinfo is not timezone.utc:
            raise EvaluationError(f"{label} must be a valid UTC datetime")
    except EvaluationError:
        raise
    except Exception as exc:  # malformed/custom datetime or tzinfo methods
        raise EvaluationError(f"{label} must be a valid UTC datetime") from exc
    if not is_utc:
        raise EvaluationError(f"{label} must be UTC")
    return normalized


def _validate_series(series: Sequence[Observation], label: str) -> tuple[Observation, ...]:
    if isinstance(series, (str, bytes)) or not isinstance(series, Sequence):
        raise EvaluationError(f"{label} must be a sequence of observations")
    points = tuple(series)
    if not points:
        raise EvaluationError(f"{label} cannot be empty")
    normalized: list[Observation] = []
    previous: datetime | None = None
    for index, point in enumerate(points):
        if not isinstance(point, Observation):
            raise EvaluationError(f"{label}[{index}] must be an Observation")
        timestamp = _utc(point.timestamp, f"{label}[{index}].timestamp")
        equity = _decimal(point.equity, f"{label}[{index}].equity", positive=True)
        if previous is not None and timestamp <= previous:
            raise EvaluationError(f"{label} timestamps must be strictly increasing")
        normalized.append(Observation(timestamp, equity))
        previous = timestamp
    return tuple(normalized)


def _validate_windows(windows: Sequence[Window], timestamps: tuple[datetime, ...]) -> tuple[tuple[Window, tuple[int, ...]], ...]:
    if isinstance(windows, (str, bytes)) or not isinstance(windows, Sequence):
        raise EvaluationError("windows must be a sequence")
    items = tuple(windows)
    expected = ("training", "validation", "holdout")
    if len(items) != 3 or any(not isinstance(w, Window) for w in items):
        raise EvaluationError("windows must be training, validation, holdout in that order")
    if tuple(w.name for w in items) != expected:
        raise EvaluationError("windows must be training, validation, holdout in that order")
    normalized: list[Window] = []
    for item in items:
        start = _utc(item.start, f"{item.name}.start")
        end = _utc(item.end, f"{item.name}.end")
        if start >= end:
            raise EvaluationError(f"{item.name} window must have start before end")
        normalized.append(Window(item.name, start, end))
    for prior, later in zip(normalized, normalized[1:]):
        if prior.end >= later.start:
            raise EvaluationError("evaluation windows overlap or are not strictly ordered")

    assigned: list[tuple[Window, tuple[int, ...]]] = []
    seen: set[int] = set()
    for window in normalized:
        indices = tuple(i for i, timestamp in enumerate(timestamps)
                        if window.start <= timestamp <= window.end)
        if len(indices) < 2:
            raise EvaluationError(f"{window.name} requires at least two observations")
        if any(i in seen for i in indices):
            raise EvaluationError("an observation belongs to overlapping windows")
        seen.update(indices)
        assigned.append((window, indices))
    if seen != set(range(len(timestamps))):
        raise EvaluationError("every observation must belong to exactly one declared window")
    return tuple(assigned)


def _max_drawdown(values: Sequence[Decimal]) -> Decimal:
    peak = values[0]
    worst = Decimal("0")
    for value in values:
        if value > peak:
            peak = value
        drawdown = (peak - value) / peak
        if drawdown > worst:
            worst = drawdown
    return worst
