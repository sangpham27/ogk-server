# Feature Specification: OpenGuard Kids Backend Management System

**Feature Branch**: `001-backend-management-system` (spec directory; work currently on `main`)

**Created**: 2026-11-28

**Status**: Draft

**Input**: User description: "OpenGuard Kids — Backend Management System: a secure, reliable, and
privacy-preserving backend that connects parents, children, and Windows agents to manage children's
computer usage (authentication, child profiles, device enrollment, screen-time / application /
website policies, policy distribution, device status, permitted activity events, remote commands,
child requests, reporting, audit history, and data retention) — a supportive parental control
platform, not covert surveillance software."

## Overview

The backend is the central management platform of OpenGuard Kids. Parents use it to manage their
children and their children's Windows devices; Windows agents use it to obtain policies, report
permitted usage metadata, and receive commands; children use it to see — transparently — what rules
apply to them, what was recorded about them, and to ask their parents for exceptions.

Three commitments shape every requirement in this specification:

1. **Transparency over surveillance** — anything a parent can see about a child, the child can see
   too; nothing is collected covertly.
2. **Data minimization** — only the seven permitted activity-event fields are ever accepted, and
   activity data is deleted after 90 days or on parental request.
3. **Household isolation** — no actor can ever reach another household's children, devices,
   policies, reports, requests, or audit records.

The backend defines, distributes, and records. Local enforcement on the computer (process
termination, DNS filtering, session locking, time measurement, user interfaces) belongs to the
Windows agent and the client applications and is out of scope here.

## Clarifications

### Session 2026-11-28

- Q: How are parent accounts created? → A: Administrator-provisioned only; no self-registration.
- Q: How does a child authenticate to the child view? → A: Through their enrolled device's identity;
  no separate child password or PIN.
- Q: What is the daily screen-time quota scope across a child's devices? → A: A separate budget per
  device.

### Session 2026-11-29

- Q: Can a household have more than one parent account managing the same children? → A: No — one
  parent account per household; each child belongs to exactly one parent.
- Q: How long does a remote command stay valid if the device is offline? → A: Lock and Unlock expire
  10 minutes after creation; Grant-15-minutes expires at the end of the child's local day.
- Q: How is a batch with both valid and invalid events handled? → A: Valid events are accepted and
  invalid ones rejected individually with a per-event reason code; the whole batch is refused only
  for batch-level problems (authentication failure, oversize, malformed batch).
- Q: How long are policy audit records and security events retained? → A: Policy audit records are
  kept while the parent account exists and deleted with it; security events are kept for 1 year.
- Q: How much extra time does approving an additional-screen-time request grant? → A: A fixed
  15 minutes, carried out as a Grant 15 additional minutes command to the requesting device.

### Session 2026-11-29 (plan review decisions)

- Q: Can administrators disable, re-enable, and purge parent accounts? → A: Yes — disable/enable,
  and purge of a disabled account with all household data (FR-087, FR-088).
- Q: How long are administrative audit records kept? → A: 365 days.
- Q: How long are terminal remote commands, resolved child requests, and deletion-request metadata
  kept? → A: 90 days after reaching a terminal state; deletion tombstones are kept for as long as
  needed to prevent restoration (FR-082).
- Q: Does the child view of policy history show the parent's source IP address? → A: *(Superseded
  on 2026-12-13 by "Clarifications — Session 2026-12-13 (US7)": the child sees the source address,
  as the parent does.)* No — it is redacted for the child view.
- Q: What is the source of screen-time reports? → A: Device-reported per-device daily usage
  (heartbeats, including offline backfill), not application event durations.
- Q: What happens when a parent approves a request whose originating device is no longer active?
  → A: The approval is refused with a conflict error and the request stays pending so the parent can
  reject it.

### Session 2026-11-29 (analysis remediation decisions)

- Q: How should the capacity shortfall for one backend developer be handled? → A: Option A. Keep
  the full mandatory scope and extend the full-completion date (about week 19 at 35 h/week). The
  7-week academic milestone is an interim increment.
- Q: Should administrative changes to the classification dataset or exempted resources appear in
  household policy history? → A: Yes. One history record per affected household (P-1).
- Q: Should pending child requests expire? → A: Yes. After 30 days they become expired (final),
  and expired requests are deleted 90 days later (P-2).
- Q: Should authorization rules in the API contract be machine-readable? → A: Yes, as structured
  metadata on every operation (P-3).

### Session 2026-11-30

- Q: Which age bands can a child profile use, and which default filtering profile does each band
  start with? → A: Four bands (under 6, 6–11, 12–14, 15–17); every band starts from the 6–11
  default filtering profile, which the parent can relax.
- Q: What does a sign-in attempt on a locked account return, given that it must not reveal whether
  the account exists? → A: The same generic invalid-credentials response, in comparable time, as a
  wrong password or unknown email; the lock stays in force and is recorded as a security event. No
  distinct "account locked" response exists.
- Q: When does the failed sign-in counter reset? → A: On a successful sign-in and when a lock
  expires, so a new lock needs five new consecutive failures; failures do not otherwise age out.
- Q: Which story covers deleting a child profile, and what does it remove? → A: User Story 8
  (FR-079a). Deleting a child revokes the child's devices, deletes the profile and all of the
  child's server-side data, sends deletion instructions to the agents, and keeps tombstones so
  nothing is restored.
- Q: Should a parent session also end after a period of inactivity? → A: Yes. A session ends
  after 30 minutes without a request, and in any case no later than 12 hours after sign-in.
- Q: How are account and child-profile changes audited without keeping the child's personal data
  after deletion? → A: FR-073a. Each change records actor, time, source address, and old and new
  values (course brief F4); personal fields (email, display names) are recorded only as
  "changed", never their values; a child deletion record stores identifiers only.
- Q: Does a dashboard's automatic background request count as session activity? → A: No.
  Requests the client marks as background do not extend the idle timeout (FR-005).
- Q: Does the per-address sign-in limit count failed attempts only? → A: No. It counts every
  sign-in attempt from the address, successful or not.
- Q: Must the password hash and field encryption algorithms be named? → A: Yes (course brief F5):
  Argon2id or scrypt for passwords, AES-GCM for encrypted fields (NFR-003).
- Q: How can a deleted child's devices receive their deletion instruction if deletion revokes
  them? → A: They enter a deletion-only state: every request except receiving and confirming the
  instruction is refused, and they are revoked on confirmation or after 30 days (FR-079a).
- Q: What does the agent of a deleted child's device do? → A: On the child-deletion instruction it
  stops enforcing policy and stops recording events. Any agent that receives a "revoked" response
  wipes its local cache, which also covers a device that stayed offline for more than 30 days.
- Q: Which child-profile values may an audit record keep? → A: None. Display name, age band, and
  time zone are all recorded only as "changed", so no child data survives deletion in audit
  records (FR-073a).
- Q: What does an agent do with a deletion instruction whose scope it does not recognize? → A: It
  treats it as a child deletion (fail-safe): it stops enforcing, stops recording, deletes its
  cache for the child, and confirms (FR-079a).

### Session 2026-12-05 (User Story 2 analysis decisions)

- Q: What happens when a parent requests a pairing code while another is still valid? → A: The
  earlier code stays valid. A parent may hold at most 3 unused, unexpired codes across all their
  children; a 4th request is refused with 409 ENROLLMENT_CODE_LIMIT_REACHED and no code is issued
  (US2.4, FR-016a).
- Q: Does enrolling a revoked or removed computer again reactivate its old identity? → A: No. It
  creates a new device identity with its own consent record. Revocation is final; a device is
  never reactivated (US2.20, FR-021).
- Q: When is an unused pairing code revoked? → A: When its child is deleted (User Story 8) and when
  the parent account is disabled (User Story 12, deferred 2026-12-10, out of v1 scope) (FR-016a).
- Q: Are device changes audited like account and child-profile changes? → A: Yes (course brief
  F4). Code issued, device enrolled, renamed, revoked and removed each write a household audit
  record with the actor (the parent, the device, or the system), time, encrypted source address,
  and the changed fields. Status changes keep their old and new values; device names are recorded
  only as "changed"; a pairing code, fingerprint or credential is never recorded (FR-022a).
- Q: Which audit entries may lack a source address? → A: Only the automatic revocation after
  refresh reuse, which must never be refused, and (from constitution 1.1.0) system changes no
  request triggered. *Amended 2026-12-07 (constitution 1.1.0)*: the reuse revocation is recorded
  with the device as actor, its source address when one is resolvable, and origin
  `refresh-reuse`; it is no longer a system entry. The database enforces it: any other entry by
  a parent or a device without a source address is rejected (FR-022a).
- Q: What happens to the device when a rotated refresh credential is reused? → A: The device
  becomes REVOKED. Enrolling the same computer while its old identity is still ACTIVE is refused
  with 409 DEVICE_ALREADY_ENROLLED, whose message tells the parent to remove the old device first
  (US2.9, US2.12, US2.25).
- Q: How long is a refresh credential valid? → A: 90 days, renewed on every refresh, with no
  absolute cap; a device offline for longer must be enrolled again (FR-020, US2.24).
- Q: When is consent recorded? → A: When the parent requests the pairing code. That time and the
  consent text version are copied to the device at enrollment; the enrollment time is kept
  separately (FR-019).
- Q: Which consent text version is current? → A: The one set in the server configuration
  (`OGK_CONSENT_TEXT_VERSION`). A request acknowledging any other version is refused with 422
  VALIDATION_FAILED and no code is issued (US2.26).
- Q: Which device status changes are allowed? → A: Revoke only an ACTIVE device (otherwise 409);
  remove an ACTIVE or REVOKED device; removing a REMOVED device returns 404. REVOKED and REMOVED
  devices are deleted 90 days after the change (FR-021, FR-021a).
- Q: What does a refresh with the wrong fingerprint do? → A: 401 REFRESH_INVALID and a security
  event; the credential chain is not revoked (US2.11).
- Q: How is consent withdrawn? → A: Removing a device withdraws consent for it (US2.19).
- Q: Which devices does the device list show by default? → A: ACTIVE and REVOKED; REMOVED devices
  only with a status filter (US2.19).
- Q: Can a refused enrollment use up the pairing code? → A: No. Enrollment is one transaction;
  when it is refused with 409 the code stays unused (US2.9).
- Q: How does a revoked device that was offline learn it was revoked (course brief F5, "revocation
  list when a device is removed")? → A: Credentials of a revoked or removed device are kept, as
  hashes, until they would have expired, so presenting one returns 403 DEVICE_REVOKED, not
  "unknown"; the agent then wipes its cache (FR-022, US2.27).

### Session 2026-12-07 (User Story 3 plan decisions)

- Q: How fast must a device on heartbeat only hold a new policy? → A: By the first heartbeat
  after publication plus the fetch; a device with a real-time connection within seconds (at most
  60 s). No contract or constitution change (US3.14, FR-098, SC-015; research R-44).
- Q: Who is the actor of the automatic revocation after refresh reuse? → A: The device, with its
  source address when one is resolvable and origin `refresh-reuse`; system changes no request
  triggered record their origin (constitution 1.1.0; FR-022a, US2.21, FR-090, FR-100).
- Q: What happens to a usage entry dated outside today − 7 … today + 1? → A: The contract wins
  (agent-sync-protocol §6): it is silently dropped and the rest of the heartbeat is stored;
  negative values or values above 86 400 s still refuse the whole heartbeat with 422
  (FR-095, US3.19).
- Q: What screen time does the default profile allow? → A: Weekday 120 minutes, weekend 180
  minutes, restricted 22:00–06:00 every day in the child's time zone, with Age-inappropriate
  blocked and SafeSearch on; the same for new children and the backfill (FR-089, FR-090).

### Session 2026-12-07 (User Story 3 clarifications)

- Q: What should a device enforce after it has been unable to reach the server for a long time? →
  A: It keeps enforcing the last valid signed policy indefinitely, with exemptions always
  reachable; losing the network never relaxes enforcement. There is no offline mode and no N, and
  the signed document gains no field (agent-sync-protocol §5 rule 5, §9; US3.20, FR-096).
- Q: For the filtering parts of a policy, what does User Story 3 build and what waits for User
  Story 4? → A: US3 accepts, validates, stores and signs the full policy content the contract
  requires: rule formats as defined in the contract schema, the 500 and 1000 rule limits, all six
  categories, SafeSearch and exemption conflicts. US4 owns the classification dataset and category
  lookups, its own acceptance scenarios, and what the filtering rules mean for enforcement. Until
  US4 seeds the dataset, each category's domain list in the signed document may be empty. No
  contract change (FR-026).
- Q: Should daily time budgets per category (for example games at most 45 minutes a day) be part
  of version 1? → A: No. They stay an Optional Enhancement, built only after all mandatory
  requirements; contract v1.3.1 is unchanged.

### Clarifications — Session 2026-12-10 (US4)

Decided by the author in place of `/speckit-clarify`; Contract Pack v1.3.9 records the contract
side (documentation only, no schema change).

- Q: What is the minimum number of classified domains per category? → A: 20 (US4.10, FR-103,
  SC-020).
- Q: In which order do disagreeing rules resolve? → A: *(Superseded on 2026-12-10 by "Session
  2026-12-10 (US4 analysis)": time limits are absolute.)* Exactly the contract's existing
  precedence array: `EXEMPTION` > `ALLOW_RULE` > `BLOCK_RULE` > `CATEGORY_BLOCK` >
  `SCHEDULE_OR_QUOTA` > `DEFAULT_ALLOW`. No "more specific domain wins" rule and no "hash beats
  name" rule: an allow rule beats any block rule that also matches (US4.15, FR-108).
- Q: Allowlist-only mode or allow and block side by side for applications? → A: ALLOW and BLOCK
  rules side by side (`AppRule.action`); there is no allowlist-only mode (US4.16, FR-109).
- Q: Does the server normalise rule values? → A: No. The contract stays strict: clients send
  normalised values (domains lower-case, no trailing dot, internationalised names in punycode;
  executable names lower-case ending in `.exe`; SHA-256 as 64 lower-case hex characters). The
  server validates and refuses anything else with 422 `VALIDATION_FAILED`; it never rewrites a
  value. The Dashboard normalises before sending (US4.6 – US4.8, FR-101, FR-102).
- Q: How is the same domain both allowed and blocked reported? → A: As `DUPLICATE` (Contract Pack
  v1.3.3: a second rule for the same domain, whatever its action); no new code (US4.9).
- Q: Which issue codes name invalid rule values? → A: `INVALID_EXE_NAME`, `INVALID_SHA256` and
  `INVALID_HOSTNAME`, named in the contract (v1.3.9). These are the codes deployed since User
  Story 3; none is renamed.
- Q: Document size? → A: The contract states the signed document is at most 1 MiB; the compile
  time stays a success criterion only (SC-021).
- Q: Do a category's domains cover subdomains? → A: Yes, each domain in a category's list covers
  its subdomains; the contract states it (US4.12, FR-105).
- Q: Is a system change's origin exposed? → A: No. The origin is internal, checked by
  `ogk audit verify`, and not returned by the API (FR-107).
- Q: Category name in examples? → A: The contract code `GAMING`.
- Q: Who delivers dataset editing? → A: Not User Story 4. Administrator dataset editing (FR-084,
  FR-073) is deferred with User Story 12 (out of v1); the dataset changes only by release and
  migration, and the FR-107 mechanism serves migrations only (revised 2026-12-10).
- Q: Can a domain belong to two categories? → A: No: one category per domain (data-model.md,
  `domain_classifications.domain` is the key). The two-category edge case is dropped (FR-103).
- Q: How are exemptions described to parents and children? → A: With the contract's `label` and
  `purpose`, not "reasons" (US4.17, FR-110).

### Clarifications — Session 2026-12-10 (scope: parent features only)

- Q: Does System administration development continue in v1? → A: No. From 2026-12-10 only
  PARENT-role features are developed. Every admin feature already delivered stays (User Story 1:
  parent provisioning with a temporary password, temporary-password reset, account list);
  parents still cannot self-register (FR-010).
- Q: What happens to User Story 12? → A: It is **deferred (out of v1 scope)** in full: parent
  disable and re-enable (FR-087), account purge (FR-088, SC-014), administrator dataset and
  exemption editing (FR-084 except provisioning, and the administrator part of FR-073, US7.7),
  the admin audit and security-event listings, and every other admin route not built yet. The
  requirements stay in this specification, marked deferred, and are not release criteria for
  v1. Their contract routes stay, documented as not implemented in v1 (Contract Pack v1.3.11).
- Q: What stays mandatory from User Story 12's list? → A: The properties already delivered:
  administrators have no access to household data (FR-085) and the health check reveals nothing
  sensitive (FR-086); they are verified across stories.
- Q: What changes for dependent behaviour? → A: Unused pairing codes are revoked when their
  child is deleted (User Story 8); revocation on account disable waits for User Story 12. The
  classification dataset changes only by release and migration (FR-104, FR-107).

### Clarifications — Session 2026-12-10 (US4 analysis)

- Q: Does a parent's allow rule keep a site or application reachable during bedtime, after the
  daily quota is used up, or under a LOCK command? → A: No. Time limits are absolute. The
  precedence is `EXEMPTION` > `LOCK_COMMAND` > `SCHEDULE_OR_QUOTA` > `ALLOW_RULE` >
  `BLOCK_RULE` > `CATEGORY_BLOCK` > `DEFAULT_ALLOW`. A schedule restriction, an exhausted quota
  and a LOCK command lock the whole computer except the exempted resources; allow and block
  rules apply only while use is permitted. `LOCK_COMMAND` is reserved now, before remote
  commands are built (Contract Pack v1.4.0, a behaviour change) (US4.15, FR-108).
- Q: How many domains must each category hold? → A: At least 20 in each of the five classified
  categories; `UNCLASSIFIED` holds none by definition; at least 200 in total (FR-103, SC-020).
- Q: From when is the 60-second delivery bound after a dataset release measured? → A: From the
  device's first successful contact after the restart: the device holds the new revision within
  one heartbeat interval (60 s ± 5 s) of that contact, plus the fetch. On every successful
  connection or reconnection the agent MUST reset its heartbeat backoff and send a heartbeat at
  once (Contract Pack v1.4.0) (FR-107, SC-022).
- Q: Can a parent have their whole account deleted in v1? → A: No. Account deletion was part of
  User Story 12 (FR-088), deferred. In v1 a parent can delete each child's data (User Story 8,
  FR-079a); deleting the account and its remaining data is future work, and the privacy notice
  says so.
- Q: Does a compromised account stay signed in elsewhere? → A: No (verified, delivered by User
  Story 1): a password change revokes every other session of the parent, and an administrator's
  temporary-password reset revokes all of them.

### Clarifications — Session 2026-12-11 (US5)

Decided by the author in place of `/speckit-clarify`, checked against Contract Pack v1.4.0
(`openapi.yaml`, agent-sync-protocol §7 and §10). Where the contract defines a value it wins.

- Q: How are duplicates detected? → A: As the contract defines: per event by `event_id`
  (UUIDv4, generated once by the agent, unchanged when re-batched), unique per device; no
  batch-level key (`batch_id` is echoed only), no `Idempotency-Key`, no content fingerprint. An
  event already stored is `DUPLICATE` on every later upload, whatever its body; two genuine
  identical events have different `event_id`s and are both stored. The author's fallback (one
  `Idempotency-Key` per batch, 422 `IDEMPOTENCY_KEY_REUSED`) does not apply (US5.2, FR-052).
- Q: Is `subject` encrypted at rest? → A: Yes, with the existing field-encryption key (AES-GCM,
  the mechanism used for e-mail addresses and names); aggregation for reports decrypts in the
  application (US5.11, FR-112). Revised during planning (2026-12-11): a keyed index (HMAC, as
  for e-mail addresses) lets reports group and rank in the database; only the rows shown are
  decrypted.
- Q: How long are events kept? → A: 90 days by `ts` (the contract's `RETENTION_EXPIRED`
  boundary); the retention job, built in this story for events (it did not exist before),
  deletes them as a `SYSTEM` change with its origin, recorded in a structured log entry
  (constitution 1.1.0, research R-67); PRIVACY.md states it in the retention table as part of the US5 tasks
  (US5.12, FR-078).
- Q: Do events count toward screen time? → A: No. Heartbeat usage stays the single source for
  screen time and quota (US3); events never change usage, remaining time or policy revisions
  (FR-113).
- Contract values used instead of the draft's suggestions: 512 KiB (not 256 KiB) and 500 events
  → 413 `BATCH_TOO_LARGE`; 422 `MALFORMED_BATCH` for an unparseable batch or a missing or
  repeated `event_id`; per-event reasons `PROHIBITED_FIELD` (not `UNKNOWN_FIELD`),
  `MISSING_FIELD`, `INVALID_SUBJECT` (not `INVALID_EXE_NAME` / `INVALID_HOSTNAME`),
  `INVALID_TYPE`, `DEVICE_MISMATCH`, `CHILD_MISMATCH`, `UNKNOWN_POLICY`, `INVALID_TS`,
  `INVALID_DURATION`, `TS_IN_FUTURE`; past-retention events are `DISCARDED`
  `RETENTION_EXPIRED`; results are keyed by `event_id` (not by index); clock skew 5 minutes.
- Taken from research R-24 because the contract does not state them: the subject by event type
  and `duration_sec` = 0 for every type except `app_stop` (US5.5, US5.7). The application
  subject follows the FR-101 executable-name rules (R-24 drafted a wider pattern).
- Resolved during planning (2026-12-11; was a contract gap): the per-device rate limit is 30
  batches per 10 minutes, with a proxy limit of 60 requests per minute per address, burst 120;
  added to Contract Pack v1.4.1 (US5.10, FR-114).

### Clarifications — Session 2026-12-13 (US6)

Decided by the author in place of `/speckit-clarify`, checked against Contract Pack v1.4.1
(`openapi.yaml` commands and device routes, websocket-protocol §5.3, §5.4, §6.4, §6.5, §8, §11,
agent-sync-protocol §5, §6) and research R-22. Where the contract defines a value it wins.

- Q: Does UNLOCK lift a schedule or quota lock? → A: No. `UNLOCK` only removes the command lock
  (`LOCK_COMMAND`); a restricted schedule slot and an exhausted quota keep applying (time limits
  are absolute, decided 2026-12-10 for US4). The Dashboard shows that the device is still
  restricted through the agent's reported state on the device read (`SCHEDULE_LOCKED`,
  `QUOTA_LOCKED`) (US6.17, FR-116).
- Q: Is `GRANT_EXTRA_TIME` time usable inside a restricted schedule slot? → A: No. It only
  extends that device's daily quota for the child's current local day (US6.18, FR-117).
