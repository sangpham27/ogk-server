"""Alembic environment (research R-03; tasks T037).

- Uses the application's engine factory, so the same pragmas apply (WAL, ``foreign_keys=ON``).
- Uses batch mode, because SQLite can only alter most constraints by rebuilding the table.
  Any revision that rebuilds a table with triggers must re-create them (data-model §6).
- Holds ``<data dir>/ogk.migrate.lock`` so two processes never migrate at the same time.
- Model modules are discovered from ``ogk.modules.*.infrastructure.models`` and
  ``ogk.platform.db.base``, so autogenerate and ``alembic check`` see every table.
"""

from __future__ import annotations

import importlib
import os
import pkgutil
from pathlib import Path

from alembic import context

import ogk.modules
from ogk.platform.db.base import Base
from ogk.platform.db.engine import create_db_engine
from ogk.platform.instance import FileLock

config = context.config


def _import_models() -> None:
    for module in pkgutil.iter_modules(ogk.modules.__path__):
        name = f"ogk.modules.{module.name}.infrastructure.models"
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name is None or not name.startswith(exc.name):
                raise  # a real import error inside an existing models module


def _database_path() -> Path:
    explicit = config.attributes.get("ogk_database_path")
    if explicit:
        return Path(explicit)
    if os.environ.get("OGK_DATABASE_PATH"):
        return Path(os.environ["OGK_DATABASE_PATH"])
    return Path(os.environ.get("OGK_DATA_DIR", "./data")) / "ogk.sqlite3"


def run_migrations_online() -> None:
    _import_models()
    db_path = _database_path()
    engine = create_db_engine(db_path)
    try:
        with (
            FileLock(db_path.parent / "ogk.migrate.lock", purpose="migration"),
            engine.connect() as conn,
        ):
            context.configure(
                connection=conn,
                target_metadata=Base.metadata,
                render_as_batch=True,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        # Also when a migration refuses: a pooled connection left to the garbage collector keeps
        # the SQLite -wal file open (on Windows, it cannot be removed meanwhile).
        engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline (SQL script) migrations are not supported; run against a database")
run_migrations_online()
