"""Stopping the job runner waits for runs in progress (research R-07; CI seed 2787303959).

``JobRunner.stop`` cancelled each job's asyncio task, which abandoned a run in progress in its
worker thread: the run went on after the application had shut down (and after the engine was
disposed), and in the test suite it logged into a later test's captured output. A stop must
cancel the waits between runs, ask each run to stop at its next safe point (``CancelToken``),
and return only when no run is left in a thread.
"""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ogk.bootstrap import build_container
from ogk.main import create_app
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.jobs import CancelToken, JobRunner
from tests.unit.platform.test_ratelimit_jobs import START, _factory

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-004")]

RUN_SEC = 0.3


class SlowJob:
    """A run that takes ``RUN_SEC`` and ignores cancellation, like one long chunk."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.finished = threading.Event()

    def __call__(self, token: CancelToken) -> None:
        del token
        self.started.set()
        time.sleep(RUN_SEC)
        self.finished.set()


def test_stop_returns_only_after_the_run_in_progress(tmp_path: Path) -> None:
    job = SlowJob()
    runner = JobRunner(_factory(tmp_path), FakeClock(START), owner="a")
    runner.register("slow", 60, job)

    async def scenario() -> None:
        runner.start()
        while not job.started.is_set():
            await asyncio.sleep(0.01)
        await runner.stop()

    asyncio.run(scenario())
    assert job.finished.is_set()
    assert not runner.running


def test_stop_asks_a_run_to_stop_at_its_next_safe_point(tmp_path: Path) -> None:
    chunks: list[int] = []
    started = threading.Event()

    def chunked(token: CancelToken) -> None:
        for i in range(200):
            if token.cancelled:
                return
            chunks.append(i)
            started.set()
            time.sleep(0.01)

    runner = JobRunner(_factory(tmp_path), FakeClock(START), owner="a")
    runner.register("chunked", 60, chunked)

    async def scenario() -> None:
        runner.start()
        while not started.is_set():
            await asyncio.sleep(0.01)
        await runner.stop()

    asyncio.run(scenario())
    assert 0 < len(chunks) < 200  # stopped early, at a safe point, and stop waited for it


def test_an_application_shutdown_leaves_no_job_running(
    settings: Settings, migrated_db: Path
) -> None:
    """The lifespan's shutdown (start_jobs=True, as in production) waits for the jobs' runs."""
    container = build_container(settings)
    job = SlowJob()
    container.jobs.register("slow_probe", 60, job)
    with TestClient(create_app(settings, container), base_url="https://testserver") as c:
        assert c.get("/api/v1/health/live").status_code == 200
        assert job.started.wait(5)
    assert job.finished.is_set()
    assert not container.jobs.running
