"""Behaviour of scripts/bench_reports.py (task T466; US11 bench gate).

The script must refuse any path under /var/lib/ogk — checked first, in both the normpath and the
resolve forms — build its scratch database in a private mktemp folder via ``alembic upgrade head``,
and delete that folder on success and on failure. The heavy seed and the real migration are
monkeypatched out, so these tests stay fast; the end-to-end run is exercised by the gate (T467).
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from scripts import bench_reports


# --------------------------------------------------------------------- migration runs without uv
def test_migrate_runs_alembic_from_the_release_venv_without_uv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """On the VPS there is no ``uv``: the scratch migration must run the release venv's own alembic
    (``sys.executable -m alembic``) from the release root (where alembic.ini and migrations/ live),
    with only ``OGK_DATABASE_PATH`` in its env — never the ambient env or /etc/ogk/ogk.env."""
    captured: dict[str, Any] = {}

    def fake_run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(bench_reports.subprocess, "run", fake_run)
    db = tmp_path / "scratch.sqlite3"
    bench_reports._migrate(db)

    assert captured["cmd"] == [sys.executable, "-m", "alembic", "upgrade", "head"]
    assert "uv" not in captured["cmd"]
    cwd = Path(captured["kwargs"]["cwd"])
    assert (cwd / "alembic.ini").is_file()
    assert (cwd / "migrations").is_dir()
    assert captured["kwargs"]["env"] == {"OGK_DATABASE_PATH": str(db)}


# --------------------------------------------------------------------- peak RSS unit per platform
def test_peak_rss_bytes_is_bytes_on_linux_and_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    """``ru_maxrss`` is the peak RSS in bytes on macOS but kibibytes on Linux; the benchmark must
    report bytes on both, or Linux reads ~0 MiB (the deployment defect)."""
    monkeypatch.setattr(
        bench_reports.resource, "getrusage", lambda who: SimpleNamespace(ru_maxrss=50_000)
    )
    monkeypatch.setattr(bench_reports.sys, "platform", "linux")
    assert bench_reports._peak_rss_bytes() == 50_000 * 1024  # Linux: KiB -> bytes
    monkeypatch.setattr(bench_reports.sys, "platform", "darwin")
    assert bench_reports._peak_rss_bytes() == 50_000  # macOS: already bytes


# --------------------------------------------------------------------- the /var/lib/ogk guard
@pytest.mark.parametrize(
    "path",
    [
        "/var/lib/ogk",
        "/var/lib/ogk/bench.sqlite3",
        "/var/lib/ogk/../ogk/data/live.sqlite3",  # normpath form lands back inside
    ],
)
def test_guard_refuses_production_paths_by_normpath(path: str) -> None:
    with pytest.raises(bench_reports.ProductionPathRefused):
        bench_reports._guard(path)


def test_guard_refuses_a_symlink_into_production(tmp_path: Path) -> None:
    # The lexical path is safe; only resolving the symlink reveals the live tree.
    link = tmp_path / "scratch"
    link.symlink_to("/var/lib/ogk/evil")
    with pytest.raises(bench_reports.ProductionPathRefused):
        bench_reports._guard(link)


def test_guard_allows_a_private_temp_path(tmp_path: Path) -> None:
    bench_reports._guard(tmp_path / "bench.sqlite3")  # does not raise


# --------------------------------------------------------------------- scratch-db lifecycle
@pytest.fixture
def stub_heavy(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Replace the migration and the seed, and record the mktemp folders created."""
    created: list[Path] = []
    real_mkdtemp = bench_reports.tempfile.mkdtemp

    def recording_mkdtemp(*args: Any, **kwargs: Any) -> str:
        path = real_mkdtemp(*args, **kwargs)
        created.append(Path(path))
        return path

    monkeypatch.setattr(bench_reports.tempfile, "mkdtemp", recording_mkdtemp)
    monkeypatch.setattr(bench_reports, "_migrate", lambda db_path: None)
    monkeypatch.setattr(bench_reports, "_seed", lambda conn: ("child", "dev-a", "dev-b"))
    return created


def test_build_scratch_db_in_mktemp_and_runs_migration(
    monkeypatch: pytest.MonkeyPatch, stub_heavy: list[Path]
) -> None:
    migrated: list[Path] = []
    monkeypatch.setattr(bench_reports, "_migrate", migrated.append)
    with bench_reports.build_synthetic_db() as syn:
        folder = syn.db_path.parent
        assert folder.exists()  # a private mktemp folder, live during the block
        assert folder in stub_heavy
        assert migrated == [syn.db_path]  # alembic upgrade head ran against the scratch db
    assert not folder.exists()  # deleted on success


def test_scratch_folder_is_deleted_on_failure(stub_heavy: list[Path]) -> None:
    captured: dict[str, Path] = {}
    with pytest.raises(RuntimeError, match="boom"), bench_reports.build_synthetic_db() as syn:  # noqa: PT012
        captured["folder"] = syn.db_path.parent
        assert captured["folder"].exists()
        raise RuntimeError("boom")
    assert not captured["folder"].exists()  # deleted even when the body raised


def test_scratch_folder_is_deleted_when_seed_fails(
    monkeypatch: pytest.MonkeyPatch, stub_heavy: list[Path]
) -> None:
    def failing_seed(conn: Any) -> tuple[str, str, str]:
        raise RuntimeError("seed failed")

    monkeypatch.setattr(bench_reports, "_seed", failing_seed)
    with pytest.raises(RuntimeError, match="seed failed"), bench_reports.build_synthetic_db():
        pass
    assert stub_heavy  # a folder was created
    assert all(not folder.exists() for folder in stub_heavy)  # and then removed in the finally


def test_guard_runs_before_the_migration(monkeypatch: pytest.MonkeyPatch) -> None:
    """The production-path guard is checked before anything is created or migrated."""
    order: list[str] = []
    monkeypatch.setattr(bench_reports, "_guard", lambda path: order.append("guard"))
    monkeypatch.setattr(bench_reports, "_migrate", lambda db_path: order.append("migrate"))
    monkeypatch.setattr(bench_reports, "_seed", lambda conn: ("c", "a", "b"))
    with bench_reports.build_synthetic_db():
        pass
    assert order[0] == "guard"
    assert order.index("guard") < order.index("migrate")
