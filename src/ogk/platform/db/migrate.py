"""Locating and applying Alembic migrations from application code (Constitution V).

Self-hosted deployments migrate in the container entrypoint. A managed platform with no
pre-start step migrates during application startup instead (staging only, research R-38).
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

import ogk

PACKAGE_MIGRATIONS = Path(ogk.__file__).resolve().parents[2] / "migrations"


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


def upgrade_to_head(database: Path) -> None:
    """Apply every pending migration. ``env.py`` holds a lock against concurrent runs."""
    command.upgrade(alembic_config(database), "head")
