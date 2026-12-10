"""Progressive requirement traceability gate (research R-34; tasks T054; NFR-014, SC-013).

Reads ``tests/traceability/manifest.yml`` and a pytest traceability report. To produce the report,
run pytest with ``OGK_TRACEABILITY_REPORT=.traceability.json``.

- ``--mode milestone``: every requirement of a ``done`` story needs at least one passing, non-red
  test tagged ``@pytest.mark.req``. Requirements of ``in_progress`` stories need at least one tagged
  test, which may still be red. ``pending`` requirements are listed and do not fail the gate.
- ``--mode release``: every mandatory requirement needs a passing, non-red test. Only the
  ``external`` items may lack one; they are reported as pending external validation.
- ``deferred`` stories (scope decision 2026-12-10, out of v1) are reported in both modes and need
  no test; their requirements stay in spec.md and in the manifest.

Every requirement id in spec.md must appear in the manifest exactly once.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "specs" / "001-backend-management-system" / "spec.md"
MANIFEST = ROOT / "tests" / "traceability" / "manifest.yml"
STATUSES = {"pending", "in_progress", "done", "deferred"}


def spec_requirements() -> set[str]:
    return set(re.findall(r"\*\*((?:FR|NFR|SC)-\d{3}a?)\*\*", SPEC.read_text(encoding="utf-8")))


def load_manifest(path: Path) -> tuple[dict[str, dict[str, Any]], set[str]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    stories: dict[str, dict[str, Any]] = data["stories"]
    external = set(data.get("external") or [])
    return stories, external


def coverage(report: dict[str, Any]) -> tuple[dict[str, int], dict[str, int]]:
    """Requirement -> number of passing non-red tests, and -> number of tagged tests."""
    passing: dict[str, int] = defaultdict(int)
    tagged: dict[str, int] = defaultdict(int)
    for test in report["tests"]:
        for req in test["reqs"]:
            tagged[req] += 1
            if test["outcome"] == "passed" and not test["red"]:
                passing[req] += 1
    return passing, tagged


def _manifest_problems(stories: dict[str, dict[str, Any]], spec_ids: set[str]) -> list[str]:
    """Statuses must be valid and every spec requirement listed exactly once."""
    problems: list[str] = []
    seen: dict[str, str] = {}
    for name, story in stories.items():
        if story.get("status") not in STATUSES:
            problems.append(f"{name}: invalid status {story.get('status')!r}")
        for req in story.get("requirements") or []:
            if req in seen:
                problems.append(f"{req} listed in both {seen[req]} and {name}")
            seen[req] = name
    missing = sorted(spec_ids - set(seen))
    if missing:
        problems.append(f"requirements not in the manifest: {missing}")
    unknown = sorted(set(seen) - spec_ids)
    if unknown:
        problems.append(f"manifest lists unknown requirements: {unknown}")
    return problems


def _story_problems(
    mode: str,
    name: str,
    story: dict[str, Any],
    external: set[str],
    counts: tuple[dict[str, int], dict[str, int]],
) -> list[str]:
    passing, tagged = counts
    status = story.get("status")
    reqs = story.get("requirements") or []
    if status == "deferred":  # out of v1 scope: never a release criterion
        return []
    if mode == "release" or status == "done":
        return [
            f"{name} ({status}): {req} has no passing, non-red test"
            for req in reqs
            if passing[req] == 0 and req not in external
        ]
    if status == "in_progress":
        return [f"{name} (in_progress): {r} has no tagged test yet" for r in reqs if tagged[r] == 0]
    return []


def check(
    mode: str,
    stories: dict[str, dict[str, Any]],
    external: set[str],
    report: dict[str, Any],
    spec_ids: set[str],
) -> tuple[list[str], list[str]]:
    problems = _manifest_problems(stories, spec_ids)
    notes: list[str] = []
    passing, tagged = coverage(report)
    for name, story in stories.items():
        problems += _story_problems(mode, name, story, external, (passing, tagged))
        count = len(story.get("requirements") or [])
        if mode != "release" and story.get("status") == "pending":
            notes.append(f"{name}: pending ({count} requirements)")
        if story.get("status") == "deferred":
            notes.append(f"{name}: deferred (out of v1 scope, {count} requirements)")
    for req in sorted(external):
        state = "has backend-side evidence" if passing[req] else "no backend-side test yet"
        notes.append(f"external {req}: PENDING external validation ({state})")
    return problems, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["milestone", "release"], required=True)
    parser.add_argument("--report", default=str(ROOT / ".traceability.json"))
    parser.add_argument("--manifest", default=str(MANIFEST))
    args = parser.parse_args(argv)
    report_path = Path(args.report)
    if not report_path.exists():
        print(
            f"report {report_path} not found: set OGK_TRACEABILITY_REPORT and run pytest",
            file=sys.stderr,
        )
        return 2
    stories, external = load_manifest(Path(args.manifest))
    problems, notes = check(
        args.mode,
        stories,
        external,
        json.loads(report_path.read_text(encoding="utf-8")),
        spec_requirements(),
    )
    for note in notes:
        print(f"  note: {note}")
    for problem in problems:
        print(f"  FAIL: {problem}", file=sys.stderr)
    print(f"traceability ({args.mode}): {'OK' if not problems else f'{len(problems)} problem(s)'}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
