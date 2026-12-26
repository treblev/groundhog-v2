"""Read today's saved workout for inclusion in the 05:30 morning brief.

Print nothing on rest days unless a fixed benchmark is saved for that date.
Never generate a plan or queue a Telegram message.
"""
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.weekly_workouts import load, monday, render_morning_message
from config.settings import ASK_BUSINESS_TIMEZONE, DB_PATH


def morning_workout(on=None, *, db_path=DB_PATH):
    on = on or datetime.now(ZoneInfo(ASK_BUSINESS_TIMEZONE)).date()
    on = date.fromisoformat(on) if isinstance(on, str) else on
    week = monday(on)
    try:
        plan = load(week, db_path)
    except ValueError:
        plan = None
    if plan is not None:
        message = render_morning_message(plan, on)
        if message:
            return message
    if on.weekday() in (2, 6):
        return None
    if on.weekday() in (1, 3, 5):
        return 'Wall squats · 4 × 2 min, 2 min rest · 14 min total.'
    if plan is None:
        return f'No workout plan is saved for the week of {week}.'
    return 'No workout is saved for today.'


def main():
    message = morning_workout()
    if message:
        print(message)


if __name__ == '__main__':
    main()
