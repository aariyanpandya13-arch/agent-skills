"""Offline-only, informational demo portfolio planning inputs.

This module validates user-provided estimates. It is not connected to a broker,
account, strategy, or order workflow and cannot authorize or recommend trades.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from enum import Enum


_MAX_SIGNIFICANT_DIGITS = 18
_MAX_FRACTIONAL_PLACES = 4
_MAX_INTEGER_DIGITS = 14


class PlanningInputError(ValueError):
    """Raised when an offline planning estimate is malformed or inconsistent."""


class PlanningClassification(str, Enum):
    """Informational descriptions of the provided estimates only."""

    INVESTMENT_VALUE_UNKNOWN = "investment_value_unknown"
    KNOWN_COMPONENTS_MATCH_ESTIMATE = "known_components_match_estimate"
    KNOWN_COMPONENTS_BELOW_ESTIMATE = "known_components_below_estimate"


def _amount(value: object, field: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise PlanningInputError(f"{field} must be a Decimal, integer, or decimal string; floats and booleans are not accepted")
    if not isinstance(value, (Decimal, int, str)):
        raise PlanningInputError(f"{field} must be a Decimal, integer, or decimal string")
    if isinstance(value, str) and (not value or value != value.strip()):
        raise PlanningInputError(f"{field} must be a non-empty, whitespace-free decimal string")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise PlanningInputError(f"{field} must be a valid decimal amount") from exc

    if not amount.is_finite():
        raise PlanningInputError(f"{field} must be finite")
    if amount.is_signed():
        raise PlanningInputError(f"{field} must be nonnegative")

    parts = amount.as_tuple()
    exponent = parts.exponent
    if not isinstance(exponent, int):
        raise PlanningInputError(f"{field} must be a finite decimal amount")
    if len(parts.digits) > _MAX_SIGNIFICANT_DIGITS:
        raise PlanningInputError(f"{field} exceeds {_MAX_SIGNIFICANT_DIGITS} significant digits")
    if max(0, -exponent) > _MAX_FRACTIONAL_PLACES:
        raise PlanningInputError(f"{field} has more than {_MAX_FRACTIONAL_PLACES} fractional places")
    if exponent > _MAX_INTEGER_DIGITS:
        raise PlanningInputError(f"{field} exceeds the supported magnitude")
    integer_digits = 1 if amount.is_zero() else amount.adjusted() + 1
    if integer_digits > _MAX_INTEGER_DIGITS:
        raise PlanningInputError(f"{field} exceeds the supported magnitude")
    return amount


@dataclass(frozen=True)
class DemoPlanConfig:
    """User-supplied planning estimates; ``None`` means investment value unknown."""

    target_total_equity: Decimal | int | str
    available_cash: Decimal | int | str
    known_investment_value: Decimal | int | str | None = None

    def __post_init__(self) -> None:
        target = _amount(self.target_total_equity, "target_total_equity")
        cash = _amount(self.available_cash, "available_cash")
        investment = (
            None if self.known_investment_value is None
            else _amount(self.known_investment_value, "known_investment_value")
        )
        if cash > target:
            raise PlanningInputError(_exceeds_estimate_message("available_cash"))
        if investment is not None:
            with localcontext() as context:
                context.prec = 40
                components_total = cash + investment
            if components_total > target:
                raise PlanningInputError(_exceeds_estimate_message("available_cash plus known_investment_value"))
        object.__setattr__(self, "target_total_equity", target)
        object.__setattr__(self, "available_cash", cash)
        object.__setattr__(self, "known_investment_value", investment)

    def summarize(self) -> PlanningSummary:
        """Return informational values without inferring missing account state."""
        investment = self.known_investment_value
        if investment is None:
            return PlanningSummary(
                classification=PlanningClassification.INVESTMENT_VALUE_UNKNOWN,
                target_total_equity=self.target_total_equity,
                available_cash=self.available_cash,
                known_investment_value=None,
                known_components_total=None,
                unexplained_target_difference=None,
            )

        with localcontext() as context:
            context.prec = 40
            known_total = self.available_cash + investment
            difference = self.target_total_equity - known_total
        classification = (
            PlanningClassification.KNOWN_COMPONENTS_MATCH_ESTIMATE
            if difference == 0
            else PlanningClassification.KNOWN_COMPONENTS_BELOW_ESTIMATE
        )
        return PlanningSummary(
            classification=classification,
            target_total_equity=self.target_total_equity,
            available_cash=self.available_cash,
            known_investment_value=investment,
            known_components_total=known_total,
            unexplained_target_difference=difference,
        )


def _exceeds_estimate_message(components: str) -> str:
    return (
        f"{components} exceeds target_total_equity; revise the inputs or clarify assumptions. "
        "The target is an initial planning estimate, not a maximum live-market equity value or risk limit."
    )


@dataclass(frozen=True)
class PlanningSummary:
    """Summary of user-provided planning figures, never verified account state."""

    classification: PlanningClassification
    target_total_equity: Decimal
    available_cash: Decimal
    known_investment_value: Decimal | None
    known_components_total: Decimal | None
    unexplained_target_difference: Decimal | None
    provenance: str = "user_provided_unverified"
    positions_status: str = "unknown_not_supplied"
    open_orders_status: str = "unknown_not_supplied"

    @property
    def informational_only(self) -> bool:
        """Always true; this output is not an operational decision or control."""
        return True
