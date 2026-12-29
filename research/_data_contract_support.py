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

MANIFEST_MAX_BYTES = 128 * 1024
CSV_MAX_BYTES = 20 * 1024 * 1024
TOTAL_CSV_MAX_BYTES = 100 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_ASSETS = 100
MAX_BARS_PER_SYMBOL = 20_000
MAX_TOTAL_BARS = 500_000
MAX_GAP_DAYS = MAX_STALE_GAP_DAYS
CSV_COLUMNS = ("date", "open", "high", "low", "close")
_PRICE_ACTION_PAIRS = {
    ("unadjusted", "none"),
    ("split_adjusted", "splits_only"),
    ("total_return_adjusted", "splits_and_distributions"),
}
_SYMBOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._^=-]{0,31}$")
_DECIMAL_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")


@dataclass(frozen=True)
class LoadedResearchData:
    """Data ready for ``run_research(data.series, data.benchmark)``.

    ``assertions`` contains manifest text supplied by the caller; it is not a
    verification record and must not be treated as proven source or membership
    evidence.
    """

    series: dict[str, list[dict[str, object]]]
    benchmark: list[dict[str, object]]
    assertions: dict[str, Any]


def _fail(message: str) -> None:
    raise ResearchError(f"data contract: {message}")


def _secure_open_supported() -> None:
    """Require POSIX descriptor-relative opens and kernel no-follow flags."""
    if (os.name != "posix" or not hasattr(os, "O_NOFOLLOW")
            or not hasattr(os, "O_DIRECTORY") or os.open not in os.supports_dir_fd):
        _fail("secure local loading requires POSIX openat, O_NOFOLLOW, and O_DIRECTORY support")


