"""Migration ``0010_child_requests`` (tasks T429, T431; data-model.md §3.8 and §3.7; research R-98).

On throwaway databases only (the VPS never downgrades; it rolls back by restoring a backup):

- from 0009 the upgrade creates ``child_requests`` with exactly the columns, CHECKs, foreign keys,
  unique keys and indexes of data-model.md §3.8 (no ``version`` column, analysis L4);
- the CHECKs refuse an unknown type or status, a domain on ``ADDITIONAL_TIME`` or none on
  ``BLOCKED_SITE``, a pending request with a decision time or a decided one without it, a decider
  on an expired or pending request, and a note that is empty, longer than 200 characters or on a
  request no parent decided; the partial unique key refuses a second ``(device_id,
  idempotency_key)``;
- ``remote_commands.child_request_id`` is added **without rebuilding** ``remote_commands`` (its
  rows, indexes and the rest of its definition are kept): every existing command has a NULL link;
  ``uq_remote_commands_child_request_id`` refuses a second command for one request;
  ``ck_remote_commands_child_request`` refuses a link on a command that is not a
  ``CHILD_REQUEST`` ``GRANT_EXTRA_TIME``; an unknown request is refused; deleting the request sets
  the link NULL;
- ``household_audit_records`` is rebuilt so its action CHECK accepts ``CHILD_REQUEST_APPROVED``
  and ``CHILD_REQUEST_REJECTED``: every row keeps every value and its order, each chain still
  verifies, every constraint name is kept and both append-only triggers are re-created; 0010 sets
  no PRAGMA, and ``foreign_key_check`` and ``integrity_check`` are clean after the upgrade and the
  downgrade; ``policy_audit_records`` is untouched;
- a second upgrade is a no-op; the downgrade to 0009 on a database without requests drops the
  index, the column and the table and restores the exact 0009 schema; it refuses, changing
  nothing, while a request row (and so any link) or a record with either new action exists;
- the migration imports nothing from ``ogk`` but the column types.

The red run (before T431) fails on ``migrate(path, "0010")`` alone, so it never executes 0010.
"""

from __future__ import annotations

import ast
import datetime as dt
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest

from ogk.platform.config import Settings
from ogk.platform.security.cipher import FieldCipher
from tests._support.db import downgrade, migrate
from tests.integration.platform.test_migration_0003 import (
    ISO,
    connect,
    revision,
    schema_objects,
    security_rows,
    table_sql,
    verify_all_chains,
)
from tests.integration.platform.test_migration_0008 import (
    COMMAND_COLUMNS,
    HOUSEHOLD,
    POLICY_AUDIT,
    append_record,
    check_names,
    clean_database,
    household_values,
    insert_command,
    referencing_household,
    triggers,
)
from tests.integration.platform.test_migration_0009 import (
    CREATED,
    a_child,
    at_0007,
    at_0008,
    at_0009,
    cipher,
    columns_of,
    foreign_keys,
    indexes,
    insert,
)

__all__ = ["at_0007", "at_0008", "at_0009", "cipher"]  # fixtures shared with earlier tests

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-063", "FR-064", "FR-065", "FR-066", "FR-134", "FR-135"),
]

ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "migrations" / "versions" / "0010_child_requests.py"
REQUESTS = "child_requests"
COMMANDS = "remote_commands"
NEW_ACTIONS = ("CHILD_REQUEST_APPROVED", "CHILD_REQUEST_REJECTED")

# data-model.md §3.8: column -> (declared type, NOT NULL).
REQUEST_COLUMNS = {
    "id": ("VARCHAR(36)", True),
    "parent_id": ("VARCHAR(36)", True),
    "child_id": ("VARCHAR(36)", True),
    "device_id": ("VARCHAR(36)", True),
    "type": ("TEXT", True),
    "domain": ("VARCHAR(253)", False),
    "status": ("TEXT", True),
    "created_at": ("VARCHAR(27)", True),
    "decided_by_user_id": ("VARCHAR(36)", False),
    "decided_at": ("VARCHAR(27)", False),
    "decision_note": ("TEXT", False),
    "idempotency_key": ("VARCHAR(36)", False),
    "request_hash": ("BLOB", False),
}
LATER = (CREATED + dt.timedelta(minutes=5)).strftime(ISO)


