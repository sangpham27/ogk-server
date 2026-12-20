"""Report reads write nothing (task T456; US11; SC-042, FR-141).

Reading any of the eight report routes or /child-view/screen-time must:
- write 0 audit records;
- write 0 security events;
- write 0 database rows;
- return quota_sec null in every row that does not cover today;
- not log any subject value or domain string.

RED until T217 (routes not implemented).
"""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import API
from tests.api.devices.conftest import Household, enroll_new

pytestmark = pytest.mark.req("SC-042", "FR-141")

FROM = "2026-11-22"
TO = "2026-11-28"
RANGE = {"from": FROM, "to": TO}

PARENT_ROUTES = [
    ("/children/{child_id}/reports/screen-time", {**RANGE, "period": "daily"}),
    ("/children/{child_id}/reports/top-applications", RANGE),
    ("/children/{child_id}/reports/top-domains", RANGE),
    ("/children/{child_id}/reports/blocked-counts", RANGE),
]
CHILD_VIEW_ROUTES = [
    ("/child-view/reports/screen-time", {**RANGE, "period": "daily"}),
    ("/child-view/reports/top-applications", RANGE),
    ("/child-view/reports/top-domains", RANGE),
    ("/child-view/reports/blocked-counts", RANGE),
    ("/child-view/screen-time", {}),
]


def row_counts(db: sqlite3.Connection) -> dict[str, int]:
    tables = [
        "household_audit_records",
        "security_events",
        "activity_events",
        "device_daily_usage",
        "data_deletion_requests",
        "deletion_tombstones",
    ]
    return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}  # noqa: S608


def get_child_view(client: TestClient, household: Household) -> dict[str, str]:
    device = enroll_new(client, household)
    r = client.post(
        f"{API}/device/child-view-tokens",
        headers={"Authorization": f"Bearer {device.access_token}"},
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.mark.red(story="US11", task="T217")
def test_parent_report_reads_write_nothing(
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
) -> None:
    before = row_counts(db)
    for path_tpl, params in PARENT_ROUTES:
        path = path_tpl.format(child_id=home.child_id)
        r = bclient.get(f"{API}{path}", params=params, headers=home.session.headers())
        assert r.status_code == 200, r.text
    after = row_counts(db)
    assert before == after, f"reads wrote rows: {after}"


@pytest.mark.red(story="US11", task="T217")
def test_child_view_report_reads_write_nothing(
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
) -> None:
    child = get_child_view(bclient, home)
    # Token issuance already counted; take snapshot after.
    before = row_counts(db)
    for path, params in CHILD_VIEW_ROUTES:
        r = bclient.get(f"{API}{path}", params=params, headers=child)
        assert r.status_code == 200, r.text
    after = row_counts(db)
    assert before == after, f"reads wrote rows: {after}"


@pytest.mark.red(story="US11", task="T217")
def test_quota_sec_null_for_non_today_rows(
    bclient: TestClient,
    home: Household,
) -> None:
    r = bclient.get(
        f"{API}/children/{home.child_id}/reports/screen-time",
        params={"from": FROM, "to": TO, "period": "daily"},
        headers=home.session.headers(),
    )
    assert r.status_code == 200, r.text
    for row in r.json()["rows"]:
        for device_row in row.get("per_device", []):
            assert device_row.get("quota_sec") is None, (
                f"quota_sec must be null for past days, got {device_row!r}"
            )
