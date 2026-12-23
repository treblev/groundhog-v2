import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.database import connect
from ingestion.schema import init_db
from langgraph_client.routing import extract_features, select_route
from scripts import fitness_benchmarks as fb


class BenchmarkTests(unittest.TestCase):
    start = date(2024, 12, 17)
    repeat = date(2025, 6, 30)
    definition = ("trial", "Timed circuit", "Two rounds of a fixed course", "Endurance", start)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "trial.duckdb"
        init_db(self.db)
        with connect(self.db) as con:
            fb.define(con, *self.definition)
            con.execute("""
                INSERT INTO activities (id, date, garmin_activity_id, elapsed_duration_seconds,
                                        duration_seconds, avg_hr, hr_time_in_zone_2)
                VALUES ('example', ?, 101, 500.25, 500, 123, 140)
            """, [self.start])
            con.execute("""
                INSERT INTO garmin_activity_lap_metrics (activity_id, lap_index, metric_name, value)
                VALUES ('example', 2, 'total_elapsed_time', 270.25),
                       ('example', 1, 'total_elapsed_time', 230),
                       ('example', 1, 'avg_heart_rate', 114)
            """)

    def test_replay_and_schema_migration_preserve_score(self):
        for _ in range(2):
            init_db(self.db)
            with connect(self.db) as con:
                fb.define(con, *self.definition)
                fb.record(con, "trial", self.start, garmin_id=101, recovery_drop=20, notes="Timed rests")
        with connect(self.db, read_only=True) as con:
            data = fb.report(con, "trial", self.start)
        result, = data["results"]
        self.assertEqual(result["elapsed_seconds"], 500.25)
        self.assertEqual(result["recovery_drop_bpm"], 20)
        self.assertEqual(result["avg_hr"], 123)
        self.assertEqual(result["hr_time_in_zone_2"], 140)
        self.assertEqual([lap["seconds"] for lap in result["laps"]], [230, 270.25])
        self.assertIsNone(result["seconds_saved"])
        self.assertEqual(data["next"]["scheduled_on"], self.repeat)

    def test_fixed_slot_keeps_initial_weekday_and_feeds_objective(self):
        with connect(self.db) as con:
            self.assertEqual(fb.weekly_plan(con, date(2024, 12, 9)), [])
            first, = fb.weekly_plan(con, date(2024, 12, 22))
            self.assertEqual(first["scheduled_on"], self.start)
            self.assertIsNone(first["reference_seconds"])
            fb.record(con, "trial", self.start, seconds=600)
            fb.record(con, "trial", self.repeat, seconds=540)
            self.assertEqual(fb.weekly_plan(con, date(2025, 6, 29)), [])
            june, = fb.weekly_plan(con, date(2025, 7, 1))
            self.assertEqual(june["scheduled_on"], self.repeat)
            self.assertEqual(june["reference_seconds"], 600)
            self.assertEqual(june["time_of_day"], "AM")
            upcoming, = fb.weekly_plan(con, date(2025, 12, 21))
            self.assertEqual(upcoming["protocol"], first["protocol"])
            self.assertEqual(upcoming["objective"], "Endurance")
            self.assertEqual(upcoming["reference_date"], self.repeat)
            self.assertEqual(upcoming["improvement_pct"], 10)
            self.assertEqual(len(fb.weekly_plan(con, date(2026, 6, 30))), 1)

    def test_garmin_comparison_preserves_missing_values_and_compares_laps(self):
        with connect(self.db) as con:
            con.execute("""
                INSERT INTO activities (id, date, garmin_activity_id, duration_seconds, avg_hr, hr_time_in_zone_2)
                VALUES ('again', ?, 202, 485, 120, 180)
            """, [self.repeat])
            con.execute("""
                INSERT INTO garmin_activity_lap_metrics (activity_id, lap_index, metric_name, value)
                VALUES ('again', 1, 'total_elapsed_time', 220), ('again', 2, 'total_elapsed_time', 265)
            """)
            fb.record(con, "trial", self.start, garmin_id=101)
            fb.record(con, "trial", self.repeat, garmin_id=202, recovery_drop=15)
            result = fb.report(con, "trial", self.repeat)["results"][-1]
            self.assertEqual(result["changes"], {"avg_hr": -3, "hr_time_in_zone_2": 40})
            self.assertEqual([lap["seconds_saved"] for lap in result["laps"]], [10, 5.25])

    def test_previous_and_baseline_are_independent_and_chronological(self):
        with connect(self.db) as con:
            fb.record(con, "trial", date(2025, 12, 16), seconds=480)
            fb.record(con, "trial", self.start, seconds=500)
            fb.record(con, "trial", self.repeat, seconds=450)
            fb.define(con, "other", *self.definition[1:])
            fb.record(con, "other", date(2025, 7, 1), seconds=60)
            first, second, third = fb.report(con, "trial", self.repeat)["results"]
            self.assertIsNone(first["improvement_pct"])
            self.assertEqual(second["seconds_saved"], 50)
            self.assertEqual(third["seconds_saved"], -30)
            self.assertEqual(third["seconds_saved_from_baseline"], 20)
            self.assertEqual(third["improvement_pct"], -6.67)
            self.assertIsNone(third["avg_hr"])

    def test_conflicts_and_invalid_values_leave_baseline_intact(self):
        with connect(self.db) as con:
            fb.record(con, "trial", self.start, garmin_id=101)
            fb.define(con, "other", *self.definition[1:])
            with self.assertRaises(ValueError):
                fb.define(con, "trial", "Changed", *self.definition[2:])
            with self.assertRaises(ValueError):
                fb.record(con, "other", self.start, garmin_id=101)
            with self.assertRaises(ValueError):
                fb.record(con, "trial", self.start, seconds=600)
            for args in ({}, {"seconds": 0}, {"seconds": float("nan")}, {"seconds": -1},
                         {"garmin_id": 101}, {"garmin_id": 999}, {"seconds": 60, "garmin_id": 101}):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    fb.record(con, "trial", self.repeat, **args)
            self.assertEqual(con.execute("SELECT elapsed_seconds FROM fitness_benchmark_results").fetchall(),
                             [(500.25,)])

    def test_cli_records_and_displays_prior_score(self):
        out = io.StringIO()
        with patch.object(fb, "DB_PATH", self.db), redirect_stdout(out):
            fb.main(["record", "trial", "--on", str(self.start), "--garmin-id", "101"])
            fb.main(["record", "trial", "--on", str(self.repeat), "--seconds", "490"])
            fb.main(["show", "trial"])
        self.assertIn("8:20", out.getvalue())
        self.assertIn("8:10", out.getvalue())
        self.assertIn("+2.05%", out.getvalue())
        with patch.object(fb, "DB_PATH", self.db), redirect_stdout(io.StringIO()) as stream:
            fb.main(["--json", "week", str(self.repeat)])
        self.assertEqual(json.loads(stream.getvalue())[0]["reference_seconds"], 500.25)

    def test_weekly_and_benchmark_questions_need_calendar_access(self):
        for question in ("Show my benchmark workout", "Create my weekly workout plan"):
            features = extract_features(question, [], {}, self.start)
            self.assertEqual(features.operation, "structured")
            self.assertIsNone(select_route(features, question).decision)


if __name__ == "__main__":
    unittest.main()
