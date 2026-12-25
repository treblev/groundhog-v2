"""Serve the chart-only MCP endpoint and its browser host."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import ipaddress
import os
from urllib.parse import urlsplit
from typing import Literal

import uvicorn
from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, PlainTextResponse

from chart_app.data import INITIAL_WATCHLIST, Period, Timeframe, load_chart
from chart_app.price_rules import create_rule, eligible_symbols, manage_rules
from chart_app.stock_alerts import list_stock_alerts
from chart_app.watchlist import watchlist
from config.database import DatabaseLockTimeout
from config.settings import load_watchlist

ROOT = "/groundhog/tradingview"
RESOURCE = "ui://groundhog/tradingview/chart.html"
BUILD = Path(__file__).with_name("web") / "dist"
READ_ONLY = ToolAnnotations(read_only_hint=True)


def result(summary, payload=None, *, error=False):
    return CallToolResult(content=[TextContent(type="text", text=summary)],
                          structured_content=payload, is_error=error)


def create_app(*, stdio=False):
    from chart_app.operations import snapshot
    entrypoints = {"openai/ui": {"entrypoints": [{"type": "global"}, {"type": "thread"}]}}
    operations = "ui://groundhog/operations/status.html"
    chart = (BUILD / "card.html").read_text()
    if stdio:
        chart = chart.replace("<html ", "<html data-readonly ", 1).replace("</style>", "#add-symbol,.remove-symbol,#rules-tab,#add-alert{display:none!important}</style>", 1)

    apps = Apps()
    apps.add_html_resource(RESOURCE, chart, title="Groundhog TradingView")

    apps.add_html_resource(operations, (BUILD / "operations.html").read_text(), title="Groundhog Operations")

    if stdio:
        # Launch actions return no data to the model. Only the sandbox can
        # request local results from the app-visible tools below.
        @apps.tool(resource_uri=operations, title="Groundhog Operations",
                   annotations=READ_ONLY, meta=entrypoints)
        def open_operations() -> CallToolResult:
            """Open the local read-only job and queue view."""
            return result("Opening Operations", {"launch": True})

        @apps.tool(resource_uri=RESOURCE, title="Groundhog chart",
                   annotations=READ_ONLY, meta=entrypoints)
        def open_chart() -> CallToolResult:
            """Open the read-only market chart."""
            return result("Opening chart", {"launch": True})

    @apps.tool(resource_uri=operations, title="Groundhog Operations", visibility=["app"],
               annotations=READ_ONLY)
    def show_operations() -> CallToolResult:
        """View local workload results, expected schedules, queues and data freshness."""
        return result("Groundhog operations", snapshot())

    @apps.tool(resource_uri=RESOURCE, annotations=READ_ONLY, title="Groundhog chart",
               visibility=["app"] if stdio else None)
    def show_chart(ticker: str = INITIAL_WATCHLIST[0], timeframe: Timeframe = "daily", period: Period = "1y") -> CallToolResult:
        """Show stored candles, moving averages and recorded Supertrend alerts."""
        try:
            data = load_chart(ticker, timeframe, period)
        except ValueError as exc:
            return result(str(exc), error=True)
        except DatabaseLockTimeout:
            return result("Database busy. Retry in a moment.", error=True)
        if data["latest"] is None:
            return result(f"No stored prices for {data['ticker']}.", data)
        return result(f"{data['ticker']} · {len(data['bars'])} {timeframe} bars. Latest stored price {data['latest']}.", data)

    server = MCPServer("Groundhog TradingView", extensions=[apps])

    @server.tool(annotations=READ_ONLY, meta={"ui": {"visibility": ["app"]}})
    def list_chart_alerts(before: str | None = None, ticker: str | None = None,
                          from_date: str | None = None, to_date: str | None = None,
                          alert_types: list[str] | None = None) -> CallToolResult:
        """List weekday stock alerts from the same events used by Telegram."""
        try:
            data = list_stock_alerts(before, ticker=ticker, from_date=from_date, to_date=to_date,
                                     alert_types=alert_types, include_tickers=before is None)
        except DatabaseLockTimeout:
            return result("Database busy. Try again in a moment.", error=True)
        return result(f"{len(data['alerts'])} stock alerts.", data)

    @server.tool(annotations=READ_ONLY, meta={"ui": {"visibility": ["app"]}} if stdio else None)
    def list_chart_symbols() -> CallToolResult:
        """Return the personal chart watchlist and tracked symbols for autocomplete."""
        tickers = watchlist()
        tracked = sorted({symbol for symbol, _ in load_watchlist()})
        return result(", ".join(tickers), {"symbols": tickers, "trackedSymbols": tracked,
                                                "alertSymbols": sorted(eligible_symbols(tracked))})

    if stdio:
        # OpenClaw receives no mutation tools, even for direct MCP calls.
        return server

    @server.tool(meta={"ui": {"visibility": ["app"]}})
    def edit_chart_watchlist(action: Literal["add", "remove"], ticker: str) -> CallToolResult:
        """Add or remove a ticker in the shared chart sidebar."""
        try:
            tickers = watchlist(action, ticker)
        except ValueError as exc:
            return result(str(exc), error=True)
        return result("Watchlist updated.", {"symbols": tickers})

    @server.tool(meta={"ui": {"visibility": ["app"]}})
    def create_price_alert(ticker: str, level: str, direction: Literal["above", "below"]) -> CallToolResult:
        """Save a daily closing-price rule for a tracked stock."""
        try:
            rule = create_rule(ticker, level, direction)
        except ValueError as exc:
            return result(str(exc), error=True)
        except DatabaseLockTimeout:
            return result("Database busy. Try again in a moment.", error=True)
        return result("Price alert saved.", rule)

    @server.tool(meta={"ui": {"visibility": ["app"]}})
    def manage_price_rules(action: Literal["list", "pause", "resume", "rearm", "edit", "delete"],
                           rule_id: str | None = None, level: str | None = None,
                           direction: Literal["above", "below"] | None = None) -> CallToolResult:
        """Manage chart price rules and return their current state."""
        try:
            data = manage_rules(action, rule_id, level, direction)
        except ValueError as exc:
            return result(str(exc), error=True)
        except DatabaseLockTimeout:
            return result("Database busy. Try again in a moment.", error=True)
        return result("Price rules loaded.", data)

    @server.custom_route(ROOT + "/operations", methods=["GET"])
    @server.custom_route(ROOT + "/chart", methods=["GET"])
    @server.custom_route(ROOT + "/chart/{ticker}", methods=["GET"])
    async def page(request):
        return FileResponse(BUILD / "host.html")

    @server.custom_route(ROOT + "/host.js", methods=["GET"])
    async def script(request):
        return FileResponse(BUILD / "host.js", media_type="text/javascript")

    app = server.streamable_http_app(streamable_http_path=ROOT + "/mcp", stateless_http=True,
                                     json_response=True, host="0.0.0.0")
    trusted = ipaddress.ip_network(os.environ.get("GROUNDHOG_CHART_SUBNET", "127.0.0.0/8"))
    hosts = {"localhost", "127.0.0.1", "::1", *os.environ.get("GROUNDHOG_CHART_HOSTS", "").split(",")}

    async def lan_only(request, call_next):
        peer = ipaddress.ip_address(request.client.host)
        origin = request.headers.get("origin")
        if (not (peer.is_loopback or peer in trusted) or request.url.hostname not in hosts
                or (origin and urlsplit(origin).hostname not in hosts)):
            return PlainTextResponse("Access denied", status_code=403)
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=lan_only)
    return app


if __name__ == "__main__":
    uvicorn.run(create_app(), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")),
                proxy_headers=False)
