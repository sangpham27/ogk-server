# OpenGuard Kids Contract Pack v1.10.0

Week-1 integration package for the Windows agent, Dashboard, and Tray UI teams (research R-35).
Everything here is **test-only**: no production key, certificate, or secret is ever included.
The private keys under `tls/` are public on purpose, for testing: never use them to protect a real
server, and never pin them in a real agent.

| Path | Contents |
|---|---|
| `contracts/` | Frozen copies of `openapi.yaml`, `websocket-protocol.md`, and `agent-sync-protocol.md`. A test fails if they drift from the authoritative contracts in `specs/001-backend-management-system/contracts/` |
| `schemas/ws-messages.schema.json` | JSON Schema (2020-12) for every WebSocket message type |
| `examples/*.json` | Example payloads for enrollment, refresh (including the grace re-issue), heartbeat (REST and WebSocket), the signed policy envelope, command deliver, ack, and result, the event batch and its result, deletion instruction and confirm, the child-view token, the four usage reports and the child-view screen-time response (v1.9.0). Each file names the schema it validates against |
| `vectors/policy-vectors.json` | Ed25519 golden vectors: canonical document bytes, SHA-256, signature, and expected agent behavior (accept, anti-rollback, reject a bad signature, reject a wrong device) |
| `tls/` | Test CA, current and backup server certificates and keys, and their SPKI SHA-256 pins (`pins.json`) |
| `exemption-baseline.json` | The mandatory exemption baseline that the agent installer embeds as its fallback. The current content is **placeholder** reserved domains; the production list needs the project owner's approval |
| `SIGNOFF.md` | External review status |

## How to use the vectors (agent team)

1. Base64-decode `canonical_b64` to get the exact signed bytes. Verify `signature_b64` with
   `public_key_b64`, a raw Ed25519 public key.
2. Re-serialize `document` with your canonical-JSON implementation (keys sorted, no whitespace,
   UTF-8, NFC strings, integers only) and compare the bytes with the decoded `canonical_b64`.
3. Apply each vector's `expect`: `accept`; `accept-then-ignore` (anti-rollback after revision 43);
   `reject-signature`; `reject-device` (the document's `device_id` differs from `agent_device_id`).

## Regenerating (backend team)

```bash
uv run python -m scripts.contract_pack.make_vectors    # deterministic, from a public test-only seed
uv run python -m scripts.contract_pack.make_examples
uv run python -m scripts.contract_pack.make_tls        # new random test keys; also regenerates the pins
uv run pytest tests/contract_pack
```

A contract change requires deliberately publishing a new pack version. The drift test enforces
this.

## Revision notes

- **v1.10.0 (2026-12-21)**: **Child requests: a child may report a blocked application**
  (assignment principle NT3; the agent protocol, its messages and fields, vectors, examples and
  the signed policy document unchanged; `schema` stays `ogk.policy/1`):
  - `ChildRequestCreate.type` and `ChildRequest.type` gain `BLOCKED_APP`. Its body carries
    `executable`, the program's file name as application rules name it (a bare file name, lower
    case, ending in `.exe`, no path; otherwise 422 `VALIDATION_FAILED`, field `executable`, issue
    `INVALID_EXE_NAME`). The server never rewrites it. `executable` is required for `BLOCKED_APP`
    and refused on the other types (issue `NOT_ALLOWED`); `domain` is refused on `BLOCKED_APP`.
    Clients MUST send the executable in lower case (Windows process names are often mixed case);
    the server refuses upper case with `INVALID_EXE_NAME` and never rewrites it.
  - `ChildRequest` gains `executable` (null for the other types).
  - Approving a `BLOCKED_APP` request records the decision only, like `BLOCKED_SITE`: no policy
    changes; the parent adds an allow rule if they agree. The cap of 3 live pending requests per
    type per device counts `BLOCKED_APP` on its own.
  - Migration 0011 rebuilds `child_requests` (new `executable` column and CHECK; the `type` and
    `domain` CHECKs accept the new type). Grant links of `remote_commands` are kept.
