"""Migration ``0006_seed_classification`` (task T335; US4.11, US4.14; FR-104, FR-107, SC-020,
SC-022; research R-50, R-51).

The households are built through the API on a database at 0005, as a release before the dataset
would hold them: two households; children with and without devices; ACTIVE, REVOKED and REMOVED
devices; an ACTIVE device that never fetched (no ``device_policy_state`` row); a device under an
override; and the policy audit records those actions wrote. The app is stopped, then:

- after the upgrade ``domain_classifications`` holds the v1 entries (``updated_by_user_id``
  NULL) and the ``classification`` revision is 1;
- every ACTIVE device with a state row is raised by exactly one (cached document cleared, the
  new dataset revision recorded); REVOKED, REMOVED and row-less devices are unchanged;
- exactly one ``DATASET_CHANGED`` record per child with a raised device, none for the others:
  SYSTEM, no address, the migration's origin and run time, the child-scope policy, no device,
  the change summary with only that child's devices, hash version 1, chained per household after
  the existing records; ``verify_policy_chains`` finds 0 breaks;
- each child's history shows only its own record;
- a second run (the revision guard) adds nothing;
- locally only (the VPS never downgrades): the downgrade removes the rows and resets the counter
  and keeps device revisions and records; upgrading again is a new dataset event.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient

from ogk.modules.devices.application.ports import NoDeactivationStep, NoGrantedTime
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests._support.accounts import Session, create_child
from tests._support.db import alembic_config, downgrade, migrate
from tests.acceptance.test_q05_q07_policies import (
    apply,
    content,
    enroll_agent,
    fingerprint,
    publish_override,
)
from tests.api.devices.conftest import Household, admin, new_household, remove, revoke

__all__ = ["admin"]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.req("FR-104", "FR-107", "SC-020", "SC-022"),
]

ROOT = Path(__file__).resolve().parents[3]
DATASET = json.loads((ROOT / "data/classification/v1/domains.json").read_text(encoding="utf-8"))
ORIGIN = "migration:0006_seed_classification"


@pytest.fixture
def migrated_db(settings: Settings) -> Path:
    """This module starts from the release before the dataset: a database at 0005."""
    target = settings.database_file
    target.parent.mkdir(parents=True, exist_ok=True)
    migrate(target, "0005")
    return target


@contextlib.contextmanager
def database(path: Path) -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as connection:
        yield connection


@dataclass(frozen=True)
class World:
    path: Path
    a: Household  # child a1: fetched, override, revoked, removed and never-fetched devices
    a2_child: str  # a second child of household A, without a device
    b: Household  # child b1: one fetched device
    raised: dict[str, set[str]]  # child id -> its devices that must be raised
    unchanged: set[str]  # devices with a state row that must stay as they are
    no_row: set[str]  # ACTIVE devices that never fetched


@pytest.fixture
def world(business_app: Any, admin: Session, settings: Settings) -> World:
    devices = business_app.state.container.business.devices
    object.__setattr__(devices.ctx, "deactivation", NoDeactivationStep())  # the database is at 0005
    object.__setattr__(devices.ctx, "granted_time", NoGrantedTime())
    with TestClient(business_app, base_url="https://testserver") as client:
        a = new_household(business_app, client, admin, "release-a@example.test")
        b = new_household(business_app, client, admin, "release-b@example.test")
        created = create_child(client, a.session)
        assert created.status_code == 201, created.text
        fetched, override, revoked, removed, never = (
            enroll_agent(client, a, fingerprint()) for _ in range(5)
        )
        b_fetched = enroll_agent(client, b, fingerprint())
        for agent in (fetched, override, revoked, removed, b_fetched):
            apply(client, agent)
        made = publish_override(client, a, override.device_id, 0, content(weekday_quota_min=60))
        assert made.status_code == 201, made.text
        apply(client, override)
        assert revoke(client, a, revoked.device_id).status_code == 200
        assert revoke(client, a, removed.device_id).status_code == 200
        assert remove(client, a, removed.device_id).status_code in (200, 204)
    return World(
        path=settings.database_file,
        a=a,
        a2_child=created.json()["id"],
        b=b,
        raised={
            a.child_id: {fetched.device_id, override.device_id},
            b.child_id: {b_fetched.device_id},
        },
        unchanged={revoked.device_id, removed.device_id},
        no_row={never.device_id},
    )


def states(path: Path) -> dict[str, tuple[Any, ...]]:
    with database(path) as db:
        rows = db.execute(
            "SELECT device_id, effective_revision, classification_revision, compiled_revision,"
            " compiled_document IS NULL FROM device_policy_state"
        ).fetchall()
    return {str(r[0]): tuple(r[1:]) for r in rows}


def dataset_rows(path: Path) -> list[tuple[str, str, Any]]:
    with database(path) as db:
        rows = db.execute(
            "SELECT domain, category_code, updated_by_user_id FROM domain_classifications"
            " ORDER BY domain"
        ).fetchall()
    return [(str(d), str(c), u) for d, c, u in rows]


def classification_revision(path: Path) -> int:
    with database(path) as db:
        row = db.execute(
            "SELECT revision FROM system_revisions WHERE name = 'classification'"
        ).fetchone()
    return int(row[0])


def records(path: Path, action: str | None = None) -> list[dict[str, Any]]:
    with database(path) as db:
        db.row_factory = sqlite3.Row
        sql = "SELECT * FROM policy_audit_records"
        rows = (
            db.execute(sql + " WHERE action = ? ORDER BY parent_id, seq", (action,))
            if action
            else db.execute(sql + " ORDER BY parent_id, seq")
        ).fetchall()
    return [dict(r) for r in rows]


def child_policy_ids(path: Path) -> dict[str, str]:
    with database(path) as db:
        rows = db.execute(
            "SELECT child_id, id FROM policies WHERE scope = 'CHILD' AND retired_at IS NULL"
        ).fetchall()
    return {str(c): str(p) for c, p in rows}


def expected_entries() -> list[tuple[str, str, Any]]:
    return [(e["domain"], e["category"], None) for e in DATASET["entries"]]


@pytest.fixture
def restart(settings: Settings, fake_clock: FakeClock, fast_hasher: Any) -> Callable[[], Any]:
    def start() -> Any:
        from ogk.bootstrap import build_container  # noqa: PLC0415

        return build_container(settings, clock=fake_clock, hasher=fast_hasher)

    return start


def policy_chain_breaks(restart: Callable[[], Any]) -> tuple[int, int]:
    container = restart()
    try:
        report = container.uow.run(container.business.audit.verify_policy_chains, write=False)
    finally:
        container.engine.dispose()
    return report.records, report.breaks


# ----------------------------------------------------------------------------- the upgrade
def test_the_upgrade_loads_the_v1_entries_and_sets_the_revision_to_1(world: World) -> None:
    assert dataset_rows(world.path) == []
    assert classification_revision(world.path) == 0
    migrate(world.path)
    assert dataset_rows(world.path) == expected_entries()
    assert classification_revision(world.path) == DATASET["version"] == 1


def test_only_active_devices_with_a_state_row_are_raised_by_one(world: World) -> None:
    before = states(world.path)
    raised = set().union(*world.raised.values())
    assert raised | world.unchanged == set(before)
    assert not world.no_row & set(before)
    migrate(world.path)
    after = states(world.path)
    for device in raised:
        assert after[device] == (before[device][0] + 1, 1, None, 1), device
    for device in world.unchanged:
        assert after[device] == before[device], device
    assert set(after) == set(before)  # no row created for a device that never fetched


def test_one_dataset_changed_record_per_child_with_a_raised_device(world: World) -> None:
    existing = records(world.path)
    last_seq = {}
    for r in existing:
        last_seq[r["parent_id"]] = max(last_seq.get(r["parent_id"], 0), r["seq"])
    migrate(world.path)
    after = states(world.path)
    written = records(world.path, "DATASET_CHANGED")
    policies = child_policy_ids(world.path)
    assert sorted(r["child_id"] for r in written) == sorted(world.raised)
    assert world.a2_child not in {r["child_id"] for r in written}
    run_times = {r["origin_run_at"] for r in written}
    assert len(run_times) == 1
    for r in written:
        devices = world.raised[r["child_id"]]
        assert r["seq"] == last_seq[r["parent_id"]] + 1  # chained after the existing records
        assert r["policy_id"] == policies[r["child_id"]]
        assert (r["device_id"], r["policy_version"], r["actor_user_id"]) == (None, None, None)
        assert (r["actor_role"], r["source_ip_enc"], r["origin"]) == ("SYSTEM", None, ORIGIN)
        assert r["occurred_at"] == r["created_at"] == r["origin_run_at"]
        assert (r["previous_value"], r["hash_version"]) == (None, 1)
        assert json.loads(r["new_value"]) == {
            "dataset": "classification",
            "from_version": 0,
            "to_version": 1,
            "added": len(DATASET["entries"]),
            "removed": 0,
            "changed": 0,
            "revisions": {d: after[d][0] for d in devices},
        }
    assert len(records(world.path)) == len(existing) + len(written)


def test_the_policy_chains_verify_with_0_breaks(world: World, restart: Callable[[], Any]) -> None:
    count = len(records(world.path))
    migrate(world.path)
    assert policy_chain_breaks(restart) == (count + len(world.raised), 0)


def test_each_child_history_shows_only_its_own_record(
    world: World, restart: Callable[[], Any]
) -> None:
    migrate(world.path)
    container = restart()
    try:
        history = container.business.policy_history
        for household in (world.a, world.b):
            parent = household.session.user_id
            items, _ = history.page(
                parent, uuid.UUID(household.child_id), before_seq=None, limit=50
            )
            changed = [i for i in items if i.action == "DATASET_CHANGED"]
            assert len(changed) == 1
            assert set(changed[0].new_value["revisions"]) == world.raised[household.child_id]
        a2_items, _ = history.page(
            world.a.session.user_id,
            uuid.UUID(world.a2_child),
            before_seq=None,
            limit=50,
        )
        assert [i.action for i in a2_items if i.action == "DATASET_CHANGED"] == []
    finally:
        container.engine.dispose()


# ----------------------------------------------------------------------------- idempotence
def test_running_it_again_adds_nothing(world: World) -> None:
    migrate(world.path, "0006")  # this revision only; later ones are not re-run
    rows, revision, devices, audit = (
        dataset_rows(world.path),
        classification_revision(world.path),
        states(world.path),
        records(world.path),
    )
    assert rows == expected_entries()
    assert len(records(world.path, "DATASET_CHANGED")) == len(world.raised)
    # Re-run the revision itself (as a restored database stamped at 0005 would): the guard holds.
    command.stamp(alembic_config(world.path), "0005")
    migrate(world.path, "0006")
    assert dataset_rows(world.path) == rows
    assert classification_revision(world.path) == revision
    assert states(world.path) == devices
    assert records(world.path) == audit


# ----------------------------------------------------------------------------- downgrade
def test_downgrade_then_upgrade_is_a_new_dataset_event(
    world: World, restart: Callable[[], Any]
) -> None:
    """Local throwaway databases only: the VPS never downgrades (it restores the backup)."""
    migrate(world.path)
    first_states, first_records = states(world.path), records(world.path)

    downgrade(world.path, "0005")
    assert dataset_rows(world.path) == []
    assert classification_revision(world.path) == 0
    assert states(world.path) == first_states  # revisions only rise
    assert records(world.path) == first_records  # records are append-only

    migrate(world.path)
    assert dataset_rows(world.path) == expected_entries()
    assert classification_revision(world.path) == 1
    again = states(world.path)
    for devices in world.raised.values():
        for device in devices:
            assert again[device][0] == first_states[device][0] + 1
    written = records(world.path, "DATASET_CHANGED")
    assert len(written) == 2 * len(world.raised)
    for child in world.raised:
        mine = [r for r in written if r["child_id"] == child]
        assert mine[1]["seq"] > mine[0]["seq"]
    assert policy_chain_breaks(restart)[1] == 0