- Q: What happens to opposite commands issued while the device is offline? → A: The newer
  command supersedes the older one; the older one ends `SUPERSEDED` (the contract's status) and
  is never delivered. The contract's rule is wider than the author's draft and wins: a new
  `LOCK` or `UNLOCK` supersedes **every** earlier non-terminal `LOCK` or `UNLOCK` of the device
  (same or opposite kind; `PENDING`, `DELIVERED` or `ACKNOWLEDGED`). `GRANT_EXTRA_TIME` is never
  superseded and never supersedes (US6.15, FR-115).
- Contract names and values used instead of the draft's: `GRANT_EXTRA_TIME` with
  `grant_minutes` 15 (not `GRANT_15_MIN`); statuses `PENDING`, `DELIVERED`, `ACKNOWLEDGED`,
  `EXECUTED`, `FAILED`, `EXPIRED`, `SUPERSEDED`; failure codes `EXPIRED_ON_DEVICE`,
  `SUPERSEDED_ON_DEVICE`, `ENFORCEMENT_ERROR`, `NOT_APPLICABLE` (the result body allows no other
  field, so no free text); delivery over both paths: `command.deliver` on the WebSocket (at once
  after commit and again on every connection, in `seq` order) and the `commands` list of the REST
  heartbeat answer; acknowledgements and results over the WebSocket or the two REST routes;
  expiry `LOCK`/`UNLOCK` 10 minutes after creation, `GRANT_EXTRA_TIME` the next local midnight
  in the child's time zone; commands are not signed: each carries `command_id`, a per-device
  `seq`, `created_at` and `expires_at`, and the agent dedupes by `command_id`; the parent's
  `POST` takes an `Idempotency-Key`.
- Q: What does issuing to a REVOKED or REMOVED device return? → A: 409 `CONFLICT` (the route
  requires an ACTIVE device; FR-066 refuses an approval for an inactive device the same way);
  another household's device, or one of a deleted child, is 404 `NOT_FOUND`. `DEVICE_REVOKED`
  is the agent's error and is not used for parents (US6.2).
- Q: What happens to open commands when a device is revoked or removed? → A: They end `EXPIRED`
  in the same transaction as the revoke or removal and are never delivered: the contract has no
  `CANCELLED` status, and its terminal statuses for a command that will never run are `EXPIRED`
  and `SUPERSEDED`. The record states that origin (device revoke or removal), so it is
  distinguishable from a natural expiry (US6.3, FR-119).
- Q: Are commands limited? → A: Resolved by Contract Pack v1.5.0 (2026-12-13, additive, parent
  routes only; was a contract gap): `issueCommand` allows 10 commands per device per minute
  (429 `RATE_LIMITED` with `Retry-After`, nothing created) and now declares 503
  `CLIENT_ADDRESS_UNAVAILABLE` like the other audited parent routes. There is **no** daily cap on
  `GRANT_EXTRA_TIME`: the parent decides; the author's draft cap of 4 per day was dropped, and
  the "no daily cap" assumption stays (US6.5, US6.18, FR-118).
- Terminal commands are deleted 90 days after reaching a terminal state (FR-078), by a retention
  job built in this story for commands, as US5 did for events (US6.20).

### Clarifications — Session 2026-12-13 (US7)

Decided by the author in place of `/speckit-clarify`, checked against Contract Pack v1.5.0
(`openapi.yaml` `listPolicyHistory`, `childViewPolicyHistory`, `PolicyAuditRecord`,
`SecurityEvent`), the constitution (Principle XII) and the code. Where the contract defines a
value it wins, except the one approved change below (v1.6.0).

- Q: Does the child see the source address of a policy change? → A: Yes. Brief F4 (mandatory)
  says the audit log holds "who, when, from which IP, old and new value", and NT5 says the child
  has the right to view this log. The child sees the same records, in the same order, with the
  same content as the parent, including `source_ip`; `SYSTEM` records have no source address for
  either. This replaces the 2026-11-29 answer (redacted for the child) and the contract's
  "redacted — G-4" wording: Contract Pack v1.6.0 changes the child-view description only
  (US3.23, US7.4, FR-075, FR-123). The constitution does not require hiding the address; it
  requires that children can review the history (Principle XII).
- Q: What does the parent's history cover? → A: One child: the child policy and every override
  of that child's devices, including devices since revoked or removed. The contract's shape is
  used: `GET /children/{child_id}/policy-history` with an optional `device_id` filter (which must
  belong to that child), `limit` and `cursor`, answering `PolicyAuditPage` (US7.1, FR-122). The
  contract's record has no origin field, so the origin of a `SYSTEM` record is stored but not
  returned in v1.
- Q: How are security events kept? → A: In their own append-only store (already
  `security_events`), with no hash chain, because retention deletes them: a `SYSTEM` job with
  its origin deletes events older than 1 year. No read route in v1 (the administrator listing is
  deferred with User Story 12); never in the child view; never a password, token, cookie or the
  plaintext e-mail of an unknown account (US7.7 – US7.9, FR-124, FR-125).
- Q: May any job delete policy audit records? → A: No retention or purge job ever deletes a
  policy audit record (US7.10). Whether "delete all my child's data" (brief F3) removes that
  child's policy history and security events is decided in User Story 8.
- Q: What happens to the old scenario 7 (administrator reclassification)? → A: It stays deferred
  with User Story 12.
- Q: Is there a parent route for household audit records? → A: Not in the contract (only the
  deferred `/admin/audit-records`), so that group is out of scope for v1; FR-073a's read access
  stays unbuilt.

### Clarifications — Session 2026-12-14 (US8)

Decided by the author in place of `/speckit-clarify`, checked against Contract Pack v1.6.0
(`deleteChild`, `requestActivityDeletion`, `listActivityDeletions`, `getActivityDeletion`,
`deviceConfirmDeletion`, `DeletionRequest`, `DeletionInstruction`, the heartbeat, the WebSocket
`deletion.instruction` / `deletion.confirm`, agent-sync-protocol §6 and §8), the constitution
(Privacy and Data Retention), research R-26 and R-32, and the code. Where the contract defines a
value it wins, except the approved change below (v1.7.0).

- Q: What does an activity-data deletion delete? → A: The child's events in the requested range
  (all, or a time range as the contract allows) and the daily usage of every past local day that
  intersects it, at once. The usage of the local day that contains the range's end (today, for
  "all") is enforcement state, accepted only while that date is still today; when it ends, it is
  deleted and every later report for it is discarded (decided 2026-12-14). A child
  deletion deletes everything, today's usage included (US8.2, US8.10, FR-127).
- Q: What happens to the audit records of a deleted child? → A: They are kept as accountability
  evidence, and both chains stay unchanged and verifiable (FR-076a). They must hold no personal
  data of the child: verified in the code on 2026-12-14, household audit records hold child-profile
  fields only as `"[changed]"` and `CHILD_DELETED` holds identifiers only; policy audit content has
  no profile field. Security events are kept until their 1-year retention (US8.13, FR-131).
- Q: How is late data kept out? → A: By the contract's tombstones: one per deletion, for the
  child and the deleted range (an "all" request ends at the request time, so it works as a
  per-child watermark). Events with a timestamp in a deleted range are `DISCARDED`
  `DELETED_RANGE`; usage of past days in it is discarded. After a child deletion the devices are
  in deletion-only mode and every later upload for the child is refused (US8.7, US8.8, US8.11).
- Q: How does a backup restore not bring deleted data back? → A: An append-only deletion journal (pruned only of entries older than 30 days)
  outside the database file (identifiers, ranges and timestamps only) is re-applied idempotently
  at **every** start, before readiness; the service never reports ready until it is done (no
  connection is accepted, or readiness answers 503). Any restore path is
  covered, including the vps.md rollback that copies a backup file into place; that procedure
  changes with this story. The journal must cover the oldest restorable backup (journal retention
  at least the backup retention plus a margin), or the start refuses, with a clear error, a
  database older than the journal covers; the plan decides which. This replaces R-32's explicit
  restore command and marker file at plan time (US8.9, FR-129).
