"""Append a record to the daily local trace file shared by multiple processes."""

import fcntl
import json
import os
from pathlib import Path

TRACE_SCHEMA_VERSION = 1


def append_trace_record(directory: Path, record: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{record['started_at'][:10]}.jsonl"
    encoded = json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8") as output:
        fcntl.flock(output.fileno(), fcntl.LOCK_EX)
        output.write(encoded)
        output.flush()
        os.fsync(output.fileno())
