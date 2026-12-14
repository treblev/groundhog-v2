import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("GROUNDHOG_DB_PATH", ":memory:")

from analytics import alerts
from chart_app import price_rules
from config.database import connect
from ingestion.schema import init_db


class PriceCrossTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "market.duckdb"
        self.enterContext(patch.object(alerts, "DB_PATH", path))
        self.enterContext(patch.object(price_rules, "DB_PATH", path))
        self.symbols = [("DEMO", "2y")]
        self.enterContext(patch.object(price_rules, "load_watchlist", return_value=self.symbols))
        init_db(path)
        self.path = path

    def seed(self, prices, activation="2024-01-02 15:00:00-05"):
        with connect(self.path) as con:
            con.execute("UPDATE price_alert_rules SET activated_at = ?", [activation])
            for i, price in enumerate(prices):
                con.execute("""
                    INSERT INTO stock_watchlist (ticker, date, closing_price)
                    VALUES ('DEMO', DATE '2024-01-02' + ?::INT, ?)
                """, [i, price])

    def test_gap_equality_directions_independent_rules_and_rerun(self):
        for level, direction in [("100", "above"), ("101", "above"), ("100", "below")]:
            price_rules.create_rule("DEMO", level, direction)
        self.seed([100, 102, 100, 99])
        alerts.run()
        alerts.run()
        with connect(self.path) as con:
            self.assertEqual(con.execute("SELECT count(*) FROM outbox").fetchone()[0], 3)
            self.assertEqual(con.execute("SELECT count(*) FROM events").fetchone()[0], 3)
            rows = con.execute("SELECT day(date) FROM stock_alerts ORDER BY date").fetchall()
            self.assertEqual(rows, [(3,), (3,), (5,)])
        self.assertTrue(all(r["status"] == "fired" for r in price_rules.manage_rules()["rules"]))

    def test_activation_cutoff_pause_resume_and_removal(self):
        key = price_rules.create_rule("DEMO", "100", "above")["id"]
        self.seed([100, 102], "2024-01-02 16:00:00-05")
        alerts.run()
        self.assertEqual(price_rules.manage_rules()["rules"][0]["status"], "watching")
        price_rules.manage_rules("pause", key)
        alerts.run()
        price_rules.manage_rules("resume", key)
        alerts.run()
        self.symbols.clear()
        alerts.run()
        self.assertEqual(price_rules.manage_rules()["rules"][0]["status"], "paused")
        with connect(self.path) as con:
            self.assertEqual(con.execute("SELECT count(*) FROM stock_alerts").fetchone()[0], 0)

    def test_history_filters_and_telegram_survive_deletion(self):
        from chart_app import stock_alerts
        from scripts.openclaw_deliver_outbox import _format_message

        key = price_rules.create_rule("DEMO", "100", "above")["id"]
        self.seed([100, 102])
        alerts.run()
        price_rules.manage_rules("delete", key)
        with patch.object(stock_alerts, "DB_PATH", self.path):
            page = stock_alerts.list_stock_alerts(ticker="DEMO", from_date="2024-01-03",
                                                  to_date="2024-01-03", alert_types=["price_level"])
            self.assertEqual(stock_alerts.list_stock_alerts(alert_types=["death_cross"])["alerts"], [])
        row, = page["alerts"]
        self.assertEqual((row["level"], row["direction"]), ("100.00", "above"))
        self.assertEqual(row["message"], "DEMO closed above $100.00 (close $102.00 on Jan 3)")
        with connect(self.path) as con:
            payload, = con.execute("SELECT payload FROM events JOIN outbox ON events.id=outbox.event_id").fetchone()
        self.assertEqual(_format_message({"payload": payload}), row["message"])

    def test_failure_rolls_back_and_rearm_ignores_history(self):
        key = price_rules.create_rule("DEMO", "100", "above")["id"]
        self.seed([100, 101])
        with patch.object(alerts, "enqueue_event", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            alerts.run()
        with connect(self.path) as con:
            for table in ("stock_alerts", "events", "outbox"):
                self.assertEqual(con.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
        alerts.run()
        price_rules.manage_rules("rearm", key)
        alerts.run()
        self.assertEqual(price_rules.manage_rules()["rules"][0]["status"], "watching")
