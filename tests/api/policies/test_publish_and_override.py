"""Parent policy routes (task T099; US3.3 - US3.8, US3.22; FR-023 - FR-042, FR-091, FR-092).

- Publish: a new immutable version and 201 with the policy, warnings and the affected devices;
  identical content is still a new version. ``expected_version`` that is not current is 409
  ``VERSION_CONFLICT`` with ``details[0].context.current_version``; nothing is written.
- Validation: 422 with one ``field`` and ``issue`` per invalid field; an exact block of an
  exempted resource is 422 ``EXEMPTION_CONFLICT``; a wildcard covering one is accepted with an
  ``EXEMPTION_PRESERVED`` warning.
- Revisions (R-46): a child publish raises by one the revision of that child's ACTIVE devices
  only; REVOKED and REMOVED devices keep theirs. An override set or removal raises only its
  device's revision, strictly increasing.
- Access: another household's child or device is 404; a child-view or device token is 401;
  nothing is audited for a refused request.
- No client address: each write route is 503 ``CLIENT_ADDRESS_UNAVAILABLE`` and nothing is
  written (no version, no revision bump, no audit record).
- No WebSocket push exists yet (group h): a publish succeeds without a push adapter.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.api.devices.conftest import EnrolledDevice, Household, remove, revoke
from tests.api.policies.conftest import (
    DEFAULT_CONTENT,
    bearer,
    child_policy,
    child_view_headers,
    content,
    count,
    device_policy,
    domain_rule,
    enrolled,
    no_address_client,
    policy_audit,
    publish,
    publish_override,
    remove_override,
    revision,
    version,
    versions,
)

pytestmark = [
    pytest.mark.api,
    pytest.mark.req("FR-023", "FR-024", "FR-026", "FR-038", "FR-039", "FR-041", "FR-042"),
]


def affected(response: Any) -> dict[str, int]:
    return {d["device_id"]: d["effective_revision"] for d in response.json()["affected_devices"]}


# ----------------------------------------------------------------------------- read
@pytest.mark.req("FR-034", "FR-036")
def test_a_new_child_has_its_default_policy_at_version_1(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    """US4.4 regression (delivered by US3): a new child's policy is the default profile."""
    body = contract.assert_matches(child_policy(bclient, home), "PolicyView", 200)
    assert (body["scope"], body["version"], body["content"]) == ("CHILD", 1, DEFAULT_CONTENT)
    assert (body["warning_thresholds_min"], body["grace_period_sec"]) == ([10, 5, 1], 60)


