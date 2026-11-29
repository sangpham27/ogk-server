"""Milestone-aware performance gate for the nightly job (research R-34).

Runs ``pytest -m perf`` and reports one of:

- ``NOT_APPLICABLE`` (exit 0): no performance test exists and no milestone requires one yet.
- ``PASS`` (exit 0): every performance test executed and passed, including all required files.
- ``FAIL`` (non-zero): a required test is missing or did not run; any test failed, errored, was
  skipped, or was expected to fail; a file under ``tests/perf`` ran nothing; or the requirement
  list is inconsistent. pytest's own failure exit codes are passed through.

Usage (from the repository root): ``python scripts/check_performance.py``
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
    return [Requirement(**entry) for entry in data["required"]]


def active_requirements(root: Path) -> list[Requirement]:
    """Requirements whose milestone has been reached. Unknown ids are errors, never ignored."""
    stories = yaml.safe_load((root / MANIFEST).read_text(encoding="utf-8"))["stories"]
    tasks = {t: box != " " for box, t in TASK_LINE.findall((root / TASKS).read_text("utf-8"))}
    active = []
    for requirement in load_requirements(root):
        if requirement.story not in stories:
            raise ValueError(f"unknown story in {CONFIG}: {requirement.story}")
        if requirement.task not in tasks:
            raise ValueError(f"unknown task in {CONFIG}: {requirement.task}")
        if stories[requirement.story].get("status") == "done" or tasks[requirement.task]:
            active.append(requirement)
    return active


def _run_pytest(root: Path, report: Path) -> int:
    # Inherited options could deselect tests, and a nested run must not rewrite the
    # traceability report.
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTEST_ADDOPTS", "OGK_TRACEABILITY_REPORT")
    }
    command = [sys.executable, "-m", "pytest", "tests", "-m", "perf", "-p", "no:cacheprovider"]
    command += [f"--junitxml={report}", "-o", "junit_family=xunit1"]
    return subprocess.run(command, cwd=root, env=env, check=False).returncode  # noqa: S603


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


def run_gate(root: Path) -> Result:
    try:
        required = active_requirements(root)
    except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as exc:
        return _fail(f"invalid performance gate configuration: {exc}")
    found = (root / "tests/perf").rglob("test_*.py")
    present = sorted(p.relative_to(root).as_posix() for p in found)
    if missing := [f"{r.test} ({r.task}, {r.story})" for r in required if r.test not in present]:
        return _fail(f"required performance tests are missing: {', '.join(missing)}")

    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "perf.xml"
        code = _run_pytest(root, report)
        if code == PYTEST_NO_TESTS_COLLECTED:
            return _judge_empty(root, present, required)
        if code != 0:
            return _fail(f"pytest failed with exit code {code}", code)
        cases = list(ET.parse(report).getroot().iter("testcase"))  # noqa: S314 - our own file
    return _judge_cases(cases, present)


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
    result = run_gate(Path(parser.parse_args(argv).root).resolve())
    sys.stdout.flush()
    _publish(result)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
