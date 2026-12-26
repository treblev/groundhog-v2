"""Read-only weekly workout page for the Groundhog portal."""
from datetime import date, datetime, timedelta
from html import escape
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from agent.weekly_workouts import render
from config.database import connect
from config.settings import ASK_BUSINESS_TIMEZONE, DB_PATH


def portal_week(today: date) -> date:
    """Return the plan week shown today; Sundays point at the coming Monday."""
    start = today - timedelta(days=today.weekday())
    return start + timedelta(days=7) if today.weekday() == 6 else start


def load_portal_plan(*, db_path=DB_PATH, now=None):
    local_now = now or datetime.now(ZoneInfo(ASK_BUSINESS_TIMEZONE))
    week = portal_week(local_now.date())
    if not Path(db_path).exists():
        return week, None
    with connect(db_path, read_only=True) as con:
        exists = con.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_name = 'weekly_workout_plans'"
        ).fetchone()
        if not exists:
            return week, None
        row = con.execute(
            "SELECT plan FROM weekly_workout_plans WHERE week_start = ?", [week]
        ).fetchone()
    return week, json.loads(row[0]) if row else None


def render_portal_page(*, db_path=DB_PATH, now=None):
    week, plan = load_portal_plan(db_path=db_path, now=now)
    if plan:
        content = escape(render(plan))
        message = f"Week of {week.isoformat()}"
    else:
        content = escape(f"No plan saved for the week of {week.isoformat()}.")
        message = "No saved plan"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Weekly workout · Groundhog</title>
<style>
html {{ color-scheme: dark; }} body {{ margin: 0; background: #10181c; color: #e5eeeb;
  font: 16px system-ui; }} main {{ max-width: 900px; margin: auto; padding: 28px; }}
a {{ color: #adddce; }} h1 {{ margin-bottom: 6px; }} small {{ color: #aebfbe; }}
pre {{ white-space: pre-wrap; line-height: 1.55; font: inherit; margin-top: 24px; }}
</style></head><body><main><a href="/groundhog/tradingview/chart">← Groundhog portal</a>
<h1>Weekly workout</h1><small>{escape(message)}</small>
<pre>{content}</pre></main></body></html>"""
