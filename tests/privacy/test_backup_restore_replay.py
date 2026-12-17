"""A restore never serves deleted data: the start-up journal replay (task T183; US8.9; FR-129,
SC-033; research R-93; Contract Pack v1.7.0 ``healthReady``).

Each test runs the real lifespan on a database file: it stops the app, copies a backup taken
before a deletion back over the file (``-wal`` and ``-shm`` removed, as vps.md says) and starts
it again.

- The lifespan finishes the replay before it serves anything: the missing requests, tombstones
  and instructions are re-created, a deleted child is erased again with its devices back in
  ``DELETION_PENDING``, the server deletions completed and ``applied_seq`` raised. Exactly one
  household record per re-applied deletion (``ACTIVITY_DELETION_REQUESTED`` or
  ``CHILD_DELETED``, actor ``SYSTEM``, origin ``startup:replay``, no address; analysis M3), and
  both audit chains verify. An agent sending its old events again is answered ``DUPLICATE`` or
  ``DISCARDED``; nothing deleted comes back.
- A normal restart (nothing missing) and a second start after a restore replay nothing and add
  no record.
- **Too old**: the journal was pruned past the backup's ``applied_seq``: the start is refused
  (``StartupRefused``) and nothing is served.
- **Crash gap**: a request committed without its journal line is journaled at the next start.
- ``/health/ready`` is 503 while the replay flag is unset (the flag is a guard; analysis H3).
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.privacy.infrastructure.journal import DeletionJournal
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.instance import StartupRefused
from tests._support.accounts import API, bootstrap_admin, create_child, sign_in
from tests.acceptance.test_q05_q07_policies import Agent
from tests.acceptance.test_q09_events import entry, event, outcomes, upload
from tests.acceptance.test_q13_q19_privacy import accepted, events_of, ready
from tests.api.devices.conftest import Household, new_household

pytestmark = [pytest.mark.req("FR-129", "SC-033")]

REPLAY = "startup:replay"


@contextmanager
def started(settings: Settings, clock: FakeClock, hasher: Any) -> Iterator[tuple[Any, TestClient]]:
    """The full application through its lifespan (the replay runs before the client is usable)."""
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.main import create_app  # noqa: PLC0415

    app = create_app(
        settings, build_container(settings, clock=clock, hasher=hasher), start_jobs=False
    )
    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as client:
        yield app, client


def backup(settings: Settings, target: Path) -> None:
    source = sqlite3.connect(settings.database_file)
    copy = sqlite3.connect(target)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()


def restore(settings: Settings, copy: Path) -> None:
    """vps.md: install the backup over the database file, remove ``-wal`` and ``-shm``."""
    shutil.copyfile(copy, settings.database_file)
    for suffix in ("-wal", "-shm"):
        Path(f"{settings.database_file}{suffix}").unlink(missing_ok=True)


def open_db(settings: Settings) -> sqlite3.Connection:
    db = sqlite3.connect(settings.database_file, isolation_level=None)
    db.row_factory = sqlite3.Row
    return db


def run(app: Any, job: str) -> None:
    assert app.state.container.jobs.run_once(job)


def replay_records(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM household_audit_records WHERE origin = ? ORDER BY seq", (REPLAY,)
    ).fetchall()


def household_records(db: sqlite3.Connection) -> int:
    return int(db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0])


def applied_seq(db: sqlite3.Connection) -> int:
    return int(db.execute("SELECT applied_seq FROM deletion_journal_state").fetchone()[0])


def verify_chains(app: Any) -> list[int]:
    container = app.state.container
    audit = container.business.audit
    reports = container.uow.run(
        lambda u: (audit.verify_household_chains(u), audit.verify_policy_chains(u)), write=False
    )
    return [r.breaks for r in reports]


@dataclass
class World:
    home: Household
    kid: Household
    agent: Agent
    kid_agent: Agent
    old_event: dict[str, Any]


@pytest.fixture
def world(settings: Settings, migrated_db: Path, fake_clock: FakeClock, fast_hasher: Any) -> World:
    del migrated_db
    with started(settings, fake_clock, fast_hasher) as (app, client):
        account = bootstrap_admin(app)
        admin = sign_in(app, account.email, account.password)
        home = new_household(app, client, admin, "parent@example.test")
        created = create_child(client, home.session, display_name="Second")
        kid = Household(home.session, created.json()["id"])
        agent, document = ready(client, home)
        kid_agent, _ = ready(client, kid)
        old_event = entry(event(agent, document, fake_clock))
        assert set(outcomes(upload(client, agent, [old_event])).values()) == {("ACCEPTED", None)}
    return World(home, kid, agent, kid_agent, old_event)


def delete_both(client: TestClient, app: Any, world: World) -> tuple[str, str]:
    activity = accepted(client, world.home)["id"]
    deleted = client.delete(
        f"{API}/children/{world.kid.child_id}", headers=world.kid.session.headers()
    )
    assert deleted.status_code == 202, deleted.text
    run(app, "privacy_deletions")
    return activity, deleted.json()["id"]


# ----------------------------------------------------------------------------- a normal restore
def test_a_restore_replays_every_deletion_before_serving(
    settings: Settings,
    world: World,
    fake_clock: FakeClock,
    fast_hasher: Any,
    tmp_path: Path,
) -> None:
    copy = tmp_path / "backup.sqlite3"
    backup(settings, copy)  # taken before the deletions
    with started(settings, fake_clock, fast_hasher) as (app, client):
        activity, child = delete_both(client, app, world)
    restore(settings, copy)
    db = open_db(settings)
    assert events_of(db, world.home.child_id) == 1  # the restored file holds the event again
    before = household_records(db)

    with started(settings, fake_clock, fast_hasher) as (app, client):
        # Nothing is served before the replay is done: the first request already sees it.
        assert client.get("/api/v1/health/ready").status_code == 200
        assert events_of(db, world.home.child_id) == 0
        requests = {
            r["id"]: (r["scope"], r["server_status"], r["journal_seq"])
            for r in db.execute("SELECT * FROM data_deletion_requests")
        }
        assert requests == {
            activity: ("ACTIVITY", "COMPLETED", 1),
            child: ("CHILD", "COMPLETED", 2),
        }
        tombstones = db.execute("SELECT count(*) FROM deletion_tombstones").fetchone()[0]
        assert tombstones == 2
        kid = db.execute(
            "SELECT age_band, time_zone, deleted_at FROM children WHERE id = ?",
            (world.kid.child_id,),
        ).fetchone()
        assert (kid["age_band"], kid["time_zone"]) == ("AGE_6_11", "UTC")
        assert kid["deleted_at"] is not None
        status = db.execute(
            "SELECT status FROM devices WHERE id = ?", (world.kid_agent.device_id,)
        ).fetchone()[0]
        assert status == "DELETION_PENDING"
        instructions = db.execute(
            "SELECT status FROM device_deletion_instructions WHERE device_id = ?",
            (world.kid_agent.device_id,),
        ).fetchall()
        assert [i[0] for i in instructions] == ["PENDING"]
        assert applied_seq(db) == 2
        records = replay_records(db)
        assert [(r["action"], r["actor_type"]) for r in records] == [
            ("ACTIVITY_DELETION_REQUESTED", "SYSTEM"),
            ("CHILD_DELETED", "SYSTEM"),
        ]
        assert all(r["source_ip_enc"] is None for r in records)
        assert household_records(db) == before + 2
        assert verify_chains(app) == [0, 0]
        # An agent that sends its old event again gets no data back in.
        again = outcomes(upload(client, world.agent, [world.old_event]))
        assert {o for o, _ in again.values()} <= {"DUPLICATE", "DISCARDED"}
        assert events_of(db, world.home.child_id) == 0

    with started(settings, fake_clock, fast_hasher):  # a second start: idempotent
        assert household_records(db) == before + 2
        assert applied_seq(db) == 2


def test_a_normal_restart_replays_nothing(  # unmarked: holds before T194 too (a regression)
    settings: Settings, world: World, fake_clock: FakeClock, fast_hasher: Any
) -> None:
    with started(settings, fake_clock, fast_hasher) as (app, client):
        delete_both(client, app, world)
    db = open_db(settings)
    before = household_records(db)
    with started(settings, fake_clock, fast_hasher):
        assert household_records(db) == before
        assert replay_records(db) == []
        assert applied_seq(db) == 2


# ----------------------------------------------------------------------------- too old
def test_a_backup_older_than_the_journal_covers_refuses_the_start(
    settings: Settings,
    world: World,
    fake_clock: FakeClock,
    fast_hasher: Any,
    tmp_path: Path,
) -> None:
    copy = tmp_path / "backup.sqlite3"
    backup(settings, copy)  # applied_seq 0
    with started(settings, fake_clock, fast_hasher) as (app, client):
        delete_both(client, app, world)
    fake_clock.advance(days=31)
    DeletionJournal(settings.data_dir).prune(fake_clock.now())  # pruned_through = 2
    restore(settings, copy)
    with (
        pytest.raises(StartupRefused, match="older than the deletion journal covers"),
        started(settings, fake_clock, fast_hasher),
    ):
        pytest.fail("the application must not serve")  # pragma: no cover


# ----------------------------------------------------------------------------- crash gap
class FailingJournal:
    def __init__(self, real: Any) -> None:
        self._real = real

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def append(self, new: Any) -> Any:
        raise OSError("disk full")


def test_a_request_committed_without_its_journal_line_is_journaled_at_start(
    settings: Settings, world: World, fake_clock: FakeClock, fast_hasher: Any
) -> None:
    with started(settings, fake_clock, fast_hasher) as (app, client):
        ctx = app.state.container.business.privacy.ctx
        ctx.journal = FailingJournal(ctx.journal)
        failed = client.post(
            f"{API}/children/{world.home.child_id}/activity-deletions",
            json={},
            headers=world.home.session.headers(),
        )
        assert failed.status_code == 500
    db = open_db(settings)
    assert db.execute("SELECT journal_seq FROM data_deletion_requests").fetchone()[0] is None
    before = household_records(db)
    with started(settings, fake_clock, fast_hasher):
        assert db.execute("SELECT journal_seq FROM data_deletion_requests").fetchone()[0] == 1
        assert len(DeletionJournal(settings.data_dir).read().entries) == 1
        assert applied_seq(db) == 1
        assert household_records(db) == before  # nothing re-applied: no record


# ----------------------------------------------------------------------------- readiness
def test_readiness_is_503_while_the_replay_flag_is_unset(
    settings: Settings, world: World, fake_clock: FakeClock, fast_hasher: Any
) -> None:
    del world
    with started(settings, fake_clock, fast_hasher) as (app, client):
        assert client.get("/api/v1/health/ready").status_code == 200
        app.state.container.startup_complete = False
        assert client.get("/api/v1/health/ready").status_code == 503
