"""The VPS smoke test for User Story 7 (scripts/vps_smoke_us7.py; vps.md step 11; tasks T404,
T405).

The script's flow runs in-process against the test app at migration head, through one
TestClient, so a broken smoke test is found here and not during a deployment. Its report never
contains e-mail addresses, ids or the request address, shows the host only as ``<host>`` and
prints counts only.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from tests._support.accounts import bootstrap_admin

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-122", "FR-123", "FR-124", "SC-030")]

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ADDRESS = "testclient"  # the TestClient's peer: the request address the server records


def smoke() -> Any:
    from scripts import vps_smoke_us7  # noqa: PLC0415

    return vps_smoke_us7


def run_smoke(app: Any, client: TestClient, clock: FakeClock, tmp: Path) -> Any:
    module = smoke()
    admin = bootstrap_admin(app)
    report = module.Report7(None)
    module.run(
        client,
        admin.email,
        admin.password,
        report,
        state_dir=tmp,
        today=lambda: clock.now().date(),
    )
    return report


def test_the_smoke_flow_passes_against_the_app(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock, tmp_path: Path
) -> None:
    report = run_smoke(business_app, bclient, fake_clock, tmp_path)
    assert report.failures == 0, report.lines
    text = "\n".join(report.lines)
    for label in (
        "two agents enroll, one per child",
        "the parent publishes version 2 and sets an override (201, 201)",
        "the parent's and the child's histories are equal, newest first",
        "every parent change has a source address, the same one",
        "one record per page walks the same history",
        "the device filter returns the override's records only",
        "another child's device is 404",
        "the parent revokes the device (200)",
        "the revoked device's records are still filtered (200)",
        "the parent revokes and removes every smoke device",
    ):
        assert f"[PASS] {label}" in text, label
    assert "@" not in text
    assert "<host>" in text
    assert ADDRESS not in text  # the address is checked, never printed
    assert not UUID.search(text)
    assert "DEVICE_REVOKED" in text  # the closing reminder
    assert "MemoryCurrent" in text


def test_a_wrong_outcome_is_a_fail(
    business_app: Any,
    bclient: TestClient,
    fake_clock: FakeClock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The equality check is real: a child view that missed a record fails it."""
    module = smoke()
    original = module.child_history

    def one_missing(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return list(original(*args, **kwargs))[1:]

    monkeypatch.setattr(module, "child_history", one_missing)
    report = run_smoke(business_app, bclient, fake_clock, tmp_path)
    assert report.failures == 1, report.lines
    text = "\n".join(report.lines)
    assert "[FAIL] the parent's and the child's histories are equal, newest first" in text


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
        smoke().main(argv)
    assert exc.value.code != 0
