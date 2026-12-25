"""Read-only operational summaries. Never expose run arguments, IDs or payloads."""
from datetime import datetime, timedelta

from config.database import connect, DatabaseLockTimeout
from config.settings import DB_PATH
from scheduler.history import PHOENIX, recent_runs, status
from scheduler.jobs import JOBS
from scripts.production_health import market_day


def next_slot(job, now):
    if not job.schedule:
        return None
    day = now.date()
    for offset in range(33):
        slot = datetime.combine(day + timedelta(days=offset), job.schedule[0], tzinfo=PHOENIX)
        if slot > now and job.due(slot) == slot:
            return slot.isoformat()


def snapshot(db=DB_PATH, now=None):
    now = now or datetime.now(PHOENIX)
    states = status(db, now)
    result = {"asOf": now.isoformat(), "jobs": [], "queues": [], "datasets": []}
    for job in JOBS:
        row = states[job.name]
        state = row["status"]
        if row.get("due_status") == "unobserved" and row.get("started"):
            due = datetime.fromisoformat(row["last_due"])
            grace = timedelta(minutes=35 if job.name == "fitness.sync" else 5)
            if now >= due + grace and datetime.fromisoformat(row["started"]) < due:
                state = "missed"
        if job.name == "notifications.deliver" and row.get("started"):
            if now - datetime.fromisoformat(row["started"]) > timedelta(minutes=5):
                state = "overdue"
        history = [{key: run.get(key) for key in (
            "started", "status", "attempt", "records", "elapsed_ms", "lock_wait_ms", "error_type"
        )} for run in recent_runs(db, job.name, 6)]
        result["jobs"].append(dict(
            name=job.name,
            state=state,
            trigger=job.trigger,
            execution=job.execution,
            timeout_seconds=job.timeout_seconds,
            failure_alert=job.failure_alert,
            next=next_slot(job, now),
            success=row.get("last_success"),
            history=history,
        ))
    try:
        with connect(db, read_only=True, timeout=2) as con:
            for label, table, condition in (
                ("Messages", "outbox", "status='pending'"),
                ("Media", "media_ingestion_jobs", "status IN ('queued','retry_wait','processing')"),
                ("Needs review", "media_ingestion_jobs", "status='needs_review'"),
            ):
                count, age = con.execute(f"""SELECT count(*), date_diff('minute', min(created_at),
                    localtimestamp) FROM {table} WHERE {condition}""").fetchone()
                result["queues"].append(dict(name=label, count=count, minutes=age))
            equity, btc = con.execute("""SELECT max(date) FILTER (WHERE NOT ends_with(ticker,'-USD')),
                max(date) FILTER (WHERE ticker='BTC-USD') FROM stock_watchlist WHERE closing_price IS NOT NULL""").fetchone()
            signals = con.execute("""SELECT max(date) FROM stock_signals
                WHERE timeframe='daily' AND NOT ends_with(ticker,'-USD')""").fetchone()[0]
            day = (now - timedelta(hours=17, minutes=35)).date()
            trading = market_day(day)
            for name, value, expected in (("Stocks", equity, trading), ("Bitcoin", btc, day),
                                           ("Signals", signals, trading)):
                result["datasets"].append(dict(name=name, date=str(value) if value else None,
                                               stale=value is None or value < expected))
    except DatabaseLockTimeout:
        result["busy"] = True
    return result
