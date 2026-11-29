"""Unit of Work: one SQLite transaction per use case (research R-03, R-06; ADR-0005).

- ``write()`` opens ``BEGIN IMMEDIATE`` so the write lock is taken up front and a deferred read
  never fails when it is upgraded to a write.
- ``read()`` opens a deferred transaction; under WAL, readers never block the writer.
- ``on_commit`` callbacks run only after a successful commit (for example a WebSocket push). A
  failing callback is logged and never undoes the commit.
- ``run()`` retries a whole unit of work on ``SQLITE_BUSY`` with bounded delays, then raises
  ``DatabaseBusy``, which the API maps to 503 with ``Retry-After``.
"""

from __future__ import annotations

import logging
import random
import sqlite3
import time
from collections.abc import Callable, Sequence
from types import TracebackType
from typing import Protocol, TypeVar

import anyio
import anyio.from_thread
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ogk.platform.db.engine import WRITE_FLAG

T = TypeVar("T")
log = logging.getLogger("ogk.db")

DEFAULT_RETRY_DELAYS = (0.05, 0.15, 0.4)  # seconds; jitter of +/-20 % is applied
JITTER = 0.2


class DatabaseBusy(Exception):
    """The database stayed locked after bounded retries (maps to HTTP 503 DATABASE_BUSY)."""

    code = "DATABASE_BUSY"


class CommitDispatcher(Protocol):
    def dispatch(self, callbacks: Sequence[Callable[[], None]]) -> None: ...


class EventLoopDispatcher:
    """Runs callbacks on the event loop when committing from an anyio worker thread.

    REST handlers and WebSocket use cases commit in the thread pool, while the WebSocket registry
    belongs to the event loop (research R-06). Outside a worker thread (CLI, tests, jobs started
    synchronously) callbacks run inline. Callbacks must not block.
    """

    def dispatch(self, callbacks: Sequence[Callable[[], None]]) -> None:
        try:
            anyio.from_thread.run_sync(self._run, callbacks)
        except anyio.NoEventLoopError:
            self._run(callbacks)

    @staticmethod
    def _run(callbacks: Sequence[Callable[[], None]]) -> None:
        for callback in callbacks:
            try:
                callback()
            except Exception:  # a post-commit side effect must never affect the committed result
                log.exception("on_commit callback failed", extra={"event": "on_commit_failed"})


def _is_busy(exc: BaseException) -> bool:
    orig = getattr(exc, "orig", exc)
    return isinstance(orig, sqlite3.OperationalError) and (
        "locked" in str(orig).lower() or "busy" in str(orig).lower()
    )


class UnitOfWork:
    def __init__(self, engine: Engine, *, write: bool, dispatcher: CommitDispatcher) -> None:
        self._engine = engine
        self._write = write
        self._dispatcher = dispatcher
        self._callbacks: list[Callable[[], None]] = []
        self._connection: Connection | None = None
        self._session: Session | None = None

    @property
    def session(self) -> Session:
        if self._session is None:
            raise RuntimeError("unit of work is not active")
        return self._session

    @property
    def is_write(self) -> bool:
        return self._write

    def on_commit(self, callback: Callable[[], None]) -> None:
        self._callbacks.append(callback)

    def __enter__(self) -> UnitOfWork:
        conn = self._engine.connect()
        conn.info[WRITE_FLAG] = self._write
        try:
            conn.begin()
        except BaseException:
            conn.info.pop(WRITE_FLAG, None)
            conn.close()
            raise
        self._connection = conn
        self._session = Session(bind=conn, expire_on_commit=False, autoflush=True)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._connection is None or self._session is None:
            raise RuntimeError("unit of work is not active")
        committed = False
        try:
            if exc_type is None:
                self._session.flush()
                self._connection.commit()
                committed = True
            else:
                self._connection.rollback()
        except BaseException:
            self._connection.rollback()
            raise
        finally:
            self._session.close()
            self._connection.info.pop(WRITE_FLAG, None)
            self._connection.close()
            self._session = None
            self._connection = None
        if committed and self._callbacks:
            self._dispatcher.dispatch(list(self._callbacks))


class UnitOfWorkFactory:
    def __init__(
        self,
        engine: Engine,
        *,
        dispatcher: CommitDispatcher | None = None,
        retry_delays: Sequence[float] = DEFAULT_RETRY_DELAYS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.engine = engine
        self.dispatcher: CommitDispatcher = dispatcher or EventLoopDispatcher()
        self._delays = tuple(retry_delays)
        self._sleep = sleep

    def write(self) -> UnitOfWork:
        return UnitOfWork(self.engine, write=True, dispatcher=self.dispatcher)

    def read(self) -> UnitOfWork:
        return UnitOfWork(self.engine, write=False, dispatcher=self.dispatcher)

    def run(self, fn: Callable[[UnitOfWork], T], *, write: bool = True) -> T:
        """Run ``fn`` in its own unit of work, retrying the whole unit on ``SQLITE_BUSY``."""
        attempts = len(self._delays) + 1
        for attempt in range(attempts):
            try:
                with self.write() if write else self.read() as uow:
                    return fn(uow)
            except OperationalError as exc:
                if not _is_busy(exc):
                    raise
                if attempt == attempts - 1:
                    raise DatabaseBusy() from None
                delay = self._delays[attempt]
                self._sleep(delay * random.uniform(1 - JITTER, 1 + JITTER))  # noqa: S311 - jitter only
        raise DatabaseBusy()  # pragma: no cover - loop always returns or raises
