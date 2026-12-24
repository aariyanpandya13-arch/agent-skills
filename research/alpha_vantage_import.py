"""Strict offline converter for caller-supplied Alpha Vantage daily JSON bytes.

This module does not fetch data or verify provider, symbol, currency, or price
unit provenance. The caller must independently verify those facts.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import json
import math
import re
from typing import Any

from .models import MAX_STALE_GAP_DAYS, ResearchError

MAX_INPUT_BYTES = 1 * 1024 * 1024
MAX_JSON_DEPTH = 32
MAX_BARS = 20_000
MAX_FIELD_CHARS = 80
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._^=-]{0,31}$")
_DECIMAL_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_OHLC_FIELDS = ("1. open", "2. high", "3. low", "4. close")
_PROVIDER_ERROR_FIELDS = {"Error Message", "Note", "Information"}


def _fail(message: str) -> None:
    raise ResearchError(f"Alpha Vantage import: {message}")


def _check_nesting(text: str) -> None:
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                _fail(f"JSON nesting exceeds {MAX_JSON_DEPTH} levels")
        elif char in "]}":
            depth -= 1
            if depth < 0:
                _fail("malformed JSON structure")


def _object_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    _fail(f"non-finite JSON number {value!r} is not permitted")


def _json_value(raw: bytes) -> Any:
    if not isinstance(raw, bytes):
        _fail("raw input must be bytes")
    if len(raw) > MAX_INPUT_BYTES:
        _fail(f"input exceeds {MAX_INPUT_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _fail("input must be UTF-8 JSON")
    _check_nesting(text)
    try:
        return json.loads(text, object_pairs_hook=_object_no_duplicates,
                          parse_constant=_reject_constant)
    except ResearchError:
        raise
    except (json.JSONDecodeError, RecursionError, ValueError) as exc:
        _fail(f"invalid JSON ({exc.__class__.__name__})")


def _decimal_price(value: Any, label: str) -> Decimal:
    # Alpha Vantage publishes OHLC as decimal strings. Requiring strings avoids
    # accepting booleans or silently inheriting binary-float rounding.
    if not isinstance(value, str) or len(value) > MAX_FIELD_CHARS or not _DECIMAL_RE.fullmatch(value):
        _fail(f"{label} must be a finite decimal string")
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError):
        _fail(f"{label} must be a finite decimal string")
    if not parsed.is_finite() or parsed <= 0:
        _fail(f"{label} must be finite and positive")
    return parsed


def _to_float(value: Decimal, label: str) -> float:
    try:
        result = float(value)
    except (OverflowError, ValueError):
        _fail(f"{label} is outside the supported finite numeric range")
    if not math.isfinite(result) or result <= 0:
        _fail(f"{label} is outside the supported finite positive numeric range")
    return result


def _parse_day(value: Any, label: str, today: date) -> date:
    if not isinstance(value, str):
        _fail(f"{label} must be an ISO YYYY-MM-DD date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        _fail(f"{label} must be an ISO YYYY-MM-DD date")
    if parsed.isoformat() != value:
        _fail(f"{label} must use canonical YYYY-MM-DD format")
    if parsed > today:
        _fail(f"{label} is in the future")
    return parsed


def convert_alpha_vantage_daily(raw_json: bytes, *, expected_symbol: str,
                                quoted_price_unit: str) -> list[dict[str, object]]:
    """Convert caller-supplied TIME_SERIES_DAILY JSON into ordered OHLC bars.

    ``expected_symbol`` and ``quoted_price_unit`` are mandatory caller inputs;
    the symbol must exactly match the response's ``2. Symbol`` metadata field.
    ``quoted_price_unit`` must be exactly ``"GBP"`` or ``"GBX"``. GBX prices
    are converted to GBP by exact decimal scale adjustment before conversion
    to the float representation used by ``research.data_contract``.

    Bars are sorted oldest-first and must be at most seven calendar days apart,
    matching the research input contract's default stale-gap limit.
    """
    # Require plain strings at this trust boundary. Subclasses and arbitrary
    # objects may override equality and otherwise impersonate an allowed unit
    # or symbol without actually carrying that value.
    if type(expected_symbol) is not str or not _SYMBOL_RE.fullmatch(expected_symbol):
        _fail("expected_symbol must be a non-empty supported symbol string")
    if type(quoted_price_unit) is not str or quoted_price_unit not in ("GBP", "GBX"):
        _fail("quoted_price_unit must be explicitly GBP or GBX")

    document = _json_value(raw_json)
    if not isinstance(document, dict):
        _fail("top-level JSON value must be an object")
    if _PROVIDER_ERROR_FIELDS.intersection(document):
        _fail("provider error, rate-limit, or information response is not daily price data")
    metadata = document.get("Meta Data")
    series = document.get("Time Series (Daily)")
    if not isinstance(metadata, dict) or not isinstance(series, dict):
        _fail("expected Meta Data and Time Series (Daily) objects")
    if "2. Symbol" not in metadata or not isinstance(metadata["2. Symbol"], str):
        _fail("response is missing a usable 2. Symbol metadata field")
    if metadata["2. Symbol"] != expected_symbol:
        _fail("response symbol does not exactly match expected_symbol")
    if not series:
        _fail("daily time series must not be empty")
    if len(series) > MAX_BARS:
        _fail(f"daily time series exceeds {MAX_BARS} bars")

    today = date.today()
    parsed_rows: list[tuple[date, dict[str, object]]] = []
    seen_days: set[date] = set()
    for raw_day, raw_values in series.items():
        day = _parse_day(raw_day, "bar date", today)
        if day in seen_days:
            _fail(f"duplicate daily bar date {raw_day!r}")
        seen_days.add(day)
        if not isinstance(raw_values, dict):
            _fail(f"bar {raw_day} must be an object")
        keys = set(raw_values)
        if keys not in (set(_OHLC_FIELDS), set(_OHLC_FIELDS) | {"5. volume"}):
            _fail(f"bar {raw_day} must contain exactly OHLC fields and optional volume")
        prices = {field: _decimal_price(raw_values[field], f"bar {raw_day} {field}")
                  for field in _OHLC_FIELDS}
        if "5. volume" in raw_values:
            volume = raw_values["5. volume"]
            if (not isinstance(volume, str) or len(volume) > MAX_FIELD_CHARS
                    or not re.fullmatch(r"[0-9]+", volume)):
                _fail(f"bar {raw_day} volume must be a non-negative integer string")

        if (prices["3. low"] > min(prices["1. open"], prices["4. close"])
                or prices["2. high"] < max(prices["1. open"], prices["4. close"])
                or prices["3. low"] > prices["2. high"]):
            _fail(f"bar {raw_day} has inconsistent OHLC values")

        converted: dict[str, object] = {"date": raw_day}
        for source_field, output_field in zip(_OHLC_FIELDS, ("open", "high", "low", "close")):
            exact = prices[source_field]
            if quoted_price_unit == "GBX":
                # Adjust Decimal's exponent directly: unlike arithmetic under
                # the ambient decimal context, this is exact for any precision.
                sign, digits, exponent = exact.as_tuple()
                exact = Decimal((sign, digits, exponent - 2))
            converted[output_field] = _to_float(exact, f"bar {raw_day} {source_field}")
        parsed_rows.append((day, converted))

    parsed_rows.sort(key=lambda item: item[0])
    if len(parsed_rows) < 2:
        _fail("at least two daily bars are required by the research data contract")
    for (previous, _), (current, _) in zip(parsed_rows, parsed_rows[1:]):
        gap_days = (current - previous).days
        if gap_days > MAX_STALE_GAP_DAYS:
            _fail(f"daily bars contain a stale/missing-data gap of {gap_days} days")
    return [bar for _, bar in parsed_rows]