def test_versions_are_listed_and_each_can_be_read(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    for expected, minutes in ((1, 90), (2, 60)):
        assert (
            publish(bclient, home, expected, content(weekday_quota_min=minutes)).status_code == 201
        )

    page = contract.assert_matches(versions(bclient, home), "PolicyVersionPage", 200)
    assert [v["version"] for v in page["items"]] == [3, 2, 1]  # newest first
    assert page["next_cursor"] is None
    first = contract.assert_matches(versions(bclient, home, limit=2), "PolicyVersionPage", 200)
    assert [v["version"] for v in first["items"]] == [3, 2]
    rest = versions(bclient, home, limit=2, cursor=first["next_cursor"]).json()
    assert ([v["version"] for v in rest["items"]], rest["next_cursor"]) == ([1], None)

    old = contract.assert_matches(version(bclient, home, 2), "PolicyView", 200)
    assert (old["version"], old["content"]["weekday_quota_min"]) == (2, 90)
    assert version(bclient, home, 9).status_code == 404


# ----------------------------------------------------------------------------- publish
def test_publish_returns_201_with_the_new_version(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    published = publish(bclient, home, 1, content(weekday_quota_min=90))
    body = contract.assert_matches(published, "PolicyPublishResult", 201)
    assert (body["policy"]["version"], body["warnings"], body["affected_devices"]) == (2, [], [])
    assert body["policy"]["content"]["weekday_quota_min"] == 90
    assert child_policy(bclient, home).json()["version"] == 2

    # Identical content is still a new version (FR-091).
    again = publish(bclient, home, 2, content(weekday_quota_min=90))
    assert again.status_code == 201, again.text
    assert again.json()["policy"]["version"] == 3
    actions = [r["action"] for r in policy_audit(db, home.child_id)]
    assert actions == ["POLICY_CREATED", "POLICY_PUBLISHED", "POLICY_PUBLISHED"]


def test_a_stale_version_is_409_with_the_current_version_and_writes_nothing(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    assert publish(bclient, home, 1, content(weekday_quota_min=100)).status_code == 201
    stored = (count(db, "policy_versions"), count(db, "policy_audit_records"))

    late = publish(bclient, home, 1, content(weekday_quota_min=110))
    error = contract.assert_error(late, 409, "VERSION_CONFLICT")
    assert error["details"][0]["context"]["current_version"] == 2
    ahead = publish(bclient, home, 7, content())
    assert contract.assert_error(ahead, 409, "VERSION_CONFLICT")["details"][0]["context"] == {
        "current_version": 2
    }
    assert (count(db, "policy_versions"), count(db, "policy_audit_records")) == stored


def test_invalid_content_is_422_with_field_and_issue_and_stores_nothing(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    stored = (count(db, "policy_versions"), count(db, "policy_audit_records"))
    invalid = publish(
        bclient,
        home,
        1,
        content(schedule_slots=DEFAULT_CONTENT["schedule_slots"] + "1", weekday_quota_min=1441),
    )
    error = contract.assert_error(invalid, 422, "VALIDATION_FAILED")
    found = {(d["field"], d["issue"]) for d in error["details"]}
    assert {f for f, _ in found} == {"content.schedule_slots", "content.weekday_quota_min"}
    assert all(issue and issue.isupper() for _, issue in found)

    unknown = publish(bclient, home, 1, content(unknown=True))
    assert contract.assert_error(unknown, 422, "VALIDATION_FAILED")["details"][0]["field"] == (
        "content.unknown"
    )
    missing = bclient.post(
        f"/api/v1/children/{home.child_id}/policy/versions",
        json={"content": DEFAULT_CONTENT},
        headers=home.session.headers(),
    )
    contract.assert_error(missing, 422, "VALIDATION_FAILED")
    assert (count(db, "policy_versions"), count(db, "policy_audit_records")) == stored
    assert child_policy(bclient, home).json()["version"] == 1


def test_an_exact_block_of_an_exempted_resource_is_422_exemption_conflict(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    """US4.5 regression (delivered by US3), through the API."""
    stored = count(db, "policy_versions")
    refused = publish(bclient, home, 1, content(domains=[domain_rule("emergency.example")]))
    error = contract.assert_error(refused, 422, "EXEMPTION_CONFLICT")
    assert error["details"] == [
        {"field": "content.domains[0].domain", "issue": "EXEMPTION_CONFLICT"}
    ]
    assert count(db, "policy_versions") == stored


def test_a_wildcard_covering_an_exemption_is_kept_with_a_warning(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    """US4.5 regression (delivered by US3), through the API."""
    db.execute(  # a synthetic exemption below a blockable parent domain
        "INSERT INTO exempted_resources (id, kind, value, include_subdomains, purpose, label)"
        " VALUES (?, 'DOMAIN', 'portal.school.example', 1, 'EDUCATION', 'School portal (test)')",
        (str(uuid.uuid4()),),
    )
    kept = publish(
        bclient, home, 1, content(domains=[domain_rule("school.example", subdomains=True)])
    )
    body = contract.assert_matches(kept, "PolicyPublishResult", 201)
    assert body["warnings"] == [
        {
            "code": "EXEMPTION_PRESERVED",
            "field": "content.domains[0].domain",
            "exemption_label": "School portal (test)",
        }
    ]
    assert body["policy"]["content"]["domains"] == [domain_rule("school.example", subdomains=True)]


# ----------------------------------------------------------------------------- revisions
def test_a_publish_raises_the_revision_of_the_childs_active_devices_by_one(
    bclient: TestClient, home: Household, neighbour: Household, db: sqlite3.Connection
) -> None:
    first, second = enrolled(bclient, home), enrolled(bclient, home)
    elsewhere = enrolled(bclient, neighbour)
    assert device_policy(bclient, home, first.device_id).json()["effective_revision"] == 1

    published = publish(bclient, home, 1, content(weekday_quota_min=90))
    assert affected(published) == {first.device_id: 2, second.device_id: 2}
    again = publish(bclient, home, 2, content(weekday_quota_min=80))
    assert affected(again) == {first.device_id: 3, second.device_id: 3}
    assert (revision(db, first.device_id), revision(db, second.device_id)) == (3, 3)
    assert revision(db, elsewhere.device_id) is None  # another child's device is untouched
    assert device_policy(bclient, home, second.device_id).json()["effective_revision"] == 3


def test_revoked_and_removed_devices_are_not_bumped(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    active, revoked, removed = (enrolled(bclient, home) for _ in range(3))
    assert publish(bclient, home, 1, content(weekday_quota_min=90)).status_code == 201
    before = {d.device_id: revision(db, d.device_id) for d in (active, revoked, removed)}
    assert set(before.values()) == {2}

    assert revoke(bclient, home, revoked.device_id).status_code == 200
    assert remove(bclient, home, removed.device_id).status_code == 204
    published = publish(bclient, home, 2, content(weekday_quota_min=80))
    assert affected(published) == {active.device_id: 3}
    assert revision(db, active.device_id) == 3
    assert revision(db, revoked.device_id) == 2
    assert revision(db, removed.device_id) == 2


def test_a_removed_device_is_404_on_every_device_policy_route(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    """Contract Pack v1.3.5: a REMOVED device looks missing, like another household's; a
    REVOKED one is still readable. Nothing is written for the refused calls."""
    revoked, removed = enrolled(bclient, home), enrolled(bclient, home)
    assert publish_override(bclient, home, removed.device_id, 0, content()).status_code == 201
    assert revoke(bclient, home, revoked.device_id).status_code == 200
    assert revoke(bclient, home, removed.device_id).status_code == 200
    assert remove(bclient, home, removed.device_id).status_code == 204
    assert device_policy(bclient, home, revoked.device_id).status_code == 200
    records = count(db, "policy_audit_records")

    contract.assert_error(device_policy(bclient, home, removed.device_id), 404, "NOT_FOUND")
    contract.assert_error(
        publish_override(bclient, home, removed.device_id, 1, content()), 404, "NOT_FOUND"
    )
    contract.assert_error(remove_override(bclient, home, removed.device_id), 404, "NOT_FOUND")
    assert count(db, "policy_audit_records") == records


# ----------------------------------------------------------------------------- overrides
def test_an_override_is_created_published_read_and_removed(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    target, other = enrolled(bclient, home), enrolled(bclient, home)
    view = contract.assert_matches(
        device_policy(bclient, home, target.device_id), "DevicePolicyView", 200
    )
    assert (view["has_override"], view["source"]["scope"], view["effective_revision"]) == (
        False,
        "CHILD",
        1,
    )
    seen = [1]

    created = publish_override(bclient, home, target.device_id, 0, content(weekday_quota_min=30))
    body = contract.assert_matches(created, "PolicyPublishResult", 201)
    assert (body["policy"]["scope"], body["policy"]["version"]) == ("DEVICE", 1)
    seen.append(affected(created)[target.device_id])
    assert list(affected(created)) == [target.device_id]

    changed = publish_override(bclient, home, target.device_id, 1, content(weekday_quota_min=31))
    assert changed.status_code == 201, changed.text
    assert changed.json()["policy"]["version"] == 2
    seen.append(affected(changed)[target.device_id])

    view = device_policy(bclient, home, target.device_id).json()
    assert (view["has_override"], view["source"]["scope"], view["source"]["version"]) == (
        True,
        "DEVICE",
        2,
    )
    assert view["source"]["content"]["weekday_quota_min"] == 31
    assert view["effective_revision"] == seen[-1]

    assert remove_override(bclient, home, target.device_id).status_code == 204
    fallback = device_policy(bclient, home, target.device_id).json()
    assert (fallback["has_override"], fallback["source"]["scope"]) == (False, "CHILD")
    seen.append(fallback["effective_revision"])
    assert seen == [1, 2, 3, 4]  # strictly increasing, one per change
    assert revision(db, other.device_id) is None  # the other device never moved
    assert remove_override(bclient, home, target.device_id).status_code == 404

    actions = [r["action"] for r in policy_audit(db, home.child_id)]
    assert actions == ["POLICY_CREATED", "OVERRIDE_CREATED", "POLICY_PUBLISHED", "OVERRIDE_REMOVED"]


def test_override_versions_conflict_like_child_versions(
    bclient: TestClient, home: Household, contract: Any
) -> None:
    device = enrolled(bclient, home)
    no_override = publish_override(bclient, home, device.device_id, 1, content())
    assert contract.assert_error(no_override, 409, "VERSION_CONFLICT")["details"][0]["context"] == {
        "current_version": 0
    }
    assert publish_override(bclient, home, device.device_id, 0, content()).status_code == 201
    twice = publish_override(bclient, home, device.device_id, 0, content())
    assert contract.assert_error(twice, 409, "VERSION_CONFLICT")["details"][0]["context"] == {
        "current_version": 1
    }


def test_a_child_publish_does_not_bump_a_device_under_an_override(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    """The override governs the device, so a child publish changes nothing it enforces."""
    governed, plain = enrolled(bclient, home), enrolled(bclient, home)
    assert publish_override(bclient, home, governed.device_id, 0, content()).status_code == 201
    held = revision(db, governed.device_id)
    published = publish(bclient, home, 1, content(weekday_quota_min=45))
    assert affected(published) == {plain.device_id: 2}
    assert revision(db, governed.device_id) == held


# ----------------------------------------------------------------------------- access
def test_another_households_child_or_device_is_404_and_nothing_is_audited(
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    device = enrolled(bclient, home)
    audited = count(db, "policy_audit_records")
    stranger = neighbour.session.headers()
    attempts = [
        bclient.get(f"/api/v1/children/{home.child_id}/policy", headers=stranger),
        bclient.get(f"/api/v1/children/{home.child_id}/policy/versions", headers=stranger),
        bclient.get(f"/api/v1/children/{home.child_id}/policy/versions/1", headers=stranger),
        publish(bclient, home, 1, content(), headers=stranger),
        bclient.get(f"/api/v1/devices/{device.device_id}/policy", headers=stranger),
        bclient.post(
            f"/api/v1/devices/{device.device_id}/policy/versions",
            json={"expected_version": 0, "content": content()},
            headers=stranger,
        ),
        bclient.delete(f"/api/v1/devices/{device.device_id}/policy", headers=stranger),
        publish(bclient, home, 1, content(), child_id=str(uuid.uuid4())),
    ]
    for response in attempts:
        contract.assert_error(response, 404, "NOT_FOUND")
    assert count(db, "policy_audit_records") == audited
    assert child_policy(bclient, home).json()["version"] == 1


def test_child_view_and_device_tokens_are_401_on_the_parent_routes(
    bclient: TestClient, home: Household, db: sqlite3.Connection, contract: Any
) -> None:
    device = enrolled(bclient, home)
    audited = count(db, "policy_audit_records")
    for headers in (child_view_headers(bclient, device), bearer(device.access_token)):
        refused = publish(bclient, home, 1, content(), headers=headers)
        contract.assert_error(refused, 401, "UNAUTHENTICATED")
        read = bclient.get(f"/api/v1/children/{home.child_id}/policy", headers=headers)
        contract.assert_error(read, 401, "UNAUTHENTICATED")
    assert count(db, "policy_audit_records") == audited


# ----------------------------------------------------------------------------- no address
def write_requests(home: Household, device: EnrolledDevice) -> list[tuple[str, str, Any]]:
    body = {"expected_version": 1, "content": content(weekday_quota_min=15)}
    return [
        ("POST", f"/api/v1/children/{home.child_id}/policy/versions", body),
        ("POST", f"/api/v1/devices/{device.device_id}/policy/versions", body),
        ("DELETE", f"/api/v1/devices/{device.device_id}/policy", None),
    ]


@pytest.mark.req("FR-073a")
def test_without_a_client_address_each_write_is_503_and_writes_nothing(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    contract: Any,
) -> None:
    device = enrolled(bclient, home)
    assert publish_override(bclient, home, device.device_id, 0, content()).status_code == 201
    other = enrolled(bclient, home)
    assert publish(bclient, home, 1, content(weekday_quota_min=50)).status_code == 201

    def snapshot() -> tuple[Any, ...]:
        return (
            count(db, "policy_versions"),
            count(db, "policy_audit_records"),
            db.execute(
                "SELECT id, current_version, retired_at FROM policies ORDER BY id"
            ).fetchall(),
            revision(db, device.device_id),
            revision(db, other.device_id),
        )

    before = snapshot()
    with no_address_client(business_app) as blind:
        for method, path, body in write_requests(home, device):
            response = blind.request(method, path, json=body, headers=home.session.headers())
            contract.assert_error(response, 503, "CLIENT_ADDRESS_UNAVAILABLE")
    assert snapshot() == before
