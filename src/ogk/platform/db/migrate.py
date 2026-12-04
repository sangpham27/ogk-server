"""Locating and applying Alembic migrations from application code (Constitution V).

Self-hosted deployments migrate in the container entrypoint. A managed platform with no
pre-start step migrates during application startup instead (staging only, research R-38).

Health-only staging is pinned to one approved revision (T257). It initializes an **empty**
database to that revision, accepts a database that already matches it in revision and structure,
and refuses every other state. It never upgrades past the pin, downgrades, stamps, repairs, or
deletes.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Literal

from alembic import command
from alembic.config import Config
from alembic.script.revision import RevisionError
from alembic.util.exc import CommandError
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

import ogk
from ogk.platform.config import Settings
from ogk.platform.db import schema_pin

PACKAGE_MIGRATIONS = Path(ogk.__file__).resolve().parents[2] / "migrations"

# Raising this is a reviewed change that needs a new approval, together with the pinned structure
# in `schema_pin`. An existing staging database then becomes unacceptable: use a new data
# directory (staging storage is disposable, STG-3).
STAGING_APPROVED_REVISION = "0001"
_VERSION_TABLE = ("table", "alembic_version")
# A stored revision is repeated in a refusal only if it looks like a revision id.
_SAFE_REVISION = re.compile(r"[0-9a-z_]{1,32}")


class MigrationsNotFound(RuntimeError):
    """The migration scripts are not part of this installation."""


def candidate_directories() -> list[Path]:
    """Beside the source tree (editable install), then the application directory."""
    return [PACKAGE_MIGRATIONS, Path.cwd() / "migrations"]


def find_migrations_dir() -> Path:
    for directory in candidate_directories():
        if (directory / "env.py").is_file():
            return directory
    raise MigrationsNotFound("migration scripts were not found")


def alembic_config(database: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(find_migrations_dir()))
    config.attributes["ogk_database_path"] = str(database)
    return config


class IncompatibleStagingDatabase(RuntimeError):
    """The database is neither empty nor exactly the approved staging schema."""


def required_revision(settings: Settings) -> str | None:
    """The revision the database must be at. ``None`` means the migration head."""
    return STAGING_APPROVED_REVISION if settings.exposure_profile == "health_only" else None


def _read(database: Path) -> tuple[schema_pin.Fingerprint, list[str] | None]:
    """The structure and the recorded revisions, over a read-only connection.

    The database file is not written. SQLite may create its ``-wal`` and ``-shm`` side files
    to read a database in WAL mode. Revisions are ``None`` unless the version table has the
    approved definition.
    """
    uri = f"{database.resolve().as_uri()}?mode=ro"
    engine = create_engine(
        "sqlite://", creator=lambda: sqlite3.connect(uri, uri=True), poolclass=NullPool
    )
    try:
        with engine.connect() as connection:
            rows = connection.exec_driver_sql("SELECT type, name, sql FROM sqlite_master")
            structure = schema_pin.fingerprint((r[0], r[1], r[2]) for r in rows)
            revisions = None
            if structure.get(_VERSION_TABLE) == schema_pin.APPROVED_SCHEMA[_VERSION_TABLE]:
                versions = connection.exec_driver_sql("SELECT version_num FROM alembic_version")
                revisions = [str(row[0]) for row in versions]
    finally:
        engine.dispose()
    return structure, revisions


def inspect_staging_database(database: Path) -> Literal["empty", "approved"]:
    """Classify a database without changing it. Anything else raises."""
    if not database.exists():
        return "empty"
    structure, revisions = _read(database)
    if not structure or (revisions == [] and set(structure) == {_VERSION_TABLE}):
        return "empty"
    if not revisions:
        raise IncompatibleStagingDatabase("it holds data structures but no usable revision record")
    if len(revisions) > 1:
        raise IncompatibleStagingDatabase("it records more than one revision")
    if revisions[0] != STAGING_APPROVED_REVISION:
        found = revisions[0] if _SAFE_REVISION.fullmatch(revisions[0]) else "(unrecognised)"
        raise IncompatibleStagingDatabase(
            f"it records revision {found}, but only {STAGING_APPROVED_REVISION} is approved"
        )
    changes = schema_pin.differences(structure, schema_pin.APPROVED_SCHEMA)
    if changes:
        raise IncompatibleStagingDatabase(
            f"it records revision {STAGING_APPROVED_REVISION}, but its structure differs from the "
            f"approved one: {'; '.join(changes)}"
        )
    return "approved"


def prepare_staging_database(database: Path) -> None:
    """Initialize an empty database to the approved revision, or verify an existing one.

    The caller holds the instance lock. ``env.py`` holds a lock against concurrent runs.
    """
    try:
        state = inspect_staging_database(database)
    except IncompatibleStagingDatabase as exc:
        raise IncompatibleStagingDatabase(
            f"staging database refused: {exc}. Its schema and data were not changed; "
            "use a new, empty OGK_DATA_DIR"
        ) from None
    if state == "approved":
        return
    try:
        command.upgrade(alembic_config(database), STAGING_APPROVED_REVISION)
    except (CommandError, RevisionError, KeyError) as exc:
        # KeyError: a later revision names a parent that is missing, so the revision graph
        # cannot even be built. Nothing has been written to the database at that point.
        raise MigrationsNotFound(
            f"the approved migration {STAGING_APPROVED_REVISION} cannot be applied"
        ) from exc
    try:
        initialized = inspect_staging_database(database) == "approved"
    except IncompatibleStagingDatabase as exc:
        raise IncompatibleStagingDatabase(
            f"staging database refused after initialization: {exc}"
        ) from None
    if not initialized:
        raise IncompatibleStagingDatabase(
            "staging database refused after initialization: the approved revision created nothing"
        )
