"""``AuditContext``: who performed a change (tasks T304; constitution 1.1.0 XII, R-39; FR-100).

- ``AuditContext.system(origin, run_at)`` is the only way to build a ``SYSTEM`` context, and it
  needs both: the migration or job that ran and when. ``SYSTEM`` has no user and no address.
- A ``DEVICE`` context names its device and no user. It needs the request's address, except for
  the refresh-reuse revocation (origin ``refresh-reuse``), which is never refused for lack of one.
- ``PARENT`` and ``ADMIN`` contexts need a user and an address, and carry no origin.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from ogk.shared.domain.audit_context import REFRESH_REUSE, AuditContext

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-100")]

RUN_AT = dt.datetime(2026, 12, 7, 3, 0, tzinfo=dt.UTC)
DEVICE = uuid.UUID("00000000-0000-4000-8000-000000000001")
USER = uuid.UUID("00000000-0000-4000-8000-000000000002")
IP = "203.0.113.7"


def test_system_names_its_origin_and_run_time_and_nothing_else() -> None:
    ctx = AuditContext.system("migration:0005_policies", RUN_AT)
    assert ctx.actor_role == "SYSTEM"
    assert (ctx.actor_user_id, ctx.actor_device_id, ctx.source_ip) == (None, None, None)
    assert (ctx.origin, ctx.origin_run_at) == ("migration:0005_policies", RUN_AT)


@pytest.mark.parametrize(
    ("origin", "run_at"),
    [
        ("", RUN_AT),
        ("job:retention_activity", None),
        ("job:retention_activity", dt.datetime(2026, 12, 7, 3, 0)),  # no time zone
        (REFRESH_REUSE, RUN_AT),  # the device's origin, never a system one
    ],
)
def test_system_requires_an_origin_and_an_aware_run_time(
    origin: str, run_at: dt.datetime | None
) -> None:
    with pytest.raises(ValueError, match="SYSTEM"):
        AuditContext.system(origin, run_at)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"origin": "job:retention_activity", "origin_run_at": RUN_AT},
    ],
)
def test_system_cannot_be_built_any_other_way(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"AuditContext\.system"):
        AuditContext(actor_user_id=None, actor_role="SYSTEM", source_ip=None, **kwargs)  # type: ignore[arg-type]


def test_a_device_context_names_its_device_and_no_user() -> None:
    ctx = AuditContext.device(DEVICE, IP)
    assert (ctx.actor_role, ctx.actor_device_id, ctx.actor_user_id) == ("DEVICE", DEVICE, None)
    assert (ctx.source_ip, ctx.origin, ctx.origin_run_at) == (IP, None, None)
    with pytest.raises(ValueError, match="device"):
        AuditContext(actor_user_id=None, actor_role="DEVICE", source_ip=IP)
    with pytest.raises(ValueError, match="user"):
        AuditContext(actor_user_id=USER, actor_role="DEVICE", source_ip=IP, actor_device_id=DEVICE)


def test_a_device_context_without_an_address_needs_the_refresh_reuse_origin() -> None:
    with pytest.raises(ValueError, match="source IP"):
        AuditContext.device(DEVICE, None)
    with pytest.raises(ValueError, match="origin"):
        AuditContext.device(DEVICE, None, origin="job:anything", run_at=RUN_AT)
    reuse = AuditContext.device(DEVICE, None, origin=REFRESH_REUSE, run_at=RUN_AT)
    assert (reuse.source_ip, reuse.origin, reuse.origin_run_at) == (None, REFRESH_REUSE, RUN_AT)
    known = AuditContext.device(DEVICE, IP, origin=REFRESH_REUSE, run_at=RUN_AT)
    assert known.source_ip == IP  # the address is recorded whenever it is known


def test_the_refresh_reuse_origin_needs_its_run_time() -> None:
    with pytest.raises(ValueError, match="origin"):
        AuditContext.device(DEVICE, None, origin=REFRESH_REUSE, run_at=None)


@pytest.mark.parametrize("role", ["PARENT", "ADMIN"])
def test_a_user_context_needs_a_user_and_an_address_and_has_no_origin(role: str) -> None:
    assert AuditContext(actor_user_id=USER, actor_role=role, source_ip=IP).origin is None  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="source IP"):
        AuditContext(actor_user_id=USER, actor_role=role, source_ip=None)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="user id"):
        AuditContext(actor_user_id=None, actor_role=role, source_ip=IP)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="origin"):
        AuditContext(
            actor_user_id=USER,
            actor_role=role,  # type: ignore[arg-type]
            source_ip=IP,
            origin=REFRESH_REUSE,
            origin_run_at=RUN_AT,
        )
    with pytest.raises(ValueError, match="device"):
        AuditContext(actor_user_id=USER, actor_role=role, source_ip=IP, actor_device_id=DEVICE)  # type: ignore[arg-type]
