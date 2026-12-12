"""Which policies an event may name (tasks T353, T148; FR-051, US5.6; research R-59).

An event's ``policy_id`` must be a policy of the device's child (any version) or an override of
that device, a retired one included. ``PolicyMembership.allowed_policy_ids`` answers the whole
set in one query, inside the caller's unit of work, so a batch is checked without a query per
event.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.policies.public import PolicyMembership
from tests.acceptance.test_q05_q07_policies import (
    child_policy,
    content,
    enroll_agent,
    fingerprint,
    publish_override,
    remove_override,
)
from tests.api.devices.conftest import Household, admin, home, neighbour

__all__ = ["admin", "home", "neighbour"]

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-051")]


def allowed(app: Any, child_id: str, device_id: str) -> frozenset[uuid.UUID]:
    membership = PolicyMembership()
    result: frozenset[uuid.UUID] = app.state.container.uow.run(
        lambda uow: membership.allowed_policy_ids(
            uow, child_id=uuid.UUID(child_id), device_id=uuid.UUID(device_id)
        ),
        write=False,
    )
    return result


def override(client: TestClient, home: Household, device_id: str, expected: int) -> uuid.UUID:
    published = publish_override(client, home, device_id, expected, content(weekday_quota_min=30))
    assert published.status_code == 201, published.text
    return uuid.UUID(published.json()["policy"]["policy_id"])


def test_the_childs_policy_and_the_devices_overrides_belong_retired_included(
    business_app: Any, bclient: TestClient, home: Household, neighbour: Household
) -> None:
    agent = enroll_agent(bclient, home, fingerprint())
    sibling = enroll_agent(bclient, home, fingerprint())
    stranger = enroll_agent(bclient, neighbour, fingerprint())
    own_child = uuid.UUID(child_policy(bclient, home).json()["policy_id"])
    other_child = uuid.UUID(child_policy(bclient, neighbour).json()["policy_id"])

    retired = override(bclient, home, agent.device_id, 0)
    assert remove_override(bclient, home, agent.device_id).status_code in {200, 204}
    current = override(bclient, home, agent.device_id, 0)
    siblings_override = override(bclient, home, sibling.device_id, 0)

    ids = allowed(business_app, home.child_id, agent.device_id)
    assert {own_child, retired, current} <= ids
    assert retired != current
    assert siblings_override not in ids
    assert other_child not in ids
    assert ids == {own_child, retired, current}

    # The neighbour's device sees only its own child's policy.
    assert allowed(business_app, neighbour.child_id, stranger.device_id) == {other_child}


def test_an_unknown_child_or_device_has_no_policies(business_app: Any) -> None:
    assert allowed(business_app, str(uuid.uuid4()), str(uuid.uuid4())) == frozenset()