- Q: Where does the parent see the status of a deletion? → A: On the deletion request (the
  contract's `GET /activity-deletions/{deletion_id}`), not on the child, which is 404 once deleted.
  Both `requestActivityDeletion` and `deleteChild` answer `202` with the request (US8.6, US8.14).
- Q: What happens to a deleted child's devices? → A: Deletion-only mode (`DELETION_PENDING`):
  only token refresh, heartbeats and deletion instructions; revoked when the agent confirms, or 30
  days after the deletion by a `SYSTEM` job that records its origin (US8.11, FR-130).
- Q: Is an activity-data deletion request audited? → A: Yes, as a household audit entry
  `ACTIVITY_DELETION_REQUESTED` with the client IP, identifiers and the range only, and refused
  with 503 `CLIENT_ADDRESS_UNAVAILABLE` without a client IP. The contract did not declare that 503:
  **Contract Pack v1.7.0** adds it (parent routes only; the agent protocol is unchanged). The
  migration that creates the privacy tables also rebuilds the household audit action check, and
  is rehearsed on a copy of the VPS backup (US8.3, FR-126).
- Q: How does the parent follow a child deletion, whose list route is 404? → A: By the id in the
  `202`; the Dashboard keeps it. A household-level list of deletion requests is a later contract
  change, not in this story.
- Q: What do "twice", "superseded" and "no confirmation needed" mean? → A: The contract's
  values: the same `Idempotency-Key` returns the same request, and a request without it is a new
  one; a child deletion covers earlier activity deletions, whose instructions stay deliverable and
  confirmable or become `UNCONFIRMABLE` if the device is revoked first; a revoked or removed device
  gets `UNCONFIRMABLE` (US8.4, US8.6, US8.12, FR-128).
- Q: Rule reasons are free text kept in the policy history. Is that a risk? → A: Accepted. The
  policy history keeps rule reasons for the account's life (FR-076a); PRIVACY.md says so, and the
  Dashboard advises parents not to enter personal information in reasons.
- Q: Is the 90-day retention of daily usage in this story? → A: Yes. PRIVACY.md already promises
  it, and no job does it yet (FR-078, US8.1).
- Wording fixes in Contract Pack v1.7.0 (no message shape change): the heartbeat example in
  agent-sync-protocol §6 shows the required `deletion_request_id` and `scope`, and `/health/ready`
  says readiness waits for the journal to be re-applied.

### Clarifications — Session 2026-12-17 (US10)

Decided by the author in place of `/speckit-clarify`, checked against Contract Pack v1.7.0
(`childViewCreateRequest`, `childViewListRequests`, `listChildRequests`, `getChildRequest`,
`approveChildRequest`, `rejectChildRequest`, `ChildRequestCreate`, `ChildRequest`,
`DecisionRequest`, `Command.origin` / `child_request_id`, websocket-protocol and
agent-sync-protocol), research P-2, TA-08, R-26 and R-31, data-model §3.8, PRIVACY.md and the code.
Where the contract defines a value it wins, except the approved changes below (v1.8.0).

- Q: What does approving a blocked-website report do? → A: It records the decision only; no
  policy changes automatically. The parent may add an allow rule through the normal, versioned
  and audited policy change (US10.6, FR-066).
- Q: What does the child send? → A: Only the type and, for a blocked-website report, a host name;
  the device is the child view's own. No free text: the contract has no message field and refuses
  any other field (US10.1 – US10.3, FR-134).
- Q: Is the reported website stored as typed? → A: No. The server normalises the host to its
  registrable domain (eTLD+1, as the classification lookup does) and stores and returns only
  that; a host refused for other domain inputs, or with no registrable domain, is 422. The
  contract allowed any host name: **Contract Pack v1.8.0** says so (US10.2, FR-134).
- Q: How much extra time does an approval give? → A: 15 minutes, to the device the request came
  from, through the US6 `GRANT_EXTRA_TIME` command (origin `CHILD_REQUEST`, with the request's
  id), issued in the same transaction as the approval (US10.5, FR-066).
- Q: How is request spam bounded? → A: By the contract's cap: at most 3 pending requests per type
  per device (TA-08), `409 TOO_MANY_PENDING_REQUESTS`, plus the `Idempotency-Key`. There is no
  rate limit and no 429 (decided 2026-12-17; v1.8.0 only clarifies the wording "per device")
  (US10.3, FR-133).
- Q: Are decisions audited? → A: Yes, as household audit records with the client IP; without
  one the decision is refused with `503 CLIENT_ADDRESS_UNAVAILABLE` and nothing changes. The
  contract did not declare that 503 on approve and reject: **Contract Pack v1.8.0** adds it
  (US10.4, FR-135).
- Q: May the parent add a note? → A: Yes, optional; the child sees it as `decision_note`. It
  follows the character rules of policy rule reasons (1 – 200 characters, Basic Multilingual Plane
  only), otherwise 422; **Contract Pack v1.8.0** declares that 422 and the rules. PRIVACY.md lists
  it (viewers: the parent and the child; kept with the request) (US10.4, FR-135).
- Q: Who expires a request? → A: A `SYSTEM` job that records its origin, after 30 days pending
  (P-2); expiry and approval use the same transition, so only one wins (US10.12, FR-064a, FR-136).
- Q: What happens to requests when data is deleted? → A: A child deletion deletes all of the
  child's requests (FR-079a). An activity-data deletion keeps them: they are not activity data
  (R-26). Resolved and expired requests are deleted 90 days later (FR-078) (US10.13, FR-137).
- Q: Who sees requests? → A: The parent sees each child's pending requests and their history (F3);
  the child sees their own (NT5); another household gets 404 and an administrator 403 (US10.9 –
  US10.11).
- Q: Does the agent learn of a decision? → A: Only through the grant command. No WebSocket or
  heartbeat message carries a decision; the agent protocol is unchanged.
- Q: Is the child view still read-only? → A: No longer strictly: submitting a request is its only
  write; every other write stays 401 (FR-011).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Parent accounts, authentication, child profiles, and household isolation (Priority: P1)

An administrator provisions a parent account. The parent signs in with a one-time temporary
password, must replace it, then creates, views, and updates profiles for each of their children.
Sessions end automatically after 30 minutes of inactivity or at most 12 hours after sign-in,
or immediately on logout. No parent can ever see or change another household's data, and every
change is recorded in the audit log.

**Why this priority**: Every other capability (policies, devices, reports) depends on
authenticated parents owning children. Household isolation is the most fundamental safety
property of the system, and parent authentication is the basis for recording parental consent
(Decree 13/2023) at device enrollment.

**Independent Test**: An admin provisions two parents (A and B). Each changes the temporary
password and creates children. Verify that each parent can manage only their own children; that
lockout, rate limiting, expiry, logout, and CSRF behave as specified; that the audit log records
every change; and that the raw database file contains no readable email or display name.

**Acceptance Scenarios**:

*Provisioning and first sign-in*

1. **Given** an authenticated admin, **When** the admin provisions a parent with a new email,
   **Then** the account is created and a temporary password is shown once, valid for 72 hours.
2. **Given** an existing parent email, **When** an admin provisions it again, **Then** the request
   is rejected and no second account is created.
3. **Given** a parent signed in with a temporary password, **When** they attempt any action other
   than changing their own password, **Then** the action is refused until the password is changed.
4. **Given** a temporary password older than 72 hours, **When** it is used to sign in, **Then**
   authentication is rejected and an admin must issue a new one.

*Passwords and sign-in*

5. **Given** a new password shorter than 10 or longer than 128 characters, or equal to the
   account email, **When** it is submitted, **Then** it is rejected.
6. **Given** any stored password, **When** the database is inspected, **Then** only an Argon2id
   (or scrypt) hash is present.
7. **Given** a parent with valid credentials, **When** the parent signs in, **Then** a
   server-side session is created with a cookie marked HttpOnly, Secure, and SameSite=Lax, and
   it expires after 30 minutes without a request, and no later than 12 hours after sign-in
   regardless of activity.
8. **Given** an unknown email or a wrong password, **When** sign-in is attempted, **Then** both
   cases return the same response in comparable time, revealing nothing about which accounts exist.

*Lockout and rate limiting*

9. **Given** five consecutive failed sign-ins on one account, **When** any further attempt
   (even with the correct password) occurs within 15 minutes, **Then** it is rejected; when the
   lock expires, or on any successful sign-in, the counter resets to zero, so five new
   consecutive failures are needed to lock the account again.
10. **Given** a locked account, **When** sign-in is attempted, **Then** the response does not
    allow an observer to tell a locked existing account from a non-existent one.
11. **Given** 20 sign-in attempts (successful or not) from one IP address within 15 minutes,
    across any accounts, **When** another attempt arrives from that address, **Then** it is
    refused until the window passes.

*Session termination and CSRF*

12. **Given** a parent who has logged out or whose session has expired, **When** that session is
    used, **Then** access is denied because the session was revoked on the server.
13. **Given** a parent with several active sessions, **When** the parent changes their password,
    **Then** every other session is revoked.
14. **Given** an authenticated session, **When** any state-changing request (including logout
    and password change) arrives with a missing or wrong anti-forgery token, **Then** it is
    rejected and nothing changes.

*Child profiles*

15. **Given** an authenticated parent, **When** the parent creates a child profile with a display
    name, an age band, and an IANA time zone, **Then** the profile belongs to that parent and
    appears in that parent's paginated list of children.
16. **Given** a child profile submission with any other personal field (e.g. birth date, school,
    photo), or an unknown age band or time zone, **When** it is submitted, **Then** it is
    rejected and nothing is stored (NT2).
17. **Given** a create request retried with the same idempotency key, **When** it is replayed,
    **Then** no duplicate child is created; reusing the key with a different body is rejected.
18. **Given** a parent updating a child profile based on an outdated version, **When** the update
    is submitted, **Then** it is rejected as a conflict and the stored profile is unchanged.

*Isolation and roles*

19. **Given** a child profile belonging to Parent A, **When** Parent B tries to view, update, or
    find it in a list, **Then** the response is identical to the one for a non-existent child,
    and Parent A's data never appears in Parent B's results.
20. **Given** an admin, **When** the admin requests any child profile or list of children,
    **Then** access is refused; admin listings of parents show account metadata only.

*Audit and data protection*

21. **Given** any change to an account or child profile (provisioning, password change, create,
    update), **When** it completes, **Then** an audit entry records who made it, when, from
    which IP address, and the old and new values (FR-073a). Personal fields (email, display
    name) and child-profile fields (display name, age band, time zone) appear only as "changed",
    and no password, token, or other secret is recorded.
22. **Given** the raw database file, **When** it is inspected, **Then** no email address or
    display name is readable; these fields are encrypted with AES-GCM using a key that is not
    stored in the code or the database.

**Out of scope for US1** (covered by later stories):
- Deleting a child and all of their data on the server and in the agent cache (F3; User Story 8,
  FR-079a).
- Child-view access to reports and the audit log (NT5).
- Device enrollment and the 1 parent : n children : m devices link (F4).
- TOTP two-factor sign-in (optional bonus in F5).
---

### User Story 2 - Secure device enrollment and device identity (Priority: P1)

A parent confirms consent and requests a pairing code for one of their children. Within 10 minutes
the code is entered on the child's Windows computer, the agent enrolls with the code and its device
fingerprint, and the device becomes associated with that child. The agent then authenticates with
short-lived access credentials that it renews with a rotating refresh credential. The parent can
view, rename, revoke and remove the child's devices; revocation takes effect immediately.

**Why this priority**: Without trusted device enrollment no policy can be delivered and no data can
be accepted. Enrollment is the trust root for all agent communication, and the point at which
parental consent is recorded (Decree 13/2023).

**Independent Test**: As a parent, confirm consent and generate a pairing code; enroll a simulated
agent; confirm the device identity, consent record and credentials; then confirm that expired,
reused, guessed, revoked, removed, stolen-refresh and wrong-fingerprint cases are rejected, and that
every change is audited.

**Acceptance Scenarios**:

*Pairing codes*

1. **Given** an authenticated parent and one of their children, **When** the parent requests a
   pairing code without acknowledging the consent text, **Then** no code is issued.
2. **Given** an authenticated parent who acknowledges the current consent text version, **When** the
   parent requests a pairing code for their child, **Then** an 8-character code (shown as
   XXXX-XXXX) valid for 10 minutes is returned once; the server stores only a hash of it, and it
   cannot be retrieved again.
3. **Given** a child that belongs to another household, **When** a parent requests a pairing code
   for it, **Then** the response is identical to the one for a non-existent child (404).
4. **Given** a child with an unexpired, unused pairing code, **When** the parent requests a new code,
   **Then** the earlier code stays valid; a parent may hold at most 3 unused, unexpired codes
   across all their children, so a 4th request is refused with 409 ENROLLMENT_CODE_LIMIT_REACHED
   and no code is issued.

*Enrollment*

5. **Given** a valid, unexpired, unused pairing code, **When** an agent enrolls with it, its device
   fingerprint, device name, agent version and OS version, **Then** a device identity is registered
   for that child with status ACTIVE, the consent time (when the code was requested) and text
   version are copied to the device, the enrollment time is recorded separately, the code becomes
   used, and the agent receives a device id, an access credential (valid 15
   minutes), a refresh credential, the policy-signing public key and a 60-second heartbeat interval.
6. **Given** a pairing code that is unknown, older than 10 minutes, or already used, **When**
   enrollment is attempted, **Then** all three cases return the same 400 PAIRING_CODE_INVALID, so
   the response reveals nothing about which codes exist.
7. **Given** a code entered in a different letter case or with or without the dash, **When**
   enrollment is attempted, **Then** it is accepted as the same code.
8. **Given** more than 10 enrollment attempts from one network address within 10 minutes, **When**
   another attempt arrives from that address, **Then** it is refused with 429 RATE_LIMITED and a
   Retry-After until the window passes.
9. **Given** an ACTIVE device already enrolled with a fingerprint, **When** an agent enrolls again
   with the same fingerprint and a new code, **Then** enrollment is refused with 409
   DEVICE_ALREADY_ENROLLED, whose message tells the parent to remove the old device first;
   enrollment is one transaction, so the new code stays unused.

*Device credentials*

10. **Given** an access credential issued more than 15 minutes ago, **When** the agent uses it,
    **Then** access is denied, and the agent obtains a new pair by presenting its refresh credential,
    device id and fingerprint.
11. **Given** a refresh credential presented with a fingerprint that differs from the enrolled one,
    **When** the agent refreshes, **Then** the refresh is rejected with 401 REFRESH_INVALID and a
    security event, no credential is issued, and the device's current refresh credential stays
    valid.
12. **Given** a refresh credential that has already been rotated, **When** it is presented again
    outside the retry grace (scenario 13), **Then** the refresh is rejected with 401 REFRESH_REUSED,
    every credential of that device is revoked, and the device becomes REVOKED, so the computer
    must be enrolled again.
13. **Given** a refresh whose response was lost, **When** the agent retries with the previous refresh
    credential and the same Idempotency-Key within 60 seconds, while the issued successor is unused,
    **Then** the unused successor is revoked and a fresh pair is issued (no lockout from a network
    error).
14. **Given** more than 30 refresh requests from one device within 10 minutes, **When** another
    arrives, **Then** it is refused with 429 RATE_LIMITED and a Retry-After.
24. **Given** a refresh credential issued more than 90 days ago, **When** the agent refreshes,
    **Then** it is rejected with 401 REFRESH_INVALID. Each successful refresh issues a new refresh
    credential valid for another 90 days, with no overall limit.

*Device management*

15. **Given** a child with several enrolled devices, **When** the parent lists the child's devices,
    **Then** every device of that child is listed with its status, name, agent and OS versions,
    enrollment time and consent record, and no device of another child or household appears.
16. **Given** a device of another household, **When** a parent views, renames, revokes or removes
    it, **Then** the response is identical to the one for a non-existent device (404).
17. **Given** a parent renaming a device based on an outdated version, **When** the rename is
    submitted, **Then** it is rejected as a conflict (409) and the name is unchanged.
18. **Given** an ACTIVE device, **When** the parent revokes it, **Then** its status becomes REVOKED
    and, immediately and even if its access credential has not expired, every request from that
    device (including refresh) is refused with 403 DEVICE_REVOKED and any open WebSocket is closed
    with code 4403. Revoking a device that is not ACTIVE is refused with 409 and changes nothing;
    revocation is final.
    *Completed by US3*: the WebSocket close with code 4403 needs the real-time channel, which US3
    builds; it is verified by US3.15 (tasks T119, T122).
19. **Given** an ACTIVE or REVOKED device, **When** the parent removes it, **Then** its credentials
    are revoked as in scenario 18, its status becomes REMOVED, consent for it is withdrawn, and it
    is hidden from the default device list, which shows ACTIVE and REVOKED devices (REMOVED ones
    only with a status filter). Removing a REMOVED device returns 404.
20. **Given** a REVOKED or REMOVED device, **When** the same computer is enrolled again with a new
    pairing code, **Then** a new device identity is created with its own consent record; the old
    identity keeps its status and is never reactivated.
25. **Given** an ACTIVE device whose agent can no longer refresh (its refresh credential expired,
    or its enrollment response was lost), **When** the parent removes it and the same computer is
    enrolled with a new code, **Then** enrollment succeeds with a new device identity.
26. **Given** a parent acknowledging a consent text version other than the configured current one,
    **When** they request a pairing code, **Then** it is refused with 422 VALIDATION_FAILED and no
    code is issued.
27. **Given** a device that was offline when it was revoked or removed, **When** it returns days
    later with its old access or refresh credential, **Then** it receives 403 DEVICE_REVOKED (not
    401) for as long as that credential would have been valid.

*Audit and data protection*

21. **Given** any of: a pairing code issued, a device enrolled, renamed, revoked (by the parent, or
    automatically after refresh reuse) or removed, **When** it completes, **Then** a household
    audit record stores the actor (parent, device or system), time, encrypted source IP and the
    changed fields: status changes with old and new values, device names only as "changed", and
    never the pairing code, fingerprint or any credential. The revocation after refresh reuse is
    recorded with the device as actor, its source IP when one is resolvable (otherwise none), and
    origin `refresh-reuse` (*amended 2026-12-07, constitution 1.1.0*).
22. **Given** the raw database file, **When** it is inspected, **Then** pairing codes, refresh and
    access credentials and device fingerprints appear only as hashes.
23. **Given** a parent change in this story (code request, rename, revoke, remove) or an
    enrollment, with no resolvable client IP, **When** it is submitted, **Then** it is refused with 503 CLIENT_ADDRESS_UNAVAILABLE
    and nothing changes (R-14).

**Out of scope for US2** (covered by later stories or the agent project):
- Agent side: certificate pinning, the Windows service, the tray icon and start-up notice (NT1).
- Device connectivity (online / stale, last heartbeat) beyond what enrollment returns.
- Policy delivery and the signed policy document (the signing public key is only handed over here).
  *Completed by US3* (US3.10 – US3.14).
- Devices of a deleted child (DELETION_PENDING) — US8.
- Disabled parent accounts refusing pairing codes — US12 (deferred, out of v1 scope).
- Revoking unused pairing codes when a child is deleted (US8) or an account is disabled (US12,
  deferred).

---

### User Story 3 - Screen-time policy authoring and distribution (Priority: P1)

A parent defines, per child, when and how long the child may use the PC (weekly
schedule + daily quotas), optionally overrides it for one specific device, and
the server delivers a signed, versioned policy to every ACTIVE device of that
child: within 60 s over WebSocket; by the first heartbeat after publication plus
the fetch otherwise. Devices report time used so the parent sees remaining
quota. Every change is audited with old and new values.

**Why this priority**: F1/F2 are the core purpose of the system. Without a
policy, an enrolled device (US2) has nothing to enforce.

**Independent Test**: Using only the API and the agent simulator (tests/agent_sim):
create a child, enroll a simulated device, publish a policy change, and verify the
device receives the new signed policy within 60 s over WebSocket, or by the first
heartbeat after publication plus the fetch otherwise, the
signature verifies with the key pinned at enrollment, usage reported by heartbeat
appears in the dashboard view, and the audit log holds old/new values.

#### Acceptance Scenarios

**A. Default policy and backfill**
1. **Given** a parent creates a child (any age band), **When** the child is created,
   **Then** a default policy version 1 is created in the same transaction, using
   the 6–11 profile for all age bands (T106), and the creation is audited.
2. **Given** children that existed before this story (no policy row), **When**
   the policies migration runs, **Then** each such child gets a default policy
   version 1, audited per the existing audit design (data-model.md) with the
   system as actor and no IP, and the migration is idempotent.

**B. Authoring and validation**
3. **Given** a parent owns the child, **When** they submit a policy with a weekly
   schedule as a 336-character string of `0`/`1` (48 half-hour slots × 7 days,
   Monday first, interpreted in the child's time zone) and weekday/weekend quotas
   in minutes, **Then** the policy is stored as a new version, signed, and returned
   with its `version` and `effective_revision`. The signed document also carries
   the warning thresholds (10, 5 and 1 minutes) and the 60-second grace period
   already defined in the contract (`warning_thresholds_min`, `grace_period_sec`).
   Publishing content identical to the current version is an ordinary publish: it
   creates a new version and returns 201.
4. **Given** invalid input (quota outside 0–1440, schedule not exactly 336 chars
   of `0`/`1`, more than 500 application rules or 1000 domain rules, unknown
   fields), **When** submitted, **Then** the server returns 422 with one
   `details[]` entry per invalid field (`field`, `issue`) and stores nothing.
5. **Given** two editors load version N, **When** the second one publishes after
   the first, **Then** the second gets 409 `VERSION_CONFLICT` with
   `details[0].context.current_version`, and nothing is overwritten.
6. **Given** a parent of another household, or a child view token, **When** it
   tries to write the policy, **Then** it is refused (404 for foreign resources;
   401 for a child view token, because the publish routes accept only a parent
   session), and nothing is audited as a change.
7. **Given** a policy blocks a resource on the always-allowed exemption list
   (NT6, e.g. school portal, child helpline 111), **When** published, **Then**
   the server returns 422 `EXEMPTION_CONFLICT`; **Given** a wildcard rule that
   would cover an exempt resource, **Then** the policy is accepted with warning
   `EXEMPTION_PRESERVED` and the exempt resource stays reachable.

**C. Per-device override**
8. **Given** a child has two devices, **When** the parent sets an override for
   device A, **Then** device A receives the override and device B keeps the child
   policy; **When** the override is removed, **Then** device A falls back to the
   child policy with a strictly higher `effective_revision`.
9. **Given** any change (child policy, override set, override removed),
   **When** published, **Then** `effective_revision` per device only increases;
   the agent simulator rejects a document with a lower or equal revision.

**D. Signed delivery**
10. **Given** an ACTIVE device with a valid access token, **When** it fetches its
    effective policy, **Then** the response is the canonical policy document with
    an Ed25519 signature verifiable with the public key pinned at enrollment
    (Contract Pack v1), plus an `ETag`; a repeat request with `If-None-Match`
    returns 304 when unchanged.
11. **Given** the stored or delivered document is altered by one byte, **When**
    the agent simulator verifies it, **Then** verification fails and the
    simulator keeps its last valid policy.
12. **Given** a REVOKED device, **When** it fetches a policy, **Then** 403
    `DEVICE_REVOKED`; a device of another child or household cannot fetch
    this child's policy.

**E. Propagation within 60 s**
13. **Given** a device holds an open WebSocket, **When** a policy is committed,
    **Then** the server sends `policy.updated` (containing only the new
    `effective_revision`, not the policy) after the commit, and the device
    fetches the new version.
14. **Given** a device has no WebSocket, **When** it sends its next heartbeat
    (every 60 s), **Then** the heartbeat response tells it a newer revision
    exists, and the device holds the new version by the first heartbeat after
    publication plus the fetch. A device with a WebSocket holds it within
    seconds (US3.13, at most 60 s).
15. **Given** a device with an open WebSocket is revoked or removed, **When**
    the revocation commits, **Then** the server closes the socket with close
    code 4403 immediately and refuses reconnection (completes US2.18, T119/T122).
16. **Given** a WebSocket handshake without a valid device access token, or
    with an expired one, **Then** it is rejected; tokens are never in the URL
    query string.

**F. Usage reporting**
17. **Given** an ACTIVE device sends a heartbeat with `usage` (seconds used today,
    in the child's time zone), **When** accepted, **Then** the server stores it
    per device per day, and the dashboard shows each device's `used_today_sec`
    and remaining quota (quotas are per device: decision 2026-11-28, FR-027), plus
    a sum across the child's devices labelled as a sum.
18. **Given** a device was offline, **When** it sends `usage_backfill` for past
    days, **Then** the server accepts at most 7 entries, for local dates from
    today − 7 to today + 1 in the child's time zone (+1 for time-zone skew), and is
    idempotent per (device, day).
19. **Given** implausible usage (more than 86400 s per day, or a negative value),
    **Then** the server rejects the heartbeat with 422 and stores nothing from it;
    **given** an entry dated before today − 7 or after today + 1 in the child's
    time zone, **then** that entry is silently dropped and the rest of the
    heartbeat is accepted (agent-sync-protocol §6).

**G. Offline behavior**
20. **Given** a device that cannot reach the server, for any length of time,
    **When** it enforces policy, **Then** it keeps enforcing the last valid
    signed policy, with exemptions always reachable; losing the network never
    relaxes enforcement, and the document carries no offline mode
    (agent-sync-protocol §5 rule 5, §9).

**H. Audit (F4)**
21. **Given** any policy or override publish, **Then** the audit records actor,
    time, client IP, child, device (for overrides), old and new values (diff or
    full snapshot), audited per the existing audit design (data-model.md).
22. **Given** the client IP cannot be determined on a policy write, **Then**
    503 `CLIENT_ADDRESS_UNAVAILABLE` and nothing is stored (R-14).
23. **Given** a child view token, **When** it reads the current policy or the
    policy history, **Then** both are returned for that child only; the history
    shows the same records and content as the parent's, including the source IP
    (NT5 and brief F4; changed on 2026-12-13 by User Story 7, Contract Pack
    v1.6.0; FR-011, FR-075, FR-123 and the contract routes `/child-view/policy`
    and `/child-view/policy-history`).

#### Edge Cases
- Time zone change on the child: the schedule re-anchors to the new zone; the
  revision increases.
- DST or day boundary: usage day is computed in the child's time zone.
- Concurrent publish and revoke: revoke wins; no `policy.updated` is sent to a
  revoked device.
- Server restart: devices reconnect the WebSocket with backoff; meanwhile a device
  holds a new policy by the first heartbeat after publication plus the fetch.

#### Scope Notes
- Filter scope (clarified 2026-12-07): US3 accepts, validates, stores and signs
  the whole policy content including `applications`, `domains`, `categories` and
  `safesearch_enabled` (rule formats per the contract schema, rule limits, all six
  categories, exemption conflicts). The classification dataset and category
  lookups, the US4 acceptance scenarios, and the meaning of filtering for
  enforcement belong to US4. Until US4 seeds the dataset, category domain lists in
  the signed document may be empty.
- Category budgets (clarified 2026-12-07): the F1 "SHOULD" (e.g. games
  45 min/day) is out of scope for v1. It stays an Optional Enhancement, built
  only after all mandatory requirements, and is not in the contract.
- Audit storage (decided in `/speckit-plan`, 2026-12-07; research R-40): all
  policy history, including the US3.2 backfill, is recorded in
  `policy_audit_records`. The backfill records are `SYSTEM` with no source IP and
  origin `migration:0005_policies` plus the run timestamp (constitution 1.1.0);
  parent publishes and override changes record the parent and the request IP.

#### Out of Scope
- Emergency commands (lock now, unlock, +15 min): the commands story, although
  the WebSocket channel is built here.
- Agent-side counting, clock-tamper detection, on-screen warnings.
- Reports and charts.
- Nginx WebSocket config is a deployment task (Upgrade/Connection headers,
  long proxy_read_timeout), not a functional requirement.

---
### User Story 4 - Application and website rules with classifications (Priority: P2)

A parent filters what the child can run and visit: application rules (by
executable name or SHA-256 hash), website rules (by domain, optionally with
subdomains) and category rules backed by a shipped classification dataset,
plus SafeSearch. Story 3 already stores, validates the shape of, signs and
delivers these fields; Story 4 gives them their meaning: strict validation,
precedence, the classification dataset, category expansion in the signed
document, dataset updates reaching every device, and the exemption list
shown to parents and children.

**Why this priority**: Content filtering is the second pillar of protection,
built on the signed policy and distribution of Story 3.

**Independent Test**: With the API and the agent simulator only: publish
application, domain and category rules; fetch the signed document and check
that categories are expanded from the dataset, inputs are validated (the
server never rewrites values), the
precedence order is explicit, exemptions are listed and never blocked, and a
dataset update raises every active device's revision and reaches it.

#### Acceptance Scenarios

**A. Regression (completed by Story 3; verify only, no new implementation)**
1. **Given** a valid executable-name or SHA-256 rule with a reason, **When**
   published, **Then** it is in the signed document with its reason (US3.3).
2. **Given** a malformed SHA-256 or an empty executable name, **Then** 422
   VALIDATION_FAILED with details[].field and details[].issue (US3.4).
3. **Given** a domain rule with include_subdomains, **Then** it is in the signed
   document with that flag and its reason (US3.3).
4. **Given** a new child, or one backfilled by migration 0005, **Then** the
   default profile applies: AGE_INAPPROPRIATE blocked, SafeSearch on (FR-034,
   US3.1/US3.2).
5. **Given** a rule that blocks an exempt resource exactly, **Then** 422
   EXEMPTION_CONFLICT; a wider rule covering one is accepted with warning
   EXEMPTION_PRESERVED (US3.7).

**B. Input validation (clients send normalised values; the server never
rewrites them, and the Dashboard normalises before sending)**
6. **Given** an executable name, **Then** it is accepted only as a bare file
   name, lower-case, ending in `.exe` (no path separator); an upper-case name,
   a path or an empty name gets 422 VALIDATION_FAILED with issue
   INVALID_EXE_NAME.
7. **Given** a SHA-256 value, **Then** exactly 64 lower-case hex characters are
   accepted; anything else (upper-case included) gets 422 with issue
   INVALID_SHA256.
8. **Given** a domain, **Then** it is accepted only lower-case, without a
   trailing dot, an internationalised name in punycode, at most 253 characters
   with each label at most 63; an upper-case or Unicode name, a trailing dot, a
   URL with a scheme, path or port, an IP literal, or an empty label gets 422
   with issue INVALID_HOSTNAME.
9. **Given** two rules for the same executable name, hash or domain, **Then**
   422 with issue DUPLICATE (FR-026); the same domain both allowed and blocked
   is a duplicate too (Contract Pack v1.3.3).

**C. Classification dataset**
10. **Given** the dataset shipped with the release, **Then** it has at least
    200 distinct domains in total, at least 20 in each of the five classified
    categories (UNCLASSIFIED holds none; 2026-12-10),
    includes domains popular in Vietnam, every entry is validated by the rules
    of scenario 8 (the server never rewrites values), and no exempt resource
    appears in any category.
11. **Given** the dataset file, **Then** its source and licence are recorded
    next to it in the repository, and it is loaded by an idempotent migration
    that records the dataset version.

**D. Category expansion in the signed document**
12. **Given** a policy that blocks a category, **When** its document is
    compiled, **Then** the document carries that category's domains from the
    dataset version in force (each dataset domain covers its subdomains), so the
    agent needs no separate download.
13. **Given** a policy blocking every category, **Then** the compiled document
    stays under a stated size limit and compiles once per revision (cached).

**E. Dataset updates reach every device**
14. **Given** a new release changes the dataset, **When** its migration runs
    (the app is stopped), **Then** the dataset version increases, the effective
    revision of every ACTIVE device that has received a policy document
    increases by exactly one, and REVOKED or REMOVED devices are unchanged.
    Devices learn of it through `sync_required` on their first heartbeat after
    the restart and then fetch (within one heartbeat interval, 60 s ± 5 s, of
    its first successful contact after the restart, plus the fetch), not through
    policy.updated. The change is recorded as a system change (constitution
    1.1.0), one DATASET_CHANGED record per affected child policy, not as a
    parent change; its origin is stored internally and not returned by the
    API.

**F. Precedence**
15. **Given** rules that disagree, **Then** the outcome follows the contract's
    precedence order: EXEMPTION > LOCK_COMMAND > SCHEDULE_OR_QUOTA > ALLOW_RULE >
    BLOCK_RULE > CATEGORY_BLOCK > DEFAULT_ALLOW (time limits are absolute,
    2026-12-10). The contract documents it with examples, and the signed
    document carries it so the agent applies it without guessing. Examples to
    test: category GAMING blocked and vn.example-game.com allowed → allowed;
    example.com allowed with include_subdomains and ads.example.com blocked →
    allowed (the allow rule wins); a host with an allow rule during bedtime (a
    restricted schedule slot) → blocked; the same host under a LOCK command →
    blocked; an exempted resource during bedtime → allowed.

**G. Application rule mode**
16. **Given** application rules, **Then** ALLOW and BLOCK rules apply side by
    side (AppRule.action); there is no allowlist-only mode, and an application
    no rule names is allowed unless a schedule or quota restricts it.

**H. Exemptions visible**
17. **Given** a parent or child view of a policy, **Then** PolicyView.exemptions
    lists the always-allowed resources with their label and purpose (T138
    removes it from the response-model known-exception list), and the child view
    shows the same list.

#### Edge Cases
- A parent allow rule for a domain that a later dataset version adds to a
  blocked category: the allow rule still wins while use is permitted
  (scenario 15); a lock, bedtime or an exhausted quota still blocks it.
- Dataset update while a device is offline: it catches up on reconnect through
  the usual revision check.

#### Out of Scope
- Enforcement on the PC (DNS or hosts filtering, SafeSearch enforcement,
  process blocking): agent team.
- Child requests to unblock a site or application: child-requests story.
- Reports of blocked attempts: reports story.
- Administrator dataset editing (FR-084, FR-073) is deferred with User Story 12
  (out of v1); the dataset changes only by release + migration.
- Per-category time budgets: out of v1 (US3 clarification).
---

### User Story 5 - Privacy-safe activity event synchronization (Priority: P2)

An enrolled agent uploads batches of permitted activity events, possibly late,
out of order, or more than once after network interruptions. The backend
records each valid event exactly once, rejects anything outside the seven
permitted fields or the permitted subject format without storing or logging
any of its content, and keeps events separate from screen-time accounting.

**Why this priority**: Reports and child transparency depend on accurate,
deduplicated, privacy-safe events. The privacy guardrails are constitutionally
non-negotiable.

**Done vs new** (rule: never re-implement what an earlier story delivered)

| Already delivered | By |
|---|---|
| Device authentication; REVOKED -> 403 DEVICE_REVOKED, expired -> 401 | US2, US3 |
| One device belongs to exactly one child | US2 |
| Executable-name and hostname rules (FR-101, FR-102); offline public suffix list | US4 |
| Field-level encryption (AES-GCM) | US1 |
| Screen-time used/remaining from heartbeat usage (single source) | US3 |
| `JobRunner` with leases; the rule that SYSTEM changes record their origin (constitution 1.1.0) | US1, US3 |

New: the event upload route (`POST /device/event-batches`, Contract Pack
v1.4.1, agent-sync-protocol §7), per-event validation and outcomes,
deduplication by `event_id`, encrypted storage and retention of events (the
`retention_activity` job is built here for events; Story 8 adds usage and
tombstones), and
the no-content guarantees for rejected events.

**Independent Test**: From the agent simulator, submit valid, duplicate,
delayed, out-of-order, oversized, cross-child and surveillance-laden batches;
inspect what was stored, what the response said, and what the logs contain.

#### Acceptance Scenarios

Values are the contract's (`openapi.yaml` `EventBatch`, `EventBatchResult`,
`ActivityEvent`; agent-sync-protocol §7 and §10) wherever it defines one. Each
event arrives as `{event_id, event}`; the response lists, per `event_id`, an
`outcome` (`ACCEPTED`, `DUPLICATE`, `DISCARDED`, `REJECTED`) and, for
`DISCARDED` and `REJECTED`, a `reason`, with a `summary` of the four counts.

**A. Accepting events**
1. **Given** a valid batch from an ACTIVE device, **When** submitted, **Then**
   every valid event is stored (`ACCEPTED`) and the response is sent only
   after the commit (an acknowledged event survives a server restart).
2. **Given** a batch already processed, **When** submitted again, **Then** no
   duplicate is stored: every event stored before is reported `DUPLICATE` (the
   contract's outcome; it is not the original `ACCEPTED` again), and
   screen-time usage and remaining quota are unchanged. Deduplication is per
   event by the agent's `event_id` (UUIDv4, unique per device); there is no
   batch-level key, and `batch_id` is only echoed. A second event with an
   `event_id` already stored for that device is `DUPLICATE` whatever its
   content. Two genuine identical events (same second, same subject) carry
   different `event_id`s and are both stored.
3. **Given** events delayed by an outage and out of order, **When** submitted,
   **Then** they are stored with their original `ts`, as long as `ts` is not
   more than 5 minutes in the future (otherwise `REJECTED` `TS_IN_FUTURE`) and
   not older than the 90-day retention window (otherwise `DISCARDED`
   `RETENTION_EXPIRED`, counted in `summary.discarded`; the agent never
   resends it).

**B. Rejecting events (per event, nothing stored or logged)**
4. **Given** an event with any field other than `ts`, `device_id`,
   `child_id`, `type`, `subject`, `duration_sec`, `policy_id` (for example a
   URL path, window title, text), **Then** that event is `REJECTED`
   `PROHIBITED_FIELD` (`MISSING_FIELD` when one of the seven is absent); none
   of its keys or values appear in storage, logs or the response.
5. **Given** an event whose `type` is not one of the contract's nine types
   (`INVALID_TYPE`), or whose `subject` does not fit its type (`INVALID_SUBJECT`),
   **Then** that event is `REJECTED`; the server never rewrites a subject.
   The subject by type: an executable name under the FR-101 rules for
   `app_start`, `app_stop`, `blocked_app`; a registrable domain under the
   FR-102 rules and equal to its own registrable domain (no scheme, path,
   query, port, subdomain or IP literal) for `domain_query`,
   `blocked_domain`; an executable name or empty for `locked`,
   `quota_warning`; empty for `unlock_request`, `override_granted`.
6. **Given** an event whose `device_id` is not the authenticated device
   (`DEVICE_MISMATCH`), whose `child_id` is not that device's child
   (`CHILD_MISMATCH`), or whose `policy_id` is neither a policy of that child
   (any version) nor an override of that device, including a retired one
   (`UNKNOWN_POLICY`), **Then** that event is `REJECTED`.
7. **Given** `duration_sec` outside 0..86,400, or not 0 for any type other
   than `app_stop` (`INVALID_DURATION`), or a `ts` that is not RFC 3339 UTC
   (`INVALID_TS`), **Then** that event is `REJECTED`.
8. **Given** a batch mixing valid and invalid events, **Then** valid events are
   stored, each invalid event is reported by its `event_id` with an outcome and
   a reason code only (the contract keys results by `event_id`, not by index),
   and resubmitting the same batch stores nothing new.

**C. Limits (the whole request; nothing stored)**
9. **Given** a batch over the contract's limits (more than 500 events, or a
   body over 512 KiB), **Then** the request is refused with 413
   `BATCH_TOO_LARGE`; a body that cannot be parsed, has no events, or has a
   missing or repeated `event_id` within the batch is refused with 422
   `MALFORMED_BATCH`. A body over the 1 MiB request limit is refused with 413
   `PAYLOAD_TOO_LARGE` by the server or the proxy (Contract Pack v1.4.1); the
   agent's action is the same: split and resend.
10. **Given** a device sending batches faster than its per-device rate limit,
    **Then** it gets 429 `RATE_LIMITED` with `Retry-After`: at most 30 batches
    per device per 10 minutes; the proxy also allows 60 requests per minute per
    client address, burst 120 (Contract Pack v1.4.1).

**D. Privacy of stored events**
11. **Given** stored events, **Then** `subject` is encrypted at rest with the
    field-encryption key (AES-GCM, as for e-mail addresses and names) with a
    keyed index (HMAC, as for e-mail addresses) so reports group and rank in
    the database; only the rows shown are decrypted, in the application; events are readable only by the
    parents of the child's household (later also by the child, Story 11),
    and administrators never see them (FR-085).
12. **Given** events older than 90 days, **Then** the retention job (built in
    this story for events) deletes them, each run recorded with actor `SYSTEM`,
    no address, and its origin (`job:retention_activity`, run time, counts) in a
    structured log entry (constitution 1.1.0, research R-67), and PRIVACY.md states the
    period in its retention table (FR-078, delivered here for events).

#### Edge Cases
- Two genuine identical events (same second, same subject): both stored,
  because each has its own `event_id` (scenario 2).
- The same `event_id` sent again with a different body: `DUPLICATE`; the stored
  event is not changed.
- Device revoked mid-upload: a batch arriving after the revoke commits gets 403
  `DEVICE_REVOKED` and nothing is stored.
- Events inside a deleted range (`DISCARDED` `DELETED_RANGE`): Story 8; until
  then no deleted range exists, so the reason never occurs.
- Events never change usage, remaining time or policy revisions, and never
  trigger `policy.updated`.

#### Out of Scope
- Reports, charts and aggregation views: Story 11.
- Child viewing their own events: Story 11 (FR-072).
- Capturing events on the PC: agent team.
- Uploading events over WebSocket: the contract defines REST only.
- Using events for screen-time or quota: heartbeat usage stays the single
  source (US3).

---

### User Story 6 - Remote emergency commands (Priority: P2)

A parent locks a child's device immediately, unlocks it, or grants an extra
15 minutes of screen time. Connected devices execute the command within five
seconds; the parent sees whether it was delivered, acknowledged, executed,
failed, expired or superseded. Commands never weaken the policy: exemptions
stay reachable during a lock, and time limits keep their meaning.

**Why this priority**: Real-time intervention is a key parental need; it
builds on enrollment, device authentication and the WebSocket channel.

**Done vs new** (rule: never re-implement what an earlier story delivered;
checked against the code on 2026-12-13)

| Already delivered | By | Where |
|---|---|---|
| WebSocket channel: header-only auth, one socket per device (an older one closes `4409`), per-connection outbox, `4403` on revoke or remove after commit | US3 (T122, T123) | `src/ogk/modules/device_gateway/presentation/ws.py`, `src/ogk/modules/device_gateway/registry.py`, `src/ogk/modules/device_gateway/adapters.py` |
| `command.ack` / `command.result` accepted as message types, answered `error NOT_FOUND` until commands exist | US3 | `ws.py` (`NOT_YET`, the `NOT_FOUND` reply) |
| REST heartbeat answer carries a `commands` list, always empty until now | US3 (T116) | `src/ogk/modules/device_gateway/presentation/rest_fallback.py` |
| `LOCK_COMMAND` in the signed precedence array, right after `EXEMPTION` (reserved until now) | US4 (Contract Pack v1.4.0) | `src/ogk/modules/policies/domain/effective.py` (`PRECEDENCE`) |
| Another household's device, or one of a deleted child -> 404 | US1 isolation, US2 device management (US2.15 - US2.19) | `src/ogk/modules/devices/application/manage_devices.py` |
| Per-device quota, usage and `remaining_today_sec`; granted extra time explicitly left for this story | US3 (T318) | `manage_devices.py` (read model) |
| Agent-reported state (`LOCKED`, `QUOTA_LOCKED`, `SCHEDULE_LOCKED`) shown on the device read | US3 | `src/ogk/modules/devices/application/record_heartbeat.py` |
| Audit with the client IP; 503 `CLIENT_ADDRESS_UNAVAILABLE` and nothing written without it | US1 | `src/ogk/platform/web/request_context.py`, `src/ogk/modules/audit/application/recorder.py` |
| `Idempotency-Key` handling for parent POSTs | US1 - US3 | `src/ogk/platform/web/idempotency.py` |
| SYSTEM jobs with a lease, logging actor `SYSTEM` and their origin | constitution 1.1.0, US5 | `src/ogk/platform/jobs.py` |
| Simulated agent with WebSocket and the precedence evaluator (`LockState.lock_command`) | US3, US4 | `tests/agent_sim/client.py`, `tests/agent_sim/enforcement.py` |

New: the `commands` module (empty until now: `src/ogk/modules/commands/`)
with command creation and storage, per-device ordering, supersession, the
status lifecycle, delivery over WebSocket and in heartbeat answers,
acknowledgement and result handling (WebSocket and REST), expiry, the grant's
effect on remaining time, the issue limits, the effect of revoke and remove on
open commands, retention of terminal commands, the parent's list and status
reads, and migration 0008.

**Independent Test**: Issue each command type to a connected and to a
disconnected simulated agent; verify latency, status transitions,
supersession, deduplication, expiry, restart survival, authorization, the
limits and the effect on enforcement through the simulated evaluator.

#### Acceptance Scenarios

Command types, statuses and failure codes are the contract's (Contract Pack
v1.4.1): `LOCK`, `UNLOCK`, `GRANT_EXTRA_TIME` (15 minutes); `PENDING`,
`DELIVERED`, `ACKNOWLEDGED`, `EXECUTED`, `FAILED`, `EXPIRED`, `SUPERSEDED`.

**A. Issuing and authorization**
1. **Given** an ACTIVE device connected by WebSocket, **When** the parent issues
   `LOCK`, **Then** the agent reports execution within 5 seconds (p95 over 20
   trials) and the command status becomes `EXECUTED`; the same holds for
   `UNLOCK` and `GRANT_EXTRA_TIME`.
2. **Given** a device of another household, or of a deleted child, **Then**
   404 `NOT_FOUND`; **given** a REVOKED or REMOVED device of the parent's
   household, **Then** 409 `CONFLICT`; nothing is created in either case.
3. **Given** a device that is revoked or removed while it has open commands,
   **Then** those commands are never delivered and end `EXPIRED` in the same
   change, recorded with the device revoke or removal as their origin so they
   are distinguishable from a natural expiry.
4. **Given** any issued command, **Then** it is audited with actor PARENT and the
   client IP; without a client IP the answer is 503 `CLIENT_ADDRESS_UNAVAILABLE`
   and nothing is created. Nothing the agent receives (`command.deliver`, the
   heartbeat answer) names the parent, their address or the audit record.
5. **Given** a parent issuing an 11th command to one device within one minute,
   **Then** 429 `RATE_LIMITED` with `Retry-After` and nothing is created;
   another device of the household is not affected.
6. **Given** a request repeated with the same `Idempotency-Key` and body,
   **Then** the first command is returned (200, `Idempotent-Replayed: true`)
   and no second command exists; the same key with another body is 422
   `IDEMPOTENCY_KEY_REUSED`.
7. **Given** an administrator session, **Then** issuing, listing and reading
   commands are refused (admins never reach household data).

**B. Status lifecycle**
8. **Given** a command delivered but not acknowledged, **When** the parent reads
   its status, **Then** it is `DELIVERED`, never `EXECUTED`.
9. **Given** any command, **Then** its status only moves forward:
   `PENDING` -> `DELIVERED` -> `ACKNOWLEDGED` -> `EXECUTED` or `FAILED` (steps may
   be skipped when the agent reports first), and any non-terminal status ->
   `EXPIRED` or `SUPERSEDED`; a terminal status never
   changes, and the time of each step is recorded.
10. **Given** an agent reporting `FAILED`, **Then** the command keeps only one
    of the contract's failure codes (`EXPIRED_ON_DEVICE`,
    `SUPERSEDED_ON_DEVICE`, `ENFORCEMENT_ERROR`, `NOT_APPLICABLE`); any other
    field or free text from the agent is refused and never stored or logged.
