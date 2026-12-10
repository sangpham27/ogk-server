"""Progressive traceability checker (tasks T054; research R-34; NFR-014)."""

from __future__ import annotations

from typing import Any

import pytest
from scripts.check_traceability import (
    _manifest_problems,
    check,
    load_manifest,
    spec_requirements,
)

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-014")]


def _report(*tests: tuple[list[str], str, bool]) -> dict[str, Any]:
    return {
        "tests": [
            {"nodeid": f"t{i}", "reqs": r, "outcome": o, "red": red}
            for i, (r, o, red) in enumerate(tests)
        ]
    }


SPEC = {"FR-001", "FR-002", "NFR-001"}


def stories(status: str) -> dict[str, dict[str, Any]]:
    return {
        "US1": {"status": status, "requirements": ["FR-001", "FR-002"]},
        "CROSS_CUTTING": {"status": "pending", "requirements": ["NFR-001"]},
    }


def test_pending_stories_do_not_fail_milestone_mode() -> None:
    problems, notes = check("milestone", stories("pending"), set(), _report(), SPEC)
    assert problems == []
    assert any("US1: pending" in n for n in notes)


def test_in_progress_story_accepts_red_tests() -> None:
    report = _report((["FR-001"], "xfailed", True), (["FR-002"], "xfailed", True))
    assert check("milestone", stories("in_progress"), set(), report, SPEC)[0] == []
    missing = _report((["FR-001"], "xfailed", True))
    assert any(
        "FR-002" in p for p in check("milestone", stories("in_progress"), set(), missing, SPEC)[0]
    )


def test_done_story_requires_passing_non_red_tests() -> None:
    red_only = _report((["FR-001"], "xfailed", True), (["FR-002"], "passed", False))
    problems, _ = check("milestone", stories("done"), set(), red_only, SPEC)
    assert any("FR-001" in p for p in problems)
    ok = _report((["FR-001", "FR-002"], "passed", False))
    assert check("milestone", stories("done"), set(), ok, SPEC)[0] == []


def test_release_mode_requires_everything_except_external() -> None:
    report = _report((["FR-001", "FR-002"], "passed", False))
    problems, _ = check("release", stories("done"), set(), report, SPEC)
    assert any("NFR-001" in p for p in problems)
    problems, notes = check("release", stories("done"), {"NFR-001"}, report, SPEC)
    assert problems == []
    assert any("PENDING external" in n for n in notes)


def test_deferred_stories_are_out_of_scope_in_both_modes() -> None:
    # Scope decision 2026-12-10: a deferred story (out of v1) needs no test in either mode, but is
    # still listed (its requirements stay in spec.md) and reported.
    deferred = {
        "US1": {"status": "done", "requirements": ["FR-001"]},
        "US12": {"status": "deferred", "requirements": ["FR-002"]},
        "CROSS_CUTTING": {"status": "pending", "requirements": ["NFR-001"]},
    }
    report = _report((["FR-001", "NFR-001"], "passed", False))
    for mode in ("milestone", "release"):
        problems, notes = check(mode, deferred, set(), report, SPEC)
        assert problems == []
        assert any("US12: deferred (out of v1 scope, 1 requirements)" in n for n in notes)


def test_an_unknown_status_is_still_refused() -> None:
    odd = {"US1": {"status": "postponed", "requirements": ["FR-001", "FR-002", "NFR-001"]}}
    assert any("invalid status" in p for p in check("milestone", odd, set(), _report(), SPEC)[0])


def test_manifest_must_cover_spec_exactly_once() -> None:
    dup = {
        "US1": {"status": "pending", "requirements": ["FR-001", "FR-002"]},
        "US2": {"status": "pending", "requirements": ["FR-002", "NFR-001"]},
    }
    problems, _ = check("milestone", dup, set(), _report(), SPEC)
    assert any("listed in both" in p for p in problems)
    partial = {"US1": {"status": "pending", "requirements": ["FR-001"]}}
    assert any(
        "not in the manifest" in p for p in check("milestone", partial, set(), _report(), SPEC)[0]
    )


def test_committed_manifest_matches_spec() -> None:
    from pathlib import Path  # noqa: PLC0415

    manifest, external = load_manifest(
        Path(__file__).resolve().parents[2] / "tests/traceability/manifest.yml"
    )
    # Structure only: valid statuses and every spec requirement listed exactly once. Coverage of
    # `done` stories needs a real test report and is checked by scripts/check_traceability.py.
    assert _manifest_problems(manifest, spec_requirements()) == []
    assert external <= spec_requirements()
