"""Milestone-aware nightly performance gate (research R-34; NFR-014)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from scripts.check_performance import CONFIG, Outcome, load_requirements, run_gate

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-014")]

ROOT = Path(__file__).resolve().parents[2]
REQUIRED_FILE = "tests/perf/test_policy_propagation.py"
PASSING = "import pytest\n\n@pytest.mark.perf\ndef test_measure():\n    assert True\n"


def project(
    root: Path, *, story: str = "pending", ticked: bool = False, files: dict[str, str] | None = None
) -> Path:
    """A minimal project: one performance requirement owned by US3 / T127."""
    (root / "tests/traceability").mkdir(parents=True)
    (root / "specs/001-backend-management-system").mkdir(parents=True)
    (root / "pytest.ini").write_text("[pytest]\nmarkers =\n    perf: measurements\n", "utf-8")
    (root / "tests/traceability/manifest.yml").write_text(
        f"stories:\n  US3:\n    status: {story}\n    requirements: []\n", "utf-8"
    )
    (root / CONFIG).write_text(
        f"required:\n  - task: T127\n    story: US3\n    test: {REQUIRED_FILE}\n", "utf-8"
    )
    box = "X" if ticked else " "
    (root / "specs/001-backend-management-system/tasks.md").write_text(
        f"- [{box}] T127 [US3] Measure. Target: {REQUIRED_FILE}.\n", "utf-8"
    )
    for name, content in (files or {}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content, "utf-8")
    return root


def test_no_tests_before_any_milestone_requires_them_is_not_applicable(tmp_path: Path) -> None:
    result = run_gate(project(tmp_path))
    assert (result.outcome, result.exit_code) == (Outcome.NOT_APPLICABLE, 0)
    assert "US3" in result.reason or "no performance test" in result.reason


@pytest.mark.parametrize(
    ("story", "ticked"),
    [("done", False), ("pending", True), ("done", True)],
    ids=["story-done", "task-ticked", "both"],
)
def test_missing_required_tests_fail(tmp_path: Path, story: str, ticked: bool) -> None:
    result = run_gate(project(tmp_path, story=story, ticked=ticked))
    assert result.outcome is Outcome.FAIL
    assert result.exit_code != 0
    assert REQUIRED_FILE in result.reason


def test_in_progress_story_does_not_require_the_test_yet(tmp_path: Path) -> None:
    assert run_gate(project(tmp_path, story="in_progress")).outcome is Outcome.NOT_APPLICABLE


@pytest.mark.parametrize("story", ["pending", "done"])
def test_existing_tests_run_and_pass(tmp_path: Path, story: str) -> None:
    result = run_gate(project(tmp_path, story=story, files={REQUIRED_FILE: PASSING}))
    assert (result.outcome, result.exit_code) == (Outcome.PASS, 0)
    assert result.executed == 1


@pytest.mark.parametrize(
    "content",
    [
        PASSING.replace("assert True", "assert False, 'target missed'"),
        "import does_not_exist\n" + PASSING,
        "def broken(:\n",
        PASSING.replace(
            "def test_measure",
            "@pytest.fixture\ndef boom():\n    raise OSError\n\n"
            "@pytest.mark.perf\ndef test_uses(boom):\n    pass\n\ndef test_measure",
        ),
    ],
    ids=["failure", "import-error", "syntax-error", "fixture-error"],
)
def test_genuine_failures_are_never_suppressed(tmp_path: Path, content: str) -> None:
    result = run_gate(project(tmp_path, files={REQUIRED_FILE: content}))
    assert result.outcome is Outcome.FAIL
    assert result.exit_code != 0


@pytest.mark.parametrize(
    "decorator",
    ["@pytest.mark.skip(reason='x')", "@pytest.mark.xfail(strict=True, reason='x')"],
    ids=["skip", "xfail"],
)
def test_tests_that_do_not_really_execute_and_pass_fail_the_gate(
    tmp_path: Path, decorator: str
) -> None:
    body = "assert False" if "xfail" in decorator else "assert True"
    content = PASSING + f"\n{decorator}\n@pytest.mark.perf\ndef test_other():\n    {body}\n"
    result = run_gate(project(tmp_path, files={REQUIRED_FILE: content}))
    assert result.outcome is Outcome.FAIL
    assert "skipped or expected to fail" in result.reason


@pytest.mark.parametrize("with_good_file", [False, True], ids=["alone", "beside-a-good-file"])
def test_a_performance_file_that_runs_nothing_fails(tmp_path: Path, with_good_file: bool) -> None:
    unmarked = {"tests/perf/test_unmarked.py": "def test_forgot_the_marker():\n    pass\n"}
    if with_good_file:
        unmarked[REQUIRED_FILE] = PASSING
    result = run_gate(project(tmp_path, files=unmarked))
    assert result.outcome is Outcome.FAIL
    assert "test_unmarked.py" in result.reason


def test_a_passing_test_elsewhere_does_not_satisfy_a_requirement(tmp_path: Path) -> None:
    result = run_gate(project(tmp_path, story="done", files={"tests/perf/test_other.py": PASSING}))
    assert result.outcome is Outcome.FAIL
    assert REQUIRED_FILE in result.reason


@pytest.mark.parametrize(("old", "new"), [("story: US3", "story: US33"), ("T127", "T999")])
def test_a_mistyped_requirement_fails_instead_of_never_applying(
    tmp_path: Path, old: str, new: str
) -> None:
    root = project(tmp_path)
    config = root / CONFIG
    config.write_text(config.read_text("utf-8").replace(old, new), "utf-8")
    result = run_gate(root)
    assert result.outcome is Outcome.FAIL
    assert new.rsplit(maxsplit=1)[-1] in result.reason


def test_the_repository_configuration_matches_the_task_list() -> None:
    tasks = (ROOT / "specs/001-backend-management-system/tasks.md").read_text("utf-8")
    declared: dict[str, str] = {}
    for line in tasks.splitlines():
        task = re.match(r"- \[[ xX]\] (T\d{3})\b", line)
        for target in re.findall(r"tests/perf/test_\w+\.py", line):
            if task:
                declared[target] = task.group(1)
    assert declared  # the task list does plan performance tests
    assert {r.test: r.task for r in load_requirements(ROOT)} == declared


def test_the_repository_is_currently_not_applicable() -> None:
    result = run_gate(ROOT)
    assert (result.outcome, result.exit_code) == (Outcome.NOT_APPLICABLE, 0)


def test_nightly_job_runs_the_gate_without_masking_failures() -> None:
    text = (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
    runs = [str(s.get("run", "")) for s in yaml.safe_load(text)["jobs"]["nightly"]["steps"]]
    assert any("scripts/check_performance.py" in r for r in runs)
    assert not any("pytest -m perf" in r for r in runs)
    assert any('pytest -m "not e2e_agent and not perf"' in r for r in runs)
    assert "continue-on-error" not in text
    assert "|| true" not in text
