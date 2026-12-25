"""Short transactions in a local SQLite file independent of DuckDB's writer lock."""
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
import os
from pathlib import Path
import sqlite3
import sys
from time import monotonic
from uuid import uuid4
from zoneinfo import ZoneInfo

from scheduler.jobs import BY_NAME

PHOENIX = ZoneInfo("America/Phoenix")


def history_path(db_path):
    return Path(db_path).resolve().with_suffix(".jobs.sqlite")


@dataclass
class Outcome:
    status: str = "succeeded"
    records: int | None = None
    error_type: str | None = None
    lock_wait_ms: int = 0

    def failed(self, reason):
        self.status = "failed"
        self.error_type = reason


_active = ContextVar("groundhog_job", default=None)


def add_lock_wait(seconds):
    outcome = _active.get()
    if outcome is not None:
        outcome.lock_wait_ms += round(seconds * 1000)


def _begin(path, run_id, job, started, occurrence):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("""CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, job TEXT NOT NULL, occurrence TEXT NOT NULL,
            attempt INTEGER NOT NULL, pid INTEGER NOT NULL, started TEXT NOT NULL,
            finished TEXT, elapsed_ms INTEGER, status TEXT NOT NULL, records INTEGER,
            error_type TEXT, lock_wait_ms INTEGER, UNIQUE(job, occurrence, attempt))""")
        con.execute("CREATE INDEX IF NOT EXISTS job_started ON runs(job, started DESC)")
        if job == "notifications.deliver":
            # Idle polls run every 30 seconds. Retain two weeks of empty successes.
            con.execute("""DELETE FROM runs WHERE job=? AND started < ?
                           AND status='succeeded' AND records=0""",
                        (job, (started - timedelta(days=14)).isoformat()))
        con.execute("""INSERT INTO runs(id, job, occurrence, attempt, pid, started, status)
            SELECT ?, ?, ?, coalesce(max(attempt), 0) + 1, ?, ?, 'running'
            FROM runs WHERE job = ? AND occurrence = ?""",
            (run_id, job, occurrence, os.getpid(), started.isoformat(), job, occurrence))


@contextmanager
def track(job, db_path=None, *, occurrence=None, dry_run=False):
    """Record an attempt independently of data writes. Never retry a side effect here."""
    result = Outcome()
    if dry_run:
        yield result
        return
    if db_path is None:
        from config.settings import DB_PATH
        db_path = DB_PATH
    path = history_path(db_path)
    started = datetime.now(PHOENIX)
    run_id = uuid4().hex
    start_clock = monotonic()
    occurrence = occurrence or (BY_NAME[job].due(started) or started).isoformat()
    try:
        _begin(path, run_id, job, started, occurrence)
    except (OSError, sqlite3.Error) as error:
        print(f"Job history unavailable for {job}: {type(error).__name__}", file=sys.stderr)
        yield result
        return
    token = _active.set(result)
    try:
        yield result
    except BaseException as error:
        result.failed(type(error).__name__)
        raise
    finally:
        _active.reset(token)
        try:
            with closing(sqlite3.connect(path)) as con, con:
                con.execute("""UPDATE runs SET finished=?, elapsed_ms=?, status=?, records=?,
                    error_type=?, lock_wait_ms=? WHERE id=?""", (datetime.now(PHOENIX).isoformat(),
                    round((monotonic() - start_clock) * 1000), result.status,
                    result.records, result.error_type, result.lock_wait_ms, run_id))
        except (OSError, sqlite3.Error) as error:
            print(f"Could not finish job history for {job}: {type(error).__name__}", file=sys.stderr)


def _read(db_path, query, params=()):
    path = history_path(db_path)
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'").fetchone():
            return []
        rows = [dict(row) for row in con.execute(query, params)]
    for row in rows:
        if row["status"] == "running":
            try:
                os.kill(row["pid"], 0)
            except ProcessLookupError:
                row["status"] = "interrupted"
            except PermissionError:
                pass
    return rows


def recent_runs(db_path, job=None, limit=20):
    if job:
        return _read(db_path, "SELECT * FROM runs WHERE job=? ORDER BY started DESC LIMIT ?", (job, limit))
    return _read(db_path, "SELECT * FROM runs ORDER BY started DESC LIMIT ?", (limit,))


def status(db_path, now=None):
    rows = _read(db_path, """
        SELECT r.*, (SELECT max(finished) FROM runs s
                     WHERE s.job=r.job AND s.status='succeeded') AS last_success
        FROM runs r WHERE r.rowid IN (SELECT max(rowid) FROM runs GROUP BY job)
    """)
    latest = {row["job"]: row for row in rows}
    now = now or datetime.now(PHOENIX)
    for name, job in BY_NAME.items():
        row = latest.setdefault(name, {"status": "untracked"})
        due = job.due(now)
        if due is not None:
            row["last_due"] = due.isoformat()
            attempts = _read(db_path, """SELECT status, pid FROM runs
                WHERE job=? AND occurrence=? ORDER BY attempt DESC LIMIT 1""",
                (name, due.isoformat()))
            row["due_status"] = attempts[0]["status"] if attempts else "unobserved"
    return latest
