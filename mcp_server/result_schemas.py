"""JSON Schema for successful results from the Groundhog data MCP server."""

from agent.stock_tools import STOCK_TOOL_OUTPUT_SCHEMAS


STRING = {"type": "string"}
DATE = {"type": "string", "format": "date"}
NUMBER = {"type": "number"}
INTEGER = {"type": "integer"}
BOOLEAN = {"type": "boolean"}
NULL = {"type": "null"}
JSON_VALUE = {"type": ["object", "array", "string", "number", "boolean", "null"]}


def _nullable(schema):
    return {"anyOf": [schema, NULL]}


def _array(items):
    return {"type": "array", "items": items}


def _record(fields, *, optional=()):
    return {
        "type": "object",
        "properties": fields,
        "required": [name for name in fields if name not in optional],
        "additionalProperties": False,
    }


def _fields(schema, names):
    return dict.fromkeys(names.split(), schema)


def _rows(item):
    return _record({"rows": _array(item)})


TEXT_OR_NULL = _nullable(STRING)
DATE_OR_NULL = _nullable(DATE)
NUMBER_OR_NULL = _nullable(NUMBER)
INTEGER_OR_NULL = _nullable(INTEGER)
STRINGS = _array(STRING)

_PAGE_FIELDS = {
    "count": INTEGER, "next_cursor": INTEGER_OR_NULL, "truncated": BOOLEAN,
}
_WINDOW = _record({
    "reference_date": DATE, "start_date": DATE_OR_NULL, "end_date": DATE, "timezone": STRING,
})
_STOCK_PAGE_FIELDS = {
    **_PAGE_FIELDS, "total_count": INTEGER, "window": _WINDOW,
    "source": STRING, "latest_available_date": DATE_OR_NULL,
}


def _stock_page(row, **fields):
    return _record({"rows": _array(row), **_STOCK_PAGE_FIELDS, **fields})


_PRICE = _record({
    "ticker": STRING, "date": DATE, "volume": INTEGER_OR_NULL,
    **_fields(NUMBER_OR_NULL, "open high low closing_price"),
})
_SIGNAL_FIELDS = {
    "date": DATE_OR_NULL, "value": NUMBER_OR_NULL,
    **_fields(TEXT_OR_NULL, "timeframe direction"),
}
_SIGNAL = _record({"id": STRING, **_SIGNAL_FIELDS, **_fields(TEXT_OR_NULL, "ticker signal_type")})
_MARKET_ALERT_FIELDS = {"date": DATE_OR_NULL, **_fields(TEXT_OR_NULL, "ticker alert_type message")}
_ALERT_FIELDS = {**_MARKET_ALERT_FIELDS, "notified_at": TEXT_OR_NULL}
_STOCK_ALERT_FIELDS = {
    "id": STRING, **_ALERT_FIELDS, **_fields(TEXT_OR_NULL, "timeframe direction signal_type"),
}
_NOTE_FIELDS = _fields(STRING, "id note created_at updated_at")

_ALERT_GROUP = _record({
    **_fields(INTEGER, "alert_count ticker_count"),
    **_fields(DATE_OR_NULL, "first_date last_date"),
    **_fields(TEXT_OR_NULL, "ticker alert_type direction timeframe"),
    **_fields(DATE_OR_NULL, "date week month"),
}, optional=("ticker", "alert_type", "direction", "timeframe", "date", "week", "month"))
# Every grouping operation produces exactly one group key.
_ALERT_GROUP["oneOf"] = [{"required": [name]} for name in (
    "ticker", "alert_type", "direction", "timeframe", "date", "week", "month",
)]

