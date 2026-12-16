"""Shared test infrastructure (tasks T050; research R-30, R-34).

- ``settings``: testing configuration with fresh keys and a temporary data directory.
- ``migrated_db``: copies a database migrated to head once per session into the test's data dir.
- ``fake_clock`` / ``ids``: deterministic time and identifiers.
- ``app`` / ``client``: the real application with ``https://testserver`` so Secure cookies work.
- ``@pytest.mark.red(story="USn", task="Tnnn")`` tests are strict expected failures (a pass
  fails the run), allowed only for the story in progress until task Tnnn (scripts/check_gates.py).
- In the API, security, acceptance and simulated-agent suites, a request-triggered change audited
  as ``SYSTEM`` fails the test (tests/_support/system_actor_guard.py; constitution XII, T305).
- ``@pytest.mark.req(...)`` ids are validated against spec.md, and a traceability report is written
  when ``OGK_TRACEABILITY_REPORT`` is set (consumed by scripts/check_traceability.py).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.modules.privacy.application.replay import ReplayJournal
from ogk.platform.clock import FakeClock
from ogk.platform.config import Settings, load_settings
from ogk.platform.ids import SequentialIdGenerator
from ogk.platform.security.keys_cli import generate_dev_keys
from tests._support.db import migrate
from tests._support.system_actor_guard import SystemActorGuard

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "specs" / "001-backend-management-system" / "spec.md"
REQ_PATTERN = re.compile(r"\*\*((?:FR|NFR|SC)-\d{3}a?)\*\*")
START = dt.datetime(2026, 11, 29, 8, 0, tzinfo=dt.UTC)

# Every write in these suites is triggered by a request, so none may be audited as SYSTEM (T305).
REQUEST_SUITES = frozenset({"api", "security", "acceptance", "sim_agent"})

_KNOWN_REQS: set[str] = set(REQ_PATTERN.findall(SPEC.read_text(encoding="utf-8")))
_REPORT: list[dict[str, Any]] = []


@pytest.fixture(autouse=True)
def _no_system_actor_in_requests(request: pytest.FixtureRequest) -> Iterator[None]:
    """Constitution XII (1.1.0): SYSTEM is never request-triggered (tasks T305)."""
    parts = Path(str(request.node.path)).resolve().relative_to(ROOT).parts
    if len(parts) > 1 and parts[0] == "tests" and parts[1] in REQUEST_SUITES:
        # A scheduled job run and the start-up journal replay are not request-triggered: they
        # may write SYSTEM records (US8, decided 2026-12-16).
        guard = SystemActorGuard(allow_jobs=True)
        guard.allow_during(ReplayJournal, "execute")
        with guard:
            yield
    else:
        yield


# --------------------------------------------------------------------- markers and reporting
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        for marker in item.iter_markers("req"):
            unknown = [r for r in marker.args if r not in _KNOWN_REQS]
            if unknown:
                raise pytest.UsageError(f"{item.nodeid}: unknown requirement id(s) {unknown}")
        red = item.get_closest_marker("red")
        if red is not None:
            story = red.kwargs.get("story") or (red.args[0] if red.args else "?")
            task = red.kwargs.get("task")
            if not task:
                raise pytest.UsageError(
                    f"{item.nodeid}: a red marker names the task that turns it green (task=...)"
                )
            # Strict: an unexpected pass fails the run (scripts/check_gates.py, red markers).
            item.add_marker(
                pytest.mark.xfail(strict=True, reason=f"RED test for {story} until {task}")
            )


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.when != "call" and not (report.when == "setup" and report.outcome != "passed"):
        return
    _REPORT.append(
        {"nodeid": report.nodeid, "outcome": report.outcome, "xfail": hasattr(report, "wasxfail")}
    )


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    target = os.environ.get("OGK_TRACEABILITY_REPORT")
    if not target:
        return
    reqs: dict[str, dict[str, Any]] = {}
    for item in session.items:
        red = item.get_closest_marker("red")
        reqs[item.nodeid] = {
            "reqs": sorted({r for m in item.iter_markers("req") for r in m.args}),
            "red": red is not None,
        }
    outcomes = {r["nodeid"]: r for r in _REPORT}
    rows = [
        {"nodeid": k, **v, "outcome": outcomes.get(k, {}).get("outcome", "not-run")}
        for k, v in reqs.items()
    ]
    Path(target).write_text(json.dumps({"tests": rows}, indent=1), encoding="utf-8")


# --------------------------------------------------------------------- core fixtures
@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock(START)


@pytest.fixture
def ids() -> SequentialIdGenerator:
    return SequentialIdGenerator()


@pytest.fixture(scope="session")
def _session_keys() -> dict[str, str]:
    return generate_dev_keys()


@pytest.fixture
def settings(tmp_path: Path, _session_keys: dict[str, str]) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return load_settings(
        {
            "OGK_ENV": "testing",
            "OGK_DATA_DIR": str(data_dir),
            "OGK_CONSENT_TEXT_VERSION": "v1",
            **_session_keys,
        }
    )


@pytest.fixture(scope="session")
def _migrated_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    template = tmp_path_factory.mktemp("template") / "ogk.sqlite3"
    migrate(template)
    return template


@pytest.fixture
def migrated_db(settings: Settings, _migrated_template: Path) -> Path:
    target = settings.database_file
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_migrated_template, target)
    return target


@pytest.fixture
def app(settings: Settings, migrated_db: Path) -> Any:
    from ogk.main import create_app  # noqa: PLC0415 - import after settings exist

    return create_app(settings, start_jobs=False)


@pytest.fixture
def client(app: Any) -> Iterator[TestClient]:
    with TestClient(app, base_url="https://testserver") as c:
        yield c


# --------------------------------------------------------------------- business application (US1+)
@pytest.fixture
def fast_hasher() -> Any:
    """Argon2id with minimal cost, so tests can sign in many times. Production uses R-09 values."""
    from ogk.platform.security.passwords import PasswordHasher  # noqa: PLC0415

    return PasswordHasher(time_cost=1, memory_cost=64, parallelism=1)


@pytest.fixture
def business_app(
    settings: Settings, migrated_db: Path, fake_clock: FakeClock, fast_hasher: Any
) -> Any:
    """The full application with a controllable clock and a fast password hasher."""
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.main import create_app  # noqa: PLC0415

    return create_app(
        settings,
        build_container(settings, clock=fake_clock, hasher=fast_hasher),
        start_jobs=False,
    )


@pytest.fixture
def bclient(business_app: Any) -> Iterator[TestClient]:
    with TestClient(business_app, base_url="https://testserver") as c:
        yield c
