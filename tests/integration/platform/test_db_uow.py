"""Engine pragmas and Unit of Work (T021; research R-01, R-03, R-06; NFR-010, FR-054)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from sqlalchemy import text

from ogk.platform.db.engine import create_db_engine, verify_foreign_keys_enabled
from ogk.platform.db.uow import DatabaseBusy, UnitOfWorkFactory

pytestmark = [pytest.mark.integration, pytest.mark.req("NFR-010", "FR-054")]


@pytest.fixture
def factory(tmp_path: Path) -> UnitOfWorkFactory:
    engine = create_db_engine(tmp_path / "t.sqlite3", busy_timeout_ms=200)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE parent (id INTEGER PRIMARY KEY)"))
        conn.execute(
            text(
                "CREATE TABLE child (id INTEGER PRIMARY KEY, "
                "parent_id INTEGER NOT NULL REFERENCES parent(id))"
            )
        )
        conn.execute(text("CREATE TABLE t (v TEXT)"))
    return UnitOfWorkFactory(engine, retry_delays=(0.01, 0.02))


def test_pragmas_are_applied(factory: UnitOfWorkFactory) -> None:
    with factory.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert conn.exec_driver_sql("PRAGMA synchronous").scalar() == 2  # FULL
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 200
    verify_foreign_keys_enabled(factory.engine)


def test_foreign_keys_are_enforced(factory: UnitOfWorkFactory) -> None:
    def insert_orphan() -> None:
        with factory.write() as uow:
            uow.session.execute(text("INSERT INTO child (id, parent_id) VALUES (1, 999)"))

    with pytest.raises(Exception, match="FOREIGN KEY"):
        insert_orphan()


def test_commit_and_rollback(factory: UnitOfWorkFactory) -> None:
    with factory.write() as uow:
        uow.session.execute(text("INSERT INTO t VALUES ('kept')"))

    def fail_transaction() -> None:
        with factory.write() as uow:
            uow.session.execute(text("INSERT INTO t VALUES ('rolled back')"))
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        fail_transaction()
    with factory.read() as uow:
        assert uow.session.execute(text("SELECT v FROM t")).scalars().all() == ["kept"]


def test_on_commit_runs_only_after_commit(factory: UnitOfWorkFactory) -> None:
    events: list[str] = []
    with factory.write() as uow:
        uow.session.execute(text("INSERT INTO t VALUES ('a')"))
        uow.on_commit(lambda: events.append("after"))
        assert events == []
    assert events == ["after"]

    def fail_transaction() -> None:
        with factory.write() as uow:
            uow.on_commit(lambda: events.append("never"))
            raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        fail_transaction()
    assert events == ["after"]


def test_failing_on_commit_callback_does_not_undo_the_commit(factory: UnitOfWorkFactory) -> None:
    def explode() -> None:
        raise ValueError("callback failure")

    with factory.write() as uow:
        uow.session.execute(text("INSERT INTO t VALUES ('durable')"))
        uow.on_commit(explode)
    with factory.read() as uow:
        assert "durable" in uow.session.execute(text("SELECT v FROM t")).scalars().all()


def test_write_transactions_take_the_lock_immediately(factory: UnitOfWorkFactory) -> None:
    holding = threading.Event()
    release = threading.Event()

    def holder() -> None:
        with factory.write() as uow:
            uow.session.execute(text("SELECT 1"))  # BEGIN IMMEDIATE already holds the write lock
            holding.set()
            release.wait(5)

    thread = threading.Thread(target=holder)
    thread.start()
    holding.wait(5)
    try:
        with pytest.raises(DatabaseBusy):
            factory.run(lambda uow: uow.session.execute(text("INSERT INTO t VALUES ('blocked')")))
        # Readers are never blocked by the writer under WAL.
        with factory.read() as uow:
            uow.session.execute(text("SELECT count(*) FROM t")).scalar()
    finally:
        release.set()
        thread.join()


def test_run_retries_then_succeeds(factory: UnitOfWorkFactory) -> None:
    result = factory.run(
        lambda uow: uow.session.execute(text("INSERT INTO t VALUES ('ok')")) and "done"
    )
    assert result == "done"