# ----------------------------------------------------------------------------- fixtures
@pytest.fixture
def at_0010(at_0009: Path) -> Path:
    migrate(at_0009, "0010")
    return at_0009


# ----------------------------------------------------------------------------- helpers
def insert_request(path: Path, **overrides: Any) -> str:
    """A raw request row; a pending ``ADDITIONAL_TIME`` request unless changed."""
    parent_id, child_id, device_id = a_child(path)
    row: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "parent_id": parent_id,
        "child_id": child_id,
        "device_id": device_id,
        "type": "ADDITIONAL_TIME",
        "domain": None,
        "status": "PENDING",
        "created_at": CREATED.strftime(ISO),
        "decided_by_user_id": None,
        "decided_at": None,
        "decision_note": None,
        "idempotency_key": None,
        "request_hash": None,
    }
    row.update(overrides)
    insert(path, REQUESTS, row)
    return str(row["id"])


def decided(status: str, **overrides: Any) -> dict[str, Any]:
    """The fields of a decided request (by the parent unless ``EXPIRED``)."""
    fields: dict[str, Any] = {"status": status, "decided_at": LATER}
    fields.update(overrides)
    return fields


def grant_for(path: Path, request_id: str | None, **overrides: Any) -> None:
    """A raw ``GRANT_EXTRA_TIME`` command linked to ``request_id``."""
    created = CREATED + dt.timedelta(minutes=1)
    fields: dict[str, Any] = {
        "type": "GRANT_EXTRA_TIME",
        "grant_minutes": 15,
        "origin": "CHILD_REQUEST",
        "issued_by_user_id": None,
        "created_at": created.strftime(ISO),
        "expires_at": (created + dt.timedelta(hours=1)).strftime(ISO),
        "child_request_id": request_id,
    }
    fields.update(overrides)
    insert_command(path, **fields)


def links(path: Path) -> list[Any]:
    with connect(path) as db:
        query = f"SELECT child_request_id FROM {COMMANDS} ORDER BY rowid"  # noqa: S608
        return [r[0] for r in db.execute(query)]


def command_rows(path: Path) -> list[tuple[Any, ...]]:
    """Every command row without the new column, in storage order (with its rowid)."""
    names = ", ".join(COMMAND_COLUMNS)
    with connect(path) as db:
        query = f"SELECT rowid, {names} FROM {COMMANDS} ORDER BY rowid"  # noqa: S608
        return [tuple(r) for r in db.execute(query)]


def request_count(path: Path) -> int:
    with connect(path) as db:
        return int(db.execute(f"SELECT count(*) FROM {REQUESTS}").fetchone()[0])  # noqa: S608


def decision_record(path: Path, cipher: FieldCipher, action: str) -> None:
    parent_id, child_id, _ = a_child(path)
    with connect(path) as db:
        append_record(
            db,
            cipher,
            parent_id,
            action,
            "CHILD",
            target_id=child_id,
            new_value={"request_id": str(uuid.uuid4()), "type": "BLOCKED_SITE", "command_id": None},
        )


# What ``ADD COLUMN`` inserts into the stored ``CREATE TABLE`` text: SQLite places the column
# definition after the last column, before the table constraints.
ADDED_COLUMN = (
    "child_request_id VARCHAR(36)"
    " CONSTRAINT fk_remote_commands_child_request_id_child_requests"
    " REFERENCES child_requests (id) ON DELETE SET NULL"
    " CONSTRAINT ck_remote_commands_child_request CHECK (child_request_id IS NULL"
    " OR (origin = 'CHILD_REQUEST' AND type = 'GRANT_EXTRA_TIME')), "
)


