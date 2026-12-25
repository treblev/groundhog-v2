from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.runs import startup_failure_path
from config.database import connect
import groundhog_service
from ingestion.schema import init_db
from scripts import production_health as health


class ProductionHealthTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.duckdb"
        init_db(self.path)
        self.now = datetime(2026, 12, 24, 17, 20)
        self.units = {name: {"ActiveState": "active"} for name in (*health.SERVICES, health.TIMER)}
        self.units[health.CRYPTO] = {"ActiveState": "inactive", "Result": "success"}
        self.units[health.TIMER] = {"ActiveState":"inactive"}

        def millis(value):
            return int(value.replace(tzinfo=health.PHOENIX).timestamp() * 1000)

        self.jobs = {name: {"enabled": True, "state": {
            "lastRunStatus": "ok", "lastRunAtMs": millis(self.now),
            "nextRunAtMs": millis(datetime(2026, 12, 25, 17)),
        }} for name in health.JOBS}
        self.jobs["groundhog-daily-ingestion"]["state"]["lastRunAtMs"] = millis(self.now.replace(minute=0))
        self.jobs["groundhog-fitness-reports"]["state"]["lastRunAtMs"] = millis(datetime(2026, 12, 24, 18))
        with connect(self.path) as con:
            con.execute("""
                INSERT INTO agent_runs (id, job_name, started_at, finished_at, status)
                VALUES ('a', 'daily_stocks', '2026-12-24 17:00:01', '2026-12-24 17:01', 'succeeded'),
                       ('b', 'weekend_crypto_prices', '2026-12-20 17:00:22', '2026-12-20 17:01', 'succeeded')
            """)
            con.execute("INSERT INTO stock_watchlist (ticker, date) VALUES ('ABC', '2026-12-24'), ('BTC-USD', '2026-12-24')")
            con.execute("INSERT INTO stock_signals (id, ticker, date, timeframe) VALUES ('signal', 'ABC', '2026-12-24', 'daily')")

    def problems(self):
        with patch.object(health, "DB_PATH", self.path), connect(self.path, read_only=True) as con:
            return health.report(self.now, self.jobs, self.units, con)["problems"]

    def test_successful_oneshot_and_market_holiday(self):
        self.assertEqual(self.problems(), [])
        self.now = datetime(2026, 12, 25, 17, 2)
        for name in ("groundhog-outbox-telegram", "groundhog-playmetrics-reminder"):
            self.jobs[name]["state"]["lastRunAtMs"] = int(
                self.now.replace(tzinfo=health.PHOENIX).timestamp() * 1000
            )
        self.assertEqual(self.problems(), [])
        self.assertEqual(health.market_day(self.now.date()).isoformat(), "2026-12-24")

    def test_monthly_and_weekly_due_times(self):
        self.assertEqual(
            health.last_due(datetime(2027, 1, 1, 18, 9), *health.JOBS["groundhog-fitness-reports"]),
            datetime(2027, 1, 1, 18),
        )
        self.jobs["groundhog-fitness-reports"]["state"]["lastRunAtMs"] = None
        self.assertEqual(self.problems(), ["groundhog-fitness-reports: missed scheduled start"])

    def test_missed_start_failed_process_and_stale_data_in_one_report(self):
        self.jobs["groundhog-daily-ingestion"]["state"]["lastRunAtMs"] = None
        self.units["groundhog-media-worker.service"] = {"ActiveState": "failed", "Result": "exit-code", "ExecMainStatus": "1"}
        with connect(self.path) as con:
            con.execute("UPDATE stock_signals SET date = '2026-12-23'")
        problems = self.problems()
        self.assertIn("groundhog-daily-ingestion: missed scheduled start", problems)
        self.assertIn("groundhog-media-worker.service: inactive or failed", problems)
        self.assertIn("equity signals: stale output, expected at least 2026-12-24", problems)

    def test_trigger_without_run_record_even_with_fresh_prices(self):
        with connect(self.path) as con:
            con.execute("DELETE FROM agent_runs WHERE job_name = 'daily_stocks'")
        self.assertEqual(self.problems(), ["daily_stocks: trigger without a run record"])

    def test_last_legacy_weekend_launch_is_preserved(self):
        self.units[health.TIMER]["LastTriggerUSec"] = "Sun 2026-12-20 17:00:21 MST"
        with connect(self.path) as con:
            con.execute("DELETE FROM agent_runs WHERE job_name = 'weekend_crypto_prices'")
        self.assertEqual(self.problems(), ["weekend_crypto_prices: trigger without a run record"])

    def test_retired_timer_preserves_process_failure(self):
        self.units[health.CRYPTO].update(ExecMainStartTimestamp="Sun 2026-12-20 17:00:21 MST",
                                         Result="exit-code")
        with connect(self.path) as con:
            con.execute("DELETE FROM agent_runs WHERE job_name = 'weekend_crypto_prices'")
        self.assertEqual(self.problems(), [
            "weekend_crypto_prices: previous timer launched but process failed before recording a run"
        ])

    def test_startup_failure_survives_database_error_and_is_superseded(self):
        with patch.object(groundhog_service, "DB_PATH", self.path), patch.object(
            groundhog_service, "init_db", side_effect=TimeoutError("private detail")
        ):
            with self.assertRaises(TimeoutError):
                groundhog_service.run_weekend_crypto_prices()
        path = startup_failure_path(self.path, "weekend_crypto_prices")
        failure = json.loads(path.read_text())
        self.assertEqual(set(failure), {"error_type", "at"})
        self.assertEqual(failure["error_type"], "TimeoutError")
        with patch.object(health, "DB_PATH", self.path):
            self.assertIsNotNone(health.startup_failure("weekend_crypto_prices", datetime.min, None))
            self.assertIsNone(health.startup_failure("weekend_crypto_prices", datetime.min, datetime.max))
