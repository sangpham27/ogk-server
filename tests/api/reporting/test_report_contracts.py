"""Report route contract tests (task T213; US11; FR-069, FR-072, FR-142).

Eight GET routes (four parent, four child-view) plus /child-view/screen-time.

RED until T217 (routes not implemented).
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import API
from tests.api.conftest import Contract
from tests.api.devices.conftest import Household, enroll_new

pytestmark = pytest.mark.req(
    "FR-068",
    "FR-069",
    "FR-072",
    "FR-141",
    "FR-142",
)

START = dt.date(2026, 11, 22)
END = dt.date(2026, 11, 28)
FROM = START.isoformat()
TO = END.isoformat()
RANGE = {"from": FROM, "to": TO}

# The range is counted inclusive of both ends: at most 92 days (FR-069). A 92-day-inclusive span
# (end - start == 91 days) is allowed; a 93-day-inclusive span (end - start == 92 days) is 422.
TOO_LONG_FROM = (END - dt.timedelta(days=92)).isoformat()  # end - start = 92 days -> 93 inclusive

PARENT_ROUTES = [
    ("screen-time", {**RANGE, "period": "daily"}),
    ("top-applications", RANGE),
    ("top-domains", RANGE),
    ("blocked-counts", RANGE),
]
CHILD_VIEW_ROUTES = [
    ("screen-time", {**RANGE, "period": "daily"}),
    ("top-applications", RANGE),
    ("top-domains", RANGE),
    ("blocked-counts", RANGE),
]
REPORT_SCHEMAS = {
    "screen-time": "ScreenTimeReport",
    "top-applications": "TopApplicationsReport",
    "top-domains": "TopDomainsReport",
    "blocked-counts": "BlockedCountsReport",
}


def parent_report(
    client: TestClient,
    household: Household,
    report: str,
    **params: Any,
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
    **params: Any,
) -> Any:
    return client.get(f"{API}/child-view/reports/{report}", params=params, headers=child)


def get_child_view(client: TestClient, household: Household) -> dict[str, str]:
    device = enroll_new(client, household)
    r = client.post(
        f"{API}/device/child-view-tokens",
        headers={"Authorization": f"Bearer {device.access_token}"},
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


# ------------------------------------------------------------------ 200 schema
@pytest.mark.parametrize(("report", "params"), PARENT_ROUTES)
@pytest.mark.red(story="US11", task="T217")
def test_parent_report_200_matches_schema(
    bclient: TestClient,
    home: Household,
    contract: type[Contract],
    report: str,
    params: dict[str, Any],
) -> None:
    r = parent_report(bclient, home, report, **params)
    contract.assert_matches(r, REPORT_SCHEMAS[report], status=200)


@pytest.mark.parametrize(("report", "params"), CHILD_VIEW_ROUTES)
@pytest.mark.red(story="US11", task="T217")
def test_child_view_report_200_matches_schema(
    bclient: TestClient,
    home: Household,
    contract: type[Contract],
    report: str,
    params: dict[str, Any],
) -> None:
    child = get_child_view(bclient, home)
    r = child_view_report(bclient, child, report, **params)
    contract.assert_matches(r, REPORT_SCHEMAS[report], status=200)


@pytest.mark.red(story="US11", task="T217")
def test_child_view_screen_time_200_matches_schema(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    child = get_child_view(bclient, home)
    r = bclient.get(f"{API}/child-view/screen-time", headers=child)
    contract.assert_matches(r, "RemainingTime", status=200)


# ------------------------------------------------------------------ 403 admin
@pytest.mark.parametrize(("report", "params"), PARENT_ROUTES)
@pytest.mark.red(story="US11", task="T217")
def test_parent_report_403_for_admin(  # noqa: PLR0917 - fixtures
    bclient: TestClient,
    home: Household,
    admin: Any,
    contract: type[Contract],
    report: str,
    params: dict[str, Any],
) -> None:
    r = bclient.get(
        f"{API}/children/{home.child_id}/reports/{report}",
        params=params,
        headers=admin.headers(),
    )
    contract.assert_error(r, 403, "FORBIDDEN")


# ------------------------------------------------------------------ 404 other household
@pytest.mark.parametrize(("report", "params"), PARENT_ROUTES)
@pytest.mark.red(story="US11", task="T217")
def test_parent_report_404_for_other_household(  # noqa: PLR0917 - fixtures
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    contract: type[Contract],
    report: str,
    params: dict[str, Any],
) -> None:
    # Positive control: the owner reads it (fails until T217, so this stays RED).
    owner = parent_report(bclient, home, report, **params)
    assert owner.status_code == 200, owner.text
    r = bclient.get(
        f"{API}/children/{home.child_id}/reports/{report}",
        params=params,
        headers=neighbour.session.headers(),
    )
    contract.assert_error(r, 404, "NOT_FOUND")


# ------------------------------------------------------------------ 404 wrong device
@pytest.mark.parametrize(("report", "params"), PARENT_ROUTES)
@pytest.mark.red(story="US11", task="T217")
def test_parent_report_404_for_device_not_belonging_to_child(  # noqa: PLR0917 - fixtures
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    contract: type[Contract],
    report: str,
    params: dict[str, Any],
) -> None:
    # Positive control: the child's own device filter reads it (RED until T217).
    own_device = enroll_new(bclient, home)
    owner = bclient.get(
        f"{API}/children/{home.child_id}/reports/{report}",
        params={**params, "device_id": own_device.device_id},
        headers=home.session.headers(),
    )
    assert owner.status_code == 200, owner.text
    other_device = enroll_new(bclient, neighbour)
    r = bclient.get(
        f"{API}/children/{home.child_id}/reports/{report}",
        params={**params, "device_id": other_device.device_id},
        headers=home.session.headers(),
    )
    contract.assert_error(r, 404, "NOT_FOUND")


# ------------------------------------------------------------------ 422 bad range
@pytest.mark.parametrize(("report", "params"), PARENT_ROUTES)
@pytest.mark.parametrize(
    "bad_range",
    [
        {"from": "2026-11-28", "to": "2026-11-22"},  # end before start
        {"from": TOO_LONG_FROM, "to": TO},  # 93 days inclusive -> over the 92-day limit
    ],
)
@pytest.mark.red(story="US11", task="T217")
def test_parent_report_422_bad_range(  # noqa: PLR0917 - fixtures
    bclient: TestClient,
    home: Household,
    contract: type[Contract],
    report: str,
    params: dict[str, Any],
    bad_range: dict[str, str],
) -> None:
    combined = {**params, **bad_range}
    if "period" not in combined and report == "screen-time":
        combined["period"] = "daily"
    r = bclient.get(
        f"{API}/children/{home.child_id}/reports/{report}",
        params=combined,
        headers=home.session.headers(),
    )
    assert r.status_code == 422, r.text


# ------------------------------------------------------------------ 422 missing params
@pytest.mark.parametrize(
    "report", ["screen-time", "top-applications", "top-domains", "blocked-counts"]
)
@pytest.mark.red(story="US11", task="T217")
def test_parent_report_422_missing_dates(
    bclient: TestClient,
    home: Household,
    report: str,
) -> None:
    params: dict[str, str] = {}
    if report == "screen-time":
        params["period"] = "daily"
    r = bclient.get(
        f"{API}/children/{home.child_id}/reports/{report}",
        params=params,
        headers=home.session.headers(),
    )
    assert r.status_code == 422, r.text


# ------------------------------------------------------------------ 401 child-view on parent route
@pytest.mark.parametrize(("report", "params"), PARENT_ROUTES)
@pytest.mark.red(story="US11", task="T217")
def test_child_view_401_on_parent_report_route(
    bclient: TestClient,
    home: Household,
    contract: type[Contract],
    report: str,
    params: dict[str, Any],
) -> None:
    child = get_child_view(bclient, home)
    r = bclient.get(
        f"{API}/children/{home.child_id}/reports/{report}",
        params=params,
        headers=child,
    )
    contract.assert_error(r, 401, "UNAUTHENTICATED")


# ------------------------------------------------------------------ 401 parent on child-view routes
@pytest.mark.parametrize(("report", "params"), CHILD_VIEW_ROUTES)
@pytest.mark.red(story="US11", task="T217")
def test_parent_session_401_on_child_view_report_route(
    bclient: TestClient,
    home: Household,
    contract: type[Contract],
    report: str,
    params: dict[str, Any],
) -> None:
    r = bclient.get(
        f"{API}/child-view/reports/{report}",
        params=params,
        headers=home.session.headers(),
    )
    contract.assert_error(r, 401, "UNAUTHENTICATED")


@pytest.mark.red(story="US11", task="T217")
def test_parent_session_401_on_child_view_screen_time(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    r = bclient.get(f"{API}/child-view/screen-time", headers=home.session.headers())
    contract.assert_error(r, 401, "UNAUTHENTICATED")


@pytest.mark.red(story="US11", task="T217")
def test_device_token_401_on_child_view_screen_time(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    device = enroll_new(bclient, home)
    r = bclient.get(
        f"{API}/child-view/screen-time",
        headers={"Authorization": f"Bearer {device.access_token}"},
    )
    contract.assert_error(r, 401, "UNAUTHENTICATED")


# ------------------------------------------------------------------ missing child_id (uuid check)
@pytest.mark.red(story="US11", task="T217")
def test_parent_report_404_unknown_child(
    bclient: TestClient, home: Household, contract: type[Contract]
) -> None:
    # Positive control: the known child reads it (RED until T217).
    owner = parent_report(bclient, home, "screen-time", **{**RANGE, "period": "daily"})
    assert owner.status_code == 200, owner.text
    r = bclient.get(
        f"{API}/children/{uuid.uuid4()}/reports/screen-time",
        params={**RANGE, "period": "daily"},
        headers=home.session.headers(),
    )
    contract.assert_error(r, 404, "NOT_FOUND")
