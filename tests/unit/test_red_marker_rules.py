"""Red markers are allowed only for the story in progress, and each names its GREEN task.

The rules (approved 2026-12-07, User Story 3 group a), checked by ``scripts/check_gates.py``:

- at most one story in tests/traceability/manifest.yml is ``in_progress``;
- a red marker may name only that story; a story cannot be ``done`` while a marker for it remains;
- each marker names the open task in tasks.md that will turn it green (``task="Tnnn"``);
- a red test is a strict expected failure: an unexpected pass fails the run (tests/conftest.py).
"""

from __future__ import annotations

from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
from scripts import check_gates

from tests import conftest as root_conftest

pytestmark = pytest.mark.unit

MARKED = '@pytest.mark.red(story="{story}", task="{task}")\ndef test_x() -> None: ...\n'


def make_root(
    tmp_path: Path,
    *,
    statuses: dict[str, str],
    tasks: dict[str, bool],
    tests: dict[str, str],
) -> Path:
    """A repository with a manifest, a task list (id -> ticked) and test files."""
    manifest = tmp_path / "tests" / "traceability" / "manifest.yml"
    manifest.parent.mkdir(parents=True)
    lines = ["stories:"]
    for story, status in statuses.items():
        lines += [f"  {story}:", f"    status: {status}", "    requirements: []"]
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    task_list = tmp_path / "specs" / "001-backend-management-system" / "tasks.md"
    task_list.parent.mkdir(parents=True)
    task_list.write_text(
        "".join(
            f"- [{'X' if ticked else ' '}] {task} [US3] Something. ~1h\n"
            for task, ticked in tasks.items()
        ),
        encoding="utf-8",
    )
    for name, text in tests.items():
        (tmp_path / "tests" / name).write_text(text, encoding="utf-8")
    return tmp_path


def problems(tmp_path: Path, **kwargs: Any) -> list[str]:
    return check_gates.red_marker_problems(make_root(tmp_path, **kwargs))


IN_PROGRESS = {"US2": "done", "US3": "in_progress", "US4": "pending"}
FUNCTION = dedent(
    """\
    def test_x() -> None: ...
    """
)


# ----------------------------------------------------------------------------- allowed
def test_no_marker_is_always_fine(tmp_path: Path) -> None:
    assert problems(tmp_path, statuses=IN_PROGRESS, tasks={}, tests={}) == []


def test_a_marker_for_the_story_in_progress_naming_an_open_task_is_allowed(
    tmp_path: Path,
) -> None:
    tests = {"test_a.py": MARKED.format(story="US3", task="T326")}
    assert problems(tmp_path, statuses=IN_PROGRESS, tasks={"T326": False}, tests=tests) == []


def test_the_module_level_form_is_read_too(tmp_path: Path) -> None:
    tests = {"test_a.py": 'pytestmark.append(pytest.mark.red(story="US4", task="T326"))\n'}
    found = problems(tmp_path, statuses=IN_PROGRESS, tasks={"T326": False}, tests=tests)
    assert len(found) == 1
    assert "US4" in found[0]


# ----------------------------------------------------------------------------- refused
def test_at_most_one_story_may_be_in_progress(tmp_path: Path) -> None:
    statuses = {"US3": "in_progress", "US4": "in_progress"}
    found = problems(tmp_path, statuses=statuses, tasks={}, tests={})
    assert len(found) == 1
    assert "in_progress" in found[0]
    assert "US3" in found[0]
    assert "US4" in found[0]


def test_a_marker_for_a_pending_story_is_refused(tmp_path: Path) -> None:
    tests = {"test_a.py": MARKED.format(story="US4", task="T326")}
    (found,) = problems(tmp_path, statuses=IN_PROGRESS, tasks={"T326": False}, tests=tests)
    assert "test_a.py:1" in found
    assert "US4" in found
    assert "pending" in found


def test_a_story_cannot_be_done_while_its_marker_remains(tmp_path: Path) -> None:
    tests = {"test_a.py": MARKED.format(story="US2", task="T326")}
    (found,) = problems(tmp_path, statuses=IN_PROGRESS, tasks={"T326": False}, tests=tests)
    assert "US2" in found
    assert "done" in found


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('@pytest.mark.red(story="US3")\n', "names no task"),
        ('@pytest.mark.red(task="T326")\n', "names no story"),
        ('@pytest.mark.red("US3")\n', "names no story"),
    ],
)
def test_a_marker_must_name_its_story_and_task(tmp_path: Path, line: str, expected: str) -> None:
    tests = {"test_a.py": line + FUNCTION}
    found = problems(tmp_path, statuses=IN_PROGRESS, tasks={"T326": False}, tests=tests)
    assert any(expected in p for p in found), found


