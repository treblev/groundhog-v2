import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
import json
import math
from dataclasses import dataclass
from decimal import Decimal

import duckdb
import pandas as pd
from config.database import connect as connect_db
from jsonschema import Draft202012Validator, FormatChecker
from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolRequestParams, CallToolResult, ListToolsResult, PaginatedRequestParams, TextContent, Tool,
)

from agent.stock_tools import STOCK_TOOL_SCHEMAS, dispatch_stock_tool
from agent.activity_progress import activity_progress
from agent.memory import find_facts, format_recalled_facts, store_fact
from agent.outbox import set_outbox_status
from agent.semantic_search import search_documents
from agent.weekly_summaries import health_summary, market_summary
from config.settings import DB_PATH
from mcp_server.input_schemas import INPUT_TOOLS
from mcp_server.result_schemas import RESULT_SCHEMAS


_TOOLS = {
    name: tool.model_copy(update={"output_schema": RESULT_SCHEMAS[name]})
    for name, tool in INPUT_TOOLS.items()
}
_FORMAT_CHECKER = FormatChecker()
_INPUT_VALIDATORS = {
    name: Draft202012Validator(tool.input_schema, format_checker=_FORMAT_CHECKER)
    for name, tool in _TOOLS.items()
}
_OUTPUT_VALIDATORS = {
    name: Draft202012Validator(schema, format_checker=_FORMAT_CHECKER)
    for name, schema in RESULT_SCHEMAS.items()
}


@dataclass
class _FormattedResult:
    data: dict | list
    text: str


class _ToolFailure(Exception):
    pass


async def list_tools() -> list[Tool]:
    return list(_TOOLS.values())


async def _on_list_tools(
    _context: ServerRequestContext, _params: PaginatedRequestParams | None,
) -> ListToolsResult:
    return ListToolsResult(tools=await list_tools())


def _tool_error(message: str) -> CallToolResult:
    return CallToolResult(is_error=True, content=[TextContent(type="text", text=message)])


async def _on_call_tool(
    _context: ServerRequestContext, params: CallToolRequestParams,
) -> CallToolResult:
    validator = _INPUT_VALIDATORS.get(params.name)
    if validator is None:
        return _tool_error(f"Unknown tool: {params.name}")
    arguments = params.arguments if params.arguments is not None else {}
    error = next(validator.iter_errors(arguments), None)
    if error is not None:
        return _tool_error(f"Input validation error: {error.message}")
    try:
        result = _dispatch_data(params.name, arguments)
        data, text = _result_channels(result)
        if isinstance(data, list):
            data = {"rows": data}
        if params.name == "search_documents":
            data["domain"] = arguments.get("domain", "workout")
        if params.name in {"get_recent_events", "get_pending_outbox", "search_documents"}:
            field = "facts" if params.name == "search_documents" else "payload"
            for row in data["rows"]:
                if field in row and isinstance(row[field], str):
                    row[field] = _json_value(json.loads(row[field]))
    except Exception as error:
        return _tool_error(str(error))
    error = next(_OUTPUT_VALIDATORS[params.name].iter_errors(data), None)
    if error is not None:
        field = ".".join(map(str, error.absolute_path)) or "result"
        return _tool_error(f"{params.name} returned an invalid value at {field}.")
    return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=data)


server = Server("groundhog", on_list_tools=_on_list_tools, on_call_tool=_on_call_tool)


def _dispatch(
    name: str,
    args: dict,
    connection: duckdb.DuckDBPyConnection | None = None,
) -> str:
    """Render the legacy text form for direct Python callers."""
    try:
        return _result_channels(_dispatch_data(name, args, connection))[1]
    except _ToolFailure as error:
        return str(error)


def _dispatch_data(
    name: str, args: dict, connection: duckdb.DuckDBPyConnection | None = None,
) -> dict | list | _FormattedResult:
    """Handle one MCP call without retaining a DuckDB lock between requests."""
    if name == "search_documents":
        db_path = DB_PATH
        if connection is not None:
            database_rows = connection.execute("PRAGMA database_list").fetchall()
            database_file = next((row[2] for row in database_rows if row[1] == "memory"), None)
            if database_file:
                db_path = database_file
        return search_documents(
            args["query"],
            domain=args.get("domain", "workout"),
            top_k=args.get("top_k", 5),
            start_date=args.get("start_date"),
            end_date=args.get("end_date"),
            section=args.get("section"),
            structure_type=args.get("structure_type"),
            ticker=args.get("ticker"),
            direction=args.get("direction"),
            activity_type=args.get("activity_type"),
            period_kind=args.get("period_kind"),
            db_path=db_path,
        )

    owns_connection = connection is None
    con = connection or connect_db(str(DB_PATH))
    try:
        return _dispatch_with_connection(con, name, args)
    finally:
        if owns_connection:
            con.close()


