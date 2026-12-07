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

The test run writes the traceability report the last gate reads. CI's migration up/down/up and
dependency audit stay in CI. The first failing gate stops the run with its exit status.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
RED_MARKER = re.compile(r"^\s*(@pytest\.mark\.red\(|pytestmark\b.*\bmark\.red\()")
RED_STORY = re.compile(r"\bstory\s*=\s*[\"'](US\d+)[\"']")
RED_TASK = re.compile(r"\btask\s*=\s*[\"'](T\d{3})[\"']")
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
)
SLOW = {"tests", "traceability"}


@dataclass(frozen=True)
class RedMarker:
    where: str  # file:line
    story: str | None
    task: str | None


def red_markers(root: Path = ROOT) -> list[RedMarker]:
    """Every ``@pytest.mark.red(...)`` left in the tests, with the story and task it names."""
    found = []
    for path in sorted((root / "tests").rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if RED_MARKER.match(line):
                story, task = RED_STORY.search(line), RED_TASK.search(line)
                found.append(
                    RedMarker(
                        f"{path.relative_to(root).as_posix()}:{number}",
                        story.group(1) if story else None,
                        task.group(1) if task else None,
                    )
                )
    return found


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


def _run(argv: Sequence[str], env: dict[str, str] | None) -> int:
    return subprocess.run(argv, cwd=ROOT, env=env, check=False).returncode  # noqa: S603


def main(argv: Sequence[str] | None = None, runner: Runner = _run) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true", help="skip the tests and traceability")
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
        else:
            env = {**os.environ, "OGK_TRACEABILITY_REPORT": REPORT} if name == "tests" else None
            status = runner(command, env)
        if status != 0:
            print(f"FAILED: {name} (exit {status})", flush=True)
            return status
    print("all gates passed" + (" (quick: tests and traceability skipped)" if args.quick else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
