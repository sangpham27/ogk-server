"""``devices.public.child_has_device`` (tasks T392, T393; FR-122; research R-81).

True for a device of that child in any status (ACTIVE, REVOKED, REMOVED); false for another
child's device, another household's device and an unknown id. The audit module receives it as a
port, so the parent's policy-history filter accepts the child's revoked and removed devices.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import create_child
from tests.api.devices.conftest import Household, enroll_new, remove, revoke

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-122")]


def has(app: Any, household: Household, child_id: str, device_id: str) -> bool:
    from ogk.modules.devices.public import child_has_device  # noqa: PLC0415

    container = app.state.container
    return bool(
        container.uow.run(
            lambda uow: child_has_device(
                uow, household.session.user_id, uuid.UUID(child_id), uuid.UUID(device_id)
            ),
            write=False,
        )
    )


def test_a_device_of_the_child_in_every_status(
    business_app: Any, bclient: TestClient, home: Household
) -> None:
    active, revoked, removed = (
        enroll_new(bclient, home, fingerprint=f"fp-{uuid.uuid4().hex}") for _ in range(3)
    )
    assert revoke(bclient, home, revoked.device_id).status_code == 200
    assert remove(bclient, home, removed.device_id).status_code == 204
    for device in (active, revoked, removed):
        assert has(business_app, home, home.child_id, device.device_id)


def test_not_another_childs_or_households_device_nor_an_unknown_id(
    business_app: Any, bclient: TestClient, home: Household, neighbour: Household
) -> None:
    sibling = create_child(bclient, home.session)
    assert sibling.status_code == 201, sibling.text
    sibling_home = Household(home.session, sibling.json()["id"])
    siblings = enroll_new(bclient, sibling_home, fingerprint=f"fp-{uuid.uuid4().hex}")
    theirs = enroll_new(bclient, neighbour, fingerprint=f"fp-{uuid.uuid4().hex}")

    assert not has(business_app, home, home.child_id, siblings.device_id)
    assert not has(business_app, home, home.child_id, theirs.device_id)
    assert not has(business_app, home, neighbour.child_id, theirs.device_id)  # not our household
    assert not has(business_app, home, home.child_id, str(uuid.uuid4()))
