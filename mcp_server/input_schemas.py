"""Input schemas and descriptions shared by the data MCP server and LangGraph."""

from copy import deepcopy

from mcp.types import Tool

from agent.stock_tools import STOCK_TOOL_SCHEMAS
from mcp_server.tool_docs import load_tool_documentation


_STRING = {"type": "string"}
_DATE = {"type": "string", "format": "date"}
_DATE_RANGE = {"start_date": _DATE, "end_date": _DATE}
_TICKERS = {"type": "array", "items": _STRING}
_PERIOD_KIND = {"type": "string", "enum": ["weekly", "monthly"]}


def _integer(default, *, minimum=0, maximum=None):
    schema = {"type": "integer", "minimum": minimum, "default": default}
    if maximum is not None:
        schema["maximum"] = maximum
    return schema


def _schema(properties=None, *, required=()):
    return {
        "type": "object",
        "properties": properties or {},
        "required": list(required),
        "additionalProperties": False,
    }


_INPUT_SCHEMAS = {
    "run_sql": _schema({"query": _STRING}, required=("query",)),
    "get_latest_price": _schema({"ticker": _STRING}, required=("ticker",)),
    "get_stock_symbols": _schema(),
    "query_stock_notes": _schema({
        "tickers": _TICKERS,
        **_DATE_RANGE,
        "active_only": {"type": "boolean", "default": True},
        "order": {"type": "string", "enum": ["asc", "desc"], "default": "desc"},
        "limit": _integer(100, minimum=1, maximum=100),
        "cursor": _integer(0),
    }),
    **STOCK_TOOL_SCHEMAS,
    "get_recent_activities": _schema({"limit": _integer(5)}),
    "get_activity_summary": _schema(_DATE_RANGE),
    "get_activity_progress": _schema({
        "period_kind": _PERIOD_KIND,
        "period_end": _DATE,
        "activity_type": _STRING,
        "current": {"type": "boolean", "default": False},
    }, required=("period_kind",)),
    "get_sleep_summary": _schema(_DATE_RANGE),
    "get_workout_for_date": _schema({"date": _DATE}, required=("date",)),
    "search_documents": _schema({
        "query": {"type": "string", "minLength": 1},
        "domain": {
            "type": "string",
            "enum": ["workout", "stock_alert", "stock_note", "activity_progress", "summary"],
            "default": "workout",
        },
        "top_k": _integer(5, minimum=1, maximum=10),
        **_DATE_RANGE,
        "section": _STRING,
        "structure_type": _STRING,
        "ticker": _STRING,
        "direction": {"type": "string", "enum": ["bullish", "bearish"]},
        "activity_type": _STRING,
        "period_kind": _PERIOD_KIND,
    }, required=("query",)),
    "get_data_freshness": _schema(),
    "get_market_summary": _schema(),
    "get_health_summary": _schema({"date": _DATE}, required=("date",)),
    "get_weekly_health_summary": _schema({"week_end": _DATE}),
    "get_weekly_market_summary": _schema({"week_end": _DATE}),
    "remember": _schema({"fact": _STRING}, required=("fact",)),
    "recall": _schema({"query": _STRING, "top_k": _integer(3)}, required=("query",)),
    "get_recent_events": _schema({"limit": _integer(20)}),
    "get_pending_outbox": _schema({"limit": _integer(20)}),
    "get_agent_run_status": _schema(),
    "get_latest_alerts": _schema({"limit": _integer(10)}),
    "mark_outbox_delivered": _schema({"outbox_id": _STRING}, required=("outbox_id",)),
}

TOOL_DOCUMENTATION = load_tool_documentation(expected_tool_names=_INPUT_SCHEMAS.keys())


def _documented_tool(name, input_schema):
    documentation = TOOL_DOCUMENTATION[name]
    schema = deepcopy(input_schema)
    schema["properties"] = {
        argument: dict(specification)
        for argument, specification in schema["properties"].items()
    }
    for argument in {"start_date", "end_date", "as_of"} & schema["properties"].keys():
        schema["properties"][argument]["format"] = "date"
    for argument, description in documentation.arguments.items():
        schema["properties"][argument]["description"] = description
    return Tool(name=name, description=documentation.description, input_schema=schema)


INPUT_TOOLS = {name: _documented_tool(name, schema) for name, schema in _INPUT_SCHEMAS.items()}
