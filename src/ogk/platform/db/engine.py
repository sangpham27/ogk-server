"""SQLite engine with mandatory pragmas (Constitution V; research R-01, R-03).

The driver runs in autocommit mode and SQLAlchemy's ``begin`` event emits the transaction start
itself, so write units of work can use ``BEGIN IMMEDIATE`` (take the write lock up front) while
reads use a plain deferred ``BEGIN``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event

WRITE_FLAG = "ogk_write_transaction"
DEFAULT_BUSY_TIMEOUT_MS = 5000


class ForeignKeysDisabled(RuntimeError):
    """Startup self-check failed: SQLite foreign-key enforcement is off."""


def create_db_engine(path: Path, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite+pysqlite:///{path}",
        connect_args={"check_same_thread": False, "timeout": busy_timeout_ms / 1000},
        pool_pre_ping=False,
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: sqlite3.Connection, _record: Any) -> None:
        dbapi_conn.isolation_level = None  # let SQLAlchemy's "begin" event control BEGIN
        cur = dbapi_conn.cursor()
        for pragma in (
            "journal_mode=WAL",
            "foreign_keys=ON",
            "synchronous=FULL",
            f"busy_timeout={int(busy_timeout_ms)}",
            "temp_store=MEMORY",
            # Freed space is overwritten with zeros, so an erased or deleted value leaves no
            # copy in the file (US8, SC-035: a deleted child's profile).
            "secure_delete=ON",
        ):
            cur.execute(f"PRAGMA {pragma}")
        cur.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn: Any) -> None:
        immediate = conn.info.get(WRITE_FLAG, False)
        conn.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")

    return engine


def checkpoint_wal(engine: Engine) -> bool:
    """``PRAGMA wal_checkpoint(TRUNCATE)``: copy the WAL into the database and empty it, so no
    earlier page version stays on disk (US8, SC-035). False when a reader kept it from
    finishing; the next checkpoint then completes it. Never raises for a busy database."""
    with engine.connect() as conn:
        busy = conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)").first()
    return busy is not None and busy[0] == 0


def verify_foreign_keys_enabled(engine: Engine) -> None:
    with engine.connect() as conn:
        if conn.exec_driver_sql("PRAGMA foreign_keys").scalar() != 1:
            raise ForeignKeysDisabled("SQLite foreign key enforcement is not enabled")
