"""Offline mapping of synthetic Trading 212 dicts; fail-closed.

No I/O, authentication, transport, broker access, or trading permission.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import re
from typing import Any

# Deliberate support subset, not an exhaustive or dynamically verified ISO registry.
SUPPORTED_CURRENCIES = frozenset({"GBP", "EUR", "USD"})
_MAX_AMOUNT = Decimal("1e18")
_MAX_INT = 2**63 - 1
_TICKER = re.compile(r"[A-Z0-9]{1,15}_[A-Z0-9]{2,10}_[A-Z0-9]{2,10}\Z")
_ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]\Z")


class MappingError(ValueError):
    """Input is incomplete, ambiguous, undocumented, or outside the safe subset."""


@dataclass(frozen=True)
class MappingContext:
    environment: str
    asserted_account_id: int
    account_identity_asserted: bool


@dataclass(frozen=True)
class AccountSummary:
    account_id: int
    currency: str
    cash_available_to_trade: Decimal
    cash_in_pies: Decimal
    cash_reserved_for_orders: Decimal
    investments_current_value: Decimal
    investments_realized_profit_loss: Decimal
    investments_total_cost: Decimal
    investments_unrealized_profit_loss: Decimal
    total_value: Decimal
    verified: bool = False
    authorized: bool = False


@dataclass(frozen=True)
class Position:
    ticker: str
    isin: str
    name: str
    instrument_currency: str
    created_at_raw: str
    quantity: Decimal
    quantity_available_for_trading: Decimal
    quantity_in_pies: Decimal
    average_price_paid: Decimal
    current_price: Decimal
    wallet_currency: str
    wallet_current_value: Decimal
    wallet_fx_impact: Decimal | None
    wallet_total_cost: Decimal
    wallet_unrealized_profit_loss: Decimal
    verified: bool = False
    authorized: bool = False


@dataclass(frozen=True)
class PositionSnapshot:
    positions: tuple[Position, ...]
    verified: bool = False
    authorized: bool = False


def _object(value: Any, label: str, keys: set[str]) -> dict[str, Any]:
    if type(value) is not dict or any(type(k) is not str for k in value):
        raise MappingError(f"{label}: expected object")
    if set(value) != keys:
        raise MappingError(f"{label}: missing or unknown fields")
    return value


def _text(value: Any, label: str) -> str:
    if type(value) is not str or not value or value.strip() != value:
        raise MappingError(f"{label}: invalid text")
    return value


def _currency(value: Any, label: str) -> str:
    code = _text(value, label)
    if code not in SUPPORTED_CURRENCIES:
        raise MappingError(f"{label}: unsupported/unknown currency")
    return code


def _number(value: Any, label: str, *, positive: bool = False,
            nonnegative: bool = False, nullable: bool = False) -> Decimal | None:
    if nullable and value is None:
        return None
    if type(value) is int:
        if abs(value) > 10**18:
            raise MappingError(f"{label}: outside bounded numeric range")
        result = Decimal(value)
    elif type(value) is Decimal and value.is_finite():
        parts = value.as_tuple()
        if (len(parts.digits) > 38 or not -18 <= parts.exponent <= 18 or
                value.copy_abs() > _MAX_AMOUNT):
            raise MappingError(f"{label}: outside bounded numeric range")
        result = value
    else:
        raise MappingError(f"{label}: expected exact int or finite Decimal")
    if positive and result <= 0:
        raise MappingError(f"{label}: must be positive")
    if nonnegative and result < 0:
        raise MappingError(f"{label}: must be nonnegative")
    return result


def _context(context: Any) -> MappingContext:
    if type(context) is not MappingContext:
        raise MappingError("caller-asserted demo account context required")
    if (context.environment != "demo" or
            context.account_identity_asserted is not True or
            type(context.asserted_account_id) is not int or
            context.asserted_account_id <= 0):
        raise MappingError("unsafe or unasserted demo account scope")
    return context


def map_account_summary(raw: Any, context: MappingContext) -> AccountSummary:
    """Map the documented summary fields; never treats this as identity proof."""
    ctx = _context(context)
    data = _object(raw, "summary", {"id", "currency", "cash", "investments", "totalValue"})
    if (type(data["id"]) is not int or not 0 < data["id"] <= _MAX_INT or
            data["id"] != ctx.asserted_account_id):
        raise MappingError("summary account ID does not match asserted account")
    currency = _currency(data["currency"], "summary.currency")
    cash = _object(data["cash"], "cash", {"availableToTrade", "inPies", "reservedForOrders"})
    inv = _object(data["investments"], "investments", {
        "currentValue", "realizedProfitLoss", "totalCost", "unrealizedProfitLoss"})
    return AccountSummary(
        data["id"], currency,
        _number(cash["availableToTrade"], "cash.availableToTrade", nonnegative=True),
        _number(cash["inPies"], "cash.inPies", nonnegative=True),
        _number(cash["reservedForOrders"], "cash.reservedForOrders", nonnegative=True),
        _number(inv["currentValue"], "investments.currentValue", nonnegative=True),
        _number(inv["realizedProfitLoss"], "investments.realizedProfitLoss"),
        _number(inv["totalCost"], "investments.totalCost", nonnegative=True),
        _number(inv["unrealizedProfitLoss"], "investments.unrealizedProfitLoss"),
        _number(data["totalValue"], "totalValue", nonnegative=True),
    )


def map_open_positions(raw: Any, context: MappingContext,
                       account_currency: str) -> PositionSnapshot:
    """Map documented open-position records without aggregation or FX conversion."""
    _context(context)
    _currency(account_currency, "account_currency")
    if type(raw) is not list:
        raise MappingError("positions: expected array")
    output: list[Position] = []
    seen: set[str] = set()
    seen_isins: set[str] = set()
    fields = {"averagePricePaid", "createdAt", "currentPrice", "instrument", "quantity",
              "quantityAvailableForTrading", "quantityInPies", "walletImpact"}
    for index, item in enumerate(raw):
        label = f"positions[{index}]"
        row = _object(item, label, fields)
        instrument = _object(row["instrument"], f"{label}.instrument",
                             {"currency", "isin", "name", "ticker"})
        ticker = _text(instrument["ticker"], f"{label}.ticker")
        if not _TICKER.fullmatch(ticker):
            raise MappingError(f"{label}.ticker: outside documented-example safe grammar")
        if ticker in seen:
            raise MappingError(f"{label}.ticker: duplicate")
        seen.add(ticker)
        isin = _text(instrument["isin"], f"{label}.isin")
        if not _ISIN.fullmatch(isin):
            raise MappingError(f"{label}.isin: malformed")
        if isin in seen_isins:
            raise MappingError(f"{label}.isin: duplicate instrument alias")
        seen_isins.add(isin)
        name = _text(instrument["name"], f"{label}.name")
        instrument_currency = _currency(instrument["currency"], f"{label}.instrument.currency")
        created_at = _text(row["createdAt"], f"{label}.createdAt")
        try:
            if "T" not in created_at and "t" not in created_at:
                raise ValueError
            datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise MappingError(f"{label}.createdAt: expected ISO 8601 date-time") from exc
        wallet = _object(row["walletImpact"], f"{label}.walletImpact",
                         {"currency", "currentValue", "fxImpact", "totalCost", "unrealizedProfitLoss"})
        wallet_currency = _currency(wallet["currency"], f"{label}.walletImpact.currency")
        if wallet_currency != account_currency:
            raise MappingError(f"{label}.walletImpact.currency: not asserted account currency")
        position = Position(
            ticker, isin, name, instrument_currency, created_at,
            _number(row["quantity"], f"{label}.quantity", positive=True),
            _number(row["quantityAvailableForTrading"], f"{label}.quantityAvailableForTrading", nonnegative=True),
            _number(row["quantityInPies"], f"{label}.quantityInPies", nonnegative=True),
            _number(row["averagePricePaid"], f"{label}.averagePricePaid", positive=True),
            _number(row["currentPrice"], f"{label}.currentPrice", positive=True),
            wallet_currency,
            _number(wallet["currentValue"], f"{label}.walletImpact.currentValue", nonnegative=True),
            _number(wallet["fxImpact"], f"{label}.walletImpact.fxImpact", nullable=True),
            _number(wallet["totalCost"], f"{label}.walletImpact.totalCost", nonnegative=True),
            _number(wallet["unrealizedProfitLoss"], f"{label}.walletImpact.unrealizedProfitLoss"),
        )
        if (position.quantity_available_for_trading > position.quantity or
                position.quantity_in_pies > position.quantity):
            raise MappingError(f"{label}: component quantity exceeds position")
        output.append(position)
    return PositionSnapshot(tuple(output))
