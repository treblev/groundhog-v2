"""Scheduled activity summary followed by indexing, with period-specific delivery."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scheduler.jobs import BY_NAME


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("period", choices=("weekly", "monthly"))
    period = parser.parse_args(argv).period
    weekly = period == "weekly"
    python = [sys.executable, "-u", "-m"]
    summary = BY_NAME[f"fitness.progress.{period}"]
    command = [*python, *summary.command]
    if weekly:
        command.append("--notify")
    result = subprocess.run(command)
    if result.returncode:
        return result.returncode
    index = subprocess.run(
        [*python, *BY_NAME["search.index"].command, "--domain", "activity_progress"],
        stdout=subprocess.DEVNULL if weekly else None,
    )
    # A delivered weekly summary must not be redelivered after an indexing failure.
    # The indexer records its own result. Monthly indexing remains mandatory.
    return 0 if weekly else index.returncode


if __name__ == "__main__":
    raise SystemExit(main())
