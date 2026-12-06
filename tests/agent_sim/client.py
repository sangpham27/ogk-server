"""A simulated Windows agent for backend end-to-end tests (T087, T096; agent-sync-protocol.md).

Over REST it enrolls with a pairing code, keeps its tokens in the local state, refreshes them with
an ``Idempotency-Key`` (retrying with the same key and the previous refresh token when a response
is lost, §4), obtains child-view tokens for the Tray UI, and on 403 ``DEVICE_REVOKED`` stops and
wipes its local state (§9). Policy documents are checked by ``PolicyVerifier`` with the pinned
signing key, the device id and the anti-rollback revision (§5).

``WsTransport`` opens the device WebSocket with the access token. The gateway arrives with User
Story 3; until then it is exercised against a stand-in endpoint. Each transport takes any client
with the ``httpx.Client`` interface (``fastapi.testclient.TestClient`` is one).
"""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from tests.agent_sim.state import AgentState, StateStore

API = "/api/v1"


class AgentRevoked(Exception):
    """The server answered 403 DEVICE_REVOKED: the agent stopped and wiped its state."""


class AgentError(Exception):
    def __init__(self, response: httpx.Response) -> None:
        self.status_code = response.status_code
        self.code = _error_code(response)
        super().__init__(f"{self.status_code} {self.code}")


def _error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("error", {}).get("code") if isinstance(body, dict) else None


# ----------------------------------------------------------------------------- transports
class HttpTransport:
    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        sent = dict(headers or {})
        if token is not None:
            sent["Authorization"] = f"Bearer {token}"
        return self._client.request(method, f"{API}{path}", json=json_body, headers=sent)


class WsSession(Protocol):
    def send_json(self, data: Any) -> None: ...

    def receive_json(self) -> Any: ...

    def close(self, code: int = 1000) -> None: ...


Connector = Callable[[str, dict[str, str]], AbstractContextManager[WsSession]]


class WsTransport:
    """The device WebSocket, authenticated like REST with the access token (Bearer header)."""

    def __init__(self, connect: Connector) -> None:
        self._connect = connect

    @classmethod
    def over(cls, client: Any) -> WsTransport:
        """For a ``TestClient``: its ``websocket_connect``."""
        return cls(lambda url, headers: client.websocket_connect(url, headers=headers))

    @contextmanager
    def open(self, path: str, token: str) -> Iterator[WsSession]:
        with self._connect(f"{API}{path}", {"Authorization": f"Bearer {token}"}) as session:
            yield session


# ----------------------------------------------------------------------------- policy check
class PolicyRejected(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class PolicyVerifier:
    """§5: pinned key, own device id, then anti-rollback. ``pinned`` maps key ids to base64
    Ed25519 public keys (installer-embedded and the one received at enrollment)."""

    pinned: dict[str, str]

    def verify(self, state: AgentState, envelope: dict[str, Any]) -> dict[str, Any] | None:
        """The accepted document, or ``None`` for an equal or older revision (ignored)."""
        key = self.pinned.get(str(envelope.get("signing_key_id")))
        if key is None:
            raise PolicyRejected("unknown-key")
        data = base64.b64decode(envelope["document"])
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(
                base64.b64decode(envelope["signature"]), data
            )
        except InvalidSignature as exc:
            raise PolicyRejected("signature") from exc
        document: dict[str, Any] = json.loads(data.decode("utf-8"))
        if document.get("device_id") != state.device_id:
            raise PolicyRejected("device")
        if int(document["effective_revision"]) <= state.applied_revision:
            return None
        state.applied_revision = int(document["effective_revision"])
        state.policy_cache = document
        return document


# ----------------------------------------------------------------------------- the agent
@dataclass(frozen=True)
class Computer:
    fingerprint: str
    name: str = "Simulated PC"
    agent_version: str = "1.0.0-sim"
    os_version: str = "Windows 11 23H2"


class SimulatedAgent:
    def __init__(self, http: HttpTransport, store: StateStore, computer: Computer) -> None:
        self.http = http
        self.store = store
        self.computer = computer
        self.state = store.load()

    def _save(self) -> None:
        self.store.save(self.state)

    def _revoked(self) -> AgentRevoked:
        self.state.wipe()
        self._save()
        return AgentRevoked()

    # --------------------------------------------------------------- enrollment
    def enroll(self, pairing_code: str) -> str:
        response = self.http.request(
            "POST",
            "/device/enrollments",
            json_body={
                "pairing_code": pairing_code,
                "device_fingerprint": self.computer.fingerprint,
                "device_name": self.computer.name,
                "agent_version": self.computer.agent_version,
                "os_version": self.computer.os_version,
            },
        )
        if response.status_code != 201:
            raise AgentError(response)
        body = response.json()
        self.state = AgentState(
            device_id=body["device_id"],
            child_id=body["child_id"],
            fingerprint=self.computer.fingerprint,
            access_token=body["access_token"],
            refresh_token=body["refresh_token"],
            signing_key_id=body["signing_key_id"],
            signing_public_key=body["policy_signing_public_key"],
        )
        self._save()
        return str(body["device_id"])

    # --------------------------------------------------------------- tokens (§4)
    def refresh(self, *, lose_response: bool = False) -> None:
        """Rotate the token pair. ``lose_response`` simulates a response that never arrived:
        the agent keeps its previous refresh token and retries with the same key."""
        key = str(uuid.uuid4())
        response = self._refresh_request(key)
        if lose_response and response.status_code == 200:
            response = self._refresh_request(key)  # the retry within the 60 s grace
        self._accept_refresh(response)

    def _refresh_request(self, key: str) -> httpx.Response:
        return self.http.request(
            "POST",
            "/device/tokens/refresh",
            json_body={
                "device_id": self.state.device_id,
                "refresh_token": self.state.refresh_token,
                "device_fingerprint": self.state.fingerprint,
            },
            headers={"Idempotency-Key": key},
        )

    def _accept_refresh(self, response: httpx.Response) -> None:
        if response.status_code == 403 and _error_code(response) == "DEVICE_REVOKED":
            raise self._revoked()
        if response.status_code != 200:
            raise AgentError(response)
        body = response.json()
        self.state.access_token = body["access_token"]
        self.state.refresh_token = body["refresh_token"]
        self._save()

    def device_request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """A ``/device/**`` call: refresh once on an expired token; wipe when revoked."""
        response = self.http.request(method, path, token=self.state.access_token, **kwargs)
        if response.status_code == 401 and _error_code(response) == "TOKEN_EXPIRED":
            self.refresh()
            response = self.http.request(method, path, token=self.state.access_token, **kwargs)
        if response.status_code == 403 and _error_code(response) == "DEVICE_REVOKED":
            raise self._revoked()
        return response

    def child_view_token(self) -> str:
        """For the Tray UI over local IPC; the device token stays in the agent service."""
        response = self.device_request("POST", "/device/child-view-tokens")
        if response.status_code != 201:
            raise AgentError(response)
        token: str = response.json()["token"]
        return token
