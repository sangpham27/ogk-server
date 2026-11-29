"""`.fastapicloudignore` keeps secrets, data, and non-runtime files out of the upload archive.

Uses the FastAPI Cloud CLI's own file walker on a temporary project tree, so nothing is uploaded.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

archive = pytest.importorskip("fastapi_cloud_cli.commands.deploy.archive")

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-003")]

ROOT = Path(__file__).resolve().parents[2]

RUNTIME = [
    "pyproject.toml",
    "uv.lock",
    "README.md",
    ".python-version",
    "alembic.ini",
    "migrations/env.py",
    "migrations/versions/0001_x.py",
    "src/ogk/__init__.py",
    "src/ogk/asgi.py",
    "src/ogk/platform/security/tokens.py",
]
FORBIDDEN = [
    ".env",
    ".env.production",
    ".env.example",
    ".env.staging",
    ".env.staging.example",
    "secrets.env",
    "data/ogk.sqlite3",
    "data/journal/deletions.jsonl",
    "certs/server.key",
    "certs/server.crt",
    "local.sqlite3",
    "server.key",
    "ca.pem",
    "bundle.p12",
    "src/ogk/leaked.key",
    "src/ogk/leaked.pem",
    "src/ogk/leaked.pfx",
    "src/ogk/debug.sqlite3",
    "src/ogk/debug.sqlite3-wal",
    "src/ogk/.env",
    "src/ogk/prod.env",
    "src/ogk/__pycache__/x.cpython-312.pyc",
    "migrations/versions/__pycache__/x.pyc",
    ".venv/lib/x.py",
    ".venv312/lib/x.py",
    "venv/lib/x.py",
    ".claude/skills/s/SKILL.md",
    ".claude/settings.local.json",
    ".agents/skills/x",
    ".specify/memory/constitution.md",
    "specs/001/spec.md",
    "tests/test_x.py",
    "docs/contract-pack/v1/tls/server-current.key",
    "scripts/x.py",
    ".github/workflows/ci.yml",
    ".fastapicloud/cloud.json",
    ".coverage",
    ".traceability.json",
    "server.log",
    "Dockerfile",
    "docker-compose.yml",
    "unexpected-new-folder/notes.txt",
]


def test_only_runtime_files_are_uploaded(tmp_path: Path) -> None:
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(tmp_path)], check=True)  # noqa: S603 - fixed command
    for name in (".gitignore", ".fastapicloudignore"):
        if (ROOT / name).exists():
            shutil.copyfile(ROOT / name, tmp_path / name)
    for relative in RUNTIME + FORBIDDEN:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("sentinel", encoding="utf-8")
    uploaded = {
        p.relative_to(tmp_path).as_posix()
        for p in archive._rignore_walk(tmp_path)
        if not p.is_dir()
    }
    assert sorted(uploaded - set(RUNTIME)) == []
    assert sorted(set(RUNTIME) - uploaded) == []
