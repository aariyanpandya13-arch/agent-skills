#!/usr/bin/env python3
"""One pre-specified, exploratory SP500 close-only backtest.

No network or file I/O occurs on import. Run explicitly with:
  python research/exploratory_sp500_2023_2025.py
The script fetches the bounded FRED CSV into memory, prints summary metrics,
and never saves or prints the raw series.
"""
from __future__ import annotations

import csv
import json
import math
import sys
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

SERIES_ID = "SP500"
SOURCE_URL = (
    "https://fred.stlouisfed.org/graph/fredgraph.csv"
    "?id=SP500&cosd=2022-11-01&coed=2025-12-31"
)
WARMUP_START = date(2022, 11, 1)
TEST_START = date(2023, 1, 1)
TEST_END = date(2025, 12, 31)
LOOKBACK = 20
ONE_WAY_COST_BPS = 10.0


def parse_csv(payload: bytes) -> list[tuple[date, float]]:
    """Parse FRED's two-column CSV; discard blank calendar/holiday rows."""
    text = payload.decode("utf-8-sig")
    reader = csv.DictReader(text.splitlines())
    if reader.fieldnames is None:
        raise ValueError("FRED CSV has no header")
    fields = {name.strip().lower(): name for name in reader.fieldnames}
    if "observation_date" not in fields or SERIES_ID.lower() not in fields:
        raise ValueError(f"Unexpected FRED CSV columns: {reader.fieldnames!r}")
    rows: list[tuple[date, float]] = []
    for row in reader:
        raw_date = (row.get(fields["observation_date"]) or "").strip()
        raw_value = (row.get(fields[SERIES_ID.lower()]) or "").strip()
        if not raw_date or not raw_value or raw_value == ".":
            continue
        try:
            day = date.fromisoformat(raw_date)
            close = float(raw_value)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Malformed FRED observation: {row!r}") from exc
        if not math.isfinite(close) or close <= 0:
            raise ValueError(f"Invalid index close on {day}: {raw_value!r}")
        if not WARMUP_START <= day <= TEST_END:
            continue
        rows.append((day, close))
    if not rows:
        raise ValueError("FRED returned no usable observations")
    if any(rows[i][0] >= rows[i + 1][0] for i in range(len(rows) - 1)):
        raise ValueError("FRED observations are not strictly date-sorted")
    return rows


def fetch_rows() -> tuple[list[tuple[date, float]], str, str | None]:
    """Fetch bounded public CSV once; return rows, UTC retrieval time, HTTP date."""
    request = Request(
        SOURCE_URL,
        headers={"User-Agent": "exploratory-personal-research/1.0"},
        method="GET",
    )
    with urlopen(request, timeout=30) as response:
        payload = response.read(2_000_000)
        if response.read(1):
            raise ValueError("FRED response exceeded 2 MB safety limit")
        http_date = response.headers.get("Date")
    retrieved_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    # Parse only for format validation; retain original header as source metadata.
    if http_date:
        parsedate_to_datetime(http_date)
    return parse_csv(payload), retrieved_at, http_date


def moving_average_signals(closes: list[float], lookback: int = LOOKBACK) -> list[int | None]:
    """At each close t, be long iff close[t] is strictly above its trailing SMA."""
    if lookback < 1:
        raise ValueError("lookback must be positive")
    if any(not math.isfinite(value) or value <= 0 for value in closes):
        raise ValueError("closes must be finite and positive")
    result: list[int | None] = [None] * len(closes)
    running = 0.0
    for i, value in enumerate(closes):
        running += value
        if i >= lookback:
            running -= closes[i - lookback]
        if i + 1 >= lookback:
            sma = running / lookback
            result[i] = 1 if value > sma else 0
    return result


def interval_result(
    closes: list[float], signals: list[int | None], i: int, cost_rate: float
) -> tuple[float, float, int, int]:
    """Return strategy return, benchmark return, held position, and turnover."""
    if i <= 0 or i >= len(closes) or len(signals) != len(closes):
        raise ValueError("Invalid close/signal interval index")
    position = 0 if i < 2 or signals[i - 2] is None else int(signals[i - 2])
    previous_position = 0 if i < 3 or signals[i - 3] is None else int(signals[i - 3])
    turnover = abs(position - previous_position)
    gross_return = closes[i] / closes[i - 1] - 1.0
    strategy_return = (1.0 + position * gross_return) * (1.0 - cost_rate * turnover) - 1.0
    return strategy_return, gross_return, position, turnover


