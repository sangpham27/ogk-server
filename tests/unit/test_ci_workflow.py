"""CI tests the interpreters it claims to, and its gates stay intact (research R-34)."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-003")]

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def quality_job() -> dict[str, Any]:
    job: dict[str, Any] = yaml.safe_load(WORKFLOW)["jobs"]["quality"]
    return job


def step(name: str) -> str:
    return str(next(s["run"] for s in quality_job()["steps"] if s.get("name") == name))


def test_every_uv_command_uses_the_matrix_interpreter() -> None:
    # Without this, `uv run` follows .python-version and the 3.11 leg silently runs 3.12.
    job = quality_job()
    assert job["strategy"]["matrix"]["python-version"] == ["3.11", "3.12"]
    assert job["env"]["UV_PYTHON"] == "${{ matrix.python-version }}"


def test_the_interpreter_is_verified_before_any_gate() -> None:
    names = [s.get("name", "") for s in quality_job()["steps"]]
    assert names.index("Install") < names.index("Verify interpreter") < names.index("Ruff")
    script = step("Verify interpreter")
    assert 'os.environ["UV_PYTHON"]' in script
    assert "platform.python_version()" in script
    assert "sys.exit(" in script


def test_audit_covers_runtime_dependencies_and_cannot_pass_on_a_failed_export() -> None:
    script = step("Dependency vulnerability audit")
    for required in ("--frozen", "--no-dev", "--no-emit-project", "--strict", "--output-file"):
        assert required in script, required
    # Process substitution hides an export failure: pip-audit would audit nothing and succeed.
    assert "<(" not in script
    for weakening in ("--ignore-vuln", "--no-deps", "--dry-run", "--disable-pip"):
        assert weakening not in script, weakening


@pytest.mark.parametrize(
    "command",
    [
        "uv sync --frozen",
        "uv run ruff check .",
        "uv run ruff format --check .",
        "uv run mypy",
        "uv run lint-imports",
        'uv run pytest -m "not perf and not e2e_agent" --cov',
        "scripts/check_traceability.py --mode milestone",
        "uv run alembic downgrade base",
        "uv run alembic check",
    ],
)
def test_quality_gates_are_present(command: str) -> None:
    assert any(command in str(s.get("run", "")) for s in quality_job()["steps"])


def test_no_gate_can_fail_silently() -> None:
    assert "continue-on-error" not in WORKFLOW
    assert "|| true" not in WORKFLOW


def test_coverage_threshold_is_not_lowered() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["tool"]["coverage"]["report"]["fail_under"] >= 80
