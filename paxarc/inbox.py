"""Process-local handoff from synchronous response hooks to explicit review."""

from collections import deque
from dataclasses import replace
from threading import Lock

from .engine import Event
from .findings import Finding
from .pipeline import Pipeline
from .signals import SignalSchema


class ReviewInbox:
    """Bounded FIFO. Full queues discard new events, never waiting on a model."""

    def __init__(self, max_pending: int = 256, *, flagged_only: bool = True):
        if type(max_pending) is not int or not 1 <= max_pending <= 10000:
            raise ValueError("Expected a capacity between 1 and 10000")
        if type(flagged_only) is not bool:
            raise ValueError("Expected a boolean for flagged_only")
        self._queue = deque(maxlen=max_pending)
        self._flagged_only = flagged_only
        self._dropped = 0
        self._lock = Lock()

    @property
    def pending(self) -> int:
        with self._lock:
            return len(self._queue)

    @property
    def dropped(self) -> int:
        with self._lock:
            return self._dropped

    def submit(self, event: Event, values=None, schema=None, window: int = 60) -> bool:
        if event.reason == "reset" or (self._flagged_only and event.reason == "normal"):
            return False
        if type(window) is not int or not 1 <= window <= 3600:
            raise ValueError("Expected a valid policy window")
        schema = SignalSchema() if schema is None else schema
        checked = schema.validate({} if values is None else values)
        approved = schema.project(checked, "local") | schema.project(checked, "remote")
        reduced = replace(
            event,
            actor="",
            route="*" if event.route == "*" else "sensitive",
            signals={},
        )
        with self._lock:
            if len(self._queue) == self._queue.maxlen:
                self._dropped += 1
                return False
            self._queue.append((reduced, approved, schema, window))
            return True

    async def drain(
        self, pipeline: Pipeline, *, limit: int = 32
    ) -> tuple[tuple[Finding, ...], ...]:
        """Take at most limit entries once. Call from a separate application task."""
        if type(limit) is not int or not 1 <= limit <= 10000:
            raise ValueError("Expected a drain limit between 1 and 10000")
        if not isinstance(pipeline, Pipeline):
            raise TypeError("Expected a Pipeline")
        results = []
        for _ in range(min(self.pending, limit)):
            with self._lock:
                if not self._queue:
                    break
                event, values, schema, window = self._queue.popleft()
            results.append(
                await pipeline.run(event, values=values, schema=schema, window=window)
            )
        return tuple(results)