def calculate_metrics(
    rows: list[tuple[date, float]],
    *,
    lookback: int = LOOKBACK,
    one_way_cost_bps: float = ONE_WAY_COST_BPS,
) -> dict[str, object]:
    """Compute aligned close-to-close strategy and price-index benchmark metrics.

    A signal at close t is not filled until close t+1. It holds from that fill
    close through the next close-to-close interval. Thus an interval ending at
    index i uses signal[i-2], and any rebalance cost at the prior close is
    charged on that interval. This intentionally adds one full close of delay.
    """
    if one_way_cost_bps < 0 or not math.isfinite(one_way_cost_bps):
        raise ValueError("one_way_cost_bps must be finite and nonnegative")
    if lookback < 1:
        raise ValueError("lookback must be positive")
    if len(rows) < lookback + 3:
        raise ValueError("Insufficient observations for warm-up and execution delay")
    dates = [item[0] for item in rows]
    closes = [item[1] for item in rows]
    if any(type(day) is not date for day in dates):
        raise ValueError("observation dates must be datetime.date values")
    if any(dates[i] >= dates[i + 1] for i in range(len(dates) - 1)):
        raise ValueError("observations must be strictly date-sorted")
    if any(not math.isfinite(close) or close <= 0 for close in closes):
        raise ValueError("closes must be finite and positive")
    signals = moving_average_signals(closes, lookback)
    cost_rate = one_way_cost_bps / 10_000.0

    strat_factor = 1.0
    bench_factor = 1.0
    strat_peak = 1.0
    bench_peak = 1.0
    strat_max_dd = 0.0
    bench_max_dd = 0.0
    total_transitions = 0
    test_interval_count = 0
    long_intervals = 0
    baseline_date: date | None = None
    first_test_close: date | None = None

    # Return for each close-to-close interval ends at dates[i].
    for i in range(1, len(rows)):
        end_date = dates[i]
        if not TEST_START <= end_date <= TEST_END:
            continue
        if baseline_date is None:
            baseline_date = dates[i - 1]
            first_test_close = end_date
        strategy_return, benchmark_return, position, turnover = interval_result(
            closes, signals, i, cost_rate
        )
        total_transitions += int(turnover != 0)
        long_intervals += position
        strat_factor *= 1.0 + strategy_return
        bench_factor *= 1.0 + benchmark_return
        strat_peak = max(strat_peak, strat_factor)
        bench_peak = max(bench_peak, bench_factor)
        strat_max_dd = min(strat_max_dd, strat_factor / strat_peak - 1.0)
        bench_max_dd = min(bench_max_dd, bench_factor / bench_peak - 1.0)
        test_interval_count += 1

    if not test_interval_count or baseline_date is None or first_test_close is None:
        raise ValueError("No test-period return intervals in source data")
    last_date = dates[-1]
    if last_date < TEST_END:
        raise ValueError(f"Source ends before test end: {last_date.isoformat()}")
    elapsed_days = (last_date - baseline_date).days
    if elapsed_days <= 0:
        raise ValueError("Non-positive test duration")
    annualization = 365.25 / elapsed_days

    def result(factor: float, max_dd: float) -> dict[str, float]:
        return {
            "cumulative_return_pct": (factor - 1.0) * 100.0,
            "cagr_pct": (factor**annualization - 1.0) * 100.0,
            "max_drawdown_pct": max_dd * 100.0,
            "ending_growth_of_1": factor,
        }

    return {
        "source_series": SERIES_ID,
        "source_observations": len(rows),
        "source_first_observation": dates[0].isoformat(),
        "source_last_observation": last_date.isoformat(),
        "test_return_end_dates": [first_test_close.isoformat(), last_date.isoformat()],
        "baseline_close_date": baseline_date.isoformat(),
        "close_to_close_intervals": test_interval_count,
        "annualization_calendar_days": elapsed_days,
        "strategy": result(strat_factor, strat_max_dd),
        "price_index_buy_hold_benchmark": result(bench_factor, bench_max_dd),
        "strategy_one_way_cost_bps": one_way_cost_bps,
        "strategy_cost_charged_transitions": total_transitions,
        "strategy_long_intervals": long_intervals,
        "strategy_long_interval_fraction": long_intervals / test_interval_count,
    }


def main() -> int:
    try:
        rows, retrieved_at, http_date = fetch_rows()
        metrics = calculate_metrics(rows)
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        print(f"Exploratory backtest failed closed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    output = {
        "retrieved_at_utc": retrieved_at,
        "source_http_date": http_date,
        "source_url": SOURCE_URL,
        "method_version": "exploratory-sp500-sma20-next-close-fill-cost-v1",
        "metrics": metrics,
        "raw_observations_saved": False,
    }
    print(json.dumps(output, indent=2, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
