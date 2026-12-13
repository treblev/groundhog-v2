"""Create independent daily close rules for tracked equities."""
import re
from decimal import Decimal

from chart_app.data import normalize_ticker
from config.database import connect
from config.settings import DB_PATH, load_watchlist


def eligible_symbols(symbols):
    return {symbol for symbol in symbols if not symbol.endswith("-USD")}


def validate_rule(ticker, level, direction):
    ticker = normalize_ticker(ticker)
    if ticker not in eligible_symbols(symbol for symbol, _ in load_watchlist()):
        raise ValueError("Choose a stock on the configured watchlist.")
    if direction not in ("above", "below"):
        raise ValueError("Choose crosses above or crosses below.")
    if not re.fullmatch(r"[0-9]{1,16}(?:[.][0-9]{1,2})?", level) or Decimal(level) <= 0:
        raise ValueError("Enter a positive price with up to two decimal places.")
    return [ticker, Decimal(level), direction]


def check_unique(con, values, exclude=None):
    if con.execute("""
        SELECT 1 FROM price_alert_rules
        WHERE ticker = ? AND level = ? AND direction = ? AND status = 'watching'
          AND id IS DISTINCT FROM ?::UUID
    """, [*values, exclude]).fetchone():
        raise ValueError("An identical alert is already watching this stock.")


def create_rule(ticker, level, direction):
    values = validate_rule(ticker, level, direction)
    ticker = values[0]
    with connect(DB_PATH, timeout=2) as con:
        # The managed connection holds the database lock across both statements.
        check_unique(con, values)
        rule_id, = con.execute("""
            INSERT INTO price_alert_rules (ticker, level, direction)
            VALUES (?, ?, ?) RETURNING id
        """, values).fetchone()
    return {"id": str(rule_id), "ticker": ticker, "level": level, "direction": direction}


def sync_watchlist(con):
    symbols = eligible_symbols(symbol for symbol, _ in load_watchlist())
    con.execute("""
        UPDATE price_alert_rules SET status = 'paused'
        WHERE status = 'watching' AND NOT list_contains(?::VARCHAR[], ticker)
    """, [sorted(symbols)])
    return symbols


def manage_rules(action="list", rule_id=None, level=None, direction=None):
    with connect(DB_PATH, timeout=2) as con:
        symbols = sync_watchlist(con)
        if action != "list":
            row = con.execute("""
                SELECT ticker, level, direction, status FROM price_alert_rules
                WHERE id = try_cast(? AS UUID)
            """, [rule_id]).fetchone()
            if not row:
                raise ValueError("Rule no longer exists. Refresh My rules.")
            ticker, old_level, old_direction, status = row
            if action == "delete":
                con.execute("DELETE FROM price_alert_rules WHERE id = ?", [rule_id])
            elif action == "pause" and status == "watching":
                con.execute("UPDATE price_alert_rules SET status = 'paused' WHERE id = ?", [rule_id])
            elif action == "edit" or (action, status) in {("resume", "paused"), ("rearm", "fired")}:
                if action != "edit":
                    level, direction = str(old_level), old_direction
                values = validate_rule(ticker, level or "", direction)
                if action != "edit" or values[1:] != [old_level, old_direction]:
                    check_unique(con, values, rule_id)
                    con.execute("""
                        UPDATE price_alert_rules SET level = ?, direction = ?,
                            status = 'watching', activated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                    """, [*values[1:], rule_id])
            else:
                raise ValueError("Rule status changed. Refresh My rules.")
        rows = con.execute("""
            SELECT id, ticker, level, direction, status FROM price_alert_rules
            ORDER BY CASE status WHEN 'watching' THEN 1 WHEN 'paused' THEN 2 ELSE 3 END,
                     ticker, level, direction, id
        """).fetchall()
    return {"rules": [
        {"id": str(key), "ticker": ticker, "level": str(price), "direction": side,
         "status": status, "tracked": ticker in symbols}
        for key, ticker, price, side, status in rows
    ]}
