import hashlib
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
import re

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import weekly_workouts as w
from agent.semantic_search import sync_workout_embeddings
from config.database import connect
from ingestion.schema import init_db
from scripts.fitness_benchmarks import define
from scripts.weekly_workouts import resolve_week


def embed(texts):
    return [[1., 1., 1.] for _ in texts]


class WeeklyWorkoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.db = self.folder / 'test.duckdb'
        self.day = date(2025, 1, 6)
        (self.folder / '2025.md').write_text('# Annual principles\nOverall fitness. Quality, balance and consistency.')
        init_db(self.db)
        with connect(self.db) as c:
            for n in range(12):
                for group, text in [('A', '10 DB goblet squats\n10 DB push press'),
                                    ('B', '10 DB deadlift\n10 DB bent over rows')]:
                    c.execute('INSERT INTO workouts (id,date,name,description) VALUES (?,?,?,?)',
                              [f'{group}{n}', date(2024, 2, n+1), 'Circuit', 'Fitness\n'+text])
            for key, text in [('bad', 'Fitness\n10 DB snatches\n10 push-ups'),
                              ('wrong', 'Performance\n10 DB deadlift\n10 DB rows'),
                              ('stale', 'Fitness\n10 KB DL\n10 KB gorilla rows')]:
                c.execute('INSERT INTO workouts (id,date,name,description) VALUES (?, ?, ?, ?)',
                          [key,date(2024,1,1),'Circuit',text])
        sync_workout_embeddings(self.db, embedder=embed)
        with connect(self.db) as c:
            c.execute("UPDATE workouts SET description = description || ' changed' WHERE id='stale'")

    def generate(self, day=None, **kwargs):
        return w.generate(day or self.day, db_path=self.db, folder=self.folder, embedder=embed,
                          sync=False, generator=self.fake_generator, model_name='test-model', **kwargs)

    @staticmethod
    def fake_generator(prompt):
        match = re.search(r'week of (\d{4}-\d{2}-\d{2})', prompt)
        week = date.fromisoformat(match.group(1)) if match else date(2025, 1, 6)
        if week.isocalendar().week % 2:
            monday = [
                {'name': 'Goblet squat', 'pattern': 'squat', 'reps': 10, 'hard': True, 'swap': 'sit-to-stand'},
                {'name': 'Dumbbell floor press', 'pattern': 'push', 'reps': 10, 'hard': False, 'swap': None},
            ]
            friday = [
                {'name': 'Dumbbell deadlift', 'pattern': 'hinge', 'reps': 10, 'hard': True, 'swap': 'bodyweight hinge'},
                {'name': 'Dumbbell bent-over row', 'pattern': 'pull', 'reps': 10, 'hard': False, 'swap': None},
                {'name': 'Sit-up', 'pattern': 'core', 'reps': 10, 'hard': False, 'swap': None},
            ]
        else:
            monday = [
                {'name': 'Reverse lunge', 'pattern': 'squat', 'reps': 8, 'hard': True, 'swap': 'short-range lunge'},
                {'name': 'Push-up', 'pattern': 'push', 'reps': 10, 'hard': False, 'swap': None},
            ]
            friday = [
                {'name': 'Kettlebell deadlift', 'pattern': 'hinge', 'reps': 10, 'hard': True, 'swap': 'bodyweight hinge'},
                {'name': 'Kettlebell gorilla row', 'pattern': 'pull', 'reps': 10, 'hard': False, 'swap': None},
                {'name': 'V-up', 'pattern': 'core', 'reps': 10, 'hard': False, 'swap': None},
            ]
        common = {'cardio': {'mode': 'run', 'amount': 200, 'unit': 'meters'},
                  'effort': '7/10, leave 2–3 reps in reserve.'}
        return {
            'monday': {'title': 'Monday conditioning', 'format_type': 'amrap', 'format_label': '35-minute AMRAP',
                       'rounds': None, 'interval_minutes': None, 'work_seconds': None, 'rest_seconds': None,
                       'between_round_rest_seconds': None, 'movements': monday, **common},
            'friday': {'title': 'Friday intervals', 'format_type': 'every_x_minutes', 'format_label': 'Every 5 minutes for 7 rounds',
                       'rounds': 7, 'interval_minutes': 5, 'work_seconds': None, 'rest_seconds': None,
                       'between_round_rest_seconds': None, 'movements': friday, **common},
        }

    def test_source_filter_is_applied_to_each_section(self):
        cases = (
            (
                'Fitness\n10 DB rows and push-ups\n\nHYROX\n10 DB snatches',
                ['Fitness'],
                ['10 DB rows and push-ups'],
            ),
            (
                'Fitness\n10 DB snatches and V-ups',
                [],
                [],
            ),
            (
                'Fitness + Performance\n400 m run, lunges, step-ups',
                ['Fitness + Performance'],
                ['400 m run, lunges, step-ups'],
            ),
            (
                'Fitness + Performance\nClosed',
                [],
                [],
            ),
            (
                'Fitness\nGym closed for a community event',
                [],
                [],
            ),
        )
        for description, labels, bodies in cases:
            with self.subTest(description=description):
                sections = w.eligible_fitness_sections(description)
                self.assertEqual([section['section_label'] for section in sections], labels)
                self.assertEqual([section['content'].splitlines()[1:] for section in sections],
                                 [[body] for body in bodies])

    def test_prompt_sends_source_sections_but_not_prior_movement_names(self):
        prompt = w.workout_prompt(
            self.day,
            {'monday': [{'text': 'Fitness\n10 DB rows and push-ups'}]},
        )
        self.assertIn('Fitness\\n10 DB rows and push-ups', prompt)
        self.assertIn('intervals uses integer rounds', prompt)
        self.assertIn('Never use seconds for running or rowing.', prompt)
        self.assertNotIn('Goblet squat', prompt)
        self.assertNotIn('Previous week movements to avoid:', prompt)

    def test_openclaw_adapter_uses_gateway_and_omits_api_key(self):
        import os
        import subprocess

        result_json = {'days': [{'kind': 'fitness', 'title': 'Example'}]}
        response = {'status': 'ok', 'result': {'payloads': [{'text': json.dumps(result_json)}]}}
        completed = subprocess.CompletedProcess(['openclaw'], 0, json.dumps(response), '')
        with patch.object(w.shutil, 'which', return_value='/usr/bin/openclaw'), \
             patch.object(w.subprocess, 'run', return_value=completed) as run, \
             patch.dict(os.environ, {'OPENAI_API_KEY': 'unused-api-key'}):
            plan = w.call_openclaw('private workout text', model='openai/test-luna')
        self.assertEqual(plan, result_json)
        command = run.call_args.args[0]
        self.assertIn('--model', command)
        self.assertIn('openai/test-luna', command)
        self.assertNotIn('--local', command)
        self.assertNotIn('--code-mode', command)
        self.assertEqual(run.call_args.kwargs['input'], 'private workout text')
        self.assertNotIn('OPENAI_API_KEY', run.call_args.kwargs['env'])

    def test_openclaw_quota_error_is_actionable(self):
        import json as json_module
        import subprocess

        response = {
            'ok': False, 'status': 'error',
            'error': {'type': 'api_error', 'code': 'credit_balance_exhausted'},
        }
        completed = subprocess.CompletedProcess(['openclaw'], 1, json_module.dumps(response), '')
        with patch.object(w.shutil, 'which', return_value='/usr/bin/openclaw'), \
             patch.object(w.subprocess, 'run', return_value=completed):
            with self.assertRaisesRegex(RuntimeError, 'OpenClaw OpenAI API-key route has no credits'):
                w.call_openclaw('generic', model='openai/test-luna')

    def test_next_week_calculation_works_on_sunday(self):
        self.assertEqual(resolve_week(today=date(2026, 12, 27), next_week=True), date(2026, 12, 28))
        self.assertEqual(resolve_week(today=date(2026, 12, 27), current_week=True), date(2026, 12, 21))

    def test_sources_balance_wall_addons_and_repeat_save(self):
        plan = self.generate()
        fitness = [d for d in plan['days'] if d['kind']=='fitness']
        self.assertEqual([d['date'] for d in fitness], ['2025-01-06','2025-01-10'])
        self.assertEqual({ex['pattern'] for d in fitness for ex in d['movements']}, {'squat','push','hinge','pull','core'})
        self.assertEqual([d['total_minutes'] for d in fitness], [45,45])
        ids = [{s['source_id'] for s in d['sources']} for d in fitness]
        self.assertFalse(ids[0] & ids[1])
        self.assertFalse(set.union(*ids) & {'bad','wrong','stale'})
        supplements = [d for d in plan['days'] if d['kind']=='supplement']
        self.assertEqual([date.fromisoformat(d['date']).weekday() for d in supplements], [1,3,5])
        self.assertEqual([d['total_minutes'] for d in supplements], [14,14,14])
        self.assertTrue(all(d['own_workout'] for d in supplements[:2]))
        self.assertIsNone(supplements[-1]['own_workout'])
        self.assertIn('Source:', w.render(plan))
        with connect(self.db, read_only=True) as c:
            rows = c.execute('''SELECT e.event_type, e.payload, o.status FROM events e
                                JOIN outbox o ON o.event_id = e.id''').fetchall()
        self.assertEqual(rows, [])
        with patch.object(w, 'embed_texts', side_effect=AssertionError('unexpected model call')):
            cached = w.generate(self.day, db_path=self.db, folder=self.folder,
                                embedder=lambda _: self.fail('cached plan must avoid embedding'))
        self.assertEqual(cached, plan)
        self.assertEqual(w.load(self.day+timedelta(days=3), self.db), plan)
        init_db(self.db)
        self.assertEqual(self.generate(),plan)

    def test_cached_plan_discards_legacy_weekly_delivery(self):
        from agent.events import event_id_for, record_event
        from agent.outbox import enqueue_event
        self.generate()
        with connect(self.db) as con:
            for kind in ('weekly_workout_plan_ready', 'weekly_workout_plan_failed'):
                key = f'{kind}:legacy'
                record_event(con, kind, 'test', 'weekly_workout_plan', str(self.day),
                             {'message': 'legacy message'}, key)
                enqueue_event(con, event_id_for(key))
        self.generate()
        with connect(self.db, read_only=True) as con:
            statuses = con.execute('SELECT status FROM outbox').fetchall()
        self.assertEqual(statuses, [('discarded',), ('discarded',)])

    def test_morning_reads_only_today_without_queueing(self):
        from scripts.weekly_workout_morning import morning_workout
        plan = self.generate()
        message = morning_workout(self.day, db_path=self.db)
        self.assertEqual(message, w.render_morning_message(plan, self.day))
        self.assertNotIn('2025-01-10', message)
        self.assertIn('Wall squats', morning_workout(self.day + timedelta(days=1), db_path=self.db))
        self.assertIsNone(morning_workout(self.day + timedelta(days=2), db_path=self.db))
        self.assertIsNone(morning_workout(self.day + timedelta(days=6), db_path=self.db))
        with connect(self.db, read_only=True) as con:
            self.assertEqual(con.execute('SELECT count(*) FROM outbox').fetchone()[0], 0)

    def test_morning_missing_plan_and_rest_days(self):
        from scripts.weekly_workout_morning import morning_workout
        self.assertIn('No workout plan', morning_workout(self.day, db_path=self.db))
        self.assertIn('Wall squats', morning_workout(self.day + timedelta(days=1), db_path=self.db))
        self.assertIsNone(morning_workout(self.day + timedelta(days=2), db_path=self.db))
        self.assertIsNone(morning_workout(self.day + timedelta(days=6), db_path=self.db))

    def test_recent_sources_are_not_repeated(self):
        first = self.generate()
        second = self.generate(self.day+timedelta(days=7))
        ids = lambda p: {s['source_id'] for d in p['days'] for s in d.get('sources',[])}
        self.assertFalse(ids(first) & ids(second))

    def test_unavailable_current_sources_fail_without_partial_save(self):
        with connect(self.db) as c:
            c.execute("DELETE FROM semantic_chunks WHERE domain='workout'")
        with self.assertRaisesRegex(ValueError, 'No eligible Fitness source'):
            self.generate()
        with connect(self.db,read_only=True) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM weekly_workout_plans').fetchone(), (0,))

    def test_benchmark_moved_to_tuesday_replaces_monday_only(self):
        from scripts.weekly_workout_morning import morning_workout

        with connect(self.db) as c:
            define(c,'example','Assessment','Fixed test protocol','Endurance',self.day+timedelta(days=1))
        plan = self.generate()
        main = [d for d in plan['days'] if d['kind'] in ('fitness','benchmark')]
        self.assertEqual([d['date'] for d in main], ['2025-01-07','2025-01-10'])
        self.assertEqual(main[0]['protocol'],'Fixed test protocol')
        self.assertEqual(main[1]['kind'],'fitness')
        self.assertNotIn('main_minutes',main[0])
        message = morning_workout(self.day + timedelta(days=1), db_path=self.db)
        self.assertIn('Fixed test protocol', message)
        self.assertNotIn('Wall squats', message)

    def test_saved_benchmark_is_delivered_on_its_fixed_rest_day(self):
        from scripts.weekly_workout_morning import morning_workout

        scheduled = self.day + timedelta(days=2)
        with connect(self.db) as con:
            define(con, 'example', 'Assessment', 'Fixed test protocol', 'Endurance', scheduled)
        self.generate()
        message = morning_workout(scheduled, db_path=self.db)
        self.assertIn('Fixed test protocol', message)
        self.assertNotIn('2025-01-10', message)

    def test_changed_or_missing_brief_is_not_silently_ignored(self):
        with self.assertRaises(FileNotFoundError):
            self.generate(date(2026,1,5))
        self.generate()
        (self.folder/'2025.md').write_text('Changed principles')
        with self.assertRaisesRegex(ValueError, 'different principles'):
            self.generate()

    def test_embedding_failures_never_save_a_plan(self):
        with self.assertRaisesRegex(ValueError,'matching finite'):
            w.generate(self.day,db_path=self.db,folder=self.folder,embedder=lambda _: [[1.],[1.]],sync=False)
        with connect(self.db,read_only=True) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM weekly_workout_plans').fetchone(),(0,))

    def test_preview_and_validation_failures_do_not_save(self):
        preview = self.generate(save=False)
        self.assertEqual(preview['status'], 'final')
        with connect(self.db, read_only=True) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM weekly_workout_plans').fetchone(), (0,))
        calls = []
        def invalid(_prompt):
            calls.append(True)
            return {'monday': {}, 'friday': {}}
        with self.assertRaisesRegex(ValueError, 'after three attempts'):
            w.generate(self.day, db_path=self.db, folder=self.folder, embedder=embed,
                       sync=False, generator=invalid, model_name='test-model')
        self.assertEqual(len(calls), 3)
        with connect(self.db, read_only=True) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM weekly_workout_plans').fetchone(), (0,))

    def test_preview_does_not_create_the_plan_table(self):
        with connect(self.db) as c:
            c.execute('DROP TABLE weekly_workout_plans')
        self.generate(save=False)
        with connect(self.db, read_only=True) as c:
            self.assertFalse(w._has_table(c, 'weekly_workout_plans'))

    def test_replace_requires_explicit_flag_and_records_model(self):
        first = self.generate()
        second = self.generate(replace=True)
        self.assertEqual(second['week_start'], first['week_start'])
        with connect(self.db, read_only=True) as c:
            self.assertEqual(c.execute('SELECT model_name FROM weekly_workout_plans').fetchone(), ('test-model',))

    def test_interval_protocol_for_saved_plan(self):
        workout = self.fake_generator('')['monday']
        workout.update(format_type='intervals', format_label='misleading label', rounds=3,
                       work_seconds=30, rest_seconds=30, between_round_rest_seconds=60,
                       cardio={'mode': 'run', 'amount': 100, 'unit': 'meters'})
        day = w._fitness_slot(self.day, workout, [])
        plan = {'week_start': str(self.day), 'weekly_focus': '', 'limitations': '', 'days': [day]}
        output = w.render(plan)
        self.assertNotIn('misleading label', output)
        self.assertIn('11 minutes', output)
        self.assertIn('additional', output)
        self.assertIn('no carried-over reps', output)
        self.assertIn('easier swap: short-range lunge', output)
        self.assertIn('rest for the remainder if finished early', output)
        self.assertIn('Stop when the timer expires if unfinished', output)
        self.assertIn('1. 100 meters run · 30 seconds work, then 30 seconds rest', output)
        self.assertIn('2. 8 Reverse lunge · 30 seconds work, then 30 seconds rest', output)
        self.assertIn('3. 10 Push-up · 30 seconds work, then 30 seconds rest', output)
        self.assertLess(output.index('100 meters run'), output.index('8 Reverse lunge'))
        self.assertLess(output.index('8 Reverse lunge'), output.index('10 Push-up'))
        self.assertIn('100 meters run', w.render_morning_message(plan, self.day))

    def test_interval_duration_boundaries_and_saved_seconds(self):
        workout = self.fake_generator('')['monday']
        workout.update(format_type='intervals', rounds=1, work_seconds=60, rest_seconds=0,
                       between_round_rest_seconds=0,
                       cardio={'mode': 'bike', 'amount': 20, 'unit': 'seconds'})
        for seconds, accepted in ((1979, False), (1980, True), (2220, True), (2221, False)):
            # Two rounds of three 60-second stations plus between-round rest.
            workout.update(rounds=2, work_seconds=60, rest_seconds=0,
                           between_round_rest_seconds=seconds - 360)
            errors = w.validate_workout(workout, on=self.day)
            self.assertEqual(any('33–37 minutes' in e for e in errors), not accepted)
        workout.update(rounds=1, work_seconds=31, rest_seconds=5,
                       between_round_rest_seconds=60)
        day = w._fitness_slot(self.day, workout, [])
        plan = {'week_start': str(self.day), 'weekly_focus': '', 'limitations': '', 'days': [day]}
        text = w.render(plan)
        self.assertIn('1 minutes 48 seconds main', text)
        self.assertIn('11 minutes 48 seconds total', text)
        self.assertIn('skip it after the final round', text)
        day['between_round_rest_seconds'] = 0
        self.assertIn('No extra rest between rounds', w.render(plan))

    def test_every_x_minutes_requires_one_minute_of_rest(self):
        workout = {
            'title': 'Rounds', 'effort': 'Controlled', 'format_type': 'every_x_minutes',
            'rounds': 7, 'interval_minutes': 3,
            'cardio': {'mode': 'run', 'amount': 500, 'unit': 'meters'},
            'movements': [
                {'name': 'Goblet squat', 'pattern': 'squat', 'reps': 20, 'hard': True, 'swap': 'sit-to-stand'},
                {'name': 'Push-up', 'pattern': 'push', 'reps': 20, 'hard': False, 'swap': None},
            ],
        }
        errors = w.validate_workout(workout, on=self.day)
        self.assertTrue(any('at least 60 seconds of rest' in error for error in errors))

    def test_failed_generation_queues_one_generic_retry_notice(self):
        w.record_generation_failure(self.day, db_path=self.db)
        w.record_generation_failure(self.day, db_path=self.db)
        with connect(self.db, read_only=True) as c:
            rows = c.execute('''SELECT e.event_type, e.payload FROM events e JOIN outbox o ON o.event_id=e.id
                                WHERE o.status='pending' ''').fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], 'weekly_workout_plan_failed')
        self.assertIn('Rerun the weekly planner', json.loads(rows[0][1])['message'])

    def test_old_plan_table_gains_model_column_without_losing_rows(self):
        old_db = Path(self.temp.name) / 'old.duckdb'
        with connect(old_db) as con:
            con.execute('''CREATE TABLE weekly_workout_plans (
                           week_start DATE PRIMARY KEY, principles_hash VARCHAR NOT NULL,
                           plan JSON NOT NULL, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
            con.execute("INSERT INTO weekly_workout_plans (week_start, principles_hash, plan) VALUES (?, ?, ?)",
                        [self.day, 'old-hash', '{}'])
            from ingestion.schema import init_weekly_workout_schema
            init_weekly_workout_schema(con)
        with connect(old_db, read_only=True) as con:
            self.assertEqual(con.execute('SELECT model_name FROM weekly_workout_plans').fetchone(), ('unknown',))
            self.assertEqual(con.execute('SELECT count(*) FROM weekly_workout_plans').fetchone(), (1,))

    def test_no_cross_year_brief_substitution(self):
        # The week beginning in December belongs to that year even if the requested day is in January.
        with self.assertRaises(FileNotFoundError):
            self.generate(date(2025,1,1))


if __name__=='__main__':
    unittest.main()