11. **Given** the parent lists a device's commands, **Then** they come newest
    first in pages, each with its status and step times.

**C. Delivery, deduplication, expiry**
12. **Given** a command delivered more than once (after a reconnection, or over
    both WebSocket and a heartbeat answer), **Then** the agent executes it at
    most once (by `command_id`), and repeated ack or result messages change
    nothing and return the current status.
13. **Given** an offline device, **When** a command is issued, **Then** it stays
    `PENDING`, survives a backend restart, and is delivered on the next
    WebSocket connection (`command.deliver`, in `seq` order) or in the next
    heartbeat answer, whichever comes first.
14. **Given** a `LOCK` or `UNLOCK` not executed within 10 minutes of being
    issued, or a `GRANT_EXTRA_TIME` not executed before the child's next local
    midnight, **Then** it becomes `EXPIRED`, is never delivered afterwards, and
    a late result for it is not applied (logged as a security event).
15. **Given** a `LOCK` then an `UNLOCK` (or the reverse) issued while the device
    is offline, **Then** the older one becomes `SUPERSEDED` in the same change
    and is never delivered; only the newer one is delivered and executed.
    `GRANT_EXTRA_TIME` is never superseded and never supersedes.

**D. Command semantics**
16. **Given** an executed `LOCK`, **Then** the whole PC is locked except
    exempted resources until an `UNLOCK` executes; the lock survives agent
    restarts and loss of connection (never relaxes offline).
17. **Given** an executed `UNLOCK`, **Then** it removes only the command lock;
    a restricted schedule slot or an exhausted quota keeps applying, and the
    device read shows the agent's reported state (`SCHEDULE_LOCKED` or
    `QUOTA_LOCKED`), so the Dashboard can show the device is still
    restricted.
18. **Given** an executed `GRANT_EXTRA_TIME`, **Then** 15 minutes are added to
    that device's quota for the child's current local day, the device's
    `remaining_today_sec` includes them, and they end at local midnight; the
    time is never usable inside a restricted schedule slot. Grants add up, with
    no daily cap (the parent decides).

**E. Exemptions**
19. **Given** an executed `LOCK`, **Then** the simulated evaluator allows
    exempted resources and blocks everything else (`LOCK_COMMAND` precedence,
    US4).

**F. Retention**
20. **Given** a command that reached a terminal status more than 90 days ago,
    **Then** the retention job deletes it as a SYSTEM change with its origin,
    in a structured log entry.

#### Edge Cases
- `LOCK` while already locked, or `UNLOCK` with no command lock: executed as a
  no-op (`EXECUTED`).
- `GRANT_EXTRA_TIME` while locked: the lock still wins (precedence); the grant
  counts once executed and applies after the unlock, the same local day only.
- A result for an `ACKNOWLEDGED` command that was superseded meanwhile: the
  status stays `SUPERSEDED`; the agent's own `seq` rule refuses out-of-order
  lock-family commands (`SUPERSEDED_ON_DEVICE`).
- Device revoked or removed while a command is open: `EXPIRED` at once, never
  delivered (US6.3).
- The child sees a lock on the device itself (agent screen); nothing the
  backend sends to the device or the child view names the issuing parent, the
  source address or audit details.

#### Out of Scope
- Locking the Windows session itself and the lock screen text: agent team.
- Child requests for more time and the grants they create: User Story 10
  (FR-066); they use the same lifecycle.
- One command for all devices of a child: the contract defines per-device
  commands only.
- Push notifications to the parent: not in v1; the Dashboard reads the status.
- Administrator command routes: none exist in the contract; administration is
  deferred with User Story 12.
- A lock state in the child-view API: not in the contract (agent screen only).

---

### User Story 7 - Policy change history and audit (Priority: P2)

Every policy creation or change is recorded with actor, time, source network
address, previous value and new value. The parent reviews the history of each
child's policies; the child reviews the same history (brief F4 + NT5: "the
child has the right to view this log"). Security-relevant events are recorded
separately from activity data and policy history.

**Why this priority**: Accountability and two-way transparency are mandatory
in the brief (F4 BẮT BUỘC, NT5) and constitutional (Principle XII: children
review policy change history through the child view).

**Done vs new** (rule: never re-implement what an earlier story delivered;
checked against the code on 2026-12-13)

| Already delivered | By | Where |
|---|---|---|
| `policy_audit_records`: actor, time, encrypted source address, full previous and new snapshot, written in the same transaction as the change | US3 | `src/ogk/modules/audit/application/recorder.py`, migration 0005 |
| Append-only triggers, per-household hash chain, `ogk audit verify` (household and policy chains) | US3 | migrations 0001 and 0005 (`policy_audit_records_no_update`, `_no_delete`), `src/ogk/cli.py` `cmd_audit_verify` |
| `SYSTEM` actor with origin for changes no request triggered | US3, constitution 1.1.0 | `policy_audit_records.origin`, `origin_run_at` |
| Child view `GET /child-view/policy-history`: own child only, newest first, cursor pages; `source_ip` always null | US3 | `src/ogk/modules/audit/presentation/child_view.py`, `application/policy_history.py` |
| Household audit chain (account, child, device, `COMMAND_ISSUED`) | US1–US6 | `household_audit_records` |
| 404 for another household, 403 for an admin session, 401 for a child-view token on parent routes | US1–US2 | identity boundaries (principal resolvers) |
| **Security event store**: `security_events`, separate table, encrypted source address, append-only within 365 days and pseudonymization only (triggers), no hash chain | US1 | migration 0001 (`security_events_retention_only`, `security_events_pseudonymize_only`), `src/ogk/modules/audit/infrastructure/store.py` |
| Security events already written: `LOGIN_FAILED` (also for an unknown e-mail, which is not stored), `ACCOUNT_LOCKED`, `LOGIN_SUCCEEDED`, `LOGOUT`, `PASSWORD_CHANGED`, `PASSWORD_CHANGE_FAILED`, `RATE_LIMITED`, enrollment outcomes, `DEVICE_REFRESH_REUSE`, `LATE_COMMAND_RESULT` | US1, US2, US6 | `identity/application/auth.py`, `devices/application/enroll_device.py`, `devices/application/tokens.py`, `commands/application/device_events.py` |

New: the parent's policy-history read route (`GET /children/{child_id}/policy-history`,
FR-122); filling `source_ip` in the child view (FR-123, Contract Pack v1.6.0); a security
event for a parent's device revocation and removal, which today write only a household audit
record (FR-124); and the security-event retention job, which deletes events older than one year
(FR-125). The parent's household-audit read route is **out of scope**: the contract has no
such parent route (only the deferred `/admin/audit-records`).

**Independent Test**: Make a series of policy changes (child policy and device
overrides), then verify the parent and the child see the same complete
records, that records cannot be altered, that other households cannot read
them, and that security events are recorded, kept separate and expire after
one year.

#### Acceptance Scenarios

**A. Parent's policy history**
1. **Given** a series of policy changes for a child (child policy and
   overrides of that child's devices, including devices since revoked or
   removed), **When** the parent opens the child's policy history, **Then**
   every change is listed newest first with action, actor, time, source
   address, previous value and new value, in cursor pages; with a device filter
   only that device's override records are listed.
