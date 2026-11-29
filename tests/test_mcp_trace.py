"""Exercise the actual MCP stdio boundary with synthetic payloads."""

import json
import os
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError
from mcp.types import CONNECTION_CLOSED, INTERNAL_ERROR, REQUEST_TIMEOUT

from agent.mcp_trace import TracedClientSession, local_mcp_trace, traced_stdio_args
from config.database import connect
from ingestion.schema import init_db
from langgraph_client import client


FIXTURE = r"""
import asyncio
import os

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError
from mcp.types import INTERNAL_ERROR, CallToolResult, ListToolsResult, TextContent, Tool


async def call_tool(_context, params):
    scenario = params.arguments["scenario"]
    if scenario == "rpc_error":
        raise MCPError(code=INTERNAL_ERROR, message="SYNTHETIC_PRIVATE_ERROR")
    if scenario == "disconnect":
        os._exit(0)
    if scenario == "timeout":
        await asyncio.sleep(2)
    return CallToolResult(
        content=[TextContent(type="text", text="SYNTHETIC_PRIVATE_RESULT")],
        is_error=scenario == "handler_error",
    )


async def list_tools(_context, _params):
    return ListToolsResult(tools=[Tool(name="SYNTHETIC_PRIVATE_TOOL_NAME", input_schema={"type": "object"})])


async def main():
    server = Server("synthetic-server", on_call_tool=call_tool, on_list_tools=list_tools)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


asyncio.run(main())
"""


class McpStdioTraceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixture = self.root / "server.py"
        self.fixture.write_text(FIXTURE)
        self.request_id = "a" * 32

    @asynccontextmanager
    async def session(self, *, stderr=None):
        with local_mcp_trace(self.request_id, self.root, report_spans=stderr is not None):
            args, env = traced_stdio_args([str(self.fixture)], {
                "SYNTHETIC_TOKEN": "SYNTHETIC_PRIVATE_CREDENTIAL",
            })
            parameters = StdioServerParameters(command=sys.executable, args=args, env=env)
            options = {"errlog": stderr} if stderr is not None else {}
            async with stdio_client(parameters, **options) as (read, write):
                async with TracedClientSession(read, write, read_timeout_seconds=3) as session:
                    await session.initialize()
                    yield session

    async def call(self, session, scenario, **kwargs):
        return await session.call_tool("SYNTHETIC_PRIVATE_TOOL_NAME", {
            "scenario": scenario,
            "argument": "SYNTHETIC_PRIVATE_ARGUMENT",
            "prompt": "SYNTHETIC_PRIVATE_PROMPT",
        }, **kwargs)

    def read_tool_spans(self):
        text = "".join(path.read_text() for path in (self.root / "mcp").glob("*.jsonl"))
        for secret in ("RESULT", "ARGUMENT", "PROMPT", "TOOL_NAME", "ERROR", "CREDENTIAL"):
            self.assertNotIn(f"SYNTHETIC_PRIVATE_{secret}", text)
        return [row for line in text.splitlines() if (row := json.loads(line))["method"] == "tools/call"]

    def assert_span_pair(self, client, server, outcome, rpc_code=None):
        self.assertEqual(client["trace_id"], server["trace_id"])
        self.assertEqual(client["span_id"], server["parent_span_id"])
        for span in (client, server):
            self.assertEqual(span["request_id"], self.request_id)
            self.assertEqual(span["transport"], "stdio")
            self.assertEqual(span["outcome"], outcome)
            self.assertEqual(span.get("rpc_code"), rpc_code)
            self.assertGreaterEqual(span["duration_ms"], 0)

    async def test_success_and_handler_and_rpc_errors_join_the_subprocess_spans(self):
        async with self.session() as session:
            self.assertFalse((await self.call(session, "success")).is_error)
            self.assertTrue((await self.call(session, "handler_error")).is_error)
            with self.assertRaises(MCPError) as raised:
                await self.call(session, "rpc_error")
            self.assertEqual(raised.exception.error.code, INTERNAL_ERROR)

        rows = self.read_tool_spans()
        self.assertEqual(len(rows), 6)
        self.assertEqual(len({row["trace_id"] for row in rows}), 1)
        clients = [row for row in rows if row["side"] == "client"]
        servers = {row["parent_span_id"]: row for row in rows if row["side"] == "server"}
        for client, outcome, rpc_code in zip(
            clients, ["ok", "handler_error", "rpc_error"], [None, None, INTERNAL_ERROR], strict=True,
        ):
            self.assert_span_pair(client, servers[client["span_id"]], outcome, rpc_code)

    async def test_a_closed_subprocess_is_a_transport_error(self):
        async with self.session() as session:
            with self.assertRaises(MCPError) as raised:
                await self.call(session, "disconnect")
            self.assertEqual(raised.exception.error.code, CONNECTION_CLOSED)

        rows = self.read_tool_spans()
        self.assertEqual([(row["side"], row["outcome"]) for row in rows], [("client", "transport_error")])

    async def test_a_request_timeout_has_a_distinct_client_outcome(self):
        async with self.session() as session:
            with self.assertRaises(MCPError) as raised:
                await self.call(session, "timeout", read_timeout_seconds=0.05)
            self.assertEqual(raised.exception.error.code, REQUEST_TIMEOUT)
        clients = [row for row in self.read_tool_spans() if row["side"] == "client"]
        self.assertEqual([row["outcome"] for row in clients], ["timeout"])

    async def test_opt_in_reports_only_safe_tool_spans_through_stderr(self):
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr:
            with patch.object(sys, "stderr", stderr):
                async with self.session(stderr=stderr) as session:
                    self.assertFalse((await self.call(session, "success")).is_error)
            stderr.seek(0)
            lines = stderr.read().splitlines()
        prefix = "GROUNDHOG_MCP_SPAN "
        records = [json.loads(line[len(prefix):]) for line in lines if line.startswith(prefix)]
        self.assertEqual(len(records), 2)
        self.assertEqual({row["method"] for row in records}, {"tools/call"})
        self.assertCountEqual(records, self.read_tool_spans())
        self.assertNotIn("SYNTHETIC_PRIVATE", json.dumps(records))

    async def test_disabled_and_unwritable_sinks_leave_calls_working(self):
        with patch.dict(os.environ, {"GROUNDHOG_MCP_TRACE_ENABLED": "0"}):
            async with self.session() as session:
                self.assertFalse((await self.call(session, "success")).is_error)
        self.assertFalse((self.root / "mcp").exists())

        (self.root / "mcp").write_text("A file where the trace directory would be.")
        async with self.session() as session:
            self.assertFalse((await self.call(session, "success")).is_error)
        self.assertTrue((self.root / "mcp").is_file())

    async def test_ask_joins_the_existing_request_id_to_the_real_data_server(self):
        database_path = self.root / "synthetic.duckdb"
        init_db(database_path)
        with connect(database_path) as database:
            database.execute("INSERT INTO stock_watchlist (date, ticker, closing_price) VALUES ('2026-11-25', 'AAPL', 123.45)")

        async def fetch_price(session, *_args):
            result = await session.call_tool("get_latest_price", {"ticker": "AAPL"})
            self.assertFalse(result.is_error)
            return result.content[0].text

        metrics = {}
        with (
            patch.dict(os.environ, {
                "GROUNDHOG_DB_PATH": str(database_path),
                "GROUNDHOG_CALENDAR_CONFIG": "",
                "GROUNDHOG_MCP_TRACE_ENABLED": "1",
            }),
            patch("agent.request_trace.TRACE_DIR", self.root),
            patch.object(client, "_ask_fallback", new=fetch_price),
        ):
            answer = await client.ask_question("What is the latest closing price for AAPL?", True, metrics)
        self.assertIn("123.45", answer)
        existing = [json.loads(line) for path in self.root.glob("*.jsonl") for line in path.read_text().splitlines()]
        self.assertEqual({row["request_id"] for row in existing}, {metrics["request_id"]})
        exported = self.read_tool_spans()
        self.assertEqual({row["request_id"] for row in exported}, {metrics["request_id"]})
        self.assertEqual({row["side"] for row in exported}, {"client", "server"})
        self.assertNotIn("123.45", json.dumps(exported))
