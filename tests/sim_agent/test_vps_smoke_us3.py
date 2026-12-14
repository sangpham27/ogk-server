"""The VPS smoke test for User Story 3 (scripts/vps_smoke_us3.py; vps.md step 11; task T329,
lock-in).

The script's flow runs in-process against the test app (one TestClient for HTTP, its WebSocket
for the socket), so a broken smoke test is found here and not during a deployment. Its report
must never contain e-mail addresses, and it shows the host only as ``<host>``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from scripts import vps_smoke_us3 as smoke

from ogk.platform.clock import FakeClock
from tests._support.accounts import bootstrap_admin
from tests.agent_sim.client import WsTransport

pytestmark = [
    pytest.mark.sim_agent,
    pytest.mark.req("FR-044", "FR-089", "FR-093", "FR-098", "FR-099"),
]


def test_the_smoke_flow_passes_against_the_app(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock, tmp_path: Path
) -> None:
    admin = bootstrap_admin(business_app)
    report = smoke.Report3(None)
    smoke.run(
        bclient,
        WsTransport.over(bclient),
        admin.email,
        admin.password,
        report,
        state_dir=tmp_path,
        today=lambda: fake_clock.now().date(),
    )
    assert report.failures == 0, report.lines
    text = "\n".join(report.lines)
    for label in (
        "the new child has the default policy, version 1",
        "policy.updated arrives; the signed fetch verifies with the pinned key and applies",
        "the same fetch with If-None-Match is 304",
        "the device view shows today's usage and the applied revision",
        "the child's policy history lists the changes, every parent change with a source address"
        " and every SYSTEM record without one",
        "the socket closes with 4403",
        "the old access token is 403 DEVICE_REVOKED",
    ):
        assert f"[PASS] {label}" in text, label
    assert "@" not in text
    assert "<host>" in text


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


class FakeConnection:
    def __init__(self, close_code: int | None) -> None:
        self.close_code = close_code
        self.sent: list[str] = []

    def send(self, text: str) -> None:
        self.sent.append(text)

    def recv(self, timeout: float | None = None) -> str:
        from websockets.exceptions import ConnectionClosed  # noqa: PLC0415
        from websockets.frames import Close  # noqa: PLC0415

        if self.close_code is None:
            return '{"type": "hello"}'
        raise ConnectionClosed(Close(self.close_code, ""), None)

    def close(self, code: int = 1000) -> None:
        self.close_code = code

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def test_the_real_websocket_sends_the_token_in_the_header_over_wss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import websockets.sync.client  # noqa: PLC0415

    calls: list[tuple[str, dict[str, Any]]] = []

    def connect(url: str, **kwargs: Any) -> FakeConnection:
        calls.append((url, kwargs))
        return FakeConnection(None)

    monkeypatch.setattr(websockets.sync.client, "connect", connect)
    with smoke.real_websocket("ogk.example.test").open("/device/ws", "tok") as session:
        assert session.receive_json() == {"type": "hello"}
        session.send_json({"type": "heartbeat"})
    url, kwargs = calls[0]
    assert url == "wss://ogk.example.test/api/v1/device/ws"
    assert "?" not in url
    assert kwargs["additional_headers"] == {"Authorization": "Bearer tok"}
    assert kwargs["max_size"] == 64 * 1024


@pytest.mark.parametrize("code", [4403, 4401, 1001])
def test_a_close_reaches_the_agent_with_its_code(code: int) -> None:
    session = smoke._RealSession(FakeConnection(code))
    with pytest.raises(Exception) as exc:  # noqa: PT011 - the agent reads ``.code`` from any error
        session.receive_json()
    assert getattr(exc.value, "code", None) == code
