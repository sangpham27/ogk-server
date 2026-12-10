"""``ogk audit verify`` (tasks T297, T304; FR-074, R-14, R-40; SC-017).

Checks every household's household chain and policy chain and prints counts only, one line per
kind of chain: households checked, records checked, breaks. Never an id, a value, or an address.
Exit status 0 when every chain verifies, 1 on a break in either, 2 when the records cannot be
read.
"""

from __future__ import annotations

import argparse
import contextlib
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk import cli
from ogk.platform.config import Settings
from ogk.shared.domain.audit_context import AuditContext
from tests._support.accounts import NEW_PASSWORD, PASSWORD, change_password
from tests.api.devices.conftest import Household, enroll_new, new_household, refresh, rotated

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-074", "SC-017")]

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ADDRESS = re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b|[0-9a-f]{0,4}(:[0-9a-f]{0,4}){2,}")


@pytest.fixture
def environment(
    settings: Settings,
    migrated_db: Path,
    _session_keys: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    monkeypatch.setenv("OGK_ENV", "testing")
    monkeypatch.setenv("OGK_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", "v1")
    for name, value in _session_keys.items():
        monkeypatch.setenv(name, value)
    return settings


def verify(capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    status = cli.cmd_audit_verify(argparse.Namespace())
    captured = capsys.readouterr()
    return status, captured.out + captured.err


def assert_counts_only(output: str) -> None:
    assert not UUID.search(output)
    assert not ADDRESS.search(output)
    assert "@" not in output


@pytest.fixture
def two_households(
    business_app: Any, bclient: TestClient, home: Household, admin: Any
) -> tuple[Household, Household]:
    """US1 entries (account activation, a password change), device entries (parent and device
    actors, including the refresh-reuse revocation) and two policy entries in one household; only
    US1 entries in the other. Each household's child also has its ``POLICY_CREATED`` entry from
    ``CreateChild`` (T113), so the policy chains hold 3 and 1 records."""
    assert change_password(bclient, home.session, PASSWORD, NEW_PASSWORD).status_code == 204
    device = enroll_new(bclient, home)
    rotated(device, refresh(bclient, device))
    assert refresh(bclient, device).status_code == 401  # reuse: the device's revocation entry
    for _ in range(2):
        policy_entry(business_app, home.session.user_id)
    other = new_household(business_app, bclient, admin, "other@example.test")
    return home, other


def policy_entry(app: Any, parent_id: uuid.UUID) -> None:
    ctx = AuditContext(actor_user_id=parent_id, actor_role="PARENT", source_ip="203.0.113.9")
    business = app.state.container.business
    app.state.container.uow.run(
        lambda uow: business.audit.record_policy_change(
            uow,
            ctx,
            parent_id=parent_id,
            child_id=uuid.uuid4(),
            policy_id=uuid.uuid4(),
            device_id=None,
            action="POLICY_PUBLISHED",
            policy_version=2,
            previous_value={"weekday_quota_min": 120},
            new_value={"weekday_quota_min": 90},
        )
    )


def report(household: tuple[int, int, int], policy: tuple[int, int, int]) -> str:
    def line(kind: str, counts: tuple[int, int, int]) -> str:
        households, records, breaks = counts
        return (
            f"{kind} audit: households checked: {households}, records checked: {records},"
            f" breaks: {breaks}"
        )

    return "\n".join([line("household", household), line("policy", policy)])


def entry_count(path: Path, table: str = "household_audit_records") -> int:
    with contextlib.closing(sqlite3.connect(path)) as db:
        count: int = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608
    return count


def test_every_chain_verifies(
    environment: Settings,
    two_households: tuple[Household, Household],
    migrated_db: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, output = verify(capsys)
    assert status == 0, output
    assert entry_count(migrated_db, "policy_audit_records") == 4
    assert output.strip() == report((2, entry_count(migrated_db), 0), (2, 4, 0))
    assert_counts_only(output)


def test_an_empty_database_verifies(
    environment: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    status, output = verify(capsys)
    assert (status, output.strip()) == (0, report((0, 0, 0), (0, 0, 0)))


def test_an_altered_entry_is_a_break_named_by_count_only(
    environment: Settings,
    two_households: tuple[Household, Household],
    migrated_db: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, _ = two_households
    with contextlib.closing(sqlite3.connect(migrated_db)) as db:
        db.execute("DROP TRIGGER household_audit_records_no_update")
        db.execute(
            "UPDATE household_audit_records SET actor_type = 'PARENT',"
            " actor_user_id = parent_id, actor_device_id = NULL"
            " WHERE parent_id = ? AND actor_type = 'DEVICE' AND action = 'DEVICE_ENROLLED'",
            (str(home.session.user_id),),
        )
        db.commit()

    status, output = verify(capsys)
    assert status == 1
    assert output.strip() == report((2, entry_count(migrated_db), 1), (2, 4, 0))
    assert_counts_only(output)


def test_an_altered_policy_entry_is_a_break_too(
    environment: Settings,
    two_households: tuple[Household, Household],
    migrated_db: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home, _ = two_households
    with contextlib.closing(sqlite3.connect(migrated_db)) as db:
        db.execute("DROP TRIGGER policy_audit_records_no_update")
        db.execute(
            "UPDATE policy_audit_records SET new_value = '{}' WHERE seq = 1 AND parent_id = ?",
            (str(home.session.user_id),),
        )
        db.commit()

    status, output = verify(capsys)
    assert status == 1
    assert output.strip() == report((2, entry_count(migrated_db), 0), (2, 4, 1))
    assert_counts_only(output)


def test_unreadable_records_are_a_failure_without_details(
    environment: Settings,
    two_households: tuple[Household, Household],
    migrated_db: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with contextlib.closing(sqlite3.connect(migrated_db)) as db:
        db.execute("DROP TRIGGER household_audit_records_no_update")
        db.execute("UPDATE household_audit_records SET source_ip_enc = x'00'")  # undecryptable
        db.commit()

    status, output = verify(capsys)
    assert status == 2
    assert output.strip() == "audit verify failed: the audit records could not be read"
    assert_counts_only(output)


def test_the_command_is_registered() -> None:
    args = cli.build_parser().parse_args(["audit", "verify"])
    assert args.func is cli.cmd_audit_verify
