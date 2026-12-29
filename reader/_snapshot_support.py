"""Bounded, read-only DEMO snapshot coordinator; no transport implementation."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import math
import threading
from types import MappingProxyType
from typing import Any, Callable, Mapping

from broker_mapping import MappingContext, MappingError, map_account_summary, map_open_positions

MAX_NODES = 20_000
MAX_STRING = 2_048
MAX_ROWS = 500
GBP = "GBP"
INTERVAL = {"summary": timedelta(seconds=5), "positions": timedelta(seconds=1),
            "orders": timedelta(seconds=5)}
MAX_CAPTURE_SPAN = timedelta(seconds=12)
MAX_STALE_AGE = timedelta(seconds=15)
ORDER_REQUIRED = {"id", "createdAt", "ticker", "currency", "side", "type", "status",
                  "strategy", "timeInForce", "initiatedFrom", "quantity", "filledQuantity",
                  "filledValue", "value", "extendedHours", "instrument"}
ORDER_OPTIONAL = {"limitPrice", "stopPrice"}
ORIGINS = {"API", "IOS", "ANDROID", "WEB", "SYSTEM", "AUTOINVEST", "INSTRUMENT_AUTOINVEST"}
CURRENCIES = {"GBP", "EUR", "USD"}


class SnapshotError(ValueError):
    """Sanitized stable error code; never includes a transport or payload message."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Snapshot:
    account: Any
    positions: Any
    open_orders: tuple[Mapping[str, Any], ...]
    captured_at: tuple[datetime, ...]
    changed_during_capture: bool
    status: str = "UNVERIFIED"
    schema_verified: bool = False
    freshness_verified: bool = False
    demo_identity_verified: bool = False
    history_complete: bool = False
    orders_authorized: bool = False


@dataclass(frozen=True)
class Progress:
    status: str
    wait_until: datetime | None = None
    snapshot: Snapshot | None = None


