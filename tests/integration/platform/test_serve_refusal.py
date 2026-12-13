"""`ogk serve` exits with code 78 when startup is refused (research R-02).

``ogk serve`` configures logging before anything else: the application's handlers write to the
``sys.stderr`` of that moment, here ``capsys``'s stream, which pytest closes after the test.
Every test here restores the logging setup afterwards, and checks that no application handler
is left behind; otherwise every later application log line fails to write and prints "a log
record could not be written" into another test's output (CI seed 2787303959, 2026-12-13).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from ogk.cli import main
from ogk.platform.instance import acquire_instance_lock
from ogk.platform.security.keys_cli import generate_dev_keys
from tests._support.logging_state import application_handlers, restored_logging

pytestmark = [pytest.mark.integration, pytest.mark.req("NFR-009")]


@pytest.fixture(autouse=True)
def _logging_restored() -> Iterator[None]:
    before = application_handlers()
    with restored_logging():
        yield
    assert application_handlers() == before, "ogk serve left an application log handler behind"


def test_serve_configures_logging_and_the_restore_removes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check above is not vacuous: serve does install the application's handlers."""
    monkeypatch.chdir(tmp_path)
    for name, value in generate_dev_keys().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("OGK_ENV", "development")
    monkeypatch.setenv("OGK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", "v1")
    before = application_handlers()
    with restored_logging():
        with acquire_instance_lock(tmp_path / "data"):
            assert main(["serve"]) == 78
        assert application_handlers() != before  # serve installed new ones (root and lastResort)
    assert application_handlers() == before


def test_serve_exits_78_before_starting_the_server_when_lock_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)  # never read the developer's .env
    for name, value in generate_dev_keys().items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("OGK_ENV", "development")
    monkeypatch.setenv("OGK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", "v1")
    started: list[bool] = []
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets=None: started.append(True))
    with acquire_instance_lock(tmp_path / "data"):
        assert main(["serve"]) == 78
    assert started == []
    assert "startup refused" in capsys.readouterr().err
    # Once the other instance is gone, serve starts and releases the lock on exit.
    assert main(["serve"]) == 0
    assert started == [True]
    with acquire_instance_lock(tmp_path / "data"):
        pass


def test_serve_refuses_staging_because_it_has_no_direct_tls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    values = {
        "OGK_ENV": "staging",
        "OGK_DEPLOYMENT_MODE": "cloud",
        "OGK_TLS_MODE": "managed",
        "OGK_ALLOWED_HOSTS": "ogk-staging.example.test",
        "OGK_DATA_DIR": str(tmp_path / "data"),
        **generate_dev_keys(key_prefix="stg-"),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    started: list[bool] = []
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets=None: started.append(True))
    assert main(["serve"]) == 78
    assert started == []
    assert "TLS is required" in capsys.readouterr().err


@pytest.mark.req("FR-016a")
@pytest.mark.parametrize("value", [None, "v1-MARKER7"], ids=["missing", "malformed"])
def test_serve_exits_78_without_a_valid_consent_text_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    value: str | None,
) -> None:
    """78 is EX_CONFIG: systemd does not restart a service that exits with it (T295)."""
    monkeypatch.chdir(tmp_path)
    for name, key in generate_dev_keys().items():
        monkeypatch.setenv(name, key)
    monkeypatch.setenv("OGK_ENV", "development")
    monkeypatch.setenv("OGK_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("OGK_CONSENT_TEXT_VERSION", raising=False)
    if value is not None:
        monkeypatch.setenv("OGK_CONSENT_TEXT_VERSION", value)
    started: list[bool] = []
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets=None: started.append(True))
    assert main(["serve"]) == 78
    assert started == []
    output = capsys.readouterr()
    assert "OGK_CONSENT_TEXT_VERSION" in output.err
    assert "MARKER7" not in output.err + output.out
