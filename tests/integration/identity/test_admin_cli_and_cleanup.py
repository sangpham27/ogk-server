"""``ogk admin create`` (T071) and the ``cleanup_auth`` job (T076)."""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from ogk import cli
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings
from ogk.platform.jobs import CancelToken
from tests._support.accounts import (
    PASSWORD,
    active_parent,
    bootstrap_admin,
    login_http,
    sign_in,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def environment(
    settings: Settings,
    migrated_db: Path,
    _session_keys: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    monkeypatch.setenv("OGK_ENV", "testing")
    monkeypatch.setenv("OGK_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", "v1")
    for name, value in _session_keys.items():
        monkeypatch.setenv(name, value)
    return settings


def run_create(email: str, answers: list[str]) -> int:
    replies = iter(answers)
    args = argparse.Namespace(email=email, display_name="Operator")
    return cli.cmd_admin_create(args, prompt=lambda _text: next(replies))


def admin_rows(settings: Settings) -> list[Any]:
    import sqlite3  # noqa: PLC0415
    from contextlib import closing  # noqa: PLC0415

    with closing(sqlite3.connect(settings.database_file)) as db:
        return db.execute("SELECT role, must_change_password, password_hash FROM users").fetchall()


@pytest.mark.req("FR-010")
def test_admin_create_prompts_for_a_password_and_creates_an_administrator(
    environment: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_create("ops@example.com", [PASSWORD, PASSWORD]) == 0
    [(role, must_change, password_hash)] = admin_rows(environment)
    assert (role, must_change) == ("ADMIN", 0)
    assert password_hash.startswith("$argon2id$")
    out = capsys.readouterr()
    assert "administrator created" in out.out
    assert PASSWORD not in out.out + out.err


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        (["short-pw", "short-pw"], "PASSWORD_TOO_SHORT"),
        ([PASSWORD, PASSWORD + "x"], "do not match"),
        (["ops@example.com", "ops@example.com"], "PASSWORD_EQUALS_EMAIL"),
    ],
)
def test_admin_create_refuses_unsuitable_passwords(
    environment: Settings, capsys: pytest.CaptureFixture[str], answers: list[str], message: str
) -> None:
    assert run_create("ops@example.com", answers) == 2
    assert admin_rows(environment) == []
    err = capsys.readouterr().err
    assert message in err
    assert answers[0] not in err


def test_admin_create_refuses_a_duplicate_email(
    environment: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_create("ops@example.com", [PASSWORD, PASSWORD]) == 0
    assert run_create("OPS@example.com", [PASSWORD, PASSWORD]) == 2
    assert "EMAIL_ALREADY_EXISTS" in capsys.readouterr().err
    assert len(admin_rows(environment)) == 1


def test_the_password_is_never_a_command_line_argument() -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(
            [
                "admin",
                "create",
                "--email",
                "a@example.com",
                "--display-name",
                "A",
                "--password",
                PASSWORD,
            ]
        )


# --------------------------------------------------------------------- cleanup_auth (T076)
def test_cleanup_deletes_sessions_a_day_after_they_ended(
    business_app: Any, bclient: TestClient, fake_clock: FakeClock
) -> None:
    admin_account = bootstrap_admin(business_app)
    admin = sign_in(business_app, admin_account.email, admin_account.password)
    parent = active_parent(business_app, bclient, admin, "p@example.com")
    revoked = sign_in(business_app, parent.email, parent.password)
    assert bclient.post("/api/v1/auth/logout", headers=revoked.headers()).status_code == 204
    fake_clock.advance(minutes=60)
    current = sign_in(business_app, parent.email, parent.password)
    engine = business_app.state.container.engine

    def count() -> int:
        with engine.connect() as conn:
            return int(conn.execute(text("SELECT count(*) FROM sessions")).scalar_one())

    identity = business_app.state.container.business.identity
    total = count()
    fake_clock.set(dt.datetime(2026, 11, 30, 7, 59, tzinfo=dt.UTC))  # revoked 23 h 59 min ago
    assert identity.cleanup.run(CancelToken()) == 0
    fake_clock.set(dt.datetime(2026, 11, 30, 8, 0, tzinfo=dt.UTC))
    assert identity.cleanup.run(CancelToken()) == 1  # the logged-out session
    assert count() == total - 1
    # Sessions that expired (12 h) are removed 24 h later; the newest one is still within it.
    fake_clock.set(dt.datetime(2026, 11, 30, 20, 0, tzinfo=dt.UTC))
    assert identity.cleanup.run(CancelToken()) == total - 2
    fake_clock.set(dt.datetime(2026, 11, 30, 21, 0, tzinfo=dt.UTC))
    assert identity.cleanup.run(CancelToken()) == 1
    assert count() == 0
    assert login_http(bclient, parent.email, PASSWORD).status_code == 200
    del current


def test_cleanup_stops_when_cancelled(business_app: Any, bclient: TestClient) -> None:
    token = CancelToken()
    token.cancel()
    assert business_app.state.container.business.identity.cleanup.run(token) == 0


def test_cleanup_auth_is_a_registered_job(business_app: Any) -> None:
    assert "cleanup_auth" in business_app.state.container.jobs.names
