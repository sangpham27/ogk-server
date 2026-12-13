"""The default policy at child creation is audited with the parent and the request IP (T106).

C1, FR-073, FR-089, US3.1; R-41. ``CreateChild`` calls the households-owned port
``ChildPolicyInitializer`` (implemented by ``policies``) in its own unit of work, so:

- for every age band, the child starts with the default profile at version 1 and one
  ``POLICY_CREATED`` policy-audit record whose actor is the requesting parent with the trusted
  request IP, never ``SYSTEM``;
- the child, its household record, the policy and the policy-audit record commit or roll back
  together: if the policy insert fails, no child row and no audit row remain;
- without a client IP, child creation is 503 and nothing is stored.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.audit.infrastructure.store import SqlAuditStore
from ogk.modules.policies.infrastructure.repositories import SqlPolicyRepository
from tests._support.accounts import Session, active_parent, create_child, documentation_ip, sign_in
from tests.api.policies.conftest import DEFAULT_CONTENT, no_address_client

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-073", "FR-089")]

AGE_BANDS = ("UNDER_6", "AGE_6_11", "AGE_12_14", "AGE_15_17")
TABLES = (
    "children",
    "household_audit_records",
    "policies",
    "policy_versions",
    "policy_category_settings",
    "policy_audit_records",
)


@pytest.fixture
def parent(business_app: Any, bclient: TestClient, admin: Session) -> Session:
    account = active_parent(business_app, bclient, admin, "creator@example.test")
    return sign_in(business_app, account.email, account.password)


def counts(db: sqlite3.Connection) -> dict[str, int]:
    return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}  # noqa: S608


def policy_records(app: Any, parent_id: uuid.UUID) -> list[Any]:
    business = app.state.container.business
    records: list[Any] = app.state.container.uow.run(
        lambda uow: SqlAuditStore(uow.session, business.cipher).policy_records(parent_id),
        write=False,
    )
    return records


@pytest.mark.parametrize("age_band", AGE_BANDS)
def test_the_default_policy_is_audited_with_the_parent_and_the_request_ip(
    business_app: Any, parent: Session, db: sqlite3.Connection, age_band: str
) -> None:
    address = documentation_ip()
    with TestClient(business_app, base_url="https://testserver", client=(address, 40000)) as c:
        created = create_child(c, parent, age_band=age_band)
    assert created.status_code == 201, created.text
    child_id = uuid.UUID(created.json()["id"])

    [record] = policy_records(business_app, parent.user_id)
    assert (record.action, record.child_id, record.policy_version) == (
        "POLICY_CREATED",
        child_id,
        1,
    )
    assert (record.actor_role, record.actor_user_id) == ("PARENT", parent.user_id)
    assert record.source_ip == address
    assert (record.origin, record.device_id, record.previous_value) == (None, None, None)
    assert json.loads(record.new_value) == DEFAULT_CONTENT

    policy = db.execute(
        "SELECT id, scope, current_version, parent_id FROM policies WHERE child_id = ?",
        (str(child_id),),
    ).fetchone()
    assert (policy[1], policy[2], policy[3]) == ("CHILD", 1, str(parent.user_id))
    assert str(record.policy_id) == policy[0]
    version = db.execute(
        "SELECT weekday_quota_min, weekend_quota_min, created_by_user_id FROM policy_versions"
        " WHERE policy_id = ?",
        (policy[0],),
    ).fetchone()
    assert version == (120, 180, str(parent.user_id))


@pytest.mark.req("FR-121")  # reused by US6 (T369)
def test_no_system_actor_is_ever_written_by_a_request(
    bclient: TestClient, parent: Session, db: sqlite3.Connection
) -> None:
    for band in AGE_BANDS:
        assert create_child(bclient, parent, age_band=band).status_code == 201
    roles = {r[0] for r in db.execute("SELECT actor_role FROM policy_audit_records")}
    assert roles == {"PARENT"}


def test_a_failing_policy_insert_leaves_no_child_and_no_audit_row(
    business_app: Any,
    parent: Session,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = counts(db)

    def broken(self: SqlPolicyRepository, **kwargs: Any) -> None:
        raise RuntimeError("simulated policy insert failure")

    monkeypatch.setattr(SqlPolicyRepository, "create", broken)
    with TestClient(
        business_app, base_url="https://testserver", raise_server_exceptions=False
    ) as client:
        failed = create_child(client, parent)
    assert failed.status_code == 500
    assert counts(db) == before


def test_a_failing_policy_audit_leaves_no_child_and_no_policy(
    business_app: Any,
    parent: Session,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = counts(db)
    recorder = type(business_app.state.container.business.audit)

    def broken(self: Any, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("simulated policy audit failure")

    monkeypatch.setattr(recorder, "record_policy_change", broken)
    with TestClient(
        business_app, base_url="https://testserver", raise_server_exceptions=False
    ) as client:
        failed = create_child(client, parent)
    assert failed.status_code == 500
    assert counts(db) == before


def test_without_a_client_address_child_creation_is_503_and_stores_nothing(
    business_app: Any, parent: Session, db: sqlite3.Connection
) -> None:
    before = counts(db)
    with no_address_client(business_app) as blind:
        refused = create_child(blind, parent)
    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "CLIENT_ADDRESS_UNAVAILABLE"
    assert counts(db) == before
