"""The VPS smoke test for User Story 4 (scripts/vps_smoke_us4.py; vps.md step 11; task T347,
lock-in).

The script's flow runs in-process against the test app at migration head (dataset v1), one
TestClient for HTTP and its WebSocket for the socket, so a broken smoke test is found here and
not during a deployment. Its report never contains e-mail addresses and shows the host only as
``<host>``.
"""

from __future__ import annotations

import base64
import contextlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from scripts import vps_smoke_us4 as smoke

from ogk.platform.clock import FakeClock
from tests._support.accounts import bootstrap_admin
from tests.agent_sim.client import WsTransport

pytestmark = [
    pytest.mark.sim_agent,
    pytest.mark.req("FR-033", "FR-105", "FR-108", "FR-110", "SC-020"),
]


def test_the_smoke_flow_passes_against_the_app(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock, tmp_path: Path
) -> None:
    admin = bootstrap_admin(business_app)
    report = smoke.Report4(None)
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
        "/domain-categories: each classified category lists >= 20 domains",
        "lookup m.youtube.com answers youtube.com with the category of youtube.com",
        "lookup of an IP literal is 422 INVALID_HOSTNAME",
        "the document's dataset revision is >= 1",
        "policy.updated arrives; the signed fetch verifies with the pinned key and applies",
        "the signed document blocks GAMING and lists its domains",
        "precedence is the Contract Pack v1.4.0 order",
        "the parent's policy view lists exemptions[] with label and purpose",
        "the child view lists the same exemptions",
        "an allowed host is blocked during a blocked schedule slot (simulated evaluator)",
        "the socket closes with 4403",
        "the agent wiped its state",
    ):
        assert f"[PASS] {label}" in text, label
    assert "@" not in text
    assert "<host>" in text


def test_a_forged_document_signature_is_refused(
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The smoke's "verifies" check is real: a document that fails verification is a FAIL."""
    from tests.agent_sim import client as agent_client  # noqa: PLC0415

    original = agent_client.SimulatedAgent.apply_envelope

    def tampered(self: Any, envelope: dict[str, Any]) -> Any:
        if self.state.applied_revision >= 1:
            signature = bytearray(base64.b64decode(envelope["signature"]))
            signature[0] ^= 0xFF
            envelope = {**envelope, "signature": base64.b64encode(bytes(signature)).decode()}
        return original(self, envelope)

    monkeypatch.setattr(agent_client.SimulatedAgent, "apply_envelope", tampered)
    admin = bootstrap_admin(business_app)
    report = smoke.Report4(None)
    with contextlib.suppress(smoke.Abort):
        smoke.run(
            bclient,
            WsTransport.over(bclient),
            admin.email,
            admin.password,
            report,
            state_dir=tmp_path,
            today=lambda: fake_clock.now().date(),
        )
    assert report.failures >= 1
    assert (
        "[FAIL] policy.updated arrives; the signed fetch verifies with the pinned key and applies"
        in "\n".join(report.lines)
    )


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
