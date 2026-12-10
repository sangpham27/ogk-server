"""A device's effective revision only goes up (task T322; US3.8, US3.9, edge case "Time zone
change"; FR-097, SC-018).

Hypothesis draws sequences of operations on a fresh child with three enrolled devices: child
publishes, device override sets and removals, revocations and removals, signing-key rotations
(the running signer is replaced, as a restart with a new key would), and child time-zone changes.
After each operation, and again after every ACTIVE device's agent has synced (heartbeat, then the
signed fetch), the revisions in ``device_policy_state`` (1 for a device without a row) must match
a model:

- a child publish raises every ACTIVE device the child policy governs by exactly one;
- an override set or removal raises that device by one while it is ACTIVE; a REVOKED device's
  override may still be edited without a raise, a REMOVED device's is 404;
- a time-zone change raises every ACTIVE device of the child by one (its document changes);
- a key rotation changes nothing until a device syncs; then each ACTIVE device rises by one;
- revoke and remove change no revision, and a REVOKED or REMOVED device never changes again;
- a sync changes nothing else; no revision ever decreases.

Each simulated agent accepts its documents in strictly increasing order, and every envelope it
saw, offered again at the end, is ignored (0 documents with a lower or equal revision).
"""

from __future__ import annotations

import base64
import itertools
import sqlite3
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.security.keys_cli import generate_dev_keys
from ogk.platform.security.signing import PolicySigner
from tests._support.accounts import API, create_child
from tests.agent_sim.client import Computer, HttpTransport, SimulatedAgent
from tests.agent_sim.state import StateStore
from tests.api.devices.conftest import Household, enroll, new_code
from tests.api.policies.conftest import content, publish, publish_override, remove_override

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-097", "SC-018")]

DEVICES = 3
ZONES = ("Europe/Berlin", "America/New_York", "Asia/Tokyo", "Pacific/Auckland")
SEQ = itertools.count(1)

device_index = st.integers(min_value=0, max_value=DEVICES - 1)
operation = st.one_of(
    st.just(("publish",)),
    st.tuples(st.just("override"), device_index),
    st.tuples(st.just("unoverride"), device_index),
    st.tuples(st.just("revoke"), device_index),
    st.tuples(st.just("remove"), device_index),
    st.just(("rotate",)),
    st.just(("timezone",)),
)


