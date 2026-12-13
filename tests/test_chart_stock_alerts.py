import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("GROUNDHOG_DB_PATH", ":memory:")

from agent.events import record_event
from agent.outbox import set_outbox_status
from analytics.alerts import _record_alert_event
from chart_app import stock_alerts
from config.database import connect
from ingestion.schema import init_db
from scripts.openclaw_deliver_outbox import _format_message


class ChartStockAlertsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "alerts.duckdb"
        self.enterContext(patch.object(stock_alerts, "DB_PATH", self.path))
        init_db(self.path)

    def test_feed_matches_telegram_payload_before_during_and_after_delivery(self):
        kinds = (
            "golden_cross", "death_cross", "supertrend_weekly_bullish", "supertrend_weekly_bearish",
        )
        day = date(2026, 12, 4)
        with connect(self.path) as con:
            for index, kind in enumerate(kinds):
                message = f"DEMO{index}: Exact alert text — {kind}\nSecond line."
                _record_alert_event(con, str(index), day, f"DEMO{index}", kind, message)
            telegram = con.execute(
                """SELECT o.id, e.id, e.event_type, e.payload
                   FROM outbox o JOIN events e ON o.event_id = e.id ORDER BY e.subject_id"""
            ).fetchall()
            self.assertEqual(len(telegram), 4)

        expected = {
            event_id: {
                "id": event_id, "ticker": f"DEMO{index}", "date": day.isoformat(),
                "alert_type": kinds[index],
                "message": _format_message({"event_type": kind, "payload": payload}),
            }
            for index, (_, event_id, kind, payload) in enumerate(telegram)
        }
        for status in ("pending", "failed", "pending", "delivered"):
            with connect(self.path) as con:
                for outbox_id, *_ in telegram:
                    set_outbox_status(con, outbox_id, status)
                _record_alert_event(con, "0", day, "DEMO0", kinds[0], "Duplicate delivery")
            page = stock_alerts.list_stock_alerts()
            self.assertIsNone(page["next_before"])
            self.assertCountEqual(page["alerts"], expected.values())

    def test_feed_excludes_crypto_other_events_and_unsupported_alerts(self):
        day = date(2026, 12, 4)
        with connect(self.path) as con:
            _record_alert_event(con, "btc", day, "BTC-USD", "golden_cross", "Crypto alert")
            _record_alert_event(con, "daily", day, "DEMO", "supertrend_daily_bearish", "Daily signal")
            record_event(con, "daily_stocks_completed", "tests", "agent_run", "run", {
                "date": day.isoformat(), "ticker": "DEMO", "alert_type": "golden_cross",
                "message": "Run summary",
            }, "run:summary")
            con.execute("INSERT INTO stock_alerts VALUES ('legacy', ?, 'DEMO', 'golden_cross', 'Chart only', DEFAULT)", [day])

        self.assertEqual(stock_alerts.list_stock_alerts(), {"alerts": [], "next_before": None})

    def test_filters_apply_before_paging_and_keep_all_eligible_tickers(self):
        with connect(self.path) as con:
            for i in range(1, 21):
                kind = ("golden_cross", "death_cross", "supertrend_weekly_bullish")[i % 3]
                _record_alert_event(con, str(i), date(2026, 11, i), "AAA", kind, str(i))
            for symbol in ("BBB", "BTC-USD"):
                _record_alert_event(con, symbol, date(2026, 11, 1), symbol, "death_cross", symbol)

        def messages(**filters):
            return [row["message"] for row in stock_alerts.list_stock_alerts(**filters)["alerts"]]

        self.assertEqual(messages(ticker="BBB"), ["BBB"])
        self.assertEqual(messages(from_date="2026-11-19"), ["20", "19"])
        self.assertCountEqual(messages(to_date="2026-11-02"), ["1", "2", "BBB"])
        self.assertEqual(messages(alert_types=["golden_cross"]), ["18", "15", "12", "9", "6", "3"])
        self.assertEqual(messages(ticker="AAA", from_date="2026-11-01", to_date="2026-11-04",
                                  alert_types=["death_cross", "golden_cross"]), ["4", "3", "1"])
        self.assertEqual(messages(ticker="BBB", from_date="2026-11-02"), [])
        page = stock_alerts.list_stock_alerts(ticker="AAA", include_tickers=True)
        self.assertEqual(page["tickers"], ["AAA", "BBB"])
        self.assertEqual(messages(ticker="AAA", before=page["next_before"]), ["5", "4", "3", "2", "1"])

    def test_run_status_across_holiday_weekend_and_failure(self):
        with connect(self.path) as con:
            def status(when):
                return stock_alerts.run_status(con, datetime.fromisoformat(when))

            self.assertIsNone(status("2026-12-28 16:59")["success"])
            con.execute("""INSERT INTO agent_runs (id, job_name, status, finished_at)
                           VALUES ('ok','daily_stocks','succeeded','2026-12-24 17:03')""")
            record_event(con, "daily_stocks_completed", "tests", "agent_run", "ok",
                         {"new_alert_count": 0}, "summary:ok")
            latest = status("2026-12-28 16:59")
            self.assertEqual((latest["status"], latest["count"]), ("succeeded", 0))
            self.assertEqual(status("2026-12-28 17:00")["status"], "stale")
            con.execute("""INSERT INTO agent_runs (id, job_name, status, finished_at)
                           VALUES ('bad','daily_stocks','failed','2026-12-28 17:04')""")
            failed = status("2026-12-28 17:05")
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["success"], latest["success"])

    def test_page_boundary_stays_stable_when_new_alerts_arrive(self):
        start = date(2026, 12, 1)
        with connect(self.path) as con:
            for index in range(stock_alerts.PAGE_SIZE + 2):
                day = start + timedelta(days=index // 2)
                _record_alert_event(con, str(index), day, f"DEMO{index}", "golden_cross", "Synthetic alert")
            con.execute("UPDATE events SET occurred_at = TIMESTAMP '2026-12-14 17:00:00'")

        first = stock_alerts.list_stock_alerts()
        self.assertEqual(len(first["alerts"]), stock_alerts.PAGE_SIZE)
        self.assertEqual(first["next_before"], first["alerts"][-1]["id"])
        with connect(self.path) as con:
            _record_alert_event(con, "new", start + timedelta(days=20), "NEW", "golden_cross", "New alert")

        second = stock_alerts.list_stock_alerts(first["next_before"])
        self.assertIsNone(second["next_before"])
        self.assertEqual(len(second["alerts"]), 2)
        combined = first["alerts"] + second["alerts"]
        self.assertCountEqual(
            [row["ticker"] for row in combined],
            [f"DEMO{index}" for index in range(stock_alerts.PAGE_SIZE + 2)],
        )
        self.assertEqual([row["date"] for row in combined], sorted((row["date"] for row in combined), reverse=True))
