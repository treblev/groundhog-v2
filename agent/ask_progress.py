"""Rate-limited status updates for a single Groundhog question."""

import asyncio
import sys
from collections.abc import Callable
from enum import StrEnum

ASK_STAGE_METADATA = "groundhog_ask_stage"


class AskStage(StrEnum):
    RETRIEVING = "Looking up relevant data…"
    DRAFTING = "Drafting an answer…"
    REVIEWING = "Checking the answer…"


class AskProgress:
    """Publish the current stage after a short delay, then at most once per second."""

    def __init__(self, publish: Callable[[AskStage], None], *, interval: float = 1.0):
        self._publish: Callable[[AskStage], None] | None = publish
        self._interval = interval
        self._loop = asyncio.get_running_loop()
        self._next_update = self._loop.time() + interval
        self._stage: AskStage | None = None
        self._reported: AskStage | None = None
        self._timer: asyncio.TimerHandle | None = None

    def update(self, stage: AskStage | None) -> None:
        self._stage = stage
        if self._publish is not None and self._timer is None and stage is not None and stage != self._reported:
            self._timer = self._loop.call_at(self._next_update, self._emit)

    def _emit(self) -> None:
        self._timer = None
        if self._publish is None or self._stage is None or self._stage == self._reported:
            return
        self._reported = self._stage
        self._next_update = self._loop.time() + self._interval
        try:
            self._publish(self._stage)
        except Exception:
            # A broken output stream must never interrupt the answer pipeline.
            self.close()

    def close(self) -> None:
        self._publish = None
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None


def print_ask_progress(stage: AskStage) -> None:
    print(stage, file=sys.stderr, flush=True)
