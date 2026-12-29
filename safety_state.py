"""Private, atomic, fail-closed manual halt and order-intent ledger."""
from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class StateError(ValueError):
    """Persistent safety state is missing, unsafe, or corrupt."""


MAX_STATE_BYTES = 4 * 1024 * 1024


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject ambiguous JSON objects instead of silently taking the last key."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise StateError("Safety state contains duplicate JSON keys; refusing to run.")
        result[key] = value
    return result


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class SafetyState:
    """A local safety latch. It is never cleared automatically by the bot."""

    def __init__(self, directory: str | os.PathLike[str] | None = None):
        self.directory = Path(directory or os.environ.get(
            "T212_STATE_DIR", "~/.local/state/trading212-bot"
        )).expanduser()
        self.path = self.directory / "state.json"

    def _check_directory(self, create: bool = False) -> bool:
        try:
            info = self.directory.lstat()
        except FileNotFoundError:
            if not create:
                return False
            self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            os.chmod(self.directory, 0o700)
            info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise StateError("Safety state directory must be a real directory.")
        if info.st_uid != os.getuid():
            raise StateError("Safety state directory is not owned by this user.")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise StateError("Safety state directory permissions must be 0700.")
        return True

    def load(self) -> dict[str, Any]:
        if not self._check_directory():
            return {"version": 1, "halted": False, "reason": None, "intents": []}
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return {"version": 1, "halted": False, "reason": None, "intents": []}
        if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise StateError("Safety state must be a regular, non-symlink file.")
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise StateError("Safety state owner or permissions are unsafe (require mode 0600).")
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(self.path, flags)
            try:
                opened = os.fstat(fd)
                if (not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid()
                        or stat.S_IMODE(opened.st_mode) & 0o077):
                    raise StateError("Opened safety state has unsafe owner or permissions.")
                if opened.st_size > MAX_STATE_BYTES:
                    raise StateError("Safety state exceeds the size limit; refusing to run.")
                with os.fdopen(fd, "rb") as handle:
                    fd = -1
                    raw_state = handle.read(MAX_STATE_BYTES + 1)
                if len(raw_state) > MAX_STATE_BYTES:
                    raise StateError("Safety state exceeds the size limit; refusing to run.")
                state = json.loads(raw_state.decode("utf-8"), object_pairs_hook=_unique_object)
            finally:
                if fd >= 0:
                    os.close(fd)
        except (OSError, ValueError) as exc:
            if isinstance(exc, StateError):
                raise
            raise StateError("Safety state is unreadable or corrupt; refusing to run.") from exc
        if (not isinstance(state, dict) or type(state.get("version")) is not int
                or state.get("version") != 1
                or not isinstance(state.get("halted"), bool)
                or not isinstance(state.get("intents"), list)
                or (state.get("reason") is not None and not isinstance(state.get("reason"), str))
                or (state.get("halted") and not isinstance(state.get("reason"), str))):
            raise StateError("Safety state schema is invalid; refusing to run.")
        allowed_statuses = {"blocked_before_submission", "submitted", "unknown"}
        for intent in state["intents"]:
            if (not isinstance(intent, dict)
                    or not all(isinstance(intent.get(key), str) and intent[key]
                               for key in ("id", "created_at", "ticker", "quantity"))
                    or intent.get("status") not in allowed_statuses):
                raise StateError("Order intent ledger is malformed; refusing to run.")
        # An existing intent is never considered resolved merely because a state file
        # was edited; explicit operator reconciliation is required.
        if state["intents"] and not state["halted"]:
            raise StateError("Order intents exist without a halt; refusing to run.")
        return state

    @contextmanager
    def _intent_lock(self):
        """Serialize cooperating local writers so atomic replace cannot lose intents."""
        self._check_directory(create=True)
        lock_path = self.directory / ".state.lock"
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(lock_path, flags, 0o600)
        except OSError as exc:
            raise StateError("Safety state lock is unavailable; refusing to write.") from exc
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) & 0o077):
                raise StateError("Safety state lock owner or permissions are unsafe.")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            except OSError as exc:
                raise StateError("Safety state lock failed; refusing to write.") from exc
        finally:
            os.close(fd)

    def record_intent(self, ticker: str, quantity: str, status: str, reason: str) -> None:
        """Persist an intent before any possible submission; latch on blocked/unknown/submitted."""
        if status not in {"blocked_before_submission", "submitted", "unknown"}:
            raise ValueError("Unsupported order intent status.")
        with self._intent_lock():
            state = self.load()
            intent = {
                "id": str(uuid.uuid4()), "created_at": utc_now(), "ticker": ticker,
                "quantity": quantity, "status": status,
            }
            state["intents"].append(intent)
            state["halted"] = True
            state["reason"] = reason
            state["updated_at"] = utc_now()
            self._write(state)

    def _write(self, state: dict[str, Any]) -> None:
        self._check_directory(create=True)
        fd, temporary = tempfile.mkstemp(prefix=".state-", dir=self.directory)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, sort_keys=True, separators=(",", ":"))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            os.chmod(self.path, 0o600)
            directory_fd = os.open(self.directory, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
