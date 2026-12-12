"""The local gate script runs CI's quality steps, with ruff's cache disabled.

A stale ``.ruff_cache`` once hid an import-order error that CI's fresh run reported (PR #11): a
test file had been linted before the modules it imports existed, and the cached result was
reused after they appeared. ``scripts/check_gates.py`` therefore runs ruff with ``--no-cache``.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence

import pytest
from scripts import check_gates

pytestmark = pytest.mark.unit


def commands() -> dict[str, list[str]]:
    return {name: list(argv) for name, argv in check_gates.GATES}


def test_ruff_runs_without_its_cache() -> None:
    gates = commands()
    assert gates["ruff check"][-3:] == ["check", "--no-cache", "."]
    assert gates["ruff format"][-4:] == ["format", "--check", "--no-cache", "."]


def test_the_gates_follow_ci_in_order() -> None:
    assert [name for name, _ in check_gates.GATES] == [
        "ruff check",
        "ruff format",
        "mypy",
        "import contracts",
        "red markers",
        "tests",
        "traceability",
        "migrations",
    ]
    assert commands()["tests"][-2:] == ["-m", "not perf and not e2e_agent"]


def test_the_first_failure_stops_the_run_with_its_exit_code(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ran: list[str] = []

    def runner(argv: Sequence[str], env: dict[str, str] | None) -> int:
        ran.append(argv[0])
        return 1 if len(ran) == 2 else 0

    assert check_gates.main([], runner=runner) == 1
    assert len(ran) == 2
    assert "FAILED: ruff format" in capsys.readouterr().out


def test_every_gate_passing_returns_zero_and_the_tests_write_the_report() -> None:
    seen: dict[str, dict[str, str] | None] = {}

    def runner(argv: Sequence[str], env: dict[str, str] | None) -> int:
        seen[" ".join(argv)] = env
        return 0

    assert check_gates.main([], runner=runner) == 0
    assert any(cmd.endswith("alembic check") for cmd in seen)
    tests_env = next(env for cmd, env in seen.items() if "pytest" in cmd)
    assert tests_env is not None
    assert tests_env["OGK_TRACEABILITY_REPORT"] == ".traceability.json"


def test_quick_mode_skips_the_test_suite_and_traceability() -> None:
    ran: list[str] = []

    def runner(argv: Sequence[str], env: dict[str, str] | None) -> int:
        ran.append(" ".join(argv))
        return 0

    assert check_gates.main(["--quick"], runner=runner) == 0
    assert not any("pytest" in cmd or "check_traceability" in cmd for cmd in ran)
    assert not any("alembic" in cmd for cmd in ran)  # the migration step is a full-mode gate
    assert any("--no-cache" in cmd for cmd in ran)


def test_the_documentation_line_is_not_a_red_marker() -> None:
    """The rules themselves are in tests/unit/test_red_marker_rules.py."""
    assert not any(m.where.startswith("tests/conftest.py") for m in check_gates.red_markers())


def test_the_import_contracts_gate_really_checks_the_contracts() -> None:
    """``python -m importlinter.cli`` would exit 0 without checking anything."""
    command = commands()["import contracts"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Contracts: 15 kept, 0 broken." in result.stdout
