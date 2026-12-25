"""Run the weekly and monthly fitness reports from one OpenClaw workload."""
from datetime import datetime
from pathlib import Path
import argparse
import os
import subprocess
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scheduler.history import track

PHOENIX = ZoneInfo("America/Phoenix")
ROOT = Path(__file__).resolve().parent.parent
PYTHON = sys.executable


def run(label, args, *, capture=False):
    print(f"Starting {label}", flush=True)
    result = subprocess.run(
        args,
        cwd=ROOT,
        env=os.environ.copy(),
        text=True,
        capture_output=capture,
    )
    if result.returncode:
        print(f"{label} failed with exit {result.returncode}", file=sys.stderr, flush=True)
    else:
        print(f"{label} succeeded", flush=True)
    return result


def due_reports(day):
    reports = []
    if day.weekday() == 6:
        reports.append("weekly")
    if day.day == 1:
        reports.append("monthly")
    return reports


def execute(day):
    failures = []
    ran = []

    if day.weekday() == 6:
        ran.append("weekly")
        # The review queues its own outbox event; keep its status line out of Telegram.
        review = run(
            "journal.review",
            [PYTHON, "groundhog_service.py", "summarize", "weekly", "--notify"],
            capture=True,
        )
        if review.returncode:
            failures.append("journal.review")

        activity = run(
            "fitness.progress.weekly",
            [PYTHON, "-u", "-m", "scripts.fitness_progress", "weekly"],
            capture=True,
        )
        if activity.stdout:
            print(activity.stdout, end="", flush=True)
        if activity.stderr:
            print(activity.stderr, file=sys.stderr, end="", flush=True)
        if activity.returncode:
            failures.append("fitness.progress.weekly")

    if day.day == 1:
        ran.append("monthly")
        monthly = run(
            "fitness.progress.monthly",
            [PYTHON, "-u", "-m", "scripts.fitness_progress", "monthly"],
            capture=True,
        )
        if monthly.returncode:
            failures.append("fitness.progress.monthly")

    if not ran:
        print(f"No fitness reports due on {day}; exiting successfully.", flush=True)
    elif failures:
        print("Fitness reports failed: " + ", ".join(failures), file=sys.stderr, flush=True)
        return 1, ran
    else:
        print("Fitness reports completed: " + ", ".join(ran), flush=True)
    return 0, ran


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--date",
        type=lambda value: datetime.fromisoformat(value).date(),
        help="Use a Phoenix date for schedule selection (verification only).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print due reports without running them.")
    args = parser.parse_args(argv)
    day = args.date or datetime.now(PHOENIX).date()
    reports = due_reports(day)
    if args.dry_run:
        print(f"Dry run {day}: {', '.join(reports) if reports else 'no reports due'}", flush=True)
        return 0

    with track("fitness.reports") as outcome:
        code, ran = execute(day)
        outcome.records = len(ran)
        return code


if __name__ == "__main__":
    raise SystemExit(main())
