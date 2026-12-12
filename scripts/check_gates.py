"""Run CI's quality gates locally, in CI's order, with ruff's cache disabled.

    uv run python scripts/check_gates.py           # every gate (about 3 minutes)
    uv run python scripts/check_gates.py --quick   # lint, types, import contracts, red markers

Ruff runs with ``--no-cache``: a stale ``.ruff_cache`` once hid an import-order error that CI's
fresh run reported (PR #11). A test file had been linted before the modules it imports existed;
ruff sorted those imports as third-party and reused the cached result after the modules appeared.

Red markers (approved 2026-12-07) are allowed only for the one story whose status in
tests/traceability/manifest.yml is ``in_progress``; at most one story may be in progress, a story
cannot be ``done`` while a marker for it remains, and each marker names the open task in tasks.md
that will turn it green: ``@pytest.mark.red(story="US3", task="T326")``. tests/conftest.py runs
red tests as strict expected failures, so an unexpected pass fails the run.

The test run writes the traceability report the traceability gate reads. The migrations gate
repeats CI's migration step (added after PR #21, whose ORM models lacked indexes that only CI's
``alembic check`` noticed): on a throwaway database in a temporary folder, ``alembic upgrade
head``, ``downgrade base``, ``upgrade head``, then ``alembic check``, which fails on any
difference between the models and the migrated schema. It never touches ``data/`` or any real
database, and ``--quick`` skips it. The dependency audit stays in CI. The first failing gate
stops the run with its exit status.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import yaml

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
TASK_LINE = re.compile(r"^- \[( |x|X)\] (T\d{3})\b", re.MULTILINE)
MANIFEST = Path("tests") / "traceability" / "manifest.yml"
TASKS = Path("specs") / "001-backend-management-system" / "tasks.md"
REPORT = ".traceability.json"

Runner = Callable[[Sequence[str], dict[str, str] | None], int]

GATES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ruff check", (PY, "-m", "ruff", "check", "--no-cache", ".")),
    ("ruff format", (PY, "-m", "ruff", "format", "--check", "--no-cache", ".")),
    ("mypy", (PY, "-m", "mypy")),
    # ``python -m importlinter.cli`` has no entry point and exits 0 without checking anything, so
    # this calls the function behind CI's ``lint-imports`` console script.
    (
        "import contracts",
        (PY, "-c", "from importlinter.cli import lint_imports_command; lint_imports_command()"),
    ),
    ("red markers", ()),  # checked in-process, see red_markers()
    ("tests", (PY, "-m", "pytest", "-q", "-W", "error", "-m", "not perf and not e2e_agent")),
    ("traceability", (PY, "scripts/check_traceability.py", "--mode", "milestone")),
    ("migrations", ()),  # CI's up/down/up and drift check on a throwaway database
)
SLOW = {"tests", "traceability", "migrations"}
MIGRATION_STEPS: tuple[tuple[str, ...], ...] = (
    (PY, "-m", "alembic", "upgrade", "head"),
    (PY, "-m", "alembic", "downgrade", "base"),
    (PY, "-m", "alembic", "upgrade", "head"),
    (PY, "-m", "alembic", "check"),
)


@dataclass(frozen=True)
class RedMarker:
    where: str  # file:line
    story: str | None
    task: str | None


def _is_red(node: ast.AST) -> TypeGuard[ast.Attribute]:
    """``pytest.mark.red`` or ``mark.red`` (``from pytest import mark``), however it is spelled
    across lines."""
    if not (isinstance(node, ast.Attribute) and node.attr == "red"):
        return False
    owner = node.value
    return (isinstance(owner, ast.Attribute) and owner.attr == "mark") or (
        isinstance(owner, ast.Name) and owner.id == "mark"
    )


def _keyword(call: ast.Call | None, name: str) -> str | None:
    for keyword in call.keywords if call else ():
        if keyword.arg == name and isinstance(keyword.value, ast.Constant):
            value = keyword.value.value
            return value if isinstance(value, str) else None
    return None


def red_markers(root: Path = ROOT) -> list[RedMarker]:
    """Every red marker in the tests, with the story and task it names.

    The files are parsed, so a marker split over several lines, inside a ``pytestmark`` list or
    spelled ``mark.red`` is found, and text that only quotes a marker (a docstring) is not.
    """
    found = []
    for path in sorted((root / "tests").rglob("*.py")):
        where = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=where)
        calls = {id(n.func): n for n in ast.walk(tree) if isinstance(n, ast.Call)}
        for node in ast.walk(tree):
            if _is_red(node):
                call = calls.get(id(node))  # None for a bare ``@pytest.mark.red``
                found.append(
                    RedMarker(
                        f"{where}:{node.lineno}",
                        _keyword(call, "story"),
                        _keyword(call, "task"),
                    )
                )
    return sorted(found, key=lambda m: (m.where.rsplit(":", 1)[0], int(m.where.rsplit(":", 1)[1])))


def red_marker_problems(root: Path = ROOT) -> list[str]:
    """Why the red markers left in the tests break the rules (module docstring); empty if none."""
    stories = yaml.safe_load((root / MANIFEST).read_text(encoding="utf-8"))["stories"]
    status = {name: str(entry["status"]) for name, entry in stories.items()}
    tasks = {
        task: mark != " "
        for mark, task in TASK_LINE.findall((root / TASKS).read_text(encoding="utf-8"))
    }
    problems = []
    in_progress = sorted(name for name, value in status.items() if value == "in_progress")
    if len(in_progress) > 1:
        problems.append(f"more than one story is in_progress: {', '.join(in_progress)}")
    for marker in red_markers(root):
        if marker.story is None:
            problems.append(f'{marker.where}: names no story (story="USn")')
        elif status.get(marker.story) == "done":
            problems.append(f"{marker.where}: {marker.story} is done but this red marker remains")
        elif status.get(marker.story) != "in_progress":
            state = status.get(marker.story, "not in the manifest")
            problems.append(
                f"{marker.where}: {marker.story} is {state};"
                " red markers are allowed only for the story in_progress"
            )
        if marker.task is None:
            problems.append(f'{marker.where}: names no task (task="Tnnn") to turn it green')
        elif marker.task not in tasks:
            problems.append(f"{marker.where}: {marker.task} is not in tasks.md")
        elif tasks[marker.task]:
            problems.append(
                f"{marker.where}: {marker.task} is ticked, but its test is still red;"
                " turn it green and remove the marker"
            )
    return problems


def migration_check(runner: Runner) -> int:
    """CI's migration step on a database in a new temporary folder, deleted afterwards.

    ``OGK_DATABASE_PATH`` and ``OGK_DATA_DIR`` are both set to the temporary folder, so a value
    in the caller's environment (or a developer's ``data/``) is never used.
    """
    with tempfile.TemporaryDirectory(prefix="ogk-gate-migrations-") as folder:
        database = Path(folder) / "ogk.sqlite3"
        env = {
            **os.environ,
            "OGK_ENV": "testing",
            "OGK_DATA_DIR": folder,
            "OGK_DATABASE_PATH": str(database),
        }
        for command in MIGRATION_STEPS:
            status = runner(command, env)
            if status != 0:
                return status
    return 0


def _run(argv: Sequence[str], env: dict[str, str] | None) -> int:
    return subprocess.run(argv, cwd=ROOT, env=env, check=False).returncode  # noqa: S603


def main(argv: Sequence[str] | None = None, runner: Runner = _run) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--quick", action="store_true", help="skip the tests, traceability and migrations"
    )
    args = parser.parse_args(argv)
    for name, command in GATES:
        if args.quick and name in SLOW:
            continue
        print(f"== {name}", flush=True)
        if name == "red markers":
            problems = red_marker_problems()
            for problem in problems:
                print(f"  {problem}")
            status = 1 if problems else 0
        elif name == "migrations":
            status = migration_check(runner)
        else:
            env = {**os.environ, "OGK_TRACEABILITY_REPORT": REPORT} if name == "tests" else None
            status = runner(command, env)
        if status != 0:
            print(f"FAILED: {name} (exit {status})", flush=True)
            return status
    skipped = " (quick: tests, traceability and migrations skipped)" if args.quick else ""
    print("all gates passed" + skipped)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
