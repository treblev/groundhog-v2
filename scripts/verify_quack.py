"""Exercise the application connector using a disposable remote table."""

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.database import connect
from config.quack import QuackConnection
from config.settings import DB_BACKEND, DB_PATH


def verify_quack() -> None:
    if DB_BACKEND != "quack" or str(DB_PATH) == ":memory:":
        raise RuntimeError("Set GROUNDHOG_DB_BACKEND=quack and a file-backed GROUNDHOG_DB_PATH.")

    table = f"groundhog_quack_probe_{uuid.uuid4().hex}"
    with connect(DB_PATH) as writer:
        if not isinstance(writer, QuackConnection):
            raise RuntimeError("Expected a Quack session.")
        if not writer.execute("SELECT 1 FROM stock_watchlist LIMIT 1").fetchone():
            raise RuntimeError("Remote stock_watchlist is empty.")
        writer.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, marker VARCHAR)")
        try:
            writer.execute("BEGIN")
            try:
                writer.executemany(
                    f"INSERT INTO {table} VALUES (?, ?) ON CONFLICT (id) DO UPDATE SET marker=excluded.marker",
                    [(1, "first"), (1, "committed")],
                )
            except Exception:
                writer.execute("ROLLBACK")
                raise
            writer.execute("COMMIT")
            writer.execute("BEGIN")
            try:
                writer.execute(f"UPDATE {table} SET marker = ?", ["rolled back"])
                if writer.execute(f"SELECT marker FROM {table}").fetchall() != [("rolled back",)]:
                    raise RuntimeError("The writer could not see its update.")
            finally:
                writer.execute("ROLLBACK")
            with connect(DB_PATH, read_only=True) as reader:
                if reader.execute(f"SELECT marker FROM {table} WHERE id = ?", [1]).fetchall() != [("committed",)]:
                    raise RuntimeError("A second session did not see the committed value.")
        finally:
            writer.execute(f"DROP TABLE IF EXISTS {table}")
        if writer.execute("SELECT 1 FROM duckdb_tables() WHERE table_name = ?", [table]).fetchone():
            raise RuntimeError("Probe table cleanup failed.")


if __name__ == "__main__":
    verify_quack()
    print("Quack read, upsert, commit, rollback, second session and cleanup passed.")
