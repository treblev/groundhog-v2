"""Build chart_app/web before running host contract checks."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

from ingestion.schema import init_db
from config.database import connect

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless((ROOT / "chart_app/web/dist/operations.html").exists(), "build web assets first")
class ReadOnlyApps(unittest.IsolatedAsyncioTestCase):
    async def test_approved_reads_and_denied_edits(self):
        from mcp.client.session import ClientSession
        from mcp.client.stdio import stdio_client, StdioServerParameters
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "demo.duckdb"
            init_db(path)
            with connect(path) as con:
                con.execute("""INSERT INTO stock_watchlist (ticker,date,open,high,low,closing_price,volume)
                    SELECT 'DEMO',current_date-i::int, i+2,i+3,i+1,i+2,50 FROM range(400) r(i)""")
            params = StdioServerParameters(command=sys.executable, args=["-m","chart_app.readonly"],
                cwd=str(ROOT), env={**os.environ, "GROUNDHOG_DB_PATH":str(path)})
            async with stdio_client(params) as (r,w), ClientSession(r,w,extensions={
                "io.modelcontextprotocol/ui":{"mimeTypes":["text/html;profile=mcp-app"]}}) as client:
                await client.initialize()
                tools = {t.name:t for t in (await client.list_tools()).tools}
                self.assertEqual(set(tools), {"open_chart","open_operations","show_chart","show_operations","list_chart_symbols","list_chart_alerts"})
                for name in ("show_chart","show_operations"):
                    launcher = name.replace("show_", "open_")
                    self.assertEqual((await client.call_tool(launcher, {})).structured_content, {"launch": True})
                    self.assertIn("openai/ui", tools[launcher].meta)
                    meta = tools[name].meta
                    self.assertEqual(meta["ui"]["visibility"], ["app"])
                    resource = await client.read_resource(meta["ui"]["resourceUri"])
                    self.assertIn("<script>",resource.contents[0].text)
                self.assertFalse((await client.call_tool("show_operations",{})).is_error)
                chart = await client.call_tool("show_chart",{"ticker":"DEMO"})
                self.assertEqual(chart.structured_content["ticker"],"DEMO")
                self.assertTrue(chart.structured_content["bars"])
                self.assertFalse((await client.call_tool("list_chart_alerts",{})).is_error)
                denied = await client.call_tool("edit_chart_watchlist",{"action":"add","ticker":"DEMO"})
                self.assertTrue(denied.is_error)
