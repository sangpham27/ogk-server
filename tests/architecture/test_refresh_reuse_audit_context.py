"""The refresh-reuse audit context has one implementation (R-39; follow-up to T307/T308).

The refresh route builds it with ``RequestContext.device_audit_context``, the same method that
refuses every other device write without an address. The use case builds no audit context of its
own; it only supplies the revocation time and checks the context names the revoked device.
"""

from __future__ import annotations

import ast
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.web.request_context import RequestContext
from ogk.shared.domain.audit_context import REFRESH_REUSE, AuditContext
from tests.api.devices.conftest import Household, device_status, enroll_new, refresh, rotated

pytestmark = [pytest.mark.req("FR-022a", "FR-100")]

TOKENS = Path(__file__).resolve().parents[2] / "src/ogk/modules/devices/application/tokens.py"


@pytest.mark.unit
def test_the_use_case_builds_no_audit_context_itself() -> None:
    tree = ast.parse(TOKENS.read_text(encoding="utf-8"))
    built = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == "AuditContext")
            or (
                isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "AuditContext"
            )
        )
    ]
    assert built == []


@pytest.mark.integration
def test_the_refresh_route_uses_the_shared_request_context_method(
    bclient: TestClient, home: Household, db: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[uuid.UUID, str | None]] = []
    original = RequestContext.device_audit_context

    def spy(self: RequestContext, device_id: uuid.UUID, **kwargs: Any) -> AuditContext:
        calls.append((device_id, kwargs.get("origin")))
        return original(self, device_id, **kwargs)

    monkeypatch.setattr(RequestContext, "device_audit_context", spy)
    device = enroll_new(bclient, home)
    rotated(device, refresh(bclient, device))
    assert calls == []  # a normal refresh is not audited
    assert refresh(bclient, device).status_code == 401
    assert calls == [(uuid.UUID(device.device_id), REFRESH_REUSE)]
    assert device_status(db, device.device_id) == "REVOKED"