2. **Given** a record created by the system (e.g. the default-policy
   backfill or a dataset release), **Then** it shows actor role `SYSTEM`, no
   actor id and no source address (its origin is stored with the record; the
   contract's response has no origin field).
3. **Given** another household's child, or a device filter naming a device
   that is not this child's, **Then** 404; an admin session gets 403; a
   child-view token gets 401.

**B. Child's policy history (two-way transparency)**
4. **Given** the same child, **When** the child opens their policy history,
   **Then** they see exactly the same records, in the same order, with the
   same content as the parent, including the source address of each change
   (brief F4), and only records of their own policies.

**C. Integrity (already delivered; regression only)**
5. **Given** a policy change, **Then** the audit record is saved together
   with the change: both or neither.
6. **Given** an audit record, **When** anyone tries to modify or delete it
   through the system, **Then** the attempt is refused; `ogk audit verify`
   reports 0 breaks.

**D. Security events**
7. **Given** a sign-in failure, a lockout, a parent's device revocation or
   removal, a refresh-token reuse or a late command result, **Then** a security event is
   recorded with time, event type, the user or device id if known, source
   address and a reason code; never a password, token, cookie, or the
   plaintext e-mail of an unknown account.
8. **Given** security events, **Then** they are stored separately from activity
   data and policy history, are append-only, and never appear in any
   child-view response.
9. **Given** security events older than 1 year, **When** the retention job
   runs, **Then** they are deleted (SYSTEM actor with origin); newer ones stay.
10. **Given** policy audit records of any age, **When** any retention or purge
    job runs (activity retention, command retention, device purge, security
    event retention), **Then** no policy audit record is deleted.

**E. Household audit for the parent: out of scope.** Contract Pack v1.6.0 has
no parent route for household audit records (only `/admin/audit-records`,
deferred with User Story 12), so no scenario is defined; FR-073a's read
access stays unbuilt in v1.

#### Edge Cases
- A device override removed: the record shows action `OVERRIDE_REMOVED` and
  new value null; the UI must say "back to the child policy", not "policy
  deleted" (contract `PolicyAuditRecord`).
- A device revoked or removed: its override history stays visible in the
  child's policy history, for the parent and the child.
- Sign-in failures for a non-existent e-mail: recorded without the e-mail in
  plaintext (no user id; reason code only).
- A record of a parent's change seen by the child shows the parent's source
  address; a `SYSTEM` record shows none, for both.

#### Out of Scope
- Administrator reclassification of domains (old scenario 7): deferred with
  US12.
- The parent's household-audit read route (group E): not in the contract.
- Whether "delete all my child's data" (F3) removes that child's policy
  history and security events: decided in US8.
- Any read route for security events (administrator feature, US12); operators
  use the CLI/logs.

---

### User Story 8 - Activity data retention and deletion (Priority: P2)

Activity data is deleted automatically after 90 days. A parent can request
deletion of a child's activity data, or delete the child entirely; the backend
deletes server-side data at once and instructs every associated agent — now or
when it reconnects — to delete its cached copy (brief F3: "delete on the
server and in the agent's cache"). Deleted data never reappears: not through
late synchronization, not through a backup restore.

**Why this priority**: Retention and deletion are mandatory (brief F3
BẮT BUỘC, NT2 data minimization) and must work before real data accumulates.

**Done vs new** (rule: never re-implement what an earlier story delivered;
checked against the code on 2026-12-14)

| Already delivered | By | Where |
|---|---|---|
| `retention_activity` (hourly): activity events and their sync records deleted 90 days after the event; an event older than 90 days is `DISCARDED` `RETENTION_EXPIRED` | US5 | `src/ogk/modules/activity/application/retention.py`, `activity/domain/events.py` |
| Sync records kept after acceptance, so a re-upload is `DUPLICATE` and stores nothing | US5 | `event_sync_records`, `activity/domain/events.py` |
| Usage dates outside today − 7 … today + 1 ignored; usage only ever raised (maximum) | US3 | `devices/application/record_heartbeat.py`, `devices/infrastructure/usage.py` |
| Device purge 90 days after revocation or removal deletes the device's daily usage, events and sync records; it **waits** while commands or other references remain | US5, US6 | `devices/application/purge.py` |
| Terminal commands deleted 90 days after they end | US6 | `commands/application/retention.py` (`retention_operational`) |
| Device status `DELETION_PENDING` and 403 `DEVICE_DELETION_PENDING` on every device route except token refresh (serving its heartbeats and deletion instructions is new, T267) | US2, US3 | `devices/domain/lifecycle.py`, `devices/application/authenticate.py`, `policies/application/signed_policy.py` |
| `children.deleted_at` column (no code uses it yet) | US1 | `households/infrastructure/models.py` |
| Household audit action `CHILD_DELETED` (identifiers only, enforced); child-profile fields recorded only as `"[changed]"` | US1, US2 | `audit/application/recorder.py`, `audit/domain/records.py` |
| Household audit chain (US1, US2) and policy audit chain (US3), append-only; no job deletes policy audit (US7); `ogk audit verify` | US1–US3, US7 | migrations 0001–0008, `src/ogk/cli.py` |
| Security events deleted 1 year after they occur (`retention_security`) | US7 | `audit/application/security_retention.py` |
| 404 for another household, 403 for an admin session; audit with the client IP, 503 `CLIENT_ADDRESS_UNAVAILABLE` without it; `SYSTEM` jobs record their origin | US1–US3 | identity boundaries, audit recorder |
| Device revoke (US2) and the WebSocket close `4403` (US3); an agent told it is revoked wipes its state | US2, US3 | `devices/application/manage_devices.py`, `commands/infrastructure/device_deactivation.py`, `bootstrap.py` |
| PRIVACY.md table (field, purpose, retention, viewers), written by hand | US1–US7 | `PRIVACY.md` |
| Declared but unused: reason `DELETED_RANGE`; the heartbeat's `deletion_instructions` (always empty); the empty `privacy` module | US3, US5 | `activity/domain/events.py`, `device_gateway/presentation/rest_fallback.py`, `src/ogk/modules/privacy` |

New: the 90-day retention of daily usage, which PRIVACY.md already promises
(FR-078); activity-data deletion requests with their audit entry (FR-126,
Contract Pack v1.7.0); deletion instructions to agents and their
confirmations (FR-080, FR-081, FR-128); tombstones against late data
(FR-082, FR-127); child deletion with deletion-only devices, revocation after
30 days and the final purge (FR-079a, FR-130, FR-131); the deletion journal
re-applied at every start (FR-129); and an automated PRIVACY.md completeness
check (FR-132). The schema changes in one migration (`0009_privacy`), which
also rebuilds the household audit action check; it is rehearsed on a copy of
the VPS backup before the deploy.

**Independent Test**: Seed events and usage across the 90-day boundary, run
retention; request deletion with one device online and one offline; replay old
events and usage backfill; restart on a database restored from a backup taken
before the deletion; delete a child with devices; verify nothing deleted
reappears and every device ends confirmed or revoked.

#### Acceptance Scenarios

**A. Automatic retention**

1. **Given** activity events and daily usage older than 90 days, **When**
   retention runs, **Then** they are deleted and appear in no report or
   response; tombstones are deleted once their range ended more than 90 days
   ago, and deletion requests with their instructions 90 days after every
   instruction reached a final state (FR-078).

**B. Activity-data deletion request**

2. **Given** an owning parent, **When** they request deletion of a child's
   activity data (all of it, or a time range, as the contract allows),
   **Then** the child's events in the range and the child's daily usage of
   every past local day that intersects the range are deleted at once; the
   usage of the local day containing the range's end (today, for "all") is
   kept as enforcement state only while that day is still today; when it
   ends, it is deleted and every later report for it is discarded; the
   response is `202` with the deletion request (FR-079, FR-080, FR-127).
3. **Given** another household's parent, **When** they request deletion of
   this child's data, **Then** they get 404 exactly as for a non-existent
   child; an administrator session gets 403. Every accepted request is
   audited with the client IP as `ACTIVITY_DELETION_REQUESTED`, holding
   identifiers and the range only; without a resolvable client IP the request
   is refused with 503 `CLIENT_ADDRESS_UNAVAILABLE` and nothing is deleted
   (FR-079, FR-126).
4. **Given** a deletion request, **When** the parent repeats it with the same
   `Idempotency-Key`, **Then** the same request is returned and nothing new
   is created; a new request without that key is a separate request and
   deletes nothing that is not already gone (FR-128).

**C. Deletion instructions to agents**

5. **Given** a deletion request, **Then** each ACTIVE device of the child
   receives a deletion instruction: at once over the WebSocket if connected,
   otherwise on reconnection or in its next heartbeat; it is re-sent until
   confirmed, and repeated delivery is safe; a device already revoked or
   removed gets an `UNCONFIRMABLE` instruction (FR-080, FR-128).
6. **Given** pending instructions, **When** the parent reads the deletion
   request, **Then** they see the server-side status and, per device,
   `PENDING`, `DELIVERED`, `CONFIRMED` or `UNCONFIRMABLE`; a device reaches
   `CONFIRMED` only after the agent confirms it deleted its cached copy; a
   device revoked or removed before confirming becomes `UNCONFIRMABLE`
   (FR-081, FR-128).

**D. Deleted data never reappears**

7. **Given** a deleted range of a child, **When** events with a timestamp in
   that range arrive late, **Then** each is `DISCARDED` with reason
   `DELETED_RANGE` and nothing is stored; an event that had been accepted
   before is still `DUPLICATE` (FR-082, FR-127).
8. **Given** deleted usage of past days, **When** a device reports or
   backfills usage for those days, **Then** it is discarded and never
   reappears (FR-082, FR-127).
9. **Given** a database restored from a backup taken before a deletion,
   **When** the service starts, **Then** every later deletion is re-applied
   from the deletion journal, and the service never reports ready until the
   replay is done (no connection is accepted, or readiness answers 503), so
   deleted data is never served; a database older than
   the journal covers is never served either (FR-082, FR-129).

**E. Deleting a child**

10. **Given** a child with devices, policies, activity data, usage and
    commands (and child requests, if present), **When** the owning parent
    deletes the child, **Then** the response is `202` with the deletion
    request, the child appears nowhere at once (every later request about it
    is 404, a repeated deletion included), and all of the child's
    server-side data, including today's usage, is deleted; another
    household's parent gets the same 404 as for a non-existent child, an
    administrator session 403; the deletion is audited as `CHILD_DELETED`
    with identifiers only, and refused with 503 without a client IP
    (FR-079a, FR-073a).
11. **Given** the child's devices, **Then** each is in deletion-only mode: it
    may only refresh its tokens, send heartbeats (usage is ignored), and
    receive and confirm its deletion instruction (scope `CHILD`); every other
    device request is 403 `DEVICE_DELETION_PENDING`; on receiving the
    instruction the agent stops enforcing policy and recording events; the
    device is revoked when it confirms, or 30 days after the deletion by a
    `SYSTEM` job that records its origin; an agent told it is revoked wipes
    its cache; the child's remaining record is purged once every device is
    revoked or removed (FR-079a, FR-130).
12. **Given** an activity-data deletion still pending for the child, **When**
    the child is deleted, **Then** the child deletion covers its data; the
    earlier instructions stay deliverable and confirmable, and become
    `UNCONFIRMABLE` if the device is revoked first (FR-128).
13. **Given** the policy and household audit records of a deleted child,
    **Then** they are kept as accountability evidence (FR-076a; both chains
    still verify with 0 breaks) and hold no personal data of the child (no
    display name, age band or time zone: identifiers and `"[changed]"`
    markers only); the child's security events are kept until their 1-year
    retention (FR-125) and hold no child personal data (FR-131).

**F. Following a deletion**

14. **Given** a child deletion, **When** the parent reads the deletion
    request by the id returned in the `202`, **Then** they see its
    server-side status and per-device confirmations, although the child
    itself is 404 (FR-081, FR-128).

**G. Privacy notice**

15. **Given** PRIVACY.md and the database schema at migration head, **Then**
    every stored column is listed with purpose, retention and viewers, and an
    automated check fails on any unlisted column; the notice states the
    deletion-day usage exception, that rule reasons stay in the policy history
    for the account's life, and what the deletion journal holds (FR-083,
    FR-132).

#### Edge Cases

- The same request repeated with the same `Idempotency-Key`: the same
  request is returned; nothing is created twice (US8.4).
- A device is revoked or removed while an instruction is pending: the
  instruction becomes `UNCONFIRMABLE` (US8.6).
- A child is deleted while an activity-data deletion is pending: the child
  deletion covers it (US8.12).
- A range that ends today: the usage of today is kept only while it is today, then deleted, and
  later reports for that date are discarded (US8.2).
- A deleted child's device that stays offline: revoked after 30 days; when it
  reconnects it is told it is revoked and wipes its cache (US8.11).
- A late event for a deleted child: the device is in deletion-only mode, so
  the upload is 403 and nothing is stored; after revocation it is 403
  `DEVICE_REVOKED` (US8.11).

#### Out of Scope

- Deleting a parent account (US12, deferred).
- Any administrator feature.
- Child requests (US10, not built): deleted "if present".
- A household-level list of deletion requests (a later contract change;
  see Assumptions).

---

### User Story 9 - Device connectivity and status (Priority: P3)

**Status**: Delivered by reference: scenarios 1–3 are covered by existing US2/US3/US6 behaviour
and tests (US9.1 and US9.2: `tests/api/devices/test_device_status.py`; US9.3 for the parent:
`tests/api/devices/test_device_connectivity.py:106`); no further work in v1. One unverified
point is recorded as a known gap: the child view showing the remaining time of its own device
(US9.3 for the child; the contract's `/child-view/screen-time` has no route yet). Usage display
after local midnight for a device that has not reported today is verified
(`tests/api/devices/test_device_connectivity.py:93`).

A parent sees, for each device, whether it is online or offline, when it was last heard from, which
policy version it is applying, and its reported screen-time consumption — clearly distinguishing
confirmed, current information from stale information.

**Why this priority**: Valuable situational awareness, but not required for protection to work.

**Independent Test**: Send heartbeats from a simulated agent, stop them, and verify status, last-seen
time, reported usage, and staleness indication.

**Acceptance Scenarios**:

1. **Given** a device sending heartbeats every 60 seconds, **When** the parent views it, **Then** it
   is shown online with its last heartbeat time, applied policy version, and reported usage.
2. **Given** a device whose heartbeats have stopped beyond the offline threshold, **When** the
   parent views it, **Then** it is shown offline and its last-known values are marked as stale.
3. **Given** a child with two devices that report different usage today, **When** the parent or the
   child views remaining time, **Then** each device shows its own remaining budget, unaffected by
   usage on the other device.

---

### User Story 10 - Child requests and parental decisions (Priority: P3)

A child asks for more screen time or reports a website or an application they believe was blocked
by mistake; the parent reviews pending requests and approves or rejects them; the child always
sees the outcome (brief NT3: every request is recorded and answered; F3: the parent dashboard
lists the child's requests).

**Why this priority**: Gives the child a voice (NT3) and is required by F3; builds on enrollment,
the child view, policies and the US6 grant command.

**Done vs new** (rule: never re-implement what an earlier story delivered; verified against the
code on 2026-12-17)

| Already delivered | By | Where |
|---|---|---|
| Child-view token tied to an enrolled device, 15 minutes; any parent or device route is 401 for it; revoking or removing the device ends it (401) | US2, US3 | `devices/domain/credentials.py`; `tests/security/test_child_view_tokens.py` |
| `GRANT_EXTRA_TIME` command: 15 minutes, per device, ends at the child's local midnight, grants add up with no cap; the `origin` check already allows `CHILD_REQUEST` | US6 | `commands/domain/command.py`; migration 0008 |
| 404 for another household; audit with the client IP, 503 without it; `SYSTEM` jobs that record their origin | US1 – US3, US6 | `platform/web/request_context.py`; `platform/jobs.py` |
| Registrable-domain normalisation of a host (eTLD+1, offline public suffix list) | US4 | `lookupClassification` |
| Child deletion and activity deletion; the privacy-notice completeness check | US8 | `privacy` module; `tests/privacy/test_privacy_md_covers_schema.py` |
| `retention_operational` job (deletes terminal commands after 90 days) | US6 | `commands/application/retention.py` |

New:
- the whole `child_requests` module (today only its empty layers and `public.py` exist);
- migration 0010: the `child_requests` table, the `remote_commands.child_request_id` column (the
  contract has it; the database does not yet, and the command response always returns `null`),
  and a rebuild of `household_audit_records` for the decision actions (as 0008 and 0009 did);
- the child's submit and read routes, the parent's list, get, approve and reject routes;
- approval of extra time through the US6 grant command, in the same transaction;
- the 30-day expiry job, and resolved or expired requests joining `retention_operational`;
- deletion of a deleted child's requests with US8's child deletion;
- the `child_requests` columns in PRIVACY.md (enforced by the privacy-notice check).

**Independent Test**: Submit both request types from a simulated agent's child view, resolve them
as the parent, and verify that the child sees the outcome, that extra time is granted only for an
approved time request on an active device, and that resolved or expired requests cannot be
resolved again.

#### Acceptance Scenarios

**A. Submitting (child)**

1. **Given** an authorized child view, **When** the child asks for extra time, **Then** a request
   is recorded with the child, the child view's device, the type and the submission time, is
   `PENDING`, and appears in the parent's pending list.
2. **Given** an authorized child view, **When** the child reports a blocked website with a host
   name, **Then** the request records only that host's registrable domain (`m.youtube.com` is
   stored and returned as `youtube.com`; never a full URL, path or free text) and appears in the
   parent's pending list; a host refused for other domain inputs (an IP literal included) or with
   no registrable domain, a missing domain, or any field beyond the type and the domain is `422
   VALIDATION_FAILED` and records nothing.
2a. **Given** an authorized child view, **When** the child reports a blocked application with an
   executable file name, **Then** the request records that name unchanged under the FR-101 rule
   (lower case, ending `.exe`, no path; never rewritten) and appears in the parent's pending list;
   an upper-case or path-bearing name, a missing executable, a domain on this type, or any field
   beyond the type and the executable is `422 VALIDATION_FAILED` and records nothing.
3. **Given** a device that already has 3 pending requests of one type, **When** its child view
   submits a fourth of that type, **Then** `409 TOO_MANY_PENDING_REQUESTS` and nothing is
   recorded; a request of the other type, or from another device of the child, is accepted. The
   same `Idempotency-Key` with the same body returns the same request (`200`) and records nothing
   new; with another body it is `422 IDEMPOTENCY_KEY_REUSED`. There is no rate limit beyond this
   cap.

**B. Deciding (parent)**

4. **Given** a pending request, **When** the owning parent approves or rejects it, with or
   without a note, **Then** the status, the decision time and the deciding parent are recorded,
   the decision is a household audit record with the client IP (without one: `503
   CLIENT_ADDRESS_UNAVAILABLE` and nothing changes), and the child sees the outcome and the note.
   A note longer than 200 characters, empty, or with a character outside the rules of policy rule
   reasons is `422 VALIDATION_FAILED` and nothing changes.
5. **Given** a pending extra-time request, **When** the parent approves it, **Then** exactly one
   `GRANT_EXTRA_TIME` command of 15 minutes is issued to the originating device in the same
   transaction, with origin `CHILD_REQUEST` and the request's id, and is delivered and executed
   like any US6 command; the request shows that command's status. Approvals sent at the same time
   produce one approval and one command; the others get `409 REQUEST_ALREADY_RESOLVED`.
6. **Given** a pending blocked-website report, **When** the parent approves it, **Then** only the
   decision is recorded: no policy changes automatically. The parent may then add an allow rule
   through the normal, versioned and audited policy change.
7. **Given** a resolved or expired request, **When** anyone tries to approve or reject it again,
   **Then** `409 REQUEST_ALREADY_RESOLVED` or `409 REQUEST_EXPIRED`, and the original outcome
   stands.
8. **Given** a pending extra-time request whose originating device was revoked or removed, **When**
   the parent approves it, **Then** `409 TARGET_DEVICE_INACTIVE`, no time is granted, and the
   request stays pending so the parent can reject it. (A deleted child's requests are deleted
   with the child, so they cannot reach this case; scenario 13.)

**C. Visibility and access**

9. **Given** the parent, **When** they list a child's requests, **Then** they see the pending
   ones and the history of resolved and expired ones, filterable by status, newest first and
   paginated (`limit` 1 – 100, `cursor`), and can read one request by its id (F3).
10. **Given** the child, **When** they list their requests in the child view, **Then** they see
    all of their own requests with status, decision time, note and the grant's status (NT5),
    never another child's.
11. **Given** another household's parent, **Then** every request route is `404`; an administrator
    session gets `403`; a child view cannot approve or reject a request or change a policy
    (`401`: submitting a request is the child view's only write), and stops working once its
    device is revoked or removed.

**D. Expiry and deletion**

12. **Given** a request still pending 30 days after submission, **When** the expiry job runs (a
    `SYSTEM` change that records its origin), **Then** the request becomes `EXPIRED` with the
    expiry time as its resolution time, the child sees it as expired, and a later approval or
    rejection is `409 REQUEST_EXPIRED`; expiry and an approval of the same request never both
    succeed.
13. **Given** a child with requests, **When** the parent deletes the child (US8), **Then** all of
    the child's requests are deleted with the child's other server data (FR-079a); **When** the
    parent deletes the child's activity data instead, **Then** the requests are kept (they are not
    activity data, R-26). A resolved or expired request is deleted 90 days after its resolution
    or expiry (FR-078), by the existing `retention_operational` job.

#### Edge Cases

- Approving an extra-time request after the child's local midnight: the grant counts for the day
  on which the device executes it and ends at the next local midnight (US6 rule).
- The originating device is revoked or removed after the grant was issued: the command closes as
  in US6 (`EXPIRED`), and the request stays `APPROVED`.
- The parent approves and rejects the same request at the same time: exactly one succeeds; the
  other gets `409 REQUEST_ALREADY_RESOLVED`.
- No parent session is active when the child submits: the request waits as pending; nothing is
  approved automatically.

#### Out of Scope

- Reward time for completed tasks (F1 "nice to have").
- Any message that tells the agent about a decision: the agent only receives the grant command.
- Free text from the child; a rate limit beyond the pending cap.
- Any administrator feature (US12).
- The child view's own remaining time (`/child-view/screen-time`): User Story 9's known gap.

---

### User Story 11 - Transparent reports for parents and children (Priority: P3)

Parents and children see the same reports: daily and weekly usage duration (from heartbeat-reported
per-device usage, FR-028), top 10 applications by running time with launch counts, top 10 domains
by query count, and counts of blocked application and website events — filterable by child, device,
and date range of up to 92 days. The child also views today's remaining screen time per own device
(closing the US9 known gap for `/child-view/screen-time`). Reports are returned whole (no
pagination). Request history is out of scope: clients count from the US10 request lists.

**Why this priority**: Reporting delivers insight and transparency to both parents and children,
and depends on the event ingestion and heartbeat-usage infrastructure delivered in earlier stories.

**Independent Test** (Q16): Seed known events and usage rows (including duplicates, deleted ranges,
and time-zone boundary days) and call each report endpoint as the parent and as the child; verify
that figures match the expected golden values and that the two callers receive byte-for-byte
identical responses.

**Acceptance Scenarios**:

1. **US11.1 — Usage totals**: Given known deduplicated app_stop events and usage rows for a week,
   when the parent requests the weekly screen-time and top-applications reports, then the usage
   totals match the per-device heartbeat sums and the application rows show summed app_stop
   durations with correct launch counts, ranked by duration.
2. **US11.2 — Parent/child identity**: Given the same child and period, when the child views any
   of the four reports, then the response is byte-for-byte identical to the parent's response.
3. **US11.3 — Domain counts not durations**: Given domain-query events, when the top-10 domains
   report is produced, then domains are ranked by query count and the metric label is
   `DNS_LOOKUP_COUNT`; no duration is shown.
4. **US11.4 — Access control**: Given a device_id belonging to a different child, when the parent
   requests a report with that filter, then the response is 404; given an administrator session,
   any report route returns 403; given a range exceeding 92 days, the response is 422.
5. **US11.5 — DELETED day**: Given a day that fully or partly overlaps a confirmed deletion
   tombstone (US8), when any report covering that day is requested, then the day's status is
   `UNAVAILABLE` with reason `DELETED` and it contributes 0 to every figure.
6. **US11.6 — RETENTION day**: Given a day whose start (child's local midnight) is more than 90
   days before the server's clock, when a report covering that day is requested, then the day's
   status is `UNAVAILABLE` with reason `RETENTION`; if the day also overlaps a deletion tombstone,
   `RETENTION` still wins.
7. **US11.7 — Today's quota**: Given a child with an active device, when the child calls
   `/child-view/screen-time`, then the response shows today's quota, any grants, used seconds
   and remaining seconds for every ACTIVE device; quota_sec is null for all past-day rows in the
   screen-time report (no quota history is stored).
8. **US11.8 — Time-zone change**: Given a child whose IANA time zone changed mid-range, when any
   report covering both the before and after periods is requested, then days before the change use
   the time zone in effect at the time each event was recorded, and days after use the new zone;
   no day is omitted or duplicated.

#### Out of Scope

- Request history (clients count approvals and rejections from the US10 child-request lists).
- Quota history for past days (quota_sec is null for all rows not covering today).
- Administrator access to any report (403; FR-085 delivered in US12 scope but enforced here).
- Any new audit record or security event on reading a report.
- Subject values or domain strings in operational log output for the reporting path.

---

### User Story 12 - System administration (Priority: P3) — deferred (out of v1 scope)

> **Deferred 2026-12-10** (Clarifications, scope: parent features only). Scenario 1 (parent
> provisioning) was delivered by User Story 1 and stays; scenario 3 (no household access) and
> scenario 4 (health check) are already-delivered properties verified across stories (FR-085,
> FR-086). Scenarios 2, 5, 6 and 7 are not built in v1.

An administrator maintains the website classification dataset and system-level configuration and
monitors operational health, without any ability to view children's activity data or bypass
privacy restrictions.

**Why this priority**: Needed to operate the system, but not on the critical path for families.

**Independent Test**: As an administrator, update classifications and view health; verify that every
attempt to access household data is denied.

**Acceptance Scenarios**:

1. **Given** an administrator, **When** they create a parent account, **Then** the account exists
   with an initial credential that must be replaced at first sign-in, and the administrator gains no
   access to that household's data.
2. **Given** an administrator, **When** they add or reclassify a domain, **Then** the change is
   recorded and reflected in subsequently published policies.
3. **Given** an administrator, **When** they request any child's activity data, reports, or requests,
   **Then** access is denied.
4. **Given** a health check request, **When** it is answered, **Then** the response reveals no
   credentials, stored data, or sensitive infrastructure details.
5. **Given** an active parent account, **When** an administrator disables it, **Then** all of the
   parent's sessions end, sign-in and new pairing codes are refused, the household's devices keep
   enforcing their policies, and re-enabling restores sign-in.
6. **Given** a disabled parent account, **When** an administrator purges it, **Then** all of the
   household's children, devices, policies, policy history, activity data, usage, requests,
   commands, and deletion records are deleted, the household's device credentials stop working
   immediately, security events keep no link to the account, and the purge is recorded in the
   administrative audit trail.
7. **Given** an active (not disabled) parent account, **When** an administrator attempts to purge
   it, **Then** the purge is refused.

---

### Edge Cases

- **Child switching between devices**: Because quotas are per device (FR-027), a child with several
  devices can use each device's full daily budget. This is an accepted consequence of the chosen
  scope; parents control it by setting each device's budget through device-level policies.
- **Child view on a revoked device**: Revocation immediately ends child-view access from that device.
- **Parent first sign-in**: An administrator-issued initial credential cannot be used for anything
  other than setting the parent's own password.

- **Pairing code collision or brute force**: Codes are generated unpredictably; guessing is
  throttled; a code is bound to one parent and one child and consumed atomically, so two agents
  racing with the same code result in exactly one enrollment.
- **Device moved to a different child**: Treated as removal plus a new enrollment; the old
  credentials are revoked and earlier events remain attributed to the original child.
- **Device removed while offline**: Its credentials are revoked immediately; any later connection is
  refused; any outstanding deletion instructions for it are marked as unconfirmable.
- **Policy published while a device is offline**: The device receives the latest version (not each
  intermediate version) on reconnection.
- **Concurrent edits**: A publication based on an outdated version is refused as a conflict.
- **Invalid policy**: Never published; the previous valid version remains in effect everywhere.
- **Exempted resource in a block list**: The exemption wins; the parent is informed. A rule that
  names an exempted resource exactly is refused (422 `EXEMPTION_CONFLICT`); a wider rule that would
  also cover one is accepted with the warning `EXEMPTION_PRESERVED` (FR-038, US3.7).
- **Lock command while child is using an emergency resource**: Emergency resources remain reachable.
- **Unlock command arriving before a delayed lock command**: Each command is evaluated in issue order
  and expired commands are never executed, so a stale lock cannot override a later unlock.
- **Grant-time command delivered twice**: Extra time is granted once.
- **Event timestamp in the future or implausibly old**: Rejected (beyond tolerated clock skew) or
  discarded if older than the retention window.
- **Negative or implausible `duration_sec`**: Rejected.
- **Batch larger than the allowed maximum**: The whole batch is refused with an explanation so the
  agent can split and resend.
- **Mixed valid and invalid events in one batch**: Valid events are stored, invalid ones rejected
  individually (FR-053a); resubmitting the same batch stores nothing new.
- **Event references a policy unknown to the device's child**: Rejected.
- **Daylight-saving transitions**: Days with 23 or 25 hours still map onto the 48-slot daily
  schedule according to the household's local time.
- **Child request while parent has no active session**: The request waits as pending; nothing is
  auto-approved.
- **Deletion request while events are in flight**: Events for the deleted period that arrive later
  are discarded.
- **Session used after password change**: Other sessions of that parent are invalidated
  (FR-006a).
- **Account or child-profile change without a client address**: Any audited change whose request
  has no resolvable client IP address is refused with `503 CLIENT_ADDRESS_UNAVAILABLE` and nothing
  changes, because its audit record must carry the source address; an address is never invented.
  This covers a parent's password change, profile update, and child create, update, or delete
  (FR-073a), and every administrator change to a parent account. An administrator's own password
  change writes no audit record and is not refused.
- **Administrator account compromise**: Administrators still cannot read household data or issue
  commands without explicit permission.

## Requirements *(mandatory)*

Requirements below are grouped by capability. The original input's capability number is shown in
each heading for traceability.

### Functional Requirements

#### Authentication, Sessions, and Roles (input FR-001)

- **FR-001**: System MUST authenticate parents using their registered credentials.
- **FR-002**: System MUST reject passwords shorter than 10 or longer than 128 characters, and
  passwords equal to the account email.
- **FR-003**: System MUST lock authentication for an account for 15 minutes after five consecutive
  failed attempts. While locked, every attempt (even with the correct password) MUST receive the
  same response, in comparable time, as a wrong password or an unknown email; the lock MUST be
  recorded as a security event. The failure counter MUST reset to zero on a successful sign-in and
  when a lock expires; failures MUST NOT otherwise age out.
- **FR-004**: System MUST limit repeated authentication and enrollment attempts per source network
  address.
- **FR-005**: System MUST expire parent sessions after 30 minutes without a request, and in any
  case no later than 12 hours after they are established, regardless of activity. Requests that the
  client marks as automatic background requests MUST NOT count as activity for the idle timeout.
- **FR-006**: System MUST invalidate the session on the server immediately upon logout.
- **FR-006a**: When a user changes their password, System MUST immediately revoke every other
  session of that account on the server; the session used for the change stays valid.
- **FR-007**: System MUST protect every state-changing request made within a parent session against
  cross-site request forgery.
- **FR-008**: System MUST support the roles `parent`, `child-view`, and `admin`, and MUST deny any
  action not explicitly permitted to the requesting role (deny by default).
- **FR-009**: System MUST verify, for every request, that the requested resource belongs to the
  requester's household (or, for a child-view identity, to that child).
- **FR-010**: Parent accounts MUST be created only by an administrator; self-registration MUST NOT
  be available. Administrators MUST be able to create, disable, and re-enable parent accounts
  (disable and re-enable deferred with User Story 12, out of v1 scope; FR-087) and
  issue an initial credential that the parent must replace at first sign-in. Account provisioning
  MUST NOT grant the administrator any access to the household's data.
- **FR-011**: The child view MUST be accessible only through an enrolled device's identity: a child
  using an enrolled, non-revoked device acts as the `child-view` identity of the child that device
  is enrolled for. The child view MUST be able to read only that child's own policies, remaining
  time, reports, policy history, and requests, and submit requests; it MUST never modify policies.
  No separate child password or PIN exists, and revoking the device ends its child-view access.

#### Child Profile Management (input FR-002)

- **FR-012**: Parents MUST be able to create, view, and update child profiles; each profile belongs
  to exactly one parent account, and a household consists of exactly one parent account. Sharing a
  child between parent accounts MUST NOT be possible.
- **FR-013**: Child profiles MUST contain only information needed for the service: a display name
  (nickname permitted), an age band used to select default filtering, and the household time
  zone. The age band MUST be exactly one of: under 6, 6–11, 12–14, 15–17. Full legal names, birth dates, photos, school, and contact details MUST NOT be required.
- **FR-014**: Parents MUST be able to view all devices associated with each of their children.
- **FR-015**: Parents MUST be able to assign a policy to a child (applying to all of the child's
  devices) and optionally a device-specific policy to an individual device.

#### Device Enrollment and Management (input FR-003)

- **FR-016**: System MUST generate unpredictable eight-character pairing codes on parent request,
  each bound to one parent and one child.
- **FR-016a**: A parent MUST hold at most 3 unused, unexpired pairing codes across all their
  children. A code MUST be issued only when the parent acknowledges the consent text version
  currently set in the server configuration. Unused codes MUST be revoked when their child is
  deleted or the parent account is disabled (the latter deferred with User Story 12, out of v1
  scope).
- **FR-017**: System MUST reject pairing codes more than 10 minutes after issue.
- **FR-018**: System MUST accept each pairing code at most once, even under concurrent attempts.
- **FR-019**: On successful enrollment, System MUST register the device identity and device
  fingerprint, associate the device with the child, copy the parent's enrollment consent (consent
  given at code request, with its time and text version) to the device, record the enrollment time
  separately, and issue device access and refresh credentials. A refused enrollment MUST leave the
  pairing code unused.
- **FR-020**: Device access credentials MUST expire 15 minutes after issue. Refresh credentials
  MUST expire 90 days after issue, MUST be replaced by a new one on every refresh (no absolute
  cap), and MUST be usable only by the device they were issued to, with its enrolled fingerprint.
  Reusing a replaced refresh credential MUST revoke the device.
- **FR-021**: Parents MUST be able to view, rename, revoke, and remove their enrolled devices. Only
  an ACTIVE device can be revoked, and revocation is final. An ACTIVE or REVOKED device can be
  removed, which withdraws consent for that device. A device identity is never reactivated;
  enrolling the same computer again creates a new one.
- **FR-021a**: REVOKED and REMOVED devices MUST be deleted 90 days after revocation or removal,
  once no other data refers to them.
- **FR-022**: System MUST refuse every request authenticated with credentials of a revoked or removed
  device, including credential refresh. Such a credential MUST be answered as revoked, not as
  unknown, until it would have expired (course brief F5, revocation list).
- **FR-022a**: Every pairing-code issue and every device enrollment, rename, revocation, and
  removal MUST produce a household audit record with actor (parent, device, or system),
  timestamp, source network address, and the changed fields with previous and new values, saved
  together with the change (course brief F4). The automatic revocation after refresh reuse MUST
  be recorded with the device as actor, its source address when one is resolvable, and origin
  `refresh-reuse`, and MUST never be refused for lack of an address. Otherwise only a system
  change no request triggered (with its origin, constitution 1.1.0) may lack the source address,
  and the database MUST reject any other record without one. Device names MUST be recorded only
  as "changed"; pairing codes, fingerprints, and credentials MUST never be recorded.

#### Screen-Time Policy Management (input FR-004)

- **FR-023**: Parents MUST be able to configure a daily screen-time quota, with separate values for
  weekdays and weekends, each a whole number of minutes from 0 to 1440.
- **FR-089**: When a child profile is created, System MUST create the child's policy version 1 in
  the same transaction, from the 6–11 default profile whatever the age band (FR-034), and audit it
  with the requesting parent as actor (FR-073). The default profile's screen-time part is: weekday
  quota 120 minutes, weekend quota 180 minutes, and a schedule that restricts 22:00–06:00 every
  day in the child's time zone (all other slots permitted).
- **FR-090**: The change that introduces policies MUST give every existing child without a policy
  a default policy version 1 with the same default profile as FR-089, audited with the system as
  actor, no source address, and its origin (the migration revision `migration:0005_policies` and
  the run timestamp, constitution 1.1.0). Running it again MUST create nothing new.
- **FR-024**: Parents MUST be able to configure a weekly schedule of 7 days × 48 half-hour slots,
  each slot marked as permitted or restricted, given as 336 values, Monday first, interpreted in
  the child's time zone. Changing the child's time zone MUST re-anchor the schedule to the new
  zone and raise the effective revision of the child's devices (FR-097).
- **FR-025**: Policies MUST carry warning thresholds at 10, 5, and 1 minute before quota exhaustion
  and a 60-second grace period before quota-based locking.
- **FR-026**: System MUST validate every policy before publication (schedule dimensions, quota
  ranges, rule formats, internal consistency) and MUST NOT publish an invalid policy. A policy MUST
  hold at most 500 application rules and 1000 domain rules, and a field the policy format does not
  define MUST be refused. An invalid policy MUST be answered 422 with one detail entry per invalid
  field (`field`: the field path; `issue`: a machine-readable issue code), and nothing MUST be
  stored. In User Story 3 this covers the whole policy content, filtering included (application
  and domain rule formats as the contract schema defines them, all six categories, SafeSearch);
  the classification dataset and the meaning of filtering rules belong to User Story 4. Text
  fields in policy content MUST lie in the Basic Multilingual Plane after NFC normalization
  (issue `UNSUPPORTED_CHARACTER`), and a duplicate rule (an application rule with the same match
  type and value, or a domain rule for the same domain, as an earlier one) MUST be refused (issue
  `DUPLICATE`); both are 422 `VALIDATION_FAILED`.
- **FR-091**: Publishing content identical to the current version MUST be handled like any other
  publication: it creates a new version and an audit record and is answered 201.
- **FR-092**: Only the parent who owns the child MUST be able to change its policies. A request
  for another household's child or device MUST be answered as for a non-existent one (404). The
  publication routes accept only a parent session, so a child-view identity MUST be refused as
  unauthenticated (401). A refused request MUST change nothing and MUST NOT be
  audited as a change.
- **FR-027**: Screen-time quotas MUST apply separately to each device: every device has its own
  daily budget taken from the policy governing it, and usage on one device MUST NOT reduce the
  budget of another device.
- **FR-028**: System MUST receive reported screen-time usage from each device and make the remaining
  time per device available to the parent and to the child.
- **FR-093**: Each heartbeat of an ACTIVE device MUST carry the seconds used on the current day,
  counted in the child's time zone. System MUST store it per device and local day, and repeated or
  reordered reports for the same device and day MUST NOT change the stored value except to raise
  it. The parent's view MUST show used and remaining time per device and a labelled sum across the
  child's devices (FR-027, FR-068).
- **FR-094**: A device returning from offline MUST be able to report usage for past days
  (backfill): at most 7 entries per report, for local dates from 7 days before to 1 day after the
  child's current local date (the extra day absorbs time-zone skew), idempotent per device and
  day.
- **FR-095**: A usage entry above 86400 seconds or negative MUST be refused with 422, and nothing
  from that report MUST be stored. A usage entry dated outside the window of FR-094 (before
  today − 7 or after today + 1 in the child's time zone) MUST be silently dropped, and the rest of
  the report MUST be accepted (agent-sync-protocol §6).

#### Application Control (input FR-005)

- **FR-029**: Parents MUST be able to maintain application allowlists and blocklists within a policy.
- **FR-030**: Application rules MUST identify applications by executable name or by SHA-256 hash of
  the executable; malformed identifiers MUST be rejected.
- **FR-031**: Each application rule MUST carry a human-readable reason that can be shown to the child
  when the application is blocked.
- **FR-101**: Application identifiers MUST arrive normalised; the server validates them and never
  rewrites them (US4.6, US4.7). An executable name MUST be a bare file name, lower-case, ending in
  `.exe`, with no path separator (issue `INVALID_EXE_NAME`); a SHA-256 value MUST be exactly 64
  lower-case hexadecimal characters (issue `INVALID_SHA256`). Anything else MUST be refused with
  422 `VALIDATION_FAILED`, one detail entry per invalid field (`field`, `issue`), and nothing
  stored. A second rule with the same match type and value is a duplicate (FR-026, issue
  `DUPLICATE`). Clients (the Dashboard) normalise before sending.
- **FR-109**: Application rules MUST apply as ALLOW and BLOCK rules side by side (`AppRule.action`);
  there is no allowlist-only mode. An application no rule names is allowed unless a schedule or
  quota restricts it (US4.16).

#### Website Filtering and Classification (input FR-006)

- **FR-032**: Parents MUST be able to maintain domain allowlists and blocklists, each rule stating
  whether it also covers subdomains.
- **FR-033**: System MUST support exactly six website categories: Education, Entertainment, Social
  networking, Gaming, Age-inappropriate, and Unclassified; parents MUST be able to allow or block by
  category.
- **FR-034**: System MUST provide a default filtering profile for children aged 6–11 that blocks at
  least the Age-inappropriate category and enables SafeSearch. Every new child, whatever their age
  band, MUST start from this default profile; the parent can then relax or tighten it.
- **FR-035**: System MUST maintain a domain classification dataset of at least 200 entries.
- **FR-036**: Parents MUST be able to enable or disable SafeSearch enforcement per policy.
- **FR-037**: Each website restriction MUST carry a human-readable reason (rule or category) that can
  be shown to the child.
- **FR-102**: Domains in rules MUST arrive normalised; the server validates them and never rewrites
  them (US4.8, US4.9): lower-case, no trailing dot, an internationalised name in its ASCII
  (punycode) form, at most 253 characters with every label at most 63. An upper-case or Unicode
  name, a trailing dot, a value with a scheme, path or port, an IP literal, or an empty label MUST
  be refused with 422 `VALIDATION_FAILED`, issue `INVALID_HOSTNAME`, and nothing stored. A second
  rule for the same domain, whatever its action, is a duplicate (issue `DUPLICATE`, Contract Pack
  v1.3.3). Clients (the Dashboard) normalise before sending.
- **FR-103**: The classification dataset shipped with a release (FR-035) MUST hold at least 200
  distinct domains in total and at least 20 in each of the five classified categories of FR-033
  (`UNCLASSIFIED` holds none by definition), MUST
  include domains popular in Vietnam, MUST hold only domains valid under FR-102, and MUST NOT
  classify any exempted resource (FR-038). Each domain belongs to exactly one category.
- **FR-104**: The dataset's source and licence MUST be recorded next to the dataset in the
  repository. The dataset MUST be loaded by an idempotent schema change (applying it twice changes
  nothing the second time) that records the dataset version. There is no API to edit it; it
  changes only by release and migration (administrator editing, FR-084, is deferred with User
  Story 12).
- **FR-105**: The signed policy document MUST carry, for every category (allowed or blocked), that category's
  domains from the dataset version in force, each covering its subdomains, together with that
  dataset version, so the agent needs no separate download (US4.12).
- **FR-106**: A compiled policy document MUST be at most 1 MiB, the contract's limit, even when
  every category is blocked and the policy holds the maximum number of rules (FR-026), and MUST be
  compiled at most once per effective revision; later fetches of the same revision reuse it
  (US4.13).
- **FR-107**: A release that changes the classification dataset MUST, when its schema change runs
  (the app is stopped), raise the dataset version, raise by exactly one the effective revision of
  every ACTIVE device that has received a policy document, and leave REVOKED and REMOVED devices
  unchanged. Devices learn of the change through `sync_required` on their first heartbeat after
  the restart and then fetch: a device holds the new revision within one heartbeat interval
  (60 s ± 5 s) of its first successful contact after the restart, plus the fetch (on a
  successful connection or reconnection the agent resets its heartbeat backoff and sends a
  heartbeat at once); `policy.updated` is not used, because
  no connection is open during the migration. A device that has never received a document gets
  the new dataset on its first fetch. No request triggers it, so it MUST be recorded as a
  system change: one history record per affected child policy (the child policy of each child
  with at least one raised device) with action `DATASET_CHANGED`, the system as actor and no
  network address, as for FR-090 and FR-100 (constitution 1.1.0); it is
  never recorded as a parent change (US4.14). The record's origin (schema change revision and run
  timestamp) is stored and checked by the audit verification, and is not returned by the API. The
  mechanism serves migrations only.
- **FR-108**: Disagreeing rules MUST resolve in the contract's precedence order, carried in the
  signed document: `EXEMPTION` > `LOCK_COMMAND` > `SCHEDULE_OR_QUOTA` > `ALLOW_RULE` >
  `BLOCK_RULE` > `CATEGORY_BLOCK` > `DEFAULT_ALLOW` (US4.15). Time limits are absolute: a LOCK
  command, a restricted schedule slot and an exhausted quota lock the whole computer except the
  exempted resources, and allow and block rules apply only while use is permitted. While use is
  permitted, an allow rule beats every block rule that also matches, however specific; there is
  no specificity or hash-over-name tie-break. An exempted resource is never blocked (FR-038), and
  a parent's allow rule keeps winning over a category when a later dataset version adds its
  domain to a blocked category.

#### Exempted Resources (input FR-004, FR-006, FR-010)

- **FR-038**: System MUST maintain a set of permanently exempted educational and emergency resources
  (applications and domains) that no ordinary block rule, schedule restriction, quota lock, or lock
  command can override; conflicting rules MUST be reported to the parent and the exemption preserved.
  Every policy delivered to a device MUST carry the exemption set, so exemptions remain in force
  while the device is offline for any length of time and under every lock state. A rule that
  blocks an exempted resource exactly MUST be refused with 422 `EXEMPTION_CONFLICT`; a wider rule
  (for example a wildcard) that would also cover one MUST be accepted with the warning
  `EXEMPTION_PRESERVED`, and the exempted resource MUST stay reachable.
- **FR-110**: The policy view for parents and the child view MUST list the always-allowed
  (exempted) resources with their `label` and `purpose` (`PolicyView.exemptions`); the child view
  MUST show the same list as the parent's (US4.17).

#### Policy Versioning, Integrity, and Distribution (input FR-004, FR-007)

- **FR-039**: Every published policy MUST carry a version identifier that increases monotonically for
  its scope (child or device). A successful publication MUST return the new version and the
  resulting effective revision of each affected device.
- **FR-040**: Every published policy MUST carry integrity information that lets the agent detect any
  alteration, and its content MUST be serialized identically every time it is produced. The
  integrity information MUST be an Ed25519 signature over the canonical document, verifiable with
  the public key the device received at enrollment (Contract Pack v1); a document altered by even
  one byte MUST fail verification, and the agent then keeps its last valid policy.
- **FR-096**: While a device cannot reach the server, for any length of time, the agent MUST keep
  enforcing the last valid signed policy, with exempted resources always reachable; losing the
  network MUST NOT relax enforcement. The signed document carries no offline mode and no offline grace period
  (agent-sync-protocol §5 rule 5, §9).
- **FR-041**: A publication based on an outdated version MUST be refused as a conflict rather than
  overwrite a newer change: 409 `VERSION_CONFLICT`, with the current version in the first detail
  entry's context.
- **FR-042**: Where a child has both a child-level and a device-level policy, the device-level policy
  MUST govern that device (exempted resources always remain exempt).
- **FR-097**: Parents MUST be able to set and remove a device override. Each device MUST have an
  effective revision that only ever increases: every change that alters what the device must
  enforce (child policy publish, override set or removed, child time-zone change, exemption or
  classification change) MUST raise it. Removing an override MUST make the device fall back to the
  child policy with a strictly higher effective revision, and the agent MUST ignore a document
  whose revision is not higher than the one it holds.
- **FR-043**: System MUST accept a heartbeat from each authorized device every 60 seconds; each
  heartbeat MUST validate device identity, update connectivity status, receive reported usage and
  applied policy version, indicate whether policy synchronization is required, and return pending
  authorized commands and deletion instructions.
- **FR-098**: After a policy change commits, System MUST notify every affected ACTIVE device that
  holds a real-time connection with `policy.updated`, carrying only the new effective revision,
  never the policy; such a device MUST hold the new version within 60 seconds of publication
  (NFR-011). A device without a real-time connection learns of it from its next heartbeat
  (FR-043) and MUST hold the new version by the first heartbeat after publication plus the
  fetch. No notification MUST be sent to a device revoked before or concurrently with the
  change (revocation wins).
- **FR-099**: The real-time channel MUST accept a device only with a valid, unexpired device access
  credential presented in a request header, never in the URL. When a device is revoked or removed,
  System MUST close its open connection with code 4403 as soon as the revocation commits and refuse
  any reconnection (FR-022; completes US2.18).
- **FR-044**: Authorized devices MUST be able to retrieve their currently assigned policy; all other
  retrieval attempts MUST be denied. The retrieval MUST carry an entity tag, and a repeated request
  presenting the current tag MUST be answered 304 Not Modified. A revoked or removed device MUST be
  answered 403 `DEVICE_REVOKED`; a device MUST never obtain another child's or household's
  policy.

#### Device Connectivity and Status (input FR-008)

- **FR-045**: System MUST record each device's last successful heartbeat time, reported status,
  reported usage, and applied policy version.
- **FR-046**: System MUST classify a device as offline when no heartbeat has been received for 3
  consecutive intervals (180 seconds), and MUST mark last-known values of offline devices as stale.
- **FR-047**: Parents MUST be able to view the status of each of their devices.

#### Activity Events (input FR-009)

- **FR-048**: System MUST accept activity events only with the fields `ts`, `device_id`, `child_id`,
  `type`, `subject`, `duration_sec`, `policy_id`; any event containing another field MUST be
  rejected.
- **FR-049**: Event `type` MUST be one of: `app_start`, `app_stop`, `domain_query`, `blocked_app`,
  `blocked_domain`, `quota_warning`, `locked`, `unlock_request`, `override_granted`.
- **FR-050**: Event `subject` MUST be an application name or a permitted second-level domain
  representation; full URLs, paths, query strings, window titles, and free text MUST be rejected.
- **FR-051**: System MUST validate that the submitting device is enrolled for the event's child, that
  the timestamp is within tolerated bounds, that the duration is non-negative and plausible, and that
  the referenced policy applies to that child.
- **FR-052**: System MUST accept events in bounded batches and MUST record each event at most once
  regardless of how many times it or its batch is resubmitted.
- **FR-053**: System MUST accept delayed and out-of-order events, preserving their original
  timestamps, unless they fall within a deleted or expired period.
- **FR-053a**: For a batch containing both valid and invalid events, System MUST store the valid
  events, reject each invalid event individually, and return a per-event outcome with a reason code
  that discloses none of the rejected content; the whole batch MUST be refused only for batch-level
  problems (device authentication failure, batch exceeding the maximum size, malformed batch).
- **FR-054**: System MUST NOT acknowledge a batch as stored until it is durably stored.
- **FR-055**: System MUST NOT collect, store, log, or expose keystrokes, screenshots, screen
  recordings, full URLs, window titles, private messages, email contents, or document contents.
- **FR-111**: A rejected event MUST be reported only by its `event_id`, outcome and reason code;
  none of its keys or values (including a prohibited field's name) MUST appear in storage, in
  logs at any level, or in the response (US5.4, US5.8).
- **FR-112**: A stored event's `subject` MUST be encrypted at rest with the field-encryption key
  (AES-GCM), with a keyed index (HMAC) so reports group and rank in the database, and decrypted
  only in the application and only for the rows shown; events MUST be readable only by the parents
  of the child's household (and, with Story 11, by that child) (US5.11; FR-085 for
  administrators).
- **FR-113**: Activity events MUST NOT change screen-time usage, remaining quota, policy versions
  or effective revisions, and MUST NOT trigger a policy push; heartbeat usage stays the single
  source for screen time (US5.2, FR-093).
- **FR-114**: The event upload MUST enforce the contract's batch limits: more than 500 events or a
  body over 512 KiB is refused whole with 413 `BATCH_TOO_LARGE` (a body over the 1 MiB request
  limit with 413 `PAYLOAD_TOO_LARGE`, by the server or the proxy); an unparseable batch, or one
  with a missing or repeated `event_id`, with 422 `MALFORMED_BATCH`; a device over 30 batches per
  10 minutes gets 429 `RATE_LIMITED` with `Retry-After`; nothing is stored in these cases (US5.9,
  US5.10).

#### Remote Commands (input FR-010)

- **FR-056**: Parents MUST be able to issue Lock now, Unlock, and Grant 15 additional minutes commands
  to their own devices; System MUST reject commands to any other device.
- **FR-057**: Each command MUST record a unique identifier, target device, type, creation time,
  issuer, status, and expiry.
- **FR-058**: Commands MUST be delivered to connected devices through a real-time channel and MUST
  also be returned in heartbeat responses while pending.
- **FR-059**: Command status MUST progress through pending → delivered → acknowledged → executed, or
  end as failed or expired; a command MUST NOT be reported as executed without the agent's execution
  confirmation.
- **FR-060**: A command delivered more than once MUST be executed at most once.
- **FR-061**: Pending commands MUST survive backend restarts.
- **FR-062**: Lock and Unlock commands not executed within 10 minutes of creation, and Grant
  15 additional minutes commands not executed by the end of the child's local day (household time
  zone), MUST expire and MUST NOT be executed afterwards.

- **FR-115**: A new `LOCK` or `UNLOCK` MUST mark every earlier non-terminal `LOCK` or `UNLOCK`
  of the same device `SUPERSEDED` in the same transaction; `GRANT_EXTRA_TIME` MUST never
  supersede or be superseded. A `SUPERSEDED` or `EXPIRED` command MUST never be delivered again;
  a connected agent SHOULD be told with `command.cancelled` (best effort).
- **FR-116**: An executed `LOCK` MUST keep the whole computer locked except the exempted
  resources until an `UNLOCK` executes (FR-038, FR-108); an executed `UNLOCK` MUST remove only
  the command lock, never a schedule or quota restriction. The device read MUST keep showing the
  agent's reported state so the parent sees a remaining schedule or quota restriction.
- **FR-117**: An executed `GRANT_EXTRA_TIME` MUST add 15 minutes to that device's quota for the
  child's local day on which it executed, MUST end at local midnight, and MUST NOT allow use
  inside a restricted schedule slot. The device's remaining time MUST include executed grants;
  a grant counts once, however often it is delivered or reported.
- **FR-118**: Issuing MUST be limited to 10 commands per device per minute (429 `RATE_LIMITED`
  with `Retry-After`; Contract Pack v1.5.0); there is no daily cap on `GRANT_EXTRA_TIME`. A
  REVOKED or REMOVED device MUST be refused with 409 `CONFLICT`; another household's device, or
  one of a deleted child, with 404. Ownership is checked before the rate limit, so another
  household's device is always 404, never 429. A refused request (404, 409, 422, 503) MUST create
  nothing and, like an idempotent replay, MUST NOT count toward the 10 per minute.
- **FR-119**: When a device is revoked or removed, its non-terminal commands MUST end `EXPIRED`
  in the same transaction and MUST never be delivered; the record MUST state that origin (device
  revoke or removal) so it is distinguishable from a natural expiry.
- **FR-120**: A command's status MUST only move forward (FR-059, plus `SUPERSEDED`); a terminal
  status MUST NOT change, and a repeated acknowledgement or result MUST return the current status
  without changing it. A result for an `EXPIRED` command MUST NOT be applied and MUST be logged
  as a security event. A `FAILED` result MUST carry only one of the contract's failure codes; no
  free text from the agent is accepted, stored or logged. The time of delivery, acknowledgement
  and completion MUST be recorded.
- **FR-121**: Each issued command MUST be audited with actor PARENT and the client IP (FR-073a);
  without a client IP the request MUST be refused with 503 `CLIENT_ADDRESS_UNAVAILABLE` and
  nothing created. Nothing sent to the device or the child view MUST identify the issuing parent,
  their address or the audit record.

#### Child Requests (input FR-011)

- **FR-063**: An authorized child view MUST be able to submit requests of type "additional screen
  time", "incorrectly blocked website" (identifying the website), or "incorrectly blocked
  application" (identified by its executable file name, lower case, per the FR-101 rule; the server
  never rewrites it); the request's device is the child view's own device.