# ----------------------------------------------------------------------------- child_requests
def test_the_upgrade_creates_child_requests_as_documented(at_0010: Path) -> None:
    assert revision(at_0010) == "0010"
    assert columns_of(at_0010, REQUESTS) == REQUEST_COLUMNS
    assert foreign_keys(at_0010, REQUESTS) == {
        ("child_id", "children", "CASCADE"),
        ("parent_id", "children", "CASCADE"),
        ("device_id", "devices", "CASCADE"),
        ("decided_by_user_id", "users", "SET NULL"),
    }
    found = indexes(at_0010, REQUESTS)
    assert found["uq_child_requests_device_id_idempotency_key"].endswith(
        "(device_id, idempotency_key) WHERE idempotency_key IS NOT NULL"
    )
    assert "UNIQUE" in found["uq_child_requests_device_id_idempotency_key"]
    assert found["ix_child_requests_child_id_created_at"].endswith("(child_id, created_at)")
    assert found["ix_child_requests_parent_id_status_created_at"].endswith(
        "(parent_id, status, created_at)"
    )
    assert found["ix_child_requests_pending_cap"].endswith(
        "(device_id, type) WHERE status = 'PENDING'"
    )
    assert found["ix_child_requests_pending"].endswith("(created_at) WHERE status = 'PENDING'")
    assert request_count(at_0010) == 0


def test_valid_requests_of_every_shape_are_accepted(at_0010: Path) -> None:
    parent_id, _, _ = a_child(at_0010)
    insert_request(at_0010, idempotency_key=str(uuid.uuid4()), request_hash=b"\x01" * 32)
    insert_request(at_0010)  # two requests without a key
    insert_request(at_0010, type="BLOCKED_SITE", domain="youtube.com")
    insert_request(at_0010, **decided("APPROVED", decided_by_user_id=parent_id, decision_note="ok"))
    insert_request(at_0010, **decided("REJECTED", decided_by_user_id=parent_id))
    insert_request(at_0010, **decided("REJECTED", decision_note="x" * 200))
    insert_request(at_0010, **decided("EXPIRED"))
    assert request_count(at_0010) == 7


@pytest.mark.parametrize(
    "overrides",
    [
        {"type": "LOCK"},
        {"status": "CANCELLED"},
        {"domain": "youtube.com"},  # ADDITIONAL_TIME with a domain
        {"type": "BLOCKED_SITE"},  # BLOCKED_SITE without one
        {"decided_at": LATER},  # pending with a decision time
        {"status": "APPROVED"},  # decided without one
        {"status": "EXPIRED"},
        decided("EXPIRED", decided_by_user_id="parent"),  # an expiry has no decider
        {"decision_note": "ok"},  # a note on a pending request
        decided("EXPIRED", decision_note="ok"),  # and on an expired one
        decided("REJECTED", decision_note=""),
        decided("REJECTED", decision_note="x" * 201),
    ],
)
def test_the_checks_refuse_what_the_model_forbids(at_0010: Path, overrides: dict[str, Any]) -> None:
    if overrides.get("decided_by_user_id") == "parent":
        overrides = {**overrides, "decided_by_user_id": a_child(at_0010)[0]}
    with pytest.raises(sqlite3.IntegrityError):
        insert_request(at_0010, **overrides)


def test_a_key_is_unique_per_device(at_0010: Path) -> None:
    key = str(uuid.uuid4())
    insert_request(at_0010, idempotency_key=key)
    with pytest.raises(sqlite3.IntegrityError):
        insert_request(at_0010, idempotency_key=key)


