"""The reconnect herd after a dataset release (task T344, lock-in; research R-56; plan risk
"Reconnect herd"; FR-107, SC-022).

300 ACTIVE devices of one child hold the maximum-size document (every category blocked, 500
application rules and 1000 domain rules) at the release before the dataset, so each has its
state row. Migration 0006 raises all of them by one; the service starts again and each device
fetches once. All hold the new revision within 60 s, each revision is compiled exactly once,
and the process RSS grows by at most 64 MiB over the fetches. The process holds the server and
the test client, so the RSS is an upper bound for the server. Values go to the
``restart_herd`` (per fetch) and ``restart_herd_total`` reports; group (k) re-measures on the VPS.
"""

from __future__ import annotations

import gc
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.policies.domain.effective import EffectivePolicyCompiler, EffectivePolicyInputs
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from tests._support.accounts import API
from tests._support.db import migrate
from tests.api.devices.conftest import EnrolledDevice, Household, enroll_new
from tests.api.policies.conftest import bearer, publish
from tests.perf.harness import Measurement, rss_bytes, stopwatch
from tests.unit.policies.test_document_size import maximum_content

pytestmark = [pytest.mark.perf, pytest.mark.req("FR-107", "SC-022")]

DEVICES = 300
LIMIT_SEC = 60.0
LIMIT_MIB = 64.0
MIB = 1024 * 1024


def build_app(settings: Settings, clock: FakeClock, hasher: Any, mp: pytest.MonkeyPatch) -> Any:
    import ogk.modules.devices.application.services as device_services  # noqa: PLC0415
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.main import create_app  # noqa: PLC0415

    mp.setattr(device_services, "ENROLLMENT_LIMIT", DEVICES + 10)
    return create_app(
        settings, build_container(settings, clock=clock, hasher=hasher), start_jobs=False
    )


@pytest.fixture
def migrated_db(settings: Settings) -> Path:
    """The release before the dataset: a database at 0005."""
    target = settings.database_file
    target.parent.mkdir(parents=True, exist_ok=True)
    migrate(target, "0005")
    return target


@pytest.fixture
def business_app(
    settings: Settings,
    migrated_db: Path,
    fake_clock: FakeClock,
    fast_hasher: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> Any:
    """The business application with room for 300 enrollments in one window."""
    return build_app(settings, fake_clock, fast_hasher, monkeypatch)


def fetch(client: TestClient, device: EnrolledDevice) -> int:
    response = client.get(f"{API}/device/policy", headers=bearer(device.access_token))
    assert response.status_code == 200, response.text
    revision: int = response.json()["effective_revision"]
    return revision


@pytest.fixture
def compiled(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """How many times each (device, revision) is compiled."""
    calls: Counter[str] = Counter()
    original = EffectivePolicyCompiler.canonical

    def counting(self: EffectivePolicyCompiler, inputs: EffectivePolicyInputs) -> bytes:
        calls[f"{inputs.device_id}@{inputs.effective_revision}"] += 1
        return original(self, inputs)

    monkeypatch.setattr(EffectivePolicyCompiler, "canonical", counting)
    return calls


def test_300_devices_fetch_the_dataset_release_once_each_within_60_s(
    *,
    bclient: TestClient,
    home: Household,
    settings: Settings,
    fake_clock: FakeClock,
    fast_hasher: Any,
    monkeypatch: pytest.MonkeyPatch,
    compiled: Counter[str],
) -> None:
    assert publish(bclient, home, 1, maximum_content()).status_code == 201
    devices = [
        enroll_new(bclient, home, fingerprint=f"fp-herd-device-{i:04d}") for i in range(DEVICES)
    ]
    held = {fetch(bclient, d) for d in devices}  # each device holds a document: its state row
    assert len(held) == 1
    (before_release,) = held

    migrate(settings.database_file)  # 0006 raises every ACTIVE device by one
    compiled.clear()
    with TestClient(
        build_app(settings, fake_clock, fast_hasher, monkeypatch), base_url="https://testserver"
    ) as client:
        assert fetch(client, devices[0]) == before_release + 1  # warms the new process
        gc.collect()
        rss_before = rss_bytes()
        measurement = Measurement(
            "restart_herd",
            unit="s",
            clock="wall",
            limit=LIMIT_SEC,
            description=f"{DEVICES} devices each fetch the maximum document once after 0006",
        )
        with stopwatch() as total:
            for device in devices[1:]:
                with stopwatch() as one:
                    revision = fetch(client, device)
                assert revision == before_release + 1
                measurement.record(one())
            seconds = total()
        gc.collect()
        grown = (rss_bytes() - rss_before) / MIB

    measurement.write()
    herd = Measurement(
        "restart_herd_total",
        unit="s",
        clock="wall",
        limit=LIMIT_SEC,
        description=f"the last {DEVICES - 1} fetches together; RSS growth over them in MiB",
    )
    herd.record(seconds, rss_growth_mib=round(grown, 2), rss_limit_mib=LIMIT_MIB)
    herd.write()
    assert len(compiled) == DEVICES
    assert set(compiled.values()) == {1}
    assert seconds <= LIMIT_SEC
    assert grown <= LIMIT_MIB
