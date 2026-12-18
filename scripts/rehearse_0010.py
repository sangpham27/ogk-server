"""The migration 0010 checks of the VPS rehearsal (docs/deployment/vps.md, "Updating to a new
release"; task T444; analysis M3). Run it **only on the rehearsal copy**, with the new release's
Python, after the copy was upgraded to 0010:

    $RUN /opt/ogk/releases/$REV/venv/bin/python /opt/ogk/releases/$REV/scripts/rehearse_0010.py

It prints the ``sqlite_version`` of that interpreter's ``sqlite3`` module (the one the release
runs with, not the sqlite3 CLI), sets ``PRAGMA foreign_keys=ON``, takes a real parent, child and
device from the copy and, inside one transaction that is **rolled back**, inserts a request and
grants to check the ``remote_commands.child_request_id`` column, its partial unique index (a
second link refused), its CHECK (a link on a non-grant refused) and its foreign key's SET NULL
(deleting the request clears the link). Then ``integrity_check`` and ``foreign_key_check``.

Counts and verdicts only: no id, name, address or content. Exit status 0 only when every check
passed. The database path comes from ``OGK_DATABASE_PATH`` (the rehearsal's second
``EnvironmentFile``) or the first argument.

**It refuses the live database** (exit 2, before opening anything): any path that resolves into
the live data directory ``/var/lib/ogk`` (the live database ``/var/lib/ogk/ogk.sqlite3``
included), and any database that has no rehearsal env file next to it naming it: vps.md step a)
writes ``rehearsal.env`` beside the copy, and a database without one is not a rehearsal copy.
"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any

ISO = "%Y-%m-%dT%H:%M:%S.%fZ"
LIVE_DATA_DIR = Path("/var/lib/ogk")  # the service's data directory (vps.md step 3)
ENV_FILE = "rehearsal.env"  # written beside the copy by vps.md step a)
REFUSED = 2
INDEX = "uq_remote_commands_child_request_id"
LIVE_DEVICE = (
    "SELECT d.parent_id, d.child_id, d.id FROM devices d"
    " JOIN children c ON c.id = d.child_id AND c.parent_id = d.parent_id LIMIT 1"
)


def _insert(db: sqlite3.Connection, table: str, row: dict[str, Any]) -> None:
    names, marks = ", ".join(row), ", ".join("?" * len(row))
    db.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(row.values()))  # noqa: S608 - fixed names


def _command(
    db: sqlite3.Connection, parent_id: str, device_id: str, kind: str, link: str | None
) -> dict[str, Any]:
    now = dt.datetime.now(dt.UTC)
    seq = db.execute(
        "SELECT coalesce(max(seq), 0) + 1 FROM remote_commands WHERE device_id = ?", (device_id,)
    ).fetchone()[0]
    return {
        "id": str(uuid.uuid4()),
        "parent_id": parent_id,
        "device_id": device_id,
        "type": kind,
        "grant_minutes": 15 if kind == "GRANT_EXTRA_TIME" else None,
        "seq": seq,
        "status": "PENDING",
        "origin": "CHILD_REQUEST" if kind == "GRANT_EXTRA_TIME" else "PARENT",
        "issued_by_user_id": None if kind == "GRANT_EXTRA_TIME" else parent_id,
        "created_at": now.strftime(ISO),
        "expires_at": (now + dt.timedelta(hours=1)).strftime(ISO),
        "child_request_id": link,
    }


def _refused(db: sqlite3.Connection, row: dict[str, Any]) -> bool:
    try:
        _insert(db, "remote_commands", row)
    except sqlite3.IntegrityError:
        return True
    return False


def _checks(db: sqlite3.Connection, parent_id: str, child_id: str, device_id: str) -> list[bool]:
    request_id = str(uuid.uuid4())
    _insert(
        db,
        "child_requests",
        {
            "id": request_id,
            "parent_id": parent_id,
            "child_id": child_id,
            "device_id": device_id,
            "type": "ADDITIONAL_TIME",
            "status": "PENDING",
            "created_at": dt.datetime.now(dt.UTC).strftime(ISO),
        },
    )
    grant = _command(db, parent_id, device_id, "GRANT_EXTRA_TIME", request_id)
    _insert(db, "remote_commands", grant)
    linked = db.execute(
        "SELECT child_request_id FROM remote_commands WHERE id = ?", (grant["id"],)
    ).fetchone()[0]
    results = [
        linked == request_id,
        _refused(db, _command(db, parent_id, device_id, "GRANT_EXTRA_TIME", request_id)),
        _refused(db, _command(db, parent_id, device_id, "LOCK", request_id)),
    ]
    db.execute("DELETE FROM child_requests WHERE id = ?", (request_id,))
    cleared = db.execute(
        "SELECT child_request_id IS NULL FROM remote_commands WHERE id = ?", (grant["id"],)
    ).fetchone()[0]
    return [*results, cleared == 1]


LABELS = (
    "a grant takes the request's link",
    "a second grant for the request is refused (unique index)",
    "a link on a LOCK is refused (CHECK)",
    "deleting the request sets the grant's link NULL",
)


def _count(db: sqlite3.Connection, table: str) -> int:
    return int(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])  # noqa: S608 - fixed names


def _named(env_file: Path) -> Path | None:
    """The ``OGK_DATABASE_PATH`` an env file names, resolved."""
    for line in env_file.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "OGK_DATABASE_PATH" and value.strip():
            return Path(value.strip()).resolve()
    return None


def _forms(path: str | Path) -> set[Path]:
    """The lexical form (``..`` collapsed without asking the file system) and the resolved
    form (links followed). A path is in the live directory if either form says so."""
    return {Path(os.path.normpath(os.path.abspath(path))), Path(path).resolve()}


def live_refusal(path: str, live_dir: Path = LIVE_DATA_DIR) -> str | None:
    """Checked first, before any existence or env-file check: a path into the live data
    directory is refused whether or not it can be opened."""
    for form in _forms(path):
        if any(form.is_relative_to(live) for live in _forms(live_dir)):
            return f"{form.name} is in the live data directory; run this on the rehearsal copy only"
    return None


def refusal(path: Path, live_dir: Path = LIVE_DATA_DIR) -> str | None:
    """Why ``path`` must not be checked, or ``None`` for a rehearsal copy."""
    live = live_refusal(str(path), live_dir)
    if live is not None:
        return live
    database = path.resolve()
    env_file = database.parent / ENV_FILE
    if not env_file.is_file():
        return f"no {ENV_FILE} beside the database: not a rehearsal copy (vps.md step a)"
    if _named(env_file) != database:
        return f"{ENV_FILE} beside the database names another database: not this rehearsal copy"
    return None


def main(argv: list[str] | None = None, *, live_dir: Path = LIVE_DATA_DIR) -> int:
    args = sys.argv[1:] if argv is None else argv
    path = args[0] if args else os.environ.get("OGK_DATABASE_PATH", "")
    live = live_refusal(path, live_dir) if path else None
    if live is not None:  # first: before the path is even looked up
        print(f"[REFUSED] {live}")
        return REFUSED
    if not path or not Path(path).is_file():
        print("[FAIL] no database (OGK_DATABASE_PATH or the first argument)")
        return 1
    refused = refusal(Path(path), live_dir)
    if refused is not None:
        print(f"[REFUSED] {refused}")
        return REFUSED
    print(f"sqlite_version {sqlite3.sqlite_version}")
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        print(f"foreign_keys {db.execute('PRAGMA foreign_keys').fetchone()[0]}")
        column = any(
            r[1] == "child_request_id" for r in db.execute("PRAGMA table_info(remote_commands)")
        )
        index = db.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'index' AND name = ?", (INDEX,)
        ).fetchone()[0]
        if not column or not index:
            print(f"[FAIL] remote_commands.child_request_id {int(column)}, {INDEX} {index}")
            return 1
        found = db.execute(LIVE_DEVICE).fetchone()
        if found is None:
            print("[FAIL] no device of a live child on the copy")
            return 1
        requests, commands = _count(db, "child_requests"), _count(db, "remote_commands")
        db.execute("BEGIN IMMEDIATE")
        try:
            results = _checks(db, *(str(v) for v in found))
        finally:
            db.execute("ROLLBACK")
        for label, ok in zip(LABELS, results, strict=True):
            print(f"[{'PASS' if ok else 'FAIL'}] {label}")
        after = _count(db, "child_requests")
        added = _count(db, "remote_commands") - commands
        print(f"rolled back: requests {after} commands +{added}")
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        broken = len(db.execute("PRAGMA foreign_key_check").fetchall())
        print(f"integrity {integrity}")
        print(f"foreign_key_check {broken}")
    finally:
        db.close()
    ok = all(results) and after == requests and added == 0 and integrity == "ok" and broken == 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
