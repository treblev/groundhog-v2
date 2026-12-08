"""Shared chart-view preferences, stored beside the market database."""
import sqlite3
from contextlib import closing

from chart_app.data import INITIAL_WATCHLIST, normalize_ticker
from config.settings import DB_PATH


def watchlist(action=None, ticker=None):
    if action is not None:
        if action not in ("add", "remove"):
            raise ValueError("Unknown watchlist action.")
        ticker = normalize_ticker(ticker)
    path = DB_PATH.with_suffix(".chart-watchlist.sqlite")
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("BEGIN IMMEDIATE")
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='symbols'").fetchone():
            con.execute("CREATE TABLE symbols (ticker TEXT UNIQUE NOT NULL)")
            con.executemany("INSERT INTO symbols VALUES (?)", [(s,) for s in INITIAL_WATCHLIST])
        if action == "add":
            con.execute("INSERT INTO symbols VALUES (?) ON CONFLICT(ticker) DO NOTHING", [ticker])
        elif action == "remove":
            con.execute("DELETE FROM symbols WHERE ticker=?", [ticker])
        return [row[0] for row in con.execute("SELECT ticker FROM symbols ORDER BY rowid")]
