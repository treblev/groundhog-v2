import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import openclaw_deliver_outbox


class OpenClawDeliverOutboxTests(unittest.TestCase):
    def test_format_message_prefers_payload_message(self):
        item = {
            "event_type": "stock_alert_created",
            "payload": '{"message": "EXC: Golden Cross", "ticker": "EXC"}',
        }

        self.assertEqual(
            openclaw_deliver_outbox._format_message(item),
            "EXC: Golden Cross",
        )

    def test_format_message_falls_back_to_event_details(self):
        item = {
            "event_type": "stock_alert_created",
            "payload": '{"ticker": "EXC", "alert_type": "golden_cross", "date": "2026-07-23"}',
        }

        self.assertEqual(
            openclaw_deliver_outbox._format_message(item),
            "Groundhog stock_alert_created (EXC, golden_cross, 2026-07-23)",
        )


class OutboxAcknowledgmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_sent_item_is_counted_only_after_matching_acknowledgment(self):
        pending = [{"id": "synthetic-outbox", "payload": {"message": "Synthetic alert"}}]
        for acknowledgment, expected_exit in (
            ([{"id": "synthetic-outbox", "status": "delivered"}], 0),
            ([{"id": "different-outbox", "status": "delivered"}], 1),
            ({"error": "Missing outbox item"}, 1),
            (RuntimeError("Groundhog unavailable"), 1),
        ):
            with (
                self.subTest(acknowledgment=acknowledgment),
                patch.object(sys, "argv", ["outbox", "--target", "synthetic-target"]),
                patch.object(openclaw_deliver_outbox, "_send_telegram", return_value=True),
                patch.object(openclaw_deliver_outbox, "_call_groundhog_tool", AsyncMock(side_effect=[pending, acknowledgment])),
                redirect_stdout(io.StringIO()) as stdout,
                redirect_stderr(io.StringIO()) as stderr,
            ):
                self.assertEqual(await openclaw_deliver_outbox.main(), expected_exit)
                self.assertIn(f"delivered={int(expected_exit == 0)}", stdout.getvalue())
                if expected_exit:
                    self.assertIn("could not acknowledge", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