_ACTIVITY_ROW = _record({
    "date": DATE_OR_NULL, "activity_type": TEXT_OR_NULL,
    **_fields(INTEGER_OR_NULL, "duration_seconds avg_hr max_hr calories"),
})
_ACTIVITY_METRIC_OPTIONAL = {
    **_fields(NUMBER_OR_NULL, "pace_seconds_per_mile average_cadence_spm average_power_watts elevation_gain_meters"),
    **_fields(NUMBER, "stairs_climbed stairs_per_minute lengths strokes"),
    "stairs_estimated": BOOLEAN,
    **_fields(NUMBER_OR_NULL, "active_pace_seconds_per_100 average_swolf average_swim_cadence"),
    **_fields(INTEGER, "forgotten_timer_lengths forgotten_timer_activities sets repetitions"),
    "strength_details_complete": BOOLEAN, "weight_total": NUMBER,
}
_ACTIVITY_METRICS = _record({
    "activity_key": STRING,
    **_fields(NUMBER, "sessions duration_minutes moving_minutes distance_miles distance_meters calories training_load"),
    **_fields(NUMBER_OR_NULL, "average_hr max_hr aerobic_training_effect anaerobic_training_effect"),
    "hr_zone_minutes": _record({f"zone_{zone}": NUMBER for zone in range(1, 6)}),
    **_ACTIVITY_METRIC_OPTIONAL,
}, optional=_ACTIVITY_METRIC_OPTIONAL)
_ACTIVITY_CHANGE = _record(_fields(NUMBER_OR_NULL, (
    "sessions_percent duration_percent distance_percent training_load_percent average_hr_delta "
    "pace_seconds_per_mile_delta active_pace_seconds_per_100_delta swolf_delta"
)))
_ACTIVITY_PROGRESS_ROW = _record({
    "activity_key": STRING, "narrative": STRING,
    **_fields(_ACTIVITY_METRICS, "target previous baseline_per_period"),
    **_fields(_ACTIVITY_CHANGE, "change_from_previous change_from_baseline"),
})
_STEP_TOTALS = _record({
    "days_recorded": NUMBER, "total_steps": NUMBER, "average_daily_steps": NUMBER_OR_NULL,
})
_STEP_CHANGE = _record(_fields(NUMBER_OR_NULL, "total_steps_percent average_daily_steps_percent"))
_DAILY_STEPS = _record({
    **_fields(_STEP_TOTALS, "target previous baseline_per_period"),
    **_fields(_STEP_CHANGE, "change_from_previous change_from_baseline"),
})
_ACTIVITY_ROLLUP = _record({
    "activity_key": STRING, "activity_types": STRINGS, "narrative": STRING,
    "sessions": INTEGER, "duration_minutes": NUMBER, "calories": INTEGER, "training_load": NUMBER,
    "daily_steps": _DAILY_STEPS,
})
_SLEEP_AVERAGES = _fields(NUMBER_OR_NULL, (
    "average_resting_hr average_hrv average_breath_rate average_deep_sleep_minutes"
))
_WORKOUT_FIELDS = _fields(TEXT_OR_NULL, "day_of_week name category structure_type")
_SEARCH_COMMON = {"source_id": STRING, "score": NUMBER_OR_NULL}
_SEARCH_ROWS = {
    "workout": _record({
        **_SEARCH_COMMON, **_WORKOUT_FIELDS, "date": DATE_OR_NULL,
        "match_kind": STRING, "section": TEXT_OR_NULL, "matched_text": STRING,
        "full_description": TEXT_OR_NULL,
    }),
    "stock_alert": _record({
        **_SEARCH_COMMON, "date": DATE_OR_NULL,
        **_fields(TEXT_OR_NULL, "ticker direction alert_type message"),
    }),
    "stock_note": _record({
        **_SEARCH_COMMON, "date": DATE, **_fields(STRING, "ticker note created_at updated_at"),
    }),
    "activity_progress": _record({
        **_SEARCH_COMMON, **_fields(DATE, "period_start period_end"),
        **_fields(STRING, "period_kind activity_type note_kind narrative"),
        "facts": {"type": "object"},
    }),
    "summary": _record({
        **_SEARCH_COMMON, "artifact_type": STRING, "content": STRING,
        **_fields(DATE, "period_start period_end"),
    }),
}

_BITCOIN = _record({
    "date": DATE, **_fields(NUMBER_OR_NULL, "price previous_close change_amount change_percent"),
})
_BITCOIN_WEEKLY = _record({
    **_fields(DATE, "first_date last_date"), "trading_days": INTEGER, "trend": STRING,
    **_fields(NUMBER_OR_NULL, "first_close last_close change_amount change_percent weekly_high weekly_low"),
    "total_volume": INTEGER_OR_NULL,
})

