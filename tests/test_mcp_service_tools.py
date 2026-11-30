import json
import asyncio
import os
import sys
import tempfile
import unittest
from datetime import date
from functools import partial
from pathlib import Path
from unittest.mock import patch

import duckdb
from mcp import Client, StdioServerParameters

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import events, outbox, runs
from ingestion import schema
from mcp_server import server


class McpStdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_and_modern_clients_get_the_same_tool_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            db_path = Path(temporary) / "groundhog.duckdb"
            schema.init_db(db_path)
            with duckdb.connect(str(db_path)) as connection:
                connection.execute(
                    """
                    INSERT INTO stock_watchlist (ticker, date, closing_price) VALUES
                    ('TEST', '2026-07-17', 100), ('TEST', '2026-07-24', 120), ('TEST', '2026-07-25', 999)
                    """
                )
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "mcp_server.server"],
                cwd=Path(__file__).resolve().parent.parent,
                env={**os.environ, "GROUNDHOG_DB_PATH": str(db_path)},
            )
            catalogs = []
            for mode in ("legacy", "2026-07-28"):
                with self.subTest(mode=mode):
                    async with Client(params, mode=mode, read_timeout_seconds=10) as client:
                        catalog = await client.list_tools()
                        catalogs.append(catalog.tools)
                        result = await client.call_tool("run_sql", {"query": "SELECT 42 AS result"})
                        self.assertFalse(result.is_error)
                        self.assertIn("42", result.content[0].text)
                        invalid = await client.call_tool("run_sql", {})
                        self.assertTrue(invalid.is_error)
                        self.assertIn("'query' is a required property", invalid.content[0].text)
                        self.assertIsNone(result.structured_content)

                        tool = next(tool for tool in catalog.tools if tool.name == "get_stock_moving_averages")
                        self.assertEqual(set(tool.input_schema["required"]), {"ticker", "timeframe", "periods"})
                        self.assertEqual(tool.output_schema["properties"]["week_ending"]["const"], "Friday")
                        arguments = {
                            "ticker": "TEST", "timeframe": "weekly", "periods": [2, 3], "as_of": "2026-07-25",
                        }
                        averages = await client.call_tool(tool.name, arguments)
                        self.assertFalse(averages.is_error)
                        self.assertEqual(averages.structured_content, json.loads(averages.content[0].text))
                        self.assertEqual(averages.structured_content, {
                            "ticker": "TEST",
                            "timeframe": "weekly",
                            "week_ending": "Friday",
                            "last_completed_week": "2026-07-24",
                            "averages": [
                                {"period": 2, "sample_count": 2, "average": 110.0, "status": "ok"},
                                {"period": 3, "sample_count": 2, "average": None, "status": "insufficient_history"},
                            ],
                        })
                        bad_averages = await client.call_tool(tool.name, {**arguments, "periods": [0]})
                        self.assertTrue(bad_averages.is_error)
                        self.assertIsNone(bad_averages.structured_content)
            self.assertEqual(catalogs[0], catalogs[1])


class McpServiceToolTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "groundhog.duckdb"
        schema.init_db(self.db_path)
        self.con = duckdb.connect(str(self.db_path))

        run_id = runs.start_run(self.con, "daily_stocks")
        runs.finish_run(self.con, run_id, "succeeded")
        alert_id = "alert-1"
        self.con.execute(
            """
            INSERT INTO stock_alerts (id, date, ticker, alert_type, message)
            VALUES (?, ?, ?, ?, ?)
            """,
            [alert_id, date(2026, 7, 23), "TEST", "golden_cross", "TEST crossed up"],
        )
        event_key = f"stock_alert:{alert_id}"
        events.record_event(
            self.con,
            event_type="stock_alert_created",
            source="tests",
            subject_type="stock_alert",
            subject_id=alert_id,
            payload={"ticker": "TEST", "alert_type": "golden_cross"},
            dedupe_key=event_key,
        )
        self.event_id = events.event_id_for(event_key)
        outbox.enqueue_event(self.con, self.event_id)
        self.outbox_id = self.con.execute(
            "SELECT id FROM outbox WHERE event_id = ?", [self.event_id]
        ).fetchone()[0]
        self.con.execute("INSERT INTO activities (id, date, activity_type, distance_miles, duration_seconds, avg_hr) VALUES ('activity-1', '2026-07-24', 'running', 2.5, 1800, 140)")
        self.con.execute("INSERT INTO sleep_metrics (date, resting_hr, hrv, breath_rate, deep_sleep_minutes) VALUES ('2026-07-24', 52, 60, 14.2, 90)")
        self.con.execute("INSERT INTO workouts (id, date, day_of_week, name, category, structure_type, description) VALUES ('workout-1', '2026-07-24', 'THU', 'Intervals', 'running', 'intervals', 'Run intervals')")
        self.con.execute("INSERT INTO stock_watchlist (date, ticker, closing_price) VALUES ('2026-07-23', 'BTC-USD', 100000), ('2026-07-24', 'BTC-USD', 101000)")
        self.con.execute("INSERT INTO stock_signals (id, date, ticker, signal_type, timeframe, value, direction) VALUES ('signal-1', '2026-07-24', 'BTC-USD', 'supertrend', 'daily', 99000, 'bullish')")
        self.con.execute(
            """
            INSERT INTO stock_notes (id, ticker, note, is_deleted, created_at, updated_at)
            VALUES
                ('note-1', 'BKNG', 'Bought 4 shares', FALSE, '2026-08-01', '2026-08-01'),
                ('note-2', 'BKNG', 'Old deleted note', TRUE, '2026-07-01', '2026-07-02')
            """
        )
        self.con.execute(
            """
            INSERT INTO stock_alerts (id, date, ticker, alert_type, message, notified_at)
            VALUES
                ('alert-goog', '2026-07-31', 'GOOG', 'supertrend_weekly_bearish', 'GOOG weekly bearish', '2026-07-31'),
                ('alert-googl', '2026-07-31', 'GOOGL', 'supertrend_weekly_bearish', 'GOOGL weekly bearish', '2026-07-31'),
                ('alert-bkng-old', '2026-07-01', 'BKNG', 'supertrend_weekly_bearish', 'BKNG weekly bearish', '2026-07-01'),
                ('alert-bkng-new', '2026-08-07', 'BKNG', 'supertrend_weekly_bullish', 'BKNG weekly bullish', '2026-08-07')
            """
        )

    def tearDown(self):
        self.con.close()
        self.temp_dir.cleanup()

    def _dispatch(self, name: str, args: dict) -> str:
        return server._dispatch(name, args, self.con)

    def test_read_service_tools_return_expected_data(self):
        recent_events = json.loads(self._dispatch("get_recent_events", {}))
        pending_outbox = json.loads(self._dispatch("get_pending_outbox", {}))
        latest_run = json.loads(self._dispatch("get_agent_run_status", {}))
        latest_alerts = json.loads(self._dispatch("get_latest_alerts", {}))

        self.assertEqual(recent_events[0]["event_type"], "stock_alert_created")
        self.assertEqual(pending_outbox[0]["id"], self.outbox_id)
        self.assertEqual(latest_run[0]["status"], "succeeded")
        self.assertEqual(latest_alerts[0]["ticker"], "TEST")

    def test_mark_outbox_delivered_is_idempotent(self):
        first = json.loads(
            self._dispatch("mark_outbox_delivered", {"outbox_id": self.outbox_id})
        )
        delivered_at = first[0]["delivered_at"]
        second = json.loads(
            self._dispatch("mark_outbox_delivered", {"outbox_id": self.outbox_id})
        )

        self.assertEqual(first[0]["status"], "delivered")
        self.assertIsNotNone(delivered_at)
        self.assertEqual(second[0]["delivered_at"], delivered_at)

    def test_mark_outbox_delivered_reports_missing_item(self):
        result = json.loads(
            self._dispatch("mark_outbox_delivered", {"outbox_id": "missing"})
        )
        self.assertIn("error", result)

    def test_personal_data_summary_tools_return_expected_data(self):
        activities = json.loads(self._dispatch("get_activity_summary", {}))
        sleep = json.loads(self._dispatch("get_sleep_summary", {}))
        workout = json.loads(self._dispatch("get_workout_for_date", {"date": "2026-07-24"}))
        freshness = json.loads(self._dispatch("get_data_freshness", {}))

        self.assertEqual(activities[0]["activity_count"], 1)
        self.assertEqual(activities[0]["total_distance_miles"], 2.5)
        self.assertEqual(sleep[0]["average_hrv"], 60.0)
        self.assertEqual(workout[0]["name"], "Intervals")
        self.assertEqual({row["source"] for row in freshness}, {"activities", "health_metrics", "sleep_metrics", "stock_prices", "stock_signals", "workouts"})

    def test_market_summary_includes_bitcoin(self):
        summary = json.loads(self._dispatch("get_market_summary", {}))

        self.assertEqual(summary["bitcoin"]["price"], 101000.0)
        self.assertEqual(summary["bitcoin"]["change_percent"], 1.0)
        self.assertEqual(summary["bitcoin_supertrend"][0]["direction"], "bullish")

    def test_weekly_health_summary_uses_sunday_through_saturday(self):
        self.con.execute(
            """
            INSERT INTO health_metrics (date, steps, avg_hr, active_minutes)
            VALUES ('2026-07-20', 10000, 70, 45), ('2026-07-24', 12000, 74, 55)
            """
        )

        summary = json.loads(self._dispatch(
            "get_weekly_health_summary", {"week_end": "2026-07-25"}
        ))

        self.assertEqual(summary["week_start"], "2026-07-19")
        self.assertEqual(summary["week_end"], "2026-07-25")
        self.assertEqual(summary["health"]["total_active_minutes"], 100)
        self.assertEqual(summary["health"]["average_daily_hr"], 72.0)
        self.assertEqual(summary["activities"]["recorded_activity_minutes"], 30.0)
        self.assertEqual(summary["activities"]["duration_weighted_activity_hr"], 140.0)
        self.assertEqual(summary["sleep"]["average_hrv"], 60.0)

    def test_weekly_market_summary_includes_btc_trend_and_alert_balance(self):
        summary = json.loads(self._dispatch(
            "get_weekly_market_summary", {"week_end": "2026-07-25"}
        ))

        self.assertEqual(summary["week_start"], "2026-07-19")
        self.assertEqual(summary["bitcoin"]["trend"], "up")
        self.assertEqual(summary["bitcoin"]["change_percent"], 1.0)
        self.assertEqual(summary["bitcoin_supertrend"][0]["direction"], "bullish")
        self.assertEqual(summary["alert_summary"]["total"], 1)
        self.assertEqual(summary["alert_summary"]["bullish"], 1)
        self.assertEqual(summary["alerts"][0]["ticker"], "TEST")

    def test_weekly_summary_rejects_non_saturday_end_date(self):
        with self.assertRaisesRegex(ValueError, "must be a Saturday"):
            self._dispatch(
                "get_weekly_health_summary", {"week_end": "2026-07-24"}
            )

    def test_semantic_search_tool_returns_json_results(self):
        matches = [{"source_id": "workout-1", "name": "Intervals", "score": 0.91}]
        with patch.object(server, "search_documents", return_value=matches) as search:
            result = json.loads(
                self._dispatch(
                    "search_documents",
                    {"query": "running intervals", "top_k": 3},
                )
            )

        self.assertEqual(result, matches)
        search.assert_called_once()
        self.assertEqual(search.call_args.args[0], "running intervals")
        self.assertEqual(search.call_args.kwargs["domain"], "workout")
        self.assertEqual(search.call_args.kwargs["top_k"], 3)

    def test_summary_domain_is_advertised_and_dispatches_to_canonical_rows(self):
        tools = asyncio.run(server.list_tools())
        search_tool = next(tool for tool in tools if tool.name == "search_documents")
        self.assertIn("summary", search_tool.input_schema["properties"]["domain"]["enum"])
        self.con.execute(
            "INSERT INTO derived_artifacts (id, artifact_type, period_start, period_end, content, model) VALUES ('review-1', 'weekly_review', '2026-07-19', '2026-07-25', 'Sleep improved this week', 'test')"
        )
        # Dispatch owns its connections, just as it does in the running MCP server.
        self.con.close()
        try:
            search = partial(server.search_documents, embedder=lambda texts: [[1.0, 0.0] for _ in texts])
            with patch.object(server, "search_documents", search), patch.object(server, "DB_PATH", self.db_path):
                result = json.loads(server._dispatch(
                    "search_documents", {"query": "sleep improvement", "domain": "summary"}
                ))
            self.assertEqual(result[0]["source_id"], "review-1")
            self.assertEqual(result[0]["content"], "Sleep improved this week")
        finally:
            self.con = duckdb.connect(str(self.db_path))

    def test_semantic_stock_alert_search_forwards_filters(self):
        matches = [{"source_id": "alert-1", "ticker": "TEST", "score": 0.91}]
        with patch.object(server, "search_documents", return_value=matches) as search:
            result = json.loads(
                self._dispatch(
                    "search_documents",
                    {
                        "query": "weekly bearish flip",
                        "domain": "stock_alert",
                        "ticker": "TEST",
                        "direction": "bearish",
                    },
                )
            )

        self.assertEqual(result, matches)
        self.assertEqual(search.call_args.kwargs["domain"], "stock_alert")
        self.assertEqual(search.call_args.kwargs["ticker"], "TEST")
        self.assertEqual(search.call_args.kwargs["direction"], "bearish")

    def test_semantic_stock_note_search_forwards_ticker(self):
        matches = [{"source_id": "note-1", "ticker": "SHOP", "score": 0.91}]
        with patch.object(server, "search_documents", return_value=matches) as search:
            result = json.loads(
                self._dispatch(
                    "search_documents",
                    {"query": "bullish bicycle activation", "domain": "stock_note", "ticker": "SHOP"},
                )
            )

        self.assertEqual(result, matches)
        self.assertEqual(search.call_args.kwargs["domain"], "stock_note")
        self.assertEqual(search.call_args.kwargs["ticker"], "SHOP")

    def test_stock_symbol_discovery_unions_runtime_sources(self):
        result = json.loads(self._dispatch("get_stock_symbols", {}))

        symbols = {row["ticker"] for row in result["rows"]}
        self.assertTrue({"BTC-USD", "BKNG", "GOOG", "GOOGL", "TEST"}.issubset(symbols))
        self.assertFalse(result["truncated"])

    def test_query_stock_notes_returns_active_exact_rows_in_envelope(self):
        result = json.loads(self._dispatch(
            "query_stock_notes",
            {"tickers": ["bkng"], "active_only": True},
        ))

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["rows"][0]["id"], "note-1")
        self.assertFalse(result["truncated"])
        self.assertIsNone(result["next_cursor"])

    def test_query_stock_notes_empty_result_is_structured(self):
        result = json.loads(self._dispatch(
            "query_stock_notes",
            {"tickers": ["MSFT"], "active_only": True},
        ))

        self.assertEqual(result, {
            "rows": [],
            "count": 0,
            "truncated": False,
            "next_cursor": None,
        })

    def test_query_stock_alerts_applies_multi_ticker_weekly_filters(self):
        result = json.loads(self._dispatch(
            "query_stock_alerts",
            {
                "tickers": ["GOOG", "GOOGL"],
                "timeframe": "weekly",
                "direction": "bearish",
            },
        ))

        self.assertEqual([row["ticker"] for row in result["rows"]], ["GOOG", "GOOGL"])

    def test_query_stock_alerts_latest_per_ticker_and_pagination(self):
        result = json.loads(self._dispatch(
            "query_stock_alerts",
            {
                "tickers": ["BKNG", "GOOG"],
                "timeframe": "weekly",
                "latest_per_ticker": True,
                "limit": 1,
            },
        ))

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["rows"][0]["id"], "alert-bkng-new")
        self.assertTrue(result["truncated"])
        self.assertEqual(result["next_cursor"], 1)


if __name__ == "__main__":
    unittest.main()
