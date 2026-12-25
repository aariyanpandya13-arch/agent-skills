"""Safe offline loader for caller-supplied historical OHLC research data.

This module reads bounded local JSON and CSV files using descriptor-relative,
no-follow opens. Metadata in the manifest remains caller-supplied assertion.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import io
import json
import math
import os
import re
import stat
from typing import Any

from .models import MAX_STALE_GAP_DAYS, ResearchError
from .validation import _validate_inputs

from ._data_contract_support import (
    MANIFEST_MAX_BYTES, CSV_MAX_BYTES, TOTAL_CSV_MAX_BYTES, MAX_JSON_DEPTH,
    MAX_ASSETS, MAX_BARS_PER_SYMBOL, MAX_TOTAL_BARS, MAX_GAP_DAYS, CSV_COLUMNS,
    _PRICE_ACTION_PAIRS, _DECIMAL_RE, LoadedResearchData, _fail,
    _manifest_root_and_fd, _read_fd_bounded, _read_json, _exact_keys,
    _text, _iso_date, _instrument, _open_relative_file,
)


def _number(raw: str, label: str) -> float:
    if not _DECIMAL_RE.fullmatch(raw):
        _fail(f"{label} must be a finite positive decimal number")
    try:
        exact = Decimal(raw)
        number = float(exact)
    except (InvalidOperation, OverflowError, ValueError):
        _fail(f"{label} must be a finite positive decimal number")
    if not exact.is_finite() or not math.isfinite(number) or number <= 0:
        _fail(f"{label} must be a finite positive decimal number")
    return number


def _read_bars(root_fd: int, instrument: dict[str, str],
               remaining_total_bars: int, remaining_total_bytes: int,
               seen_files: set[tuple[int, int]]) -> tuple[list[dict[str, object]], int]:
    fd = _open_relative_file(root_fd, instrument["file"])
    try:
        try:
            info = os.fstat(fd)
            identity = (info.st_dev, info.st_ino)
            if identity in seen_files:
                _fail(f"asset and benchmark CSV paths alias the same underlying file: {instrument['file']!r}")
            seen_files.add(identity)
            if info.st_size > CSV_MAX_BYTES:
                _fail(f"CSV file exceeds {CSV_MAX_BYTES} bytes: {instrument['file']!r}")
            if info.st_size > remaining_total_bytes:
                _fail(f"total CSV input exceeds {TOTAL_CSV_MAX_BYTES} bytes")
            raw = _read_fd_bounded(fd, min(CSV_MAX_BYTES, remaining_total_bytes),
                                   f"CSV file {instrument['file']!r}")
        except ResearchError:
            raise
        except OSError as exc:
            _fail(f"{instrument['symbol']}: cannot safely read CSV ({exc.__class__.__name__})")
    finally:
        os.close(fd)

    try:
        text = raw.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = next(reader, None)
        if header != list(CSV_COLUMNS):
            _fail(f"{instrument['symbol']}: CSV header must be exactly {','.join(CSV_COLUMNS)}")
        bars: list[dict[str, object]] = []
        for row_number, row in enumerate(reader, start=2):
            if row_number > MAX_BARS_PER_SYMBOL + 1:
                _fail(f"{instrument['symbol']}: exceeds {MAX_BARS_PER_SYMBOL} bars")
            if row_number > remaining_total_bars + 1:
                _fail(f"total bars exceed limit of {MAX_TOTAL_BARS}")
            if len(row) != len(CSV_COLUMNS) or any(value == "" for value in row):
                _fail(f"{instrument['symbol']}: malformed CSV row {row_number}")
            day = _iso_date(row[0], f"{instrument['symbol']} row {row_number} date")
            bars.append({"date": day,
                         "open": _number(row[1], f"{instrument['symbol']} row {row_number} open"),
                         "high": _number(row[2], f"{instrument['symbol']} row {row_number} high"),
                         "low": _number(row[3], f"{instrument['symbol']} row {row_number} low"),
                         "close": _number(row[4], f"{instrument['symbol']} row {row_number} close")})
    except ResearchError:
        raise
    except (UnicodeError, csv.Error, MemoryError) as exc:
        _fail(f"{instrument['symbol']}: cannot read CSV ({exc.__class__.__name__})")
    if len(bars) < 2:
        _fail(f"{instrument['symbol']}: at least two bars are required")
    return bars, len(raw)


def load_research_data(manifest_path: str | os.PathLike[str], *,
                       max_gap_days: int = MAX_GAP_DAYS) -> LoadedResearchData:
    """Load bounded local inputs with no-follow descriptor-relative file opens.

    Secure loading intentionally fails closed unless POSIX ``openat``-style
    ``dir_fd`` opens, ``O_NOFOLLOW``, and ``O_DIRECTORY`` are available.
    """
    if isinstance(max_gap_days, bool) or not isinstance(max_gap_days, int) or max_gap_days < 1:
        _fail("max_gap_days must be a positive integer")
    root_fd, manifest_fd = _manifest_root_and_fd(manifest_path)
    try:
        manifest = _exact_keys(_read_json(manifest_fd), {
            "schema_version", "currency", "provenance", "universe", "price_convention",
            "corporate_action_convention", "benchmark", "assets",
        }, "manifest")
    except BaseException:
        os.close(root_fd)
        raise
    finally:
        os.close(manifest_fd)

    try:
        if type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1:
            _fail("schema_version must be integer 1")
        if _text(manifest["currency"], "currency", 3) != "GBP":
            _fail("currency must be GBP; FX conversion is unsupported")

        provenance = _exact_keys(manifest["provenance"], {
            "provider", "dataset", "retrieved_at", "notes",
        }, "provenance")
        provenance_out = {
            "provider": _text(provenance["provider"], "provenance.provider", 120),
            "dataset": _text(provenance["dataset"], "provenance.dataset", 160),
            "retrieved_at": _iso_date(provenance["retrieved_at"], "provenance.retrieved_at"),
            "notes": _text(provenance["notes"], "provenance.notes", 1000),
        }
        universe = _exact_keys(manifest["universe"], {
            "description", "membership_basis", "as_of",
        }, "universe")
        universe_out = {
            "description": _text(universe["description"], "universe.description", 500),
            "membership_basis": _text(universe["membership_basis"], "universe.membership_basis", 500),
            "as_of": _iso_date(universe["as_of"], "universe.as_of"),
        }
        declared_price = _text(manifest["price_convention"], "price_convention", 40)
        declared_actions = _text(manifest["corporate_action_convention"],
                                 "corporate_action_convention", 40)
        if (declared_price, declared_actions) not in _PRICE_ACTION_PAIRS:
            _fail("unsupported or inconsistent dataset price/corporate-action convention")

        benchmark = _instrument(manifest["benchmark"], "benchmark")
        if not isinstance(manifest["assets"], list) or not manifest["assets"]:
            _fail("assets must be a non-empty array")
        if len(manifest["assets"]) > MAX_ASSETS:
            _fail(f"assets exceeds limit of {MAX_ASSETS}")
        assets = [_instrument(entry, f"assets[{index}]")
                  for index, entry in enumerate(manifest["assets"])]
        symbols = [instrument["symbol"] for instrument in assets]
        if benchmark["symbol"] in symbols or len(set(symbols)) != len(symbols):
            _fail("asset and benchmark symbols must be unique")
        all_instruments = [benchmark, *assets]
        for instrument in all_instruments:
            if (instrument["price_convention"], instrument["corporate_action_convention"]) != (
                    declared_price, declared_actions):
                _fail(f"{instrument['symbol']}: conventions must match manifest declarations")

        total_bars = 0
        total_bytes = 0
        seen_files: set[tuple[int, int]] = set()
        series: dict[str, list[dict[str, object]]] = {}
        for instrument in assets:
            bars, byte_count = _read_bars(
                root_fd, instrument, MAX_TOTAL_BARS - total_bars,
                TOTAL_CSV_MAX_BYTES - total_bytes, seen_files)
            total_bars += len(bars)
            total_bytes += byte_count
            series[instrument["symbol"]] = bars
        benchmark_bars, byte_count = _read_bars(
            root_fd, benchmark, MAX_TOTAL_BARS - total_bars,
            TOTAL_CSV_MAX_BYTES - total_bytes, seen_files)
        total_bars += len(benchmark_bars)
        # Reuse the exact validator consumed by run_research, including strict
        # ordering, OHLC sanity, common dates, and the caller-selected gap cap.
        _validate_inputs(series, benchmark_bars, max_gap_days=max_gap_days)
        return LoadedResearchData(
            series=series,
            benchmark=benchmark_bars,
            assertions={
                "provenance": provenance_out,
                "universe": universe_out,
                "currency": "GBP",
                "price_convention": declared_price,
                "corporate_action_convention": declared_actions,
                "benchmark_symbol": benchmark["symbol"],
                "asset_symbols": tuple(symbols),
                "metadata_is_caller_asserted_unverified": True,
            },
        )
    finally:
        os.close(root_fd)
