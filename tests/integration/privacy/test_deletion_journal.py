"""The deletion journal (task T182; FR-129, SC-033; research R-93; data-model.md, the deletion
journal).

``<OGK_DATA_DIR>/journal/deletions.jsonl``: one canonical-JSON line per deletion holding
identifiers, timestamps and one date only; ``seq`` taken from the file, strictly increasing
across restarts; ``append`` returns only after the line is fsynced (and the directory, when the
file is created); a torn last line is ignored and reported, any other malformed line refuses the
read; pruning rewrites the file atomically and records ``pruned_through`` on the first line.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import types
import uuid
from pathlib import Path
from typing import Any

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-129", "SC-033")]

NOW = dt.datetime(2026, 12, 15, 10, 0, 0, 123456, tzinfo=dt.UTC)
FIELDS = {
    "seq",
    "scope",
    "deletion_request_id",
    "parent_id",
    "child_id",
    "range_start",
    "range_end",
    "end_local_date",
    "created_at",
}
posix_modes = pytest.mark.skipif(sys.platform == "win32", reason="no POSIX modes on Windows")


@pytest.fixture
def j() -> types.ModuleType:
    from ogk.modules.privacy.infrastructure import journal  # noqa: PLC0415 - absent until T187

    return journal


def deletion(j: types.ModuleType, *, at: dt.datetime = NOW, **overrides: Any) -> object:
    values: dict[str, Any] = {
        "scope": "ACTIVITY",
        "deletion_request_id": uuid.uuid4(),
        "parent_id": uuid.uuid4(),
        "child_id": uuid.uuid4(),
        "range_start": at - dt.timedelta(days=2),
        "range_end": at - dt.timedelta(hours=1),
        "end_local_date": (at - dt.timedelta(hours=1)).date(),
        "created_at": at,
    }
    values.update(overrides)
    return j.NewJournalEntry(**values)


def lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_the_journal_lives_in_the_data_directory(j: types.ModuleType, tmp_path: Path) -> None:
    journal = j.DeletionJournal(tmp_path)
    assert journal.path == tmp_path / "journal" / "deletions.jsonl"
    assert not journal.path.exists()  # created by the first append, not before
    assert journal.read().entries == ()
    journal.append(deletion(j))
    assert journal.path.is_file()


def test_a_line_holds_exactly_the_documented_fields_in_canonical_json(
    j: types.ModuleType, tmp_path: Path
) -> None:
    journal = j.DeletionJournal(tmp_path)
    new = deletion(j, end_local_date=dt.date(2026, 12, 15))
    entry = journal.append(new)
    [line] = lines(journal.path)
    data = json.loads(line)
    assert set(data) == FIELDS
    assert line == json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert data["seq"] == entry.seq == 1
    assert data["scope"] == "ACTIVITY"
    assert data["deletion_request_id"] == str(new.deletion_request_id)
    assert data["created_at"] == "2026-12-15T10:00:00.123456+00:00"  # exact, UTC
    assert data["end_local_date"] == "2026-12-15"
    # Identifiers, timestamps and one date: nothing else can be written.
    assert "@" not in line


def test_an_all_data_or_child_line_keeps_its_null_bounds(
    j: types.ModuleType, tmp_path: Path
) -> None:
    journal = j.DeletionJournal(tmp_path)
    journal.append(deletion(j, scope="CHILD", range_start=None, range_end=None))
    data = json.loads(lines(journal.path)[0])
    assert (data["scope"], data["range_start"], data["range_end"]) == ("CHILD", None, None)
    assert journal.read().entries[0].range_end is None


def test_reading_returns_what_was_written(j: types.ModuleType, tmp_path: Path) -> None:
    journal = j.DeletionJournal(tmp_path)
    written = [journal.append(deletion(j)) for _ in range(3)]
    contents = journal.read()
    assert contents.entries == tuple(written)
    assert (contents.pruned_through, contents.last_seq, contents.torn) == (0, 3, False)


def test_seq_strictly_increases_across_restarts(j: types.ModuleType, tmp_path: Path) -> None:
    first = j.DeletionJournal(tmp_path)
    assert [first.append(deletion(j)).seq for _ in range(2)] == [1, 2]
    again = j.DeletionJournal(tmp_path)  # a new process
    assert again.append(deletion(j)).seq == 3
    assert [e.seq for e in again.read().entries] == [1, 2, 3]


def test_append_returns_only_after_fsync_of_the_file_and_of_a_new_directory(
    j: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        calls.append("file")
        real_fsync(fd)

    monkeypatch.setattr(j.os, "fsync", fsync)
    monkeypatch.setattr(j, "fsync_directory", lambda path: calls.append(f"dir:{path.name}"))
    journal = j.DeletionJournal(tmp_path)
    journal.append(deletion(j))
    assert calls == ["file", "dir:journal"]
    calls.clear()
    journal.append(deletion(j))
    assert calls == ["file"]  # the directory entry exists already


def test_a_torn_last_line_is_ignored_reported_and_overwritten(
    j: types.ModuleType, tmp_path: Path
) -> None:
    journal = j.DeletionJournal(tmp_path)
    journal.append(deletion(j))
    with journal.path.open("a", encoding="utf-8") as file:
        file.write('{"seq":2,"scope":"ACTI')  # a crash in the middle of a write
    contents = journal.read()
    assert ([e.seq for e in contents.entries], contents.torn, contents.last_seq) == ([1], True, 1)
    assert journal.append(deletion(j)).seq == 2
    assert [json.loads(line)["seq"] for line in lines(journal.path)] == [1, 2]
    assert journal.read().torn is False


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        '{"seq": 2}',  # fields missing
        "[]",
    ],
)
def test_a_malformed_complete_line_refuses_the_read(
    j: types.ModuleType, tmp_path: Path, bad: str
) -> None:
    journal = j.DeletionJournal(tmp_path)
    journal.append(deletion(j))
    second = json.loads(lines(journal.path)[0]) | {"seq": 2}
    with journal.path.open("a", encoding="utf-8") as file:
        file.write(bad + "\n")  # a complete line, followed by a valid one: not a torn tail
        file.write(json.dumps(second, sort_keys=True, separators=(",", ":")) + "\n")
    with pytest.raises(j.MalformedJournal) as refused:
        j.DeletionJournal(tmp_path).read()
    assert "line 2" in str(refused.value)
    assert bad not in str(refused.value)  # no content in the message
    before = journal.path.read_bytes()
    with pytest.raises(j.MalformedJournal):
        journal.append(deletion(j))  # nothing is written after a malformed line
    assert journal.path.read_bytes() == before


def test_a_sequence_that_does_not_increase_refuses_the_read(
    j: types.ModuleType, tmp_path: Path
) -> None:
    journal = j.DeletionJournal(tmp_path)
    journal.append(deletion(j))
    line = lines(journal.path)[0]
    with journal.path.open("a", encoding="utf-8") as file:
        file.write(line + "\n")  # seq 1 again
    with pytest.raises(j.MalformedJournal, match="line 2"):
        journal.read()


def test_pruning_keeps_30_days_and_records_pruned_through(
    j: types.ModuleType, tmp_path: Path
) -> None:
    journal = j.DeletionJournal(tmp_path)
    for age in (40, 31, 30, 1):
        journal.append(deletion(j, at=NOW - dt.timedelta(days=age)))
    dropped = journal.prune(NOW - dt.timedelta(days=30))
    assert dropped == 2
    contents = journal.read()
    assert [e.seq for e in contents.entries] == [3, 4]
    assert (contents.pruned_through, contents.last_seq) == (2, 4)
    assert json.loads(lines(journal.path)[0]) == {"pruned_through": 2}
    assert journal.append(deletion(j)).seq == 5
    # Pruning everything keeps the sequence going.
    assert journal.prune(NOW + dt.timedelta(days=1)) == 3
    assert journal.read().entries == ()
    assert (journal.read().pruned_through, journal.read().last_seq) == (5, 5)
    assert j.DeletionJournal(tmp_path).append(deletion(j)).seq == 6


def test_pruning_nothing_leaves_the_file_as_it_is(j: types.ModuleType, tmp_path: Path) -> None:
    journal = j.DeletionJournal(tmp_path)
    assert journal.prune(NOW) == 0  # no file: nothing to do
    assert not journal.path.exists()
    journal.append(deletion(j))
    before = journal.path.read_bytes()
    assert journal.prune(NOW - dt.timedelta(days=30)) == 0
    assert journal.path.read_bytes() == before


def test_pruning_rewrites_atomically(
    j: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = j.DeletionJournal(tmp_path)
    for age in (40, 1):
        journal.append(deletion(j, at=NOW - dt.timedelta(days=age)))
    before = journal.path.read_bytes()
    steps: list[str] = []
    real_replace, real_fsync = os.replace, os.fsync

    def fsync(fd: int) -> None:
        steps.append("fsync")
        real_fsync(fd)

    def replace(src: Any, dst: Any) -> None:
        steps.append("rename")
        assert Path(src).parent == journal.path.parent  # same directory: an atomic rename
        assert journal.path.read_bytes() == before  # the old file is intact until then
        real_replace(src, dst)

    monkeypatch.setattr(j.os, "fsync", fsync)
    monkeypatch.setattr(j.os, "replace", replace)
    monkeypatch.setattr(j, "fsync_directory", lambda path: steps.append("fsync-dir"))
    journal.prune(NOW - dt.timedelta(days=30))
    assert steps == ["fsync", "rename", "fsync-dir"]
    assert sorted(p.name for p in journal.path.parent.iterdir()) == ["deletions.jsonl"]


def test_a_failed_rewrite_keeps_the_old_file(
    j: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = j.DeletionJournal(tmp_path)
    for age in (40, 1):
        journal.append(deletion(j, at=NOW - dt.timedelta(days=age)))
    before = journal.path.read_bytes()

    def replace(src: Any, dst: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(j.os, "replace", replace)
    with pytest.raises(OSError, match="disk full"):
        journal.prune(NOW - dt.timedelta(days=30))
    assert journal.path.read_bytes() == before
    assert sorted(p.name for p in journal.path.parent.iterdir()) == ["deletions.jsonl"]


@posix_modes
def test_the_directory_is_0700_and_the_file_0600(j: types.ModuleType, tmp_path: Path) -> None:
    journal = j.DeletionJournal(tmp_path)
    journal.append(deletion(j))
    assert journal.path.parent.stat().st_mode & 0o777 == 0o700
    assert journal.path.stat().st_mode & 0o777 == 0o600
    journal.prune(NOW + dt.timedelta(days=1))
    assert journal.path.stat().st_mode & 0o777 == 0o600  # the rewritten file too
