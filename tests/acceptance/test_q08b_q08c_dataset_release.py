"""Quickstart Q8b and Q8c as user journeys (task T128; US4.10 - US4.12, US4.14).

The household is built through the API on a database at 0005 (the release before the dataset),
the app is stopped, the database is upgraded to head as a release would do (migration 0006,
T135), and a new app starts over it: the restart of research R-51. Each journey is red until
the GREEN task named in its marker completes it. The timing bound after the restart (60 s ± 5 s
from the first successful contact, from the worst-case backoff) is checked on the virtual clock
by T343; here the order and content of the delivery are checked.
"""

from __future__ import annotations

import contextlib
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.devices.application.ports import NoDeactivationStep, NoGrantedTime
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests._support.accounts import API
from tests._support.db import migrate
from tests.acceptance.test_q05_q07_policies import (
    Agent,
    apply,
    content,
    enroll_agent,
    fingerprint,
    heartbeat,
    publish,
)
from tests.api.devices.conftest import Household, new_household, revoke

pytestmark = pytest.mark.req("FR-033", "FR-035", "FR-103", "FR-104", "FR-105", "FR-107")

CLASSIFIED = ("EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE")
ORIGIN = "migration:0006_seed_classification"


@pytest.fixture
def migrated_db(settings: Settings) -> Path:
    """This module starts from the release before the dataset: a database at 0005."""
    target = settings.database_file
    target.parent.mkdir(parents=True, exist_ok=True)
    migrate(target, "0005")
    return target


@pytest.fixture
def restart(settings: Settings, fake_clock: FakeClock, fast_hasher: Any) -> Callable[[], Any]:
    """A new application over the same data directory, clock and keys: the service restarted."""

    def start() -> Any:
        from ogk.bootstrap import build_container  # noqa: PLC0415
        from ogk.main import create_app  # noqa: PLC0415

        container = build_container(settings, clock=fake_clock, hasher=fast_hasher)
        return create_app(settings, container)

    return start


@contextlib.contextmanager
def running(app: Any) -> Iterator[TestClient]:
    with TestClient(app, base_url="https://testserver") as client:
        yield client


@contextlib.contextmanager
def database(path: Path) -> Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as connection:
        yield connection


def revisions(path: Path) -> dict[str, int]:
    with database(path) as db:
        rows = db.execute("SELECT device_id, effective_revision FROM device_policy_state")
        return {str(d): int(r) for d, r in rows}


def dataset_records(path: Path) -> list[tuple[str, str, str | None, str]]:
    with database(path) as db:
        rows = db.execute(
            "SELECT child_id, actor_role, source_ip_enc, origin FROM policy_audit_records"
            " WHERE action = 'DATASET_CHANGED' ORDER BY seq"
        ).fetchall()
    return [(str(c), r, ip, o) for c, r, ip, o in rows]


def upgrade_like_a_release(path: Path, tmp_path: Path) -> None:
    """Back up, then upgrade to head while no app is running (vps.md, "Updating")."""
    shutil.copyfile(path, tmp_path / "pre-update.sqlite3")
    migrate(path)


