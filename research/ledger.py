"""Local SQLite lifetime trial-budget guardrail."""
from __future__ import annotations
import sqlite3
from pathlib import Path
from .models import TRIAL_CAP_ASSUMPTION, ResearchError


def _reserve_trials(ledger_path: str | Path, count: int) -> int:
    """Atomically reserve trials in a local SQLite ledger; fail closed on damage."""
    path = Path(ledger_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path, timeout=30.0, isolation_level=None)
    except (OSError, sqlite3.Error) as exc:
        raise ResearchError(f"cannot open persistent trial ledger: {path}") from exc
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS trial_budget "
                   "(id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL, "
                   "cap INTEGER NOT NULL, used INTEGER NOT NULL)")
        row = db.execute("SELECT version, cap, used FROM trial_budget WHERE id = 1").fetchone()
        if row is None:
            db.execute("INSERT INTO trial_budget(id, version, cap, used) VALUES (1, 1, ?, 0)",
                       (TRIAL_CAP_ASSUMPTION,))
            version, cap, used = 1, TRIAL_CAP_ASSUMPTION, 0
        else:
            version, cap, used = row
        if (version != 1 or cap != TRIAL_CAP_ASSUMPTION or isinstance(used, bool)
                or not isinstance(used, int) or not 0 <= used <= cap):
            raise ResearchError("persistent trial ledger is invalid; refusing to continue")
        if used + count > cap:
            raise ResearchError(f"persistent trial budget exhausted: {used}/{cap} already used")
        used += count
        db.execute("UPDATE trial_budget SET used = ? WHERE id = 1", (used,))
        db.execute("COMMIT")
        return used
    except ResearchError:
        db.execute("ROLLBACK")
        raise
    except sqlite3.Error as exc:
        try:
            db.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise ResearchError("persistent trial ledger failed; refusing to continue") from exc
    finally:
        db.close()
