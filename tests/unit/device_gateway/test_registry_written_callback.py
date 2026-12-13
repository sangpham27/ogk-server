"""The registry's written-callback (tasks T375, T377; research R-71; FR-062, US6.8).

An outbox entry may carry an async callback that runs once, after its frame was handed to the
socket. A frame discarded by a close, an overflow or a revocation never runs it, and a frame
whose write failed never runs it either. Frames without a callback behave as before.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid

import pytest

from ogk.modules.device_gateway import registry as gateway_registry
from ogk.modules.device_gateway.registry import (
    CLOSE_SERVER_ERROR,
    OUTBOX_LIMIT,
    Connection,
    ConnectionRegistry,
)
from ogk.platform.clock import FakeClock

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-062")]

NOW = dt.datetime(2026, 12, 13, 10, 0, tzinfo=dt.UTC)


def connection() -> Connection:
    return Connection(uuid.uuid4(), NOW + dt.timedelta(minutes=15))


class Calls:
    def __init__(self) -> None:
        self.count = 0

    async def __call__(self) -> None:
        self.count += 1


async def sink(sent: list[str], text: str) -> None:
    sent.append(text)


async def write_next(conn: Connection, send: object) -> bool:
    """The writer's step (looked up at call time: it arrives with T377)."""
    written: bool = await gateway_registry.write_next(conn, send)
    return written


def test_the_callback_runs_once_after_its_frame_was_written() -> None:
    async def scenario() -> tuple[list[str], int]:
        conn, calls, sent = connection(), Calls(), []
        assert conn.post("deliver", written=calls)
        assert calls.count == 0  # posting is not writing
        assert await write_next(conn, lambda t: sink(sent, t))
        assert not await write_next(conn, lambda t: sink(sent, t))  # nothing left
        return sent, calls.count

    assert asyncio.run(scenario()) == (["deliver"], 1)


def test_a_failed_write_never_runs_the_callback() -> None:
    async def scenario() -> int:
        conn, calls = connection(), Calls()
        conn.post("deliver", written=calls)

        async def broken(_: str) -> None:
            raise OSError("socket gone")

        with pytest.raises(OSError, match="socket gone"):
            await write_next(conn, broken)
        return calls.count

    assert asyncio.run(scenario()) == 0


def test_a_frame_discarded_by_close_or_revocation_never_runs_it() -> None:
    async def scenario() -> tuple[int, int]:
        closed, by_close = connection(), Calls()
        closed.post("deliver", written=by_close)
        closed.close(1000)
        assert not await write_next(closed, lambda t: sink([], t))

        registry = ConnectionRegistry(FakeClock(NOW))
        revoked, by_revoke = connection(), Calls()
        registry.register(revoked)
        revoked.post("deliver", written=by_revoke)
        registry._terminate(revoked.device_id)
        assert not await write_next(revoked, lambda t: sink([], t))
        return by_close.count, by_revoke.count

    assert asyncio.run(scenario()) == (0, 0)


def test_an_overflowing_frame_is_refused_and_never_runs_it() -> None:
    async def scenario() -> tuple[int, int | None]:
        conn, calls = connection(), Calls()
        for _ in range(OUTBOX_LIMIT):
            assert conn.post("frame")
        assert not conn.post("deliver", written=calls)
        while await write_next(conn, lambda t: sink([], t)):
            pass
        return calls.count, conn.close_code

    assert asyncio.run(scenario()) == (0, CLOSE_SERVER_ERROR)


def test_frames_without_a_callback_behave_as_before() -> None:
    conn = connection()
    assert conn.post("one")
    assert conn.post("two")
    assert conn.queued == 2
    assert (conn.take(), conn.take(), conn.take()) == ("one", "two", None)
    assert not conn.has_mail.is_set()
