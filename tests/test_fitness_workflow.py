import unittest
from unittest.mock import Mock, patch

from scripts.fitness_progress import main


class FitnessWorkflowTests(unittest.TestCase):
    @patch("scripts.fitness_progress.subprocess.run")
    def test_summary_failure_stops_workflow(self, run):
        run.return_value.returncode = 3
        self.assertEqual(main(["weekly"]), 3)
        run.assert_called_once()

    @patch("scripts.fitness_progress.subprocess.run")
    def test_delivery_and_index_failure_policy(self, run):
        for period, expected in (("weekly", 0), ("monthly", 2)):
            run.reset_mock()
            run.side_effect = [Mock(returncode=0), Mock(returncode=2)]
            self.assertEqual(main([period]), expected)
            summary, index = run.call_args_list
            self.assertEqual("--notify" in summary.args[0], period == "weekly")
            self.assertIn(period, summary.args[0])
            self.assertEqual(index.args[0][-3:], ["scripts.index_semantic_documents", "--domain", "activity_progress"])
