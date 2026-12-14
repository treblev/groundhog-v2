"""Read the weekday equity alert events used for Telegram delivery."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from pandas.tseries.holiday import (
    AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr,
    USMemorialDay, USPresidentsDay, USThanksgivingDay, nearest_workday, sunday_to_monday,
)

from config.database import connect
from config.settings import DB_PATH

PAGE_SIZE = 15
PHOENIX = ZoneInfo("America/Phoenix")
MARKET_HOLIDAYS = AbstractHolidayCalendar(rules=[
    Holiday("New Year", month=1, day=1, observance=sunday_to_monday),
    USMartinLutherKingJr, USPresidentsDay, GoodFriday, USMemorialDay,
    Holiday("Juneteenth", month=6, day=19, observance=nearest_workday, start_date="2022-01-01"),
    Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
    USLaborDay, USThanksgivingDay, Holiday("Christmas", month=12, day=25, observance=nearest_workday),
])


def run_status(con, now):
    due = now.date()
    if now.time() < time(17):
        due -= timedelta(days=1)
    holidays = MARKET_HOLIDAYS.holidays(due - timedelta(days=10), due).date
    while due.weekday() >= 5 or due in holidays:
        due -= timedelta(days=1)
    rows = con.execute("""
        SELECT r.status, r.finished_at,
               try_cast(json_extract_string(e.payload, '$.new_alert_count') AS INTEGER)
        FROM agent_runs r LEFT JOIN events e
          ON e.subject_id = r.id AND e.event_type = 'daily_stocks_completed'
        WHERE r.job_name = 'daily_stocks' AND r.finished_at IS NOT NULL
          AND r.status IN ('succeeded', 'failed')
        QUALIFY row_number() OVER (PARTITION BY r.status ORDER BY r.finished_at DESC) = 1
        ORDER BY r.finished_at DESC
    """).fetchall()
    success = next((row for row in rows if row[0] == "succeeded"), None)
    status = "stale"
    if rows and rows[0][1] >= datetime.combine(due, time(17)):
        status = rows[0][0]
    return {
        "status": status, "due": due.isoformat(),
        "success": success[1].replace(tzinfo=PHOENIX).isoformat() if success else None,
        "failed": rows[0][1].replace(tzinfo=PHOENIX).isoformat() if status == "failed" else None,
        "count": success[2] if success else None,
    }

ELIGIBLE_ALERTS = """
WITH alerts AS (
    SELECT id, occurred_at,
           json_extract_string(payload, '$.ticker') AS ticker,
           json_extract_string(payload, '$.date') AS alert_date,
           json_extract_string(payload, '$.alert_type') AS alert_type,
           json_extract_string(payload, '$.level') AS level,
           json_extract_string(payload, '$.direction') AS direction,
           json_extract_string(payload, '$.message') AS message
    FROM events
    WHERE event_type = 'stock_alert_created' AND subject_type = 'stock_alert'
), eligible AS (
    SELECT *
    FROM alerts
    WHERE alert_type IN ('golden_cross', 'death_cross', 'price_level',
                         'supertrend_weekly_bullish', 'supertrend_weekly_bearish')
      AND ticker <> '' AND NOT ends_with(ticker, '-USD')
      AND TRY_CAST(alert_date AS DATE) IS NOT NULL AND message <> ''
)
"""


def list_stock_alerts(before: str | None = None, *, ticker: str | None = None,
                      from_date: str | None = None, to_date: str | None = None,
                      alert_types: list[str] | None = None, include_tickers: bool = False) -> dict:
    """Filter the complete feed before applying its stable page cursor."""
    with connect(DB_PATH, read_only=True, timeout=2) as con:
        if include_tickers:
            run = run_status(con, datetime.now(PHOENIX))
            tickers = con.execute(
                ELIGIBLE_ALERTS + "SELECT DISTINCT ticker FROM eligible ORDER BY ticker"
            ).fetchall()
        rows = con.execute(
            ELIGIBLE_ALERTS + """
            SELECT id, ticker, alert_date, alert_type, message, level, direction FROM eligible
            WHERE (? IS NULL OR ticker = ?)
              AND (? IS NULL OR TRY_CAST(alert_date AS DATE) >= TRY_CAST(? AS DATE))
              AND (? IS NULL OR TRY_CAST(alert_date AS DATE) <= TRY_CAST(? AS DATE))
              AND (? OR list_contains(?, alert_type))
              AND (? IS NULL OR (alert_date, occurred_at, id) < (
                  SELECT (alert_date, occurred_at, id) FROM alerts WHERE id = ?
              ))
            ORDER BY alert_date DESC, occurred_at DESC, id DESC
            LIMIT ?
            """,
            [ticker, ticker, from_date, from_date, to_date, to_date,
             not alert_types, alert_types or [], before, before, PAGE_SIZE + 1],
        ).fetchall()

    result = {
        "alerts": [
            {"id": event_id, "ticker": ticker, "date": day, "alert_type": kind, "message": message,
             **({"level": level, "direction": direction} if kind == "price_level" else {})}
            for event_id, ticker, day, kind, message, level, direction in rows[:PAGE_SIZE]
        ],
        "next_before": rows[PAGE_SIZE - 1][0] if len(rows) > PAGE_SIZE else None,
    }
    if include_tickers:
        result["run"] = run
        result["tickers"] = [row[0] for row in tickers]
    return result
