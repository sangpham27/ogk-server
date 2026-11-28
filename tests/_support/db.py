"""Test database helpers: migrate a temporary SQLite file to Alembic head (research R-30)."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[2]


def alembic_config(db_path: Path) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["ogk_database_path"] = str(db_path)
    return cfg


def migrate(db_path: Path, revision: str = "head") -> None:
    command.upgrade(alembic_config(db_path), revision)


def downgrade(db_path: Path, revision: str = "base") -> None:
    command.downgrade(alembic_config(db_path), revision)
