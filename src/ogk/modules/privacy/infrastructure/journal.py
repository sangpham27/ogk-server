"""The deletion journal (FR-129; research R-93; data-model.md, the deletion journal).

``<OGK_DATA_DIR>/journal/deletions.jsonl``, outside the database so a restored backup cannot roll
it back. One canonical-JSON line per deletion with identifiers, timestamps and one date only;
after pruning the first line is ``{"pruned_through": N}``. ``seq`` comes from the file, never
from the database, so a restored database cannot reuse a number.

Only privacy writes it. Writes run under a process lock (one instance per data directory is
guaranteed by the instance lock, R-02). ``append`` returns only after the line is fsynced (and
the directory when the file is created). A crash in the middle of a write leaves a last line
without its newline: it is ignored, reported (``torn``) and overwritten by the next append. Any
other malformed line refuses the read, so the start-up replay refuses to start (R-93 step 1).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DIRECTORY = "journal"
FILE = "deletions.jsonl"
FIELDS = (
    "seq",
    "scope",
    "deletion_request_id",
    "parent_id",
    "child_id",
    "range_start",
    "range_end",
    "end_local_date",
    "created_at",
)
SCOPES = ("ACTIVITY", "CHILD")


class MalformedJournal(Exception):
    """A complete line that is not a valid entry; the message names the line, never its text."""


@dataclass(frozen=True, slots=True)
class NewJournalEntry:
    scope: str
    deletion_request_id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    range_start: dt.datetime | None
    range_end: dt.datetime | None
    end_local_date: dt.date
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class JournalEntry:
    seq: int
    scope: str
    deletion_request_id: uuid.UUID
    parent_id: uuid.UUID
    child_id: uuid.UUID
    range_start: dt.datetime | None
    range_end: dt.datetime | None
    end_local_date: dt.date
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class JournalContents:
    entries: tuple[JournalEntry, ...]
    pruned_through: int
    last_seq: int
    torn: bool


def fsync_directory(path: Path) -> None:
    """Make a new or renamed directory entry durable (POSIX; Windows has no directory fsync)."""
    if os.name == "nt":  # pragma: no cover - platform branch
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


# ----------------------------------------------------------------------------- encoding
def _ts(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    if value.utcoffset() is None:
        raise ValueError("naive datetimes are not allowed")
    return value.astimezone(dt.UTC).isoformat()


def _canonical(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _encode(entry: JournalEntry) -> str:
    return _canonical(
        {
            "seq": entry.seq,
            "scope": entry.scope,
            "deletion_request_id": str(entry.deletion_request_id),
            "parent_id": str(entry.parent_id),
            "child_id": str(entry.child_id),
            "range_start": _ts(entry.range_start),
            "range_end": _ts(entry.range_end),
            "end_local_date": entry.end_local_date.isoformat(),
            "created_at": _ts(entry.created_at),
        }
    )


def _parse_ts(value: Any, *, optional: bool) -> dt.datetime | None:
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise TypeError
    parsed = dt.datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError
    return parsed.astimezone(dt.UTC)


def _decode(data: Any) -> JournalEntry:
    if not isinstance(data, dict) or set(data) != set(FIELDS):
        raise ValueError
    seq = data["seq"]
    if type(seq) is not int or seq < 1 or data["scope"] not in SCOPES:
        raise ValueError
    created_at = _parse_ts(data["created_at"], optional=False)
    assert created_at is not None
    return JournalEntry(
        seq=seq,
        scope=data["scope"],
        deletion_request_id=uuid.UUID(data["deletion_request_id"]),
        parent_id=uuid.UUID(data["parent_id"]),
        child_id=uuid.UUID(data["child_id"]),
        range_start=_parse_ts(data["range_start"], optional=True),
        range_end=_parse_ts(data["range_end"], optional=True),
        end_local_date=dt.date.fromisoformat(data["end_local_date"]),
        created_at=created_at,
    )


# ----------------------------------------------------------------------------- journal
class DeletionJournal:
    def __init__(self, data_dir: Path) -> None:
        self._directory = data_dir / DIRECTORY
        self._path = self._directory / FILE
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def read(self) -> JournalContents:
        with self._lock:
            contents, _ = self._read()
            return contents

    def append(self, new: NewJournalEntry) -> JournalEntry:
        """Write the next entry; returns once the line is on disk."""
        with self._lock:
            contents, complete_bytes = self._read()
            entry = JournalEntry(seq=contents.last_seq + 1, **_fields(new))
            line = (_encode(entry) + "\n").encode("ascii")
            created = not self._path.exists()
            if created:
                self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
                _restrict(self._directory, 0o700)
            fd = os.open(self._path, os.O_WRONLY | os.O_CREAT | _BINARY, 0o600)
            try:
                if contents.torn:
                    os.ftruncate(fd, complete_bytes)  # drop the torn tail of a crash
                os.lseek(fd, 0, os.SEEK_END)
                os.write(fd, line)
                os.fsync(fd)
            finally:
                os.close(fd)
            if created:
                _restrict(self._path, 0o600)
                fsync_directory(self._directory)
            return entry

    def prune(self, cutoff: dt.datetime) -> int:
        """Drop the entries created before ``cutoff``; returns how many were dropped."""
        with self._lock:
            if not self._path.exists():
                return 0
            contents, _ = self._read()
            kept = [e for e in contents.entries if e.created_at >= cutoff]
            dropped = [e for e in contents.entries if e.created_at < cutoff]
            if not dropped:
                return 0
            pruned_through = max(contents.pruned_through, *(e.seq for e in dropped))
            self._rewrite(pruned_through, kept)
            return len(dropped)

    # ------------------------------------------------------------------------- internals
    def _read(self) -> tuple[JournalContents, int]:
        """The contents and the byte length of the complete lines."""
        if not self._path.exists():
            return JournalContents((), 0, 0, torn=False), 0
        raw = self._path.read_bytes()
        complete_bytes = raw.rfind(b"\n") + 1
        torn = complete_bytes < len(raw)
        pruned_through = 0
        last = 0
        entries: list[JournalEntry] = []
        for number, line in enumerate(raw[:complete_bytes].split(b"\n")[:-1], start=1):
            try:
                data = json.loads(line)
                if number == 1 and isinstance(data, dict) and set(data) == {"pruned_through"}:
                    pruned_through = data["pruned_through"]
                    if type(pruned_through) is not int or pruned_through < 0:
                        raise ValueError
                    last = pruned_through
                    continue
                entry = _decode(data)
            except (ValueError, TypeError, KeyError, AttributeError):
                # ``from None``: the parser's message may quote the line's text.
                raise MalformedJournal(f"deletion journal: line {number} is malformed") from None
            if entry.seq <= last:
                raise MalformedJournal(f"deletion journal: line {number} does not increase seq")
            last = entry.seq
            entries.append(entry)
        return JournalContents(tuple(entries), pruned_through, last, torn), complete_bytes

    def _rewrite(self, pruned_through: int, entries: Iterable[JournalEntry]) -> None:
        body = _canonical({"pruned_through": pruned_through}) + "\n"
        body += "".join(_encode(e) + "\n" for e in entries)
        temporary = self._directory / f".{FILE}.{uuid.uuid4().hex}.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY, 0o600)
        try:
            try:
                os.write(fd, body.encode("ascii"))
                os.fsync(fd)
            finally:
                os.close(fd)
            _restrict(temporary, 0o600)
            os.replace(temporary, self._path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        fsync_directory(self._directory)


_BINARY = getattr(os, "O_BINARY", 0)


def _fields(new: NewJournalEntry) -> dict[str, Any]:
    return {name: getattr(new, name) for name in FIELDS if name != "seq"}


def _restrict(path: Path, mode: int) -> None:
    """The documented mode where the platform supports it (the umask may have narrowed it)."""
    if os.name != "nt":  # pragma: no branch - platform branch
        path.chmod(mode)
