from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import datetime
import fcntl
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import database, settings
import groundhog_service
from scheduler import jobs
from scheduler.history import history_path, recent_runs, status, track


class JobHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "test.duckdb"
        db = patch.object(settings, "DB_PATH", self.db)
        db.start()
        self.addCleanup(db.stop)

    def test_untracked_and_dry_run_are_read_only(self):
        with track("search.index", dry_run=True):
            pass
        self.assertEqual(recent_runs(self.db), [])
        self.assertEqual(set(status(self.db)), set(jobs.BY_NAME))
        self.assertFalse(history_path(self.db).exists())

    def test_timeout_recorded_before_any_duckdb_run(self):
        with settings.database_lock_path(self.db).open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with patch.object(groundhog_service, "DB_PATH", self.db), patch.object(
                database, "DB_LOCK_TIMEOUT_SECONDS", 0.05
            ), self.assertRaises(database.DatabaseLockTimeout):
                groundhog_service.main(["run", "weekend-crypto-prices"])
        row, = recent_runs(self.db)
        self.assertEqual(row["job"], "markets.weekend")
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["error_type"], "DatabaseLockTimeout")
        self.assertGreaterEqual(row["lock_wait_ms"], 40)
        self.assertFalse(self.db.exists())

    def test_successful_zero_and_retry_history(self):
        with self.assertRaises(RuntimeError), track("fitness.sync", occurrence="2026-12-25"):
            self.assertEqual(status(self.db)["fitness.sync"]["status"], "running")
            raise RuntimeError("sensitive payload")
        with track("fitness.sync", occurrence="2026-12-25") as result:
            result.records = 0
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            jobs.main(["history", "fitness.sync"])
        self.assertNotIn("sensitive payload", stdout.getvalue())
        success, failed = json.loads(stdout.getvalue())
        self.assertEqual((success["attempt"], failed["attempt"]), (2, 1))
        self.assertNotEqual(success["id"], failed["id"])
        self.assertEqual(success["records"], 0)
        self.assertEqual(status(self.db)["fitness.sync"]["last_success"], success["finished"])

    def test_concurrent_attempts_do_not_hold_history_lock(self):
        def record(_):
            with track("journal.review", self.db, occurrence="same"):
                pass
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(record, range(10)))
        rows = recent_runs(self.db)
        self.assertEqual(sorted(r["attempt"] for r in rows), list(range(1, 11)))
        self.assertTrue(all(r["status"] == "succeeded" for r in rows))

    def test_prior_success_does_not_hide_missing_today(self):
        with track("fitness.sync", occurrence="2026-12-24T17:00:00-07:00") as outcome:
            outcome.records = 0
        before = status(self.db, datetime.fromisoformat("2026-12-25T16:59:00-07:00"))
        after = status(self.db, datetime.fromisoformat("2026-12-25T17:01:00-07:00"))
        self.assertEqual(before["fitness.sync"]["due_status"], "succeeded")
        self.assertEqual(after["fitness.sync"]["due_status"], "unobserved")
        self.assertEqual(after["fitness.sync"]["status"], "succeeded")

    def test_process_exit_is_visible(self):
        subprocess.run([sys.executable, "-c",
                        "import os,sys\nfrom scheduler.history import track\n"
                        "with track('search.index',sys.argv[1]): os._exit(0)", str(self.db)],
                       cwd=Path(__file__).resolve().parent.parent, check=True)
        self.assertEqual(status(self.db)["search.index"]["status"], "interrupted")

    def test_run_delegates_once_without_a_shell(self):
        with patch.object(jobs.os, "execv", side_effect=SystemExit) as execute, self.assertRaises(SystemExit):
            jobs.main(["run", "fitness.progress.weekly", "--notify"])
        execute.assert_called_once_with(sys.executable, [
            sys.executable, "-u", "-m", "groundhog_service", "summarize",
            "activity", "--period", "weekly", "--notify",
        ])
