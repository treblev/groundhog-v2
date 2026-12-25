"""One Phoenix trigger, independent market and Garmin subprocesses."""
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scheduler.history import PHOENIX
from scheduler.jobs import BY_NAME


def step(name, *args):
    print(f"Starting {name}", flush=True)
    try:
        result = subprocess.run(
            [sys.executable, "-u", "-m", *BY_NAME[name].command, *args],
            env={**os.environ, "GROUNDHOG_DB_LOCK_TIMEOUT_SECONDS": "600"},
            timeout=1800,
        )
        print(f"{name} exit {result.returncode}", flush=True)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"{name} failed: {type(exc).__name__}", file=sys.stderr)
        return False


def bitcoin_current(day):
    from config.settings import DB_PATH
    from config.database import connect
    with connect(DB_PATH, read_only=True, timeout=15) as con:
        return con.execute("""SELECT EXISTS (SELECT 1 FROM stock_watchlist
            WHERE ticker='BTC-USD' AND date >= ? AND closing_price IS NOT NULL)""", [day]).fetchone()[0]


def run(day, args):
    weekend = day.weekday() >= 5
    markets = step("markets.weekend" if weekend else "markets.daily")
    garmin = step("fitness.sync", *args)
    try:
        current = bitcoin_current(day)
        if not current and not weekend:
            # Recover BTC independently if the weekday pipeline stopped early.
            from ingestion import stocks
            stocks.run(tickers={"BTC-USD"})
            current = bitcoin_current(day)
    except Exception as exc:
        print(f"BTC freshness unavailable: {type(exc).__name__}", file=sys.stderr)
        current = False
    if not current:
        print("Missing current Bitcoin price", file=sys.stderr)
    return 0 if markets and garmin and current else 1


if __name__ == "__main__":
    raise SystemExit(run(datetime.now(PHOENIX).date(), sys.argv[1:]))
