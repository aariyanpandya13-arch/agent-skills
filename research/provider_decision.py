"""Offline, fail-closed Alpha Vantage to hypothetical-assessment adapter.

Inputs remain caller-supplied and unverified. This module performs no IO,
network, account normalization, persistence, or order construction.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import re
from types import MappingProxyType
from typing import Mapping

from research.alpha_vantage_import import convert_alpha_vantage_daily
from research.hypothetical_decision import (
    FrozenParameters, HypotheticalAssessment, NormalizedAccountSnapshot, Quote,
    assess_hypothetical,
)
from research.models import ResearchError

_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9._-]{0,31}", re.ASCII)


@dataclass(frozen=True)
class ProviderDecisionReport:
    """Research result only; provenance and account truth are never verified."""
    assessment: HypotheticalAssessment
    asset_symbols: tuple[str, ...]
    benchmark_symbol: str
    @property
    def research_only(self) -> bool:
        return True

    @property
    def actionable(self) -> bool:
        return False

    @property
    def provider_provenance_verified(self) -> bool:
        return False

    @property
    def account_provenance_verified(self) -> bool:
        return False


def assess_provider_research(
    raw_asset_json_by_symbol: Mapping[str, bytes],
    raw_benchmark_json: bytes,
    *,
    benchmark_symbol: str,
    price_unit_by_symbol: Mapping[str, str],
    unit_mapping_confirmed: bool,
    parameters: FrozenParameters,
    account: NormalizedAccountSnapshot,
    quote: Quote,
    now_utc: datetime,
    trusted_utc: datetime,
) -> ProviderDecisionReport:
    """Convert caller bytes and delegate selection/guards to assess_hypothetical.

    ``price_unit_by_symbol`` must explicitly name every asset and the benchmark
    with GBP or GBX. ``unit_mapping_confirmed`` is only the caller's assertion;
    it does not verify provider identity, symbol identity, units, or provenance.
    The separate Quote must be fresh and must not equal any supplied daily close.
    Invalid adapter inputs raise ResearchError; they are never guessed or fixed.
    """
    if type(raw_asset_json_by_symbol) is not dict or not raw_asset_json_by_symbol:
        raise ResearchError("a non-empty plain dict of caller-supplied asset JSON is required")
    if type(price_unit_by_symbol) is not dict:
        raise ResearchError("an explicit plain-dict symbol-to-price-unit mapping is required")
    if type(unit_mapping_confirmed) is not bool or unit_mapping_confirmed is not True:
        raise ResearchError("caller must explicitly confirm the symbol-to-unit mapping")
    if type(benchmark_symbol) is not str or _SYMBOL.fullmatch(benchmark_symbol) is None:
        raise ResearchError("benchmark_symbol must be a supported uppercase symbol")
    if type(raw_benchmark_json) is not bytes:
        raise ResearchError("benchmark JSON must be caller-supplied bytes")
    if type(quote) is not Quote:
        raise ResearchError("a distinct caller-supplied Quote is required")

    symbols = tuple(raw_asset_json_by_symbol)
    if any(type(s) is not str or _SYMBOL.fullmatch(s) is None for s in symbols):
        raise ResearchError("asset symbols must be supported uppercase symbols")
    folded = [s.casefold() for s in (*symbols, benchmark_symbol)]
    if len(set(folded)) != len(folded):
        raise ResearchError("asset and benchmark symbols must be unique")
    expected_unit_keys = set(symbols) | {benchmark_symbol}
    if set(price_unit_by_symbol) != expected_unit_keys:
        raise ResearchError("unit mapping must explicitly cover each asset and benchmark exactly once")
    for symbol, unit in price_unit_by_symbol.items():
        if type(symbol) is not str or type(unit) is not str or unit not in ("GBP", "GBX"):
            raise ResearchError("each mapped price unit must be explicitly GBP or GBX")
    if any(type(raw) is not bytes for raw in raw_asset_json_by_symbol.values()):
        raise ResearchError("every asset response must be caller-supplied bytes")
    if type(parameters) is not FrozenParameters or type(account) is not NormalizedAccountSnapshot:
        raise ResearchError("existing frozen parameters and normalized account snapshot are required")

    try:
        converted = {}
        for symbol in symbols:
            converted[symbol] = tuple(
                MappingProxyType(dict(row))
                for row in convert_alpha_vantage_daily(
                    raw_asset_json_by_symbol[symbol], expected_symbol=symbol,
                    quoted_price_unit=price_unit_by_symbol[symbol],
                )
            )
        benchmark = tuple(
            MappingProxyType(dict(row))
            for row in convert_alpha_vantage_daily(
                raw_benchmark_json, expected_symbol=benchmark_symbol,
                quoted_price_unit=price_unit_by_symbol[benchmark_symbol],
            )
        )
        calendars = [[row["date"] for row in bars] for bars in (*converted.values(), benchmark)]
        if any(days != calendars[0] for days in calendars[1:]):
            raise ResearchError("all asset and benchmark bars must have complete, exactly matching dates")
        if type(quote.price_gbp) is Decimal and any(
            float(quote.price_gbp) == row["close"]
            for bars in converted.values() for row in bars
        ):
            # History is represented as floats by the existing research
            # contract. Compare in that same representation: exact Decimal
            # equality would miss a reused source close when conversion rounded
            # away low-order digits. This may conservatively reject a distinct
            # quote that rounds to the same float, which is safer than treating
            # a possibly reused close as independent.
            raise ResearchError("separate quote must not reuse any supplied historical close")

        # Pass the caller's frozen objects unchanged. Existing validation and
        # both guards remain the only route to a hypothetical assessment.
        assessed = assess_hypothetical(
            MappingProxyType(converted), benchmark, parameters, account, quote,
            now_utc=now_utc, trusted_utc=trusted_utc,
        )
        return ProviderDecisionReport(
            assessed, tuple(symbols), benchmark_symbol,
        )
    except ResearchError:
        raise
    except Exception as exc:
        raise ResearchError("provider research input failed closed") from exc
