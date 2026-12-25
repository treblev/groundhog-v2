"""Operational command surface for Groundhog's scheduled service tasks."""
import argparse
import json
import signal
import sys
import traceback
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

import duckdb
from scheduler.history import track
from config.database import connect as connect_db

from agent.activity_progress import generate_activity_progress_notes
from agent.events import event_id_for, record_event
from agent.outbox import enqueue_event
from agent.runs import finish_run, record_start_failure, start_run
from agent.summaries import generate_daily_summary, generate_weekly_review, prioritize_pending_outbox
from analytics import alerts, signals
from config.settings import DB_PATH
from ingestion import stocks
from ingestion.schema import init_db

DAILY_STOCKS_JOB = "daily_stocks"
WEEKEND_CRYPTO_JOB = "weekend_crypto_prices"
PHOENIX = ZoneInfo("America/Phoenix")


def _json_default(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"{type(value).__name__} is not JSON serializable")


def _activity_notification(content: dict) -> str:
    """Format generated activity facts as a compact user-facing notification."""
    lines = [
        f"Garmin activity summary: {content['period_start']} through {content['period_end']}",
    ]
    steps = content.get("daily_steps", {}).get("target", {})
    if steps.get("days_recorded"):
        step_line = (
            f"Daily steps: {steps['total_steps']:,} total "
            f"({steps['average_daily_steps']:,.0f}/day average across "
            f"{steps['days_recorded']} recorded day(s))"
        )
        change = content.get("daily_steps", {}).get("change_from_previous", {}).get("total_steps_percent")
        if change is not None:
            step_line += f"; {change:+.1f}% vs previous period"
        lines.append(step_line + ".")
    else:
        lines.append("Daily steps: no health-metric step totals were recorded for this period.")
    if content.get("rollup", {}).get("narrative"):
        lines.append(content["rollup"]["narrative"])
    lines.extend(
        item["narrative"]
        for item in content.get("activities", [])
        if item.get("narrative")
    )
    return "\n".join(lines)


def query_data(sql: str, max_rows: int = 100) -> dict:
    """Run one read-only DuckDB query and return JSON-ready rows."""
    if max_rows < 1:
        raise ValueError("max_rows must be at least 1.")
    statement = sql.strip()
    if not statement:
        raise ValueError("SQL query cannot be empty.")
    if not statement.upper().startswith(("SELECT", "WITH", "EXPLAIN")):
        raise ValueError("Only read-only SELECT, WITH, and EXPLAIN queries are allowed.")

    con = connect_db(str(DB_PATH), read_only=True)
    try:
        result = con.execute(statement)
        columns = [column[0] for column in result.description]
        rows = result.fetchmany(max_rows + 1)
    finally:
        con.close()

    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    return {
        "columns": columns,
        "rows": [dict(zip(columns, row)) for row in rows],
        "truncated": truncated,
    }