- **FR-064**: Each request MUST record its child, parent, type, submission time, status, and — once
  resolved — the decision, deciding parent, and decision time.
- **FR-064a**: A pending request MUST expire 30 days after submission. An expired request is
  final, MUST NOT be approved or rejected, and MUST be shown to the child as expired. Expiry and
  approval of the same request MUST NOT both succeed.
- **FR-065**: Parents MUST be able to list each child's requests, pending and resolved or expired,
  filtered by status, newest first and paginated, and approve or reject each pending one; a
  resolved or expired request MUST NOT be resolved again.
- **FR-066**: Approving an additional-screen-time request MUST issue a Grant 15 additional minutes
  command (FR-056–FR-062, same lifecycle and expiry) to the device the request was submitted from,
  in the same transaction as the approval, exactly once per request, with origin `CHILD_REQUEST`
  and the request's identifier; the amount is fixed and neither the child nor the parent chooses
  another amount. If that device is no longer active, the approval MUST be refused with a conflict
  error and the request MUST remain pending. Approving a blocked-website request MUST record the
  decision only and MUST NOT change any policy; the parent may add an allow rule through the
  normal, audited policy change.
- **FR-067**: The decision MUST be made available to the child: the child MUST be able to list
  their own requests with status, decision time, the parent's note and the status of any grant,
  and MUST NOT see another child's requests.
