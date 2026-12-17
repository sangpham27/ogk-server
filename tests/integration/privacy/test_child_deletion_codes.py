"""A deleted child's unused pairing codes are revoked in the deletion's transaction (task T290;
FR-016a, FR-079a; research R-92).

An unused code (not consumed, not revoked) gets ``enrollment_codes.revoked_at`` = the deletion
time; a consumed code and another child's code are unchanged, and the revoked code no longer
enrolls a device.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import API, create_child
from tests.api.devices.conftest import Household, enroll, new_code

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-016a", "FR-079a"),
]

STORED = "%Y-%m-%dT%H:%M:%S.%fZ"


def codes(db: sqlite3.Connection, child_id: str) -> dict[str, tuple[Any, Any]]:
    rows = db.execute(
        "SELECT id, consumed_at, revoked_at FROM enrollment_codes WHERE child_id = ?", (child_id,)
    )
    return {str(i): (c, r) for i, c, r in rows}


def test_the_unused_codes_of_a_deleted_child_are_revoked(
    bclient: TestClient, home: Household, fake_clock: FakeClock, db: sqlite3.Connection
) -> None:
    created = create_child(bclient, home.session, display_name="Second")
    kid = Household(home.session, created.json()["id"])
    used = new_code(bclient, kid)
    assert enroll(bclient, used, fingerprint=f"fp-{uuid.uuid4().hex}").status_code == 201
    unused = new_code(bclient, kid)
    other = new_code(bclient, home)  # the household's other child
    before_used = {i: v for i, v in codes(db, kid.child_id).items() if v[0] is not None}
    before_other = codes(db, home.child_id)

    fake_clock.advance(seconds=10)
    response = bclient.delete(f"{API}/children/{kid.child_id}", headers=kid.session.headers())
    assert response.status_code == 202, response.text

    after = codes(db, kid.child_id)
    revoked = {i: v for i, v in after.items() if v[0] is None}
    assert [v[1] for v in revoked.values()] == [fake_clock.now().strftime(STORED)]
    assert {i: v for i, v in after.items() if v[0] is not None} == before_used
    assert codes(db, home.child_id) == before_other
    refused = enroll(bclient, unused, fingerprint=f"fp-{uuid.uuid4().hex}")
    assert refused.status_code in {400, 404, 410, 422}, refused.text
    assert enroll(bclient, other, fingerprint=f"fp-{uuid.uuid4().hex}").status_code == 201