# ----------------------------------------------------------------------------- Q8c
@pytest.mark.req("SC-022")
def test_q8c_a_dataset_release_reaches_every_device_after_the_restart(
    business_app: Any,
    admin: Any,
    *,
    settings: Settings,
    restart: Callable[[], Any],
    tmp_path: Path,
    fake_clock: FakeClock,
) -> None:
    devices = business_app.state.container.business.devices
    object.__setattr__(devices.ctx, "deactivation", NoDeactivationStep())  # the database is at 0005
    object.__setattr__(devices.ctx, "granted_time", NoGrantedTime())
    with running(business_app) as old:  # the release before the dataset
        home: Household = new_household(business_app, old, admin, "release@example.test")
        pushed = enroll_agent(old, home, fingerprint())
        polling = enroll_agent(old, home, fingerprint())
        never_fetched = enroll_agent(old, home, fingerprint())
        gone = enroll_agent(old, home, fingerprint())
        for agent in (pushed, polling, gone):
            apply(old, agent)
        assert revoke(old, home, gone.device_id).status_code == 200
    # The service is stopped for the update.

    path = settings.database_file
    before = revisions(path)
    upgrade_like_a_release(path, tmp_path)
    after = revisions(path)
    # US4.14: every ACTIVE device holding a document is raised by exactly one; others unchanged.
    assert after == {
        **before,
        pushed.device_id: before[pushed.device_id] + 1,
        polling.device_id: before[polling.device_id] + 1,
    }
    assert never_fetched.device_id not in after
    # One SYSTEM record per affected child policy, with the migration's origin and no address.
    assert dataset_records(path) == [(home.child_id, "SYSTEM", None, ORIGIN)]

    with running(restart()) as client:
        # WebSocket agent: hello already shows the higher revision; its heartbeat asks to sync.
        with client.websocket_connect(f"{API}/device/ws", headers=pushed.headers()) as ws:
            hello = ws.receive_json()
            assert hello["payload"]["latest_effective_revision"] == after[pushed.device_id]
        for agent in (pushed, polling):
            beat = heartbeat(client, agent, fake_clock)
            assert beat.status_code == 200, beat.text
            assert beat.json()["sync_required"] is True
            document = apply(client, agent)
            assert document["effective_revision"] == after[agent.device_id]
            assert document["classification_revision"] == 1
        assert apply(client, never_fetched)["classification_revision"] == 1

    # A second upgrade changes nothing.
    migrate(path)
    assert revisions(path) == {**after, never_fetched.device_id: 1}
    assert len(dataset_records(path)) == 1


# ----------------------------------------------------------------------------- Q8b
@pytest.mark.req("SC-020")
def test_q8b_the_dataset_is_shipped_listed_and_expanded_in_the_document(
    business_app: Any,
    admin: Any,
    *,
    settings: Settings,
    restart: Callable[[], Any],
    tmp_path: Path,
    fake_clock: FakeClock,
) -> None:
    with running(business_app) as old:
        home: Household = new_household(business_app, old, admin, "dataset@example.test")
        agent: Agent = enroll_agent(old, home, fingerprint())
        assert apply(old, agent)["classification_revision"] == 0  # no dataset before 0006
    upgrade_like_a_release(settings.database_file, tmp_path)

    with running(restart()) as client:
        # US4.10: at least 200 domains, at least 20 in each classified category, none unclassified.
        listed = client.get(f"{API}/domain-categories", headers=home.session.headers())
        assert listed.status_code == 200, listed.text
        counts = {c["code"]: c["classified_domains"] for c in listed.json()}
        assert set(counts) == {*CLASSIFIED, "UNCLASSIFIED"}
        assert all(counts[code] >= 20 for code in CLASSIFIED)
        assert counts["UNCLASSIFIED"] == 0
        assert sum(counts.values()) >= 200

        # US4.12: every category lists its sorted domains; blocking GAMING keeps the same list.
        document = apply(client, agent)
        for code in CLASSIFIED:
            domains = document["categories"][code]["domains"]
            assert len(domains) == counts[code]
            assert domains == sorted(domains)
        assert document["categories"]["UNCLASSIFIED"]["domains"] == []
        games = document["categories"]["GAMING"]["domains"]
        blocked = content(categories={**content()["categories"], "GAMING": "BLOCK"})
        assert publish(client, home, 1, blocked).status_code == 201
        again = apply(client, agent)["categories"]["GAMING"]
        assert (again["action"], again["domains"]) == ("BLOCK", games)
        lookup = client.get(
            f"{API}/domain-classifications/{games[0]}", headers=home.session.headers()
        )
        assert (lookup.status_code, lookup.json()["category"]) == (200, "GAMING")
