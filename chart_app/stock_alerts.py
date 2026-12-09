"""Read the weekday equity alert events used for Telegram delivery."""
from config.database import connect
from config.settings import DB_PATH

PAGE_SIZE = 15


def list_stock_alerts(before: str | None = None) -> dict:
    """Return recent alerts and a cursor for the next page, regardless of delivery status."""
    with connect(DB_PATH, read_only=True, timeout=2) as con:
        rows = con.execute(
            """
            WITH alerts AS (
                SELECT id, occurred_at,
                       json_extract_string(payload, '$.ticker') AS ticker,
                       json_extract_string(payload, '$.date') AS alert_date,
                       json_extract_string(payload, '$.alert_type') AS alert_type,
                       json_extract_string(payload, '$.message') AS message
                FROM events
                WHERE event_type = 'stock_alert_created' AND subject_type = 'stock_alert'
            )
            SELECT id, ticker, alert_date, alert_type, message
            FROM alerts
            WHERE alert_type IN ('golden_cross', 'death_cross',
                                 'supertrend_weekly_bullish', 'supertrend_weekly_bearish')
              AND ticker <> '' AND NOT ends_with(ticker, '-USD')
              AND TRY_CAST(alert_date AS DATE) IS NOT NULL AND message <> ''
              AND (? IS NULL OR (alert_date, occurred_at, id) < (
                  SELECT (alert_date, occurred_at, id) FROM alerts WHERE id = ?
              ))
            ORDER BY alert_date DESC, occurred_at DESC, id DESC
            LIMIT ?
            """,
            [before, before, PAGE_SIZE + 1],
        ).fetchall()

    return {
        "alerts": [
            {"id": event_id, "ticker": ticker, "date": day, "alert_type": kind, "message": message}
            for event_id, ticker, day, kind, message in rows[:PAGE_SIZE]
        ],
        "next_before": rows[PAGE_SIZE - 1][0] if len(rows) > PAGE_SIZE else None,
    }