def _copy(value: Any, budget: list[int], depth: int = 0) -> Any:
    """Accept only bounded JSON-like builtins; rebuild to detach caller-owned objects."""
    budget[0] += 1
    if budget[0] > MAX_NODES or depth > 12:
        raise SnapshotError("input_too_large")
    if value is None or type(value) is bool:
        return value
    if type(value) is str:
        if len(value) > MAX_STRING or any(0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise SnapshotError("invalid_text")
        return value
    if type(value) is int:
        if abs(value) > 10**18:
            raise SnapshotError("invalid_number")
        return value
    if type(value) is float:
        if not math.isfinite(value) or abs(value) > 10**18:
            raise SnapshotError("invalid_number")
        # DemoHTTPSReader uses stdlib json.loads, which decodes JSON decimals as float.
        # Preserve its shortest round-trippable decimal spelling for bounded validation.
        value = Decimal(str(value))
    if type(value) is Decimal:
        parts = value.as_tuple()
        if (not value.is_finite() or len(parts.digits) > 38 or not -18 <= parts.exponent <= 18
                or abs(value) > Decimal("1e18")):
            raise SnapshotError("invalid_number")
        return value
    if type(value) is list:
        if len(value) > MAX_ROWS:
            raise SnapshotError("input_too_large")
        return [_copy(x, budget, depth + 1) for x in value]
    if type(value) is dict:
        bad_key = any(type(k) is not str or len(k) > MAX_STRING or
                      any(0xD800 <= ord(c) <= 0xDFFF for c in k) for k in value)
        if len(value) > 64 or bad_key:
            raise SnapshotError("invalid_object")
        return {k: _copy(v, budget, depth + 1) for k, v in value.items()}
    raise SnapshotError("invalid_value_type")


def _utc(value: Any) -> bool:
    if type(value) is not datetime or value.tzinfo is None:
        return False
    try:
        return value.utcoffset() == timedelta(0)
    except Exception:
        return False


def _date(value: Any) -> bool:
    if type(value) is not str or not value or "T" not in value:
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.tzinfo is not None and parsed.utcoffset() is not None
    except (ValueError, OverflowError):
        return False


def _num(value: Any, *, positive: bool = False) -> bool:
    if type(value) is int:
        number = Decimal(value)
    elif type(value) is Decimal and value.is_finite():
        number = value
    else:
        return False
    return (number > 0 if positive else number >= 0) and abs(number) <= Decimal("1e18")


def _orders(raw: Any) -> tuple[Mapping[str, Any], ...]:
    if type(raw) is not list or len(raw) > MAX_ROWS:
        raise SnapshotError("invalid_orders")
    ids: set[int] = set()
    for row in raw:
        if type(row) is not dict or not ORDER_REQUIRED <= row.keys() or row.keys() - ORDER_REQUIRED - ORDER_OPTIONAL:
            raise SnapshotError("invalid_order_shape")
        if type(row["id"]) is not int or not 0 < row["id"] <= 2**63 - 1 or row["id"] in ids:
            raise SnapshotError("invalid_order_id")
        ids.add(row["id"])
        if not _date(row["createdAt"]):
            raise SnapshotError("invalid_order_date")
        text_fields = ("ticker", "currency", "side", "type", "status", "strategy",
                       "timeInForce", "initiatedFrom")
        if any(type(row[field]) is not str or not row[field] or row[field].strip() != row[field]
               for field in text_fields):
            raise SnapshotError("invalid_order_text")
        if row["currency"] not in CURRENCIES:
            raise SnapshotError("invalid_order_currency")
        if row["side"] not in {"BUY", "SELL"} or row["type"] not in {"MARKET", "LIMIT", "STOP", "STOP_LIMIT"}:
            raise SnapshotError("unexpected_order_kind")
        if row["status"] not in {"NEW", "PARTIALLY_FILLED"}:
            raise SnapshotError("unexpected_order_status")
        if row["initiatedFrom"] not in ORIGINS or type(row["extendedHours"]) is not bool:
            raise SnapshotError("invalid_order_metadata")
        if not _num(row["quantity"], positive=True) or not _num(row["filledQuantity"]):
            raise SnapshotError("invalid_order_quantity")
        if Decimal(row["filledQuantity"]) > Decimal(row["quantity"]):
            raise SnapshotError("invalid_order_quantity")
        for field in ("filledValue", "value"):
            if not _num(row[field]):
                raise SnapshotError("invalid_order_value")
        for field in ORDER_OPTIONAL:
            if field in row and row[field] is not None and not _num(row[field], positive=True):
                raise SnapshotError("invalid_order_price")
        inst = row["instrument"]
        if (type(inst) is not dict or set(inst) != {"currency", "isin", "name", "ticker"} or
                any(type(inst[k]) is not str or not inst[k] or inst[k].strip() != inst[k]
                    for k in ("currency", "isin", "name", "ticker"))):
            raise SnapshotError("invalid_order_instrument")
        if (inst["currency"] not in CURRENCIES or inst["currency"] != row["currency"] or
                inst["ticker"] != row["ticker"]):
            raise SnapshotError("inconsistent_order_instrument")
    # The tuple alone is insufficient: freeze each row and nested instrument too.
    return tuple(MappingProxyType({**row, "instrument": MappingProxyType(dict(row["instrument"]))})
                 for row in raw)


def snapshot_orders_are_well_formed(value: Any) -> bool:
    """Check a collector-shaped immutable order tuple without trusting its source.

    A caller can construct ``Snapshot`` directly, so downstream descriptive
    reports must not treat arbitrary tuple contents as validated merely because
    the outer container is immutable. This validates only the local schema; it
    does not establish provenance, completeness, or broker truth.
    """
    if type(value) is not tuple or len(value) > MAX_ROWS:
        return False
    try:
        raw: list[dict[str, Any]] = []
        for row in value:
            if type(row) is not MappingProxyType:
                return False
            instrument = row.get("instrument")
            if type(instrument) is not MappingProxyType:
                return False
            raw.append({**row, "instrument": dict(instrument)})
        _orders(raw)
    except Exception:
        return False
    return True


_METHODS = {
    "summary": ("get_account_summary", "get_summary"),
    "positions": ("get_positions",),
    "orders": ("get_open_orders", "get_orders"),
}


class DemoSnapshotCollector:
    def __init__(self, transport: Any, *, expected_account_id: int,
                 clock: Callable[[], datetime] | None = None):
        if (type(expected_account_id) is not int or not 0 < expected_account_id <= 2**63 - 1):
            raise SnapshotError("invalid_expected_account")
        try:
            methods = {endpoint: next((getattr(transport, name) for name in candidates
                                       if callable(getattr(transport, name, None))), None)
                       for endpoint, candidates in _METHODS.items()}
        except Exception:
            methods = {}
        if set(methods) != set(_METHODS) or any(method is None for method in methods.values()):
            raise SnapshotError("invalid_transport")
        self._read_methods = methods
        self._account_id = expected_account_id
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._first: dict[str, Any] = {}
        self._first_at: dict[str, datetime] = {}
        self._second: dict[str, Any] = {}
        self._second_at: dict[str, datetime] = {}
        self._done: Snapshot | None = None
        self._failed = False
        self._capture_started: datetime | None = None
        self._lock = threading.RLock()

    def _now(self) -> datetime:
        try:
            stamp = self._clock()
        except Exception:
            raise SnapshotError("invalid_capture_clock") from None
        if not _utc(stamp):
            raise SnapshotError("invalid_capture_clock")
        return stamp

    def _check_bounds(self, now: datetime) -> None:
        if self._capture_started is None:
            return
        age = now - self._capture_started
        if age < timedelta(0):
            raise SnapshotError("capture_clock_reversed")
        if age > MAX_STALE_AGE:
            raise SnapshotError("stale_capture")
        if age > MAX_CAPTURE_SPAN:
            raise SnapshotError("capture_span_exceeded")

    def _clear_raw(self) -> None:
        self._first.clear()
        self._first_at.clear()
        self._second.clear()
        self._second_at.clear()
        self._capture_started = None

    def _invalidate(self) -> None:
        self._clear_raw()
        self._failed = True

    def _read(self, name: str) -> None:
        self._check_bounds(self._now())
        try:
            raw = self._read_methods[name]()
        except Exception:
            raise SnapshotError("transport_failure") from None
        stamp = self._now()
        self._check_bounds(stamp)
        data = _copy(raw, [0])
        self._check_bounds(self._now())
        target, timestamps = ((self._first, self._first_at) if name not in self._first
                              else (self._second, self._second_at))
        target[name] = data
        timestamps[name] = stamp

    def collect(self) -> Progress:
        with self._lock:
            if self._done is not None:
                return Progress("UNVERIFIED", snapshot=self._done)
            if self._failed:
                raise SnapshotError("collector_invalidated")
            try:
                return self._collect()
            except SnapshotError as exc:
                self._invalidate()
                raise SnapshotError(exc.code) from None
            except Exception:
                self._invalidate()
                raise SnapshotError("invalid_snapshot") from None

    def _collect(self) -> Progress:
        names = ("summary", "positions", "orders")
        if not self._first:
            self._capture_started = self._now()
            for name in names:
                self._read(name)
        now = self._now()
        self._check_bounds(now)
        for name in names:
            if name in self._second:
                continue
            if now < self._first_at[name] + INTERVAL[name]:
                continue
            self._read(name)
        now = self._now()
        self._check_bounds(now)
        if len(self._second) != len(names):
            due_times = [self._first_at[n] + INTERVAL[n] for n in names if n not in self._second]
            return Progress("WAITING", wait_until=min(due_times))
        ctx = MappingContext("demo", self._account_id, True)
        try:
            accounts = [map_account_summary(self._first["summary"], ctx),
                        map_account_summary(self._second["summary"], ctx)]
            if any(a.currency != GBP for a in accounts):
                raise SnapshotError("non_gbp_account")
            pos = [map_open_positions(self._first["positions"], ctx, GBP),
                   map_open_positions(self._second["positions"], ctx, GBP)]
            orders = (_orders(self._first["orders"]), _orders(self._second["orders"]))
        except MappingError:
            raise SnapshotError("invalid_account_or_positions") from None
        changed = any(self._first[n] != self._second[n] for n in names)
        times = tuple(self._first_at[n] for n in names) + tuple(self._second_at[n] for n in names)
        self._done = Snapshot(accounts[1], pos[1], orders[1], times, changed)
        self._clear_raw()
        return Progress("UNVERIFIED", snapshot=self._done)