- **FR-133**: A device MUST NOT have more than 3 pending requests of one type; a further one MUST be
  refused with a conflict error and record nothing. Submissions MUST accept an idempotency key
  (NFR-016); no other rate limit applies.
- **FR-134**: A request MUST hold no free text from the child. For a blocked-website request the
  server MUST store and return only the registrable domain of the submitted host, and MUST refuse
  a host that is invalid for other domain inputs or has no registrable domain.
- **FR-135**: Each approval and rejection MUST be audited as a household audit record with the
  client IP, and refused without one with nothing changed (FR-073a). The parent MAY add a note of
  1 – 200 characters under the character rules of policy rule reasons; it is shown to the child.
- **FR-136**: Request expiry (FR-064a) MUST run as a `SYSTEM` job that records its origin; no
  change caused by a request is recorded as `SYSTEM`.
- **FR-137**: A child deletion MUST delete all of the child's requests (FR-079a); an
  activity-data deletion MUST NOT delete requests; resolved and expired requests MUST be deleted
  90 days after their resolution or expiry (FR-078).

#### Reporting — day status and time zones (input FR-068)

- **FR-138**: A day in a report range carries status `UNAVAILABLE` when either of the following
  applies: (a) `DELETED` — any second of the day (in the child's time zone) overlaps the range of
  any accepted deletion request's tombstone, whether or not the server purge or the devices have
  finished (a partly-deleted day is unavailable as a whole); (b) `RETENTION` — the day starts
  (first second, child's time zone) more than 90 days before today in the child's time zone.
  `RETENTION` MUST win when both conditions apply. Unavailable days MUST contribute nothing to screen time, top-application
  totals, top-domain totals, or blocked counts, and MUST appear in the report with their status and
  reason so that clients can distinguish gaps from quiet days.
- **FR-139**: All date bucketing MUST use the child's IANA time zone, applied DST-correctly. Week
  rows in the weekly screen-time report cover Monday–Sunday; partial weeks at the range boundaries
  are included; each week row MUST carry its Monday's local date and the count of days within the
  requested range (`days_in_range`). If the child's time zone has changed, days MUST be bucketed
  using the time zone that was in effect when each event was recorded (the zone stored with the
  child's profile at that time).
- **FR-140**: Top-10 application rows MUST be derived from app_stop events only (summed
  `duration_sec`). Launch counts MUST be derived from app_start events for the same application
  over the same range. Ties in summed duration MUST be broken alphabetically by application name
  (ascending, Unicode code-point order, case-insensitive).
- **FR-141**: Reading any report MUST NOT create an audit record, security event, or any database
  write. Subject values and domain names MUST NOT appear in operational log output on the reporting
  path; only the top-N application names and domain strings are decrypted from the blind index and
  returned, and they MUST NOT be logged.
- **FR-142**: A parent MAY access reports only for children of their own household; a request for
  another household's child MUST return 404 with nothing revealed. A child MUST access only their
  own reports; the child-view auth token is scoped to self, so no ownership check beyond token
  validation is needed. An administrator MUST receive 403 on every report route. A `device_id`
  filter that does not belong to the requested child MUST return 404. A date range that ends before
  it starts or exceeds 92 days (counting both endpoints inclusively) MUST return 422.

#### Reporting (input FR-012)

- **FR-068**: The system MUST provide four reports per authorized child: (a) daily and weekly
  screen-time usage, derived from device-reported per-device daily usage (FR-028), shown per device
  and as a labelled sum; (b) top 10 applications by summed running time (app_stop event durations),
  with per-application launch counts (app_start event count) and the metric label
  `APPLICATION_RUNNING_TIME_SEC`; (c) top 10 domains by query count, ranked by count with the
  metric label `DNS_LOOKUP_COUNT`; (d) blocked event counts per day (blocked_app and blocked_domain
  event types only). Application durations MUST NOT be presented as screen time. Quota_sec is null
  for every row not covering today (no quota history). Child request history is not part of these
  reports.
- **FR-069**: Reports MUST be filterable by authorized child, by device, and by a date range.
  Each report is returned whole (bounded by the range ≤ 92 days and the top-10 caps for
  application and domain reports); the range end MUST NOT precede the start; the range MUST NOT
  exceed 92 days, counting both endpoints inclusively (`from` and `to` inclusive, so the maximum
  span is 92 local days). No pagination is required.
- **FR-070**: Reports MUST be computed only from stored, non-deleted, deduplicated events and usage
  rows. Every calendar day in the range carries a status: `DATA` (at least one accepted event or
  usage row for that day), `EMPTY` (the day is in range, all data for it is valid, but nothing was
  recorded), or `UNAVAILABLE` (see FR-138). Unavailable days MUST contribute nothing to any
  figure.
- **FR-071**: Top domains MUST be ranked by query count and presented as counts, never as time
  spent. Ties among domains with equal counts MUST be broken by alphabetical order of the
  registrable domain (ascending, Unicode code-point order).
- **FR-072**: A child MUST be able to see, for themselves, the same activity information that their
  parent can see (the four reports above), through one shared code path that the parent calls
  scoped to a child and the child calls scoped to themselves. In addition, the child MUST be able
  to view today's quota, any granted extra time, used seconds and remaining seconds per own ACTIVE
  device via `GET /child-view/screen-time` (FR-028, closing the US9 gap).

#### Audit and Policy History (input FR-013)

- **FR-073**: Every policy creation and modification MUST produce an audit record with actor,
  timestamp, source network address, previous value, and new value, saved together with the change.
  When a change is caused by a user's request (including the default policy created together with a
  child profile), the actor MUST be that user and the source network address MUST be the
  request's. A network address MUST never be invented. An administrator change to the domain
  classification dataset or the exempted resources that changes a household's effective policy MUST
  produce exactly one history record per affected household. The record carries the administrator
  as actor, the source network address, the time, the affected policy revisions, and the change
  details. It is saved together with the change. *(This administrator part is deferred with User
  Story 12, out of v1 scope; in v1 the dataset changes only by release and migration, FR-107.)*
- **FR-073a**: Every change to a parent account (provisioning, temporary-password reset, password
  change, profile update) and every creation, update, and deletion of a child profile MUST produce
  an audit record with actor, timestamp, source network address, previous value, and new value,
  saved together with the change. Personal fields (email address, display names) and every
  child-profile field (display name, age band, time zone) MUST be recorded only as "changed", never
  with their values, so that no child data survives a child deletion in audit records; secrets MUST
  never be recorded (FR-077). The record of a child deletion MUST contain identifiers only.
  Household audit records MUST be viewable only by the parent of that household (the contract has
  no such parent route in v1, so read access is not built; User Story 7); child-view identities
  and administrators MUST NOT see them.
- **FR-100**: Every child-policy publish and every device-override set or removal MUST produce an
  audit record with actor, time, source network address, child, device (for overrides), and
  previous and new values, audited per the existing audit design (data-model.md). A policy change
  whose request has no resolvable client address MUST be refused with 503
  `CLIENT_ADDRESS_UNAVAILABLE` and nothing stored (R-14). Only a change with no triggering request
  (the backfill of FR-090) MAY be recorded with the system as actor and no address, and it MUST
  record its origin instead (migration revision or job name, plus the run timestamp; constitution
  1.1.0).
- **FR-074**: Audit records MUST NOT be modifiable or deletable through any system function.
- **FR-075**: Parents MUST be able to review the policy history of their children (FR-122);
  children MUST be able to review the history of policies that apply to them, with the same
  records and content the parent sees, including source network addresses (FR-123; changed on
  2026-12-13, brief F4 + NT5), administrator identities anonymized; all others MUST be denied.
- **FR-076**: Security-relevant events (sign-ins, lockouts, enrollments, revocations, denied access)
  MUST be recorded separately from activity events and from policy audit records (minimum set in
  FR-124).
- **FR-076a**: Policy audit records MUST be retained for as long as the owning parent account exists
  and deleted together with it; security events MUST be automatically deleted 1 year after they
  occur (FR-125). Neither is subject to the 90-day activity retention, and the parent's
  activity-data deletion requests (FR-079) MUST NOT delete them.
- **FR-077**: Audit and security records MUST NOT contain passwords, credentials, or prohibited
  surveillance data.
- **FR-122**: A parent MUST be able to list one child's policy history: every record of that
  child's policy and of every override of that child's devices (including devices since revoked
  or removed), newest first, in cursor pages, optionally filtered to one device of that child.
  Each record shows the action, actor role, actor id, time, source address, policy version and
  previous and new values; a `SYSTEM` record has no actor id and no source address. Another
  household's child, or a device that is not that child's, MUST be refused with 404; an
  administrator session with 403; a child-view token with 401 (Contract Pack v1.6.0
  `listPolicyHistory`).
- **FR-123**: The child view's policy history MUST return the same records, in the same order,
  with the same content as the parent's history of that child without a device filter,
  including each record's source address; only an administrator actor's id is anonymized
  (FR-075). It MUST return only that child's records (Contract Pack v1.6.0
  `childViewPolicyHistory`).
- **FR-124**: At least these occurrences MUST be recorded as security events: a failed sign-in
  (also for an unknown e-mail address, which MUST NOT be stored), an account lockout, a parent's
  revocation or removal of a device (`DEVICE_REVOKED`, `DEVICE_REMOVED`), a refresh-token reuse, and a late command result (FR-120). Each records
  the time, the event type, the user or device id when known, the source address (encrypted) and
  a reason code, and nothing else. Security events MUST never be shown in the child view; v1 has
  no read route for them.
- **FR-125**: A `SYSTEM` job MUST delete security events older than 1 year, at least once a day,
  recording its origin and logging only its run time and the number deleted. Retention and purge
  jobs MUST NOT delete policy audit records.

#### Data Retention and Deletion (input FR-014)

- **FR-078**: System MUST automatically delete activity events and per-device daily usage older than
  90 days; terminal remote commands, resolved or expired child requests, and deletion-request metadata MUST be
  deleted 90 days after reaching a terminal state, and administrative audit records after 365 days
  *(the administrative part is deferred with User Story 12, together with the administrator
  audit-chain verifier, which must define how a chain whose oldest records were deleted by
  retention is verified; decided 2026-12-13. No administrative record reaches 365 days before
  December 2027.)*
- **FR-079**: Parents MUST be able to request deletion of a child's activity data (all, or a date
  range); only the owning parent may do so.
- **FR-079a**: Parents MUST be able to delete a child profile they own. Deletion MUST delete the
  profile and all of the child's server-side data (policies, activity events, daily usage, child
  requests, remote commands) and create a deletion instruction for each of the child's devices
  (tracked and confirmed as in FR-080 and FR-081). From the moment of deletion, each of the
  child's devices MUST be refused every request except receiving and confirming its deletion
  instruction, and MUST be revoked when it confirms or 30 days after the deletion, whichever comes
  first (FR-022 then applies in full). The child-deletion instruction MUST tell the agent that the
  whole child is deleted, so that the agent stops enforcing policy and stops recording events on
  receiving it. An agent that receives a deletion scope it does not recognize MUST treat it as a
  child deletion (fail-safe). An agent that receives a revoked response (including a device that stayed offline
  for more than 30 days) MUST wipe its local cache; the agent-sync protocol defines both
  obligations. Deletion MUST keep tombstones so that no data for the deleted child is accepted or
  restored afterwards (FR-082).
  The child MUST disappear from every parent and child view as soon as the deletion is accepted.
  The deletion is audited under FR-073a. Policy audit records for the deleted child follow FR-076a
  retention.
- **FR-080**: On a deletion request, System MUST delete the applicable server-side activity events and
  daily usage history and create a deletion instruction for each associated device, delivered immediately to connected
  devices and on reconnection to offline ones.
- **FR-081**: System MUST track per-device confirmation of each deletion instruction and show the
  parent which devices have not yet confirmed.
- **FR-082**: System MUST discard any later-arriving event whose timestamp falls within a deleted
  range or outside the 90-day retention window, and any later usage report for a past day covered by
  a deletion. Records that prevent restoration MUST be kept until the 90-day retention window alone
  guarantees it. Restoring from a backup MUST re-apply every deletion and purge made after the backup
  was taken before service resumes.
- **FR-083**: System MUST maintain documentation (privacy notice) listing every collected data field,
  its purpose, retention period, and who may view it.

- **FR-126**: An activity-data deletion request (FR-079) MUST be audited with the client IP as a
  household audit entry `ACTIVITY_DELETION_REQUESTED`, holding identifiers and the requested range
  only, saved together with the request (FR-073a). A request with no resolvable client IP MUST be
  refused with 503 `CLIENT_ADDRESS_UNAVAILABLE`, and nothing deleted or created (Contract Pack
  v1.7.0).
- **FR-127**: For an activity-data deletion, usage reports for the child's local day that contains
  the range's end MUST be accepted only while that date is still today in the child's time zone
  (enforcement state); when that date ends, its usage MUST be deleted and every later report for
  it discarded. The usage of every other local day that intersects the range MUST be deleted at
  once (FR-080), and later reports for those days discarded (FR-082). Events in a deleted range MUST be
  answered `DISCARDED` with reason `DELETED_RANGE`. A child deletion MUST delete all of the child's
  usage, today's included (FR-079a).
- **FR-128**: The same deletion request repeated with the same `Idempotency-Key` MUST return the
  same request and create nothing (R-31). A device that is revoked or removed when the request is
  created, or before it confirms, MUST have its instruction `UNCONFIRMABLE`. A child deletion MUST
  cover the child's earlier activity deletions; their instructions MUST stay deliverable and
  confirmable in deletion-only mode. The parent MUST be able to read a deletion request, with its
  server-side status and per-device confirmations, by its id, also after the child was deleted
  (FR-081).
- **FR-129**: Every deletion (FR-079, FR-079a) MUST be appended, durably and before the request is
  answered, to a deletion journal kept outside the database file and holding identifiers, ranges
  and timestamps only. At every start, before reporting ready, the system MUST re-apply the journal
  idempotently; the service MUST never report ready until the replay is done: no connection is
  accepted, or readiness answers 503 (FR-082). The journal MUST cover the
  oldest backup that can be restored, or the start MUST refuse, with a clear error, a database
  older than the journal covers.
- **FR-130**: A `SYSTEM` job MUST revoke each device of a deleted child that has not confirmed
  within 30 days of the deletion, record its origin, and log only its run time and counts; the
  child's remaining record MUST be deleted once every device of the child is revoked or removed
  (FR-079a).
- **FR-131**: After a child deletion, the child's policy and household audit records MUST be kept
  (FR-076a) with both chains verifying unchanged, and no audit record or security event MUST hold
  the child's display name, age band or time zone (FR-073a, FR-077); security events follow their
  1-year retention (FR-125).
- **FR-132**: An automated check MUST fail when a stored column of the database schema is missing
  from the privacy notice (FR-083). The notice MUST state the deletion-day usage exception
  (FR-127), that rule reasons stay in the policy history for the account's life (FR-076a), and what
  the deletion journal holds and how long (FR-129).

#### Administration (input §3 Administrator)

- **FR-084** *(deferred with User Story 12, out of v1 scope)*: Administrators MUST be able to
  provision parent accounts (FR-010), manage the domain classification dataset and the set of
  permanently exempted resources, and view operational health; these changes MUST be audited.
  Provisioning is delivered by User Story 1 (FR-010) and health by FR-086; the dataset and
  exemption management is not built in v1.
- **FR-085**: Administrators MUST NOT be able to read children's profiles, activity data, reports,
  requests, or issue commands; no role may bypass child privacy restrictions.
- **FR-086**: System MUST provide a health check that reveals no credentials, stored data, or
  sensitive infrastructure details.
- **FR-087** *(deferred with User Story 12, out of v1 scope)*: Administrators MUST be able to disable and re-enable a parent account. Disabling MUST
  end all of the parent's sessions and refuse sign-in, pairing-code generation, and every parent
  action; the household's enrolled devices MUST keep authenticating and enforcing their policies.
  Both actions MUST be recorded in the administrative audit trail.
- **FR-088** *(deferred with User Story 12, out of v1 scope)*: Administrators MUST be able to purge a disabled parent account; purging an active
  account MUST be refused. A purge MUST irreversibly delete the account and all household data
  (children, devices, credentials, policies and policy history, activity data, usage, requests,
  commands, deletion records), revoke all household device credentials immediately, remove the
  account link from retained security events, and be recorded in the administrative audit trail.
  At no point may the administrator view household content.

### Non-Functional Requirements

#### Security

- **NFR-001**: All communication between agents, clients, and the backend MUST be encrypted in
  transit using TLS 1.2 or higher.
- **NFR-002**: The agent-server protocol MUST document certificate pinning requirements for agents.
- **NFR-003**: Passwords MUST be stored only as Argon2id (or scrypt) hashes. Session and device
  tokens MUST be random, high-entropy values stored only as cryptographic hashes. Sensitive stored
  fields (email addresses, display names, source network addresses) MUST be encrypted at rest with
  AES-GCM, using keys supplied by the deployment environment and never stored in the source code or
  the database.
- **NFR-004**: Error responses MUST NOT reveal internal details, stored data of other households, or
  whether a resource belonging to another household exists.
- **NFR-005**: Operational logs MUST NOT contain passwords, tokens, session identifiers, keys, or
  prohibited surveillance data. Operational logs MUST NOT contain public, private-network, or
  link-local client IP addresses; loopback and unspecified server bind addresses MAY appear. This
  does not apply to authorized security audit records, which keep their encrypted source IP under
  their own access controls.

#### Privacy

- **NFR-006**: Activity data MUST NOT be transmitted to any third-party service.
- **NFR-007**: The system MUST NOT offer any hidden or covert monitoring capability; every category
  of data collected about a child MUST be visible to that child.

#### Reliability

- **NFR-008**: Agents with intermittent connectivity MUST be able to resume synchronization of
  events, policies, commands, and deletion instructions without data loss or duplication.
- **NFR-009**: Pending commands and pending deletion instructions MUST survive backend restarts.
- **NFR-010**: Operations changing several related records (e.g., policy + audit record, enrollment
  + code consumption) MUST either fully succeed or have no effect.

#### Performance

- **NFR-011**: Published policies MUST become effective on connected devices within 60 seconds.
- **NFR-012**: Emergency commands MUST execute on connected devices within 5 seconds under normal
  connected conditions.
- **NFR-013**: Event batches MUST have a bounded maximum size and report lists a bounded maximum page
  size, documented in the agent-server protocol and API documentation.

#### Maintainability and Traceability

- **NFR-014**: Every functional requirement MUST be traceable to at least one acceptance test.
- **NFR-015**: System behavior, the agent-server protocol, and all external contracts MUST be
  documented; mandatory requirements take priority over optional enhancements.
- **NFR-016**: Every operation the system declares safe to retry MUST produce at most one effect
  per retry key, and this guarantee MUST survive a backend restart.

### Requirement-to-Acceptance Traceability

