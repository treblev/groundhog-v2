"""Read-only health report for the System76 deployment. Run as the OpenClaw user."""
import json
import os
from datetime import datetime, time, timedelta
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import duckdb
from agent.runs import startup_failure_path
from chart_app.stock_alerts import MARKET_HOLIDAYS, PHOENIX
from config.database import connect
from config.settings import DB_PATH

# Phoenix wall times and Python weekdays. The monthly job runs on the first.
JOBS = {
    "groundhog-daily-stocks": (time(17), range(5)),
    "groundhog-garmin-sync": (time(17), range(7)),
    "groundhog-playmetrics-reminder": (time(16, 30), range(1, 5)),
    "groundhog-weekly-review": (time(17), (6,)),
    "groundhog-activity-progress-weekly": (time(18), (6,)),
    "groundhog-activity-progress-monthly": (time(18, 10), None),
    "groundhog-outbox-telegram": None,
}
SERVICES = ("openclaw-gateway.service", "groundhog-media-worker.service", "groundhog-chart.service")
TIMER = "groundhog-crypto.timer"
CRYPTO = "groundhog-crypto.service"
GRACE = timedelta(minutes=5)


def command(*args):
    return subprocess.check_output(
        args, text=True, stderr=subprocess.DEVNULL, timeout=15,
        env={**os.environ, "LC_ALL": "C", "TZ": PHOENIX.key},
    )


def unit_state(name):
    fields = ("ActiveState", "SubState", "Result", "ExecMainStatus", "WorkingDirectory",
              "LastTriggerUSec", "ExecMainStartTimestamp")
    raw = command("systemctl", "--user", "show", name, *("-p" + field for field in fields))
    return dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)


def last_due(now, scheduled_time, weekdays):
    day = now.date()
    if now.time() < scheduled_time:
        day -= timedelta(days=1)
    if weekdays is None:
        day = day.replace(day=1)
    else:
        while day.weekday() not in weekdays:
            day -= timedelta(days=1)
    return datetime.combine(day, scheduled_time)


def market_day(day):
    holidays = MARKET_HOLIDAYS.holidays(day - timedelta(days=10), day).date
    while day.weekday() >= 5 or day in holidays:
        day -= timedelta(days=1)
    return day


def systemd_time(value):
    if not value or value == "n/a":
        return None
    return datetime.strptime(value.rsplit(" ", 1)[0], "%a %Y-%m-%d %H:%M:%S")


def cron_time(value):
    return datetime.fromtimestamp(value / 1000, PHOENIX).replace(tzinfo=None) if value else None


def check_cron(jobs, now, problems):
    report = {}
    for name in sorted(JOBS):
        job = jobs.get(name, {})
        state = job.get("state", {})
        last = cron_time(state.get("lastRunAtMs"))
        upcoming = cron_time(state.get("nextRunAtMs"))
        status = state.get("lastRunStatus")
        due = last_due(now, *JOBS[name]) if JOBS[name] else None
        report[name] = {"due": due, "last": last, "next": upcoming, "status": status}
        if not job.get("enabled"):
            problems.append(f"{name}: missing or disabled")
        elif status in ("error", "skipped"):
            problems.append(f"{name}: scheduler reported failure")
        elif upcoming is None or upcoming < now - GRACE:
            problems.append(f"{name}: missing or overdue next trigger")
        elif due and now >= due + GRACE and (not last or last < due):
            problems.append(f"{name}: missed scheduled start")
        elif not due and (not last or last < now - GRACE):
            problems.append(f"{name}: no recent delivery poll")
    return report


def startup_failure(job, due, started):
    try:
        record = json.loads(startup_failure_path(DB_PATH, job).read_text())
    except FileNotFoundError:
        return None
    at = datetime.fromisoformat(record["at"]).astimezone(PHOENIX).replace(tzinfo=None)
    if at >= due and (not started or at > started):
        return {"at": at, "error_type": record["error_type"]}
    return None


