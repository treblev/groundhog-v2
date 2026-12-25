"""Durable lifecycle records for Groundhog jobs."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
from zoneinfo import ZoneInfo

import duckdb


def start_run(con: duckdb.DuckDBPyConnection, job_name: str) -> str:
    """Create a running job record and return its ID."""
    run_id = str(uuid4())
    con.execute(
        """
        INSERT INTO agent_runs (id, job_name, status)
        VALUES (?, ?, 'running')
        """,
        [run_id, job_name],
    )
    return run_id


def finish_run(
    con: duckdb.DuckDBPyConnection,
    run_id: str,
    status: str,
    error_text: str | None = None,
) -> None:
    """Finalize a running job record as succeeded or failed."""
    if status not in {"succeeded", "failed"}:
        raise ValueError("Run status must be 'succeeded' or 'failed'.")

    con.execute(
        """
        UPDATE agent_runs
        SET status = ?, finished_at = CURRENT_TIMESTAMP, error_text = ?
        WHERE id = ? AND status = 'running'
        """,
        [status, error_text, run_id],
    )

def startup_failure_path(db_path: Path, job_name: str) -> Path:
    return db_path.with_name(f"{db_path.name}.{job_name}.startup.json")


def record_start_failure(db_path: Path, job_name: str, error: Exception) -> None:
    """Keep one sanitized failure per job even when the database cannot open."""
    path = startup_failure_path(db_path, job_name)
    record = {
        "at": datetime.now(ZoneInfo("America/Phoenix")).isoformat(),
        "error_type": type(error).__name__,
    }
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        json.dump(record, output)
    Path(output.name).replace(path)