def test_a_marker_naming_an_unknown_task_is_refused(tmp_path: Path) -> None:
    tests = {"test_a.py": MARKED.format(story="US3", task="T999")}
    (found,) = problems(tmp_path, statuses=IN_PROGRESS, tasks={"T326": False}, tests=tests)
    assert "T999" in found
    assert "not in tasks.md" in found


def test_a_marker_naming_a_ticked_task_is_refused(tmp_path: Path) -> None:
    """The task that should have turned it green is done, yet the test is still red."""
    tests = {"test_a.py": MARKED.format(story="US3", task="T326")}
    (found,) = problems(tmp_path, statuses=IN_PROGRESS, tasks={"T326": True}, tests=tests)
    assert "T326" in found
    assert "ticked" in found


NO_TASK = 'names no task (task="Tnnn") to turn it green'


def test_a_marker_split_over_several_lines_is_still_checked(tmp_path: Path) -> None:
    source = dedent(
        """\
        @pytest.mark.red(
            story="US3",
        )
        def test_x() -> None: ...
        """
    )
    found = problems(
        tmp_path, statuses=IN_PROGRESS, tasks={"T326": False}, tests={"test_a.py": source}
    )
    assert found == [f"tests/test_a.py:1: {NO_TASK}"]


def test_a_marker_inside_a_module_level_list_is_checked(tmp_path: Path) -> None:
    source = dedent(
        """\
        pytestmark = [
            pytest.mark.unit,
            pytest.mark.red(
                story="US4",
                task="T326",
            ),
        ]
        """
    )
    found = problems(
        tmp_path, statuses=IN_PROGRESS, tasks={"T326": False}, tests={"test_a.py": source}
    )
    assert len(found) == 1
    assert found[0].startswith("tests/test_a.py:3: US4 is pending")


def test_a_marker_named_by_an_alias_or_a_bare_import_is_checked(tmp_path: Path) -> None:
    source = dedent(
        """\
        from pytest import mark


        @mark.red(story="US3")
        def test_x() -> None: ...
        """
    )
    found = problems(
        tmp_path, statuses=IN_PROGRESS, tasks={"T326": False}, tests={"test_a.py": source}
    )
    assert found == [f"tests/test_a.py:4: {NO_TASK}"]


def test_text_that_only_mentions_a_marker_is_ignored(tmp_path: Path) -> None:
    source = dedent(
        '''\
        """How to mark a test:

        @pytest.mark.red(story="US9")
        """
        '''
    )
    assert problems(tmp_path, statuses=IN_PROGRESS, tasks={}, tests={"test_a.py": source}) == []


def test_the_gate_fails_on_any_problem(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(check_gates, "red_marker_problems", lambda: ["tests/x.py:1: broken"])
    assert check_gates.main(["--quick"], runner=lambda argv, env: 0) == 1
    out = capsys.readouterr().out
    assert "tests/x.py:1: broken" in out
    assert "FAILED: red markers" in out


def test_the_repository_follows_the_rules() -> None:
    assert check_gates.red_marker_problems() == []


# ----------------------------------------------------------------------------- strict at run time
class FakeItem:
    def __init__(self, **red: str) -> None:
        self.nodeid = "tests/test_a.py::test_x"
        # A marker object for the collection hook, not a marker on a test: built by name so the
        # red-marker gate does not count it.
        self._markers = [getattr(pytest.mark, "red")(**red).mark]  # noqa: B009
        self.added: list[Any] = []

    def iter_markers(self, name: str) -> list[Any]:
        return [m for m in self._markers if m.name == name]

    def get_closest_marker(self, name: str) -> Any:
        found = self.iter_markers(name)
        return found[0] if found else None

    def add_marker(self, marker: Any) -> None:
        self.added.append(marker)


def test_a_red_test_is_a_strict_expected_failure() -> None:
    item = FakeItem(story="US3", task="T326")
    root_conftest.pytest_collection_modifyitems(None, [item])  # type: ignore[arg-type, list-item]
    (xfail,) = item.added
    assert xfail.mark.name == "xfail"
    assert xfail.mark.kwargs["strict"] is True
    assert "T326" in xfail.mark.kwargs["reason"]


def test_a_red_test_without_its_task_is_a_collection_error() -> None:
    with pytest.raises(pytest.UsageError, match="task"):
        root_conftest.pytest_collection_modifyitems(None, [FakeItem(story="US3")])  # type: ignore[arg-type, list-item]