def inspect_schema(table: str | None = None) -> list[dict]:
    """Return table and column metadata for building Groundhog data queries."""
    con = connect_db(str(DB_PATH), read_only=True)
    try:
        if table:
            rows = con.execute(
                """
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'main' AND table_name = ?
                ORDER BY ordinal_position
                """,
                [table],
            ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'main'
                ORDER BY table_name, ordinal_position
                """
            ).fetchall()
    finally:
        con.close()
    return [
        {"table": row[0], "column": row[1], "type": row[2]}
        for row in rows
    ]


def _finish_run(
    run_id: str,
    job_name: str,
    status: str,
    error_text: str | None = None,
    summary: dict | None = None,
) -> None:
    con = connect_db(str(DB_PATH))
    try:
        con.execute("BEGIN")
        finish_run(con, run_id, status, error_text)
        event_type = "job_completed" if status == "succeeded" else "job_failed"
        record_event(
            con,
            event_type=event_type,
            source="groundhog_service",
            subject_type="agent_run",
            subject_id=run_id,
            payload={
                "job_name": job_name,
                "status": status,
                "error_text": error_text,
                **({"summary": summary} if summary else {}),
            },
            dedupe_key=f"agent_run:{run_id}:{event_type}",
        )
        if status == "failed":
            enqueue_event(con, event_id_for(f"agent_run:{run_id}:{event_type}"))
        elif job_name == DAILY_STOCKS_JOB and summary:
            summary_key = f"daily_stocks_completed:{run_id}"
            if record_event(
                con,
                event_type="daily_stocks_completed",
                source="groundhog_service",
                subject_type="agent_run",
                subject_id=run_id,
                payload=summary,
                dedupe_key=summary_key,
            ):
                enqueue_event(con, event_id_for(summary_key))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def _start_market_run(job_name: str) -> str:
    try:
        init_db(DB_PATH)
        with connect_db(str(DB_PATH)) as con:
            return start_run(con, job_name)
    except Exception as error:
        try:
            record_start_failure(DB_PATH, job_name, error)
        except OSError:
            print("Could not persist startup failure", file=sys.stderr)
        raise


def run_daily_stocks() -> None:
    """Run daily stock ingestion, analytics, and alert generation."""
    with track("markets.daily", DB_PATH) as outcome:
        _daily_stocks(outcome)


def _daily_stocks(outcome):
    run_id = _start_market_run(DAILY_STOCKS_JOB)

    try:
        con = connect_db(str(DB_PATH), read_only=True)
        try:
            alert_count_before = con.execute("SELECT COUNT(*) FROM stock_alerts").fetchone()[0]
        finally:
            con.close()
        print("--- Fetching prices ---")
        stock_stats = stocks.run()
        if not isinstance(stock_stats, dict):
            stock_stats = {}
        print("--- Computing signals ---")
        signals.run()
        print("--- Checking alerts ---")
        alerts.run()
    except Exception:
        error_text = traceback.format_exc()
        _finish_run(run_id, DAILY_STOCKS_JOB, "failed", error_text)
        raise
    else:
        con = connect_db(str(DB_PATH), read_only=True)
        try:
            alert_count_after = con.execute("SELECT COUNT(*) FROM stock_alerts").fetchone()[0]
            latest_price_date = con.execute("SELECT MAX(date) FROM stock_watchlist").fetchone()[0]
        finally:
            con.close()
        new_alert_count = alert_count_after - alert_count_before
        no_data = stock_stats.get("no_data", [])
        errors = stock_stats.get("errors", [])
        fallback_tickers = stock_stats.get("fallback_tickers", [])
        issues = [*no_data, *(item["ticker"] for item in errors if "ticker" in item)]
        message = (
            f"Daily stocks completed: {new_alert_count} new alert(s); "
            f"{stock_stats.get('rows_inserted', 0)} price row(s) inserted; "
            f"prices through {latest_price_date}."
        )
        outcome.records = stock_stats.get("rows_inserted", 0)
        if issues:
            outcome.status = "partial"
            message += f" Data issues: {', '.join(issues)}."
        if fallback_tickers:
            message += f" Intraday fallback used: {', '.join(fallback_tickers)}."
        _finish_run(
            run_id,
            DAILY_STOCKS_JOB,
            "succeeded",
            summary={
                "message": message,
                "job_name": DAILY_STOCKS_JOB,
                "status": "succeeded",
                "new_alert_count": new_alert_count,
                "latest_price_date": latest_price_date,
                "rows_inserted": stock_stats.get("rows_inserted", 0),
                "fallback_tickers": fallback_tickers,
                "no_data": no_data,
                "errors": errors,
            },
        )


def run_weekend_crypto_prices() -> None:
    """Fetch the weekend BTC-USD price without rerunning equities or alerts."""
    with track("markets.weekend", DB_PATH) as outcome:
        _weekend_crypto(outcome)


def _weekend_crypto(outcome):
    run_id = _start_market_run(WEEKEND_CRYPTO_JOB)

    try:
        print("--- Fetching weekend BTC-USD price ---")
        quote = stocks.fetch_latest_intraday_price("BTC-USD")
        if quote is None:
            print("No intraday BTC-USD quote returned; falling back to daily history.")
            stats = stocks.run(tickers={"BTC-USD"})
            outcome.records = stats["rows_inserted"]
            if stats["errors"] or stats["no_data"]:
                outcome.status = "partial"
        else:
            con = connect_db(str(DB_PATH))
            try:
                stocks.upsert_current_price(con, quote)
            finally:
                con.close()
            outcome.records = 1
            print(f"Stored BTC-USD price for {quote[0]}.")
    except Exception:
        error_text = traceback.format_exc()
        _finish_run(run_id, WEEKEND_CRYPTO_JOB, "failed", error_text)
        raise
    else:
        _finish_run(run_id, WEEKEND_CRYPTO_JOB, "succeeded")


def get_status() -> dict:
    """Return a compact operational snapshot without contacting any model."""
    init_db(DB_PATH)
    con = connect_db(str(DB_PATH), read_only=True)
    try:
        latest = con.execute(
            """
            SELECT job_name, status, started_at, finished_at, error_text
            FROM agent_runs
            ORDER BY started_at DESC
            LIMIT 1
            """
        ).fetchone()
        pending_outbox_count = con.execute(
            "SELECT COUNT(*) FROM outbox WHERE status = 'pending'"
        ).fetchone()[0]
        recent_event_count = con.execute(
            "SELECT COUNT(*) FROM events WHERE occurred_at >= CURRENT_TIMESTAMP - INTERVAL 1 DAY"
        ).fetchone()[0]
    finally:
        con.close()

    return {
        "latest_run": (
            {
                "job_name": latest[0],
                "status": latest[1],
                "started_at": latest[2],
                "finished_at": latest[3],
                "error_text": latest[4],
            }
            if latest
            else None
        ),
        "pending_outbox_count": pending_outbox_count,
        "recent_event_count": recent_event_count,
    }


def due_tasks(
    now: datetime,
    last_daily_stocks_run: datetime | None,
    last_weekend_crypto_run: datetime | None = None,
) -> list[str]:
    """Return scheduled tasks due at a Phoenix-local time."""
    if now.tzinfo is None:
        raise ValueError("now must include a timezone.")
    local_now = now.astimezone(PHOENIX)
    def ran_today(last_run: datetime | None) -> bool:
        if last_run is None:
            return False
        if last_run.tzinfo is None:
            last_run = last_run.replace(tzinfo=PHOENIX)
        return last_run.astimezone(PHOENIX).date() == local_now.date()

    due = []
    if local_now.weekday() < 5 and local_now.hour >= 17 and not ran_today(last_daily_stocks_run):
        due.append("daily-stocks")
    if local_now.weekday() >= 5 and local_now.hour >= 17 and not ran_today(last_weekend_crypto_run):
        due.append("weekend-crypto-prices")
    return due


def _last_run(job_name: str) -> datetime | None:
    con = connect_db(str(DB_PATH), read_only=True)
    try:
        row = con.execute(
            """
            SELECT MAX(started_at)
            FROM agent_runs
            WHERE job_name = ?
            """,
            [job_name],
        ).fetchone()
        return row[0] if row and row[0] else None
    finally:
        con.close()


def run_daemon(poll_seconds: int = 60) -> None:
    """Poll for due work until systemd asks the process to stop."""
    if poll_seconds < 1:
        raise ValueError("poll_seconds must be at least 1.")

    init_db(DB_PATH)
    stop_event = Event()

    def stop(_signum, _frame) -> None:
        print("Groundhog daemon stopping.")
        stop_event.set()

    previous_term = signal.signal(signal.SIGTERM, stop)
    previous_int = signal.signal(signal.SIGINT, stop)
    print(f"Groundhog daemon started; polling every {poll_seconds} seconds.")
    try:
        while not stop_event.is_set():
            for task in due_tasks(
                datetime.now(PHOENIX),
                _last_run(DAILY_STOCKS_JOB),
                _last_run(WEEKEND_CRYPTO_JOB),
            ):
                if task == "daily-stocks":
                    run_daily_stocks()
                elif task == "weekend-crypto-prices":
                    run_weekend_crypto_prices()
            stop_event.wait(poll_seconds)
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        signal.signal(signal.SIGINT, previous_int)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run and inspect Groundhog service tasks.")
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", help="Run a scheduled Groundhog task.")
    run_parser.add_argument("job", choices=["daily-stocks", "weekend-crypto-prices"])
    commands.add_parser("status", help="Print the latest service status as JSON.")
    query_parser = commands.add_parser("query", help="Run one read-only SQL query and print JSON.")
    query_parser.add_argument("--sql", required=True, help="A SELECT, WITH, or EXPLAIN query.")
    query_parser.add_argument("--max-rows", type=int, default=100, help="Maximum returned rows (default: 100).")
    schema_parser = commands.add_parser("schema", help="Print table and column metadata as JSON.")
    schema_parser.add_argument("--table", help="Optional table name to inspect.")
    daemon_parser = commands.add_parser("daemon", help="Poll for and run due Groundhog tasks.")
    daemon_parser.add_argument("--poll-seconds", type=int, default=60)
    summary_parser = commands.add_parser("summarize", help="Generate a local derived summary.")
    summary_parser.add_argument("kind", choices=["daily", "weekly", "activity"])
    summary_parser.add_argument("--date", type=date.fromisoformat)
    summary_parser.add_argument(
        "--period",
        choices=["weekly", "monthly"],
        help="Required period grain for summarize activity.",
    )
    summary_parser.add_argument(
        "--notify",
        action="store_true",
        help="Queue a weekly review or deliver a weekly activity summary.",
    )
    args = parser.parse_args(argv)

    if args.command == "run":
        if args.job == "daily-stocks":
            run_daily_stocks()
        else:
            run_weekend_crypto_prices()
        return 0

    if args.command == "daemon":
        run_daemon(args.poll_seconds)
        return 0

    if args.command == "summarize":
        if args.kind == "daily" and args.date is None:
            parser.error("summarize daily requires --date YYYY-MM-DD")
        if args.kind == "daily" and args.notify:
            parser.error("--notify is not supported for daily summaries")
        if args.kind == "activity" and args.notify and args.period != "weekly":
            parser.error("--notify is supported only for weekly activity summaries")
        if args.kind == "activity" and args.period is None:
            parser.error("summarize activity requires --period weekly|monthly")
        if args.kind != "activity" and args.period is not None:
            parser.error("--period is supported only for activity summaries")
        if args.kind == "daily":
            return _summarize(args)
        name = "journal.review" if args.kind == "weekly" else f"fitness.progress.{args.period}"
        with track(name, DB_PATH, occurrence=args.date.isoformat() if args.date else None) as outcome:
            return _summarize(args, outcome)

    if args.command == "query":
        try:
            result = query_data(args.sql, args.max_rows)
        except (duckdb.Error, ValueError) as error:
            print(json.dumps({"error": str(error)}), file=sys.stderr)
            return 2
        print(json.dumps(result, default=_json_default, sort_keys=True))
        return 0

    if args.command == "schema":
        print(json.dumps(inspect_schema(args.table), sort_keys=True))
        return 0

    print(json.dumps(get_status(), default=_json_default, sort_keys=True))
    return 0


def _summarize(args, outcome=None):
    review_date = args.date
    if args.kind == "weekly" and review_date is None:
        from agent.weekly_reviewer import latest_completed_week_end

        review_date = latest_completed_week_end(datetime.now(PHOENIX).date())
    init_db(DB_PATH)
    if args.kind == "weekly":
        content = generate_weekly_review(Path(DB_PATH), review_date)
    con = connect_db(str(DB_PATH))
    try:
        prioritize_pending_outbox(con)
        if args.kind == "daily":
            content = generate_daily_summary(con, review_date)
        elif args.kind == "activity":
            content = generate_activity_progress_notes(
                con, args.period, review_date, today=datetime.now(PHOENIX).date()
            )
        if args.kind == "weekly":
            outcome.records = 1
        elif args.kind == "activity" and "activities" in content:
            outcome.records = len(content["activities"]) + 1
        if args.kind == "weekly" and args.notify:
            weekly_review_key = f"weekly_review_generated:{review_date.isoformat()}"
            if record_event(
                con,
                event_type="weekly_review_generated",
                source="groundhog_service",
                subject_type="weekly_review",
                subject_id=review_date.isoformat(),
                payload={
                    "message": content,
                    "week_start": (review_date - timedelta(days=6)).isoformat(),
                    "week_end": review_date.isoformat(),
                },
                dedupe_key=weekly_review_key,
            ):
                enqueue_event(con, event_id_for(weekly_review_key))
            prioritize_pending_outbox(con)
    finally:
        con.close()
    if args.kind == "weekly" and args.notify:
        print(f"Weekly review queued for week ending {review_date}.")
    elif args.kind == "activity" and args.notify:
        print(_activity_notification(content))
    else:
        print(json.dumps(content, default=_json_default, sort_keys=True) if isinstance(content, dict) else content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
