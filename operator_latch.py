"""Persistent, process-shared operator stop signal (POSIX only).

This is a one-way veto signal for cooperating local processes. It is not an
order gate, broker control, authorization, or protection against a process that
does not check it. There is deliberately no API to clear/unlatch it.
"""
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
from typing import Any, Iterator


class LatchError(RuntimeError):
    """The stop signal cannot be safely read or written."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


class OperatorLatch:
    """Atomic, cross-process sticky stop marker stored in a private directory.

    Missing state means only that this *veto signal* has not been set. It must
    never be interpreted as trading authorization. Unsafe or corrupt state
    makes :meth:`must_stop` return True.
    """

    VERSION = 1
    MAX_EVENTS = 10_000
    MAX_REASON_LENGTH = 500
    MAX_STATE_BYTES = 8 * 1024 * 1024

    def __init__(self, directory: str | os.PathLike[str]):
        self.directory = Path(directory).expanduser()
        self.state_path = self.directory / "operator-latch.json"
        self.lock_path = self.directory / ".operator-latch.lock"

    def _ensure_directory(self, create: bool = False) -> bool:
        try:
            if not self.directory.exists():
                if not create:
                    return False
                self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.chmod(self.directory, 0o700)
            info = self.directory.lstat()
        except OSError as exc:
            raise LatchError("Cannot inspect operator-latch directory safely.") from exc
        if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise LatchError("Operator-latch directory must be a real directory.")
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise LatchError("Operator-latch directory must be user-owned with mode 0700.")
        return True

    @contextmanager
    def _locked(self, create: bool) -> Iterator[bool]:
        exists = self._ensure_directory(create=create)
        if not exists:
            yield False
            return
        fd = -1
        try:
            flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(self.lock_path, flags, 0o600)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise LatchError("Operator-latch lock file must be user-owned, regular, and mode 0600.")
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield True
        except LatchError:
            raise
        except OSError as exc:
            raise LatchError("Operator-latch lock is unavailable; stop required.") from exc
        finally:
            if fd >= 0:
                os.close(fd)

    def _read_unlocked(self) -> dict[str, Any]:
        try:
            info = self.state_path.lstat()
        except FileNotFoundError:
            return {"version": self.VERSION, "latched": False, "events": []}
        except OSError as exc:
            raise LatchError("Cannot inspect operator-latch state; stop required.") from exc
        if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            raise LatchError("Operator-latch state must be a regular, non-symlink file.")
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise LatchError("Operator-latch state must be user-owned with mode 0600.")
        if info.st_size > self.MAX_STATE_BYTES:
            raise LatchError("Operator-latch state exceeds the size limit; stop required.")
        fd = -1
        try:
            fd = os.open(self.state_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            opened = os.fstat(fd)
            if (not stat.S_ISREG(opened.st_mode) or opened.st_uid != os.getuid()
                    or stat.S_IMODE(opened.st_mode) != 0o600):
                raise LatchError("Opened operator-latch state has unsafe ownership or permissions.")
            if opened.st_size > self.MAX_STATE_BYTES:
                raise LatchError("Opened operator-latch state exceeds the size limit; stop required.")
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                raw_state = handle.read(self.MAX_STATE_BYTES + 1)
                if len(raw_state) > self.MAX_STATE_BYTES:
                    raise LatchError("Operator-latch state exceeds the size limit; stop required.")
                state = json.loads(raw_state.decode("utf-8"))
        except LatchError:
            raise
        except (OSError, ValueError) as exc:
            raise LatchError("Operator-latch state is unreadable or corrupt; stop required.") from exc
        finally:
            if fd >= 0:
                os.close(fd)
        if (not isinstance(state, dict) or set(state) != {"version", "latched", "events"}
                or type(state.get("version")) is not int or state.get("version") != self.VERSION
                or state.get("latched") is not True
                or not isinstance(state.get("events"), list) or not state["events"]
                or len(state["events"]) > self.MAX_EVENTS):
            raise LatchError("Operator-latch schema is invalid; stop required.")
        for event in state["events"]:
            if (not isinstance(event, dict) or set(event) != {"id", "at", "reason"}
                    or not isinstance(event.get("id"), str) or not event["id"]
                    or not isinstance(event.get("at"), str) or not event["at"]
                    or not isinstance(event.get("reason"), str) or not event["reason"]
                    or len(event["reason"]) > self.MAX_REASON_LENGTH):
                raise LatchError("Operator-latch event is malformed; stop required.")
        return state

    def load(self) -> dict[str, Any]:
        """Read a defensive copy; corrupt or unsafe state raises LatchError."""
        # Materialize the private directory before taking the lock so concurrent
        # first readers and a first latch share one lock inode.
        with self._locked(create=True):
            return self._read_unlocked()

    def must_stop(self) -> bool:
        """Return True for a latch or any state/lock failure; never authorize."""
        try:
            return bool(self.load()["latched"])
        except Exception:
            # Unexpected local failures are also a veto, not permission to proceed.
            return True

    def latch(self, reason: str) -> dict[str, Any]:
        """Persist a sticky stop event under an inter-process exclusive lock."""
        if (not isinstance(reason, str) or not reason.strip()
                or len(reason.strip()) > self.MAX_REASON_LENGTH):
            raise ValueError("reason must be non-empty text of at most 500 characters.")
        cleaned = reason.strip()
        with self._locked(create=True):
            state = self._read_unlocked()
            if len(state["events"]) >= self.MAX_EVENTS:
                raise LatchError("Operator-latch event capacity reached; stop required.")
            state["events"].append({"id": str(uuid.uuid4()), "at": _now(), "reason": cleaned})
            state["latched"] = True
            self._atomic_write(state)
            return state

    def _atomic_write(self, state: dict[str, Any]) -> None:
        try:
            payload = (json.dumps(state, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        except (TypeError, ValueError, UnicodeError, OverflowError) as exc:
            raise LatchError("Could not serialize operator stop state safely.") from exc
        if len(payload) > self.MAX_STATE_BYTES:
            raise LatchError("Operator-latch state would exceed the size limit; stop required.")

        fd = -1
        temporary: str | None = None
        try:
            fd, temporary = tempfile.mkstemp(prefix=".operator-latch-", dir=self.directory)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.state_path)
            temporary = None
            directory_fd = os.open(self.directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except (OSError, ValueError, TypeError) as exc:
            raise LatchError("Could not durably persist operator stop; stop required.") from exc
        finally:
            if fd >= 0:
                os.close(fd)
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
