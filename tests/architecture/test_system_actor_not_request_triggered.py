"""SYSTEM is never request-triggered (tasks T305; constitution 1.1.0 XII, R-39; FR-100).

- Static: in ``src/``, only a scheduled-job module (one that defines a module-level ``JOB_NAME``)
  or a start-up step (a module-level ``STARTUP_STEP``: the deletion journal replay only, R-93;
  decided 2026-12-16) may call ``AuditContext.system(...)``. Migrations live outside ``src/`` and
  may too.
- At run time: the root conftest installs ``SystemActorGuard`` for the API, security, acceptance
  and simulated-agent suites, so any request whose transaction writes a household or policy audit
  row with actor ``SYSTEM`` fails. The guard is shown to work here on a test double that routes a
  write through ``SYSTEM``, and the refresh-reuse revocation, the last request-triggered
  ``SYSTEM`` write of US2, is driven through the API under it.
"""

from __future__ import annotations

import ast
import datetime as dt
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.shared.domain.audit_context import AuditContext
from tests._support.system_actor_guard import SystemActorGuard, SystemActorWrite
from tests.api.devices.conftest import Household, device_status, enroll_new, refresh, rotated

pytestmark = [pytest.mark.req("FR-100")]

ROOT = Path(__file__).resolve().parents[2]
MARKERS = {"JOB_NAME", "STARTUP_STEP"}
STARTUP_STEPS = {"src/ogk/modules/privacy/application/replay.py"}  # the journal replay only
RUN_AT = dt.datetime(2026, 12, 7, 3, 0, tzinfo=dt.UTC)


# ----------------------------------------------------------------------------- static
def system_calls(source: str, where: str) -> list[str]:
    """``where:line`` of each ``AuditContext.system(...)`` call outside a scheduled-job module."""
    tree = ast.parse(source)
    is_job = any(
        isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in MARKERS for t in node.targets)
        for node in tree.body
    )
    if is_job:
        return []
    return [
        f"{where}:{node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "system"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "AuditContext"
    ]


@pytest.mark.unit
def test_only_scheduled_jobs_build_a_system_context() -> None:
    found = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        found += system_calls(path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix())
    assert found == []


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "found"),
    [
        ('ctx = AuditContext.system("job:x", now)\n', ["x.py:1"]),
        ('def f():\n    return AuditContext.system(origin="o", run_at=t)\n', ["x.py:2"]),
        ('JOB_NAME = "retention"\nctx = AuditContext.system("job:retention", now)\n', []),
        ('STARTUP_STEP = "replay"\nctx = AuditContext.system("startup:replay", now)\n', []),
        ("ctx = request.audit_context(user, 'PARENT')\n", []),
    ],
)
def test_the_scan_finds_calls_outside_job_modules(source: str, found: list[str]) -> None:
    assert system_calls(source, "x.py") == found


@pytest.mark.unit
def test_the_only_start_up_step_is_the_journal_replay() -> None:
    found = set()
    for path in (ROOT / "src").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "STARTUP_STEP" for t in node.targets)
            for node in tree.body
        ):
            found.add(path.relative_to(ROOT).as_posix())
    assert found == STARTUP_STEPS


# ----------------------------------------------------------------------------- at run time
def household_write(app: Any, ctx: AuditContext, parent_id: uuid.UUID) -> None:
    business = app.state.container.business
    app.state.container.uow.run(
        lambda uow: business.audit.record_household_change(
            uow,
            ctx,
            parent_id=parent_id,
            action="CHILD_UPDATED",
            target_type="CHILD",
            target_id=uuid.uuid4(),
            previous_value=None,
            new_value=None,
        )
    )


@pytest.mark.integration
def test_the_guard_fails_a_write_routed_through_system(
    business_app: Any, home: Household, db: sqlite3.Connection
) -> None:
    """The test double: a household write a request would make, routed through SYSTEM."""
    parent_id = home.session.user_id
    before = db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0]
    with SystemActorGuard() as guard, pytest.raises(SystemActorWrite):
        household_write(business_app, AuditContext.system("job:test_double", RUN_AT), parent_id)
    assert guard.refused == ["household_audit_records: CHILD_UPDATED"]
    assert db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0] == before

    parent = AuditContext(actor_user_id=parent_id, actor_role="PARENT", source_ip="203.0.113.9")
    with SystemActorGuard() as guard:
        household_write(business_app, parent, parent_id)  # the same write by the parent passes
    assert guard.refused == []


@pytest.mark.integration
def test_refresh_reuse_is_revoked_without_a_system_record(
    bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    device = enroll_new(bclient, home)
    rotated(device, refresh(bclient, device))
    with SystemActorGuard() as guard:
        assert refresh(bclient, device).status_code == 401
    assert guard.refused == []
    assert device_status(db, device.device_id) == "REVOKED"


@pytest.mark.integration
def test_a_scheduled_job_run_may_write_system_records_and_a_request_still_may_not(
    business_app: Any, bclient: TestClient, home: Household, db: sqlite3.Connection
) -> None:
    """US8 (2026-12-16): a scheduled job run is not request-triggered, so with ``allow_jobs`` it
    passes; the same write outside a job run, or by a request served meanwhile, still fails."""
    parent_id = home.session.user_id
    system = AuditContext.system("job:guard_probe", RUN_AT)
    jobs = business_app.state.container.jobs
    jobs.register(
        "guard_probe", 3600, lambda _token: household_write(business_app, system, parent_id)
    )
    before = db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0]
    with SystemActorGuard(allow_jobs=True) as guard:
        assert jobs.run_once("guard_probe")  # inside the job run: allowed
        with pytest.raises(SystemActorWrite):
            household_write(business_app, system, parent_id)  # outside it: refused
    assert guard.refused == ["household_audit_records: CHILD_UPDATED"]
    assert db.execute("SELECT count(*) FROM household_audit_records").fetchone()[0] == before + 1
    assert jobs.run_once.__name__ == "run_once"  # restored on exit


@pytest.mark.integration
def test_a_request_during_an_allowed_block_on_another_thread_is_still_guarded(
    business_app: Any, home: Household
) -> None:
    """The allowance is per thread: a request served on another thread stays guarded."""
    parent_id = home.session.user_id
    system = AuditContext.system("job:guard_probe", RUN_AT)
    errors: list[BaseException] = []

    def other_thread() -> None:
        try:
            household_write(business_app, system, parent_id)
        except SystemActorWrite as exc:
            errors.append(exc)

    with SystemActorGuard(allow_jobs=True) as guard, guard.not_request_triggered():
        worker = threading.Thread(target=other_thread)
        worker.start()
        worker.join()
    assert len(errors) == 1
