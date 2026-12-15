# Device WebSocket Protocol, v1

**Endpoint**: `wss://<host>/api/v1/device/ws`
**Audience**: the Windows agent service (SYSTEM context) only. The Tray UI never connects.
**Related**: [agent-sync-protocol.md](./agent-sync-protocol.md), [openapi.yaml](./openapi.yaml),
research R-20, R-21, R-22.

## 1. Purpose

- Push policy-change notifications so policies take effect in under 60 s (NFR-011).
- Deliver emergency commands and collect acknowledgements and results, completing within 5 s
  (NFR-012).
- Deliver data-deletion instructions and collect confirmations.
- Carry heartbeats (preferred path; REST `POST /device/heartbeats` is the fallback).

Everything sent over the socket is idempotent, and every state transition is also reachable
through REST. Losing the socket therefore delays the agent but never loses or corrupts state.

## 2. Transport and Limits

| Item | Value |
|---|---|
| TLS | ≥ 1.2, server SPKI pinned by the agent (agent-sync-protocol §2) |
| Frames | UTF-8 JSON **text** frames only; binary frames → close `4400` |
| Max frame | 64 KiB (`4400` if exceeded; the server's transport may instead close a larger frame with `1009` before the application reads it, v1.3.7) |
| Connections per device | 1. A new connection closes the older one with `4409` |
| Inbound rate | ≤ 20 messages per 10 s per connection; excess → `error RATE_LIMITED`, sustained → close `4429` |
| Server ping | WebSocket ping every 30 s; the connection is closed if no pong arrives within 20 s |

## 3. Connection Establishment and Authentication

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent service
    participant G as device_gateway (WS)
    participant D as devices (auth)
    participant C as commands / privacy
    A->>G: HTTP Upgrade + Authorization: Bearer <access_token>
    G->>D: authenticate_device(token)  [thread pool]
    alt token invalid / expired / device not ACTIVE
        G-->>A: HTTP 401 (no upgrade)
    else valid
        G-->>A: 101 Switching Protocols
        G->>G: register(device_id) (close previous socket with 4409)
        G-->>A: hello {device_id, server_time, heartbeat_interval_sec: 60, token_expires_at, latest_effective_revision}
        G->>C: list pending commands & deletion instructions
        G-->>A: command.deliver × N (seq order), deletion.instruction × M
    end
```

- The token goes in the `Authorization` header only. Query-string tokens are rejected.
- If a deployment proxy strips headers, the fallback is to send `{"type":"auth",
  "payload":{"access_token":"..."}}` as the first frame within 5 s. A missing or late `auth` frame
  closes the socket with `4408`. The fallback is disabled by default (`OGK_WS_AUTH_FRAME=false`).

## 4. Message Envelope

```json
{
  "type": "heartbeat",
  "id": "8d5e2c1e-2b0e-4b8e-9a51-0f8f5b1d2a77",
  "ts": "2026-11-29T08:15:00.000Z",
  "payload": { }
}
```

| Field | Rule |
|---|---|
| `type` | One of the types in §5 and §6 |
| `id` | UUIDv4, unique per sender. Replies set `payload.in_reply_to` to it |
| `ts` | Sender clock, RFC 3339 UTC (informational) |
| `payload` | Object; schema per type; unknown keys are **rejected** (`error INVALID_MESSAGE`) |

## 5. Agent → Server Messages

### 5.1 `heartbeat` (every 60 s ± 5 s jitter)

```json
{
  "applied_effective_revision": 42,
  "state": "ACTIVE",
  "agent_version": "1.2.0",
  "usage": { "local_date": "2026-11-29", "used_sec": 3720 },
  "usage_backfill": [ { "local_date": "2026-11-28", "used_sec": 5400 } ]
}
```

- `state` ∈ `ACTIVE | LOCKED | QUOTA_LOCKED | SCHEDULE_LOCKED | IDLE`.
- `usage_backfill` is optional and covers ≤ 7 previous dates. The server stores
  `max(existing, reported)` per date.
- The reply is `heartbeat.ack` (§6.2).

### 5.2 `auth.refresh`

Payload: `{"access_token": "<new token>"}`. The agent first obtains the token through
`POST /device/tokens/refresh`. The server validates it and moves the connection expiry forward.
The reply is `auth.ok {token_expires_at}`, or close `4401` if the token is invalid.

### 5.3 `command.ack`

Payload: `{"command_id": "<uuid>", "seq": 17}`. The agent sends this once it has durably queued
the command. It moves the command `PENDING|DELIVERED → ACKNOWLEDGED`, and repeats are no-ops. The
reply is `command.ack.ok {command_id, status}`.

### 5.4 `command.result`

```json
{ "command_id": "<uuid>", "outcome": "EXECUTED", "executed_at": "2026-11-29T08:15:02.120Z", "failure_code": null }
```

- `outcome` ∈ `EXECUTED | FAILED`.
- `failure_code` is required for FAILED and is one of `EXPIRED_ON_DEVICE`, `SUPERSEDED_ON_DEVICE`,
  `ENFORCEMENT_ERROR`, `NOT_APPLICABLE`.
- A result for a terminal command returns the current status unchanged, so repeats are no-ops.
- A result for an `EXPIRED` command is logged as a security event and not applied.
- The reply is `command.result.ok {command_id, status}`.

### 5.5 `deletion.confirm`

Payload: `{"instruction_id": "<uuid>", "deleted_at": "<ts>"}`. The agent sends this only after it
has deleted its local cache for the instructed range. It moves the instruction to `CONFIRMED`, and
repeats are no-ops. The reply is `deletion.confirm.ok {instruction_id, status}` (the openapi
`DeletionConfirmation`, Contract Pack v1.7.0): `CONFIRMED`, or `UNCONFIRMABLE` when the instruction
was already closed; a repeat gets the same reply.

## 6. Server → Agent Messages

### 6.1 `hello`

Sent once after the upgrade (§3). Contains `device_id`, `server_time`, `heartbeat_interval_sec`,
`token_expires_at`, and `latest_effective_revision`.

The agent SHOULD fetch the policy at once when `latest_effective_revision` is higher than its
applied revision (Contract Pack v1.3.10). The server does not depend on it: the reconnect
heartbeat's `sync_required` (agent-sync-protocol §9) delivers the same revision.

### 6.2 `heartbeat.ack`

```json
{
  "in_reply_to": "<heartbeat id>",
  "server_time": "2026-11-29T08:15:00.210Z",
  "sync_required": true,
  "latest_effective_revision": 43,
  "online_threshold_sec": 180
}
```

Pending commands and deletion instructions are delivered as separate `command.deliver` and
`deletion.instruction` messages, never inside the ack.

### 6.3 `policy.updated`

Payload: `{"effective_revision": 43}`. Sent after a publish, an override change, or a
classification or exemption change commits. The agent fetches `GET /api/v1/device/policy`, verifies
it (agent-sync-protocol §5), and applies it. Duplicates or lower revisions are ignored.

### 6.4 `command.deliver`

```json
{
  "command_id": "1f0e…",
  "seq": 17,
  "type": "LOCK",
  "grant_minutes": null,
  "created_at": "2026-11-29T08:14:59.900Z",
  "expires_at": "2026-11-29T08:24:59.900Z",
  "server_time": "2026-11-29T08:15:00.000Z"
}
```

Agent rules:

1. If `command_id` was already executed, re-send the stored `command.result` and do nothing else.
2. If `server_time` is at or after `expires_at` (after clock-offset correction), send
   `command.result FAILED EXPIRED_ON_DEVICE`.
3. For `LOCK` or `UNLOCK`: if `seq` is lower than the highest lock-family `seq` already executed,
   send `command.result FAILED SUPERSEDED_ON_DEVICE`.
4. Otherwise send `command.ack`, execute, then send `command.result`.
5. `LOCK` always keeps exempted resources reachable (policy `exemptions[]`).

The server sets `DELIVERED` when the frame is written successfully, and re-sends un-acked commands
on every reconnect.

### 6.5 `command.cancelled`

Payload: `{"command_id": "...", "reason": "SUPERSEDED" | "EXPIRED"}`. Best-effort; the agent drops
the queued command.

### 6.6 `deletion.instruction`

```json
{ "instruction_id": "…", "deletion_request_id": "…", "child_id": "…", "scope": "ACTIVITY", "range_start": null, "range_end": "2026-11-29T08:00:00Z" }
```

The agent deletes every locally cached event, usage record, and request draft for the child that
falls in the range, adds a local tombstone so cached events in that range are never uploaded, then
sends `deletion.confirm`. The instruction is re-sent until confirmed. With `scope: "CHILD"` (the
child was deleted, FR-079a) the agent also stops enforcing policy and stops recording events
before it confirms (agent-sync-protocol §8). An unrecognized `scope` value is handled as `CHILD`
(fail-safe), not rejected.

### 6.7 `auth.expiring`, `auth.ok`, `error`

- `auth.expiring {token_expires_at}`: sent 60 s before expiry.
- `error {code, message, in_reply_to}`: the codes are `INVALID_MESSAGE`, `UNKNOWN_TYPE`,
  `RATE_LIMITED`, `NOT_FOUND` (unknown command or instruction for this device), and `INTERNAL`.
  Payload values are never echoed.

## 7. Close Codes

| Code | Meaning | Agent action |
|---|---|---|
| 1000 / 1001 | Normal close / server shutdown | Reconnect with backoff |
| 1011 | Server error | Reconnect with backoff |
| 1009 | Frame over 64 KiB, closed by the transport (v1.3.7) | Exactly as `4400`: log a local diagnostic, reconnect after 30 s |
| 4400 | Protocol violation | Log a local diagnostic, reconnect after 30 s |
| 4401 | Access token expired or invalid | Refresh the token, then reconnect |
| 4403 | Device revoked, removed, or household purged | **Stop.** Delete cached activity events, usage history, request drafts, and credentials (agent-sync-protocol §9); show "device removed by parent" |
| 4408 | Auth frame timeout (fallback mode) | Reconnect |
| 4409 | Replaced by a newer connection for this device | Do not reconnect from this instance |
| 4429 | Rate limit | Reconnect after 60 s |

## 8. Reconnection

- Backoff: `min(60 s, 1 s × 2^n) ± 20 %` jitter, reset after 5 minutes of stable connection.
- On a successful (re)connection, after `hello`, the agent MUST send a `heartbeat` at once and
  reset its REST heartbeat backoff (Contract Pack v1.4.0); a dataset release is then delivered by
  that heartbeat's `sync_required` within one heartbeat interval (60 s ± 5 s) of the first
  successful contact, plus the fetch (agent-sync-protocol §9).
- While disconnected, the agent sends REST heartbeats every 60 s and follows `sync_required` and
  the pending lists in the REST response (agent-sync-protocol §6).
- On reconnect the server re-sends all non-terminal, non-expired commands (in `seq` order) and all
  non-terminal deletion instructions. The agent's deduplication makes this safe.

## 9. Credential Expiry and Revocation on Open Connections

- The connection records `token_expires_at`. If no `auth.refresh` arrives before that time, the
  server closes the socket with `4401`.
- **Revocation**: the `RevokeDevice` and `RemoveDevice` use cases register an `on_commit` hook that
  closes the device's socket with `4403` and marks the connection revoked. Any inbound frame on a
  connection marked revoked is dropped. The access-token rows are revoked in the same transaction,
  so REST calls fail at the same moment (FR-022).
- **Account disable or purge**: all of the household's device sockets are closed with `4403`.

## 10. Server-Side Connection Management

- `ConnectionRegistry` is an in-memory `dict[device_id, Connection]`. It is owned by the event loop
  and accessed only from the loop thread. Use cases running in the thread pool reach it through
  `anyio.from_thread.run_sync` in their `on_commit` hooks (R-06).
- **Single process only** (R-02). With several workers, a parent's command could be handled by a
  worker that does not hold the device's socket. Startup therefore **refuses** multi-worker
  configurations: a worker count other than 1 or a failure to get the exclusive instance lock
  exits with code 78 before any socket is accepted.
- **Graceful shutdown**: on lifespan shutdown, the server stops accepting upgrades, sends close
  `1001` to all sockets, and waits ≤ 5 s.
- **Online status**: the socket being open counts as online, and so does
  `last_heartbeat_at > now − 180 s` (FR-046).

## 11. End-to-End Command Sequence (connected device; acceptance target ≤ 5 s, to be measured by SC-004)

```mermaid
sequenceDiagram
    autonumber
    participant P as Parent client
    participant API as REST /devices/{id}/commands
    participant CMD as commands use case
    participant DB as SQLite
    participant G as ConnectionRegistry
    participant A as Agent
    P->>API: POST {type: LOCK} + CSRF + Idempotency-Key
    API->>CMD: IssueCommand(parent scope)
    CMD->>DB: BEGIN IMMEDIATE; next seq; supersede older LOCK/UNLOCK; INSERT PENDING; COMMIT
    CMD-->>API: command (PENDING)
    API-->>P: 201 Created
    CMD->>G: on_commit → deliver(device_id, command)
    G-->>A: command.deliver
    G->>DB: mark DELIVERED
    A-->>G: command.ack
    G->>DB: ACKNOWLEDGED
    A->>A: enforce lock (exemptions preserved)
    A-->>G: command.result EXECUTED
    G->>DB: EXECUTED (completed_at)
    P->>API: GET /commands/{id} → EXECUTED
```
