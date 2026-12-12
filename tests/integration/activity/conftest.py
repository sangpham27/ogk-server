"""Shared set-up for the event ingestion tests: an enrolled device that holds its policy, and a
way to call ``IngestEventBatch`` directly (the route is tested in tests/api/device)."""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.activity.application.ingest import BatchResult, Uploader
from ogk.platform.clock import FakeClock
from tests.acceptance.test_q05_q07_policies import Agent, apply, enroll_agent, fingerprint
from tests.api.devices.conftest import Household, admin, db, home, neighbour

__all__ = ["admin", "db", "home", "neighbour"]


def stamp(instant: dt.datetime) -> str:
    return instant.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Device:
    agent: Agent
    uploader: Uploader
    policy_id: str

    @property
    def device_id(self) -> str:
        return self.agent.device_id

    def event(self, clock: FakeClock, **changes: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "ts": stamp(clock.now()),
            "device_id": self.agent.device_id,
            "child_id": str(self.uploader.child_id),
            "type": "app_start",
            "subject": "minecraft.exe",
            "duration_sec": 0,
            "policy_id": self.policy_id,
        }
        body.update(changes)
        return body


def new_device(client: TestClient, household: Household) -> Device:
    agent = enroll_agent(client, household, fingerprint())
    document = apply(client, agent)
    uploader = Uploader(
        device_id=uuid.UUID(agent.device_id),
        child_id=uuid.UUID(document["child_id"]),
        parent_id=household.session.user_id,
    )
    return Device(agent, uploader, document["source"]["policy_id"])


@pytest.fixture
def device(bclient: TestClient, home: Household) -> Device:
    return new_device(bclient, home)


def entries(*bodies: dict[str, Any]) -> list[tuple[uuid.UUID, Any]]:
    return [(uuid.uuid4(), body) for body in bodies]


def ingest(app: Any, device: Device, items: list[tuple[uuid.UUID, Any]]) -> BatchResult:
    service = app.state.container.business.activity.ingest
    result: BatchResult = service.execute(device.uploader, uuid.uuid4(), items)
    return result


def outcomes(result: BatchResult) -> list[tuple[str, str | None]]:
    return [(r.outcome.value, None if r.reason is None else r.reason.value) for r in result.results]
