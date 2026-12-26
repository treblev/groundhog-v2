"""Define, record and compare timed fitness benchmarks in Groundhog."""
import argparse
import json
import math
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.database import connect
from config.settings import ASK_BUSINESS_TIMEZONE, DB_PATH
from ingestion.schema import init_benchmark_schema


def define(con, key, name, protocol, objective, first_date):
    """One immutable set of movement standards per comparison series."""
    fields = (key, name, protocol, objective)
    if any(not field.strip() or field != field.strip() for field in fields):
        raise ValueError("Provide a key, name, protocol and objective without surrounding spaces.")
    values = (*fields, first_date)
    existing = con.execute("""
        SELECT benchmark_id, name, protocol, objective, first_date
        FROM fitness_benchmarks WHERE benchmark_id = ?
    """, [key]).fetchone()
    if existing and existing != values:
        raise ValueError("This benchmark already exists. Use a new key for a changed protocol.")
    if not existing:
        con.execute("INSERT INTO fitness_benchmarks VALUES (?, ?, ?, ?, ?)", values)


def record(con, key, on, *, garmin_id=None, seconds=None, recovery_drop=None, notes=None):
    """Explicitly mark one activity, or save a manual stopwatch time."""
    if (garmin_id is None) == (seconds is None):
        raise ValueError("Supply exactly one Garmin ID or elapsed time.")
    definition = con.execute(
        "SELECT first_date FROM fitness_benchmarks WHERE benchmark_id = ?", [key]
    ).fetchone()
    if not definition or on < definition[0]:
        raise ValueError("Define this benchmark first and use a date on or after its start.")
    activity_id = None
    if garmin_id is not None:
        activity = con.execute("""
            SELECT id, coalesce(elapsed_duration_seconds, duration_seconds)
            FROM activities WHERE garmin_activity_id = ? AND date = ?
        """, [garmin_id, on]).fetchone()
        if not activity:
            raise ValueError("No synced Garmin activity matches this ID and local date.")
        activity_id, seconds = activity
    if seconds is None or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Elapsed time must be a positive number of seconds.")
    values = (key, on, activity_id, seconds, recovery_drop, notes)
    existing = con.execute("""
        SELECT benchmark_id, performed_on, activity_id, elapsed_seconds, recovery_drop_bpm, notes
        FROM fitness_benchmark_results
        WHERE (benchmark_id = ? AND performed_on = ?) OR activity_id = ?
    """, [key, on, activity_id]).fetchall()
    if existing:
        if existing != [values]:
            raise ValueError("Conflicting result for this date or activity. Existing score preserved.")
        return
    con.execute("""
        INSERT INTO fitness_benchmark_results
            (benchmark_id, performed_on, activity_id, elapsed_seconds, recovery_drop_bpm, notes)
        VALUES (?, ?, ?, ?, ?, ?)
    """, values)


