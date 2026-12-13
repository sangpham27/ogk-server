"""Rate limiter and job runner (T026; research R-07, R-09; FR-004)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from ogk.platform.clock import FakeClock
from ogk.platform.db.base import Base
from ogk.platform.db.engine import create_db_engine
from ogk.platform.db.uow import UnitOfWorkFactory
from ogk.platform.jobs import CancelToken, JobRunner
from ogk.platform.ratelimit import SlidingWindowRateLimiter

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-004")]

START = dt.datetime(2026, 11, 29, 8, 0, tzinfo=dt.UTC)


@pytest.mark.req("FR-118")  # reused by US6 (T369)
def test_sliding_window_allows_limit_then_refuses_with_retry_after() -> None:
    clock = FakeClock(START)
    limiter = SlidingWindowRateLimiter(clock, limit=3, window_seconds=60)
    assert all(limiter.hit("198.51.100.1").allowed for _ in range(3))
    decision = limiter.hit("198.51.100.1")
    assert not decision.allowed
    assert 0 < decision.retry_after_seconds <= 60
    assert limiter.hit("198.51.100.2").allowed  # keys are independent


@pytest.mark.req("FR-118")  # reused by US6 (T369)
def test_window_slides() -> None:
    clock = FakeClock(START)
    limiter = SlidingWindowRateLimiter(clock, limit=2, window_seconds=60)
    limiter.hit("k")
    clock.advance(seconds=30)
    limiter.hit("k")
    assert not limiter.hit("k").allowed
    clock.advance(seconds=31)  # first hit left the window
    assert limiter.hit("k").allowed


def test_none_key_is_limited_as_its_own_bucket() -> None:
    limiter = SlidingWindowRateLimiter(FakeClock(START), limit=1, window_seconds=60)
    assert limiter.hit(None).allowed
    assert not limiter.hit(None).allowed


def _factory(tmp_path: Path) -> UnitOfWorkFactory:
    engine = create_db_engine(tmp_path / "jobs.sqlite3")
    Base.metadata.create_all(engine, tables=[Base.metadata.tables["job_leases"]])
    return UnitOfWorkFactory(engine)


def test_overlapping_run_is_a_noop(tmp_path: Path) -> None:
    clock = FakeClock(START)
    factory = _factory(tmp_path)
    calls: list[str] = []
    a = JobRunner(factory, clock, owner="a")
    b = JobRunner(factory, clock, owner="b")
    a.register("retention_activity", 3600, lambda cancel: calls.append("a"), lease_seconds=600)
    b.register("retention_activity", 3600, lambda cancel: calls.append("b"), lease_seconds=600)
    assert a.try_acquire("retention_activity")  # a holds the lease (simulating a running job)
    assert b.run_once("retention_activity") is False
    assert calls == []
    a.release("retention_activity")
    assert b.run_once("retention_activity") is True
    assert calls == ["b"]


def test_expired_lease_can_be_taken_over(tmp_path: Path) -> None:
    clock = FakeClock(START)
    factory = _factory(tmp_path)
    a = JobRunner(factory, clock, owner="a")
    b = JobRunner(factory, clock, owner="b")
    for r in (a, b):
        r.register("cleanup_auth", 3600, lambda cancel: None, lease_seconds=60)
    assert a.try_acquire("cleanup_auth")  # a crashed while holding it
    assert not b.try_acquire("cleanup_auth")
    clock.advance(seconds=61)
    assert b.try_acquire("cleanup_auth")


def test_cancellation_is_observed_at_safe_points(tmp_path: Path) -> None:
    factory = _factory(tmp_path)
    runner = JobRunner(factory, FakeClock(START), owner="a")
    chunks: list[int] = []

    def job(cancel: CancelToken) -> None:
        for i in range(10):
            if cancel.cancelled:
                return
            chunks.append(i)
            if i == 2:
                cancel.cancel()

    runner.register("chunked", 60, job)
    assert runner.run_once("chunked") is True
    assert chunks == [0, 1, 2]


def test_unknown_job_name_is_rejected(tmp_path: Path) -> None:
    runner = JobRunner(_factory(tmp_path), FakeClock(START), owner="a")
    with pytest.raises(KeyError):
        runner.run_once("nope")