def _dispatch_with_connection(
    con: duckdb.DuckDBPyConnection, name: str, args: dict
) -> dict | list | _FormattedResult:
    if name == "run_sql":
        try:
            cursor = con.execute(args["query"])
            columns = [{"name": column[0], "type": str(column[1])} for column in cursor.description]
            rows = cursor.fetchall()
            text = _render_table([column["name"] for column in columns], rows, "No results.")
        except Exception as error:
            raise _ToolFailure(f"SQL error: {error}") from error
        return _FormattedResult({"columns": columns, "rows": rows}, text)

    if name == "get_latest_price":
        ticker = args["ticker"]
        row = con.execute(
            "SELECT date, closing_price FROM stock_watchlist WHERE ticker = ? ORDER BY date DESC LIMIT 1",
            [ticker],
        ).fetchone()
        observed_date, price = row if row else (None, None)
        if price is not None:
            text = f"{ticker} closing price on {observed_date}: ${price:,.2f}"
        elif row:
            text = f"No closing price for '{ticker}' on {observed_date}."
        else:
            text = f"No data for '{ticker}'."
        return _FormattedResult({"ticker": ticker, "date": observed_date, "closing_price": price}, text)

    if name == "get_stock_symbols":
        return _query_envelope(con, """
            SELECT DISTINCT upper(ticker) AS ticker
            FROM (
                SELECT ticker FROM stock_watchlist
                UNION ALL SELECT ticker FROM stock_signals
                UNION ALL SELECT ticker FROM stock_alerts
                UNION ALL SELECT ticker FROM stock_notes
            ) symbols
            WHERE ticker IS NOT NULL AND trim(ticker) <> ''
            ORDER BY ticker
        """, limit=1000, cursor=0)

    if name == "query_stock_notes":
        clauses, parameters = [], []
        tickers = [str(item).strip().upper() for item in args.get("tickers", []) if str(item).strip()]
        if tickers:
            clauses.append(f"upper(ticker) IN ({', '.join('?' for _ in tickers)})")
            parameters.extend(tickers)
        if args.get("active_only", True):
            clauses.append("NOT is_deleted")
        if args.get("start_date"):
            clauses.append("CAST(created_at AS DATE) >= ?")
            parameters.append(args["start_date"])
        if args.get("end_date"):
            clauses.append("CAST(created_at AS DATE) <= ?")
            parameters.append(args["end_date"])
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        order = _order(args)
        limit, cursor = _page(args)
        return _query_envelope(
            con,
            f"""
            SELECT id, ticker, note, is_deleted, created_at, updated_at
            FROM stock_notes
            {where}
            ORDER BY created_at {order}, id {order}
            """,
            parameters,
            limit=limit,
            cursor=cursor,
        )

    if name in STOCK_TOOL_SCHEMAS:
        return dispatch_stock_tool(con, name, args)

    if name == "get_recent_activities":
        cursor = con.execute(
            "SELECT date, activity_type, duration_seconds, avg_hr, max_hr, calories FROM activities ORDER BY date DESC LIMIT ?",
            [args.get("limit", 5)],
        )
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchall()
        return _FormattedResult(
            [dict(zip(columns, row)) for row in rows],
            _render_table(columns, rows, "No activities found."),
        )

    if name == "get_activity_summary":
        where, parameters = _date_range(args, "date")
        return _query_rows(con, f"""
            SELECT MIN(date) AS first_date, MAX(date) AS last_date, COUNT(*) AS activity_count,
                   COUNT(*) FILTER (WHERE activity_type = 'running') AS run_count,
                   COUNT(*) FILTER (WHERE activity_type = 'pool swim') AS swim_count,
                   SUM(distance_miles) AS total_distance_miles,
                   SUM(duration_seconds) AS total_duration_seconds,
                   AVG(avg_hr) AS average_hr
            FROM activities {where}
        """, parameters)

    if name == "get_activity_progress":
        return activity_progress(
            con,
            args["period_kind"],
            args.get("period_end"),
            activity_type=args.get("activity_type"),
            current=args.get("current", False),
        )

    if name == "get_sleep_summary":
        where, parameters = _date_range(args, "date")
        return _query_rows(con, f"""
            SELECT MIN(date) AS first_date, MAX(date) AS last_date, COUNT(*) AS night_count,
                   AVG(resting_hr) AS average_resting_hr, AVG(hrv) AS average_hrv,
                   AVG(breath_rate) AS average_breath_rate,
                   AVG(deep_sleep_minutes) AS average_deep_sleep_minutes
            FROM sleep_metrics {where}
        """, parameters)

    if name == "get_workout_for_date":
        return _query_rows(con, """
            SELECT date, day_of_week, name, category, structure_type, description
            FROM workouts WHERE date = ? ORDER BY created_at DESC
        """, [args["date"]])

    if name == "get_data_freshness":
        return _query_rows(con, """
            SELECT 'activities' AS source, MAX(date) AS latest_date FROM activities
            UNION ALL SELECT 'health_metrics', MAX(date) FROM health_metrics
            UNION ALL SELECT 'sleep_metrics', MAX(date) FROM sleep_metrics
            UNION ALL SELECT 'stock_prices', MAX(date) FROM stock_watchlist
            UNION ALL SELECT 'stock_signals', MAX(date) FROM stock_signals
            UNION ALL SELECT 'workouts', MAX(date) FROM workouts
            ORDER BY source
        """)

    if name == "get_market_summary":
        btc = con.execute("""
            WITH prices AS (
                SELECT date, closing_price,
                       LAG(closing_price) OVER (ORDER BY date) AS previous_close
                FROM stock_watchlist WHERE ticker = 'BTC-USD'
            )
            SELECT date, closing_price, previous_close,
                   closing_price - previous_close AS change_amount,
                   CASE WHEN previous_close = 0 THEN NULL
                        ELSE 100 * (closing_price - previous_close) / previous_close END AS change_percent
            FROM prices ORDER BY date DESC LIMIT 1
        """).fetchone()
        signals = _query_rows(con, """
            SELECT timeframe, direction, value, date
            FROM stock_signals
            WHERE ticker = 'BTC-USD' AND signal_type = 'supertrend'
            QUALIFY ROW_NUMBER() OVER (PARTITION BY timeframe ORDER BY date DESC) = 1
            ORDER BY timeframe
        """)
        latest_signal_date = con.execute("SELECT MAX(date) FROM stock_signals").fetchone()[0]
        flips = _query_rows(con, """
            SELECT ticker, alert_type, date, message FROM stock_alerts
            ORDER BY notified_at DESC LIMIT 5
        """)
        return {
            "bitcoin": {"date": btc[0], "price": btc[1], "previous_close": btc[2], "change_amount": btc[3], "change_percent": btc[4]} if btc else None,
            "bitcoin_supertrend": signals,
            "latest_signal_date": latest_signal_date,
            "recent_alerts": flips,
        }

    if name == "get_health_summary":
        row = con.execute(
            "SELECT date, steps, avg_hr, active_minutes FROM health_metrics WHERE date = ?",
            [args["date"]],
        ).fetchone()
        if row is None:
            return _FormattedResult(
                {"date": args["date"], "metrics": None},
                f"No health data for {args['date']}.",
            )
        observed_date, steps, avg_hr, active_minutes = row
        return _FormattedResult(
            {"date": observed_date, "metrics": {"steps": steps, "avg_hr": avg_hr, "active_minutes": active_minutes}},
            f"Date: {observed_date}, Steps: {steps}, Avg HR: {avg_hr}, Active minutes: {active_minutes}",
        )

    if name == "get_weekly_health_summary":
        return health_summary(con, args.get("week_end"))

    if name == "get_weekly_market_summary":
        return market_summary(con, args.get("week_end"))

    if name == "remember":
        fact = args["fact"]
        return _FormattedResult({"id": store_fact(con, fact), "fact": fact}, f"Remembered: {fact}")

    if name == "recall":
        rows = find_facts(con, args["query"], args.get("top_k", 3))
        return _FormattedResult(rows, format_recalled_facts(rows))

    if name == "get_recent_events":
        return _query_rows(con,
            """
            SELECT event_type, source, subject_type, subject_id, occurred_at, payload
            FROM events
            ORDER BY occurred_at DESC
            LIMIT ?
            """,
            [args.get("limit", 20)],
        )

    if name == "get_pending_outbox":
        return _query_rows(con,
            """
            SELECT o.id, e.event_type, e.subject_type, e.subject_id, e.payload, o.created_at
            FROM outbox o
            JOIN events e ON e.id = o.event_id
            WHERE o.status = 'pending'
            ORDER BY o.created_at
            LIMIT ?
            """,
            [args.get("limit", 20)],
        )

    if name == "get_agent_run_status":
        return _query_rows(con,
            """
            SELECT job_name, status, started_at, finished_at, error_text
            FROM agent_runs
            ORDER BY started_at DESC
            LIMIT 1
            """
        )

    if name == "get_latest_alerts":
        return _query_rows(con,
            """
            SELECT date, ticker, alert_type, message, notified_at
            FROM stock_alerts
            ORDER BY notified_at DESC
            LIMIT ?
            """,
            [args.get("limit", 10)],
        )

    if name == "mark_outbox_delivered":
        outbox_id = args["outbox_id"]
        row = con.execute("SELECT id FROM outbox WHERE id = ?", [outbox_id]).fetchone()
        if row is None:
            raise _ToolFailure(json.dumps({"error": f"No outbox item found for '{outbox_id}'."}))
        set_outbox_status(con, outbox_id, "delivered")
        return _query_rows(con,
            "SELECT id, status, delivered_at FROM outbox WHERE id = ?", [outbox_id]
        )

    raise _ToolFailure(f"Unknown tool: {name}")


