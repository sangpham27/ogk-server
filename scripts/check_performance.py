"""Performance gate for the nightly job and for releases (research R-34).

Two modes, which differ only in what is mandatory:

- ``milestone`` (default, nightly): a requirement is mandatory once its story is ``done`` or its
  task is ticked.
- ``release``: every listed requirement is mandatory, and its task must be ticked.

It runs ``pytest -m perf`` and reports one of:

- ``NOT_APPLICABLE`` (exit 0, milestone mode only): no performance test exists and none is
  mandatory yet.
- ``PASS`` (exit 0): every performance test executed and passed, including all mandatory files.
- ``FAIL`` (non-zero): a mandatory test is missing or its task is incomplete; any test failed,
  errored, was skipped, or was expected to fail; a test under ``tests/perf`` was not run (no
  ``perf`` marker) or a file there ran nothing; or the configuration or mode is invalid.
  pytest's own failure exit codes are passed through.

Usage (from the repository root): ``python scripts/check_performance.py [--mode release]``
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import yaml

CONFIG = "tests/traceability/performance_gate.yml"
MANIFEST = "tests/traceability/manifest.yml"
TASKS = "specs/001-backend-management-system/tasks.md"
PYTEST_NO_TESTS_COLLECTED = 5
TASK_LINE = re.compile(r"^- \[([ xX])\] (T\d{3})\b", re.M)
MILESTONE, RELEASE = "milestone", "release"
MODES = (MILESTONE, RELEASE)
# AttributeError covers wrongly shaped YAML, such as an empty story entry.
CONFIGURATION_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError, yaml.YAMLError)


class Outcome(Enum):
    NOT_APPLICABLE = "NOT_APPLICABLE"
    PASS = "PASS"  # noqa: S105 - a gate result, not a password
    FAIL = "FAIL"


@dataclass(frozen=True)
class Result:
    outcome: Outcome
    reason: str
    exit_code: int = 0
    executed: int = 0


@dataclass(frozen=True)
class Requirement:
    task: str
    story: str
    test: str


def load_requirements(root: Path) -> list[Requirement]:
    data = yaml.safe_load((root / CONFIG).read_text(encoding="utf-8"))
    requirements = [Requirement(**entry) for entry in data["required"]]
    if not requirements:
        raise ValueError(f"{CONFIG} lists no performance requirement")
    return requirements


def _task_states(root: Path, requirements: list[Requirement]) -> dict[str, bool]:
    """Whether each task is ticked. Also rejects unknown ids, so a typo cannot disable a check."""
    stories = yaml.safe_load((root / MANIFEST).read_text(encoding="utf-8"))["stories"]
    tasks = {t: box != " " for box, t in TASK_LINE.findall((root / TASKS).read_text("utf-8"))}
    for requirement in requirements:
        if requirement.story not in stories:
            raise ValueError(f"unknown story in {CONFIG}: {requirement.story}")
        if requirement.task not in tasks:
            raise ValueError(f"unknown task in {CONFIG}: {requirement.task}")
    return tasks


def active_requirements(root: Path, mode: str = MILESTONE) -> list[Requirement]:
    """The mandatory requirements in this mode."""
    if mode not in MODES:
        raise ValueError(f"unknown mode: {mode}")
    requirements = load_requirements(root)
    tasks = _task_states(root, requirements)
    if mode == RELEASE:
        return requirements
    stories = yaml.safe_load((root / MANIFEST).read_text(encoding="utf-8"))["stories"]
    return [r for r in requirements if stories[r.story].get("status") == "done" or tasks[r.task]]


def _performance_files(root: Path) -> list[str]:
    found = (root / "tests/perf").rglob("test_*.py")
    return sorted(p.relative_to(root).as_posix() for p in found)


def missing_required_tests(root: Path, mode: str = MILESTONE) -> list[str]:
    """Mandatory test files that do not exist."""
    present = set(_performance_files(root))
    return [
        f"{r.test} ({r.task}, {r.story})"
        for r in active_requirements(root, mode)
        if r.test not in present
    ]


def _unfinished(root: Path, required: list[Requirement]) -> list[str]:
    tasks = _task_states(root, required)
    return [f"{r.task} ({r.story})" for r in required if not tasks[r.task]]


def _blockers(root: Path, mode: str, required: list[Requirement]) -> str:
    """Reasons to fail without running anything."""
    problems = []
    if missing := missing_required_tests(root, mode):
        problems.append(f"required performance tests are missing: {', '.join(missing)}")
    if mode == RELEASE and (unfinished := _unfinished(root, required)):
        problems.append(f"release requires these tasks to be completed: {', '.join(unfinished)}")
    return "; ".join(problems)


def _pytest(root: Path, *arguments: str, capture: bool = False) -> subprocess.CompletedProcess[str]:
    # Inherited options could deselect tests, and a nested run must not rewrite the
    # traceability report.
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTEST_ADDOPTS", "OGK_TRACEABILITY_REPORT")
    }
    command = [sys.executable, "-m", "pytest", *arguments, "-p", "no:cacheprovider"]
    return subprocess.run(  # noqa: S603 - this interpreter, fixed arguments
        command,
        cwd=root,
        env=env,
        capture_output=capture,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _run_pytest(root: Path, report: Path) -> int:
    options = (f"--junitxml={report}", "-o", "junit_family=xunit1")
    return _pytest(root, "tests", "-m", "perf", *options).returncode


def _unmarked_tests(root: Path) -> Result | None:
    """Tests under tests/perf that ``-m perf`` would never run."""
    if not (root / "tests/perf").is_dir():
        return None
    listing = _pytest(root, "tests/perf", "-m", "not perf", "--collect-only", "-q", capture=True)
    if listing.returncode == PYTEST_NO_TESTS_COLLECTED:
        return None
    if listing.returncode != 0:
        return _fail(f"pytest could not list tests/perf (exit {listing.returncode})")
    names = [line for line in listing.stdout.splitlines() if "::" in line]
    return _fail(f"tests under tests/perf are not run (no `perf` marker): {', '.join(names)}")


def _fail(reason: str, exit_code: int = 1) -> Result:
    return Result(Outcome.FAIL, reason, exit_code)


def _judge_empty(root: Path, present: list[str], required: list[Requirement]) -> Result:
    """pytest selected nothing: acceptable only when nothing exists and nothing is required."""
    if present or required:
        return _fail(f"no test was selected from: {', '.join(present)}")
    waiting = ", ".join(f"{r.story}/{r.task}" for r in load_requirements(root))
    return Result(
        Outcome.NOT_APPLICABLE,
        f"no performance test exists and none is required yet (required from: {waiting})",
    )


def _judge_cases(cases: list[ET.Element], present: list[str]) -> Result:
    """pytest succeeded: every test must really have run, and every file must have run one."""
    if not_run := [str(c.get("name")) for c in cases if c.find("skipped") is not None]:
        return _fail(f"tests were skipped or expected to fail: {', '.join(not_run)}")
    ran = {str(c.get("file", "")).replace("\\", "/") for c in cases}
    if idle := [name for name in present if name not in ran]:
        return _fail(f"these files ran no `perf` test (missing marker?): {', '.join(idle)}")
    if not cases:
        return _fail("no performance test executed")
    return Result(Outcome.PASS, f"{len(cases)} performance test(s) passed", executed=len(cases))


def run_gate(root: Path, mode: str = MILESTONE) -> Result:
    try:
        required = active_requirements(root, mode)
        blockers = _blockers(root, mode, required)
    except CONFIGURATION_ERRORS as exc:
        return _fail(f"invalid performance gate configuration: {exc}")
    if blockers:
        return _fail(blockers)
    present = _performance_files(root)

    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "perf.xml"
        code = _run_pytest(root, report)
        if code == PYTEST_NO_TESTS_COLLECTED:
            return _judge_empty(root, present, required)
        if code != 0:
            return _fail(f"pytest failed with exit code {code}", code)
        cases = list(ET.parse(report).getroot().iter("testcase"))  # noqa: S314 - our own file
    verdict = _judge_cases(cases, present)
    if verdict.outcome is Outcome.PASS:
        return _unmarked_tests(root) or verdict
    return verdict


def _publish(result: Result) -> None:
    line = f"PERFORMANCE_GATE: {result.outcome.value} - {result.reason}"
    print(line)
    if os.environ.get("GITHUB_ACTIONS") == "true" and result.outcome is not Outcome.PASS:
        level = "notice" if result.outcome is Outcome.NOT_APPLICABLE else "error"
        print(f"::{level} title=Performance gate::{result.outcome.value} - {result.reason}")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--mode", choices=MODES, default=MILESTONE)
    args = parser.parse_args(argv)
    result = run_gate(Path(args.root).resolve(), args.mode)
    sys.stdout.flush()
    _publish(result)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
