from datetime import datetime
from pathlib import Path
import tempfile
import unittest

from chart_app.operations import snapshot
from ingestion.schema import init_db
from scheduler.history import PHOENIX, track


class OperationsTests(unittest.TestCase):
    def test_idle_missing_and_safe_history(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "demo.duckdb"
            init_db(path)
            with track("media.process", path, occurrence="private-upload-id") as run:
                run.records = 0
            data = snapshot(path, datetime(2026, 12, 25, 18, tzinfo=PHOENIX))
            jobs = {row["name"]: row for row in data["jobs"]}
            self.assertEqual(len(jobs), 10)
            self.assertEqual(jobs["media.process"]["history"][0]["records"], 0)
            self.assertNotIn("private-upload-id", str(data))
            self.assertEqual(jobs["markets.weekend"]["next"][:16], "2026-12-26T17:00")
            self.assertEqual(jobs["markets.daily"]["next"][:16], "2026-12-28T17:00")
            self.assertTrue(all(d["stale"] for d in data["datasets"]))
