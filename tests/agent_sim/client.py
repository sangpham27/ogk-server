"""A simulated Windows agent for backend end-to-end tests (T087, T096; agent-sync-protocol.md).

Over REST it enrolls with a pairing code, keeps its tokens in the local state, refreshes them with
an ``Idempotency-Key`` (retrying with the same key and the previous refresh token when a response
is lost, §4), obtains child-view tokens for the Tray UI, and on 403 ``DEVICE_REVOKED`` stops and
wipes its local state (§9). Policy documents are checked by ``PolicyVerifier`` with the pinned
signing key, the device id and the anti-rollback revision (§5).

Policy sync (T117; §5, §6, §9): ``sync_policy`` fetches ``/device/policy`` with the stored ETag
(304 changes nothing), verifies, applies atomically and saves; a rejected document leaves the
last valid policy, its revision and its ETag untouched. ``heartbeat`` posts the REST heartbeat
with the applied revision and fetches when the answer says ``sync_required``. Without a network
both answer ``"offline"`` and the agent keeps enforcing its last valid policy (FR-096).

``WsTransport`` opens the device WebSocket with the access token (T124; websocket-protocol.md):
``socket()`` reads ``hello``; ``policy.updated`` and a WebSocket heartbeat answered
``sync_required`` make the agent fetch, verify and apply; ``auth.expiring`` makes it refresh over
REST and send ``auth.refresh``. A heartbeat refused as ``INVALID_MESSAGE`` is resent over REST,
where the 422 names the bad entries (§6). After a close (§7): ``4403`` wipes the local state and
stops, and so does a handshake refused with ``DEVICE_REVOKED``; ``4409`` means no reconnection
from this instance; ``4400`` and ``1009`` (a frame over 64 KiB closed by the transport, Contract
Pack v1.3.7) wait 30 s, ``4429`` 60 s;
``4401`` refreshes and reconnects at once; anything else waits ``Backoff``
(``min(60 s, 1 s x 2^n) +/- 20 %``, reset after 5 minutes of stable connection, §8). Each
transport takes any client with the ``httpx.Client`` interface (``fastapi.testclient.TestClient``
is one).
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import random
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Protocol

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from tests.agent_sim.enforcement import Decision, LockState, decide_application, decide_host
from tests.agent_sim.events import MAX_BATCH, EventSchedule
from tests.agent_sim.state import AgentState, StateStore
from tests.agent_sim.usage import UsageReporter

API = "/api/v1"
BASELINE_FILE = (
    Path(__file__).resolve().parents[2] / "docs/contract-pack/v1/exemption-baseline.json"
)
# The order an installer ships, used only with the baseline when no valid document is cached.
INSTALLER_PRECEDENCE = (
    "EXEMPTION",
    "LOCK_COMMAND",
    "SCHEDULE_OR_QUOTA",
    "ALLOW_RULE",
    "BLOCK_RULE",
    "CATEGORY_BLOCK",
    "DEFAULT_ALLOW",
)


@cache
def baseline_document() -> dict[str, Any]:
    """What the agent enforces without a valid document (agent-sync §5 rule 6): the
    installer-embedded exemption baseline, no rules and no categories, so the lock state still
    applies to everything else."""
    data = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    return {
        "exemptions": [
            {k: r[k] for k in ("kind", "value", "include_subdomains", "purpose")}
            for r in data["resources"]
        ],
        "domains": [],
        "applications": [],
        "categories": {},
        "precedence": list(INSTALLER_PRECEDENCE),
    }


class AgentRevoked(Exception):
    """The server answered 403 DEVICE_REVOKED: the agent stopped and wiped its state."""


class SocketClosed(Exception):
    """The server closed the WebSocket; ``retry_after`` is seconds to wait, ``None``: never."""

    def __init__(self, code: int, retry_after: float | None) -> None:
        self.code = code
        self.retry_after = retry_after
        super().__init__(f"closed {code}")


class AgentError(Exception):
    def __init__(self, response: httpx.Response) -> None:
        self.status_code = response.status_code
        self.code = _error_code(response)
        super().__init__(f"{self.status_code} {self.code}")


def _retry_after(response: httpx.Response) -> float:
    try:
        return max(0.0, float(response.headers.get("Retry-After", "0")))
    except ValueError:
        return 0.0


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


class Backoff:
    """§8: ``min(60 s, 1 s x 2^n) +/- 20 %``; reset after 5 minutes of stable connection."""

    CAP = 60.0
    STABLE_SEC = 300.0

    def __init__(self, rng: random.Random) -> None:
        self._rng = rng
        self._attempt = 0

    def next(self) -> float:
        base = min(self.CAP, 2.0**self._attempt)
        self._attempt += 1
        return base * self._rng.uniform(0.8, 1.2)

    def connected_for(self, seconds: float) -> None:
        if seconds >= self.STABLE_SEC:
            self._attempt = 0

    def reset(self) -> None:
        """v1.4.0: on every successful (re)connection the backoff starts again."""
        self._attempt = 0


class RestBackoff(Backoff):
    """agent-sync §9: REST retries ``min(10 min, 5 s x 2^n) +/- 20 %`` after failed heartbeats."""

    CAP = 600.0
    BASE = 5.0

    def next(self) -> float:
        base = min(self.CAP, self.BASE * 2.0**self._attempt)
        self._attempt += 1
        return base * self._rng.uniform(0.8, 1.2)


HEARTBEAT_SEC, HEARTBEAT_JITTER_SEC = 60.0, 5.0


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
    def __init__(
        self,
        http: HttpTransport,
        store: StateStore,
        computer: Computer,
        *,
        installer_keys: dict[str, str] | None = None,
        today: Callable[[], dt.date] = dt.date.today,
        usage: UsageReporter | None = None,
        ws: WsTransport | None = None,
        rng: random.Random | None = None,
        events: EventSchedule | None = None,
    ) -> None:
        self.http = http
        self.store = store
        self.computer = computer
        self.state = store.load()
        self.installer_keys = dict(installer_keys or {})  # key id -> base64 public key
        self.today = today
        self.usage = usage
        self.ws = ws
        self._rng = rng or random.Random()  # noqa: S311 - jitter only
        self.backoff = Backoff(self._rng)
        self.rest_backoff = RestBackoff(self._rng)
        self._retry_in: float | None = None  # set while REST heartbeats fail
        self.events = events or EventSchedule(lambda: dt.datetime.now(dt.UTC))
        self.events_backoff = RestBackoff(self._rng)  # 429 / 503 on event uploads
        self.last_outcomes: list[str] = []  # of the last upload, in queue order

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

    # --------------------------------------------------------------- policy (§5, §6, §9)
    def verifier(self) -> PolicyVerifier:
        """The installer-embedded keys and the one pinned at enrollment."""
        pinned = dict(self.installer_keys)
        if self.state.signing_key_id and self.state.signing_public_key:
            pinned[self.state.signing_key_id] = self.state.signing_public_key
        return PolicyVerifier(pinned)

    def apply_envelope(self, envelope: dict[str, Any]) -> dict[str, Any] | None:
        """Verify and apply a ``SignedPolicy`` envelope; ``None`` for an equal or older revision.
        Raises ``PolicyRejected`` and changes nothing when the envelope cannot be trusted."""
        candidate = AgentState(**{**self.state.__dict__})
        document = self.verifier().verify(candidate, envelope)
        if document is not None:
            self.state.applied_revision = candidate.applied_revision
            self.state.policy_cache = candidate.policy_cache
            self._save()
        return document

    def sync_policy(self) -> str:
        """``applied``, ``unchanged`` (304, or not newer), ``rejected`` or ``offline``."""
        headers = (
            {} if self.state.policy_etag is None else {"If-None-Match": self.state.policy_etag}
        )
        try:
            response = self.device_request("GET", "/device/policy", headers=headers)
        except httpx.TransportError:
            return "offline"
        if response.status_code == 304:
            return "unchanged"
        if response.status_code != 200:
            raise AgentError(response)
        try:
            document = self.apply_envelope(response.json())
        except PolicyRejected:
            return "rejected"
        if document is None:
            return "unchanged"
        self.state.policy_etag = response.headers.get("ETag")
        self._save()
        return "applied"

    def heartbeat(self, *, state: str = "ACTIVE", used_sec: int = 0) -> str:
        """One REST heartbeat; fetches when ``sync_required``. ``in-sync`` when nothing to do.

        With a ``UsageReporter`` the usage comes from it; a 422 ``VALIDATION_FAILED`` makes the
        agent drop exactly the named entries and resend at once (§6), so a bad usage entry never
        blocks policy sync. Without one, ``used_sec`` is reported for today."""
        try:
            response = self._send_heartbeat(state, used_sec)
            if response.status_code == 422 and _error_code(response) == "VALIDATION_FAILED":
                if self.usage is None:
                    raise AgentError(response)
                fields = [str(d.get("field", "")) for d in response.json()["error"]["details"]]
                usage, backfill = self.usage.payload()
                self.usage.drop(fields, usage, backfill)
                response = self._send_heartbeat(state, used_sec)
        except httpx.TransportError:
            self._retry_in = self.rest_backoff.next()
            return "offline"
        self.connected()  # a response: the first successful contact resets the backoff
        if response.status_code != 200:
            raise AgentError(response)
        if not response.json().get("sync_required"):
            return "in-sync"
        return self.sync_policy()

    # --------------------------------------------------------------- events (§7)
    def record_event(
        self, kind: str, subject: str = "", *, duration_sec: int = 0, ts: str | None = None
    ) -> str:
        """Queue one event; its ``event_id`` is fixed now and kept through every retry."""
        cache = self.state.policy_cache or {}
        event = {
            "ts": ts or self.events.now().astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "device_id": self.state.device_id,
            "child_id": self.state.child_id,
            "type": kind,
            "subject": subject,
            "duration_sec": duration_sec,
            "policy_id": cache.get("source", {}).get("policy_id"),
        }
        event_id = self.state.queue_event(event)
        self._save()
        self.events.queued()
        return event_id

    def upload_events(self, *, reconnected: bool = False) -> str:
        """Upload the queue when due: ``idle``, ``uploaded`` or ``backoff``.

        At most 500 events per batch; 413 ``BATCH_TOO_LARGE`` halves the batch. Every outcome is
        final, so each answered event leaves the queue. A lost reply resends the same batch (the
        same ``event_id``s: DUPLICATE if the server had committed). 429 and 503 keep the queue
        and wait ``max(Retry-After, REST backoff)``."""
        if not self.events.due(len(self.state.event_queue), reconnected=reconnected):
            return "idle"
        self.last_outcomes = []
        size = MAX_BATCH
        while self.state.event_queue:
            entries = [
                {
                    "event_id": e["event_id"],
                    "event": {k: v for k, v in e.items() if k != "event_id"},
                }
                for e in self.state.event_queue[:size]
            ]
            response = self._post_batch({"batch_id": str(uuid.uuid4()), "events": entries})
            if response is None or response.status_code in {429, 503}:
                retry_after = 0.0 if response is None else _retry_after(response)
                self.events.back_off(max(retry_after, self.events_backoff.next()))
                return "backoff"
            if response.status_code == 413 and _error_code(response) == "BATCH_TOO_LARGE":
                if len(entries) == 1:
                    raise AgentError(response)
                size = len(entries) // 2  # half of what was refused
                continue
            if response.status_code != 200:
                raise AgentError(response)
            results = response.json()["results"]
            self.last_outcomes += [str(r["outcome"]) for r in results]
            self.state.acknowledge_events({str(r["event_id"]) for r in results})
            self._save()
        self.events_backoff.reset()
        self.events.uploaded(remaining=0)
        return "uploaded"

    def events_retry_in(self) -> float | None:
        """Seconds until a refused upload may be retried; None when no backoff is running."""
        return self.events.retry_in()

    def _post_batch(self, body: dict[str, Any]) -> httpx.Response | None:
        try:
            return self.device_request("POST", "/device/event-batches", json_body=body)
        except httpx.TransportError:
            pass  # the server may have committed: resend the same batch at once
        try:
            return self.device_request("POST", "/device/event-batches", json_body=body)
        except httpx.TransportError:
            return None

    def connected(self) -> None:
        """v1.4.0 (agent-sync §9, websocket-protocol §8): on every successful (re)connection,
        REST or WebSocket, reset the heartbeat and reconnect backoff."""
        self.backoff.reset()
        self.rest_backoff.reset()
        self._retry_in = None

    def next_heartbeat_delay(self) -> float:
        """Seconds to the next heartbeat: the REST backoff while heartbeats fail, otherwise the
        interval of 60 s +/- 5 s."""
        if self._retry_in is not None:
            return self._retry_in
        return HEARTBEAT_SEC + self._rng.uniform(-HEARTBEAT_JITTER_SEC, HEARTBEAT_JITTER_SEC)

    def _send_heartbeat(self, state: str, used_sec: int) -> httpx.Response:
        body = self.heartbeat_body(state, used_sec)
        return self.device_request("POST", "/device/heartbeats", json_body=body)

    def heartbeat_body(self, state: str = "ACTIVE", used_sec: int = 0) -> dict[str, Any]:
        """The heartbeat object, the same over REST and the WebSocket (§5.1)."""
        if self.usage is None:
            usage = {"local_date": self.today().isoformat(), "used_sec": used_sec}
            backfill: list[dict[str, Any]] = []
        else:
            usage, backfill = self.usage.payload()
        body: dict[str, Any] = {
            "applied_effective_revision": self.state.applied_revision,
            "state": state,
            "agent_version": self.computer.agent_version,
            "usage": usage,
        }
        if backfill:
            body["usage_backfill"] = backfill
        return body

    # --------------------------------------------------------------- WebSocket (T124)
    @contextmanager
    def socket(self) -> Iterator[AgentSocket]:
        """Open the device WebSocket and read ``hello``."""
        if self.ws is None or self.state.access_token is None:
            raise RuntimeError("no WebSocket transport or no access token")
        opened = self.ws.open("/device/ws", self.state.access_token)
        try:
            session = opened.__enter__()
        except Exception as exc:
            # A refused handshake is HTTP 401 with the error body (§3); DEVICE_REVOKED means the
            # same as the REST 403: stop and wipe (agent-sync-protocol §9).
            if _refusal_code(exc) == "DEVICE_REVOKED":
                raise self._revoked() from None
            raise
        try:
            opened_socket = AgentSocket(self, session)
            opened_socket.on_connected()
            yield opened_socket
        except BaseException as exc:
            if not opened.__exit__(type(exc), exc, exc.__traceback__):
                raise
        else:
            opened.__exit__(None, None, None)

    def after_close(self, code: int) -> float | None:
        """What to do after the server closed the socket (§7): seconds to wait, or ``None``."""
        if code == 4403:
            self.state.wipe()
            self._save()
            return None
        if code == 4409:
            return None
        if code in (4400, 1009):  # protocol violation; 1009: frame over 64 KiB (v1.3.7)
            return 30.0
        if code == 4429:
            return 60.0
        if code == 4401:
            self.refresh()
            return 0.0
        return self.backoff.next()

    def enforced_policy(self) -> dict[str, Any] | None:
        """What the agent enforces now: the last valid policy, online or not (§5 rule 5)."""
        return self.state.policy_cache

    def decide_host(self, host: str, state: LockState) -> Decision:
        """Enforcement of a host (T139): the last valid policy whatever the network or the
        credentials, else the installer baseline. Exemptions stay reachable in every state."""
        return decide_host(self.enforced_policy() or baseline_document(), host, state)

    def decide_application(
        self, state: LockState, *, exe_name: str, sha256: str | None = None
    ) -> Decision:
        document = self.enforced_policy() or baseline_document()
        return decide_application(document, state, exe_name=exe_name, sha256=sha256)

    def remaining_today_sec(self) -> int | None:
        """Quota enforcement: today's quota of the enforced policy minus the agent's own local
        count (never the value the server stored or accepted), floored at 0."""
        policy = self.enforced_policy()
        if policy is None or self.usage is None:
            return None
        weekend = self.usage.today().weekday() >= 5  # Saturday, Sunday
        screen = policy["screen_time"]
        quota = screen["weekend_quota_min"] if weekend else screen["weekday_quota_min"]
        return max(0, int(quota) * 60 - self.usage.used_today())


def _refusal_code(exc: BaseException) -> str | None:
    """The error code of a refused WebSocket handshake (an HTTP response), if it is one."""
    if not isinstance(getattr(exc, "status_code", None), int):
        return None
    try:
        body = exc.json()  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        return None
    return body.get("error", {}).get("code") if isinstance(body, dict) else None


class AgentSocket:
    """An open device WebSocket of the simulated agent (websocket-protocol.md §5, §6)."""

    def __init__(self, agent: SimulatedAgent, session: WsSession) -> None:
        self._agent = agent
        self._session = session
        hello = self._receive()
        if hello["type"] != "hello":
            raise RuntimeError(f"expected hello, got {hello['type']}")
        self.hello: dict[str, Any] = hello["payload"]
        self.connected_heartbeat: str | None = None

    def on_connected(self) -> None:
        """v1.4.0, after ``hello``: reset the backoff and send a heartbeat at once (its
        ``sync_required`` fetches); fetch as well if ``hello`` still shows a higher revision
        than the one held (websocket-protocol §6.1 SHOULD)."""
        self._agent.connected()
        self.connected_heartbeat = self.heartbeat()
        if int(self.hello.get("latest_effective_revision", 0)) > self._agent.state.applied_revision:
            self.connected_heartbeat = self._agent.sync_policy()

    def _send(self, kind: str, payload: dict[str, Any]) -> str:
        message_id = str(uuid.uuid4())
        self._session.send_json(
            {
                "type": kind,
                "id": message_id,
                "ts": dt.datetime.now(dt.UTC).isoformat().replace("+00:00", "Z"),
                "payload": payload,
            }
        )
        return message_id

    def _receive(self) -> dict[str, Any]:
        try:
            message: dict[str, Any] = self._session.receive_json()
        except Exception as exc:
            code = getattr(exc, "code", None)
            if not isinstance(code, int):
                raise
            if code == 4403:
                raise self._agent._revoked() from None
            raise SocketClosed(code, self._agent.after_close(code)) from None
        return message

    def _reply_to(self, message_id: str) -> dict[str, Any]:
        """Read until the reply to ``message_id``, handling whatever arrives before it."""
        while True:
            message = self._receive()
            if message["payload"].get("in_reply_to") == message_id:
                return message
            self.handle(message)

    def heartbeat(self, *, state: str = "ACTIVE", used_sec: int = 0) -> str:
        """A WebSocket heartbeat; fetches when ``sync_required``. ``in-sync`` otherwise."""
        reply = self._reply_to(self._send("heartbeat", self._agent.heartbeat_body(state, used_sec)))
        if reply["type"] == "error":
            if reply["payload"]["code"] == "INVALID_MESSAGE":
                return self._agent.heartbeat(state=state, used_sec=used_sec)  # REST names it
            raise RuntimeError(f"heartbeat refused: {reply['payload']['code']}")
        if not reply["payload"]["sync_required"]:
            return "in-sync"
        return self._agent.sync_policy()

    def pump(self) -> str:
        """Handle the next server message."""
        return self.handle(self._receive())

    def handle(self, message: dict[str, Any]) -> str:
        kind, payload = message["type"], message["payload"]
        if kind == "policy.updated":
            if int(payload["effective_revision"]) <= self._agent.state.applied_revision:
                return "policy-ignored"  # a duplicate or a lower revision (§6.3)
            return f"policy-{self._agent.sync_policy()}"
        if kind == "auth.expiring":
            self._agent.refresh()
            token = self._agent.state.access_token
            ok = self._reply_to(self._send("auth.refresh", {"access_token": token}))
            if ok["type"] != "auth.ok":
                raise RuntimeError(f"auth.refresh refused: {ok['type']}")
            return "token-refreshed"
        return f"ignored-{kind}"
