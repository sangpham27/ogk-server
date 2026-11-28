"""Progressive requirement traceability gate (research R-34; tasks T054; NFR-014, SC-013).

Reads ``tests/traceability/manifest.yml`` and a pytest traceability report. To produce the report,
run pytest with ``OGK_TRACEABILITY_REPORT=.traceability.json``.

- ``--mode milestone``: every requirement of a ``done`` story needs at least one passing, non-red
  test tagged ``@pytest.mark.req``. Requirements of ``in_progress`` stories need at least one tagged
  test, which may still be red. ``pending`` requirements are listed and do not fail the gate.
- ``--mode release``: every mandatory requirement needs a passing, non-red test. Only the
  ``external`` items may lack one; they are reported as pending external validation.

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
STATUSES = {"pending", "in_progress", "done"}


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


def check(  # noqa: PLR0912 - the gate evaluates independent manifest and coverage conditions
    mode: str,
    stories: dict[str, dict[str, Any]],
    external: set[str],
    report: dict[str, Any],
    spec_ids: set[str],
) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    notes: list[str] = []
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

    passing, tagged = coverage(report)
    for name, story in stories.items():
        status = story.get("status")
        reqs = story.get("requirements") or []
        if mode == "release" or status == "done":
            for req in reqs:
                if passing[req] == 0 and req not in external:
                    problems.append(f"{name} ({status}): {req} has no passing, non-red test")
        elif status == "in_progress":
            for req in reqs:
                if tagged[req] == 0:
                    problems.append(f"{name} (in_progress): {req} has no tagged test yet")
        else:
            notes.append(f"{name}: pending ({len(reqs)} requirements)")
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
            f"report {report_path} not found: run pytest with "
            f"OGK_TRACEABILITY_REPORT={report_path}",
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
