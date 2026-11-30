import unittest
from datetime import date

from langgraph_client.routing import RouteId, extract_features, select_route


SYMBOLS = ["BTC-USD", "MSFT", "BKNG", "INTC", "GOOG", "GOOGL", "NFLX", "BRK.B"]
ALIASES = {
    "bitcoin": "BTC-USD",
    "microsoft": "MSFT",
}
REFERENCE_DATE = date(2026, 8, 23)


def route(question: str):
    features = extract_features(question, SYMBOLS, ALIASES, REFERENCE_DATE)
    return select_route(features, question)


class RequestRoutingTests(unittest.TestCase):
    def test_past_review_search_precedes_weekly_health_and_alert_routes(self):
        for question in (
            "Find past weekly health reviews discussing poor sleep",
            "Search weekly reviews that mentioned bearish alerts",
        ):
            with self.subTest(question=question):
                match = route(question)
                self.assertEqual(match.decision.route_id, RouteId.SUMMARY_SEMANTIC)
                self.assertEqual(match.decision.arguments["domain"], "summary")

    def test_review_exact_counts_are_not_semantic_search(self):
        match = route("How many weekly reviews mentioned sleep?")
        self.assertIsNone(match.decision)

    def test_review_semantic_search_forwards_date_range(self):
        match = route("Find reviews discussing sleep from 2026-08-01 to 2026-08-29")
        self.assertEqual(match.decision.arguments["start_date"], "2026-08-01")
        self.assertEqual(match.decision.arguments["end_date"], "2026-08-29")
    def test_activity_progress_routes_to_exact_garmin_summary(self):
        features = extract_features(
            "Compare my treadmill progress this month",
            [],
            {},
            date(2026, 9, 13),
        )
        match = select_route(features, "Compare my treadmill progress this month")

        self.assertEqual(match.decision.tool, "get_activity_progress")
        self.assertEqual(match.decision.arguments["period_kind"], "monthly")
        self.assertEqual(match.decision.arguments["activity_type"], "treadmill_running")

    def test_current_stair_week_sets_current_without_period_end(self):
        question = "How many stairs did I climb this week?"
        features = extract_features(question, [], {}, date(2026, 9, 13))
        match = select_route(features, question)

        self.assertEqual(match.decision.arguments, {
            "period_kind": "weekly",
            "activity_type": "stair_climbing",
            "current": True,
        })

    def test_weekly_health_summary_uses_dedicated_tool(self):
        match = route("Give me my weekly health summary for the week ending 2026-08-29.")

        self.assertEqual(match.decision.route_id, RouteId.WEEKLY_HEALTH_SUMMARY)
        self.assertEqual(match.decision.tool, "get_weekly_health_summary")
        self.assertEqual(match.decision.arguments, {"week_end": "2026-08-29"})

    def test_weekly_market_summary_defaults_to_latest_saturday(self):
        match = route("Give me the weekly market summary.")

        self.assertEqual(match.decision.route_id, RouteId.WEEKLY_MARKET_SUMMARY)
        self.assertEqual(match.decision.tool, "get_weekly_market_summary")
        self.assertEqual(match.decision.arguments, {})

    def test_exact_stock_note_routes_without_semantic_search(self):
        match = route("List every currently saved, non-deleted stock note for BTC-USD, including the note dates.")

        self.assertEqual(match.decision.route_id, RouteId.STOCK_NOTE_EXACT)
        self.assertEqual(match.decision.tool, "query_stock_notes")
        self.assertEqual(match.decision.arguments["tickers"], ["BTC-USD"])

    def test_company_alias_resolves_against_runtime_symbols(self):
        match = route("What stock notes do I have for Microsoft (MSFT)?")

        self.assertEqual(match.decision.route_id, RouteId.STOCK_NOTE_EXACT)
        self.assertEqual(match.decision.arguments["tickers"], ["MSFT"])

    def test_meaning_based_note_query_uses_embeddings(self):
        match = route("Which currently saved, non-deleted note says INTC issued new shares?")

        self.assertEqual(match.decision.route_id, RouteId.STOCK_NOTE_SEMANTIC)
        self.assertEqual(match.decision.tool, "search_documents")
        self.assertEqual(match.decision.arguments["domain"], "stock_note")
        self.assertEqual(match.decision.arguments["ticker"], "INTC")

    def test_share_total_uses_all_exact_ticker_notes(self):
        match = route("How many shares of BKNG did I buy so far?")

        self.assertEqual(match.decision.route_id, RouteId.STOCK_NOTE_AGGREGATE)
        self.assertEqual(match.decision.tool, "query_stock_notes")

    def test_multi_ticker_weekly_alert_uses_exact_tool(self):
        match = route("Which weekly Supertrend alerts are recorded for GOOG and GOOGL?")

        self.assertEqual(match.decision.route_id, RouteId.STOCK_ALERT_EXACT)
        self.assertEqual(match.decision.arguments["tickers"], ["GOOGL", "GOOG"])
        self.assertEqual(match.decision.arguments["timeframe"], "weekly")

    def test_exact_alert_date_and_direction_are_filters(self):
        match = route("List every bullish weekly Supertrend alert recorded on 2026-08-07.")

        self.assertEqual(match.decision.arguments["start_date"], "2026-08-07")
        self.assertEqual(match.decision.arguments["end_date"], "2026-08-07")
        self.assertEqual(match.decision.arguments["direction"], "bullish")

    def test_direction_choice_question_does_not_pre_filter_answer(self):
        match = route("Was the weekly Supertrend alert for NFLX bullish or bearish, and when was it recorded?")

        self.assertNotIn("direction", match.decision.arguments)

    def test_latest_alert_limit_and_direction(self):
        match = route("What are the 3 most recent tickers for whom super trend buy was triggered?")

        self.assertEqual(match.decision.arguments["limit"], 3)
        self.assertTrue(match.decision.arguments["latest_per_ticker"])
        self.assertEqual(match.decision.arguments["direction"], "bullish")

    def test_workout_meaning_query_uses_semantic_route(self):
        match = route("Find a stored workout with an AMRAP structure.")

        self.assertEqual(match.decision.route_id, RouteId.WORKOUT_SEMANTIC)
        self.assertEqual(match.decision.arguments["domain"], "workout")

    def test_explicit_weekly_smas_preserve_both_requested_periods(self):
        for question in (
            "whats the 50 week and 200 week moving average of BTC (bitcoin) price?",
            "What are the 50- and 200-week SMAs for Bitcoin?",
            "Show weekly SMA 50 and 200 for Bitcoin.",
        ):
            with self.subTest(question=question):
                match = route(question)
                self.assertEqual(match.decision.route_id, RouteId.WEEKLY_MOVING_AVERAGE)
                self.assertEqual(match.decision.arguments, {
                    "ticker": "BTC-USD", "timeframe": "weekly", "periods": [50, 200],
                })

    def test_weekly_sma_does_not_intercept_daily_sma_or_ema(self):
        for question in (
            "What is the 50-day moving average of Bitcoin?",
            "What is the 50-week exponential moving average of Bitcoin?",
            "How did the moving average for Bitcoin change over the last 2 weeks?",
        ):
            with self.subTest(question=question):
                self.assertIsNone(route(question).decision)

    def test_latest_price_requires_exactly_one_ticker(self):
        match = route("What is the latest closing price for MSFT?")

        self.assertEqual(match.decision.route_id, RouteId.LATEST_PRICE)
        self.assertEqual(match.decision.arguments, {"ticker": "MSFT"})

    def test_undefined_recent_window_falls_back(self):
        match = route("What have I written about MSFT recently?")

        self.assertIsNone(match.decision)
        self.assertEqual(match.fallback_reason, "undefined_relative_date")

    def test_unresolved_ticker_falls_back(self):
        match = route("What stock notes do I have for NOTAREALTICKER?")

        self.assertIsNone(match.decision)
        self.assertEqual(match.fallback_reason, "stock_note_requires_resolved_ticker")


if __name__ == "__main__":
    unittest.main()
