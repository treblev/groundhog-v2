from datetime import date, timedelta
import subprocess
import unittest
from unittest.mock import patch

from scripts import daily_ingestion as jobs


class DailyTests(unittest.TestCase):
    @patch.object(jobs, "bitcoin_current", return_value=True)
    @patch.object(jobs.subprocess, "run")
    def test_seven_days_and_independent_failures(self, execute, fresh):
        for n in range(7):
            day = date(2026,12,21) + timedelta(days=n)
            for market in (0, 1, subprocess.TimeoutExpired("market", 1800), OSError()):
                execute.reset_mock()
                execute.side_effect = [subprocess.CompletedProcess([], market) if isinstance(market,int) else market,
                                       subprocess.CompletedProcess([], 0)]
                self.assertEqual(jobs.run(day, ["--lookback-days","7"]), int(market != 0))
                first, second = execute.call_args_list
                self.assertIn("daily-stocks" if n < 5 else "weekend-crypto-prices", first.args[0])
                self.assertIn("scripts.sync_garmin", second.args[0])
                fresh.assert_called_with(day)

    @patch.object(jobs, "bitcoin_current", return_value=False)
    @patch.object(jobs, "step", return_value=True)
    def test_missing_bitcoin_fails_job(self, step, fresh):
        self.assertEqual(jobs.run(date(2026,12,26), []), 1)

    @patch("ingestion.stocks.run")
    @patch.object(jobs, "bitcoin_current", side_effect=[False, True])
    @patch.object(jobs, "step", side_effect=[False, True])
    def test_weekday_recovery_fetches_only_bitcoin_and_retains_market_failure(self, step, fresh, fetch):
        self.assertEqual(jobs.run(date(2026, 12, 25), []), 1)
        self.assertEqual(step.call_args_list[1].args[0], "fitness.sync")
        fetch.assert_called_once_with(tickers={"BTC-USD"})
        self.assertEqual(fresh.call_count, 2)