_EVENT_FIELDS = {
    **_fields(STRING, "event_type subject_type subject_id"),
    "payload": {"type": "object"},
}

# Bare row lists use object envelopes for older MCP clients. Text blocks keep the
# historic list or table representation for callers that parse that channel.
RESULT_SCHEMAS = {
    **STOCK_TOOL_OUTPUT_SCHEMAS,
    "run_sql": _record({
        "columns": _array(_record({"name": STRING, "type": STRING})),
        "rows": _array(_array(JSON_VALUE)),
    }),
    "get_latest_price": _record({
        "ticker": STRING, "date": DATE_OR_NULL, "closing_price": NUMBER_OR_NULL,
    }),
    "get_stock_symbols": _record({"rows": _array(_record({"ticker": STRING})), **_PAGE_FIELDS}),
    "query_stock_notes": _record({
        "rows": _array(_record({**_NOTE_FIELDS, "ticker": STRING, "is_deleted": BOOLEAN})),
        **_PAGE_FIELDS,
    }),
    "query_stock_alerts": _stock_page(_record(_STOCK_ALERT_FIELDS)),
    "summarize_stock_alerts": _stock_page(
        _ALERT_GROUP, totals=_record(_fields(INTEGER, "alert_count ticker_count")),
    ),
    "query_stock_signals": _stock_page(
        _SIGNAL, ticker_count=INTEGER, mode=STRING, interpretation=STRING,
        value_meaning=_record(_fields(STRING, "sma_cross supertrend")),
    ),
    "query_stock_prices": _stock_page(_PRICE, mode=STRING, price_kind=STRING, missing_tickers=STRINGS),
    "compare_stock_performance": _stock_page(_record({
        "ticker": STRING, "status": STRING, "sessions": INTEGER, "total_volume": INTEGER_OR_NULL,
        **_fields(DATE, "first_date last_date"),
        **_fields(NUMBER, "first_close last_close period_low period_high"),
        **_fields(NUMBER_OR_NULL, "price_change price_change_percent"),
    }), missing_tickers=STRINGS, method=STRING),
    "get_stock_overview": _record({
        "rows": _array(_record({
            "ticker": STRING, "price": _nullable(_PRICE),
            "change_from_previous_stored_close_percent": NUMBER_OR_NULL,
            "moving_averages": _record({"date": DATE_OR_NULL, **_fields(NUMBER_OR_NULL, "sma50 sma200")}),
            "signals": _array(_SIGNAL), "recent_alerts": _array(_record(_STOCK_ALERT_FIELDS)),
            "notes": _array(_record(_NOTE_FIELDS)), "alert_count": INTEGER, "note_count": INTEGER,
            "notes_truncated": BOOLEAN, "available": BOOLEAN,
        })),
        "count": INTEGER, "window": _WINDOW, "note_history_boundary": STRING,
    }),
    "get_stock_alert_outcomes": _stock_page(_record({
        **_STOCK_ALERT_FIELDS, "status": STRING,
        **_fields(INTEGER, "horizon_sessions observed_sessions_after_baseline"),
        **_fields(DATE_OR_NULL, "baseline_date observed_end_date"),
        **_fields(NUMBER_OR_NULL, "baseline_close observed_end_close observed_price_change_percent horizon_price_change_percent"),
    }), method=STRING),
    "get_stock_data_coverage": _record({
        "rows": _array(_record({
            "source": STRING, **_fields(INTEGER, "row_count ticker_count"),
            **_fields(DATE_OR_NULL, "first_date last_date"),
        })),
        "window": _WINDOW, "available": STRINGS, "not_available": STRINGS, "note_history_boundary": STRING,
    }),
    "get_recent_activities": _rows(_ACTIVITY_ROW),
    "get_activity_summary": _rows(_record({
        **_fields(DATE_OR_NULL, "first_date last_date"),
        **_fields(INTEGER, "activity_count run_count swim_count"),
        **_fields(NUMBER_OR_NULL, "total_distance_miles average_hr"), "total_duration_seconds": INTEGER_OR_NULL,
    })),
    "get_activity_progress": _record({
        "period_kind": STRING, "current_partial": BOOLEAN, "baseline_periods": INTEGER,
        **_fields(DATE, "period_start period_end previous_start previous_end baseline_start baseline_end"),
        "daily_steps": _DAILY_STEPS, "activities": _array(_ACTIVITY_PROGRESS_ROW),
        "rollup": _nullable(_ACTIVITY_ROLLUP),
    }),
    "get_sleep_summary": _rows(_record({
        **_fields(DATE_OR_NULL, "first_date last_date"), "night_count": INTEGER, **_SLEEP_AVERAGES,
    })),
    "get_workout_for_date": _rows(_record({
        "date": DATE, **_WORKOUT_FIELDS, "description": TEXT_OR_NULL,
    })),
    "search_documents": {
        "type": "object",
        "oneOf": [
            _record({"domain": {"const": domain}, "rows": _array(row)})
            for domain, row in _SEARCH_ROWS.items()
        ],
    },
    "get_data_freshness": _rows(_record({"source": STRING, "latest_date": DATE_OR_NULL})),
    "get_market_summary": _record({
        "bitcoin": _nullable(_BITCOIN), "bitcoin_supertrend": _array(_record(_SIGNAL_FIELDS)),
        "latest_signal_date": DATE_OR_NULL, "recent_alerts": _array(_record(_MARKET_ALERT_FIELDS)),
    }),
    "get_health_summary": _record({
        "date": DATE,
        "metrics": _nullable(_record(_fields(INTEGER_OR_NULL, "steps avg_hr active_minutes"))),
    }),
    "get_weekly_health_summary": _record({
        **_fields(DATE, "week_start week_end"), "notes": STRINGS,
        "health": _record({
            "days_recorded": INTEGER, **_fields(INTEGER_OR_NULL, "total_active_minutes total_steps"),
            **_fields(NUMBER_OR_NULL, "average_daily_steps average_daily_hr"),
        }),
        "activities": _record({
            "activity_count": INTEGER, **_fields(INTEGER_OR_NULL, "total_activity_calories highest_activity_hr"),
            **_fields(NUMBER_OR_NULL, "recorded_activity_minutes total_distance_miles duration_weighted_activity_hr"),
        }),
        "activity_types": _array(_record({
            "activity_type": TEXT_OR_NULL, "count": INTEGER, "minutes": NUMBER_OR_NULL,
        })),
        "sleep": _record({
            "nights_recorded": INTEGER, **_SLEEP_AVERAGES, "average_time_to_fall_asleep_minutes": NUMBER_OR_NULL,
        }),
    }),
    "get_weekly_market_summary": _record({
        **_fields(DATE, "week_start week_end"), "bitcoin": _nullable(_BITCOIN_WEEKLY),
        "bitcoin_supertrend": _array(_record(_SIGNAL_FIELDS)),
        "alert_summary": _record(_fields(INTEGER, (
            "total bullish bearish other weekly_supertrend daily_supertrend moving_average_crosses net_bullish"
        ))),
        "alerts": _array(_record({**_MARKET_ALERT_FIELDS, **_fields(STRING, "direction timeframe")})),
    }),
    "remember": _record({"id": STRING, "fact": STRING}),
    "recall": _rows(_record({"fact": TEXT_OR_NULL, "score": NUMBER_OR_NULL})),
    "get_recent_events": _rows(_record({**_EVENT_FIELDS, **_fields(STRING, "source occurred_at")})),
    "get_pending_outbox": _rows(_record({**_EVENT_FIELDS, **_fields(STRING, "id created_at")})),
    "get_agent_run_status": _rows(_record({
        **_fields(STRING, "job_name status started_at"), **_fields(TEXT_OR_NULL, "finished_at error_text"),
    })),
    "get_latest_alerts": _rows(_record(_ALERT_FIELDS)),
    "mark_outbox_delivered": _rows(_record({"id": STRING, "status": {"const": "delivered"}, "delivered_at": STRING})),
}
