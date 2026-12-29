"""Offline bridge from caller-supplied Alpha Vantage JSON to costed holdout."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Mapping

from .alpha_vantage_import import convert_alpha_vantage_daily
from .costed_holdout import CostedHoldoutResult, TradingCosts, run_costed_holdout
from .models import Candidate, MAX_STALE_GAP_DAYS, ResearchError


@dataclass(frozen=True)
class CallerAssertions:
    """Required caller attestations; these are accepted, never independently verified."""

    response_identity_checked: bool
    price_units_checked: bool
    history_conventions_checked: bool
    external_gbp_conversion_checked: bool = False


@dataclass(frozen=True)
class CostedHoldoutConfig:
    """Frozen split, candidate, risk, and explicit cost assumptions."""

    training_end: int
    holdout_start: int
    holdout_end: int
    candidates: tuple[Candidate, ...]
    costs: TradingCosts
    budget_gbp: float
    risk_fraction: float
    max_position_fraction: float
    trial_cap: int
    max_gap_days: int = MAX_STALE_GAP_DAYS

    def __post_init__(self) -> None:
        if type(self.candidates) is not tuple:
            raise ResearchError("candidates must be a frozen tuple")
        if not isinstance(self.costs, TradingCosts):
            raise ResearchError("explicit TradingCosts assumptions are required")
        if (isinstance(self.max_gap_days, bool) or not isinstance(self.max_gap_days, int)
                or self.max_gap_days < 1):
            raise ResearchError("max_gap_days must be a positive integer")


@dataclass(frozen=True)
class PreparedHoldoutInput:
    """Immutable, aligned GBP OHLC input ready for the existing evaluator."""

    series: Mapping[str, tuple[Mapping[str, object], ...]]
    benchmark: tuple[Mapping[str, object], ...]
    config: CostedHoldoutConfig


def _require_assertions(assertions: CallerAssertions) -> None:
    if type(assertions) is not CallerAssertions:
        raise ResearchError("explicit CallerAssertions are required")
    for name in ("response_identity_checked", "price_units_checked", "history_conventions_checked"):
        if getattr(assertions, name) is not True:
            raise ResearchError(f"caller assertion {name} must be explicitly True")
    if type(assertions.external_gbp_conversion_checked) is not bool:
        raise ResearchError("external_gbp_conversion_checked must be a boolean assertion")


def _unit_for_import(unit: str, assertions: CallerAssertions, label: str) -> str:
    if type(unit) is not str:
        raise ResearchError(f"{label} unit must be explicitly GBP, GBX, or PRECONVERTED_GBP")
    if unit in ("GBP", "GBX"):
        return unit
    if unit == "PRECONVERTED_GBP" and assertions.external_gbp_conversion_checked is True:
        return "GBP"
    raise ResearchError(f"{label} must be GBP/GBX or explicitly converted to GBP by caller")


def _immutable_bars(rows: list[dict[str, object]]) -> tuple[Mapping[str, object], ...]:
    return tuple(MappingProxyType(dict(row)) for row in rows)


def prepare_provider_holdout(
    raw_asset_json: bytes,
    raw_benchmark_json: bytes,
    *,
    symbol: str,
    benchmark_symbol: str,
    asset_unit: str,
    benchmark_unit: str,
    assertions: CallerAssertions,
    config: CostedHoldoutConfig,
) -> PreparedHoldoutInput:
    """Convert two raw JSON byte fixtures in memory; no IO, network, or accounts."""
    _require_assertions(assertions)
    if not isinstance(config, CostedHoldoutConfig):
        raise ResearchError("frozen CostedHoldoutConfig is required")
    asset_import_unit = _unit_for_import(asset_unit, assertions, "asset price")
    benchmark_import_unit = _unit_for_import(benchmark_unit, assertions, "benchmark price")
    if (type(symbol) is not str or type(benchmark_symbol) is not str
            or symbol.casefold() == benchmark_symbol.casefold()):
        raise ResearchError("asset and benchmark symbols must be distinct (case-insensitively)")

    asset = convert_alpha_vantage_daily(raw_asset_json, expected_symbol=symbol,
                                        quoted_price_unit=asset_import_unit)
    benchmark = convert_alpha_vantage_daily(raw_benchmark_json, expected_symbol=benchmark_symbol,
                                            quoted_price_unit=benchmark_import_unit)
    asset_dates = [row["date"] for row in asset]
    benchmark_dates = [row["date"] for row in benchmark]
    if asset_dates != benchmark_dates:
        raise ResearchError("asset and benchmark bars must have complete, exactly aligned dates")
    for left, right in zip(asset_dates, asset_dates[1:]):
        if (date.fromisoformat(right) - date.fromisoformat(left)).days > config.max_gap_days:
            raise ResearchError("aligned bars exceed configured max_gap_days")

    asset_bars = _immutable_bars(asset)
    benchmark_bars = _immutable_bars(benchmark)
    return PreparedHoldoutInput(
        series=MappingProxyType({symbol: asset_bars}),
        benchmark=benchmark_bars,
        config=config,
    )


def evaluate_prepared_holdout(prepared: PreparedHoldoutInput) -> CostedHoldoutResult:
    """Run the existing costed evaluator with only the frozen prepared inputs."""
    if type(prepared) is not PreparedHoldoutInput:
        raise ResearchError("PreparedHoldoutInput is required")
    cfg = prepared.config
    return run_costed_holdout(
        prepared.series, prepared.benchmark,
        training_end=cfg.training_end, holdout_start=cfg.holdout_start,
        holdout_end=cfg.holdout_end, candidates=cfg.candidates,
        costs=cfg.costs, budget_gbp=cfg.budget_gbp,
        risk_fraction=cfg.risk_fraction,
        max_position_fraction=cfg.max_position_fraction,
        trial_cap=cfg.trial_cap, max_gap_days=cfg.max_gap_days,
    )
