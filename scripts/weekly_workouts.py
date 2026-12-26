"""Generate or show the saved Monday/Friday Fitness plan."""
import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.weekly_workouts import generate, load, monday, record_generation_failure, render
from config.settings import ASK_BUSINESS_TIMEZONE, TRAINING_PRINCIPLES_FOLDER


def resolve_week(*, today, week=None, current_week=False, next_week=False):
    if next_week:
        return monday(today) + timedelta(days=7)
    if current_week:
        return monday(today)
    return monday(week) if week is not None else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('generate', 'show'))
    week_group = parser.add_mutually_exclusive_group()
    week_group.add_argument('--week', type=date.fromisoformat, help='Any date in the Monday–Sunday week')
    week_group.add_argument('--current-week', action='store_true', help='Use the current Monday–Sunday week')
    week_group.add_argument('--next-week', action='store_true', help='Use the next Monday–Sunday week')
    parser.add_argument('--principles-folder', type=Path, default=TRAINING_PRINCIPLES_FOLDER)
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--no-index-sync', action='store_true', help='Use only current, already indexed Fitness sections')
    parser.add_argument('--model', help='OpenClaw provider/model for workout writing')
    parser.add_argument('--preview', action='store_true', help='Generate and validate without saving')
    parser.add_argument('--replace', action='store_true', help='Replace the saved week explicitly')
    args = parser.parse_args(argv)
    today = datetime.now(ZoneInfo(ASK_BUSINESS_TIMEZONE)).date()
    week = resolve_week(today=today, week=args.week, current_week=args.current_week,
                        next_week=args.next_week)
    if week is None and args.action == 'show':
        week = monday(today)
    if week is None:
        parser.error('generate requires --week, --current-week or --next-week')
    try:
        if args.action == 'generate':
            try:
                if not args.model:
                    raise ValueError('generate requires --model')
                plan = generate(
                    week, folder=args.principles_folder, sync=not args.no_index_sync,
                    model_name=args.model,
                    save=not args.preview, replace=args.replace,
                )
            except Exception as exc:
                if not args.preview:
                    try:
                        record_generation_failure(week)
                    except Exception:
                        pass
                parser.error(str(exc))
        else:
            plan = load(week)
    except (ValueError, FileNotFoundError) as exc:
        parser.error(str(exc))
    print(json.dumps(plan, indent=2) if args.json else render(plan))


if __name__ == '__main__':
    main()