Scenario references are `US<story>.<scenario>`. Test locations are mapped in
[plan.md § Requirement traceability](./plan.md#requirement-traceability-fr--primary-test-location).

| Requirements | Acceptance scenarios |
|---|---|
| FR-001 | US1.7, US1.8 |
| FR-005 | US1.7, US1.12 |
| FR-006 | US1.12 |
| FR-006a | US1.13 |
| FR-002 | US1.5 |
| FR-003 | US1.9, US1.10 |
| FR-004 | US1.11, US2.8 |
| FR-007 | US1.14 |
| FR-008 | US1.20, US10.11, US12.3 |
| FR-009 | US1.19, US10.11 |
| FR-010 | US1.1, US1.2, US1.3, US1.4, US12.1; disabling and re-enabling accounts: US12.5 (FR-087) |
| FR-011 | US3.23, US10.10, US10.11 |
| FR-012 | US1.15, US1.17, US1.18, US1.19 |
| FR-013 | US1.15, US1.16 |
| NFR-003 | US1.6, US1.22, US2.22 |
| FR-014 | US2.15 |
| FR-015, FR-042 | US3.8 |
| FR-016, FR-016a | US2.1, US2.2, US2.3, US2.4, US2.7, US2.26 |
| FR-017 | US2.6 |
| FR-018 | US2.6, US2.9 |
| FR-019 | US2.5, US2.9, US2.15 |
| FR-020 | US2.10 – US2.14, US2.24 |
| FR-021 | US2.15 – US2.20, US2.25 |
| FR-021a | US2.19, US2.27 |
| FR-022 | US2.18, US2.19, US2.27, US3.12, US3.15 |
| FR-022a | US2.21, US2.23 |
| FR-023, FR-026 | US3.3, US3.4 |
| FR-089 | US3.1 |
| FR-090 | US3.2 |
| FR-024 | US3.3, US3.4 |
| FR-025 | US3.3 |
| FR-091 | US3.3 |
| FR-092 | US3.6 |
| FR-027 | US3.17, US9.3 |
| FR-028 | US3.17, US9.1, US9.3 |
| FR-093 | US3.17 |
| FR-094 | US3.18 |
| FR-095 | US3.19 |
| FR-026, FR-029, FR-031 | US3.3, US4.1 (regression, completed by Story 3) |
| FR-026, FR-030 | US3.4, US4.2 (regression, completed by Story 3) |
| FR-026, FR-032, FR-037 | US3.3, US4.3 (regression, completed by Story 3) |
| FR-034, FR-036 | US3.1, US3.2, US4.4 (regression, completed by Story 3) |
| FR-038 | US3.7, US4.5 (regression, completed by Story 3), US6.19 |
| FR-033, FR-035 | US4.10 |
| FR-101 | US4.6, US4.7 |
| FR-102 | US4.8, US4.9 |
| FR-103 | US4.10 |
| FR-104 | US4.11 |
| FR-105 | US4.12 |
| FR-106 | US4.13 |
| FR-107 | US4.14 |
| FR-108 | US4.15 |
| FR-109 | US4.16 |
| FR-110 | US4.17 |
| FR-039 | US3.3, US3.8, US3.9 |
| FR-040 | US3.10, US3.11 |
| FR-096 | US3.20 |
| FR-041 | US3.5 |
| FR-097 | US3.8, US3.9 |
| FR-043 | US3.14, US3.17 |
| FR-098 | US3.13, US3.14 |
| FR-099 | US3.15, US3.16 |
| FR-044 | US3.10, US3.12 |
| FR-045, FR-047 | US9.1 |
| FR-046 | US9.2 |
| FR-048, FR-055 | US5.4 |
| FR-049, FR-050 | US5.5 |
| FR-051 | US5.3, US5.6, US5.7 |
| FR-052, FR-054 | US5.1, US5.2 |
| FR-053 | US5.3 |
| FR-053a | US5.8 |
| FR-078 (events) | US5.12 |
| FR-111 | US5.4, US5.8 |
| FR-112 | US5.11 |
| FR-113 | US5.2 |
| FR-114 | US5.9, US5.10 |
| FR-056 | US6.1, US6.2, US6.7 |
| FR-057, FR-059 | US6.1, US6.8, US6.9, US6.11 |
| FR-058, FR-061 | US6.13 |
| FR-062 | US6.14 |
| FR-060 | US6.6, US6.12 |
| FR-078 (commands) | US6.20 |
| FR-115 | US6.15 |
| FR-116 | US6.16, US6.17, US6.19 |
| FR-117 | US6.18 |
| FR-118 | US6.2, US6.5 |
| FR-119 | US6.3 |
| FR-120 | US6.9, US6.10, US6.12, US6.14 |
| FR-121 | US6.4 |
| FR-063, FR-064 | US10.1, US10.2, US10.4 |
| FR-064a | US10.12 |
| FR-065 | US10.4, US10.7, US10.9 |
| FR-066 | US10.5, US10.6, US10.8 |
| FR-067 | US10.4, US10.10 |
| FR-133 | US10.3 |
| FR-134 | US10.2 |
| FR-135 | US10.4 |
| FR-136 | US10.12 |
| FR-137 | US10.13 |
| FR-068, FR-070, FR-140 | US11.1 |
| FR-072 | US11.2, US11.7 |
| FR-071 | US11.3 |
| FR-069, FR-142 | US11.4 |
| FR-138, FR-070 | US11.5, US11.6 |
| FR-139 | US11.8 |
| FR-141 | SC-042 |
| FR-073 | US7.1, US7.5, US3.1, US3.21 |
| FR-073a | US1.21, US8.10 |
| FR-100 | US3.2, US3.21, US3.22 |
| FR-074 | US7.6 |
| FR-075 | US3.23, US7.1, US7.3, US7.4 |
| FR-076, FR-077 | US7.7, US7.8 |
| FR-076a | US7.9, US7.10 |
| FR-122 | US7.1, US7.2, US7.3 |
| FR-123 | US7.4, US3.23 |
| FR-124 | US7.7, US7.8 |
| FR-125 | US7.9, US7.10 |
| FR-078 | US8.1 (administrative audit part deferred with User Story 12) |
| FR-079 | US8.2, US8.3 |
| FR-079a | US8.10, US8.11 |
| FR-080 | US8.2, US8.5 |
| FR-081 | US8.6, US8.14 |
| FR-082 | US8.7, US8.8, US8.9 |
| FR-083 | US8.15 |
| FR-126 | US8.3 |
| FR-127 | US8.2, US8.7, US8.8 |
| FR-128 | US8.4, US8.5, US8.6, US8.12, US8.14 |
| FR-129 | US8.9 |
| FR-130 | US8.11 |
| FR-131 | US8.13 |
| FR-132 | US8.15 |
| FR-084 | US12.1, US12.2 |
| FR-085 | US12.3 |
| FR-086 | US12.4 |
| FR-087 | US12.5 |
| FR-088 | US12.6, US12.7 |

### Key Entities *(include if feature involves data)*

- **User**: Any human identity that can authenticate; has exactly one role (`parent`, `child-view`,
  or `admin`).
- **Parent**: A User who owns a household; owns zero or more Children, their Devices, Policies, and
  Data Deletion Requests; issues Remote Commands and decides Child Requests.
- **Child**: A minimal profile (display name, age band, time zone) owned by one Parent; has zero or
  more Devices, one child-level Policy, Activity Events, and Child Requests; the child reaches the
  child view through any of their enrolled Devices.
- **Device**: A Windows computer enrolled for exactly one Child; has an identity and fingerprint,
  an enrollment consent record (given at code request), an enrollment time, Device Credentials, connectivity status, last heartbeat, applied policy
  version, and optionally a device-level Policy. A device identity is never reactivated.
- **Enrollment Code**: An eight-character, single-use pairing code bound to one Parent and one
  Child, valid for 10 minutes; records when consent was given; at most 3 unused per Parent;
  consumed by exactly one Device enrollment, or revoked.
- **Session**: A parent's authenticated session; expires after 30 minutes idle or 12 hours after
  sign-in, whichever comes first; can be invalidated.
  (Child-view access is authenticated by the enrolled Device's credentials, not by a Session.)
- **Device Credential**: Short-lived (15-minute) access credential plus refresh credential bound to
  one Device; revocable.
- **Policy**: The rules applying to a Child (or one Device): Screen-Time Quota, Weekly Schedule,
  Application Rules, Domain Rules, category settings, SafeSearch setting; has a sequence of Policy
  Versions. Every Child has exactly one child-level Policy, created with the Child (default
  version 1).
- **Policy Version**: An immutable, published snapshot of a Policy with a monotonically increasing
  version number and integrity information.
- **Device Override**: A device-level Policy for one Device of the Child; while it exists it governs
  that Device instead of the child-level Policy. Removing it ends it; it is never reused.
- **Effective Device Policy**: For each Device, which Policy version governs it, its effective
  revision (only ever increases), and the signed document delivered to it.
- **Weekly Schedule**: A 7 × 48 matrix of half-hour slots marked permitted or restricted.
- **Screen-Time Quota**: Weekday and weekend daily allowances applied separately to each Device, warning thresholds (10/5/1 min), and a
  60-second grace period.
- **Application Rule**: Allow or block entry identified by executable name or SHA-256 hash, with a
  human-readable reason.
- **Domain Rule**: Allow or block entry for a domain, optionally including subdomains, with a reason.
- **Domain Category** (`domain_categories`): One of six categories; parents allow or block each.
- **Domain Classification** (`domain_classifications`): The shipped classification dataset: a
  normalised domain and its one category; covers the domain's subdomains; carries its source and
  licence (recorded with the dataset) and belongs to one dataset version.
- **Exempted Resource** (`exempted_resources`): An educational or emergency application or domain
  that no ordinary restriction can block; has a human-readable label and purpose, shown to parents
  and children.
- **System Revisions** (`system_revisions`): The dataset versions of the classification dataset
  and of the exempted resources; raising one raises every ACTIVE device's effective revision.
- **Activity Event**: A permitted metadata record with exactly `ts`, `device_id`, `child_id`, `type`,
  `subject`, `duration_sec`, `policy_id`; retained for at most 90 days. Deduplication metadata is
  kept separately from the event content.
- **Remote Command**: `LOCK`, `UNLOCK` or `GRANT_EXTRA_TIME` (15 minutes) from a Parent (or, in
  User Story 10, an approved Child Request) to one Device: identifier, per-device sequence number,
  type, origin, status (`PENDING`, `DELIVERED`, `ACKNOWLEDGED`, `EXECUTED`, `FAILED`, `EXPIRED`,
  `SUPERSEDED`), creation and expiry times, the time of delivery, acknowledgement and completion,
  and a failure code for `FAILED`. There is no separate status history: the step times are the
  history, and the issue is a household audit record. Deleted 90 days after a terminal status.
- **Child Request**: Additional-time or blocked-website request from a Child (through the child
  view of one enrolled Device) to their Parent: child, device, type, for a blocked-website request
  the registrable domain only (no free text), status (`PENDING`, `APPROVED`, `REJECTED`,
  `EXPIRED`), submission time, and once resolved the deciding parent, the decision time (for
  `EXPIRED`, the expiry time) and the parent's optional note. An approved additional-time request
  links to exactly one 15-minute grant command. Deleted with the child, kept by an activity-data
  deletion, and deleted 90 days after resolution or expiry.
- **Audit Record**: Immutable record of a policy (or administrative) change: actor, time, source
  address, previous and new value; linked to the affected Policy. A child's policy records are
  shown to the parent and, with the same content, to the child (FR-123).
- **Security Event**: Record of a security-relevant occurrence (sign-in, lockout, revocation,
  refresh-token reuse, late command result, denied access): time, type, user or device id when
  known, encrypted source address, reason code. Kept separately from audit records and activity
  events, append-only, no hash chain, deleted 1 year after it occurred; never shown to the child,
  no read route in v1.
- **Device Daily Usage** (usage day): Device-reported screen time for one Device and one local date
  in the Child's time zone, reported by heartbeat or backfill and only ever raised; the source of
  screen-time reports and remaining time; retained 90 days and covered by deletion.
- **Deletion Request** (Data Deletion Request): A Parent's request to delete a Child's activity
  data (all, or a range) or the whole Child; tracks server-side completion and, per Device, the
  confirmation of its Deletion Instruction. The parent reads it by its id, also after a child
  deletion; kept 90 days after every instruction reached a final state.
- **Deletion Instruction**: One per Device of the Child and Deletion Request, scope `ACTIVITY`
  or `CHILD`; delivered over the WebSocket or in the heartbeat and re-sent until the agent confirms
  it deleted its cached copy; `PENDING`, `DELIVERED`, `CONFIRMED`, or `UNCONFIRMABLE` for a device
  revoked or removed first.
- **Deletion Watermark** (tombstone): The Child and the deleted range (from the beginning, or a
  start, up to an end; an "all" request ends at the request time). Events and usage of past days
  in it are discarded when they arrive late; it outlives the request and the child, and is deleted
  once its end is more than 90 days ago.
- **Deletion Journal**: An append-only record of every deletion (only entries older than 30 days are pruned), outside the database file,
  holding identifiers, ranges and timestamps only; re-applied at every start before readiness, so
  a restored backup never serves deleted data; it covers the oldest restorable backup.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In the authorization acceptance suite, 100% of attempts by one household (or an
  administrator) to read or change another household's children, devices, policies, reports,
  requests, or audit records are denied.
- **SC-002**: (a) *Backend*: a valid pairing code enrolls a device at any point within its
  10-minute validity, and 100% of expired or reused codes are rejected. (b) *External, validated
  with the client applications*: a parent completes pairing in under 3 minutes of hands-on time.
  Part (b) depends on the Dashboard and agent user interfaces and is tracked as an external
  acceptance item.
- **SC-003**: In 20 consecutive trials with a connected agent, every published policy is in effect on
  the device within 60 seconds of publication.
- **SC-004**: In 20 consecutive trials per command type (`LOCK`, `UNLOCK`, `GRANT_EXTRA_TIME`)
  with a connected agent under normal conditions, the time from issuing to `EXECUTED` has a p95
  of at most 5 seconds (revised 2026-12-13, US6).
- **SC-005**: Re-submitting any previously accepted event batch up to 10 times produces zero
  additional activity records and zero change in reported usage. (For events, SC-024 supersedes
  it: any number of replays, in any order.)
- **SC-006**: For any child and period, the parent's and the child's reports show identical figures (see SC-041 for the byte-for-byte test criterion).
- **SC-007**: 100% of policy changes made during acceptance testing have an audit record containing
  all five required fields.
- **SC-008**: After the retention process runs, zero activity records older than 90 days remain.
- **SC-008a**: After the retention process runs, zero security events older than 1 year remain,
  and all policy audit records of existing accounts remain intact.
- **SC-009**: Replaying events for a deleted or expired period restores zero records.
- **SC-010**: 100% of submitted events containing a field outside the permitted seven, or a subject
  that is a full URL or free text, are rejected and none of their content is found in storage or
  logs.
- **SC-011**: A child can submit a request and see the parent's decision; 100% of requests reach a
  recorded decision state once the parent acts, and 0 resolved requests can be resolved twice.
- **SC-012**: In acceptance testing, 0 permanently exempted educational or emergency resources are
  blocked by any combination of ordinary rules, schedules, quota locks, or lock commands.
- **SC-013**: Every functional requirement in this specification is linked to at least one passing
  acceptance test before release.
- **SC-014** *(deferred with User Story 12, out of v1 scope)*: After a purge, zero records belonging to the purged household remain (other than
  unlinked security events), and 100% of the household's device credentials are refused.
- **SC-015**: In 20 consecutive trials for each path: a device with a real-time connection holds a
  newly published policy within 60 seconds of publication in every trial (expected: a few
  seconds); a device on heartbeat only holds it after its first heartbeat following publication
  plus the fetch, in every trial (never a later heartbeat), so at most one heartbeat interval
  (60 s) plus the fetch time.
- **SC-016**: 100% of delivered policy documents altered by one byte (any position) fail
  verification on the simulated agent, which keeps its last valid policy in every case.
- **SC-017**: After the policies change is applied to a database with existing children, 100% of
  those children have exactly one default policy version 1, verifying the audit chain reports 0
  breaks, and applying the change a second time creates 0 new versions and 0 new audit records.
- **SC-018**: Across any sequence of policy publishes, override sets and removals, a device's
  effective revision decreases 0 times, and the simulated agent accepts 0 documents with a lower or
  equal revision.
- **SC-019**: In 100% of revocation and removal trials, an open real-time connection of the device
  is closed with the revoked code, and 0 policy notifications reach the device after the
  revocation commits.
- **SC-020**: The shipped classification dataset holds at least 200 distinct domains, at least 20
  in each of the five classified categories (`UNCLASSIFIED` holds none), 100% of entries passing the rule validation (never rewritten),
  0 exempted resources classified, and a recorded source and licence; applying its
  schema change twice adds 0 entries the second time.
- **SC-021**: With every category blocked and the maximum number of rules, the signed policy
  document is at most 1 MiB, its compilation takes at most 1 second (p95 over 20 trials), and
  repeated fetches of the same revision compile 0 additional times.
- **SC-022**: After a dataset update, 100% of ACTIVE devices that had received a policy document
  have an effective revision exactly one higher and hold the new document within one heartbeat
  interval (60 s ± 5 s) of their first successful contact after the restart, plus the fetch
  (first heartbeat's `sync_required`, starting from the agent's maximum backoff), 0 REVOKED or REMOVED devices change, and each affected child policy has exactly one system-change history
  record with its origin.
- **SC-023**: Across every tested combination of application, domain and category rules (including
  randomly generated ones), 0 exempted resources are blocked in the signed document's outcome,
  and 0 non-exempted resources are reachable while a LOCK command, a restricted schedule slot or
  an exhausted quota applies (time limits are absolute, 2026-12-10).
- **SC-024**: Uploading the same batches any number of times, in any order, stores each event
  exactly once: 0 duplicate events across every tested replay, and the per-event outcomes report
  `DUPLICATE` for every event stored before.
- **SC-025**: Across the tested surveillance-laden batches (prohibited fields, full URLs, window
  titles, free text), 0 occurrences of any rejected key or value in stored data, logs or
  responses.
- **SC-026**: Across every tested upload, screen-time usage, remaining quota and every device's
  effective revision are unchanged by events (100%).
- **SC-027**: Across every tested redelivery (reconnections, repeated frames, the same command
  over WebSocket and in a heartbeat answer, repeated acknowledgements and results), each command
  is executed at most once and each grant counts once: 0 double executions.
- **SC-028**: 100% of the `PENDING` commands present before a backend restart are delivered on
  the device's next connection or heartbeat, unless they expired or were superseded meanwhile.
- **SC-029**: 0 commands are delivered or executed after their expiry or after being superseded,
  and every command not executed by its expiry shows `EXPIRED` within 15 seconds of it.
- **SC-030**: For every tested series of policy changes, 100% of the changes appear in the
  parent's and the child's history, and the two histories are identical (records, order and
  content, source addresses included); 0 records of another child or household appear.
- **SC-031**: After a retention run, 0 security events older than 1 year remain and every newer
  one remains; across every tested retention and purge run, 0 policy audit records are deleted.
- **SC-032**: Across every tested sign-in failure, lockout, revocation, refresh-token reuse and
  late command result, 0 passwords, tokens, cookies or e-mail addresses of unknown accounts are
  found in security events.
- **SC-033**: Across every tested late upload, re-upload, usage backfill and start on a database
  restored from a backup taken before a deletion, 0 deleted events or usage days reappear in any
  response or report, and readiness stays 503 until the deletion journal is re-applied.
- **SC-034**: 100% of the deletion instructions of a request end `CONFIRMED` or `UNCONFIRMABLE`; a
  connected device receives its instruction within 60 seconds of the request, an offline one on
  its first reconnection; every device of a deleted child is revoked at the latest 30 days after
  the deletion plus one job interval.
- **SC-035**: After a child deletion, 0 occurrences of the child's display name, age band or time
  zone remain in the database, and both audit chains verify with 0 breaks.
- **SC-036**: At migration head, the privacy-notice check reports 0 stored columns missing from
  the notice.
- **SC-037**: Across every tested set of simultaneous approvals, rejections and expiry of one
  request, exactly 1 outcome is recorded; an approved additional-time request yields exactly 1
  grant of 15 minutes to its originating device, and an approved blocked-website report changes 0
  policies.
- **SC-038**: 100% of decisions are visible to the child on their next read of their requests;
  0 requests of another child or household are visible to a child or a parent; 0 decisions are
  recorded without a client address.
- **SC-039**: After a child deletion, 0 of the child's requests remain; after an activity-data
  deletion, 100% of them remain; after a retention run, 0 requests resolved or expired more than 90
  days ago remain.
- **SC-040**: p95 latency of a 90-day screen-time, top-applications, top-domains, or
  blocked-counts report on the VPS hardware (1 vCPU, 512 MiB RAM), measured against a synthetic
  database of realistic event density (at least 100 000 events for the child among at least
  500 000 total), is below 1 second per report type.
- **SC-041**: For every tested child and period, the parent's report and the child-view report are
  byte-for-byte identical JSON values; 0 discrepancies across all four report types and across
  every tested parameter combination.
- **SC-042**: A read of any report writes 0 audit records, 0 security events, and 0 database rows;
  0 occurrences of subject values (application names, raw executable paths) or domain strings
  appear in log output for any read; `quota_sec` is null in every row of the screen-time report
  that does not cover the current local day.

## Assumptions

Each assumption below is a provisional default chosen to keep the specification testable. They are
listed explicitly (not silently implemented) and SHOULD be confirmed in `/speckit-clarify` before
planning.

- **Policy precedence**: One child-level policy applies to all of the child's devices; a device-level
  policy, when assigned, replaces it for that device. Exempted resources always remain exempt.
- **Prolonged offline operation**: The agent keeps enforcing the last valid published policy it
  holds, including its exempted resources (FR-038); the backend takes no special action other than
  delivering the newest version and any pending commands and deletion instructions on reconnection.
  This holds for any length of time offline (FR-096, US3.20).
- **Usage backfill**: Devices report usage for up to 7 previous days on reconnection; usage for
  days a device was offline longer than that is not recovered.
- **Offline status timeout**: A device is shown offline after 180 seconds (3 missed heartbeats).
- **Command retry**: Pending commands (expiry per FR-062) are re-offered on each connection/heartbeat until acknowledged or expired; expired
  commands are never re-issued automatically.
- **Command limits (US6)**: 10 commands per device per minute (Contract Pack v1.5.0); no daily
  cap on grants, whether the parent issues them or approves a child's request (see "Additional
  screen-time approval").
- **Lock state shown to the child (US6)**: the agent shows the lock on the device; the
  child-view API has no lock field in the contract and is not extended in this story.
- **Remaining time with grants (US6)**: the server adds executed grants of the child's local day
  to the device's remaining time; the agent applies the grant to its own quota counter when it
  executes it.
- **Source address shown to the child (US7)**: the child sees the source address of each policy
  change, as the parent does (brief F4 + NT5; Contract Pack v1.6.0). Whether the consent text
  shown to the parent should mention it is for the consent text's owner; the consent version is
  not changed by this story.
- **Security-event retention (US7)**: the job runs at least daily, so an event may outlive its
  year by up to one run interval.
- **Additional screen-time approval**: There is no automatic approval and no daily cap on approved
  requests in this version (amount fixed per FR-066).
- **Request notifications (US10)**: the child sees a decision on the next read of their requests;
  nothing is pushed to the child or the agent, apart from the grant command itself.
- **Parent's note (US10)**: the note is free text written by the parent and shown to the child; it
  is kept with the request (90 days after resolution). As for rule reasons, the Dashboard advises
  parents not to enter personal information.
- **Pending cap (US10)**: 3 pending requests per type per device (TA-08) is enough for a child to be
  heard and bounds spam without a time-based rate limit.
- **Domain query reporting**: Top domains are ranked by query count; no time-on-site figures are
  produced.
- **Report range and density**: The 92-day window is the contract limit; benchmarks use at least
  100 000 events for one child among 500 000 total to establish the ≤ 1 s p95 target on VPS
  hardware (SC-040).
- **Tie-breaking for top applications**: When two applications have the same summed duration, they
  are ordered by application name ascending (Unicode code-point order, case-insensitive) to give a
  deterministic, stable response every time.
- **Partial weeks in weekly reports**: The first and last week in a weekly report may cover fewer
  than 7 days; each row gives its Monday date and the count of days actually in the range
  (`days_in_range`), so clients can display partial-week rows correctly.
- **Child's time zone change**: Events are bucketed into the time zone stored with the child profile
  at the time they were ingested; a time-zone update does not retroactively rebucket old events.
- **Time zone and daily reset**: Each child has a household time zone set by the parent; daily
  quotas reset at local midnight; weekdays are Monday–Friday and weekends Saturday–Sunday.
- **Deletion completion for offline devices**: Server-side deletion completes immediately; the
  request stays "awaiting device confirmation" per device until each confirms; for revoked or
  removed devices the instruction is `UNCONFIRMABLE` and the parent sees it.
- **Following a child deletion (US8)**: the Dashboard keeps the deletion request's id from the
  `202` to show per-device status after a child deletion, because the child's list route is then
  404; a household-level list of deletion requests is a future contract change.
- **Rule reasons (US8)**: policy rule reasons are free text kept in the policy history for the
  account's life (FR-076a); this risk is accepted, PRIVACY.md states it, and the Dashboard advises
  parents not to enter personal information in reasons.
- **Deletion-day usage (US8)**: the usage of the day a deletion ends in is accepted only while
  that day is still today, because the device needs it to enforce the daily quota; then it is
  deleted and later reports for it are discarded (FR-127).
- **Deletion journal coverage (US8)**: backups are kept 7 days (vps.md step 10); the journal is
  kept 30 days, and a start on a database older than the journal covers is refused (FR-129;
  plan: research R-93).
- **Administrator boundaries**: Administrators provision parent accounts, reset temporary
  passwords and list accounts (User Story 1); they have no access to household data and cannot
  issue commands. Further administration (classifications, exempted resources, disable, purge)
  is deferred with User Story 12 (out of v1 scope).
- **Classification dataset**: An initial dataset of at least 200 domains is supplied with the
  system; tests use only safe, neutral domains. It changes only by release and migration;
  administrator editing (FR-084, FR-073) is deferred with User Story 12 (out of v1).
- **Policy document compile time**: At most 1 second (SC-021); the 1 MiB size limit is stated in
  the contract (v1.3.9).
- **Dependencies**: A Windows agent implementing the agent-server protocol is required to validate
  end-to-end targets (60-second policy propagation, 5-second commands); parent and child user
  interfaces are separate clients consuming the backend.

## Out of Scope

- Request history in reports: clients count approvals and rejections from the US10 child-request
  list endpoints.
- Quota history for past days: `quota_sec` is null for all screen-time rows not covering today.
- Windows process termination, local DNS proxying, keyboard/mouse activity detection, session locking,
  and system-tray functionality (Windows agent responsibilities).
- Parent dashboard and child-facing user interfaces.
- Keylogging, screenshots, screen recordings, full URL collection, private message interception,
  email or document content collection, hidden monitoring, rootkit or anti-removal behavior.
- Co-parent or shared households (more than one parent account per household).
- Sharing activity data with third parties.
- Testing on real children or unauthorized devices.

## Optional Enhancements (after all mandatory requirements)

- Two-factor authentication for parents using time-based one-time codes.
- Screen-time budgets per application category.
- Reward-based additional screen time.
