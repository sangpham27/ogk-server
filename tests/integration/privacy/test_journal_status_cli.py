"""``ogk privacy journal-status`` (task T183; FR-129; research R-93, R-94).

Read-only: the journal's entries and ``pruned_through``, the database's applied sequence and the
entries a start would replay. Counts only: no identifier, no address, no e-mail address.
"""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from ogk import cli
from ogk.platform.config import Settings
from tests.api.devices.conftest import Household
from tests.api.privacy.conftest import request_deletion
from tests.integration.audit.test_audit_verify_cli import assert_counts_only, environment

__all__ = ["environment"]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-129"),
]


def status(capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = cli.main(["privacy", "journal-status"])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_the_status_prints_counts_only(
    environment: Settings,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    capsys: pytest.CaptureFixture[str],
) -> None:
    del environment
    for _ in range(2):
        assert request_deletion(bclient, home.session, home.child_id).status_code == 202
    code, output = status(capsys)
    assert code == 0
    assert output.splitlines() == [
        "journal entries: 2",
        "pruned through: 0",
        "database applied sequence: 2",
        "entries to replay: 0",
    ]
    assert_counts_only(output)

    # A database that lacks one of the journaled requests: a start would replay it.
    db.execute("DELETE FROM data_deletion_requests WHERE journal_seq = 2")
    code, output = status(capsys)
    assert code == 0
    assert "entries to replay: 1" in output.splitlines()
    before = db.execute("SELECT count(*) FROM data_deletion_requests").fetchone()[0]
    assert before == 1  # read-only: nothing was replayed
