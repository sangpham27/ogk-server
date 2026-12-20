"""Parent / child-view report equivalence (task T215; US11.2; FR-072, SC-041, SC-006).

For every child and date range, GET /children/{id}/reports/X and
GET /child-view/reports/X must return byte-for-byte identical JSON.

RED until T217 (routes not implemented).
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import API
from tests.api.devices.conftest import Household, enroll_new

pytestmark = pytest.mark.req("FR-072", "SC-041")

START = dt.date(2026, 11, 22)
END = dt.date(2026, 11, 28)
FROM = START.isoformat()
TO = END.isoformat()
RANGE = {"from": FROM, "to": TO}

REPORT_TYPES = [
    ("screen-time", {**RANGE, "period": "daily"}),
    ("top-applications", RANGE),
    ("top-domains", RANGE),
    ("blocked-counts", RANGE),
]


def get_child_view(client: TestClient, household: Household) -> dict[str, str]:
    device = enroll_new(client, household)
    r = client.post(
        f"{API}/device/child-view-tokens",
        headers={"Authorization": f"Bearer {device.access_token}"},
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def parent_report(
    client: TestClient,
    household: Household,
    report: str,
    params: dict[str, Any],
) -> Any:
    return client.get(
        f"{API}/children/{household.child_id}/reports/{report}",
        params=params,
        headers=household.session.headers(),
    )


def child_view_report(
    client: TestClient,
    child: dict[str, str],
    report: str,
    params: dict[str, Any],
) -> Any:
    return client.get(f"{API}/child-view/reports/{report}", params=params, headers=child)


@pytest.mark.parametrize(("report", "params"), REPORT_TYPES)
@pytest.mark.red(story="US11", task="T217")
def test_parent_and_child_view_report_are_byte_for_byte_identical(
    bclient: TestClient,
    home: Household,
    report: str,
    params: dict[str, Any],
) -> None:
    child = get_child_view(bclient, home)
    pr = parent_report(bclient, home, report, params)
    cr = child_view_report(bclient, child, report, params)
    assert pr.status_code == 200, pr.text
    assert cr.status_code == 200, cr.text
    assert json.dumps(pr.json(), sort_keys=True) == json.dumps(cr.json(), sort_keys=True), (
        f"{report}: parent and child-view responses differ"
    )


@pytest.mark.parametrize(("report", "params"), REPORT_TYPES)
@pytest.mark.red(story="US11", task="T217")
def test_parent_and_child_view_report_identical_narrow_range(
    bclient: TestClient,
    home: Household,
    report: str,
    params: dict[str, Any],
) -> None:
    narrow = {k: "2026-11-25" if k in ("from", "to") else v for k, v in params.items()}
    child = get_child_view(bclient, home)
    pr = parent_report(bclient, home, report, narrow)
    cr = child_view_report(bclient, child, report, narrow)
    assert pr.status_code == 200, pr.text
    assert cr.status_code == 200, cr.text
    assert json.dumps(pr.json(), sort_keys=True) == json.dumps(cr.json(), sort_keys=True), (
        f"{report}: parent and child-view responses differ (narrow range)"
    )
