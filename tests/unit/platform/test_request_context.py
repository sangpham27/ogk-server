"""The request-context address check (tasks T304; FR-022a, FR-100; R-14, R-39).

A request never produces ``SYSTEM``. A request without a resolvable client address is refused
with 503 CLIENT_ADDRESS_UNAVAILABLE before any write, for PARENT, ADMIN and every DEVICE write,
except the refresh-reuse revocation, which is recorded without an address rather than refused.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from ogk.platform.web.request_context import RequestContext
from ogk.shared.domain.audit_context import REFRESH_REUSE
from ogk.shared.domain.errors import ClientAddressUnavailable

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-022a", "FR-100")]

RUN_AT = dt.datetime(2026, 12, 7, 3, 0, tzinfo=dt.UTC)
DEVICE = uuid.UUID("00000000-0000-4000-8000-000000000001")
USER = uuid.UUID("00000000-0000-4000-8000-000000000002")
KNOWN = RequestContext(request_id="r1", client_ip="203.0.113.7")
UNKNOWN = RequestContext(request_id="r2", client_ip=None)


@pytest.mark.req("FR-121")  # reused by US6 (T369)
@pytest.mark.parametrize("role", ["PARENT", "ADMIN"])
def test_a_user_write_needs_the_client_address(role: str) -> None:
    ctx = KNOWN.audit_context(USER, role)  # type: ignore[arg-type]
    assert (ctx.actor_role, ctx.actor_user_id, ctx.source_ip) == (role, USER, "203.0.113.7")
    with pytest.raises(ClientAddressUnavailable):
        UNKNOWN.audit_context(USER, role)  # type: ignore[arg-type]


@pytest.mark.parametrize("request_context", [KNOWN, UNKNOWN])
def test_a_request_never_produces_system(request_context: RequestContext) -> None:
    with pytest.raises(ValueError, match="SYSTEM"):
        request_context.audit_context(None, "SYSTEM")  # type: ignore[arg-type]


def test_a_device_write_needs_the_client_address() -> None:
    ctx = KNOWN.device_audit_context(DEVICE)
    assert (ctx.actor_role, ctx.actor_device_id, ctx.source_ip) == ("DEVICE", DEVICE, "203.0.113.7")
    with pytest.raises(ClientAddressUnavailable):
        UNKNOWN.device_audit_context(DEVICE)
    with pytest.raises(ClientAddressUnavailable):
        UNKNOWN.device_audit_context(DEVICE, origin="job:anything", run_at=RUN_AT)


def test_only_the_refresh_reuse_revocation_goes_ahead_without_an_address() -> None:
    reuse = UNKNOWN.device_audit_context(DEVICE, origin=REFRESH_REUSE, run_at=RUN_AT)
    assert (reuse.actor_role, reuse.source_ip, reuse.origin) == ("DEVICE", None, REFRESH_REUSE)
    known = KNOWN.device_audit_context(DEVICE, origin=REFRESH_REUSE, run_at=RUN_AT)
    assert known.source_ip == "203.0.113.7"
