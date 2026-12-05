"""``ogk audit verify`` (tasks T297; FR-074, R-14).

Checks every household's audit hash chain and prints counts only: households checked, records
checked, breaks. Never an id, a value, or an address. Exit status 0 when every chain verifies, 1
on any break, 2 when the records cannot be read.
"""

from __future__ import annotations

import argparse
import contextlib
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk import cli
from ogk.platform.config import Settings
from tests._support.accounts import NEW_PASSWORD, PASSWORD, change_password
from tests.api.devices.conftest import Household, enroll_new, new_household, refresh, rotated

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-074")]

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
    """US1 entries (account activation, a password change) and device entries (parent, device and
    system actors) in one household; only US1 entries in the other."""
    assert change_password(bclient, home.session, PASSWORD, NEW_PASSWORD).status_code == 204
    device = enroll_new(bclient, home)
    rotated(device, refresh(bclient, device))
    assert refresh(bclient, device).status_code == 401  # reuse: a SYSTEM entry
    other = new_household(business_app, bclient, admin, "other@example.test")
    return home, other


def entry_count(path: Path) -> int:
    with contextlib.closing(sqlite3.connect(path)) as db:
        count: int = db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0]
    return count


def test_every_chain_verifies(
    environment: Settings,
    two_households: tuple[Household, Household],
    migrated_db: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    status, output = verify(capsys)
    assert status == 0, output
    assert output.strip() == (
        f"households checked: 2, records checked: {entry_count(migrated_db)}, breaks: 0"
    )
    assert_counts_only(output)


def test_an_empty_database_verifies(
    environment: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    status, output = verify(capsys)
    assert (status, output.strip()) == (0, "households checked: 0, records checked: 0, breaks: 0")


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
            " WHERE parent_id = ? AND actor_type = 'DEVICE'",
            (str(home.session.user_id),),
        )
        db.commit()

    status, output = verify(capsys)
    assert status == 1
    assert output.strip().endswith("breaks: 1")
    assert "households checked: 2" in output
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
    assert output.strip() == "audit verify failed: the household audit records could not be read"
    assert_counts_only(output)


def test_the_command_is_registered() -> None:
    args = cli.build_parser().parse_args(["audit", "verify"])
    assert args.func is cli.cmd_audit_verify
