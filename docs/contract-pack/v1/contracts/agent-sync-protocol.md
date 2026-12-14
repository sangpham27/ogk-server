# Agent ↔ Server Synchronization Protocol, v1

**Audience**: the Windows agent team and backend developers.
**Related**: [websocket-protocol.md](./websocket-protocol.md), [openapi.yaml](./openapi.yaml)
(the `device` and `child-view` tags), research R-10, R-11, R-13, R-16 – R-26.

This document is the normative agent-server protocol required by Constitution XVI. REST payload
schemas are defined in `openapi.yaml`. This file defines **behavior**: sequencing, retries, local
state, and security obligations.

## 1. Identities on the Device

| Identity | Holder | Credential | Routes |
|---|---|---|---|
| Device | Agent **service** (SYSTEM) | Access token (15 min) and refresh token (90 d, rotating) | `/api/v1/device/**`, WS |
| Child view | **Tray UI** (the child's user session) | Child-view token (15 min, no refresh), obtained **through the agent service** | `/api/v1/child-view/**` |

Agent obligations:

- **A-1**: Store device tokens, the pinned keys, the policy cache, event ids, executed command
  ids, and tombstones in storage that only SYSTEM and Administrators can read (DPAPI machine scope
  plus an ACL).
- **A-2**: Never pass device tokens to the Tray UI. Give it only child-view tokens, over local IPC
  that checks the caller's session.
- **A-3**: Never collect or upload keystrokes, screenshots, recordings, full URLs, window titles,
  message, email, or document content (Constitution VII).

## 2. Transport Security and Certificate Pinning

- TLS ≥ 1.2. TLS 1.3 is preferred.
- Contract Pack v1 (`docs/contract-pack/v1/`, research R-35) supplies **test-only** pins, a test CA, golden vectors, example payloads, and the exemption baseline for agent development. Production pins are delivered separately and are never part of the pack.
- **Pinning (required)**: the agent ships `pins = [sha256(SPKI_current), sha256(SPKI_backup)]`
  (base64) and accepts a connection only if the server chain's leaf SPKI hash is in the pin set,
  **in addition to** normal chain and hostname validation. It fails closed and never offers a user
  override.
- **Key rotation**:
  1. Ship an agent release containing the new backup pin.
  2. Switch the server certificate to the backup key.
  3. Ship the next release with a fresh backup pin.

  Rotation must never leave fewer than two pins.
- **Policy signing key**: `enrollment` returns `policy_signing_public_key` (Ed25519, base64) and
  `signing_key_id`. The installer also embeds the key. If the two disagree, the agent refuses to
  enroll.

## 3. Enrollment

```mermaid
sequenceDiagram
    autonumber
    actor Parent
    participant PC as Parent client
    participant API as Backend REST
    participant DB as SQLite
    participant Agent as Agent service
    Parent->>PC: sign in (session cookie + CSRF)
    Parent->>PC: select child, confirm consent text vN
    PC->>API: POST /children/{child_id}/enrollment-codes {consent_acknowledged: true, consent_text_version: "vN"}
    API->>DB: BEGIN IMMEDIATE; check owner & ≤3 active codes; INSERT code_hash, expires_at = now+10m; COMMIT
    API-->>PC: 201 {code: "7KQ4-M2XD" (display), expires_at}
    Parent->>Agent: types code on child's PC (installer / agent setup)
    Agent->>API: POST /device/enrollments {pairing_code, device_fingerprint, device_name, agent_version, os_version}
    API->>API: IP rate limit (10 / 10 min)
    API->>DB: BEGIN IMMEDIATE
    API->>DB: UPDATE enrollment_codes SET consumed_at=now WHERE code_hash=? AND consumed_at IS NULL AND revoked_at IS NULL AND expires_at>now RETURNING parent_id, child_id, consent…
    alt 0 rows (unknown / expired / consumed)
        API->>DB: INSERT security_event ENROLLMENT_FAILED; COMMIT
        API-->>Agent: 400 PAIRING_CODE_INVALID (uniform)
    else 1 row
        API->>DB: check no ACTIVE device with same fingerprint_hmac (409 DEVICE_ALREADY_ENROLLED)
        API->>DB: INSERT device (consent_by, consent_at, consent_text_version), device_status, device_policy_state (effective_revision=1)
        API->>DB: INSERT ACCESS + REFRESH credentials (hashed); security_event ENROLLMENT_SUCCEEDED
        API->>DB: COMMIT
        API-->>Agent: 201 {device_id, child_id, access_token, access_expires_at, refresh_token, refresh_expires_at, policy_signing_public_key, signing_key_id, server_time, heartbeat_interval_sec}
    end
    Agent->>API: GET /device/policy (Bearer access)
    API-->>Agent: 200 signed effective policy (revision 1)
    Agent->>Agent: verify signature + device_id, apply, open WS
```

Rules:

- Codes are 8 Crockford-Base32 characters. Clients may display them as `XXXX-XXXX`, and the server
  ignores `-`, spaces, and letter case.
- Unknown, expired, and consumed codes all return the same response, `400 PAIRING_CODE_INVALID`,
  so the response reveals nothing about which codes exist.
- **Concurrency**: the conditional `UPDATE … WHERE consumed_at IS NULL` inside `BEGIN IMMEDIATE`
  guarantees exactly one winner. The loser gets `PAIRING_CODE_INVALID`.
- `device_fingerprint` is an opaque string (≤ 128 characters) computed by the agent, for example
  `SHA-256(MachineGuid ‖ install salt)`. The server stores only `HMAC(index_key, fingerprint)`.
- **Retry safety**: if the agent loses the 201 response, the code is already consumed and an ACTIVE
  device exists for this computer. The parent removes that device from the device list, then
  generates a new code; until then enrollment returns 409 `DEVICE_ALREADY_ENROLLED`, whose message
  says so. Enrollment is one transaction: a refused enrollment leaves its code unused.
- **Re-enrollment**: enrolling a computer whose earlier device is `REVOKED` or `REMOVED` creates a
  new `device_id`; a device is never reactivated.

## 4. Token Lifecycle

| Operation | Request | Success | Failure |
|---|---|---|---|
| Use access token | `Authorization: Bearer` | — | 401 `TOKEN_EXPIRED` / `TOKEN_INVALID` → refresh; 403 `DEVICE_REVOKED` → stop and wipe (§9); 403 `DEVICE_DELETION_PENDING` → the child was deleted: only refresh, heartbeats, and deletion instructions are served (§8) |
| Refresh | `POST /device/tokens/refresh {device_id, refresh_token, device_fingerprint}` | 200: new access **and new refresh** token (the refresh token is valid 90 days from issue; no absolute cap) | 401 `REFRESH_INVALID` (unknown or expired token, or a wrong fingerprint; after a wrong fingerprint the stored refresh token stays valid) → re-enroll if it persists; 401 `REFRESH_REUSED` → every credential revoked and the device `REVOKED`; later requests get 403 `DEVICE_REVOKED` → stop and wipe (§9), then re-enroll |
| Child-view token | `POST /device/child-view-tokens` (Bearer access) | 201 `{token, expires_at}` | — |

- The agent refreshes when fewer than 2 minutes of access-token lifetime remain, and on any 401
  `TOKEN_EXPIRED`. The server allows at most 30 refreshes per 10 minutes per device (429 with
  `Retry-After`).
- **Refresh rotation is atomic.** The agent must persist the new refresh token **before**
  discarding the old one.
- **Lost response.** The agent sends every refresh with an `Idempotency-Key` (UUID) and keeps that
  key with the old token until it has persisted the new pair. If the response is lost, it retries
  with the **same old token and the same key** within 60 s. The server stores the key on the
  rotated credential row, so this works across server restarts. If the successor token is still
  unused, the server revokes it and issues a **fresh** pair. The response is equivalent, not
  byte-identical, because plaintext tokens are never stored.
- **Reuse.** Any other reuse (a different key, after 60 s, or a successor that has already been
  used) returns `REFRESH_REUSED`. The family is revoked and the device must re-enroll.

## 5. Policy Retrieval and Verification

`GET /device/policy`, with optional `If-None-Match: "rev-<n>"`.

- **304** if `<n>` is the current effective revision.
- **200** otherwise, with this body:

```json
{
  "document": "<base64 of canonical JSON bytes>",
  "signature": "<base64 Ed25519 signature over the decoded document bytes>",
  "signing_key_id": "k1",
  "effective_revision": 43
}
```

The decoded `document` (canonical JSON, RFC 8785 subset, no floats) has this shape:

```json
{
  "schema": "ogk.policy/1",
  "device_id": "…", "child_id": "…",
  "effective_revision": 43,
  "source": { "policy_id": "…", "scope": "DEVICE", "version": 7 },
  "classification_revision": 12, "exemption_revision": 3,
  "issued_at": "2026-11-29T08:15:00.000Z",
  "time_zone": "Asia/Ho_Chi_Minh",
  "screen_time": {
    "weekday_quota_min": 120, "weekend_quota_min": 180,
    "warning_thresholds_min": [10, 5, 1], "grace_period_sec": 60,
    "schedule_slots": "0000…(336 chars)…"
  },
  "applications": [ { "action": "BLOCK", "match_type": "EXE_NAME", "value": "game.exe", "reason": "…" } ],
  "domains": [ { "action": "BLOCK", "domain": "example.org", "include_subdomains": true, "reason": "…" } ],
  "categories": { "AGE_INAPPROPRIATE": { "action": "BLOCK", "domains": ["…"] }, "EDUCATION": { "action": "ALLOW", "domains": [] } },
  "safesearch_enabled": true,
  "exemptions": [ { "kind": "DOMAIN", "value": "emergency.example", "include_subdomains": true, "purpose": "EMERGENCY" } ],
  "precedence": ["EXEMPTION", "LOCK_COMMAND", "SCHEDULE_OR_QUOTA", "ALLOW_RULE", "BLOCK_RULE", "CATEGORY_BLOCK", "DEFAULT_ALLOW"]
}
```

Document notes (Contract Pack v1.3.9, documentation only; no field changes):

- **Size.** The decoded `document` is at most 1 MiB, even with every category blocked and the
  maximum number of rules (500 applications, 1000 domains).
- **Category domains.** Each domain in `categories.<code>.domains[]` covers itself and all of its
  subdomains. The lists come from the classification dataset version in force
  (`classification_revision`); each domain belongs to exactly one category. Every category
  carries its list, allowed or blocked.
- **`UNCLASSIFIED`** (Contract Pack v1.3.10). Its list is always empty. When its action is
  `BLOCK`, a host that no category list covers is blocked as `CATEGORY_BLOCK`; precedence still
  applies, so while use is permitted an `ALLOW_RULE` keeps such a host reachable, and exempted
  resources are always reachable. The Dashboard warns the parent before enabling it.
- **Precedence** (Contract Pack v1.4.0, behaviour change: time limits are absolute).
  `precedence` lists, highest first, which kind decides when several match: `EXEMPTION` >
  `LOCK_COMMAND` > `SCHEDULE_OR_QUOTA` > `ALLOW_RULE` > `BLOCK_RULE` > `CATEGORY_BLOCK` >
  `DEFAULT_ALLOW`. The first kind that matches decides; the agent MUST read the order from the
  signed array, never hard-code it. `LOCK_COMMAND` matches every application and host while a
  `LOCK` command is in force (reserved now; remote commands come in a later release);
  `SCHEDULE_OR_QUOTA` matches every application and host while the schedule restricts the
  current slot or the day's quota is used up (including after the grace period). So a lock,
  bedtime or an exhausted quota locks the whole computer except the exempted resources, and
  allow and block rules apply only while use is permitted. There is no "more specific domain
  wins" and no "hash beats name" tie-break. Examples:
  - `GAMING` blocked and an allow rule for `vn.example-game.com` → allowed (`ALLOW_RULE` beats
    `CATEGORY_BLOCK`).
  - An allow rule for `example.com` with `include_subdomains: true` and a block rule for
    `ads.example.com` → `ads.example.com` is allowed (`ALLOW_RULE` beats `BLOCK_RULE`).
  - An allow rule for `vn.example-game.com` during bedtime (a restricted schedule slot) →
    blocked (`SCHEDULE_OR_QUOTA` beats `ALLOW_RULE`); under a `LOCK` command → blocked
    (`LOCK_COMMAND`).
  - An exempted resource during bedtime, after the quota or under a `LOCK` command → allowed
    (`EXEMPTION`). An exempted resource is never blocked, under any rule, category, schedule,
    quota or lock.
- **Applications.** ALLOW and BLOCK rules apply side by side (`action`); there is no
  allowlist-only mode. While use is permitted, an application no rule names is allowed; a lock,
  a restricted schedule slot or an exhausted quota blocks every application, named in an ALLOW
  rule or not, except exempted ones.

The agent **must**:

1. Verify the signature with the pinned public key for `signing_key_id`. Contract Pack v1 golden
   vectors (canonical bytes and signature, test key) let the agent test its verifier before the
   backend is complete.
2. Check `document.device_id` = its own `device_id`.
3. Reject the document if `effective_revision` ≤ the currently applied revision (anti-rollback,
   R-18). An equal revision is a no-op.
4. Apply the policy atomically, then report `applied_effective_revision` in the next heartbeat.
5. Keep enforcing the last valid policy indefinitely while offline. An expired or missing network
   never relaxes enforcement.
6. **Exemptions always apply.** The document's `exemptions[]` stay reachable under every state:
   quota lock, schedule lock, LOCK command, grace period, expired or refresh-failed credentials,
   and offline periods of any length. If no valid document is available (for example a corrupted
   cache), the agent enforces the **installer-embedded baseline exemption list**
   (`docs/contract-pack/v1/exemption-baseline.json`, the same source the server seeds from). It never blocks
   educational or emergency resources.

## 6. Heartbeat (REST fallback; the WS path is identical in content)

`POST /device/heartbeats`, with the same payload as the WS `heartbeat` message.

The response:

```json
{
  "server_time": "…",
  "sync_required": true,
  "latest_effective_revision": 43,
  "commands": [ { "command_id": "…", "seq": 17, "type": "GRANT_EXTRA_TIME", "grant_minutes": 15, "created_at": "…", "expires_at": "…" } ],
  "deletion_instructions": [ { "instruction_id": "…", "deletion_request_id": "…", "child_id": "…", "scope": "ACTIVITY", "range_start": null, "range_end": "…" } ],
  "next_heartbeat_sec": 60
}
```

- The server updates `device_status` and `device_daily_usage` in one short transaction, marks the
  returned commands and instructions `DELIVERED`, and then responds.
- **Usage rules** (research R-25 and R-26):
  - `used_sec` is the cumulative active time for that local date, and the server keeps the maximum
    value seen, so retries and reordering are safe.
  - `usage_backfill` covers ≤ 7 previous dates.
  - Dates outside [today − 7 d, today + 1 d] are ignored.
  - Usage for dates covered by a deletion is discarded and never stored again. The date
    containing the deletion's `range_end` is accepted only while it is still *today* in the
    child's time zone (the running counter the quota needs); when that date ends, the server
    deletes its usage and discards every later report for it, including backfill (Contract Pack
    v1.7.0, wording only; the agent does nothing differently).
  - After a deletion instruction, the agent deletes its **usage history** for the range but keeps
    today's running counter, which it needs for quota enforcement.
- **Heartbeat validation error** (Contract Pack v1.3.2, guidance only; v1.3.6 adds the rule
  for today's `usage`):

  | Status | Meaning | Agent action |
  |---|---|---|
  | HTTP 422 `VALIDATION_FAILED` | An entry of `usage` or `usage_backfill` is invalid; the whole heartbeat was refused and nothing from it was stored | Drop exactly the `usage_backfill` entries named in `details[].field` and resend the heartbeat at once. If today's `usage` is named, clamp the **reported** value into 0–86 400 and resend at once; never reset or lower the local counter, and keep enforcing the quota with the agent's own (higher) count, so a refused report can never hand the child a fresh daily quota. Never hold the heartbeat back, so a bad usage entry can never block policy sync (`sync_required`) |
- Over REST, the agent acknowledges and reports results with
  `POST /device/commands/{id}/acknowledgements`, `POST /device/commands/{id}/results`, and
  `POST /device/deletion-instructions/{id}/confirmations`. All three are idempotent.

## 7. Activity Event Synchronization

### 7.1 Local Queue Rules (agent)

- Each event is created once, with a fresh UUIDv4 `event_id` stored next to it. The `event_id`
  **never changes**, even when the event is re-batched.
- Events must contain only the seven fields. `subject` is an application executable name or a
  registrable domain (eTLD+1), and never a URL, path, query, or window title.
- Upload when there are ≥ 100 queued events, every 5 minutes, or on reconnect. Batches are ≤ 500
  events.
- (v1.4.1) `subject` by type: `app_start`, `app_stop`, `blocked_app` → an executable name (a bare
  file name, lower-case, ending in `.exe`, no path separator); `domain_query`, `blocked_domain` →
  a registrable domain (lower-case, punycode, no trailing dot, equal to its own registrable
  domain); `locked`, `quota_warning` → an executable name or `""`; `unlock_request`,
  `override_granted` → `""`. `duration_sec` is non-zero only for `app_stop`. Normalise before
  queueing: the server never rewrites a value (`INVALID_SUBJECT`, `INVALID_DURATION`).
- (v1.4.1) Rate limits: at most 30 batches per device per 10 minutes (429 `RATE_LIMITED` with
  `Retry-After`); the proxy also allows 60 requests per minute per client address, burst 120.
- Events whose timestamps fall in a local tombstone range (from `deletion.instruction`) are
  deleted, never uploaded.

### 7.2 Request

`POST /device/event-batches`. Idempotency is per event (`event_id`), and no batch-level key is used
(research R-31).

```json
{
  "batch_id": "b6a0…",
  "events": [
    { "event_id": "e1…", "event": { "ts": "2026-11-29T07:00:00.000Z", "device_id": "…", "child_id": "…", "type": "app_stop", "subject": "notepad.exe", "duration_sec": 900, "policy_id": "…" } },
    { "event_id": "e2…", "event": { "ts": "2026-11-29T07:01:00.000Z", "device_id": "…", "child_id": "…", "type": "domain_query", "subject": "example.org", "duration_sec": 0, "policy_id": "…" } }
  ]
}
```

### 7.3 Response (200, after commit)

```json
{
  "batch_id": "b6a0…",
  "summary": { "accepted": 1, "duplicate": 0, "discarded": 0, "rejected": 1 },
  "results": [
    { "event_id": "e1…", "outcome": "ACCEPTED" },
    { "event_id": "e2…", "outcome": "REJECTED", "reason": "INVALID_SUBJECT" }
  ]
}
```

### 7.4 Outcome Handling

| Outcome / status | Meaning | Agent action |
|---|---|---|
| `ACCEPTED` | Durably stored | Delete locally |
| `DUPLICATE` | Already processed earlier | Delete locally |
| `DISCARDED` | Past the 90-day retention or inside a deleted range | Delete locally; never resend |
| `REJECTED` + reason | Permanent validation failure (R-24 codes) | Delete locally; increment a local diagnostic counter (no content) |
| HTTP 413 `BATCH_TOO_LARGE` | > 500 events or > 512 KiB (v1.4.1: above the 1 MiB request limit the code is `PAYLOAD_TOO_LARGE`) | Split and resend |
| HTTP 422 `MALFORMED_BATCH` | Not parseable, or a missing or duplicate `event_id` within the batch | Fix; this is an agent bug, so do not loop forever |
| HTTP 401 / 403 | Auth | Refresh or stop |
| HTTP 429 / 503 | Retryable | Backoff `min(10 min, 5 s × 2^n)` ± 20 %, max 6 attempts per cycle, then wait for the next cycle |
| Network error | Unknown whether it was committed | Resend the **same** events, which is safe because of `event_id` |

Rejected events are never echoed with content. The response contains only `event_id`, `outcome`,
and `reason`.

## 8. Deletion Instructions

1. Receive the instruction (WS `deletion.instruction` or the heartbeat list).
2. Delete local cached events and usage records for `child_id` with `ts` in
   `[range_start or −∞, range_end]`.
3. Record a local tombstone for the range.
4. If `scope` is `CHILD` (the child was deleted, FR-079a): stop enforcing policy for that child,
   stop recording events, and delete the policy cache, before confirming. **Fail-safe**: a `scope`
   value the agent does not recognize (for example one added by a later server version) is treated
   as `CHILD`, never as `ACTIVITY` and never as a protocol error. Agents must not reject the
   instruction because of an unknown `scope` value.
5. Confirm with `deletion.confirm` or the REST confirmation.
6. Repeat confirmations are harmless.

After a `CHILD` instruction the server revokes the device on confirmation, or 30 days after the
deletion if it never confirms; the agent then follows the revoked row in §9.

The server reports device-side deletion as complete **only** after this confirmation.

## 9. Offline Behavior Summary

| Situation | Agent behavior | Server behavior |
|---|---|---|
| Network down (any duration) | Enforce the cached policy **including exemptions** (§5 rule 6); queue events and usage; keep executed-command and tombstone state | Device shown offline after 180 s; commands stay pending until they expire |
| Reconnect | (v1.4.0, MUST) On every successful connection or reconnection, REST or WebSocket, reset the heartbeat and reconnect backoff and send a heartbeat at once; then continue every 60 s ± 5 s. Refresh token if needed → WS connect → heartbeat with `usage_backfill` → fetch policy if `sync_required` → upload event queue → process commands and instructions | Re-send pending commands (seq order) and instructions; dedupe events |
| Offline > 90 days (refresh expired) | Keep enforcing; show "re-pairing required"; old events past retention are discarded on upload | Refresh rejected; the parent removes the old device, then enrolls the computer again (a new device) |
| Device revoked, removed, or household purged (online or offline, including a deleted child's device that stayed offline for more than 30 days; a revoked or removed device keeps getting 403 `DEVICE_REVOKED` until its credentials would have expired) | On close `4403` or 403 `DEVICE_REVOKED`: stop syncing and stop enforcing; **wipe the local cache**: activity events, usage history, request drafts, the policy cache, and the credentials; show "device removed by parent" | Open and new instructions for the device are `UNCONFIRMABLE`; device-side deletion is never reported as confirmed |

## 10. Clock Handling

- Every heartbeat response and the WS `hello` carry `server_time`. The agent keeps
  `offset = server_time − local_time`, using it for command-expiry checks and for `ts` sanity.
- The server rejects event `ts` values more than 5 minutes in the future (`TS_IN_FUTURE`).

## 11. Versioning

- `schema: "ogk.policy/1"` and WS protocol v1. A breaking change requires `/api/v2` or a new
  `schema` value, with the server supporting both during a migration window (Constitution IV).
