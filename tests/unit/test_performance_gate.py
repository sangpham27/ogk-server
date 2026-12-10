"""Performance gate: milestone mode (nightly) and release mode (research R-34; NFR-014)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from scripts.check_performance import (
    CONFIG,
    MANIFEST,
    TASKS,
    Outcome,
    Requirement,
    load_requirements,
    main,
    missing_required_tests,
    run_gate,
)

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


def test_every_required_performance_test_exists_in_this_repository() -> None:
    # Holds in every repository state: before any milestone, and after tests are delivered.
    assert missing_required_tests(ROOT) == []


# --- Repository states, built from the real gate configuration, manifest, and task list ---------

REQUIREMENTS = load_requirements(ROOT)
FAILING = PASSING.replace("assert True", "assert False, 'target missed'")


def repository_at_m0(root: Path) -> Path:
    """The real files, reset to the M0 state: no story done, no performance task ticked."""
    for name in (CONFIG, MANIFEST, TASKS):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text((ROOT / name).read_text("utf-8"), "utf-8")
    manifest = (root / MANIFEST).read_text("utf-8")
    (root / MANIFEST).write_text(
        re.sub(r"(?m)^(    status:) \w+", r"\1 pending", manifest), "utf-8"
    )
    for requirement in REQUIREMENTS:
        _set_task(root, requirement.task, done=False)
    (root / "pytest.ini").write_text("[pytest]\nmarkers =\n    perf: measurements\n", "utf-8")
    return root


def _set_task(root: Path, task: str, *, done: bool) -> None:
    path = root / TASKS
    box = "X" if done else " "
    text, count = re.subn(
        rf"(?m)^- \[[ xX]\] ({task})\b", rf"- [{box}] \1", path.read_text("utf-8")
    )
    assert count == 1, task
    path.write_text(text, "utf-8")


def deliver(
    root: Path, requirement: Requirement, *, content: str = PASSING, done: bool = True
) -> None:
    target = root / requirement.test
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, "utf-8")
    _set_task(root, requirement.task, done=done)


def requirement(task: str) -> Requirement:
    return next(r for r in REQUIREMENTS if r.task == task)


def test_scenario_m0_with_nothing_required_is_not_applicable(tmp_path: Path) -> None:
    root = repository_at_m0(tmp_path)
    assert missing_required_tests(root) == []
    result = run_gate(root)
    assert (result.outcome, result.exit_code) == (Outcome.NOT_APPLICABLE, 0)


def test_scenario_t127_implemented_and_completed_passes(tmp_path: Path) -> None:
    root = repository_at_m0(tmp_path)
    deliver(root, requirement("T127"))
    assert missing_required_tests(root) == []  # the push-CI invariant stays true
    result = run_gate(root)
    assert (result.outcome, result.exit_code, result.executed) == (Outcome.PASS, 0, 1)


def test_scenario_a_missing_mandatory_test_fails(tmp_path: Path) -> None:
    root = repository_at_m0(tmp_path)
    _set_task(root, "T127", done=True)
    assert [m for m in missing_required_tests(root) if "T127" in m]
    result = run_gate(root)
    assert result.outcome is Outcome.FAIL
    assert result.exit_code != 0


def test_scenario_a_failing_mandatory_test_fails(tmp_path: Path) -> None:
    root = repository_at_m0(tmp_path)
    deliver(root, requirement("T127"), content=FAILING)
    result = run_gate(root)
    assert (result.outcome, result.exit_code) == (Outcome.FAIL, 1)


UNMARKED_EXTRA = PASSING + "\n\ndef test_without_the_marker():\n    assert False\n"
NOT_REALLY_RUN = {
    "skipped": PASSING.replace("@pytest.mark.perf", "@pytest.mark.skip\n@pytest.mark.perf"),
    "module-skipped": "import pytest\npytest.skip('x', allow_module_level=True)\n",
    "expected-failure": FAILING.replace(
        "@pytest.mark.perf", "@pytest.mark.xfail\n@pytest.mark.perf"
    ),
    "no-marker": "def test_measure():\n    pass\n",
    "one-test-without-marker": UNMARKED_EXTRA,
    "no-tests": "VALUE = 1\n",
}


@pytest.mark.parametrize("content", NOT_REALLY_RUN.values(), ids=NOT_REALLY_RUN.keys())
@pytest.mark.parametrize("mode", ["milestone", "release"])
def test_scenario_skipped_or_unexecuted_tests_fail(tmp_path: Path, mode: str, content: str) -> None:
    root = repository_at_m0(tmp_path)
    for entry in REQUIREMENTS:
        deliver(root, entry)
    deliver(root, requirement("T170"), content=content)  # beside three good files
    result = run_gate(root, mode=mode)
    assert result.outcome is Outcome.FAIL
    assert result.exit_code != 0


# --- Release mode: every listed requirement is mandatory ----------------------------------------


def test_release_never_accepts_not_applicable(tmp_path: Path) -> None:
    root = repository_at_m0(tmp_path)
    assert run_gate(root).outcome is Outcome.NOT_APPLICABLE  # milestone mode is unchanged
    result = run_gate(root, mode="release")
    assert result.outcome is Outcome.FAIL
    assert result.exit_code != 0
    for entry in REQUIREMENTS:
        assert entry.test in result.reason


def test_release_passes_only_with_every_requirement_delivered_and_passing(tmp_path: Path) -> None:
    root = repository_at_m0(tmp_path)
    for entry in REQUIREMENTS:
        deliver(root, entry)
    result = run_gate(root, mode="release")
    assert (result.outcome, result.exit_code, result.executed) == (
        Outcome.PASS,
        0,
        len(REQUIREMENTS),
    )


@pytest.mark.parametrize("absent", [r.task for r in REQUIREMENTS])
def test_release_fails_when_any_required_test_is_missing(tmp_path: Path, absent: str) -> None:
    root = repository_at_m0(tmp_path)
    for entry in REQUIREMENTS:
        deliver(root, entry)
    (root / requirement(absent).test).unlink()
    result = run_gate(root, mode="release")
    assert result.outcome is Outcome.FAIL
    assert requirement(absent).test in result.reason


def test_release_fails_while_a_performance_task_is_incomplete(tmp_path: Path) -> None:
    root = repository_at_m0(tmp_path)
    for entry in REQUIREMENTS:
        deliver(root, entry, done=entry.task != "T218")
    assert run_gate(root).outcome is Outcome.PASS  # not yet required to be ticked by a milestone
    result = run_gate(root, mode="release")
    assert result.outcome is Outcome.FAIL
    assert "T218" in result.reason
    assert "T127" not in result.reason


@pytest.mark.parametrize(
    "content",
    [FAILING, "import does_not_exist\n" + PASSING, "def broken(:\n"],
    ids=["failure", "import-error", "syntax-error"],
)
def test_release_fails_on_failures_and_errors(tmp_path: Path, content: str) -> None:
    root = repository_at_m0(tmp_path)
    for entry in REQUIREMENTS:
        deliver(root, entry)
    deliver(root, requirement("T247"), content=content)
    result = run_gate(root, mode="release")
    assert result.outcome is Outcome.FAIL
    assert result.exit_code != 0


INVALID_CONFIGURATIONS = {
    "empty-list": "required: []\n",
    "no-list": "required:\n",
    "wrong-key": "mandatory: []\n",
    "extra-field": "required:\n  - {task: T127, story: US3, test: x.py, optional: true}\n",
    "unknown-story": "required:\n  - {task: T127, story: US99, test: x.py}\n",
    "unknown-task": "required:\n  - {task: T999, story: US3, test: x.py}\n",
    "not-yaml": "required: [\n",
}


@pytest.mark.parametrize("mode", ["milestone", "release"])
@pytest.mark.parametrize(
    "config", INVALID_CONFIGURATIONS.values(), ids=INVALID_CONFIGURATIONS.keys()
)
def test_invalid_configuration_fails_in_both_modes(tmp_path: Path, mode: str, config: str) -> None:
    root = repository_at_m0(tmp_path)
    (root / CONFIG).write_text(config, "utf-8")
    result = run_gate(root, mode=mode)
    assert result.outcome is Outcome.FAIL
    assert "invalid performance gate configuration" in result.reason


@pytest.mark.parametrize("name", [CONFIG, MANIFEST, TASKS])
def test_a_missing_input_file_fails(tmp_path: Path, name: str) -> None:
    root = repository_at_m0(tmp_path)
    (root / name).unlink()
    assert run_gate(root, mode="release").outcome is Outcome.FAIL


def test_a_null_story_entry_is_a_clean_failure(tmp_path: Path) -> None:
    root = repository_at_m0(tmp_path)
    (root / MANIFEST).write_text("stories:\n  US3:\n", "utf-8")
    assert run_gate(root).outcome is Outcome.FAIL


def test_an_unknown_mode_fails_instead_of_falling_back(tmp_path: Path) -> None:
    result = run_gate(repository_at_m0(tmp_path), mode="relase")
    assert result.outcome is Outcome.FAIL


def test_command_line_exit_codes_per_mode(tmp_path: Path) -> None:
    root = str(repository_at_m0(tmp_path))
    assert main(["--root", root]) == 0
    assert main(["--root", root, "--mode", "release"]) != 0
    with pytest.raises(SystemExit) as refused:
        main(["--root", root, "--mode", "relase"])
    assert refused.value.code == 2


def test_nightly_job_runs_the_gate_without_masking_failures() -> None:
    text = (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
    runs = [str(s.get("run", "")) for s in yaml.safe_load(text)["jobs"]["nightly"]["steps"]]
    assert any("scripts/check_performance.py" in r for r in runs)
    assert not any("pytest -m perf" in r for r in runs)
    assert any('pytest -m "not e2e_agent and not perf"' in r for r in runs)
    assert "continue-on-error" not in text
    assert "|| true" not in text


def test_release_job_enforces_the_performance_gate_and_keeps_its_other_gates() -> None:
    text = (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
    workflow = yaml.safe_load(text)
    job = workflow["jobs"]["release-gate"]
    assert job["needs"] == "quality"
    assert job["if"] == "startsWith(github.ref, 'refs/tags/v')"
    # YAML reads the key `on` as True. An unfiltered push trigger includes tags.
    assert "push" in workflow[True]
    assert not workflow[True]["push"]
    runs = [str(s.get("run", "")) for s in job["steps"]]
    for required in (
        "uv sync --frozen",
        'uv run pytest -m "not perf and not e2e_agent"',
        "scripts/check_traceability.py --mode release",
        "scripts/check_performance.py --mode release",
    ):
        assert any(required in r for r in runs), required
    gate = next(s for s in job["steps"] if "check_performance" in str(s.get("run", "")))
    assert gate["run"] == "uv run python scripts/check_performance.py --mode release"
    assert "if" not in gate
    assert "continue-on-error" not in gate


def test_nightly_job_stays_in_milestone_mode() -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text("utf-8"))["jobs"]
    runs = [str(s.get("run", "")) for s in jobs["nightly"]["steps"]]
    assert "uv run python scripts/check_performance.py" in runs
