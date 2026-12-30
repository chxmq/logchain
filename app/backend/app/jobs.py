"""Run analyses in the background with a hard bound on work in flight.

An analysis takes minutes.  Holding an HTTP request open for it loses the
result whenever the connection drops and gives the server no way to refuse
work it cannot do.  Here an upload returns immediately with an id; at most
``max_concurrent`` analyses run, at most ``max_queued`` wait, and anything
beyond that is refused up front with a retry hint.

A job's task starts at once and waits for a worker slot inside itself
(``slot``), so it can report that it is alive while it is still queued.

Jobs live in this process.  A restart abandons them; the database row stops
receiving heartbeats and is reported as interrupted (see
``AnalysisService``).  Running several workers is safe — status and
cancellation go through the database — but each worker has its own queue.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Callable, Coroutine

from app.errors import QueueFull
from app.metrics import Metrics

logger = logging.getLogger(__name__)


class JobManager:
    def __init__(self, *, max_concurrent: int, max_queued: int, metrics: Metrics) -> None:
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._capacity = max_concurrent + max_queued
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._running: set[str] = set()
        self._metrics = metrics
        self._closing = False

    @property
    def running(self) -> int:
        return len(self._running)

    @property
    def queued(self) -> int:
        return len(self._tasks) - len(self._running)

    def has_capacity(self) -> bool:
        return not self._closing and len(self._tasks) < self._capacity

    def submit(self, job_id: str, work: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """Start ``work`` now.  It counts against the queue at once and must
        hold ``slot(job_id)`` while it does the expensive part."""
        if not self.has_capacity():
            raise QueueFull()
        task = asyncio.create_task(work(), name=f"analysis-{job_id}")
        self._tasks[job_id] = task
        task.add_done_callback(lambda t, job_id=job_id: self._done(job_id, t))
        self._gauges()

    @asynccontextmanager
    async def slot(self, job_id: str) -> AsyncIterator[None]:
        """Wait for one of the ``max_concurrent`` worker slots and hold it."""
        async with self._semaphore:
            self._running.add(job_id)
            self._gauges()
            try:
                yield
            finally:
                self._running.discard(job_id)

    def _done(self, job_id: str, task: asyncio.Task[None]) -> None:
        self._tasks.pop(job_id, None)
        self._gauges()
        if not task.cancelled() and task.exception() is not None:
            # The job body records its own outcome; reaching here means that
            # bookkeeping itself failed.
            logger.error("analysis job %s crashed", job_id, exc_info=task.exception())

    def _gauges(self) -> None:
        self._metrics.set_gauge("logchain_jobs_running", self.running)
        self._metrics.set_gauge("logchain_jobs_queued", self.queued)

    def cancel(self, job_id: str) -> bool:
        """Cancel a job owned by this process.  False if it is not ours."""
        task = self._tasks.get(job_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    async def shutdown(self) -> None:
        self._closing = True
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
