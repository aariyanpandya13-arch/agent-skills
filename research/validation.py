"""Input and candidate validation for the offline simulator."""
from __future__ import annotations
from datetime import date
import math
from typing import Mapping, Sequence
from .models import MAX_STALE_GAP_DAYS, Candidate, ResearchError


def _as_date(value: object) -> date:
    if not isinstance(value, str):
        raise ResearchError("bar dates must be ISO YYYY-MM-DD strings")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ResearchError(f"invalid ISO date: {value!r}") from exc
    if parsed.isoformat() != value:
        raise ResearchError(f"date must use canonical YYYY-MM-DD: {value!r}")
    return parsed


def _finite_positive(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def _validate_inputs(
    series: Mapping[str, Sequence[Mapping[str, object]]],
    benchmark: Sequence[Mapping[str, object]],
    max_gap_days: int = MAX_STALE_GAP_DAYS,
) -> list[str]:
    if not isinstance(series, Mapping) or not series:
        raise ResearchError("at least one asset series is required")
    if isinstance(max_gap_days, bool) or not isinstance(max_gap_days, int) or max_gap_days < 1:
        raise ResearchError("max_gap_days must be a positive integer")
    if not isinstance(benchmark, Sequence) or isinstance(benchmark, (str, bytes)) or not benchmark:
        raise ResearchError("benchmark series is required")
    if any(not isinstance(name, str) or not name.strip() for name in series):
        raise ResearchError("asset names must be non-empty strings")

    canonical_dates: list[str] | None = None
    all_series = [(name, bars) for name, bars in series.items()] + [("benchmark", benchmark)]
    for label, bars in all_series:
        if not isinstance(bars, Sequence) or isinstance(bars, (str, bytes)) or len(bars) < 2:
            raise ResearchError(f"{label}: at least two bars are required")
        dates: list[str] = []
        previous: date | None = None
        for ix, bar in enumerate(bars):
            if not isinstance(bar, Mapping) or "date" not in bar:
                raise ResearchError(f"{label}: bar {ix} is missing date")
            day_text = bar["date"]
            day = _as_date(day_text)
            if previous is not None:
                gap = (day - previous).days
                if gap <= 0:
                    raise ResearchError(f"{label}: dates must be strictly increasing")
                if gap > max_gap_days:
                    raise ResearchError(f"{label}: stale/missing-data gap of {gap} days")
            previous = day
            dates.append(day_text)
            prices: dict[str, float] = {}
            for field in ("open", "high", "low", "close"):
                if field not in bar or (value := _finite_positive(bar[field])) is None:
                    raise ResearchError(f"{label}: bar {ix} {field} must be finite and positive")
                prices[field] = value
            if (prices["low"] > min(prices["open"], prices["close"]) or
                    prices["high"] < max(prices["open"], prices["close"]) or
                    prices["low"] > prices["high"]):
                raise ResearchError(f"{label}: bar {ix} has inconsistent OHLC values")
        if canonical_dates is None:
            canonical_dates = dates
        elif dates != canonical_dates:
            raise ResearchError(f"{label}: dates must exactly align with all other series")
    assert canonical_dates is not None
    return canonical_dates


def _validate_candidate(candidate: Candidate) -> None:
    if not isinstance(candidate, Candidate):
        raise ResearchError("every candidate must be a Candidate")
    if (isinstance(candidate.lookback, bool) or not isinstance(candidate.lookback, int)
            or candidate.lookback < 2):
        raise ResearchError("candidate lookback must be an integer >= 2")
    stop = candidate.stop_fraction
    if (isinstance(stop, bool) or not isinstance(stop, (int, float))
            or not math.isfinite(float(stop)) or not 0 < stop < 1):
        raise ResearchError("stop_fraction must be finite and between 0 and 1")