def _open_directory_chain(absolute_path: str) -> int:
    """Open a directory path component-by-component without following links."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    fd = os.open("/", flags)
    try:
        for component in absolute_path.split("/"):
            if component in ("", "."):
                continue
            if component == "..":
                _fail("manifest path may not contain parent traversal")
            next_fd = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except OSError as exc:
        os.close(fd)
        _fail(f"manifest parent path is missing, inaccessible, or contains a symlink ({exc.__class__.__name__})")
    except BaseException:
        os.close(fd)
        raise


def _manifest_root_and_fd(manifest_path: str | os.PathLike[str]) -> tuple[int, int]:
    _secure_open_supported()
    try:
        raw = os.fspath(manifest_path)
    except TypeError:
        _fail("manifest path must be a local filesystem path")
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        _fail("manifest path must be a non-empty local filesystem path")
    try:
        absolute = raw if raw.startswith("/") else os.getcwd().rstrip("/") + "/" + raw
    except OSError as exc:
        _fail(f"cannot determine current directory ({exc.__class__.__name__})")
    components = absolute.split("/")
    if any(component == ".." for component in components):
        _fail("manifest path may not contain parent traversal")
    parent_path = "/" + "/".join(component for component in components[1:-1]
                                   if component not in ("", "."))
    filename = components[-1]
    if filename in ("", "."):
        _fail("manifest path must name a regular file")
    root_fd = _open_directory_chain(parent_path)
    file_fd: int | None = None
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
        file_fd = os.open(filename, flags, dir_fd=root_fd)
        info = os.fstat(file_fd)
        if not stat.S_ISREG(info.st_mode):
            _fail("manifest must be a regular local file")
        if info.st_size > MANIFEST_MAX_BYTES:
            _fail(f"manifest exceeds {MANIFEST_MAX_BYTES} bytes")
        return root_fd, file_fd
    except OSError as exc:
        if file_fd is not None:
            os.close(file_fd)
        os.close(root_fd)
        _fail(f"manifest is missing, inaccessible, or a symlink ({exc.__class__.__name__})")
    except BaseException:
        if file_fd is not None:
            os.close(file_fd)
        os.close(root_fd)
        raise


def _read_fd_bounded(fd: int, limit: int, label: str) -> bytes:
    pieces: list[bytes] = []
    total = 0
    while True:
        block = os.read(fd, min(65536, limit + 1 - total))
        if not block:
            break
        pieces.append(block)
        total += len(block)
        if total > limit:
            _fail(f"{label} exceeds {limit} bytes")
    return b"".join(pieces)


def _check_json_nesting(raw: str) -> None:
    depth = 0
    in_string = False
    escaped = False
    for char in raw:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                _fail(f"manifest JSON nesting exceeds {MAX_JSON_DEPTH} levels")
        elif char in "]}":
            depth -= 1


def _object_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _read_json(fd: int) -> Any:
    try:
        raw = _read_fd_bounded(fd, MANIFEST_MAX_BYTES, "manifest")
        text = raw.decode("utf-8")
        _check_json_nesting(text)
        return json.loads(text, object_pairs_hook=_object_no_duplicates,
                          parse_constant=lambda value: _fail(f"invalid JSON number {value}"))
    except ResearchError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError, MemoryError) as exc:
        _fail(f"cannot read manifest: {exc.__class__.__name__}")


def _exact_keys(value: Any, expected: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _fail(f"{label} must be an object")
    missing = sorted(expected - value.keys())
    extra = sorted(value.keys() - expected)
    if missing or extra:
        bits = []
        if missing:
            bits.append("missing " + ", ".join(missing))
        if extra:
            bits.append("unsupported " + ", ".join(extra))
        _fail(f"{label}: {'; '.join(bits)}")
    return value


def _text(value: Any, label: str, limit: int = 500) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        _fail(f"{label} must be a non-empty string of at most {limit} characters")
    if any(ord(ch) < 32 and ch not in "\t\n\r" for ch in value):
        _fail(f"{label} contains a control character")
    return value.strip()


def _iso_date(value: Any, label: str) -> str:
    if not isinstance(value, str):
        _fail(f"{label} must be canonical YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        _fail(f"{label} must be canonical YYYY-MM-DD")
    if parsed.isoformat() != value:
        _fail(f"{label} must be canonical YYYY-MM-DD")
    return value


def _symbol(value: Any, label: str) -> str:
    symbol = _text(value, label, 32)
    if not _SYMBOL_RE.fullmatch(symbol):
        _fail(f"{label} has unsupported characters")
    return symbol


def _instrument(value: Any, label: str) -> dict[str, str]:
    entry = _exact_keys(value, {
        "symbol", "name", "currency", "price_convention",
        "corporate_action_convention", "file",
    }, label)
    symbol = _symbol(entry["symbol"], f"{label}.symbol")
    name = _text(entry["name"], f"{label}.name", 120)
    currency = _text(entry["currency"], f"{label}.currency", 3)
    if currency != "GBP":
        _fail(f"{label} currency must be GBP; FX conversion is unsupported")
    price = _text(entry["price_convention"], f"{label}.price_convention", 40)
    corporate = _text(entry["corporate_action_convention"],
                       f"{label}.corporate_action_convention", 40)
    if (price, corporate) not in _PRICE_ACTION_PAIRS:
        _fail(f"{label} has an unsupported or inconsistent price/corporate-action convention")
    filename = _text(entry["file"], f"{label}.file", 240)
    return {"symbol": symbol, "name": name, "currency": currency,
            "price_convention": price,
            "corporate_action_convention": corporate, "file": filename}


def _open_relative_file(root_fd: int, filename: str) -> int:
    """Open a root-relative regular file without following any path symlink."""
    raw = filename
    if raw.startswith("/") or "\\" in raw:
        _fail("CSV file paths must be relative POSIX paths inside the manifest directory")
    components = raw.split("/")
    if any(component == ".." for component in components):
        _fail("CSV file paths must not contain parent traversal")
    dirs = components[:-1]
    final = components[-1]
    if final in ("", ".") or not raw.lower().endswith(".csv"):
        _fail("CSV file paths must name relative .csv files inside the manifest directory")
    try:
        current = os.dup(root_fd)
    except OSError as exc:
        _fail(f"cannot access manifest directory ({exc.__class__.__name__})")
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    try:
        for component in dirs:
            if component in ("", "."):
                continue
            next_fd = os.open(component, dir_flags, dir_fd=current)
            os.close(current)
            current = next_fd
        file_flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(final, file_flags, dir_fd=current)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            _fail(f"CSV path must resolve to a regular file: {filename!r}")
        return fd
    except OSError as exc:
        _fail(f"CSV file is missing, inaccessible, or traverses a symlink: {filename!r} ({exc.__class__.__name__})")
    finally:
        os.close(current)
