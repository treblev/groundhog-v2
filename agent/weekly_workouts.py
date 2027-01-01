"""Build source-grounded weekly Fitness plans using local semantic embeddings."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import uuid
from datetime import date, timedelta

from agent.embeddings import embed_texts
from agent.semantic_search import split_workout_sections, sync_workout_embeddings, workout_chunks
from config.database import connect
from config.settings import DB_PATH, OLLAMA_EMBEDDING_MODEL, TRAINING_PRINCIPLES_FOLDER
from ingestion.schema import init_weekly_workout_schema
from scripts.fitness_benchmarks import weekly_plan as benchmark_slots

FORBIDDEN = re.compile(r'\brings?\b|snatch', re.I)
ADVANCED = re.compile(
    r'\b(?:muscle[ -]?ups?|handstand|ring(?:s)?|pistol squats?|kipping|'
    r'clean(?:s)?|jerks?|overhead squats?|bar muscle[ -]?ups?)\b', re.I
)
WORKOUT_CONTENT = re.compile(
    r'\b(?:amrap|emom|rounds?|sets?|reps?|run(?:ning)?|jog|row(?:ing)?|bike|cycling|'
    r'squat|hinge|deadlift|lunge|push[ -]?ups?|pull[ -]?ups?|press|rows?|swings?|'
    r'burpees?|wall[ -]?balls?|thrusters?|step[ -]?ups?|box jumps?|sit[ -]?ups?|'
    r'v[ -]?ups?|planks?|carries|carry|rdl|rkbs|db|kb)\b', re.I
)
REFERENCE_WORKOUTS = (
    'AMRAP: 400 m run, 15 push-ups, 15 wall balls, 15 sit-ups',
    'EMOM, 7 rounds: 15 Russian KB swings / 12 DB push presses / 16 KB gorilla rows total / 45 s hard bike / rest',
    'Every 7 min, 5 rounds: 400 m run, 12 DB thrusters, 15 V-ups, rest until the next round',
    '40 s on / 20 s off, 7 rounds: DB floor press, DB bent-over rows, DB Romanian deadlifts, hard bike, full minute off',
    'Two 16-min AMRAPs, 3 min rest between: A) 200 m run, 10 box jumps, 10 push-ups. B) 300 m row, 12 DB bent-over rows, 12 sit-ups',
    'Every 5 min, 7 rounds: 300 m run, 15 Russian KB swings, 10 renegade rows total, rest until the next round',
    '3 rounds, 35-min cap: 600 m run, 30 wall balls, 20 DB bent-over rows, 20 push-ups, 40 sit-ups',
    '45 s on / 15 s off, 7 rounds: burpees, KB deadlifts, DB shoulder press, hard bike, full minute off',
)
SECONDS_PER_REP = {
    'squat': 4, 'hinge': 4, 'push': 3, 'pull': 4, 'core': 3,
}


def monday(day):
    return day - timedelta(days=day.weekday())


def read_principles(week, folder=TRAINING_PRINCIPLES_FOLDER):
    path = Path(folder) / f'{week.year}.md'
    text = path.read_text().strip()
    if not text or len(text) > 30000:
        raise ValueError('Annual principles must be nonempty and under 30,000 characters.')
    return text, hashlib.sha256(text.encode()).hexdigest()


def _rows(con, sql, params=()):
    cur = con.execute(sql, params)
    return [dict(zip([col[0] for col in cur.description], row)) for row in cur.fetchall()]


def _has_table(con, name):
    return bool(con.execute('SELECT 1 FROM information_schema.tables WHERE table_name = ?', [name]).fetchone())


def eligible_fitness_sections(description):
    """Return only usable Fitness sections, applying exclusions section by section."""
    eligible = []
    for section in split_workout_sections(description or ''):
        if section['section_label'] not in ('Fitness', 'Fitness + Performance'):
            continue
        if FORBIDDEN.search(section['content']):
            continue
        body = '\n'.join(section['content'].splitlines()[1:]).strip()
        if not body or not WORKOUT_CONTENT.search(body):
            continue
        eligible.append(section)
    return eligible


def _cosine(a, b):
    if len(a) != len(b) or not a or not all(math.isfinite(x) for x in (*a, *b)):
        raise ValueError('The workout index and query embeddings must have matching finite vectors.')
    norm = math.sqrt(sum(x*x for x in a) * sum(x*x for x in b))
    if not norm:
        raise ValueError('The workout index contains a zero embedding.')
    return sum(x*y for x, y in zip(a, b)) / norm


def _inventory(con, week):
    workouts = _rows(con, '''SELECT id, date, day_of_week, name, category, structure_type, description
                             FROM workouts WHERE date <= ? ORDER BY date, id''', [week])
    vectors = {row[0]: row[1:] for row in con.execute('''
        SELECT id, content_hash, embedding FROM semantic_chunks
        WHERE domain = 'workout' AND chunk_kind = 'section'
          AND section_label IN ('Fitness', 'Fitness + Performance') AND embedding_model = ?
    ''', [OLLAMA_EMBEDDING_MODEL]).fetchall()}
    inventory = []
    for source in workouts:
        eligible = {(section['heading'], section['content'])
                    for section in eligible_fitness_sections(source['description'])}
        for chunk in workout_chunks(source):
            if chunk['section_label'] not in ('Fitness', 'Fitness + Performance') or chunk['chunk_kind'] != 'section':
                continue
            key = (chunk['content'].splitlines()[0].strip(), chunk['content'])
            if key not in eligible:
                continue
            indexed = vectors.get(chunk['id'])
            if not indexed or indexed[0] != chunk['content_hash']:
                continue
            text = chunk['content']
            inventory.append({'source_id': source['id'], 'source_date': str(source['date']),
                              'source_name': source['name'], 'section': chunk['section_label'],
                              'text': text, 'vector': indexed[1]})
    return inventory


def _used_sources(con, week):
    if not _has_table(con, 'weekly_workout_plans'):
        return {}
    rows = con.execute('SELECT week_start, plan FROM weekly_workout_plans WHERE week_start < ? ORDER BY week_start',
                       [week]).fetchall()
    used = {}
    for week_start, raw in rows:
        for slot in json.loads(raw).get('days', []):
            for source in slot.get('sources', []):
                used[source['source_id']] = week_start
    return used


def select_sources(inventory, query, used, week, *, limit=5, excluded=()):
    """Pick up to five distinct, semantically relevant workout sections."""
    cutoff = week - timedelta(days=28)
    best_by_workout = {}
    for source in inventory:
        if source['source_id'] in excluded:
            continue
        score = _cosine(source['vector'], query)
        candidate = {k: v for k, v in source.items() if k != 'vector'}
        candidate['score'] = score
        prior = best_by_workout.get(source['source_id'])
        if prior is None or score > prior['score']:
            best_by_workout[source['source_id']] = candidate
    candidates = list(best_by_workout.values())
    fresh = [item for item in candidates
             if item['source_id'] not in used or used[item['source_id']] < cutoff]
    fresh.sort(key=lambda item: (-item['score'], item['source_id']))
    if len(fresh) < limit:
        fallback = [item for item in candidates if item not in fresh]
        fallback.sort(key=lambda item: (used.get(item['source_id'], week), -item['score']))
        fresh.extend(fallback[:limit - len(fresh)])
    return [{k: v for k, v in item.items() if k != 'score'} for item in fresh[:limit]]


def _normal_words(value):
    return set(re.findall(r'[a-z0-9]+', str(value).lower()))


def _similarity(left, right):
    a, b = _normal_words(left), _normal_words(right)
    return len(a & b) / len(a | b) if a and b else 0.0


def _workout_text(workout):
    parts = [str(workout.get('format_type', ''))]
    cardio = workout.get('cardio') or {}
    if cardio:
        parts.append(f"{cardio.get('mode', '')} {cardio.get('amount', '')} {cardio.get('unit', '')}")
    parts.extend(f"{movement.get('name', '')} {movement.get('reps', '')}"
                 for movement in workout.get('movements', []))
    return ' '.join(parts)


def _cardio_seconds(cardio):
    mode = cardio.get('mode')
    amount = cardio.get('amount', 0)
    unit = cardio.get('unit')
    if mode not in ('run', 'row', 'bike') or not isinstance(amount, int) or amount <= 0:
        raise ValueError('Cardio must specify a positive amount for run, row or bike.')
    if unit == 'meters':
        cardio_seconds = math.ceil(amount / 100 * {'run': 30, 'row': 24, 'bike': 20}[mode])
    elif unit == 'seconds' and mode == 'bike':
        cardio_seconds = amount
    else:
        raise ValueError('Cardio unit must be meters, or seconds for a bike effort.')
    return cardio_seconds


def _movement_seconds(movement):
    pattern = movement.get('pattern')
    reps = movement.get('reps')
    if pattern not in SECONDS_PER_REP or not isinstance(reps, int) or reps <= 0:
        raise ValueError('Each movement needs a supported pattern and positive integer reps.')
    return reps * SECONDS_PER_REP[pattern]


def estimate_work_seconds(workout):
    return _cardio_seconds(workout.get('cardio') or {}) + sum(
        _movement_seconds(item) for item in workout.get('movements', [])
    )


def estimate_station_seconds(workout):
    return [_cardio_seconds(workout.get('cardio') or {})] + [
        _movement_seconds(item) for item in workout.get('movements', [])
    ]


def interval_duration_seconds(workout):
    return (workout['rounds'] * (len(workout['movements']) + 1)
            * (workout['work_seconds'] + workout['rest_seconds'])
            + max(0, workout['rounds'] - 1) * (workout.get('between_round_rest_seconds') or 0))


def _duration(seconds):
    minutes, seconds = divmod(seconds, 60)
    return f'{minutes} minutes' + (f' {seconds} seconds' if seconds else '')


def validate_workout(workout, *, on, previous_movements=(), source_texts=()):
    """Return validation errors for a generated main workout."""
    errors = []
    if not isinstance(workout, dict):
        return ['Workout must be a JSON object.']
    movements = workout.get('movements')
    if not isinstance(movements, list) or not 2 <= len(movements) <= 4:
        return ['Main work needs two to four movements.']
    if any(not isinstance(item, dict) for item in movements):
        return ['Each movement must be a JSON object.']
    if FORBIDDEN.search(json.dumps(workout)) or ADVANCED.search(json.dumps(workout)):
        errors.append('Workout includes an excluded movement.')
    hard = [item for item in movements if item.get('hard') is True]
    if not 1 <= len(hard) <= 2:
        errors.append('Include one or two hard movements.')
    if any(not item.get('swap') for item in hard):
        errors.append('Every hard movement needs an easier swap.')
    if any('box jump' in str(item.get('name', '')).lower() and item.get('step_down') is not True
           for item in movements):
        errors.append('Box jumps must step down.')
    if not all(item.get('pattern') in SECONDS_PER_REP for item in movements):
        errors.append('Movement patterns must be squat, hinge, push, pull or core.')
    normalized_names = [re.sub(r'\W+', ' ', str(item.get('name', '')).lower()).strip() for item in movements]
    if any(not name for name in normalized_names):
        errors.append('Every movement needs a name.')
    if set(normalized_names) & set(previous_movements):
        errors.append("Don't repeat a previous week's main movement.")
    if on.weekday() == 0 and sum(
        item.get('pattern') == 'squat' or 'jump' in str(item.get('name', '')).lower()
        for item in movements
    ) > 1:
        errors.append('Monday can include at most one squat or jumping movement.')
    if not workout.get('title') or not workout.get('effort'):
        errors.append('Workout needs a title and effort guidance.')
    try:
        work_seconds = estimate_work_seconds(workout)
        fmt = workout.get('format_type')
        rounds = workout.get('rounds')
        interval = workout.get('interval_minutes')
        if fmt == 'amrap':
            if work_seconds > 35 * 60:
                errors.append('One AMRAP round does not fit the 35-minute main block.')
        elif fmt == 'emom':
            if not isinstance(rounds, int) or rounds <= 0 or not isinstance(interval, int) or interval <= 0:
                errors.append('EMOM needs positive rounds and interval_minutes.')
            elif rounds * (len(movements) + 1) * interval > 35:
                errors.append('EMOM exceeds the 35-minute main block.')
            elif max(estimate_station_seconds(workout)) > interval * 60:
                errors.append('An EMOM station exceeds its interval.')
        elif fmt == 'intervals':
            work = workout.get('work_seconds')
            rest = workout.get('rest_seconds')
            between = workout.get('between_round_rest_seconds', 0)
            if not isinstance(rounds, int) or rounds <= 0 or not all(isinstance(x, int) and x >= 0 for x in (work, rest, between)) or work <= 0:
                errors.append('Intervals need rounds, work_seconds, rest_seconds and optional between-round rest.')
            elif not 1980 <= interval_duration_seconds(workout) <= 2220:
                errors.append('Intervals must last 33–37 minutes inclusive.')
            elif max(estimate_station_seconds(workout)) > work:
                required = max(estimate_station_seconds(workout))
                errors.append(f'The estimated work exceeds the on-time interval; allow at least {required} seconds.')
        elif fmt == 'every_x_minutes':
            if not isinstance(rounds, int) or rounds <= 0 or not isinstance(interval, int) or interval <= 0:
                errors.append('Every-X-minutes needs positive rounds and interval_minutes.')
            elif rounds * interval > 35:
                errors.append('Every-X-minutes exceeds the 35-minute main block.')
            elif work_seconds > interval * 60 - 60:
                errors.append('Every-X-minutes rounds need at least 60 seconds of rest.')
        elif fmt == 'long_rounds':
            if not isinstance(rounds, int) or rounds <= 0 or rounds * work_seconds > 2100:
                errors.append('Long rounds do not fit the 35-minute main block.')
        else:
            errors.append('Unsupported format_type.')
    except (TypeError, ValueError) as exc:
        errors.append(str(exc))
    text = _workout_text(workout)
    if any(_similarity(text, reference) >= 0.82 for reference in REFERENCE_WORKOUTS):
        errors.append('Workout is too similar to a reference workout.')
    if any(_similarity(text, source) >= 0.82 for source in source_texts):
        errors.append('Workout copies a source workout too closely.')
    return errors


def workout_prompt(week, source_by_day):
    """Build the limited workout-only payload sent through OpenClaw."""
    source_payload = {key: [source['text'] for source in sources]
                      for key, sources in source_by_day.items()}
    schema = {
        'monday': {
            'title': 'string', 'format_type': 'amrap|emom|intervals|every_x_minutes|long_rounds',
            'format_label': 'string', 'rounds': 'integer or null', 'interval_minutes': 'integer or null',
            'work_seconds': 'integer or null', 'rest_seconds': 'integer or null',
            'between_round_rest_seconds': 'integer or null',
            'cardio': {'mode': 'run|row|bike', 'amount': 'integer', 'unit': 'meters|seconds'},
            'movements': [{'name': 'string', 'pattern': 'squat|hinge|push|pull|core',
                           'reps': 'integer', 'hard': 'boolean', 'swap': 'string or null',
                           'step_down': 'true for every box jump'}],
            'effort': 'string',
        },
        'friday': 'same object shape as monday',
    }
    return (
        f'Create intermediate 35-minute main workouts for the week of {week.isoformat()}. '
        'Return exactly one JSON object with only these requested weekday keys using this shape: '
        + json.dumps(schema) + '\n'
        + 'Each workout has a five-minute warm-up, approximately 35-minute main block and five-minute cooldown. '
        + 'Use 2–4 movements plus one run, row or bike; one or two hard movements with an easier swap; '
        + 'effort about 7/10 with 2–3 reps in reserve. Across both days cover squat, hinge, push, pull and core. '
        + 'Monday may have at most one squat or jumping movement. Use different formats on the two days. '
        + 'Do not repeat the previous week main movements. No rings, snatches, advanced gymnastics or technical Olympic lifts. '
        + 'Box jumps must step down. Do not copy any reference or source workout. Use source sections as ideas, '
        + 'not templates. All movement names must be clear and conventional. Return no markdown.\n'
        + 'Set timing fields exactly by format: amrap uses rounds=null, interval_minutes=null, work_seconds=null, '
        + 'rest_seconds=null, between_round_rest_seconds=null. emom uses integer rounds and interval_minutes=1; '
        + 'its work_seconds, rest_seconds and between_round_rest_seconds are null. intervals uses integer rounds, '
        + 'work_seconds and rest_seconds, interval_minutes=null, and integer between_round_rest_seconds (use 0 if none). '
        + 'every_x_minutes uses integer rounds and interval_minutes; its work/rest/between fields are null. '
        + 'long_rounds uses integer rounds; its interval/work/rest/between fields are null.\n'
        + 'Cardio units: run and row always use meters. Bike uses meters or seconds; seconds means a timed bike effort. '
        + 'Never use seconds for running or rowing.\n'
        + 'For intervals, each cardio or movement item is a separate station; reps are targets within its work window. Station rest follows every station, and between-round rest is additional only between rounds. Target 33–37 minutes inclusive using rounds × (movement count + 1) × (work_seconds + rest_seconds) + (rounds - 1) × between_round_rest_seconds. work_seconds must cover the longest single station. Estimate run at 30 seconds per 100 m, '
        + 'row at 24 seconds per 100 m, bike at its seconds value or 20 seconds per 100 m, squat/hinge/pull at '
        + '4 seconds per rep and push/core at 3 seconds per rep. Keep the full intervals formula between 1,980 and 2,220 seconds inclusive.\n'
        + 'Reference workouts (difficulty only):\n- ' + '\n- '.join(REFERENCE_WORKOUTS) + '\n'
        + 'Eligible past Fitness workout sections, supplied separately by day:\n'
        + json.dumps(source_payload, ensure_ascii=False)
    )


def _openclaw_text(payload):
    result = payload.get('result', payload)
    if isinstance(result, str):
        return result.strip()
    if not isinstance(result, dict):
        return ''
    final = result.get('final') or payload.get('final')
    if isinstance(final, str) and final.strip():
        return final.strip()
    payloads = result.get('payloads') or payload.get('payloads') or []
    return '\n'.join(item['text'].strip() for item in payloads
                     if isinstance(item, dict) and isinstance(item.get('text'), str) and item['text'].strip())


def call_openclaw(prompt, *, model, timeout=180):
    """Use the running OpenClaw Gateway and its configured model sign-in."""
    if not model:
        raise RuntimeError('Pass the configured OpenClaw workout model with --model.')
    executable = shutil.which('openclaw')
    if not executable:
        raise RuntimeError('OpenClaw CLI is not on PATH for the workout planner process.')
    command = [
        executable, 'agent', '--agent', 'main',
        '--session-key', f'groundhog-weekly-workout-{uuid.uuid4().hex}',
        '--model', model, '--message-file', '-', '--json', '--timeout', str(timeout),
    ]
    environment = os.environ.copy()
    environment.pop('OPENAI_API_KEY', None)
    try:
        completed = subprocess.run(command, input=prompt, capture_output=True, text=True,
                                   timeout=timeout + 15, check=False, env=environment)
    except subprocess.TimeoutExpired:
        raise RuntimeError('OpenClaw Luna request timed out. Retry the weekly planner.') from None
    try:
        payload = json.loads(completed.stdout)
    except (TypeError, json.JSONDecodeError):
        raise RuntimeError('OpenClaw returned an unreadable response. Check OpenClaw Gateway status.') from None
    if not isinstance(payload, dict):
        raise RuntimeError('OpenClaw returned an unexpected response. Check OpenClaw Gateway status.')
    error = payload.get('error') if isinstance(payload, dict) else None
    if completed.returncode != 0 or payload.get('status') == 'error' or payload.get('ok') is False:
        detail = error if isinstance(error, dict) else {}
        code = str(detail.get('code') or detail.get('kind') or detail.get('type') or '').lower()
        message = str(detail.get('message') or '').lower()
        if code in ('credit_balance_exhausted', 'insufficient_quota'):
            raise RuntimeError('The OpenClaw OpenAI API-key route has no credits. Select or restore the OpenClaw subscription sign-in.')
        if '401' in message or 'unauthorized' in message:
            raise RuntimeError('OpenClaw could not authenticate the selected model. Check its OpenAI sign-in in OpenClaw.')
        raise RuntimeError('OpenClaw model request failed. Check OpenClaw model and Gateway status.')
    content = _openclaw_text(payload).strip()
    if not content:
        raise ValueError('OpenClaw returned no workout text.')
    if content.startswith('```json'):
        content = content[7:]
    if content.startswith('```'):
        content = content[3:]
    if content.rstrip().endswith('```'):
        content = content.rstrip()[:-3]
    result = json.loads(content.strip())
    if not isinstance(result, dict):
        raise ValueError('The workout model response must be a JSON object.')
    return result


def _fitness_slot(on, workout, sources):
    return {
        'date': str(on), 'time_of_day': 'AM', 'kind': 'fitness',
        'title': workout['title'], 'warmup_minutes': 5, 'main_minutes': 35,
        'cooldown_minutes': 5, 'total_minutes': 45,
        'format_type': workout['format_type'], 'format_label': workout['format_label'],
        'rounds': workout.get('rounds'), 'interval_minutes': workout.get('interval_minutes'),
        'work_seconds': workout.get('work_seconds'), 'rest_seconds': workout.get('rest_seconds'),
        'between_round_rest_seconds': workout.get('between_round_rest_seconds'),
        'cardio': workout['cardio'], 'movements': workout['movements'], 'effort': workout['effort'],
        'warmup': '5 minutes of easy movement, unloaded practice and light rehearsal sets.',
        'cooldown': '5 minutes of easy walking and gentle mobility.', 'sources': sources,
    }


def _previous_movements(con, week):
    if not _has_table(con, 'weekly_workout_plans'):
        return set()
    previous = con.execute('SELECT plan FROM weekly_workout_plans WHERE week_start = ?',
                           [week - timedelta(days=7)]).fetchone()
    if not previous:
        return set()
    return {
        re.sub(r'\W+', ' ', str(movement.get('name', '')).lower()).strip()
        for slot in json.loads(previous[0]).get('days', []) if slot.get('kind') == 'fitness'
        for movement in slot.get('movements', [])
    }


def _benchmark_occupants(benchmarks):
    occupants = {}
    for slot in benchmarks:
        offset = 0 if slot['scheduled_on'].weekday() < 4 else 4
        if offset in occupants:
            raise ValueError('Multiple benchmarks occupy the same Fitness slot. Resolve before generating.')
        occupants[offset] = slot
    return occupants


def _valid_generation(week, output, source_by_day, benchmark_occupants, previous_movements):
    errors = []
    workouts = {}
    for day, offset in (('monday', 0), ('friday', 4)):
        if offset in benchmark_occupants:
            continue
        workout = output.get(day) if isinstance(output, dict) else None
        day_errors = validate_workout(
            workout, on=week + timedelta(days=offset), previous_movements=previous_movements,
            source_texts=[source['text'] for source in source_by_day[day]],
        )
        errors.extend(f'{day}: {reason}' for reason in day_errors)
        workouts[day] = workout
    patterns = {movement.get('pattern') for workout in workouts.values()
                if isinstance(workout, dict) for movement in workout.get('movements', [])
                if isinstance(movement, dict)}
    required = {'squat', 'hinge', 'push', 'pull', 'core'}
    missing = required - patterns
    if missing and len(workouts) > 1:
        errors.append('Week is missing training patterns: ' + ', '.join(sorted(missing)))
    formats = [workout.get('format_type') for workout in workouts.values() if isinstance(workout, dict)]
    if len(formats) == 2 and formats[0] == formats[1]:
        errors.append('Monday and Friday need different workout formats.')
    return workouts, errors


def build_plan(week, digest, workouts, source_by_day, benchmarks, model_name):
    days = []
    occupants = _benchmark_occupants(benchmarks)
    for day, offset in (('monday', 0), ('friday', 4)):
        if offset not in occupants:
            sources = [{k: source[k] for k in ('source_id', 'source_date', 'source_name', 'section')}
                       for source in source_by_day[day]]
            days.append(_fitness_slot(week + timedelta(days=offset), workouts[day], sources))
    for slot in benchmarks:
        days.append({'date': str(slot['scheduled_on']), 'time_of_day': slot['time_of_day'],
                     'kind': 'benchmark', 'title': slot['name'], 'benchmark_id': slot['benchmark_id'],
                     'protocol': slot['protocol'], 'reference_seconds': slot['reference_seconds'],
                     'reference_date': str(slot['reference_date']) if slot['reference_date'] else None,
                     'warmup_minutes': 5, 'cooldown_minutes': 5,
                     'note': 'Preserve the saved benchmark protocol and scoring.'})
    for offset in (1, 3, 5):
        days.append({'date': str(week + timedelta(days=offset)), 'kind': 'supplement',
                     'title': 'Wall squats', 'own_workout': 'Your own lower-body workout' if offset in (1, 3) else None,
                     'sets': 4, 'hold_seconds': 120, 'rest_seconds': 120, 'total_minutes': 14,
                     'note': 'Add-on to regular training. Manageable depth and normal breathing.'})
    return {'week_start': str(week), 'principles_hash': digest, 'model_name': model_name,
            'status': 'final', 'days': sorted(days, key=lambda day: day['date']),
            'weekly_focus': 'General fitness, movement variety and controlled effort.',
            'limitations': 'Other workouts are independently managed. Completion and workout feedback are not tracked.'}


def _clear_plan_delivery(con, plan):
    from agent.outbox import set_outbox_status

    week = plan['week_start']
    old_failures = con.execute('''
        SELECT o.id FROM outbox o JOIN events e ON e.id = o.event_id
        WHERE e.event_type = 'weekly_workout_plan_failed' AND e.subject_id = ? AND o.status = 'pending'
    ''', [week]).fetchall()
    for (outbox_id,) in old_failures:
        set_outbox_status(con, outbox_id, 'discarded', 'Plan was generated successfully.')
    # Retire pending whole-week messages from the previous delivery policy.
    old_ready = con.execute("""
        SELECT o.id FROM outbox o JOIN events e ON e.id = o.event_id
        WHERE e.event_type = 'weekly_workout_plan_ready' AND e.subject_id = ? AND o.status = 'pending'
    """, [week]).fetchall()
    for (outbox_id,) in old_ready:
        set_outbox_status(con, outbox_id, 'discarded', 'Workouts are included in the daily morning brief.')


def record_generation_failure(week, *, db_path=DB_PATH):
    """Queue one generic retry notice for a failed Sunday generation."""
    from agent.events import event_id_for, record_event
    from agent.outbox import enqueue_event

    week = monday(week)
    dedupe = f'weekly_workout_plan_failed:{week}'
    event_id = event_id_for(dedupe)
    with connect(db_path) as con:
        record_event(con, 'weekly_workout_plan_failed', 'scripts.weekly_workouts',
                     'weekly_workout_plan', str(week),
                     {'message': f"Groundhog couldn't build the workout plan for the week of {week}. Rerun the weekly planner."},
                     dedupe)
        enqueue_event(con, event_id)


def generate(week, *, db_path=DB_PATH, folder=TRAINING_PRINCIPLES_FOLDER, embedder=embed_texts,
             sync=True, generator=None, model_name=None, save=True, replace=False):
    week = monday(week)
    principles, digest = read_principles(week, folder)
    saved_plan = None
    with connect(db_path, read_only=True) as con:
        has_plan_table = _has_table(con, 'weekly_workout_plans')
        saved = (con.execute('SELECT plan, principles_hash FROM weekly_workout_plans WHERE week_start = ?', [week]).fetchone()
                 if has_plan_table else None)
        if saved and not replace:
            if saved[1] != digest:
                raise ValueError('A saved plan uses different principles. Use the explicit replace option to rebuild it.')
            saved_plan = json.loads(saved[0])
        else:
            previous_movements = _previous_movements(con, week)
            used = _used_sources(con, week)
            benchmarks = benchmark_slots(con, week)
    if saved_plan is not None:
        with connect(db_path) as delivery_con:
            delivery_con.execute('BEGIN TRANSACTION')
            try:
                _clear_plan_delivery(delivery_con, saved_plan)
                delivery_con.execute('COMMIT')
            except Exception:
                delivery_con.execute('ROLLBACK')
                raise
        return saved_plan
    occupants = _benchmark_occupants(benchmarks)
    if sync:
        sync_workout_embeddings(db_path, embedder=embedder)
    with connect(db_path, read_only=True) as con:
        inventory = _inventory(con, week)
    source_by_day = {}
    query_texts = []
    open_days = [('monday', 0, 'squat, hinge, push, pull and core'),
                 ('friday', 4, 'balanced full-body fitness movements')]
    for day, offset, focus in open_days:
        if offset not in occupants:
            query_texts.append(f'{principles}\nFind intermediate Fitness sections relevant to {focus}.')
    vectors = embedder(query_texts) if query_texts else []
    if len(vectors) != len(query_texts):
        raise ValueError('Expected one local query embedding for each open workout slot.')
    vector_index = 0
    excluded = set()
    for day, offset, _ in open_days:
        if offset in occupants:
            continue
        selected = select_sources(inventory, vectors[vector_index], used, week, excluded=excluded)
        vector_index += 1
        if not selected:
            raise ValueError(f'No eligible Fitness source sections for {day}. No plan saved.')
        source_by_day[day] = selected
        excluded.update(source['source_id'] for source in selected)
    if generator is None:
        generator = lambda prompt: call_openclaw(prompt, model=model_name)
    errors = []
    if source_by_day:
        prompt = workout_prompt(week, source_by_day)
        previous_output = None
        for _attempt in range(3):
            attempt_prompt = prompt
            if errors:
                attempt_prompt += ('\nPrevious validation errors to fix:\n- ' + '\n- '.join(errors)
                                   + '\nPrevious JSON response:\n' + json.dumps(previous_output, ensure_ascii=False))
            try:
                output = generator(attempt_prompt)
            except ValueError:
                previous_output = None
                errors = ['The previous response was not valid JSON. Return one complete JSON object matching the schema.']
                continue
            previous_output = output
            workouts, errors = _valid_generation(week, output, source_by_day, occupants, previous_movements)
            if not errors:
                break
        if errors:
            raise ValueError('Workout generation failed validation after three attempts: ' + '; '.join(errors))
    else:
        workouts = {}
    plan = build_plan(week, digest, workouts, source_by_day, benchmarks, model_name or 'injected-generator')
    raw = json.dumps(plan, allow_nan=False)
    if not save:
        return plan
    with connect(db_path) as con:
        init_weekly_workout_schema(con)
        con.execute('BEGIN TRANSACTION')
        try:
            if replace:
                con.execute('''INSERT INTO weekly_workout_plans (week_start, principles_hash, plan, model_name)
                               VALUES (?, ?, ?, ?) ON CONFLICT (week_start) DO UPDATE SET
                               principles_hash = excluded.principles_hash, plan = excluded.plan,
                               model_name = excluded.model_name, created_at = now()''',
                            [week, digest, raw, model_name or 'injected-generator'])
            else:
                con.execute('''INSERT INTO weekly_workout_plans (week_start, principles_hash, plan, model_name)
                               VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING''',
                            [week, digest, raw, model_name or 'injected-generator'])
            saved = con.execute('SELECT plan, principles_hash FROM weekly_workout_plans WHERE week_start = ?', [week]).fetchone()
            if saved[1] != digest:
                raise ValueError('A concurrent plan uses different principles. Existing plan preserved.')
            plan = json.loads(saved[0])
            _clear_plan_delivery(con, plan)
            con.execute('COMMIT')
        except Exception:
            con.execute('ROLLBACK')
            raise
        return plan


def load(week, db_path=DB_PATH):
    with connect(db_path, read_only=True) as con:
        if _has_table(con, 'weekly_workout_plans'):
            row = con.execute('SELECT plan FROM weekly_workout_plans WHERE week_start = ?', [monday(week)]).fetchone()
            if row:
                return json.loads(row[0])
    raise ValueError('No saved plan for this week.')


def render(plan):
    lines = [f"Weekly workouts · {plan['week_start']}", plan['weekly_focus']]
    for day in plan['days']:
        label = date.fromisoformat(day['date']).strftime('%A, %b %d')
        lines.extend(['', f"{label} · {day['title']}"])
        if day['kind'] == 'fitness':
            cardio = day['cardio']
            amount = f"{cardio['amount']} {cardio['unit']}"
            if day['format_type'] == 'intervals':
                main_seconds = interval_duration_seconds(day)
                warmup = day['warmup_minutes']
                cooldown = day['cooldown_minutes']
                total_seconds = main_seconds + 60 * (warmup + cooldown)
                lines.append(f"AM · {_duration(total_seconds)} total · {warmup} minutes warm-up + {_duration(main_seconds)} main + {cooldown} minutes cooldown")
                work, rest = day['work_seconds'], day['rest_seconds']
                lines.append(f"{day['rounds']} complete rounds · {work} seconds work and {rest} seconds station rest per station")
                lines.append(f"1. {amount} {cardio['mode']} · {work} seconds work, then {rest} seconds rest")
                for index, movement in enumerate(day['movements'], 2):
                    line = f"{index}. {movement['reps']} {movement['name']} · {work} seconds work, then {rest} seconds rest"
                    if movement['hard'] and movement.get('swap'):
                        line += f" (easier swap: {movement['swap']})"
                    lines.append(line)
                lines.append('Complete each cardio or rep target within its work window; rest for the remainder if finished early. Stop when the timer expires if unfinished, with no carried-over reps.')
                between = day.get('between_round_rest_seconds') or 0
                if between:
                    lines.append(f'{between} seconds extra rest between rounds, additional to station rest; skip it after the final round.')
                else:
                    lines.append('No extra rest between rounds; station rest still follows every station, including the final station.')
            else:
                lines.extend(['AM · 45 minutes total · 5 warm-up + 35 main + 5 cooldown',
                              day['format_label'], f"Each round includes {amount} {cardio['mode']}."])
                for movement in day['movements']:
                    line = f"- {movement['reps']} {movement['name']}"
                    if movement['hard'] and movement.get('swap'):
                        line += f" (easier swap: {movement['swap']})"
                    lines.append(line)
            lines.extend([day['effort'], day['warmup'], day['cooldown']])
            for source in day['sources']:
                lines.append(f"Source: {source['source_date']} · {source['source_name']} · {source['section']}")
        elif day['kind'] == 'benchmark':
            lines.extend([f"{day['time_of_day']} · {day['protocol']}", day['note']])
            if day['reference_seconds'] is not None:
                minutes, seconds = divmod(round(day['reference_seconds']), 60)
                lines.append(f"Previous score: {minutes}:{seconds:02d} on {day['reference_date']}")
        else:
            if day['own_workout']:
                lines.append(day['own_workout'] + ' · independently managed')
            lines.extend(['4 × 2-minute wall-squat holds with 2-minute rest between holds. 14 minutes total.', day['note']])
    lines.extend(['', plan['limitations']])
    return '\n'.join(lines)


def render_morning_message(plan, on):
    """Render only today's saved workout or wall-squat add-on."""
    on = date.fromisoformat(on) if isinstance(on, str) else on
    slot = next((day for day in plan['days'] if day['date'] == str(on)), None)
    if slot is None:
        return None
    if slot['kind'] == 'supplement':
        return 'Wall squats · 4 × 2 min, 2 min rest · 14 min total.'
    single_day = dict(plan, days=[slot], weekly_focus='', limitations='')
    return '\n'.join(render(single_day).splitlines()[2:]).strip()