def check_markets(con, now, cron, units, problems):
    result = {}
    for job, weekend in (("daily_stocks", False), ("weekend_crypto_prices", True)):
        due = last_due(now, time(17), (5, 6)) if weekend else cron["groundhog-daily-stocks"]["due"]
        row = con.execute("""
            SELECT started_at, finished_at, status FROM agent_runs
            WHERE job_name = ? ORDER BY started_at DESC LIMIT 1
        """, [job]).fetchone()
        started, finished, status = row or (None, None, None)
        trigger = (systemd_time(units[TIMER].get("LastTriggerUSec")) if weekend
                   else cron["groundhog-daily-stocks"]["last"])
        result[job] = {"due": due, "trigger": trigger, "started": started,
                       "finished": finished, "status": status}
        failure = startup_failure(job, due, started)
        if failure:
            result[job]["startup_failure"] = failure
            problems.append(f"{job}: startup failed ({failure['error_type']})")
        if status == "failed":
            problems.append(f"{job}: latest recorded run failed")
        if weekend and now >= due + GRACE and (not trigger or trigger < due):
            problems.append(f"{job}: missed scheduled start")
        elif trigger and trigger >= due and now >= trigger + GRACE and (not started or started < due):
            problems.append(f"{job}: trigger without a run record")
        elif status == "running" and started and now - started > timedelta(hours=1):
            problems.append(f"{job}: run still open after one hour")

    prices, bitcoin = con.execute("""
        SELECT max(date) FILTER (WHERE NOT ends_with(ticker, '-USD')),
               max(date) FILTER (WHERE ticker = 'BTC-USD') FROM stock_watchlist
    """).fetchone()
    signals = con.execute("""
        SELECT max(date) FROM stock_signals
        WHERE timeframe = 'daily' AND NOT ends_with(ticker, '-USD')
    """).fetchone()[0]
    daily = result["daily_stocks"]["due"]
    crypto = result["weekend_crypto_prices"]["due"]
    expected = market_day(daily.date())
    freshness = {"equity prices": prices, "equity signals": signals, "BTC-USD": bitcoin}
    for name, actual in freshness.items():
        deadline = max(daily, crypto) if name == "BTC-USD" else daily
        target = deadline.date() if name == "BTC-USD" else expected
        if now >= deadline + GRACE and (actual is None or actual < target):
            problems.append(f"{name}: stale output, expected at least {target}")
    return {"runs": result, "latest_dates": freshness}


def report(now, jobs, units, con):
    problems = []
    cron = check_cron(jobs, now, problems)
    for name in (*SERVICES, TIMER):
        if units[name].get("ActiveState") != "active":
            problems.append(f"{name}: inactive or failed")
    crypto = units[CRYPTO]
    if crypto.get("ActiveState") == "failed" or crypto.get("Result") not in ("success", None):
        problems.append(f"{CRYPTO}: failed (exit {crypto.get('ExecMainStatus', '?')})")
    processes = {name: state.get("ActiveState") for name, state in units.items()}
    queues = {
        "pending_outbox": con.execute("SELECT count(*) FROM outbox WHERE status = 'pending'").fetchone()[0],
        "media_needs_review": con.execute(
            "SELECT count(*) FROM media_ingestion_jobs WHERE status = 'needs_review'"
        ).fetchone()[0],
    }
    return {"as_of_phoenix": now, "cron": cron, "units": processes, "queues": queues,
            "markets": check_markets(con, now, cron, units, problems), "problems": problems}


def main():
    try:
        schedule = json.loads(command("openclaw", "cron", "list", "--all", "--json"))
        jobs = {job["name"]: job for job in schedule["jobs"]}
        units = {name: unit_state(name) for name in (*SERVICES, TIMER, CRYPTO)}
        now = datetime.now(PHOENIX).replace(tzinfo=None)
        with connect(DB_PATH, read_only=True, timeout=5) as con:
            snapshot = report(now, jobs, units, con)
        releases = {}
        for name, state in units.items():
            path = state.get("WorkingDirectory")
            if name.startswith("groundhog-") and path:
                releases[name] = {
                    "checkout": path,
                    "head": command("git", "-C", path, "rev-parse", "--short", "HEAD").strip(),
                    "tracked_changes": bool(command("git", "-C", path, "status", "--porcelain", "-uno")),
                }
        snapshot["releases"] = releases
        if len({r["head"] for r in releases.values()}) > 1:
            snapshot["problems"].append("Groundhog services use different revisions")
        if len({r["checkout"] for r in releases.values()}) > 1:
            snapshot["problems"].append("Groundhog services use multiple checkouts")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, duckdb.Error) as error:
        print(json.dumps({"incomplete": type(error).__name__}))
        return 2
    print(json.dumps(snapshot, indent=2, default=str))
    return int(bool(snapshot["problems"]))


if __name__ == "__main__":
    sys.exit(main())
