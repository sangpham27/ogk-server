"""The local gates repeat CI's migration step (scripts/check_gates.py, "migrations").

PR #21 failed in CI because the activity ORM models lacked indexes and foreign keys that
migration 0007 creates; the local gates never ran ``alembic check``. The gate now runs CI's
sequence, on a throwaway database in a temporary folder: ``alembic upgrade head``,
``downgrade base``, ``upgrade head``, then ``alembic check``. Any difference between the models
and the migrated schema fails it. It never touches ``data/`` or another real database.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest
from scripts import check_gates

pytestmark = [pytest.mark.integration]

ROOT = Path(__file__).resolve().parents[3]


class Recorder:
    """The real runner, recording each command and the database it was pointed at."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.databases: set[Path] = set()

    def __call__(self, argv: Sequence[str], env: dict[str, str] | None) -> int:
        assert env is not None
        self.commands.append(list(argv[-2:]))
        self.databases.add(Path(env["OGK_DATABASE_PATH"]))
        return check_gates._run(argv, env)


def test_the_migration_step_passes_on_a_throwaway_database() -> None:
    data = ROOT / "data"
    before = sorted(p.name for p in data.iterdir()) if data.exists() else None
    recorder = Recorder()
    assert check_gates.migration_check(recorder) == 0
    assert recorder.commands == [
        ["upgrade", "head"],
        ["downgrade", "base"],
        ["upgrade", "head"],
        ["alembic", "check"],
    ]
    (database,) = recorder.databases
    assert not database.exists(), "the temporary folder is deleted afterwards"
    assert not database.is_relative_to(ROOT), "never a database inside the repository"
    after = sorted(p.name for p in data.iterdir()) if data.exists() else None
    assert after == before, "data/ is untouched"


def test_a_model_missing_an_index_fails_the_step() -> None:
    """The migrated schema has an index the models do not declare: ``alembic check`` reports
    ``remove_index``, exactly what CI reported for PR #21."""

    def with_an_undeclared_index(argv: Sequence[str], env: dict[str, str] | None) -> int:
        assert env is not None
        if list(argv[-2:]) == ["alembic", "check"]:
            with contextlib.closing(sqlite3.connect(env["OGK_DATABASE_PATH"])) as db:
                db.execute("CREATE INDEX ix_gate_probe_type ON activity_events (type)")
                db.commit()
        return check_gates._run(argv, env)

    assert check_gates.migration_check(with_an_undeclared_index) != 0


def test_a_failing_step_stops_the_sequence() -> None:
    ran: list[list[str]] = []

    def runner(argv: Sequence[str], env: dict[str, str] | None) -> int:
        ran.append(list(argv[-2:]))
        return (
            3
            if argv[-2:] == ("downgrade", "base") or list(argv[-2:]) == ["downgrade", "base"]
            else 0
        )

    assert check_gates.migration_check(runner) == 3
    assert ran == [["upgrade", "head"], ["downgrade", "base"]]


def test_the_step_ignores_a_database_path_set_in_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real = tmp_path / "real.sqlite3"
    monkeypatch.setenv("OGK_DATABASE_PATH", str(real))
    monkeypatch.setenv("OGK_DATA_DIR", str(tmp_path))
    seen: list[dict[str, str]] = []

    def runner(argv: Sequence[str], env: dict[str, str] | None) -> int:
        assert env is not None
        seen.append(env)
        return 0

    assert check_gates.migration_check(runner) == 0
    for env in seen:
        assert Path(env["OGK_DATABASE_PATH"]) != real
        assert Path(env["OGK_DATA_DIR"]) != tmp_path
        assert env["OGK_ENV"] == "testing"
        assert Path(env["OGK_DATABASE_PATH"]).parent == Path(env["OGK_DATA_DIR"])
    assert not real.exists()
    assert os.environ["OGK_DATABASE_PATH"] == str(real)  # the caller's environment is unchanged
