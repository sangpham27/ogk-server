"""Revoke or remove closes the open socket with 4403 (task T119; US3.15, US2.18; FR-022, FR-099,
SC-019; research R-21, D1; websocket-protocol.md §7, §9).

The ``RevokeDevice`` and ``RemoveDevice`` use cases close the device's socket with ``4403`` in an
``on_commit`` hook (the gateway's ``DeviceConnectionTerminator`` adapter replaces the US2 no-op).
When the parent's request returns, the close is the next thing the device receives, REST calls
with its tokens are refused at the same moment (403 ``DEVICE_REVOKED``), and a reconnection is
refused at the handshake (401, no upgrade). Other devices keep their sockets.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from ogk.bootstrap import PORT_BINDINGS
from ogk.modules.devices.application.ports import (
    DeviceConnectionTerminator,
    NoConnectionTerminator,
)
from ogk.platform.clock import FakeClock
from tests.api.device.test_device_policy import fetch
from tests.api.devices.conftest import Household, remove, revoke
from tests.ws.conftest import WS, device, on_loop, registry, round_trip

pytestmark = [pytest.mark.ws, pytest.mark.req("FR-022", "FR-099", "SC-019")]


@pytest.mark.req("FR-058")  # reused by US6 (T369)
@pytest.mark.parametrize("action", ["revoke", "remove"])
def test_revoke_or_remove_closes_the_socket_with_4403(
    bclient: TestClient, home: Household, fake_clock: FakeClock, action: str
) -> None:
    target, bystander = device(bclient, home), device(bclient, home)
    with (
        bclient.websocket_connect(WS, headers=target.headers()) as ws,
        bclient.websocket_connect(WS, headers=bystander.headers()) as other,
    ):
        assert ws.receive_json()["type"] == "hello"
        assert other.receive_json()["type"] == "hello"
        response = (revoke if action == "revoke" else remove)(bclient, home, target.device_id)
        assert response.status_code in (200, 204), response.text
        with pytest.raises(WebSocketDisconnect) as gone:
            ws.receive_json()
        assert gone.value.code == 4403
        # REST with the same token is refused at the same moment.
        refused = fetch(bclient, target)
        assert (refused.status_code, refused.json()["error"]["code"]) == (403, "DEVICE_REVOKED")
        # The other device of the household keeps its socket.
        assert round_trip(other, fake_clock)["latest_effective_revision"] == 1

    with (
        pytest.raises(WebSocketDenialResponse) as denied,
        bclient.websocket_connect(WS, headers=target.headers()),
    ):
        pass  # pragma: no cover - the upgrade is refused
    assert denied.value.status_code == 401
    assert denied.value.json()["error"]["code"] == "DEVICE_REVOKED"


def test_a_revoke_without_an_open_socket_is_fine_and_reconnection_is_refused(
    bclient: TestClient, home: Household
) -> None:
    target = device(bclient, home)
    assert revoke(bclient, home, target.device_id).status_code == 200
    with (
        pytest.raises(WebSocketDenialResponse) as denied,
        bclient.websocket_connect(WS, headers=target.headers()),
    ):
        pass  # pragma: no cover - the upgrade is refused
    assert denied.value.status_code == 401


def test_the_gateway_adapter_replaces_the_us2_no_op(business_app: Any) -> None:
    bound = PORT_BINDINGS[DeviceConnectionTerminator]
    assert bound is not NoConnectionTerminator
    assert not isinstance(bound, NoConnectionTerminator)
    used = business_app.state.container.business.devices.ctx.terminator
    assert not isinstance(used, NoConnectionTerminator)


# ----------------------------------------------------------------------------- bounded memory
def revoked_entries(client: TestClient, app: Any) -> int:
    return on_loop(client, registry(app).revoked_count)


def test_a_revoked_entry_is_evicted_after_the_token_lifetime_plus_skew(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    """The in-memory revoked mark only covers a token that may still be valid (access lifetime
    15 min plus 2 min clock skew); after that the database check alone refuses the device."""
    target = device(bclient, home)
    with bclient.websocket_connect(WS, headers=target.headers()) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert revoke(bclient, home, target.device_id).status_code == 200
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert revoked_entries(bclient, business_app) == 1

    fake_clock.advance(minutes=17, seconds=-1)
    on_loop(bclient, registry(business_app).sweep)
    assert revoked_entries(bclient, business_app) == 1
    fake_clock.advance(seconds=1)
    on_loop(bclient, registry(business_app).sweep)
    assert revoked_entries(bclient, business_app) == 0

    with (
        pytest.raises(WebSocketDenialResponse) as denied,
        bclient.websocket_connect(WS, headers=target.headers()),
    ):
        pass  # pragma: no cover - the upgrade is refused
    assert denied.value.status_code == 401
    assert denied.value.json()["error"]["code"] in ("DEVICE_REVOKED", "TOKEN_EXPIRED")


def test_the_revoked_set_does_not_grow_with_revocations_over_time(
    business_app: Any, bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    sizes = []
    for _ in range(5):
        target = device(bclient, home)
        assert revoke(bclient, home, target.device_id).status_code == 200
        sizes.append(revoked_entries(bclient, business_app))
        fake_clock.advance(minutes=17)  # each mark outlives no later revocation
    assert sizes == [1, 1, 1, 1, 1]
    on_loop(bclient, registry(business_app).sweep)
    assert revoked_entries(bclient, business_app) == 0


def test_within_the_lifetime_a_still_valid_token_is_refused_by_the_mark(
    business_app: Any, bclient: TestClient, home: Household
) -> None:
    target = device(bclient, home)
    assert revoke(bclient, home, target.device_id).status_code == 200
    assert on_loop(bclient, lambda: registry(business_app).is_revoked(uuid.UUID(target.device_id)))
