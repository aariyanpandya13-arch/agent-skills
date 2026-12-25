"""Explicit, read-only Trading 212 demo HTTPS transport; no I/O at import/init."""
from __future__ import annotations

import base64
import http.client
import json
from decimal import Decimal, InvalidOperation
import ssl
import threading
import time
from typing import Any


_HOST = "demo.trading212.com"
_PATHS = {
    "account_summary": ("/api/v0/equity/account/summary", 5.0, dict),
    "positions": ("/api/v0/equity/positions", 1.0, list),
    "open_orders": ("/api/v0/equity/orders", 5.0, list),
}
_TIMEOUT_MAX = 10.0
_MAX_RESPONSE_BYTES = 1_048_576
_MAX_CREDENTIAL_CHARS = 512
_MAX_JSON_NUMBER_CHARS = 128
_MAX_JSON_SIGNIFICANT_DIGITS = 38
_MAX_JSON_EXPONENT = 308

# Conservatively throttle every reader in this process together. No account or
# credential identifiers are retained; this state is memory-only.
_RATE_LIMIT_LOCK = threading.Lock()
_LAST_STARTED_BY_ENDPOINT: dict[str, float] = {}


class DemoHTTPSReadError(RuntimeError):
    """Sanitized failure code. Never includes a URL, response, or credential."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)

    def __repr__(self) -> str:
        return f"DemoHTTPSReadError({self.code!r})"


def _credential_ok(value: object, *, key: bool) -> bool:
    return (
        type(value) is str
        and 0 < len(value) <= _MAX_CREDENTIAL_CHARS
        and all(0x21 <= ord(ch) <= 0x7E for ch in value)
        and not (key and ":" in value)
    )


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_value: str) -> None:
    raise ValueError("non-finite JSON number")


def _bounded_integer(value: str) -> int:
    # Integer tokens remain exact Python ints for IDs and counters. Bound their
    # lexical size before conversion; no float round-trip is involved.
    if len(value) > _MAX_JSON_NUMBER_CHARS or len(value.lstrip("-")) > _MAX_JSON_SIGNIFICANT_DIGITS:
        raise ValueError("JSON integer outside bounded size")
    return int(value)


def _finite_decimal(value: str) -> Decimal:
    # Fraction/exponent forms remain exact; cap token, coefficient, and exponent
    # so hostile numeric literals cannot create unbounded numeric objects.
    if len(value) > _MAX_JSON_NUMBER_CHARS:
        raise ValueError("JSON number token outside bounded size")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValueError("invalid JSON number") from None
    if not number.is_finite():
        raise ValueError("non-finite JSON number")
    parts = number.as_tuple()
    if (len(parts.digits) > _MAX_JSON_SIGNIFICANT_DIGITS or
            abs(parts.exponent) > _MAX_JSON_EXPONENT):
        raise ValueError("JSON number outside bounded size")
    return number


class DemoHTTPSReader:
    """An opt-in reader for three fixed GET routes on Trading 212's demo host.

    Constructing this object performs no network I/O. A call to one of the
    three read methods is the only way it opens HTTPS. There are no URL, host,
    proxy, redirect, or HTTP-method overrides.
    """

    __slots__ = ("_authorization", "_timeout")

    def __init__(self, api_key: str, api_secret: str, *, timeout: float = 5.0) -> None:
        if not _credential_ok(api_key, key=True) or not _credential_ok(api_secret, key=False):
            raise DemoHTTPSReadError("invalid_credentials")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not 0.1 <= timeout <= _TIMEOUT_MAX
        ):
            raise DemoHTTPSReadError("invalid_timeout")
        try:
            token = base64.b64encode(f"{api_key}:{api_secret}".encode("ascii")).decode("ascii")
        except (UnicodeError, ValueError):
            raise DemoHTTPSReadError("invalid_credentials") from None
        self._authorization = "Basic " + token
        self._timeout = float(timeout)

    def __repr__(self) -> str:
        return "DemoHTTPSReader(host='demo.trading212.com', read_only=True)"

    def get_account_summary(self) -> dict[str, Any]:
        return self._get("account_summary")

    def get_positions(self) -> list[Any]:
        return self._get("positions")

    def get_open_orders(self) -> list[Any]:
        return self._get("open_orders")

    def _get(self, endpoint: str) -> Any:
        # Resolve only literal names in the fixed route table; no caller path input.
        if endpoint not in _PATHS:
            raise DemoHTTPSReadError("route_not_allowed")
        path, interval, expected = _PATHS[endpoint]
        with _RATE_LIMIT_LOCK:
            # Shared process-wide endpoint state avoids instance multiplication.
            # Read the clock under the lock so reservations remain ordered.
            now = time.monotonic()
            previous = _LAST_STARTED_BY_ENDPOINT.get(endpoint)
            if previous is not None and now - previous < interval:
                raise DemoHTTPSReadError("rate_limited")
            # Reserve before I/O so failures count too; retain no account identity.
            _LAST_STARTED_BY_ENDPOINT[endpoint] = now

        connection: http.client.HTTPSConnection | None = None
        try:
            # Default SSLContext retains platform CA validation and hostname checks.
            connection = http.client.HTTPSConnection(
                _HOST, timeout=self._timeout, context=ssl.create_default_context()
            )
            connection.request(
                "GET", path,
                headers={"Authorization": self._authorization,
                         "Accept": "application/json"},
            )
            response = connection.getresponse()
            if type(response.status) is not int or response.status != 200:
                raise DemoHTTPSReadError("http_status")
            headers = response.getheaders()
            content_types = [value for name, value in headers if name.lower() == "content-type"]
            if len(content_types) != 1 or not isinstance(content_types[0], str):
                raise DemoHTTPSReadError("content_type")
            media_type = content_types[0].split(";", 1)[0].strip().lower()
            if media_type != "application/json":
                raise DemoHTTPSReadError("content_type")
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
            if not isinstance(raw, bytes) or len(raw) > _MAX_RESPONSE_BYTES:
                raise DemoHTTPSReadError("response_too_large")
            try:
                text = raw.decode("utf-8", errors="strict")
                payload = json.loads(
                    text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant,
                    parse_int=_bounded_integer, parse_float=_finite_decimal,
                )
            except (UnicodeError, ValueError, TypeError, RecursionError, InvalidOperation):
                raise DemoHTTPSReadError("invalid_json") from None
            if type(payload) is not expected:
                raise DemoHTTPSReadError("response_schema")
            return payload
        except DemoHTTPSReadError:
            raise
        except Exception:
            # Drop the original exception: libraries may include sensitive details.
            raise DemoHTTPSReadError("transport_error") from None
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
