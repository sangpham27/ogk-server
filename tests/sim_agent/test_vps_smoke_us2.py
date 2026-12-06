"""The VPS smoke test for User Story 2 (scripts/vps_smoke_us2.py; vps.md step 11).

The script's flow runs in-process against the test app, so a broken smoke test is found here
and not during a deployment. Its report must never contain e-mail addresses or pairing codes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from scripts import vps_smoke_us2 as smoke

from tests._support.accounts import bootstrap_admin

pytestmark = [pytest.mark.sim_agent, pytest.mark.req("FR-017", "FR-020", "FR-022")]


def test_the_smoke_flow_passes_against_the_app(
    business_app: Any, bclient: TestClient, tmp_path: Path
) -> None:
    admin = bootstrap_admin(business_app)
    report = smoke.Report(None)
    smoke.run(bclient, admin.email, admin.password, report, state_dir=tmp_path)
    assert report.failures == 0, report.lines
    text = "\n".join(report.lines)
    for label in (
        "US1: the existing administrator signs in",
        "the agent's next call is 403 DEVICE_REVOKED",
        "the agent wiped its state",
        "the old refresh token answers 403 DEVICE_REVOKED",
    ):
        assert label in text
    assert "@" not in text
    assert "<host>" in text


def test_the_report_is_appended_to_the_evidence_file(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence.txt"
    evidence.write_text("header\n", encoding="utf-8")
    report = smoke.Report(evidence)
    report.check("one check", True)
    assert report.finish() == 0
    assert evidence.read_text(encoding="utf-8").startswith("header\n  [PASS] one check")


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
