"""``AuthenticateDevice``: an access token names its device (tasks T091; FR-020 - FR-022, R-10).

The principal always comes from the token row, never from request fields. Checks follow R-10's
order: no row is 401; an expired row is 401 TOKEN_EXPIRED even if it is also revoked; a revoked
row or a device that is not ACTIVE is 403 DEVICE_REVOKED, so an agent that was offline when it was
revoked still learns it. A DELETION_PENDING device is served only where the caller allows it.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.shared.domain.errors import PermissionDenied, Unauthenticated
from tests._support.accounts import bootstrap_admin, sign_in
from tests.api.devices.conftest import Household, enroll, new_code, new_household

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-020", "FR-022")]
LATER = "2026-11-29T09:00:00.000000Z"


@pytest.fixture
def home(business_app: Any, bclient: TestClient) -> Household:
    account = bootstrap_admin(business_app)
    admin = sign_in(business_app, account.email, account.password)
    return new_household(business_app, bclient, admin, "auth@example.test")


@pytest.fixture
def enrolled(bclient: TestClient, home: Household) -> dict[str, Any]:
    response = enroll(bclient, new_code(bclient, home))
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


@pytest.fixture
def db(migrated_db: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(migrated_db, isolation_level=None)
    try:
        yield connection
    finally:
        connection.close()


def authenticate(app: Any, token: str, **options: Any) -> Any:
    return app.state.container.business.devices.authenticate.execute(token, **options)


def test_an_access_token_names_its_device(
    business_app: Any, home: Household, enrolled: dict[str, Any]
) -> None:
    principal = authenticate(business_app, enrolled["access_token"])
    assert principal.device_id == uuid.UUID(enrolled["device_id"])
    assert principal.child_id == uuid.UUID(home.child_id)
    assert principal.parent_id == home.session.user_id


@pytest.mark.parametrize("token", ["unknown-token", ""], ids=["unknown", "empty"])
def test_an_unknown_token_is_unauthenticated(business_app: Any, token: str) -> None:
    with pytest.raises(Unauthenticated) as caught:
        authenticate(business_app, token)
    assert caught.value.code == "UNAUTHENTICATED"


def test_a_refresh_token_is_not_an_access_token(
    business_app: Any, enrolled: dict[str, Any]
) -> None:
    with pytest.raises(Unauthenticated):
        authenticate(business_app, enrolled["refresh_token"])


def test_an_access_token_expires_after_15_minutes(
    business_app: Any, enrolled: dict[str, Any], fake_clock: FakeClock
) -> None:
    fake_clock.advance(minutes=14, seconds=59)
    authenticate(business_app, enrolled["access_token"])
    fake_clock.advance(seconds=1)
    with pytest.raises(Unauthenticated) as caught:
        authenticate(business_app, enrolled["access_token"])
    assert caught.value.code == "TOKEN_EXPIRED"


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE devices SET status = 'REVOKED', revoked_at = :t WHERE id = :d",
        "UPDATE devices SET status = 'REMOVED', removed_at = :t WHERE id = :d",
        "UPDATE device_credentials SET revoked_at = :t WHERE device_id = :d",
    ],
    ids=["device-revoked", "device-removed", "credential-revoked"],
)
def test_a_revoked_device_or_credential_is_refused_with_403(
    business_app: Any, enrolled: dict[str, Any], db: sqlite3.Connection, statement: str
) -> None:
    db.execute(statement, {"t": LATER, "d": enrolled["device_id"]})
    with pytest.raises(PermissionDenied) as caught:
        authenticate(business_app, enrolled["access_token"])
    assert caught.value.code == "DEVICE_REVOKED"


def test_expiry_is_reported_before_revocation(
    business_app: Any, enrolled: dict[str, Any], db: sqlite3.Connection, fake_clock: FakeClock
) -> None:
    db.execute(
        "UPDATE devices SET status = 'REVOKED', revoked_at = ? WHERE id = ?",
        (LATER, enrolled["device_id"]),
    )
    fake_clock.advance(minutes=15)
    with pytest.raises(Unauthenticated) as caught:
        authenticate(business_app, enrolled["access_token"])
    assert caught.value.code == "TOKEN_EXPIRED"


@pytest.mark.req("FR-079a")  # US8 re-tag (T408)
def test_a_device_pending_deletion_is_served_only_where_allowed(
    business_app: Any, enrolled: dict[str, Any], db: sqlite3.Connection
) -> None:
    db.execute(
        "UPDATE devices SET status = 'DELETION_PENDING' WHERE id = ?", (enrolled["device_id"],)
    )
    with pytest.raises(PermissionDenied) as caught:
        authenticate(business_app, enrolled["access_token"])
    assert caught.value.code == "DEVICE_DELETION_PENDING"
    principal = authenticate(business_app, enrolled["access_token"], allow_deletion_pending=True)
    assert str(principal.device_id) == enrolled["device_id"]