# ----------------------------------------------------------------------------- remote_commands
def test_the_link_column_is_added_without_rebuilding_remote_commands(at_0009: Path) -> None:
    insert_command(at_0009)  # an existing command (a parent's LOCK)
    sql_0009 = table_sql(at_0009, COMMANDS)
    objects_0009 = schema_objects(at_0009, COMMANDS)
    rows = command_rows(at_0009)
    fks_0009 = foreign_keys(at_0009, COMMANDS)

    migrate(at_0009, "0010")

    assert columns_of(at_0009, COMMANDS) == {
        **COMMAND_COLUMNS,
        "child_request_id": ("VARCHAR(36)", False),
    }
    sql = table_sql(at_0009, COMMANDS)
    assert sql is not None
    assert ADDED_COLUMN in sql
    assert sql.replace(ADDED_COLUMN, "") == sql_0009  # the 0009 definition, one column added
    assert command_rows(at_0009) == rows  # same rows, same rowids
    assert links(at_0009) == [None]
    assert foreign_keys(at_0009, COMMANDS) == {
        *fks_0009,
        ("child_request_id", REQUESTS, "SET NULL"),
    }
    added = schema_objects(at_0009, COMMANDS) - objects_0009
    assert {name for _, name, _ in added} == {"uq_remote_commands_child_request_id"}
    (index,) = (re.sub(r"\s+", " ", s) for _, _, s in added)
    assert index.startswith("CREATE UNIQUE INDEX")
    assert index.endswith("(child_request_id) WHERE child_request_id IS NOT NULL")


def test_one_grant_per_request_and_only_a_child_request_grant_is_linked(at_0010: Path) -> None:
    request_id = insert_request(
        at_0010, **decided("APPROVED", decided_by_user_id=a_child(at_0010)[0])
    )
    grant_for(at_0010, request_id)
    with pytest.raises(sqlite3.IntegrityError):  # a second command for the request
        grant_for(at_0010, request_id)
    other = insert_request(at_0010)
    with pytest.raises(sqlite3.IntegrityError):  # a parent's grant
        grant_for(at_0010, other, origin="PARENT")
    with pytest.raises(sqlite3.IntegrityError):  # not a grant
        insert_command(at_0010, origin="CHILD_REQUEST", child_request_id=other)
    with pytest.raises(sqlite3.IntegrityError):  # an unknown request
        grant_for(at_0010, str(uuid.uuid4()))
    grant_for(at_0010, None)  # a CHILD_REQUEST grant whose request is gone stays valid
    assert links(at_0010) == [request_id, None]


def test_deleting_a_request_unlinks_its_grant(at_0010: Path) -> None:
    request_id = insert_request(
        at_0010, **decided("APPROVED", decided_by_user_id=a_child(at_0010)[0])
    )
    grant_for(at_0010, request_id)
    with connect(at_0010) as db:
        db.execute(f"DELETE FROM {REQUESTS} WHERE id = ?", (request_id,))  # noqa: S608
    assert links(at_0010) == [None]
    clean_database(at_0010)


# ----------------------------------------------------------------------------- household audit
def test_the_rebuild_sets_no_pragma_and_leaves_a_clean_database(at_0009: Path) -> None:
    assert referencing_household(at_0009) == []
    migrate(at_0009, "0010")
    code = MIGRATION.read_text(encoding="utf-8").split('"""', 2)[2].lower()
    assert re.search(r"pragma\s+\w+\s*=", code) is None  # sets no PRAGMA
    assert "legacy_alter_table" not in code
    assert referencing_household(at_0009) == []
    clean_database(at_0009)
    downgrade(at_0009, "0009")
    clean_database(at_0009)


def test_the_upgrade_keeps_every_household_row_chain_constraint_and_trigger(
    at_0009: Path, settings: Settings
) -> None:
    rows = household_values(at_0009)
    events = security_rows(at_0009)
    checks = check_names(at_0009, HOUSEHOLD)
    assert verify_all_chains(settings, at_0009) == [True, True]

    migrate(at_0009, "0010")

    assert household_values(at_0009) == rows
    assert security_rows(at_0009) == events
    assert check_names(at_0009, HOUSEHOLD) == checks
    assert verify_all_chains(settings, at_0009) == [True, True]
    assert triggers(at_0009, HOUSEHOLD) == {
        "household_audit_records_no_update",
        "household_audit_records_no_delete",
    }
    assert "ix_household_audit_records_parent_id_occurred_at" in indexes(at_0009, HOUSEHOLD)
    with connect(at_0009) as db, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"UPDATE {HOUSEHOLD} SET new_value = NULL")  # noqa: S608
    with connect(at_0009) as db, pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(f"DELETE FROM {HOUSEHOLD}")  # noqa: S608