def _rows(con, sql, params):
    cursor = con.execute(sql, params)
    columns = [col[0] for col in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def weekly_plan(con, day):
    """Fixed morning slots only. Leave every other workout to the regular planner."""
    return _rows(con, """
        SELECT * FROM fitness_benchmark_plan WHERE week_start = ? ORDER BY scheduled_on, benchmark_id
    """, [day - timedelta(days=day.weekday())])


def report(con, key, today):
    definitions = _rows(con, "SELECT * FROM fitness_benchmarks WHERE benchmark_id = ?", [key])
    if not definitions:
        raise ValueError("Unknown benchmark.")
    results = _rows(con, """
        SELECT * FROM fitness_benchmark_progress WHERE benchmark_id = ? ORDER BY performed_on
    """, [key])
    laps = _rows(con, """
        SELECT r.performed_on, l.lap_index,
               max(l.value) FILTER (WHERE l.metric_name = 'total_elapsed_time') AS seconds,
               max(l.value) FILTER (WHERE l.metric_name = 'avg_heart_rate') AS avg_hr
        FROM fitness_benchmark_results r
        JOIN garmin_activity_lap_metrics l USING (activity_id)
        WHERE r.benchmark_id = ?
        GROUP BY r.performed_on, l.lap_index ORDER BY r.performed_on, l.lap_index
    """, [key])
    for result in results:
        result["laps"] = [lap for lap in laps if lap["performed_on"] == result["performed_on"]]
    for previous, current in zip(results, results[1:]):
        # Optional samples can be missing on either side, especially for stopwatch attempts.
        current["changes"] = {}
        for metric in ("avg_hr", "max_hr", "recovery_drop_bpm", "hr_time_in_zone_1",
                       "hr_time_in_zone_2", "hr_time_in_zone_3", "hr_time_in_zone_4", "hr_time_in_zone_5"):
            if current[metric] is not None and previous[metric] is not None:
                current["changes"][metric] = round(current[metric] - previous[metric], 3)
        if len(current["laps"]) == len(previous["laps"]):
            for lap, prior in zip(current["laps"], previous["laps"]):
                if lap["seconds"] is not None and prior["seconds"] is not None:
                    lap["seconds_saved"] = round(prior["seconds"] - lap["seconds"], 3)
    upcoming = _rows(con, """
        SELECT * FROM fitness_benchmark_plan p
        WHERE benchmark_id = ? AND scheduled_on >= ?
          AND NOT EXISTS (SELECT 1 FROM fitness_benchmark_results r
                          WHERE r.benchmark_id = p.benchmark_id
                            AND date_trunc('week', r.performed_on) = p.week_start)
        ORDER BY scheduled_on LIMIT 1
    """, [key, today])
    return {**definitions[0], "results": results, "next": upcoming[0] if upcoming else None}


def _clock(seconds):
    if seconds is None:
        return "—"
    minutes, remainder = divmod(round(seconds), 60)
    return f"{minutes}:{remainder:02d}"


def _describe(data):
    if isinstance(data, list):
        if not data:
            yield "No benchmark scheduled this week."
        for slot in data:
            yield f"{slot['scheduled_on']} AM · {slot['name']} · {slot['objective']}"
            yield slot["protocol"]
            if slot["reference_date"]:
                yield f"Previous time {_clock(slot['reference_seconds'])} on {slot['reference_date']}"
        return
    yield f"{data['name']} · {data['objective']}"
    yield data["protocol"]
    for item in data["results"]:
        change = "baseline"
        if item["previous_date"]:
            change = (f"{item['seconds_saved']:+.1f}s saved vs {item['previous_date']} "
                      f"({item['improvement_pct']:+.2f}%), "
                      f"{item['seconds_saved_from_baseline']:+.1f}s saved vs baseline")
        yield f"{item['performed_on']} · {_clock(item['elapsed_seconds'])} · {change}"
        if item["activity_id"]:
            zones = " / ".join(_clock(item[f"hr_time_in_zone_{i}"]) for i in range(1, 6))
            yield f"  HR avg / max {item['avg_hr'] or '—'} / {item['max_hr'] or '—'} bpm · Z1–5 {zones}"
        if item["recovery_drop_bpm"] is not None:
            yield f"  Recovery drop {item['recovery_drop_bpm']} bpm"
        for number, lap in enumerate(item["laps"], start=1):
            detail = f"  Lap {number} · {_clock(lap['seconds'])}"
            if lap["avg_hr"] is not None:
                detail += f" · {lap['avg_hr']:g} bpm"
            if "seconds_saved" in lap:
                detail += f" · {lap['seconds_saved']:+.1f}s saved"
            yield detail
        changes = item.get("changes", {})
        for metric, label in (("avg_hr", "Average HR"), ("max_hr", "Peak HR"),
                              ("recovery_drop_bpm", "Recovery drop")):
            if metric in changes:
                yield f"  {label} change {changes[metric]:+g} bpm"
        if item["notes"]:
            yield f"  {item['notes']}"
    if data["next"]:
        yield f"Next benchmark {data['next']['scheduled_on']} AM"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Include raw seconds and all metrics")
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("define", help="Register a fixed protocol and first appointment")
    create.add_argument("key")
    create.add_argument("--name", required=True)
    create.add_argument("--protocol", required=True)
    create.add_argument("--objective", required=True)
    create.add_argument("--first-date", type=date.fromisoformat, required=True)
    save = commands.add_parser("record", help="Save a result for this exact protocol")
    save.add_argument("key")
    save.add_argument("--on", type=date.fromisoformat, required=True)
    source = save.add_mutually_exclusive_group(required=True)
    source.add_argument("--garmin-id", type=int)
    source.add_argument("--seconds", type=float)
    save.add_argument("--recovery-drop", type=int)
    save.add_argument("--notes")
    commands.add_parser("show", help="Compare attempts and show the next date").add_argument("key")
    commands.add_parser("week", help="Show fixed slots for a week").add_argument("day", type=date.fromisoformat)
    args = parser.parse_args(argv)
    today = datetime.now(ZoneInfo(ASK_BUSINESS_TIMEZONE)).date()
    try:
        with connect(DB_PATH, read_only=args.action in ("show", "week")) as con:
            if args.action == "define":
                init_benchmark_schema(con)
                define(con, args.key, args.name, args.protocol, args.objective, args.first_date)
            elif args.action == "record":
                record(con, args.key, args.on, garmin_id=args.garmin_id, seconds=args.seconds,
                       recovery_drop=args.recovery_drop, notes=args.notes)
            data = weekly_plan(con, args.day) if args.action == "week" else report(con, args.key, today)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(data, default=str, indent=2) if args.json else "\n".join(_describe(data)))


if __name__ == "__main__":
    main()
