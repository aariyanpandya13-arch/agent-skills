"""Strict, offline pagination reader; it contains no HTTP client or network code.

Only the three documented demo-equity GET resource identifiers below are
accepted. The only accepted transport is the exact built-in ``StubTransport``: an
in-memory reply queue with no network, redirect, or authorization code. A
custom adapter is rejected. This is an offline prototype boundary, not OS-level
network isolation or protection against hostile code monkeypatching Python.

Historical pages are accepted only as the exact envelope
``{"items": [{...}], "nextPagePath": string|null}``; item DTO fields remain
opaque. Only same-resource origin-form paths with a cursor and optional documented
limit parameter are supported. Unknown official pagination variants fail closed.
A complete result means only that the returned cursor chain ended cleanly; it
is not independently verified against broker-side totals or truncation.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit


class Route(str, Enum):
    DEMO_CURRENT_POSITIONS = "/api/v0/equity/account/positions"
    DEMO_ACTIVE_ORDERS = "/api/v0/equity/orders"
    DEMO_HISTORICAL_ORDERS = "/api/v0/equity/history/orders"


CURRENT_POSITIONS = Route.DEMO_CURRENT_POSITIONS
ACTIVE_ORDERS = Route.DEMO_ACTIVE_ORDERS
HISTORICAL_ORDERS = Route.DEMO_HISTORICAL_ORDERS
DEMO_ONLY = True
READ_ONLY = True
TRADE_PERMISSION = False
MAX_PAGES = 20
MAX_ITEMS_PER_PAGE = 500
MAX_TOTAL_ITEMS = 5000
MAX_PATH_LENGTH = 2048
MAX_CURSOR_LENGTH = 1024


@dataclass(frozen=True)
class StubResponse:
    """Canned status and payload; unlike arbitrary response objects, it has no I/O."""

    status_code: int
    payload: Any

    def json(self) -> Any:
        return self.payload


class StubTransportFailure(Exception):
    """A deterministic fixture for a transport error."""


class StubTransport:
    """A deterministic in-memory fixture queue; it has no network capability."""

    def __init__(self, replies: list[Any]) -> None:
        if type(replies) is not list or len(replies) > MAX_PAGES:
            raise ValueError("StubTransport requires a list of at most 20 canned replies")
        if any(type(reply) not in {StubResponse, StubTransportFailure} for reply in replies):
            raise ValueError("StubTransport accepts only StubResponse or StubTransportFailure fixtures")
        self._replies = replies.copy()
        self.calls: list[tuple[Route, str, bool]] = []

    def get_demo(self, route_id: Route, path: str, *, follow_redirects: bool) -> Any:
        self.calls.append((route_id, path, follow_redirects))
        if not self._replies:
            raise RuntimeError("stub reply queue exhausted")
        reply = self._replies.pop(0)
        if type(reply) is StubTransportFailure:
            raise RuntimeError("planned stub transport failure")
        return reply


@dataclass(frozen=True)
class ReadResult:
    items: tuple[Any, ...]
    complete: bool
    failure: str | None
    pages_read: int
    read_only: bool = READ_ONLY
    trade_permission: bool = TRADE_PERMISSION

    def require_complete(self) -> tuple[Any, ...]:
        if not self.complete:
            raise IncompleteRead(self.failure or "incomplete")
        return self.items


class IncompleteRead(RuntimeError):
    """Raised when a caller explicitly requires a fully completed read."""


def _failed(items: list[Any], pages: int, code: str) -> ReadResult:
    # Error codes are fixed, sanitized identifiers; exception text is never exposed.
    return ReadResult(tuple(items), False, code, pages)


def _valid_history_path(raw: Any) -> tuple[str, str] | None:
    """Return canonical path and decoded cursor; fail closed on URL ambiguity."""
    if type(raw) is not str or not raw or len(raw) > MAX_PATH_LENGTH:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw) or "\\" in raw or "#" in raw:
        return None
    try:
        parsed = urlsplit(raw)
    except (ValueError, UnicodeError):
        return None
    # Reject absolute URLs, scheme-relative authorities, userinfo, fragments,
    # alternate routes, traversal, and encoded/normalized path variants.
    if parsed.scheme or parsed.netloc or parsed.fragment or parsed.path != HISTORICAL_ORDERS.value:
        return None
    if not raw.startswith(HISTORICAL_ORDERS.value + "?"):
        return None
    # Accept only literal query keys from the documented pagination contract.
    # Cursor is required; limit is optional, unique, and bounded to the documented
    # request range. Reject malformed escapes before urllib's permissive decoder.
    parts = parsed.query.split("&")
    if not parsed.query or len(parts) > 2:
        return None
    raw_keys = []
    i = 0
    while i < len(parsed.query):
        if parsed.query[i] == "%":
            if i + 2 >= len(parsed.query) or any(c not in "0123456789abcdefABCDEF" for c in parsed.query[i + 1:i + 3]):
                return None
            i += 3
        else:
            i += 1
    for part in parts:
        if "=" not in part:
            return None
        raw_keys.append(part.split("=", 1)[0])
    if (
        any(key not in {"cursor", "limit"} for key in raw_keys)
        or len(set(raw_keys)) != len(raw_keys)
        or "cursor" not in raw_keys
    ):
        return None
    try:
        pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=2)
        values = dict(pairs)
        if len(pairs) != len(raw_keys) or any(
            key != raw_keys[i] for i, (key, _) in enumerate(pairs)
        ):
            return None
        cursor = values["cursor"]
        if not cursor or len(cursor) > MAX_CURSOR_LENGTH or any(ord(c) < 32 or ord(c) == 127 for c in cursor):
            return None
        limit = values.get("limit")
        if limit is not None and (not limit.isascii() or not limit.isdecimal() or not 1 <= int(limit) <= 50):
            return None
        # Canonicalize query encoding/order to catch equivalent-path loops; bound
        # the actual outgoing path too (Unicode may expand during percent encoding).
        query = ([ ("limit", str(int(limit))) ] if limit is not None else []) + [("cursor", cursor)]
        canonical = HISTORICAL_ORDERS.value + "?" + urlencode(query)
    except (ValueError, UnicodeError):
        return None
    if len(canonical) > MAX_PATH_LENGTH:
        return None
    return canonical, cursor


class SyntheticReader:
    """Read synthetic broker-shaped data through an injected fake transport."""

    def __init__(self, transport: StubTransport, *, max_pages: int = MAX_PAGES) -> None:
        if type(transport) is not StubTransport:
            raise TypeError("SyntheticReader accepts only the built-in offline StubTransport")
        if type(max_pages) is not int or not 1 <= max_pages <= MAX_PAGES:
            raise ValueError("max_pages must be between 1 and 20")
        self._transport = transport
        self._max_pages = max_pages

    def _get(self, route: Route, path: str) -> tuple[Any | None, str | None]:
        try:
            response = self._transport.get_demo(route, path, follow_redirects=False)
            status = response.status_code
            # 200 only: redirect behavior is rejected even if an adapter ignored the flag.
            if type(status) is not int or status != 200:
                return None, "http_status"
            body = response.json()
        except Exception:
            # Do not leak exception strings, which may contain URLs or secrets.
            return None, "transport_or_json_error"
        return body, None

    def read(self, route: Route) -> ReadResult:
        """Fetch positions, active orders, or the bounded historical-order chain."""
        if not isinstance(route, Route):
            return _failed([], 0, "route_not_allowed")
        if route is not HISTORICAL_ORDERS:
            body, error = self._get(route, route.value)
            if error:
                return _failed([], 0, error)
            if type(body) is not list:
                return _failed([], 0, "response_schema")
            if len(body) > MAX_TOTAL_ITEMS:
                return _failed([], 0, "item_limit")
            if any(type(item) is not dict for item in body):
                return _failed([], 0, "response_schema")
            return ReadResult(tuple(body), True, None, 1)

        items: list[Any] = []
        path = HISTORICAL_ORDERS.value
        seen_paths = {path}
        seen_cursors: set[str] = set()
        pages = 0
        while pages < self._max_pages:
            body, error = self._get(HISTORICAL_ORDERS, path)
            if error:
                return _failed(items, pages, error)
            pages += 1
            if (
                type(body) is not dict
                or any(type(key) is not str for key in body)
                or set(body) != {"items", "nextPagePath"}
            ):
                return _failed(items, pages, "response_schema")
            page_items = body["items"]
            next_raw = body["nextPagePath"]
            if type(page_items) is not list:
                return _failed(items, pages, "response_schema")
            if len(page_items) > MAX_ITEMS_PER_PAGE or len(items) + len(page_items) > MAX_TOTAL_ITEMS:
                return _failed(items, pages, "item_limit")
            if any(type(item) is not dict for item in page_items):
                return _failed(items, pages, "response_schema")
            items.extend(page_items)
            if next_raw is None:
                return ReadResult(tuple(items), True, None, pages)
            next_value = _valid_history_path(next_raw)
            if next_value is None:
                return _failed(items, pages, "unsafe_next_page_path")
            next_path, cursor = next_value
            if not page_items:
                return _failed(items, pages, "empty_nonterminal_page")
            if next_path in seen_paths or cursor in seen_cursors:
                return _failed(items, pages, "pagination_loop")
            if pages >= self._max_pages:
                return _failed(items, pages, "page_limit")
            seen_paths.add(next_path)
            seen_cursors.add(cursor)
            path = next_path
        return _failed(items, pages, "page_limit")
