import asyncio
import io
import os
import sys
import unittest
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

from agent.ask_progress import AskProgress, AskStage
from langgraph_client import client
from langgraph_client.client import ask_question
from langgraph_client.routing import RequestFeatures, RouteDecision, RouteId
from scripts import ask_groundhog


class AskGroundhogTests(unittest.TestCase):
    def test_mcp_subprocess_receives_groundhog_database_environment(self):
        with (
            patch.dict(os.environ, {"GROUNDHOG_DB_PATH": "/tmp/groundhog-test.duckdb"}),
            patch.object(client, "stdio_client", side_effect=RuntimeError("stop after parameters")) as stdio,
        ):
            with self.assertRaisesRegex(RuntimeError, "stop after parameters"):
                asyncio.run(ask_question("test environment forwarding"))

        parameters = stdio.call_args.args[0]
        self.assertEqual(
            parameters.env["GROUNDHOG_DB_PATH"],
            "/tmp/groundhog-test.duckdb",
        )

    def test_empty_question_is_rejected_without_starting_agent(self):
        with self.assertRaises(ValueError):
            asyncio.run(ask_question("  "))

    def test_cli_prints_only_agent_answer(self):
        stdout = io.StringIO()
        with (
            patch.object(ask_groundhog, "ask_question", new=AsyncMock(return_value="Your latest run was 2.27 miles.")),
            patch.object(sys, "argv", ["ask_groundhog.py", "latest", "run"]),
            redirect_stdout(stdout),
        ):
            exit_code = asyncio.run(ask_groundhog.main())

        self.assertEqual(exit_code, 0)
        self.assertEqual(stdout.getvalue(), "Your latest run was 2.27 miles.\n")

    def test_cli_can_disable_only_weekly_sma_routing(self):
        answer = AsyncMock(return_value="Reviewed answer.")
        with (
            patch.object(ask_groundhog, "ask_question", answer),
            patch.object(sys, "argv", ["ask_groundhog.py", "--no-weekly-sma-routing", "BTC weekly SMA"]),
            patch.object(sys.stdin, "isatty", return_value=False),
            patch.object(sys.stderr, "isatty", return_value=False),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(asyncio.run(ask_groundhog.main()), 0)
        answer.assert_awaited_once_with("BTC weekly SMA", weekly_sma_routing_enabled=False)

    def test_cli_progress_goes_to_stderr_and_answer_stays_on_stdout(self):
        async def answer(_question, *, on_progress):
            on_progress(AskStage.REVIEWING)
            return "Reviewed answer."

        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.object(ask_groundhog, "ask_question", new=answer),
            patch.object(sys, "argv", ["ask_groundhog.py", "--progress", "test question"]),
            redirect_stdout(stdout), redirect_stderr(stderr),
        ):
            self.assertEqual(asyncio.run(ask_groundhog.main()), 0)

        self.assertEqual(stdout.getvalue(), "Reviewed answer.\n")
        self.assertEqual(stderr.getvalue(), f"{AskStage.REVIEWING}\n")


class AskProgressTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def ask_connections(self, mcp_call):
        @asynccontextmanager
        async def stdio(_parameters):
            yield None, None

        @asynccontextmanager
        async def session(_read, _write):
            yield SimpleNamespace(initialize=AsyncMock(), call_tool=mcp_call)

        decision = RouteDecision(RouteId.STOCK_NOTE_EXACT, "query_stock_notes", {"tickers": ["TEST"]})
        with (
            patch.object(client, "stdio_client", stdio),
            patch.object(client, "ClientSession", session),
            patch.object(client, "configured_calendar_path", return_value=None),
            patch.object(client, "_route_question", new=AsyncMock(return_value=(RequestFeatures(), decision, None))),
            patch.object(client, "AskProgress", partial(AskProgress, interval=0.025)),
        ):
            yield

    async def test_weekly_sma_routing_requires_opt_in(self):
        name = "GROUNDHOG_ASK_WEEKLY_SMA_ROUTING_ENABLED"
        async with self.ask_connections(AsyncMock()):
            with patch.dict(os.environ), patch.object(
                client, "_ask_routed", new=AsyncMock(return_value="Reviewed answer."),
            ):
                os.environ.pop(name, None)
                for setting, expected in ((None, False), ("0", False), ("1", True)):
                    with self.subTest(setting=setting):
                        if setting is not None:
                            os.environ[name] = setting
                        self.assertEqual(await ask_question("BTC weekly SMA", routing_enabled=True), "Reviewed answer.")
                        self.assertIs(client._route_question.await_args.kwargs["weekly_sma_routing_enabled"], expected)

    async def test_slow_request_reports_each_stage_before_returning_the_reviewed_answer(self):
        release_lookup, release_draft, release_review = (asyncio.Event() for _ in range(3))
        stages = asyncio.Queue()

        async def lookup(_name, _arguments):
            await release_lookup.wait()
            return SimpleNamespace(content=[SimpleNamespace(text="Synthetic private tool result")])

        draft = FakeMessagesListChatModel(responses=[AIMessage(content="Reviewed answer.")])
        reviewer = FakeMessagesListChatModel(responses=[AIMessage(content='{"grounded": true, "safe": true}')])
        generate = FakeMessagesListChatModel._agenerate

        async def wait_for_test(model, *args, **kwargs):
            await (release_draft if model is draft else release_review).wait()
            return await generate(model, *args, **kwargs)

        async with self.ask_connections(lookup):
            with (
                patch.object(client, "ChatOllama", return_value=draft),
                patch.object(client, "_make_reviewer_model", return_value=reviewer),
                patch.object(FakeMessagesListChatModel, "_agenerate", wait_for_test),
            ):
                async with asyncio.TaskGroup() as tasks:
                    answer = tasks.create_task(ask_question("Synthetic prompt", True, on_progress=stages.put_nowait))
                    for stage, release in (
                        (AskStage.RETRIEVING, release_lookup),
                        (AskStage.DRAFTING, release_draft),
                        (AskStage.REVIEWING, release_review),
                    ):
                        self.assertIs(await asyncio.wait_for(stages.get(), 1), stage)
                        self.assertFalse(answer.done())
                        release.set()
                self.assertEqual(answer.result(), "Reviewed answer.")
        self.assertTrue(stages.empty())

    async def test_failed_review_keeps_the_unreviewed_draft_private(self):
        result = SimpleNamespace(content=[SimpleNamespace(text="Synthetic tool evidence")])
        draft = FakeMessagesListChatModel(responses=[AIMessage(content="Unverified draft")])
        reviewer = FakeMessagesListChatModel(responses=[AIMessage(content='{"grounded": false, "safe": true}')])
        generate = FakeMessagesListChatModel._agenerate

        async def slow_review(model, *args, **kwargs):
            if model is reviewer:
                await asyncio.sleep(0.05)
            return await generate(model, *args, **kwargs)

        async with self.ask_connections(AsyncMock(return_value=result)):
            with (
                patch.object(client, "ChatOllama", return_value=draft),
                patch.object(client, "_make_reviewer_model", return_value=reviewer),
                patch.object(FakeMessagesListChatModel, "_agenerate", slow_review),
            ):
                stages = []
                answer = await ask_question("Synthetic prompt", True, on_progress=stages.append)
        self.assertEqual(answer, client.AnswerReviewMiddleware._GROUNDING_DECLINE_MESSAGE)
        self.assertIn(AskStage.REVIEWING, stages)
        self.assertTrue(all(isinstance(stage, AskStage) for stage in stages))

    async def test_tool_error_keeps_retrieval_status_generic_and_preserves_fallback(self):
        stages = asyncio.Queue()

        async def failed_lookup(_name, _arguments):
            await asyncio.sleep(0.05)
            raise RuntimeError("Synthetic private tool error")

        async with self.ask_connections(failed_lookup):
            with patch.object(client, "_ask_fallback", new=AsyncMock(return_value="Fallback answer.")) as fallback:
                answer = await ask_question("Synthetic prompt", True, on_progress=stages.put_nowait)
        self.assertEqual(answer, "Fallback answer.")
        self.assertIs(stages.get_nowait(), AskStage.RETRIEVING)
        self.assertTrue(stages.empty())
        fallback.assert_awaited_once()

    async def test_cancellation_stops_pending_progress(self):
        lookup_started = asyncio.Event()

        async def blocked_lookup(_name, _arguments):
            lookup_started.set()
            await asyncio.Future()

        stages = []
        async with self.ask_connections(blocked_lookup):
            answer = asyncio.create_task(ask_question("Synthetic prompt", True, on_progress=stages.append))
            await asyncio.wait_for(lookup_started.wait(), 1)
            answer.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await answer
        await asyncio.sleep(0.05)
        self.assertEqual(stages, [])

    async def test_progress_coalesces_quick_transitions_and_repeated_stages(self):
        stages = asyncio.Queue()
        progress = AskProgress(stages.put_nowait, interval=0.025)
        self.addCleanup(progress.close)
        progress.update(AskStage.RETRIEVING)
        progress.update(AskStage.DRAFTING)
        progress.update(AskStage.DRAFTING)
        self.assertTrue(stages.empty())
        self.assertIs(await asyncio.wait_for(stages.get(), 1), AskStage.DRAFTING)
        progress.update(AskStage.DRAFTING)
        await asyncio.sleep(0.05)
        self.assertTrue(stages.empty())


if __name__ == "__main__":
    unittest.main()
