"""The device purge stops before the next device once its run is cancelled (research R-07,
R-68; the job runner's shutdown wait, 2026-12-13).

``JobRunner.stop`` waits for a run in progress and cancels its token, so every job must reach a
safe point quickly. The purge checked its token only between chunks of 100 devices, and one
device's purge is one transaction; it now also checks before each device. A cancelled run keeps
what it already purged (each device commits on its own) and leaves the rest for the next run.
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.devices.application.services import DevicesServices
from ogk.platform.clock import FakeClock
from ogk.platform.jobs import CancelToken
from tests.api.devices.conftest import Household, remove
from tests.integration.activity.conftest import new_device

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-021a", "FR-078")]


def remaining(db: sqlite3.Connection, ids: list[str]) -> int:
    marks = ", ".join("?" for _ in ids)
    return int(db.execute(f"SELECT count(*) FROM devices WHERE id IN ({marks})", ids).fetchone()[0])  # noqa: S608 - placeholders only


def test_a_cancelled_purge_stops_before_the_next_device(  # noqa: PLR0917 - fixtures
    business_app: Any,
    bclient: TestClient,
    home: Household,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    services: DevicesServices = business_app.state.container.business.devices
    ids = [new_device(bclient, home).device_id for _ in range(3)]
    for device_id in ids:
        assert remove(bclient, home, device_id).status_code == 204
    fake_clock.advance(days=95)
    services.cleanup.run(CancelToken())  # expired credentials first, as the jobs do

    token = CancelToken()
    purge = services.purge
    original = purge._purge

    def purge_then_stop(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        token.cancel()  # stop() arrives while the first device is being purged
        return result

    monkeypatch.setattr(purge, "_purge", purge_then_stop)
    assert purge.run(token) == 1
    assert remaining(db, ids) == 2  # the first stays purged; the others wait for the next run

    monkeypatch.undo()
    assert services.purge.run(CancelToken()) == 2
    assert remaining(db, ids) == 0
