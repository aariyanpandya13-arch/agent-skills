"""Fail-closed Trading 212 draft with all broker I/O and execution disabled."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from operator_latch import OperatorLatch
from safety_state import SafetyState

TICKER = "AAPL_US_EQ"
TARGET_QTY = Decimal("1.0")
ACTIVE_STATUSES = {
    "LOCAL",
    "UNCONFIRMED",
    "CONFIRMED",
    "NEW",
    "CANCELLING",
    "PARTIALLY_FILLED",
    "REPLACING",
    "PENDING",
}
KNOWN_STATUSES = ACTIVE_STATUSES | {"CANCELLED", "FILLED", "REJECTED", "REPLACED"}


class UnsafeResponseError(ValueError):
    """Raised when an API response cannot safely be interpreted."""


@dataclass(frozen=True)
class Settings:
    environment: str
    dry_run: bool


def load_settings(environ: dict[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    environment = env.get("T212_ENV", "demo").strip().lower()
    if environment != "demo":
        raise ValueError("This bot is demo-only; T212_ENV must be 'demo'.")
    dry_value = env.get("T212_DRY_RUN", "true").strip().lower()
    if dry_value not in {"true", "false"}:
        raise ValueError("T212_DRY_RUN must be 'true' or 'false'.")
    return Settings(environment, dry_value == "true")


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


def _position_summary(positions: list[Any], ticker: str) -> tuple[Decimal, bool]:
    """Validate every returned equity position and summarize ticker plus any holding."""
    target_quantity = Decimal("0")
    has_holding = False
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
        has_holding = has_holding or quantity > 0
        if position_ticker == ticker:
            target_quantity += quantity
    return target_quantity, has_holding


def current_quantity(positions: list[Any], ticker: str) -> Decimal:
    """Return target ticker quantity after validating all returned equity positions."""
    return _position_summary(positions, ticker)[0]


def has_any_holding(positions: list[Any]) -> bool:
    """Detect a nonzero holding anywhere in the returned equity positions list."""
    return _position_summary(positions, "")[1]


def has_active_order(orders: list[Any]) -> bool:
    """Detect any open/pending order in the returned equity orders list."""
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
        if not isinstance(side, str) or side not in {"BUY", "SELL"}:
            raise UnsafeResponseError(f"Order {index} has an unknown or missing side.")
        if status in ACTIVE_STATUSES:
            found_active = True
    return found_active


def run(environ: dict[str, str] | None = None, session: Any = None) -> int:
    """Validate local configuration only; all broker access and execution are disabled."""
    try:
        settings = load_settings(environ)
        env = os.environ if environ is None else environ
        safety = SafetyState(env.get("T212_STATE_DIR"))
        state = safety.load()
        if state["halted"]:
            print(f"SAFE STOP: manual halt is latched: {state['reason']}. Reconcile manually; no automatic retry.", file=sys.stderr)
            return 1
        # The local operator latch is only an additional veto. A missing latch
        # never grants permission; execution remains disabled below for all inputs.
        if OperatorLatch(safety.directory).must_stop():
            print("SAFE STOP: operator stop veto is latched or its state is unavailable/unsafe; "
                  "no broker call or order submission was made.", file=sys.stderr)
            return 1
        if settings.dry_run:
            print("SAFE OFFLINE STOP: no broker calls were made; broker holdings and orders "
                  "were not reconciled. No order was prepared or submitted; execution is "
                  "disabled for every input.")
            return 0
        safety.record_intent(
            TICKER, "0", "blocked_before_submission",
            "All broker access and order execution are disabled in this draft.",
        )
        print("SAFE STOP: broker access and order execution are disabled; no broker call or "
              "order submission was made. Manual halt latched.", file=sys.stderr)
        return 2
    except (ValueError, OSError) as exc:
        print(f"SAFE STOP: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