def _query_rows(
    con: duckdb.DuckDBPyConnection, query: str, parameters: list | None = None
) -> list[dict]:
    cursor = con.execute(query, parameters or [])
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _query_envelope(
    con: duckdb.DuckDBPyConnection,
    query: str,
    parameters: list | None = None,
    *,
    limit: int,
    cursor: int,
) -> dict:
    """Return stable structured rows with explicit truncation metadata."""
    cursor_result = con.execute(
        f"SELECT * FROM ({query}) routed_query LIMIT ? OFFSET ?",
        [*(parameters or []), limit + 1, cursor],
    )
    columns = [column[0] for column in cursor_result.description]
    fetched = cursor_result.fetchall()
    truncated = len(fetched) > limit
    rows = [dict(zip(columns, row)) for row in fetched[:limit]]
    return {
        "rows": rows,
        "count": len(rows),
        "truncated": truncated,
        "next_cursor": cursor + limit if truncated else None,
    }


def _result_channels(result: dict | list | _FormattedResult) -> tuple[dict | list, str]:
    if isinstance(result, _FormattedResult):
        return _json_value(result.data), result.text
    data = _json_value(result)
    return data, json.dumps(data, allow_nan=False)


def _json_value(value):
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if value is None or isinstance(value, (str, bool, int)):
        return value
    return str(value)


def _render_table(columns: list[str], rows: list[tuple], empty: str) -> str:
    if not rows:
        return empty
    display = [
        [float(value) if isinstance(value, Decimal) else value for value in row]
        for row in rows
    ]
    return pd.DataFrame(display, columns=columns).to_string(index=False)


def _date_range(args: dict, column: str) -> tuple[str, list]:
    clauses, parameters = [], []
    if args.get("start_date"):
        clauses.append(f"{column} >= ?")
        parameters.append(args["start_date"])
    if args.get("end_date"):
        clauses.append(f"{column} <= ?")
        parameters.append(args["end_date"])
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", parameters


def _order(args: dict) -> str:
    value = str(args.get("order", "desc")).lower()
    if value not in {"asc", "desc"}:
        raise ValueError("order must be 'asc' or 'desc'")
    return value.upper()


def _page(args: dict) -> tuple[int, int]:
    limit = int(args.get("limit", 100))
    cursor = int(args.get("cursor", 0))
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    if cursor < 0:
        raise ValueError("cursor must be non-negative")
    return limit, cursor


async def main():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