- **v1.9.0 (2026-12-20)**: **Usage reports (US11): additive response fields and declared statuses
  only.** The agent protocol, its messages and fields, the golden vectors, the signed policy
  document and the 92-day query window are all unchanged; no path, parameter, request body or
  authentication changed. For User Story 11:
  - New schemas `ReportDayStatus` (`DATA` / `EMPTY` / `UNAVAILABLE`), `UnavailableReason`
    (`DELETED` / `RETENTION`, `RETENTION` wins when both apply) and `UnavailableDay`
    (`{date, reason}`).
  - `ScreenTimeReport` rows gain `status`, `unavailable_reason` (null unless UNAVAILABLE) and
    `days_in_range` (1-7; partial boundary weeks are < 7, `bucket_start` is the week's Monday);
    all four reports gain a top-level `unavailable_days` array (ordered by date). UNAVAILABLE days
    contribute zero to every figure.
  - `BlockedCountsReport` has one row per local day, each with `status` and `unavailable_reason`.
  - Declared statuses added: `403` and `422` on the four parent report routes; `401`, `404` and
    `422` on the four `/child-view/reports/*` routes; `401` on `childViewScreenTime`
    (`/child-view/screen-time` closes the US9 gap: today's quota, grants, used and remaining per
    own ACTIVE device).
  - New examples: `report-screen-time`, `report-top-applications`, `report-top-domains`,
    `report-blocked-counts`, `child-view-screen-time-response`.
  - Day-status wording: `DATA` means the day is available with something to report; `EMPTY` means
    the day is available (not deleted, within retention) but nothing was recorded for this report.
    `DELETED` means the day overlaps the range of any ACCEPTED deletion request (its tombstone
    exists), whether or not the server purge or the devices have finished; `RETENTION` means the
    day starts more than 90 days before today in the child's time zone. `quota_sec` is null for
    every day except today in the child's time zone and always null in weekly rows; `days_in_range`
    is 1 for daily rows and 1-7 for weekly rows.
  - Wording fix (not a behaviour change): the `from` and `to` query-parameter descriptions were
    quoted so their comma and semicolon no longer parse as stray YAML keys; `to` now reads "the
    range from..to covers at most 92 days" (inclusive of both ends).
- **v1.8.0 (2026-12-17)**: **Child requests: child view (Tray UI) and parent API only** (no new
  schema; the agent protocol, its messages and fields, vectors, examples and the signed policy
  document unchanged; `schema` stays `ogk.policy/1`, deviation D-1 of the constitution stays). For
  User Story 10 (decided 2026-12-17):
  - `POST /child-view/requests` (`childViewCreateRequest`): a `BLOCKED_SITE` request's `domain` is
    normalised by the server to its **registrable domain** (eTLD+1, as `lookupClassification`
    does), which is what it stores and returns (`ChildRequest.domain`); `m.youtube.com` becomes
    `youtube.com`. A host refused for other domain inputs (`INVALID_HOSTNAME`, an IP literal
    included) or with no registrable domain is 422 `VALIDATION_FAILED`. The pending cap now reads
    "at most 3 pending per type per device" (TA-08; the rule itself is unchanged). There is still no
    rate limit and no 429: the pending cap and the `Idempotency-Key` bound repeated submissions.
  - `approveChildRequest` and `rejectChildRequest`: 503 `CLIENT_ADDRESS_UNAVAILABLE` is now
    declared (the decision is household-audited with the client IP; nothing changes without one),
    and 422 `VALIDATION_FAILED` for the optional `note`, which now follows the character rules of
    policy rule reasons (1-200 characters after NFC normalisation, Basic Multilingual Plane only;
    `minLength: 1` added). The child sees the note as `decision_note`.
  - Not changed: the agent learns of an approved extra-time request only through the existing
    `GRANT_EXTRA_TIME` command (`origin` `CHILD_REQUEST`, `child_request_id`, 15 minutes); no
    WebSocket or heartbeat message carries a decision. Approving a `BLOCKED_SITE` request changes
    no policy.

- **v1.7.0 (2026-12-14)**: **Dashboard and deletions: additive** (one new schema,
  `DeletionConfirmation`, see below; the agent protocol's other messages and fields, vectors,
  examples and the signed policy document unchanged; `schema` stays `ogk.policy/1`, deviation D-1 of the constitution stays). For User Story 8:
  - `POST /children/{child_id}/activity-deletions` (`requestActivityDeletion`): 503
    `CLIENT_ADDRESS_UNAVAILABLE` is now declared, as on the other household-audited parent routes.
    The request is audited with the client IP (household audit action
    `ACTIVITY_DELETION_REQUESTED`, identifiers and the range only) and refused without one; nothing
    is deleted.
  - `GET /health/ready` (wording only): readiness also waits until the deletion journal has been
    re-applied at start, so a database restored from an older backup is never served (the service
    never reports ready until the replay is done: no connection is accepted, or readiness answers
    503).
  - `agent-sync-protocol.md` §6 (wording only): the heartbeat example's deletion instruction now
    shows the required `deletion_request_id` and `scope`, as in the `DeletionInstruction` schema.
  - `deleteChild` summary (wording only): it now cites scenario US8.10 (the US8 scenarios were
    renumbered).
  - `agent-sync-protocol.md` §6 usage rules (wording only, decided 2026-12-14): the usage of the
    date containing a deletion's `range_end` is accepted only while that date is still today in the
    child's time zone; when it ends, the server deletes it and discards every later report for it,
    backfill included. Agents keep sending usage as before (they never see a usage outcome).
  - **Agent-visible** (decided 2026-12-15): the reply to a deletion confirmation now has a body.
    `deviceConfirmDeletion` (`POST /device/deletion-instructions/{instruction_id}/confirmations`)
    answers `200` with the new schema `DeletionConfirmation {instruction_id, status}`, and the
    WebSocket `deletion.confirm.ok` carries the same payload (websocket-protocol §5.5). `status` is
    `CONFIRMED`, or `UNCONFIRMABLE` when the instruction was already closed (nothing changes then);
    a repeated confirmation gets the same reply. Agents may ignore the body: confirming stays
    idempotent and an unknown or another device's instruction is still `NOT_FOUND`.
  - Not changed: after a child deletion the parent follows its deletion request by the id from the
    `202` (`GET /activity-deletions/{deletion_id}`); a household-level list of deletion requests is a
    possible later change.

- **v1.6.0 (2026-12-13)**: **Child view: behaviour change, child-view responses only** (no schema
  change; parent routes, the agent protocol, vectors, examples and the signed policy document
  unchanged; `schema` stays `ogk.policy/1`, deviation D-1 of the constitution stays). For
  `GET /child-view/policy-history` (`childViewPolicyHistory`, User Story 7):
  - `PolicyAuditRecord.source_ip` is now filled as in the parent's history: the source address of
    the request that made the change, `null` for `SYSTEM` records. Before v1.6.0 it was always
    `null` in child-view responses ("source IP redacted — G-4"). Brief F4 (mandatory) and NT5:
    the child has the right to view the same log as the parent.
  - The child's history holds the same records, in the same order, with the same content as the
    parent's `listPolicyHistory` for that child; an administrator actor's id stays anonymized.
  - Child-view clients must expect a non-null `source_ip` and show it (the schema already allowed
    a string).

- **v1.5.0 (2026-12-13)**: **Dashboard: additive, parent routes only** (agent protocol, vectors,
  examples and the signed policy document unchanged; `schema` stays `ogk.policy/1`, deviation
  D-1 of the constitution stays). For `POST /devices/{device_id}/commands` (`issueCommand`, User Story 6):
  - Rate limit: 10 commands per device per minute → 429 `RATE_LIMITED` with `Retry-After`;
    nothing is created.
  - 503 `CLIENT_ADDRESS_UNAVAILABLE` is now declared, as on the other household-audited parent
    routes: a command is audited with the client IP and refused without one.
  - No daily cap on `GRANT_EXTRA_TIME`: the parent decides.

- **v1.4.1 (2026-12-11)**: **Agent: values and documentation only** (no schema change; vectors
  and examples unchanged; `PAYLOAD_TOO_LARGE` is the server's existing body-limit code, now
  documented). For `POST /device/event-batches` (User Story 5):
  - Rate limits: 30 batches per device per 10 minutes → 429 `RATE_LIMITED` with `Retry-After`;
    the proxy also allows 60 requests per minute per client address (burst 120). Back off as for
    any 429 (agent-sync §7.4).
  - `ActivityEvent.subject` by type: an executable name per the rule application rules use
    (a bare file name, lower-case, ending in `.exe`) for `app_start`, `app_stop`, `blocked_app`;
    a registrable domain (lower-case, punycode, equal to its own registrable domain) for
    `domain_query`, `blocked_domain`; an executable name or `""` for `locked`,
    `quota_warning`; `""` for `unlock_request`, `override_granted`. Otherwise `REJECTED`
    `INVALID_SUBJECT`.
  - `duration_sec` is non-zero only for `app_stop` (otherwise `REJECTED` `INVALID_DURATION`).
  - A body over the 1 MiB request limit is answered 413 `PAYLOAD_TOO_LARGE` (by the server or
    the proxy) instead of `BATCH_TOO_LARGE`; the agent's action is the same: split and resend.

- **v1.4.0 (2026-12-10)**: **Agent: behaviour change** (approved 2026-12-10; `schema` stays
  `ogk.policy/1` because the order was always carried in the signed array).
  - **Note for the agent team: time limits are now absolute.** The signed `precedence` array is
    now `EXEMPTION` > `LOCK_COMMAND` > `SCHEDULE_OR_QUOTA` > `ALLOW_RULE` > `BLOCK_RULE` >
    `CATEGORY_BLOCK` > `DEFAULT_ALLOW`. A `LOCK` command, a restricted schedule slot and an
    exhausted quota lock the whole computer except exempted resources; allow and block rules
    apply only while use is permitted. Read the order from the array and never hard-code it;
    accept the new kind `LOCK_COMMAND` (reserved now; remote commands come later). Examples in
    `agent-sync-protocol.md` §5: an allowed host during bedtime → blocked; under `LOCK` →
    blocked; an exempted resource during bedtime → allowed.
  - `vectors/policy-vectors.json` and `examples/signed-policy-envelope.json`: **every vector was
    regenerated** because the signed array changed (new bytes, SHA-256 and signatures). This is a
    one-time exception to "published vectors never change"; re-run your vector tests.
  - `agent-sync-protocol.md` §9 and `websocket-protocol.md` §8: on every successful connection
    or reconnection the agent MUST reset its heartbeat and reconnect backoff and send a heartbeat
    at once. After a dataset release a device then holds the new revision within one heartbeat
    interval (60 s ± 5 s) of its first successful contact, plus the fetch.
  - `openapi.yaml`, `lookupClassification`: **Dashboard**: the path takes any normalised
    hostname (parameter schema `Hostname`, was `RegistrableDomain`) and is answered for its
    registrable domain, as enforcement does (a dataset domain covers its subdomains, v1.3.9):
    `m.youtube.com` returns `domain` `youtube.com` and its category. A host under an unknown
    suffix, or a domain without a row, is `UNCLASSIFIED` with no `updated_at` (not an error). A
    malformed host, an IP literal or a bare public suffix (`co.uk`) is refused with 422
    `VALIDATION_FAILED` (newly declared), one detail with `field` `domain` and `issue`
    `INVALID_HOSTNAME`; no new issue code.
  - `openapi.yaml`, `ExemptedResource` and `PolicyView.exemptions`: **Dashboard**: the schema is
    stated in full (`id`, `kind`, `value`, `include_subdomains`, `purpose`, `label`, all
    required). It was an `allOf` over the closed `ExemptedResourceCreate`, which refused the `id`
    it required, so no answer could validate. The payload is unchanged; the parent policy views
    and `/child-view/policy` now return `exemptions[]` (FR-110).
- **v1.3.11 (2026-12-10)**: **Dashboard**: documentation only; no route, field or schema removed.
  User Story 12 (System administration) is deferred (out of v1 scope). These `openapi.yaml`
  operations stay in the contract but are **not implemented in v1** (marked in their summary):
  `adminDisableParent`, `adminEnableParent`, `adminPurgeParent`, `adminListClassifications`,
  `adminPutClassification`, `adminDeleteClassification`, `adminListExemptions`,
  `adminAddExemption`, `adminRemoveExemption`, `adminListAudit`, `adminListSecurityEvents`.
  Still implemented: `adminCreateParent`, `adminListParents`, `adminResetTemporaryPassword`.
- **v1.3.10 (2026-12-10)**: **Agent and Dashboard**: additive; no message, field, route or
  schema change, and the published vectors are byte-for-byte unchanged.
  - `vectors/policy-vectors.json`: new vector `policy-populated-categories` (`accept`): every
    category lists sorted domains, both actions, `UNCLASSIFIED` blocked with an empty list, and
    the two US4.15 precedence examples as rules.
  - `agent-sync-protocol.md` §5 and `openapi.yaml` (`PolicyContent.categories`): blocking
    `UNCLASSIFIED` blocks every host in no category list, unless an allow rule or an exemption
    applies; exempted resources stay reachable. **Dashboard**: warn the parent before enabling
    it.
  - `openapi.yaml` (`PolicyContent`): a host whose last label is all digits (an IP literal) is
    refused with `INVALID_HOSTNAME`; the server is stricter than the `Hostname` pattern.
  - `websocket-protocol.md` §6.1: the agent SHOULD fetch at once when
    `hello.latest_effective_revision` is higher than its applied revision; the server does not
    depend on it.
- **v1.3.9 (2026-12-10)**: **Agent and Dashboard**: documentation only; no new message, field,
  route or schema change. `openapi.yaml`, `PolicyContent`: clients send normalised values and the
  server never rewrites them; the issue codes are `INVALID_EXE_NAME`, `INVALID_SHA256` and
  `INVALID_HOSTNAME` (the codes deployed since User Story 3); a domain both allowed
  and blocked is `DUPLICATE`. `agent-sync-protocol.md` §5: the decoded document is at most 1 MiB;
  each category domain covers its subdomains; the `precedence` order with examples (no
  specificity or hash-over-name tie-break); ALLOW and BLOCK application rules side by side.
- **v1.3.8 (2026-12-10)**: **Dashboard**: `openapi.yaml`, `publishDevicePolicy` and
  `removeDeviceOverride`: a REVOKED device's override is still accepted (201) or removed (204),
  but it changes no effective revision and reaches no device (only ACTIVE devices are raised).
  Hide override editing for REVOKED devices; a REMOVED device stays 404. Documentation only; no
  new message, field or route.
- **v1.3.7 (2026-12-09)**: **Agent**: `websocket-protocol.md` §2 and §7: a frame over 64 KiB
  may be closed with `1009` by the server's transport (its frame cap is 64 KiB) before the
  application can answer `4400`; the agent treats `1009` exactly like `4400`. Documentation
  only; no new message, field or route.
- **v1.3.6 (2026-12-09)**: **Agent**: `agent-sync-protocol.md` §6, heartbeat 422 guidance: when
  today's `usage` is named in `details[].field`, the agent clamps the reported value into
  0–86 400 and resends at once; it never resets or lowers its local counter and keeps enforcing
  with its own count (a refused report must never give the child a fresh daily quota).
  `usage_backfill` entries named are still dropped. Guidance only; no new code, field or route.
- **v1.3.5 (2026-12-09)**: **Dashboard**: `publishDevicePolicy` names `422 EXEMPTION_CONFLICT`
  beside `422 VALIDATION_FAILED`, as the child-policy publish already did; `getDevicePolicy`,
  `removeDeviceOverride` and `publishDevicePolicy` state that a REMOVED device is `404 NOT_FOUND`.
  Documentation clarification; no new code, field, route or behaviour.
- **v1.3.4 (2026-12-09)**: **Dashboard, Tray UI**: `PolicyAuditRecord` documents how to read a
  history entry: `action` says what happened, and a null `new_value` never means "policy
  deleted". `OVERRIDE_REMOVED` carries the removed override as `previous_value` and null as
  `new_value` (the device falls back to its child's policy). Documentation clarification; no new
  code, field or route.
- **v1.3.3 (2026-12-08)**: **Dashboard**: `PolicyContent` documents two validation rules the
  backend applies: text fields in policy content are limited to the Basic Multilingual Plane after
  NFC (`details[].issue` `UNSUPPORTED_CHARACTER`), and duplicate rules are refused (`DUPLICATE`).
  Both are `422 VALIDATION_FAILED` with `details[].field` the JSON path. Documentation
  clarification; no new code, field or route.
- **v1.3.2 (2026-12-07)**: **Agent**: `agent-sync-protocol.md` §6 adds handling guidance for a
  heartbeat answered `422 VALIDATION_FAILED`: drop the usage entries named in `details[].field`
  and resend at once, so a bad usage entry never blocks policy sync. Guidance only; no new code,
  field or route.
- **v1.3.1 (2026-12-07)**: **Dashboard**: `POST /children/{child_id}/policy/versions`,
  `POST /devices/{device_id}/policy/versions`, and `DELETE /devices/{device_id}/policy` now
  declare `503 CLIENT_ADDRESS_UNAVAILABLE`: a policy change is audited with its source address,
  so a request with no resolvable client IP is refused and nothing changes (R-14). Handle it as for
  the other audited changes (v1.1.3). The policy routes are not served yet (User Story 3).
  Additive; no other change.
- **v1.3.0 (2026-12-05)**: **one code for every version conflict.** **Dashboard**: a stale
  write is answered `409 VERSION_CONFLICT`, with the current version in
  `error.details[0].context.current_version`, for the child profile
  (`PATCH /children/{child_id}`), the device rename (`PATCH /devices/{device_id}`), and policy
  publishing (`POST /children/{child_id}/policy/versions` and
  `POST /devices/{device_id}/policy/versions`). `POLICY_VERSION_CONFLICT`
  is withdrawn and the `PolicyVersionConflict` response is renamed `VersionConflict`; the policy
  routes are not served yet (User Story 3), so no running client changes behaviour. On
  `VERSION_CONFLICT` re-read the resource, show the current values, and let the parent retry.
  Other `409 CONFLICT` answers (a state change that is not allowed, a duplicate) are unchanged;
  renaming a removed device is `409 CONFLICT`.
- **v1.2.0 (2026-12-05)**: contract changes from the User Story 2 analysis decisions (spec.md,
  session 2026-12-05). The server implementation lands with tasks T283 – T289 (US2); until then
  the running backend does not serve device routes.
  - **Agent**:
    - **refresh reuse now revokes the device**: `401 REFRESH_REUSED` revokes every credential and
      marks the device `REVOKED`; every later request gets `403 DEVICE_REVOKED`, so stop, wipe
      (agent-sync-protocol §9), and enroll again;
    - **revoked credentials answer `403 DEVICE_REVOKED` until their natural expiry**: a device that
      was offline when it was revoked or removed still learns it on its next request, as long as
      its credential would still have been valid; only an unknown token is `401`;
    - a refresh with a wrong fingerprint is `401 REFRESH_INVALID` and the stored refresh token
      stays valid; refresh tokens are valid 90 days from issue, renewed on every refresh;
    - `/device/enrollments` may return `503 CLIENT_ADDRESS_UNAVAILABLE` (enrollment is audited with
      its source address); a refused enrollment (409, 503) leaves the code unused. On `409
      DEVICE_ALREADY_ENROLLED` show the server's message: the parent must remove the old device
      first. Enrolling again after revocation or removal returns a new `device_id`.
  - **Dashboard**:
    - code request: the consent text version must equal the server's current one, otherwise `422
      VALIDATION_FAILED`; a 4th unused code is `409 ENROLLMENT_CODE_LIMIT_REACHED` (show a specific
      message: at most 3 unused codes per parent);
    - device list: without `status`, ACTIVE and REVOKED devices; REMOVED only when requested;
    - revoke only an ACTIVE device (otherwise `409`); remove an ACTIVE or REVOKED device; removing a
      REMOVED device is `404`; removal withdraws consent for that device;
    - code request, rename, revoke, and remove may return `503 CLIENT_ADDRESS_UNAVAILABLE`.
- **v1.1.3 (2026-12-03)**: **Dashboard**: a change whose request reaches the server with no
  resolvable client IP is refused with `503 CLIENT_ADDRESS_UNAVAILABLE` and nothing changes. This
  covers a parent's password change, profile update, and child create, update, and delete, and
  every admin change on parent accounts, because each is audited with its source address
  (FR-073a, R-14). Before, the same refusal returned `500 INTERNAL`. It points to a server or
  proxy configuration problem: show a "try again later" message; an automatic retry does not help.
  The server implementation lands with T272. No other change.
- **v1.1.2 (2026-12-02)**: **Dashboard**: a session that has expired, whether 30 minutes idle or
  12 h after sign-in, returns `401 SESSION_EXPIRED` on its first use after expiry and is revoked on
  the server at that moment. Later use of it, like a missing, unknown, or logged-out session,
  returns `401 UNAUTHENTICATED`. Treat both codes as "sign in again". The server implementation
  lands with T262. No other change.
- **v1.1.1 (2026-11-30)**: **Agent**: a `deletion.instruction` with a `scope` value the agent does
  not recognize must be handled as `CHILD` (fail-safe), not rejected (agent-sync-protocol §8). The
  WebSocket schema still lists only the values the v1 server sends; validate `scope` leniently.
  No other change.
- **v1.1.0 (2026-11-30)**: contract changes from the 2026-11-30 spec clarifications. The contracts
  describe the target behavior; **the server implementation lands with tasks T258 – T264** (US1),
  and child deletion with T266 – T267 (US8). Until then the running backend still behaves as v1.0.0.
  - **Dashboard**:
    - send `X-OGK-Background: 1` on every automatic (polling) request, so polling does not keep an
      idle session alive;
    - drop the "account locked" message: `POST /auth/login` no longer returns 423. A locked account
      gets the same `401 INVALID_CREDENTIALS` as a wrong password;
    - treat `401 SESSION_EXPIRED` (30 minutes idle, or 12 h after sign-in) as "sign in again";
    - new `DELETE /children/{child_id}` (202), which deletes the child and all of the child's data.
  - **Agent**:
    - `deletion.instruction` (WS and heartbeat) carries a required `scope`: `ACTIVITY` or `CHILD`.
      On `CHILD`, stop enforcing policy and recording events for that child, delete the policy
      cache, then confirm (agent-sync-protocol §8);
    - new `403 DEVICE_DELETION_PENDING` for a deleted child's device: only token refresh,
      heartbeats, and deletion instructions are served;
    - on `403 DEVICE_REVOKED` or close `4403`, wipe the whole local cache, including the policy
      cache (§9). This covers a device that stayed offline for more than 30 days after its child
      was deleted.
  - The TLS fixtures and golden vectors did not change.

- **2026-11-29**: the TLS fixtures were regenerated, so **both SPKI pins changed**. The previous
  certificates lacked the Authority Key Identifier, Subject Key Identifier, and Key Usage
  extensions, so clients with strict X.509 verification (the Python 3.13+ default) rejected them.
  Take the current values from `tls/pins.json`. The contracts, examples, and golden vectors did not
  change.
