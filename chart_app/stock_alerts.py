"""Read the weekday equity alert events used for Telegram delivery."""
from config.database import connect
from config.settings import DB_PATH

PAGE_SIZE = 15

ELIGIBLE_ALERTS = """
WITH alerts AS (
    SELECT id, occurred_at,
           json_extract_string(payload, '$.ticker') AS ticker,
           json_extract_string(payload, '$.date') AS alert_date,
           json_extract_string(payload, '$.alert_type') AS alert_type,
           json_extract_string(payload, '$.message') AS message
    FROM events
    WHERE event_type = 'stock_alert_created' AND subject_type = 'stock_alert'
), eligible AS (
    SELECT *
    FROM alerts
    WHERE alert_type IN ('golden_cross', 'death_cross',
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
            tickers = con.execute(
                ELIGIBLE_ALERTS + "SELECT DISTINCT ticker FROM eligible ORDER BY ticker"
            ).fetchall()
        rows = con.execute(
            ELIGIBLE_ALERTS + """
            SELECT id, ticker, alert_date, alert_type, message FROM eligible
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
            {"id": event_id, "ticker": ticker, "date": day, "alert_type": kind, "message": message}
            for event_id, ticker, day, kind, message in rows[:PAGE_SIZE]
        ],
        "next_before": rows[PAGE_SIZE - 1][0] if len(rows) > PAGE_SIZE else None,
    }
    if include_tickers:
        result["tickers"] = [row[0] for row in tickers]
    return result
