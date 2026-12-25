"""Groundhog job registry and operator CLI. Scheduling stays with the existing launchers."""
import argparse
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@dataclass(frozen=True)
class Job:
    name: str
    trigger: str
    command: tuple[str, ...]
    schedule: tuple[time, range | tuple[int, ...] | None] | None = None

    def due(self, now: datetime) -> datetime | None:
        if self.schedule is None:
            return None
        return last_due(now, *self.schedule)


def last_due(now, scheduled_time, weekdays):
    """Phoenix wall time. A monthly job runs on the first."""
    day = now.date()
    if now.time() < scheduled_time:
        day -= timedelta(days=1)
    if weekdays is None:
        day = day.replace(day=1)
    else:
        while day.weekday() not in weekdays:
            day -= timedelta(days=1)
    return datetime.combine(day, scheduled_time, tzinfo=now.tzinfo)


JOBS = (
    Job("markets.daily", "groundhog-daily-ingestion", ("groundhog_service", "run", "daily-stocks"),
        (time(17), range(5))),
    Job("markets.weekend", "groundhog-daily-ingestion", ("groundhog_service", "run", "weekend-crypto-prices"),
        (time(17), (5, 6))),
    Job("fitness.sync", "groundhog-daily-ingestion", ("scripts.sync_garmin",), (time(17), range(7))),
    Job("fitness.progress.weekly", "groundhog-activity-progress-weekly",
        ("groundhog_service", "summarize", "activity", "--period", "weekly"), (time(18), (6,))),
    Job("fitness.progress.monthly", "groundhog-activity-progress-monthly",
        ("groundhog_service", "summarize", "activity", "--period", "monthly"), (time(18, 10), None)),
    Job("journal.review", "groundhog-weekly-review", ("groundhog_service", "summarize", "weekly"),
        (time(17), (6,))),
    Job("calendar.reminders", "groundhog-playmetrics-reminder", ("scripts.playmetrics_calendar_alert",),
        (time(16, 30), range(1, 5))),
    Job("media.process", "groundhog-media-worker.service", ("scripts.media_ingestion", "worker", "--once")),
    Job("search.index", "after progress or manual", ("scripts.index_semantic_documents",)),
    Job("notifications.deliver", "groundhog-outbox-telegram", ("scripts.openclaw_deliver_outbox",)),
)
BY_NAME = {job.name: job for job in JOBS}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list")
    commands.add_parser("status")
    history = commands.add_parser("history")
    history.add_argument("job", choices=BY_NAME, nargs="?")
    history.add_argument("--limit", type=int, default=20)
    run = commands.add_parser("run")
    run.add_argument("job", choices=BY_NAME)
    run.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.action == "list":
        for job in JOBS:
            print(job.name, job.trigger, " ".join(job.command), sep="\t")
        return
    if args.action == "run":
        # Replace this process so exit codes, cancellation and heartbeats reach the scheduler.
        job = BY_NAME[args.job]
        os.execv(sys.executable, [sys.executable, "-u", "-m", *job.command, *args.args])
    from config.settings import DB_PATH
    from scheduler.history import recent_runs, status
    if args.action == "history":
        if not 1 <= args.limit <= 1000:
            parser.error("--limit must be between 1 and 1000")
        result = recent_runs(DB_PATH, args.job, args.limit)
    else:
        result = status(DB_PATH)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
