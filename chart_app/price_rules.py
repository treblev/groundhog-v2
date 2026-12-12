"""Create independent daily close rules for tracked equities."""
import re
from decimal import Decimal

from chart_app.data import normalize_ticker
from config.database import connect
from config.settings import DB_PATH, load_watchlist


def eligible_symbols(symbols):
    return {symbol for symbol in symbols if not symbol.endswith("-USD")}


def create_rule(ticker, level, direction):
    ticker = normalize_ticker(ticker)
    if ticker not in eligible_symbols(symbol for symbol, _ in load_watchlist()):
        raise ValueError("Choose a stock on the configured watchlist.")
    if direction not in ("above", "below"):
        raise ValueError("Choose crosses above or crosses below.")
    if not re.fullmatch(r"[0-9]{1,16}(?:[.][0-9]{1,2})?", level) or Decimal(level) <= 0:
        raise ValueError("Enter a positive price with up to two decimal places.")
    values = [ticker, Decimal(level), direction]
    with connect(DB_PATH, timeout=2) as con:
        # The managed connection holds the database lock across both statements.
        if con.execute("""
            SELECT 1 FROM price_alert_rules
            WHERE ticker = ? AND level = ? AND direction = ? AND status = 'watching'
        """, values).fetchone():
            raise ValueError("An identical alert is already watching this stock.")
        rule_id, = con.execute("""
            INSERT INTO price_alert_rules (ticker, level, direction)
            VALUES (?, ?, ?) RETURNING id
        """, values).fetchone()
    return {"id": str(rule_id), "ticker": ticker, "level": level, "direction": direction}
