"""Fail-closed Trading 212 target-quantity bot.

The bot is restricted to DEMO reads and dry-run mode. Order submission is
disabled until atomic protective-stop guarantees can be established.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_DOWN
from typing import Any

import requests
from requests.auth import HTTPBasicAuth

from safety_state import SafetyState

DEMO_BASE_URL = "https://demo.trading212.com/api/v0"
TICKER = "AAPL_US_EQ"
TARGET_QTY = Decimal("1.0")
QUANTITY_PRECISION = Decimal("0.0001")
REQUEST_TIMEOUT_SECONDS = 10
ACTIVE_STATUSES = {
    "LOCAL",
    "UNCONFIRMED",
    "CONFIRMED",
    "NEW",
    "CANCELLING",
    "PARTIALLY_FILLED",
    "REPLACING",
}
KNOWN_STATUSES = ACTIVE_STATUSES | {"CANCELLED", "FILLED", "REJECTED", "REPLACED"}


class UnsafeResponseError(ValueError):
    """Raised when an API response cannot safely be interpreted."""


@dataclass(frozen=True)
class Settings:
    api_key: str = field(repr=False)
    api_secret: str = field(repr=False)
    environment: str
    dry_run: bool

    @property
    def base_url(self) -> str:
        return DEMO_BASE_URL


def load_settings(environ: dict[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    environment = env.get("T212_ENV", "demo").strip().lower()
    if environment != "demo":
        raise ValueError("This bot is demo-only; T212_ENV must be 'demo'.")
    dry_value = env.get("T212_DRY_RUN", "true").strip().lower()
    if dry_value not in {"true", "false"}:
        raise ValueError("T212_DRY_RUN must be 'true' or 'false'.")
    key, secret = env.get("T212_API_KEY", "").strip(), env.get("T212_API_SECRET", "").strip()
    if not key or not secret:
        raise ValueError("T212_API_KEY and T212_API_SECRET are required.")
    return Settings(key, secret, environment, dry_value == "true")


def _json_list(response: Any, label: str) -> list[Any]:
    """Require a successful HTTP response and a JSON list before proceeding."""
    response.raise_for_status()
    try:
        payload = response.json()
    except (ValueError, requests.exceptions.JSONDecodeError) as exc:
        raise UnsafeResponseError(f"{label} response was not valid JSON.") from exc
    if not isinstance(payload, list):
        raise UnsafeResponseError(f"{label} response must be a JSON list.")
    return payload


def _decimal_quantity(value: Any, description: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise UnsafeResponseError(f"{description} must be a numeric quantity.")
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise UnsafeResponseError(f"{description} is not a valid quantity.") from exc
    if not quantity.is_finite():
        raise UnsafeResponseError(f"{description} must be finite.")
    return quantity


def current_quantity(positions: list[Any], ticker: str) -> Decimal:
    """Parse the documented nested position schema; reject the whole list on defects."""
    total = Decimal("0")
    for index, item in enumerate(positions):
        if not isinstance(item, dict):
            raise UnsafeResponseError(f"Position {index} must be an object.")
        instrument = item.get("instrument")
        if not isinstance(instrument, dict):
            raise UnsafeResponseError(f"Position {index} must include an instrument object.")
        position_ticker = instrument.get("ticker")
        if not isinstance(position_ticker, str) or not position_ticker.strip():
            raise UnsafeResponseError(f"Position {index} has no valid instrument.ticker.")
        if "quantity" not in item:
            raise UnsafeResponseError(f"Position {index} has no quantity.")
        quantity = _decimal_quantity(item["quantity"], f"Position {index} quantity")
        if quantity < 0:
            raise UnsafeResponseError(f"Position {index} quantity cannot be negative.")
        if position_ticker == ticker:
            total += quantity
    return total


def has_active_order(orders: list[Any], ticker: str) -> bool:
    """Conservatively detect a same-ticker active order, regardless of side."""
    found_active = False
    for index, order in enumerate(orders):
        if not isinstance(order, dict):
            raise UnsafeResponseError(f"Order {index} must be an object.")
        order_ticker = order.get("ticker")
        status = order.get("status")
        side = order.get("side")
        if not isinstance(order_ticker, str) or not order_ticker.strip():
            raise UnsafeResponseError(f"Order {index} has no valid ticker.")
        if not isinstance(status, str) or status not in KNOWN_STATUSES:
            raise UnsafeResponseError(f"Order {index} has an unknown or missing status.")
        if side not in {"BUY", "SELL"}:
            raise UnsafeResponseError(f"Order {index} has an unknown or missing side.")
        if order_ticker == ticker and status in ACTIVE_STATUSES:
            found_active = True
    return found_active


def _get_list(session: Any, url: str, auth: HTTPBasicAuth, label: str) -> list[Any]:
    response = session.get(url, auth=auth, timeout=REQUEST_TIMEOUT_SECONDS)
    return _json_list(response, label)


def run(environ: dict[str, str] | None = None, session: Any = requests) -> int:
    """Read demo state and dry-run only; broker order submission is disabled."""
    try:
        settings = load_settings(environ)
        env = os.environ if environ is None else environ
        safety = SafetyState(env.get("T212_STATE_DIR"))
        state = safety.load()
        if state["halted"]:
            print(f"SAFE STOP: manual halt is latched: {state['reason']}. Reconcile manually; no automatic retry.", file=sys.stderr)
            return 1
        auth = HTTPBasicAuth(settings.api_key, settings.api_secret)
        positions = _get_list(session, f"{settings.base_url}/equity/positions", auth, "Positions")
        quantity = current_quantity(positions, TICKER)
        print(f"Current {TICKER} holdings: {quantity} shares")
        if quantity >= TARGET_QTY:
            print("Target already met. No order placed.")
            return 0

        # Always inspect active orders before considering an order. Failures here abort safely.
        orders = _get_list(session, f"{settings.base_url}/equity/orders", auth, "Orders")
        if has_active_order(orders, TICKER):
            print(f"An active order for {TICKER} already exists. No order placed.")
            return 0

        difference = TARGET_QTY - quantity
        amount = difference.quantize(QUANTITY_PRECISION, rounding=ROUND_DOWN)
        if amount <= 0:
            print("Remaining quantity is below supported precision. No order placed.")
            return 0
        payload = {"ticker": TICKER, "quantity": float(amount)}
        if settings.dry_run:
            print(f"DRY RUN ({settings.environment}): would submit market buy {payload}.")
            return 0
        safety.record_intent(
            TICKER, str(amount), "blocked_before_submission",
            "Order submission is disabled until an atomic protective stop is guaranteed.",
        )
        print("SAFE STOP: non-dry-run orders are disabled; no broker POST was sent. "
              "Manual halt latched; reconcile before any future change.", file=sys.stderr)
        return 2
    except (ValueError, OSError, requests.exceptions.RequestException) as exc:
        print(f"SAFE STOP: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
