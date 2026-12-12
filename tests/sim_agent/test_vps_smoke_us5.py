"""The VPS smoke test for User Story 5 (scripts/vps_smoke_us5.py; vps.md step 11; task T366,
lock-in).

The script's flow runs in-process against the test app at migration head, through one
TestClient, so a broken smoke test is found here and not during a deployment. Its report never
contains e-mail addresses or event content and shows the host only as ``<host>``; the sentinel
reaches no log line, and nothing is stored for the revoked device's last upload.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from scripts import vps_smoke_us5 as smoke

from ogk.platform.clock import FakeClock
from ogk.platform.logging import JsonFormatter
from tests._support.accounts import bootstrap_admin

pytestmark = [
    pytest.mark.sim_agent,
    pytest.mark.req("FR-050", "FR-052", "FR-053a", "FR-114", "SC-025"),
]


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    lines: list[str] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(JsonFormatter().format(record))
            lines.append(logging.Formatter().format(record))

    handler, root = Keep(logging.DEBUG), logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield lines
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def test_the_smoke_flow_passes_against_the_app(
    business_app: Any,
    bclient: TestClient,
    *,
    fake_clock: FakeClock,
    tmp_path: Path,
    db: sqlite3.Connection,
    log_lines: list[str],
) -> None:
    admin = bootstrap_admin(business_app)
    report = smoke.Report5(None)
    sentinel_id = smoke.run(
        bclient,
        admin.email,
        admin.password,
        report,
        state_dir=tmp_path,
        now=fake_clock.now,
    )
    assert report.failures == 0, report.lines
    text = "\n".join(report.lines)
    for label in (
        "a batch with one valid event of each of the 9 types is ACCEPTED",
        "the same batch again is DUPLICATE for every event",
        "a mixed batch is answered per event: ACCEPTED, PROHIBITED_FIELD, INVALID_SUBJECT",
        "the sentinel appears in no response",
        "501 events are 413 BATCH_TOO_LARGE",
        "a repeated event_id is 422 MALFORMED_BATCH",
        "an event naming another device is REJECTED DEVICE_MISMATCH",
        "a batch of 500 valid events is ACCEPTED",
        "an upload after the revoke is 403 DEVICE_REVOKED",
        "the agent wiped its state",
        "the parent removes the device (204)",
    ):
        assert f"[PASS] {label}" in text, label
    assert "@" not in text
    assert "<host>" in text
    assert f"sentinel run id: {sentinel_id}" in text
    assert "zqsentinel" not in text  # the id is printed, never the sentinel itself
    assert not any(sentinel_id in line for line in log_lines)
    # 9 + 1 + 500 accepted; the event queued before the revoke was never stored.
    assert db.execute("SELECT count(*) FROM activity_events").fetchone()[0] == 9 + 1 + 500


def test_a_wrong_outcome_is_a_fail(
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The DUPLICATE check is real: a server that stored the replay again fails it."""
    original = smoke.outcomes
    calls = {"n": 0}

    def replay_accepted(response: Any) -> list[tuple[str, str | None]]:
        calls["n"] += 1
        result = original(response)
        return [("ACCEPTED", None)] * len(result) if calls["n"] == 2 else result

    monkeypatch.setattr(smoke, "outcomes", replay_accepted)
    admin = bootstrap_admin(business_app)
    report = smoke.Report5(None)
    smoke.run(bclient, admin.email, admin.password, report, state_dir=tmp_path, now=fake_clock.now)
    assert report.failures == 1
    assert "[FAIL] the same batch again is DUPLICATE for every event" in "\n".join(report.lines)


@pytest.mark.parametrize(
    "argv",
    [
        ["--admin-email", "admin@example.test"],  # no host
        ["--base", "https://ogk.example.test"],  # no e-mail
        ["--base", "http://ogk.example.test", "--admin-email", "admin@example.test"],
    ],
)
def test_host_and_email_are_required_https_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        smoke.main(argv)
    assert exc.value.code != 0
