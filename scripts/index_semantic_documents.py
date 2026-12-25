"""Build or refresh Groundhog's local semantic document index."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scheduler.history import track

import argparse
import json

from agent.memory import sync_memory_embeddings
from agent.artifact_embeddings import sync_artifact_embeddings
from agent.semantic_search import (
    DOMAIN_ACTIVITY_PROGRESS,
    DOMAIN_STOCK_ALERT,
    DOMAIN_STOCK_NOTE,
    DOMAIN_WORKOUT,
    DOMAIN_SUMMARY,
    sync_activity_progress_embeddings,
    sync_stock_alert_embeddings,
    sync_stock_note_embeddings,
    sync_workout_embeddings,
)

DOMAIN_MEMORY = "memory"
DOMAIN_ALL = "all"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--domain",
        choices=[DOMAIN_WORKOUT, DOMAIN_STOCK_ALERT, DOMAIN_STOCK_NOTE, DOMAIN_ACTIVITY_PROGRESS, DOMAIN_SUMMARY, DOMAIN_MEMORY, DOMAIN_ALL],
        default=DOMAIN_WORKOUT,
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and validate embeddings without writing semantic chunks.",
    )
    args = parser.parse_args()

    with track("search.index", dry_run=args.dry_run) as outcome:
        results = _index(args)
        outcome.records = sum(item.get("embedded", item.get("writes", 0)) for item in results.values())
    output = results[args.domain] if args.domain != DOMAIN_ALL else results
    print(json.dumps(output, sort_keys=True))
    return 0


def _index(args):
    results = {}
    if args.domain in {DOMAIN_WORKOUT, DOMAIN_ALL}:
        results[DOMAIN_WORKOUT] = sync_workout_embeddings(dry_run=args.dry_run)
    if args.domain in {DOMAIN_STOCK_ALERT, DOMAIN_ALL}:
        results[DOMAIN_STOCK_ALERT] = sync_stock_alert_embeddings(dry_run=args.dry_run)
    if args.domain in {DOMAIN_STOCK_NOTE, DOMAIN_ALL}:
        results[DOMAIN_STOCK_NOTE] = sync_stock_note_embeddings(dry_run=args.dry_run)
    if args.domain in {DOMAIN_ACTIVITY_PROGRESS, DOMAIN_ALL}:
        results[DOMAIN_ACTIVITY_PROGRESS] = sync_activity_progress_embeddings(dry_run=args.dry_run)
    if args.domain in {DOMAIN_MEMORY, DOMAIN_ALL}:
        results[DOMAIN_MEMORY] = sync_memory_embeddings(dry_run=args.dry_run)
    if args.domain in {DOMAIN_SUMMARY, DOMAIN_ALL}:
        results[DOMAIN_SUMMARY] = sync_artifact_embeddings(dry_run=args.dry_run)
    return results


if __name__ == "__main__":
    raise SystemExit(main())