@pytest.fixture
def business_app(
    settings: Settings,
    migrated_db: Any,
    fake_clock: FakeClock,
    fast_hasher: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """The business application with room for every example's enrollments."""
    import ogk.modules.devices.application.services as device_services  # noqa: PLC0415
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.main import create_app  # noqa: PLC0415

    monkeypatch.setattr(device_services, "ENROLLMENT_LIMIT", 10_000)
    return create_app(
        settings,
        build_container(settings, clock=fake_clock, hasher=fast_hasher),
        start_jobs=False,
    )


def rotated_keys(app: Any) -> dict[str, str]:
    """Key id -> base64 public key of every rotation made on this application."""
    if not hasattr(app.state, "rotated_keys"):
        app.state.rotated_keys = {}
    keys: dict[str, str] = app.state.rotated_keys
    return keys


class World:
    """One example: a fresh child, its devices and agents, and the model's expectations."""

    def __init__(
        self, app: Any, client: TestClient, home: Household, db: sqlite3.Connection, tmp: Path
    ) -> None:
        self.app, self.client, self.home, self.db = app, client, home, db
        created = create_child(client, home.session, display_name=f"Kid {next(SEQ)}")
        assert created.status_code == 201, created.text
        self.child_id: str = created.json()["id"]
        self.child_version: int = created.json()["version"]
        self.zone = "Europe/Berlin"
        self.policy_version = 1
        self.household = Household(home.session, self.child_id)
        self.status = ["ACTIVE"] * DEVICES
        self.override = [0] * DEVICES  # active override version, 0: none
        self.agents: list[SimulatedAgent] = []
        self.seen: list[list[dict[str, Any]]] = [[] for _ in range(DEVICES)]
        self.accepted: list[list[int]] = [[] for _ in range(DEVICES)]
        for i in range(DEVICES):
            agent = SimulatedAgent(
                HttpTransport(client),
                StateStore(tmp / f"{self.child_id}-{i}.json"),
                Computer(f"fp-property-{uuid.uuid4().hex}"),
            )
            body = enroll(
                client, new_code(client, self.household), fingerprint=agent.computer.fingerprint
            )
            assert body.status_code == 201, body.text
            agent.state = agent.state.__class__(
                device_id=body.json()["device_id"],
                child_id=self.child_id,
                fingerprint=agent.computer.fingerprint,
                access_token=body.json()["access_token"],
                refresh_token=body.json()["refresh_token"],
                signing_key_id=body.json()["signing_key_id"],
                signing_public_key=body.json()["policy_signing_public_key"],
            )
            # Keys rotated in earlier examples stay active (the signer is replaced in place), and
            # the enrollment route still returns the startup key: pin them as installer keys.
            agent.installer_keys.update(rotated_keys(app))
            self.agents.append(agent)

    # ------------------------------------------------------------------ reading
    def revisions(self) -> list[int]:
        out = []
        for agent in self.agents:
            row = self.db.execute(
                "SELECT effective_revision FROM device_policy_state WHERE device_id = ?",
                (agent.state.device_id,),
            ).fetchone()
            out.append(1 if row is None else int(row[0]))
        return out

    def active(self, i: int) -> bool:
        return self.status[i] == "ACTIVE"

    # ------------------------------------------------------------------ operations
    def apply(self, op: tuple[Any, ...]) -> list[int]:
        """Run the operation; return the expected change per device (before any sync)."""
        handler = getattr(self, f"_{op[0]}")
        delta: list[int] = handler(*op[1:])
        return delta

    def _publish(self) -> list[int]:
        response = publish(
            self.client,
            self.household,
            self.policy_version,
            content(weekday_quota_min=30 + self.policy_version),
        )
        assert response.status_code == 201, response.text
        self.policy_version += 1
        return [1 if self.active(i) and not self.override[i] else 0 for i in range(DEVICES)]

    def _override(self, i: int) -> list[int]:
        response = publish_override(
            self.client,
            self.home,
            str(self.agents[i].state.device_id),
            self.override[i],
            content(weekday_quota_min=20 + self.override[i]),
        )
        if self.status[i] == "REMOVED":
            assert response.status_code == 404, response.text
            return [0] * DEVICES
        # A REVOKED device's override may still be edited; only an ACTIVE device is raised.
        assert response.status_code == 201, response.text
        self.override[i] += 1
        return [1 if j == i and self.active(i) else 0 for j in range(DEVICES)]

    def _unoverride(self, i: int) -> list[int]:
        response = remove_override(self.client, self.home, str(self.agents[i].state.device_id))
        if self.status[i] == "REMOVED" or not self.override[i]:
            assert response.status_code == 404, response.text
            return [0] * DEVICES
        assert response.status_code == 204, response.text
        self.override[i] = 0
        return [1 if j == i and self.active(i) else 0 for j in range(DEVICES)]

    def _revoke(self, i: int) -> list[int]:
        device_id = str(self.agents[i].state.device_id)
        response = self.client.post(
            f"{API}/devices/{device_id}/revoke", headers=self.home.session.headers()
        )
        if self.status[i] == "ACTIVE":
            assert response.status_code == 200, response.text
            self.status[i] = "REVOKED"
        else:
            assert response.status_code >= 400
        return [0] * DEVICES

    def _remove(self, i: int) -> list[int]:
        device_id = str(self.agents[i].state.device_id)
        response = self.client.delete(
            f"{API}/devices/{device_id}", headers=self.home.session.headers()
        )
        if self.status[i] != "REMOVED":
            assert response.status_code == 204, response.text
            self.status[i] = "REMOVED"
        else:
            assert response.status_code >= 400
        return [0] * DEVICES

    def _rotate(self) -> list[int]:
        key_id = f"k{next(SEQ)}"
        signer = PolicySigner(generate_dev_keys()["OGK_POLICY_SIGNING_KEY"], key_id)
        ctx = self.app.state.container.business.policies.ctx
        object.__setattr__(ctx, "signer", signer)  # a restart with a new key, in place
        public = base64.b64encode(signer.public_key_raw()).decode()
        rotated_keys(self.app)[key_id] = public
        for agent in self.agents:
            agent.installer_keys[key_id] = public
        return [0] * DEVICES  # nothing until the devices sync

    def _timezone(self) -> list[int]:
        self.zone = ZONES[(ZONES.index(self.zone) + 1) % len(ZONES)]
        response = self.client.patch(
            f"{API}/children/{self.child_id}",
            json={"time_zone": self.zone, "version": self.child_version},
            headers=self.home.session.headers(),
        )
        assert response.status_code == 200, response.text
        self.child_version = response.json()["version"]
        return [1 if self.active(i) else 0 for i in range(DEVICES)]

    def sync(self) -> None:
        """Every ACTIVE device's agent: a heartbeat (it fetches when behind), then the fetch."""
        for i, agent in enumerate(self.agents):
            if not self.active(i):
                continue
            agent.heartbeat()
            agent.sync_policy()
            served = self.client.get(
                f"{API}/device/policy",
                headers={"Authorization": f"Bearer {agent.state.access_token}"},
            )
            assert served.status_code == 200, served.text
            self.seen[i].append(served.json())
            if not self.accepted[i] or self.accepted[i][-1] != agent.state.applied_revision:
                self.accepted[i].append(agent.state.applied_revision)


@settings(
    max_examples=30,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(ops=st.lists(operation, min_size=1, max_size=8))
def test_effective_revisions_only_go_up(
    business_app: Any,
    bclient: TestClient,
    home: Household,
    *,
    db: sqlite3.Connection,
    tmp_path: Path,
    ops: list[tuple[Any, ...]],
) -> None:
    world = World(business_app, bclient, home, db, tmp_path)
    world.sync()
    for op in ops:
        before = world.revisions()
        frozen = [i for i in range(DEVICES) if not world.active(i)]
        delta = world.apply(op)
        after = world.revisions()
        assert after == [b + d for b, d in zip(before, delta, strict=True)], (op, before, after)
        world.sync()
        synced = world.revisions()
        expected = [
            a + (1 if op[0] == "rotate" and world.active(i) else 0) for i, a in enumerate(after)
        ]
        assert synced == expected, (op, after, synced)
        for i in frozen:
            assert synced[i] == before[i], ("a revoked or removed device changed", op)

    for i, agent in enumerate(world.agents):
        assert world.accepted[i] == sorted(set(world.accepted[i]))  # strictly increasing
        for envelope in world.seen[i]:
            assert agent.apply_envelope(envelope) is None  # lower or equal: ignored