@pytest.mark.parametrize("action", NEW_ACTIONS)
def test_the_decision_actions_are_accepted_only_after_the_upgrade(
    at_0009: Path, cipher: FieldCipher, settings: Settings, action: str
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        decision_record(at_0009, cipher, action)
    migrate(at_0009, "0010")
    decision_record(at_0009, cipher, action)
    assert verify_all_chains(settings, at_0009) == [True, True]


def test_the_policy_audit_table_is_untouched(at_0009: Path) -> None:
    before = (table_sql(at_0009, POLICY_AUDIT), schema_objects(at_0009, POLICY_AUDIT))
    with connect(at_0009) as db:
        rows = db.execute(f"SELECT * FROM {POLICY_AUDIT} ORDER BY rowid").fetchall()  # noqa: S608
    migrate(at_0009, "0010")
    assert (table_sql(at_0009, POLICY_AUDIT), schema_objects(at_0009, POLICY_AUDIT)) == before
    with connect(at_0009) as db:
        assert db.execute(f"SELECT * FROM {POLICY_AUDIT} ORDER BY rowid").fetchall() == rows  # noqa: S608


# ---------------------------------------------------------------- idempotence, downgrade
def test_a_second_upgrade_is_a_no_op(at_0010: Path) -> None:
    with connect(at_0010) as db:
        before = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    migrate(at_0010, "0010")
    with connect(at_0010) as db:
        after = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    assert after == before


def test_the_downgrade_restores_0009_with_every_row_and_chain(
    at_0009: Path, cipher: FieldCipher, settings: Settings
) -> None:
    insert_command(at_0009)
    with connect(at_0009) as db:
        schema_0009 = db.execute(
            "SELECT type, name, sql FROM sqlite_master ORDER BY name"
        ).fetchall()
    rows = household_values(at_0009)
    commands = command_rows(at_0009)
    migrate(at_0009, "0010")
    grant_for(at_0009, None)  # a command written at 0010 (no link) survives the downgrade

    downgrade(at_0009, "0009")

    assert revision(at_0009) == "0009"
    with connect(at_0009) as db:
        schema = db.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    assert schema == schema_0009  # the exact 0009 schema
    assert household_values(at_0009) == rows
    assert command_rows(at_0009)[: len(commands)] == commands
    assert verify_all_chains(settings, at_0009) == [True, True]
    with pytest.raises(sqlite3.IntegrityError):
        decision_record(at_0009, cipher, NEW_ACTIONS[0])
    migrate(at_0009, "0010")
    assert request_count(at_0009) == 0


@pytest.mark.parametrize("kind", ["request", "linked_grant", *NEW_ACTIONS])
def test_the_downgrade_refuses_while_request_data_exists(
    at_0010: Path, cipher: FieldCipher, kind: str
) -> None:
    if kind == "request":
        insert_request(at_0010)
    elif kind == "linked_grant":
        grant_for(
            at_0010,
            insert_request(at_0010, **decided("APPROVED", decided_by_user_id=a_child(at_0010)[0])),
        )
    else:
        decision_record(at_0010, cipher, kind)
    rows = household_values(at_0010)
    before = (request_count(at_0010), links(at_0010))
    with pytest.raises(Exception, match="0010"):
        downgrade(at_0010, "0009")
    assert revision(at_0010) == "0010"
    assert household_values(at_0010) == rows
    assert (request_count(at_0010), links(at_0010)) == before


def test_the_migration_imports_only_the_column_types_from_the_application() -> None:
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert {name for name in imported if name.startswith("ogk")} == {"ogk.platform.db.types"}


# ----------------------------------------------------------------------------- the VPS rehearsal
def rehearsal() -> Any:
    from scripts import rehearse_0010  # noqa: PLC0415 - absent until T444

    return rehearse_0010


def test_the_rehearsal_checks_pass_on_a_copy_at_0010_and_change_nothing(
    at_0010: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """vps.md's 0010 rehearsal script (analysis M3): the column, the unique index, the CHECK and
    SET NULL, checked in one transaction that is rolled back; counts and verdicts only."""
    rows, requests = command_rows(at_0010), request_count(at_0010)
    rehearsal_env(at_0010)
    assert rehearsal().main([str(at_0010)]) == 0
    out = capsys.readouterr().out
    assert re.search(r"^sqlite_version \d+\.\d+\.\d+$", out, re.M)
    for line in (
        "foreign_keys 1",
        "[PASS] a grant takes the request's link",
        "[PASS] a second grant for the request is refused (unique index)",
        "[PASS] a link on a LOCK is refused (CHECK)",
        "[PASS] deleting the request sets the grant's link NULL",
        "rolled back: requests 0 commands +0",
        "integrity ok",
        "foreign_key_check 0",
    ):
        assert line in out, line
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", out)  # no ids
    assert (command_rows(at_0010), request_count(at_0010)) == (rows, requests)


def test_the_rehearsal_fails_before_0010(at_0009: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert revision(at_0009) == "0009"  # positive control: the copy is readable
    rehearsal_env(at_0009)
    assert rehearsal().main([str(at_0009)]) != 0
    assert "[FAIL] remote_commands.child_request_id 0" in capsys.readouterr().out


def rehearsal_env(db: Path, named: Path | None = None) -> None:
    """vps.md step a): the second ``EnvironmentFile`` next to the copy, naming it."""
    target = db if named is None else named
    (db.parent / "rehearsal.env").write_text(
        f"OGK_DATABASE_PATH={target}\nOGK_DATA_DIR={target.parent}\n",
        encoding="utf-8",
    )


def live_copy(source: Path, live: Path) -> Path:
    live.mkdir()
    copy = live / "ogk.sqlite3"
    copy.write_bytes(source.read_bytes())
    return copy


def test_the_live_data_dir_is_the_vps_one() -> None:
    assert Path("/var/lib/ogk") == rehearsal().LIVE_DATA_DIR


def test_the_rehearsal_refuses_the_live_database(
    at_0010: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live_dir = tmp_path / "live"
    live = live_copy(at_0010, live_dir)
    rehearsal_env(at_0010)
    assert rehearsal().main([str(at_0010)], live_dir=live_dir) == 0  # positive control: a copy
    capsys.readouterr()
    rehearsal_env(live)  # even with an env file naming it
    before = live.read_bytes()
    # A ".." path into the live dir. Windows collapses "elsewhere/.." lexically, so the path
    # opens even though "elsewhere" does not exist; Linux looks up "elsewhere" first, so the path
    # does not open while it is missing. The live-dir refusal therefore runs before any
    # existence check, and is checked both with "elsewhere" missing and present.
    sneaky = tmp_path / "elsewhere" / ".." / "live" / "ogk.sqlite3"
    for elsewhere_exists in (False, True):
        if elsewhere_exists:
            (tmp_path / "elsewhere").mkdir()
        for path in (live, sneaky):
            assert rehearsal().main([str(path)], live_dir=live_dir) == 2
            out = capsys.readouterr().out
            assert "[REFUSED]" in out
            assert "live data directory" in out
            assert "sqlite_version" not in out  # refused before opening anything
    assert live.read_bytes() == before
    assert sorted(p.name for p in live_dir.iterdir()) == ["ogk.sqlite3", "rehearsal.env"]


def test_the_rehearsal_refuses_without_a_rehearsal_env_file(
    at_0010: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live_dir = tmp_path / "live"
    env = at_0010.parent / "rehearsal.env"
    env.unlink(missing_ok=True)
    assert rehearsal().main([str(at_0010)], live_dir=live_dir) == 2  # no env file
    assert "[REFUSED]" in capsys.readouterr().out
    rehearsal_env(at_0010, named=tmp_path / "other.sqlite3")  # names another database
    assert rehearsal().main([str(at_0010)], live_dir=live_dir) == 2
    assert "[REFUSED]" in capsys.readouterr().out
    rehearsal_env(at_0010)  # positive control: the env file names this copy
    assert rehearsal().main([str(at_0010)], live_dir=live_dir) == 0
