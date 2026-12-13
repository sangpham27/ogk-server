"""Every policy change writes one policy-audit record with full snapshots (task T312).

US3.21; FR-100, SC-007; R-40. Each child-policy publish and each override set or removal writes
exactly one ``policy_audit_records`` row in the same transaction: the requesting parent as
actor, the time, the encrypted source IP, the child, the device (overrides) and canonical-JSON
snapshots of the content:

- ``previous_value`` is the previous version's content (``NULL`` on creation);
- ``new_value`` is the new content;
- an override removal stores the override content as ``previous_value`` and
  ``{"governed_by": {"policy_id": ..., "version": ...}}`` (the child policy that takes over) as
  ``new_value``.

The chain verifies with mixed actions, and ``ogk audit verify`` reports no break. A child
time-zone change writes a household record, not a policy record.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk import cli
from ogk.modules.audit.infrastructure.store import SqlAuditStore
from ogk.modules.audit.public import verify_policy_audit_chain
from ogk.modules.policies.domain.canonical import canonical_json
from ogk.platform.config import Settings
from tests._support.accounts import API, documentation_ip
from tests.api.devices.conftest import Household
from tests.api.policies.conftest import (
    DEFAULT_CONTENT,
    content,
    enrolled,
    publish,
    publish_override,
    remove_override,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-100", "SC-007", "FR-073")]


@pytest.fixture
def addressed(business_app: Any) -> tuple[TestClient, str]:
    """A client with a known documentation address, to check the recorded source IP."""
    address = documentation_ip()
    return TestClient(business_app, base_url="https://testserver", client=(address, 40000)), address


def records(app: Any, parent_id: uuid.UUID) -> list[Any]:
    business = app.state.container.business
    found: list[Any] = app.state.container.uow.run(
        lambda uow: SqlAuditStore(uow.session, business.cipher).policy_records(parent_id),
        write=False,
    )
    return found


def snapshot(value: dict[str, Any]) -> str:
    return canonical_json(value).decode()


def child_policy_id(db: sqlite3.Connection, child_id: str) -> str:
    row = db.execute(
        "SELECT id FROM policies WHERE child_id = ? AND scope = 'CHILD'", (child_id,)
    ).fetchone()
    return str(row[0])


def test_each_change_writes_one_record_with_full_snapshots(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    db: sqlite3.Connection,
    addressed: tuple[TestClient, str],
) -> None:
    client, address = addressed
    parent = home.session.user_id
    device = enrolled(bclient, home)
    child_id = uuid.UUID(home.child_id)
    v2 = content(weekday_quota_min=90)
    o1, o2 = content(weekday_quota_min=30), content(weekday_quota_min=35, safesearch_enabled=False)
    before = len(records(business_app, parent))

    assert publish(client, home, 1, v2).status_code == 201
    assert publish_override(client, home, device.device_id, 0, o1).status_code == 201
    assert publish_override(client, home, device.device_id, 1, o2).status_code == 201
    assert remove_override(client, home, device.device_id).status_code == 204

    written = records(business_app, parent)[before:]
    assert [r.action for r in written] == [
        "POLICY_PUBLISHED",
        "OVERRIDE_CREATED",
        "POLICY_PUBLISHED",
        "OVERRIDE_REMOVED",
    ]
    for record in written:
        assert (record.actor_role, record.actor_user_id) == ("PARENT", parent)
        assert record.source_ip == address
        assert record.child_id == child_id
        assert record.origin is None
        assert record.occurred_at is not None
    published, created, republished, removed = written

    child_policy = child_policy_id(db, home.child_id)
    assert (str(published.policy_id), published.device_id, published.policy_version) == (
        child_policy,
        None,
        2,
    )
    assert (published.previous_value, published.new_value) == (
        snapshot(DEFAULT_CONTENT),
        snapshot(v2),
    )

    override = created.policy_id
    assert str(override) != child_policy
    assert (created.device_id, created.policy_version) == (uuid.UUID(device.device_id), 1)
    assert (created.previous_value, created.new_value) == (None, snapshot(o1))
    assert (republished.policy_id, republished.device_id, republished.policy_version) == (
        override,
        uuid.UUID(device.device_id),
        2,
    )
    assert (republished.previous_value, republished.new_value) == (snapshot(o1), snapshot(o2))

    assert (removed.policy_id, removed.device_id, removed.policy_version) == (
        override,
        uuid.UUID(device.device_id),
        2,
    )
    assert removed.previous_value == snapshot(o2)
    assert json.loads(removed.new_value) == {
        "governed_by": {"policy_id": child_policy, "version": 2}
    }

    # The address is stored encrypted, never in clear text.
    raw = db.execute("SELECT source_ip_enc FROM policy_audit_records").fetchall()
    assert all(address.encode() not in bytes(r[0]) for r in raw)


def test_a_refused_change_writes_no_record(
    business_app: Any, bclient: TestClient, home: Household
) -> None:
    parent = home.session.user_id
    before = len(records(business_app, parent))
    assert publish(bclient, home, 5, content()).status_code == 409
    assert publish(bclient, home, 1, content(weekday_quota_min=-1)).status_code == 422
    assert len(records(business_app, parent)) == before


def test_the_chain_verifies_with_mixed_actions(
    business_app: Any, bclient: TestClient, home: Household
) -> None:
    device = enrolled(bclient, home)
    for expected in (1, 2):
        assert (
            publish(bclient, home, expected, content(weekday_quota_min=60 + expected)).status_code
            == 201
        )
    assert publish_override(bclient, home, device.device_id, 0, content()).status_code == 201
    assert remove_override(bclient, home, device.device_id).status_code == 204
    assert publish_override(bclient, home, device.device_id, 0, content()).status_code == 201

    written = records(business_app, home.session.user_id)
    assert [r.seq for r in written] == list(range(1, len(written) + 1))
    assert {r.action for r in written} == {
        "POLICY_CREATED",
        "POLICY_PUBLISHED",
        "OVERRIDE_CREATED",
        "OVERRIDE_REMOVED",
    }
    container = business_app.state.container
    assert container.uow.run(
        lambda uow: verify_policy_audit_chain(uow, container.business.audit, home.session.user_id),
        write=False,
    )


@pytest.fixture
def environment(
    settings: Settings,
    migrated_db: Path,
    _session_keys: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    monkeypatch.setenv("OGK_ENV", "testing")
    monkeypatch.setenv("OGK_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", "v1")
    for name, value in _session_keys.items():
        monkeypatch.setenv(name, value)
    return settings


@pytest.mark.req("FR-074", "SC-017")
def test_ogk_audit_verify_is_clean_after_a_publish_sequence(
    environment: Settings,
    bclient: TestClient,
    home: Household,
    neighbour: Household,
    capsys: pytest.CaptureFixture[str],
) -> None:
    device = enrolled(bclient, home)
    for expected in (1, 2, 3):
        assert (
            publish(bclient, home, expected, content(weekday_quota_min=expected)).status_code == 201
        )
    assert publish(bclient, neighbour, 1, content()).status_code == 201
    assert publish_override(bclient, home, device.device_id, 0, content()).status_code == 201
    assert remove_override(bclient, home, device.device_id).status_code == 204

    status = cli.cmd_audit_verify(argparse.Namespace())
    output = capsys.readouterr().out
    total = 2 + 3 + 1 + 2  # two creations, three and one publishes, an override cycle
    assert status == 0, output
    assert f"policy audit: households checked: 2, records checked: {total}, breaks: 0" in output


def test_a_time_zone_change_is_a_household_record_not_a_policy_record(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    def tally() -> tuple[int, int]:
        policy = db.execute("SELECT count(*) FROM policy_audit_records").fetchone()[0]
        updates = db.execute(
            "SELECT count(*) FROM household_audit_records WHERE action = 'CHILD_UPDATED'"
        ).fetchone()[0]
        return policy, updates

    policy, updates = tally()
    changed = bclient.patch(
        f"{API}/children/{home.child_id}",
        json={"time_zone": "Asia/Ho_Chi_Minh", "version": 1},
        headers=home.session.headers(),
    )
    assert changed.status_code == 200, changed.text
    assert tally() == (policy, updates + 1)
