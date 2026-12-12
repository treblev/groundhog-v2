"""Read-only chart projections over the stored market history."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import re
from datetime import date
from typing import Literal

import pandas as pd

from config.database import connect
from config.settings import DB_PATH

Timeframe = Literal["daily", "weekly"]
Period = Literal["3mo", "6mo", "1y", "3y", "all"]
MONTHS = {"3mo": 3, "6mo": 6, "1y": 12, "3y": 36}


INITIAL_WATCHLIST = ("MNDY", "ANT", "WMT", "COST")


def normalize_ticker(ticker: str) -> str:
    ticker = ticker.strip().upper()
    if not re.fullmatch(r"[A-Z0-9.^=\-]{1,24}", ticker):
        raise ValueError("Enter a watchlist ticker.")
    return ticker


def load_chart(ticker: str, timeframe: Timeframe, period: Period, *, as_of=None):
    ticker = normalize_ticker(ticker)
    with connect(DB_PATH, read_only=True, timeout=2) as con:
        prices = con.execute("""
            SELECT date, open, high, low, closing_price AS close, volume
            FROM stock_watchlist WHERE ticker = ? AND closing_price IS NOT NULL
            ORDER BY date
        """, [ticker]).df()
        alerts = con.execute("""
            SELECT date, alert_type, message FROM stock_alerts
            WHERE ticker = ? AND alert_type IN (?, ?) ORDER BY date, id
        """, [ticker, f"supertrend_{timeframe}_bullish", f"supertrend_{timeframe}_bearish"]).fetchall()
    if prices.empty:
        return {"ticker": ticker, "timeframe": timeframe, "period": period, "latest": None,
                "latestDailyClose": None, "bars": [], "alerts": []}
    prices = prices.set_index("date")
    latest = prices.index[-1].date().isoformat()
    latest_daily_close = float(prices["close"].iloc[-1])
    if timeframe == "weekly":
        weeks = prices.resample("W-FRI")
        bars = weeks.agg({"open": "first", "high": "max", "low": "min", "close": "last"})
        for column in ("open", "high", "low"):
            bars.loc[weeks[column].count() != weeks.size(), column] = None
        bars["volume"] = weeks.volume.sum(min_count=1).where(weeks.volume.count() == weeks.size())
        prices = bars.dropna(subset=["close"]).loc[:pd.Timestamp(as_of or date.today())]
    for window in (50, 200):
        prices[f"sma{window}"] = prices.close.rolling(window).mean()
    if period != "all" and not prices.empty:
        prices = prices.loc[prices.index[-1] - pd.DateOffset(months=MONTHS[period]):]
    prices["time"] = prices.index.strftime("%Y-%m-%d")
    dates = set(prices.time)
    return {
        "ticker": ticker, "timeframe": timeframe, "period": period, "latest": latest,
        "latestDailyClose": latest_daily_close,
        "bars": prices.astype(object).where(prices.notna(), None).to_dict("records"),
        "alerts": [{"time": day.isoformat(), "direction": kind.rsplit("_", 1)[1], "message": message}
                   for day, kind, message in alerts if day.isoformat() in dates],
    }
