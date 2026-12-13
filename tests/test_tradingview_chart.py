import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("GROUNDHOG_DB_PATH", ":memory:")

from chart_app import data, price_rules
from config.database import DatabaseLockTimeout, connect
from ingestion.schema import init_db


class ChartHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "chart.duckdb"
        self.enterContext(patch.object(data, "DB_PATH", self.path))
        init_db(self.path)
        with connect(self.path) as con:
            con.execute("""
                INSERT INTO stock_watchlist (ticker, date, open, high, low, closing_price, volume)
                SELECT 'DEMO', DATE '2024-01-01' + i::INT, i+2, i+3, i+1, i+2, 50
                FROM range(400) r(i)
            """)
            con.execute("UPDATE stock_watchlist SET open=NULL,volume=NULL WHERE date=DATE '2024-01-02'")
            con.execute("""INSERT INTO stock_alerts (id,date,ticker,alert_type,message)
                          VALUES ('w','2024-01-05','DEMO','supertrend_weekly_bullish','Weekly flip')""")

    def test_daily_warmup_and_close_only(self):
        data_all = data.load_chart("demo", "daily", "all")
        self.assertEqual(data_all["alerts"], [])
        self.assertIsNone(data_all["bars"][1]["open"])
        self.assertIsNone(data_all["bars"][1]["volume"])
        self.assertIsNone(data_all["bars"][198]["sma200"])
        recent = data.load_chart("DEMO", "daily", "3mo")["bars"]
        self.assertEqual(recent[0]["sma200"], recent[0]["close"] - 99.5)
        self.assertEqual(data.INITIAL_WATCHLIST, ("MNDY", "ANT", "WMT", "COST"))

    def test_completed_week_and_recorded_marker(self):
        week = data.load_chart("DEMO", "weekly", "all", as_of=date(2024, 1, 17))
        self.assertEqual(week["latestDailyClose"], 401)
        self.assertEqual([b["time"] for b in week["bars"]], ["2024-01-05", "2024-01-12"])
        first, second = week["bars"]
        self.assertIsNone(first["open"])
        self.assertIsNone(first["volume"])
        self.assertEqual([second[k] for k in ("open", "high", "low", "close", "volume")], [7, 14, 6, 13, 350])
        self.assertEqual(week["alerts"], [{"time":"2024-01-05","direction":"bullish","message":"Weekly flip"}])

    def test_price_rules_are_independent_and_validated(self):
        self.enterContext(patch.object(price_rules, "DB_PATH", self.path))
        self.enterContext(patch.object(price_rules, "load_watchlist", return_value=[
            ("DEMO", "2y"), ("BTC-USD", "max"),
        ]))
        first = price_rules.create_rule(" demo ", "100", "above")
        second = price_rules.create_rule("DEMO", "100.00", "below")
        self.assertNotEqual(first["id"], second["id"])
        for args in [("DEMO", "100.00", "above"), ("OTHER", "100", "above"),
                     ("BTC-USD", "100", "above"), ("DEMO", "0", "below"),
                     ("DEMO", "1.234", "below"), ("DEMO", "123", "invalid")]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                price_rules.create_rule(*args)
        init_db(self.path)
        with connect(self.path, read_only=True) as con:
            rows = con.execute("""
                SELECT ticker, direction, status FROM price_alert_rules ORDER BY direction
            """).fetchall()
        self.assertEqual(rows, [("DEMO", "above", "watching"), ("DEMO", "below", "watching")])

    def test_rule_lifecycle(self):
        self.enterContext(patch.object(price_rules, "DB_PATH", self.path))
        symbols = [("DEMO", "2y")]
        self.enterContext(patch.object(price_rules, "load_watchlist", return_value=symbols))
        key = price_rules.create_rule("DEMO", "100", "above")["id"]
        manage = price_rules.manage_rules
        self.assertEqual(manage("pause", key)["rules"][0]["status"], "paused")
        self.assertEqual(manage("resume", key)["rules"][0]["status"], "watching")
        with connect(self.path) as con:
            con.execute("UPDATE price_alert_rules SET status='fired'")
        self.assertEqual(manage("rearm", key)["rules"][0]["status"], "watching")
        manage("pause", key)
        edited = manage("edit", key, "101", "below")["rules"][0]
        self.assertEqual((edited["level"], edited["direction"], edited["status"]), ("101.00", "below", "watching"))
        symbols.clear()
        removed = manage()["rules"][0]
        self.assertEqual((removed["tracked"], removed["status"]), (False, "paused"))
        with self.assertRaises(ValueError):
            manage("resume", key)
        self.assertEqual(manage("delete", key)["rules"], [])

    def test_unknown_symbol(self):
        missing = data.load_chart("ANT", "daily", "1y")
        self.assertIsNone(missing["latest"])
        self.assertIsNone(missing["latestDailyClose"])
        self.assertEqual(missing["bars"], [])

    def test_chart_retries_after_a_writer_releases_the_database(self):
        with ThreadPoolExecutor(max_workers=1) as worker:
            with connect(self.path):
                read = worker.submit(data.load_chart, "DEMO", "daily", "3mo")
                with self.assertRaises(DatabaseLockTimeout):
                    read.result(timeout=5)
            result = worker.submit(data.load_chart, "DEMO", "daily", "3mo").result(timeout=5)
        self.assertTrue(result["bars"])


class ChartWatchlistTests(unittest.TestCase):
    def test_persistent_edits_and_empty_list(self):
        from chart_app.watchlist import watchlist
        with tempfile.TemporaryDirectory() as directory, patch(
            "chart_app.watchlist.DB_PATH", Path(directory) / "market.duckdb"
        ):
            self.assertEqual(watchlist(), list(data.INITIAL_WATCHLIST))
            added = watchlist("add", " spcx ")
            self.assertEqual(added[-1], "SPCX")
            self.assertEqual(watchlist("add", "SPCX"), added)
            with self.assertRaises(ValueError):
                watchlist("add", "two words")
            for ticker in added:
                watchlist("remove", ticker)
            self.assertEqual(watchlist(), [])
            self.assertEqual(watchlist("add", "COST"), ["COST"])
