import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from chart_app.server import create_app
from chart_app.weekly_workout import load_portal_plan, portal_week, render_portal_page
from agent.weekly_workouts import render, render_morning_message
from scripts.weekly_workout_morning import morning_workout
from config.database import connect
from ingestion.schema import init_db


class WeeklyWorkoutPortalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'portal.duckdb'
        init_db(self.db)
        self.plan = {
            'week_start': '2025-01-06',
            'weekly_focus': 'General fitness.',
            'limitations': 'No completion data is tracked.',
            'days': [],
        }
        with connect(self.db) as con:
            con.execute('''INSERT INTO weekly_workout_plans (week_start, principles_hash, plan, model_name)
                           VALUES (?, ?, ?, ?)''',
                        [date(2025, 1, 6), 'hash', json.dumps(self.plan), 'test-model'])

    def test_sunday_and_monday_show_the_coming_or_current_plan(self):
        tz = ZoneInfo('America/Phoenix')
        sunday = datetime(2025, 1, 5, 20, 0, tzinfo=tz)
        monday = datetime(2025, 1, 6, 5, 30, tzinfo=tz)
        self.assertEqual(portal_week(sunday.date()), date(2025, 1, 6))
        self.assertEqual(portal_week(monday.date()), date(2025, 1, 6))
        self.assertEqual(load_portal_plan(db_path=self.db, now=sunday)[1], self.plan)

    def test_portal_uses_the_same_rendered_plan_text(self):
        page = render_portal_page(db_path=self.db,
                                  now=datetime(2025, 1, 5, 20, 0, tzinfo=ZoneInfo('America/Phoenix')))
        self.assertIn(render(self.plan), page)
        self.assertIn('Weekly workout', page)

    def test_saved_interval_protocol_matches_morning_reader(self):
        day = {'date': '2025-01-06', 'kind': 'fitness', 'title': 'Intervals',
               'format_type': 'intervals', 'format_label': 'incorrect', 'rounds': 2,
               'work_seconds': 30, 'rest_seconds': 10, 'between_round_rest_seconds': 15,
               'warmup_minutes': 5, 'cooldown_minutes': 5,
               'cardio': {'amount': 20, 'unit': 'seconds', 'mode': 'bike'},
               'movements': [{'name': 'Squats', 'reps': 5, 'hard': True, 'swap': 'chair squat'}],
               'effort': 'Controlled', 'warmup': 'Warm up', 'cooldown': 'Cool down', 'sources': []}
        self.plan['days'] = [day]
        with connect(self.db) as con:
            con.execute('UPDATE weekly_workout_plans SET plan = ?', [json.dumps(self.plan)])
        page = render_portal_page(db_path=self.db,
                                  now=datetime(2025, 1, 6, 5, 30, tzinfo=ZoneInfo('America/Phoenix')))
        morning = morning_workout(date(2025, 1, 6), db_path=self.db)
        self.assertEqual(morning, render_morning_message(self.plan, date(2025, 1, 6)))
        self.assertIn(morning, page)
        self.assertIn('15 seconds extra rest', morning)
        self.assertNotIn('incorrect', page)
        self.assertEqual(load_portal_plan(db_path=self.db, now=datetime(2025, 1, 6, tzinfo=ZoneInfo('America/Phoenix')))[1], self.plan)

    def test_missing_plan_is_reported_without_generating(self):
        _, plan = load_portal_plan(db_path=self.db,
                                   now=datetime(2025, 1, 12, 20, 0, tzinfo=ZoneInfo('America/Phoenix')))
        self.assertIsNone(plan)

    def test_portal_route_is_readable_over_the_existing_local_app(self):
        with TestClient(create_app(), base_url='http://localhost', client=('127.0.0.1', 50000)) as client:
            response = client.get('/groundhog/tradingview/weekly-workout')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Weekly workout', response.text)


if __name__ == '__main__':
    unittest.main()
