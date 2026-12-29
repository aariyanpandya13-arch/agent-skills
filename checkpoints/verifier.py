"""Offline, fail-closed checkpoint comparison prototype.

A match means only that local and caller-supplied claims agree. It never
authorizes trading or any other operation. The witness is not authenticated
or independently obtained here: there is no witness service, protected
storage, append protocol, atomicity, or cross-run durable service. SHA-256 is
a content fingerprint, not proof of trust or tamper resistance. Rolling back
both ledger and witness together remains undetectable.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

_FIELDS = frozenset({"identity", "sequence", "fingerprint"})
_HEX_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_DOMAIN = b"offline-checkpoint-records-v1\0"
MAX_RECORDS = 10_000
MAX_CONTAINER_ITEMS = 10_000
MAX_SERIALIZED_BYTES = 1_000_000
MAX_NESTING = 32
MAX_SEQUENCE = (1 << 63) - 1


def fingerprint_records(records: list[dict[str, Any]]) -> str:
    """Hash ordered JSON-native record objects with bounded canonical encoding.

    Dict keys are sorted recursively; list/record order matters. Only exact
    built-in JSON types are accepted (no tuples, subclasses, or non-string
    keys). Limits are count, encoded bytes, and container nesting. This custom
    deterministic encoding is local to this prototype, not a standard.
    """
    if type(records) is not list:
        raise ValueError("records must be a list")
    if len(records) > MAX_RECORDS:
        raise ValueError("record count limit exceeded")
    if any(type(record) is not dict for record in records):
        raise ValueError("each record must be a dictionary")

    chunks: list[bytes] = []
    used = 0

    def emit(data: bytes) -> None:
        nonlocal used
        used += len(data)
        if used > MAX_SERIALIZED_BYTES:
            raise ValueError("serialized byte limit exceeded")
        chunks.append(data)

    def scalar(value: Any) -> bytes:
        if type(value) is str and len(value) > MAX_SERIALIZED_BYTES:
            raise ValueError("string exceeds serialized byte limit")
        if type(value) is int and value.bit_length() > MAX_SERIALIZED_BYTES * 3:
            raise ValueError("integer exceeds serialized byte limit")
        try:
            text = json.dumps(value, ensure_ascii=False, allow_nan=False,
                              separators=(",", ":"))
            return text.encode("utf-8")
        except (TypeError, ValueError, UnicodeError, OverflowError) as exc:
            raise ValueError("value is not JSON-native/canonicalizable") from exc

    def emit_value(value: Any, depth: int) -> None:
        if depth > MAX_NESTING:
            raise ValueError("nesting limit exceeded")
        kind = type(value)
        if kind is dict:
            if len(value) > MAX_CONTAINER_ITEMS:
                raise ValueError("container item limit exceeded")
            if not value:
                emit(b"{}"); return
            if any(type(key) is not str for key in value):
                raise ValueError("dictionary keys must be strings")
            emit(b"{")
            for index, key in enumerate(sorted(value)):
                if index:
                    emit(b",")
                emit(scalar(key)); emit(b":")
                emit_value(value[key], depth + 1)
            emit(b"}")
        elif kind is list:
            if len(value) > MAX_CONTAINER_ITEMS:
                raise ValueError("container item limit exceeded")
            emit(b"[")
            for index, item in enumerate(value):
                if index:
                    emit(b",")
                emit_value(item, depth + 1)
            emit(b"]")
        elif kind in (str, int, bool) or value is None:
            emit(scalar(value))
        elif kind is float:
            if not math.isfinite(value):
                raise ValueError("non-finite floats are not JSON-native")
            emit(scalar(value))
        else:
            raise ValueError("only exact JSON-native values are accepted")

    emit(b"[")
    for index, record in enumerate(records):
        if index:
            emit(b",")
        emit_value(record, 0)
    emit(b"]")
    return hashlib.sha256(_DOMAIN + b"".join(chunks)).hexdigest()


def verify_checkpoint(local_claim: Any, witness: Any) -> dict[str, Any]:
    """Compare claims only; malformed or ambiguous input always fails closed."""
    if witness is None:
        return _result(False, "WITNESS_MISSING", "No witness supplied.")
    try:
        error = _validate(local_claim)
    except Exception:
        error = "Local claim could not be safely validated."
    if error:
        return _result(False, "INVALID_LOCAL_CLAIM", error)
    try:
        error = _validate(witness)
    except Exception:
        error = "Witness could not be safely validated."
    if error:
        return _result(False, "INVALID_WITNESS", error)

    if local_claim["identity"] != witness["identity"]:
        return _result(False, "IDENTITY_MISMATCH", "Ledger and witness identities differ.")
    ls, ws = local_claim["sequence"], witness["sequence"]
    if ls < ws:
        return _result(False, "LOCAL_BEHIND_WITNESS", "Local sequence is older than witness.")
    if ls > ws:
        return _result(False, "LOCAL_AHEAD_OF_WITNESS", "Local sequence is newer than witness.")
    if local_claim["fingerprint"] != witness["fingerprint"]:
        return _result(False, "FINGERPRINT_MISMATCH", "Same-sequence fingerprints differ.")
    return _result(True, "MATCH_ONLY", "Claims match; no operation is authorized.")


def _validate(claim: Any) -> str | None:
    if type(claim) is not dict or set(claim.keys()) != _FIELDS:
        return "Claim must contain exactly identity, sequence, fingerprint."
    identity = claim["identity"]
    if (type(identity) is not str or not identity.strip() or len(identity) > 256
            or not identity.isprintable()):
        return "Identity must be printable, non-empty, and at most 256 characters."
    sequence = claim["sequence"]
    if type(sequence) is not int or not 1 <= sequence <= MAX_SEQUENCE:
        return "Sequence must be a bounded positive integer; bool is invalid."
    fingerprint = claim["fingerprint"]
    if type(fingerprint) is not str or not _HEX_SHA256.fullmatch(fingerprint):
        return "Fingerprint must be 64 lowercase hexadecimal characters."
    return None


def _result(matches: bool, code: str, detail: str) -> dict[str, Any]:
    return {"matches": matches, "code": code, "detail": detail}
