"""In-process periodic jobs made duplicate-safe by ``job_leases`` (research R-07).

Each run first takes the job's lease row with a conditional UPDATE. A second process, or an
overlapping run, finds the lease held and does nothing. Jobs run in the thread pool, so they never
block the event loop, and they check a ``CancelToken`` between chunks so shutdown stops them at a
safe point.

``stop`` cancels the waits between runs but never a run itself: a run in progress is shielded
from the task's cancellation and awaited, so ``stop`` returns only when no run is left in a
thread. (Cancelling the task used to abandon the thread, and the run went on after shutdown and
after the engine was disposed.)
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

import anyio
from sqlalchemy import insert, update
from sqlalchemy.exc import IntegrityError

from ogk.platform.clock import Clock
from ogk.platform.db.base import JobLease
from ogk.platform.db.uow import UnitOfWorkFactory

log = logging.getLogger("ogk.jobs")
DEFAULT_LEASE_SECONDS = 15 * 60


class CancelToken:
    def __init__(self) -> None:
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        self._cancelled = True


JobFn = Callable[[CancelToken], None]


@dataclass
class _Job:
    name: str
    interval_seconds: float
    fn: JobFn
    lease_seconds: float
    token: CancelToken = field(default_factory=CancelToken)


class JobRunner:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock, owner: str) -> None:
        self._uow = uow_factory
        self._clock = clock
        self._owner = owner
        self._jobs: dict[str, _Job] = {}
        self._tasks: list[asyncio.Task[None]] = []
        self._runs: set[asyncio.Future[bool]] = set()
        self._stopping = False

    @property
    def names(self) -> list[str]:
        return sorted(self._jobs)

    @property
    def running(self) -> bool:
        """True between ``start`` and ``stop``."""
        return bool(self._tasks)

    def register(
        self,
        name: str,
        interval_seconds: float,
        fn: JobFn,
        *,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
    ) -> None:
        if name in self._jobs:
            raise ValueError(f"job {name!r} is already registered")
        self._jobs[name] = _Job(name, interval_seconds, fn, lease_seconds)

    def try_acquire(self, name: str) -> bool:
        job = self._jobs[name]
        now = self._clock.now()
        until = now + dt.timedelta(seconds=job.lease_seconds)
        with self._uow.write() as uow:
            result = uow.session.execute(
                update(JobLease)
                .where(JobLease.name == name, JobLease.lease_until <= now)
                .values(owner=self._owner, lease_until=until)
            )
            if result.rowcount == 1:  # type: ignore[attr-defined]
                return True
            if uow.session.get(JobLease, name) is not None:
                return False
            try:
                with uow.session.begin_nested():
                    uow.session.execute(
                        insert(JobLease).values(name=name, owner=self._owner, lease_until=until)
                    )
            except IntegrityError:
                return False
            return True

    def release(self, name: str) -> None:
        with self._uow.write() as uow:
            uow.session.execute(
                update(JobLease)
                .where(JobLease.name == name, JobLease.owner == self._owner)
                .values(lease_until=self._clock.now())
            )

    def run_once(self, name: str) -> bool:
        """Run ``name`` now if its lease is free. Returns False when another run holds it."""
        job = self._jobs[name]
        if not self.try_acquire(name):
            return False
        job.token = CancelToken()
        try:
            job.fn(job.token)
        finally:
            self.release(name)
        return True

    async def _loop(self, job: _Job) -> None:
        while not self._stopping:
            run = asyncio.ensure_future(anyio.to_thread.run_sync(self.run_once, job.name))
            self._runs.add(run)
            run.add_done_callback(self._runs.discard)
            try:
                # Shielded: cancelling this loop must not abandon the run in its thread.
                await asyncio.shield(run)
            except asyncio.CancelledError:
                raise
            except Exception:  # a failing job must not stop the scheduler
                log.exception("job failed", extra={"job": job.name})
            await asyncio.sleep(job.interval_seconds)

    def start(self) -> None:
        self._stopping = False
        loop = asyncio.get_running_loop()
        self._tasks = [loop.create_task(self._loop(j)) for j in self._jobs.values()]

    async def stop(self) -> None:
        self._stopping = True
        for job in self._jobs.values():
            job.token.cancel()
        for task in self._tasks:
            task.cancel()
        # return_exceptions: a cancelled or already-failed loop must not abort shutdown
        # (job failures are logged where they happen).
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        # Runs in progress were shielded from that cancellation: wait for them (their tokens are
        # cancelled, so they stop at their next safe point).
        for run in list(self._runs):
            try:
                await run
            except Exception:  # logged like a failure during normal running
                log.exception("job failed", extra={"job": "shutdown"})
