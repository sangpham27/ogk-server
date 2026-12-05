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
- Q: Does the child view of policy history show the parent's source IP address? → A: No — it is
  redacted for the child view.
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
  the parent account is disabled (User Story 12) (FR-016a).
- Q: Are device changes audited like account and child-profile changes? → A: Yes (course brief
  F4). Code issued, device enrolled, renamed, revoked and removed each write a household audit
  record with the actor (the parent, the device, or the system), time, encrypted source address,
  and the changed fields. Status changes keep their old and new values; device names are recorded
  only as "changed"; a pairing code, fingerprint or credential is never recorded (FR-022a).
- Q: Which audit entries may lack a source address? → A: Only those with the system as actor (the
  automatic revocation after refresh reuse, which must never be refused). The database enforces
  it: an entry by a parent or a device without a source address is rejected (FR-022a).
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
    by the system after refresh reuse) or removed, **When** it completes, **Then** a household
    audit record stores the actor (parent, device or system), time, encrypted source IP (absent
    only for the system) and the changed fields: status changes with old and new values, device
    names only as "changed", and never the pairing code, fingerprint or any credential.
22. **Given** the raw database file, **When** it is inspected, **Then** pairing codes, refresh and
    access credentials and device fingerprints appear only as hashes.
23. **Given** a parent change in this story (code request, rename, revoke, remove) or an
    enrollment, with no resolvable client IP, **When** it is submitted, **Then** it is refused with 503 CLIENT_ADDRESS_UNAVAILABLE
    and nothing changes (R-14).

**Out of scope for US2** (covered by later stories or the agent project):
- Agent side: certificate pinning, the Windows service, the tray icon and start-up notice (NT1).
- Device connectivity (online / stale, last heartbeat) beyond what enrollment returns.
- Policy delivery and the signed policy document (the signing public key is only handed over here).
- Devices of a deleted child (DELETION_PENDING) — US8.
- Disabled parent accounts refusing pairing codes — US12.
- Revoking unused pairing codes when a child is deleted (US8) or an account is disabled (US12).

---

### User Story 3 - Screen-time policy authoring and distribution (Priority: P1)

A parent defines a child's screen-time policy — daily quotas (with separate weekday and weekend
values), a weekly allowed/restricted schedule in 30-minute slots, warning thresholds, and grace
period — and publishes it. Connected devices learn of the new version through their regular
heartbeat and retrieve it within 60 seconds.

**Why this priority**: Screen-time management is the core value proposition of the product; with
Stories 1 and 2 it forms the minimum viable product.

**Independent Test**: Publish a policy for a child with an enrolled simulated agent; confirm the
version increments, the next heartbeat reports that synchronization is required, the agent can
retrieve the new policy with verifiable integrity, and invalid policies are rejected.

**Acceptance Scenarios**:

1. **Given** a valid quota and schedule configuration, **When** a parent publishes the policy,
   **Then** the policy receives a new, higher version and authorized devices can retrieve it.
2. **Given** a schedule that does not contain exactly 7 days × 48 half-hour slots, or a quota
   outside the permitted range, **When** the parent submits it, **Then** the policy is rejected
   with an explanation and the previously published policy remains in effect.
3. **Given** an agent reporting an older policy version in its heartbeat, **When** the heartbeat is
   processed, **Then** the response indicates that synchronization is required.
4. **Given** an agent reporting the latest policy version, **When** the heartbeat is processed,
   **Then** the response indicates no synchronization is required.
5. **Given** two parents' sessions (or two browser tabs) editing the same policy from the same
   starting version, **When** both publish, **Then** the second publication is refused as a
   conflict instead of silently overwriting the first.
6. **Given** a retrieved policy, **When** the agent verifies its integrity information, **Then**
   any modification of the policy content in transit or at rest is detectable.
7. **Given** a device that is not enrolled for the child, **When** it requests that child's policy,
   **Then** access is denied.
8. **Given** a child policy and a device-specific policy for one of the child's devices, **When**
   that device retrieves its policy, **Then** it receives the device-specific policy while the
   child's other devices receive the child policy; removing the device-specific policy makes the
   device receive the child policy again without ever presenting an older revision as newer.
9. **Given** a published policy, **When** a device retrieves it, **Then** it contains that device's
   own daily budget, the 10/5/1-minute warning thresholds, the 60-second grace period, and the
   exempted resources.
10. **Given** a parent creating a child profile, **When** the child's initial policy is created,
    **Then** its history record names that parent as the actor with the request's network address,
    and the child, policy, and history record are saved together or not at all.

---

### User Story 4 - Application and website rules with classifications (Priority: P2)

A parent adds application allowlist/blocklist rules (by executable name or SHA-256 hash) and website
rules (by domain, optionally including subdomains, or by category), enables SafeSearch, and can rely
on a sensible default filtering profile for children aged 6–11. Permanently exempted educational and
emergency resources can never be blocked by ordinary rules.

**Why this priority**: Content filtering is the second pillar of protection, built on top of the
policy and distribution foundation in Story 3.

**Independent Test**: Create application and domain rules, publish, and inspect the distributed
policy; verify rule validation, category defaults, SafeSearch setting, human-readable reasons, and
that exempted resources survive conflicting block rules.

**Acceptance Scenarios**:

1. **Given** a valid executable-name rule or a well-formed SHA-256 hash rule, **When** the parent
   adds it to a policy and publishes, **Then** it is included in the distributed policy with its
   human-readable reason.
2. **Given** a malformed SHA-256 value or an empty executable name, **When** submitted, **Then** the
   rule is rejected with an explanation.
3. **Given** a domain rule marked to include subdomains, **When** the policy is distributed,
   **Then** the rule unambiguously covers the domain and all of its subdomains and carries its
   human-readable reason.
4. **Given** a new child in any age band with no custom filtering, **When** their policy is
   created, **Then** the default filtering profile (FR-034) applies (blocking the age-inappropriate
   category at minimum).
5. **Given** a block rule that matches a permanently exempted educational or emergency resource,
   **When** the policy is validated, **Then** the exemption is preserved and the parent is told the
   rule cannot override it.
6. **Given** the classification dataset, **When** it is inspected, **Then** it contains at least
   200 classified domains across the six supported categories.

---

### User Story 5 - Privacy-safe activity event synchronization (Priority: P2)

An enrolled agent uploads batches of permitted activity events — possibly late, out of order, or
more than once after network interruptions. The backend records each valid event exactly once and
rejects anything outside the seven permitted fields or the permitted subject format.

**Why this priority**: Reports, child transparency, and screen-time accounting depend on accurate,
deduplicated, privacy-safe events. The privacy guardrails are constitutionally non-negotiable.

**Independent Test**: Submit valid, duplicate, delayed, out-of-order, oversized, cross-child, and
surveillance-laden batches from a simulated agent and inspect what was stored.

**Acceptance Scenarios**:

1. **Given** a valid batch from an authorized device, **When** it is submitted, **Then** every valid
   event is recorded and the result is acknowledged only after it is durably stored.
2. **Given** a batch that was already processed, **When** it is submitted again, **Then** no
   duplicate records are created and screen-time totals do not change.
3. **Given** an event containing any field other than `ts`, `device_id`, `child_id`, `type`,
   `subject`, `duration_sec`, `policy_id` (for example a URL path, window title, or text content),
   **When** it is submitted, **Then** that event is rejected and none of its content is stored or
   logged.
4. **Given** an event whose `subject` is a full URL rather than an application name or permitted
   domain representation, or whose `type` is not one of the nine supported types, **When**
   submitted, **Then** the event is rejected.
5. **Given** a device submitting events for a child it is not enrolled for, **When** the batch is
   submitted, **Then** those events are rejected.
6. **Given** events delayed by a network outage and arriving out of order, **When** they are
   submitted, **Then** they are recorded with their original timestamps, unless they fall within a
   deleted or expired period (see Story 8).
7. **Given** a batch mixing valid and invalid events, **When** it is submitted, **Then** the valid
   events are stored, each invalid event is rejected individually with a reason code that reveals
   none of its content, and resubmitting the batch stores nothing new.

---

### User Story 6 - Remote emergency commands (Priority: P2)

A parent locks a child's device immediately, unlocks it, or grants an extra 15 minutes of screen
time. Connected devices execute the command within five seconds; the parent sees whether it was
delivered, acknowledged, and actually executed — or failed or expired.

**Why this priority**: Real-time intervention is a key parental need, but it builds on enrollment and
device authentication.

**Independent Test**: Issue each command type to a connected simulated agent and to a disconnected
one; verify latency, status transitions, deduplication, expiry, and authorization.

**Acceptance Scenarios**:

1. **Given** an online, authorized device, **When** the parent issues a lock command, **Then** the
   device reports execution within five seconds under normal connected conditions and the command
   status becomes executed.
2. **Given** a device belonging to another household, **When** a parent issues a command to it,
   **Then** the request is rejected.
3. **Given** a command delivered but not yet confirmed by the agent, **When** the parent views its
   status, **Then** it is not shown as executed.
4. **Given** a command delivered more than once (e.g., after reconnection), **When** the agent
   receives the duplicate, **Then** it is executed at most once.
5. **Given** an offline device, **When** a command is issued, **Then** it stays pending, survives a
   backend restart, and is delivered on reconnection — unless it has expired (Lock/Unlock after
   10 minutes; Grant 15 additional minutes at the child's local midnight), in which case it is
   marked expired and never executed.
6. **Given** a lock command, **When** it is executed, **Then** access to permanently exempted
   emergency resources is preserved.

---

### User Story 7 - Policy change history and audit (Priority: P2)

Every policy creation or change is recorded with actor, time, source network address, previous
value, and new value. Parents can review the history of their children's policies, and each child
can review the history of policies that apply to them.

**Why this priority**: Accountability and transparency toward the child are core product values and
a constitutional requirement; history must exist from the first policy change.

**Independent Test**: Make a series of policy changes, then verify complete audit records exist,
cannot be altered, and are visible only to the owning parent and the affected child.

**Acceptance Scenarios**:

1. **Given** a policy change, **When** it is published, **Then** a complete audit record is created
   together with the change — either both are saved or neither is.
2. **Given** an audit record, **When** any actor attempts to modify or delete it through the system,
   **Then** the attempt is refused.
3. **Given** a child with an authorized child view, **When** the child opens their policy history,
   **Then** they see the same change history the parent sees for that child's policies.
4. **Given** an unrelated parent, **When** they request another household's audit records,
   **Then** access is denied.
5. **Given** policy audit records and security events of various ages, **When** the retention
   process runs, **Then** security events older than 1 year are deleted, policy audit records of
   existing accounts all remain, and a parent's activity-data deletion request removes neither.
6. **Given** sign-in failures, lockouts, and device revocations, **When** they occur, **Then** they
   are recorded as security events separate from activity data and policy history, contain no
   passwords or credentials, and are not visible in the child view.
7. **Given** an administrator reclassifies a domain that a household's policy blocks by category,
   **When** the change is saved, **Then** that household's policy history gains exactly one record
   describing the change, parents see the administrator and source address, the child sees the
   record without either, and households whose policies are unaffected gain no record.

---

### User Story 8 - Activity data retention and deletion (Priority: P2)

Activity data is automatically deleted after 90 days. A parent can also request deletion of a
child's activity data; the backend deletes it immediately and instructs every associated agent —
now or when it next reconnects — to delete its cached copy. Deleted data can never reappear through
late synchronization.

**Why this priority**: Retention and deletion are non-negotiable privacy obligations and must be in
place before real usage data accumulates.

**Independent Test**: Seed events across the 90-day boundary, run retention, request deletion with
one device online and one offline, then replay old events and verify nothing is restored.

**Acceptance Scenarios**:

1. **Given** activity records older than 90 days, **When** the retention process runs, **Then**
   they are deleted and no longer appear in any report.
2. **Given** an authorized deletion request, **When** processing completes, **Then** the applicable
   server-side activity data is deleted and each associated device receives a deletion instruction.
3. **Given** an offline device, **When** deletion is requested, **Then** the pending deletion
   instruction is tracked and delivered when the device reconnects, and the parent can see which
   devices have not yet confirmed.
4. **Given** previously deleted or expired activity data, **When** delayed events covering that
   period are submitted, **Then** they are not stored.
5. **Given** a parent of another household, **When** they request deletion of this child's data,
   **Then** the request is refused.
6. **Given** deleted usage history for past days, **When** a device later reports (backfills)
   screen-time usage for those days, **Then** the reports are discarded and the deleted usage does
   not reappear in any report.
7. **Given** the system's privacy notice, **When** it is reviewed against the data the system
   stores, **Then** every stored data field is listed with its purpose, retention period, and
   authorized viewers.
8. **Given** a backup taken before a deletion request, **When** the system is restored from that
   backup, **Then** the deletion is re-applied before the system resumes service, so deleted data
   is not restored.
9. **Given** a child with enrolled devices, policies, activity data, requests, and commands, **When**
   the owning parent deletes the child, **Then** the child no longer appears anywhere, the
   profile and all of the child's server-side data are deleted, each device can do nothing except
   receive and confirm its deletion instruction (now or on reconnection), stops enforcing policy and
   recording events once it receives it, and is revoked once it confirms or after 30 days (an agent
   that is told it is revoked wipes its local cache), and later-arriving data for the child is
   discarded; another household's parent receives the same response as for a non-existent child.

---

### User Story 9 - Device connectivity and status (Priority: P3)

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

A child asks for more screen time or reports a website they believe was blocked by mistake. The
parent reviews pending requests and approves or rejects them; the child sees the decision.

**Why this priority**: Supports children's autonomy and reduces friction, but builds on all core
capabilities.

**Independent Test**: Submit both request types from an authorized child identity or device,
resolve them as the parent, and verify the child sees the outcome and that resolved requests cannot
be resolved again.

**Acceptance Scenarios**:

1. **Given** an authorized child, **When** they request additional screen time, **Then** the
   request is recorded with its submission time and appears in the parent's pending requests.
2. **Given** a pending request, **When** the parent approves or rejects it, **Then** the decision
   and decision time are recorded and made available to the child.
3. **Given** an approved additional-screen-time request, **When** the decision is recorded,
   **Then** the corresponding extra time is granted to the child.
4. **Given** an already resolved request, **When** anyone attempts to resolve it again, **Then** the
   attempt is refused and the original decision stands.
5. **Given** an unrelated parent, **When** they access the request, **Then** access is denied.
6. **Given** a pending additional-time request whose originating device has since been revoked or
   removed, **When** the parent approves it, **Then** the approval is refused with a conflict error,
   no extra time is granted, and the request stays pending so the parent can reject it.
7. **Given** a child view obtained through an enrolled device, **When** it is used to change a policy
   or access another child's data, **Then** access is denied; **and** after that device is revoked,
   the child view from that device no longer works.
8. **Given** a request still pending 30 days after submission, **When** the expiry process runs,
   **Then** the request becomes expired, the child sees it as expired, and any later approval or
   rejection is refused with a conflict error.

---

### User Story 11 - Transparent reports for parents and children (Priority: P3)

Parents and children see the same reports: daily and weekly usage, top 10 applications, top 10
domains, counts of blocked application and website events, and request history — filterable by
child, device, and date range.

**Why this priority**: Reporting delivers insight and transparency, and depends on event
ingestion.

**Independent Test**: Seed known events (including duplicates and deleted periods) and verify each
report's numbers and that the parent's and child's views match.

**Acceptance Scenarios**:

1. **Given** known recorded events for a week, **When** the parent requests the weekly usage report,
   **Then** the totals match the deduplicated event durations exactly.
2. **Given** the same child and period, **When** the child views their report, **Then** it shows the
   same activity information as the parent's report.
3. **Given** domain-query events, **When** the top-10 domains report is produced, **Then** domains
   are ranked by number of queries and the report does not present the counts as time spent.
4. **Given** a filter on a device or child the requester is not authorized for, **When** the report
   is requested, **Then** access is denied.

---

### User Story 12 - System administration (Priority: P3)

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
- **Exempted resource in a block list**: The exemption wins; the parent is informed.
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
  be available. Administrators MUST be able to create, disable, and re-enable parent accounts and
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
  deleted or the parent account is disabled.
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
  together with the change (course brief F4). Only a system action may lack the source address,
  and the database MUST reject any other record without one. Device names MUST be recorded only
  as "changed"; pairing codes, fingerprints, and credentials MUST never be recorded.

#### Screen-Time Policy Management (input FR-004)

- **FR-023**: Parents MUST be able to configure a daily screen-time quota, with separate values for
  weekdays and weekends.
- **FR-024**: Parents MUST be able to configure a weekly schedule of 7 days × 48 half-hour slots,
  each slot marked as permitted or restricted.
- **FR-025**: Policies MUST carry warning thresholds at 10, 5, and 1 minute before quota exhaustion
  and a 60-second grace period before quota-based locking.
- **FR-026**: System MUST validate every policy before publication (schedule dimensions, quota
  ranges, rule formats, internal consistency) and MUST NOT publish an invalid policy.
- **FR-027**: Screen-time quotas MUST apply separately to each device: every device has its own
  daily budget taken from the policy governing it, and usage on one device MUST NOT reduce the
  budget of another device.
- **FR-028**: System MUST receive reported screen-time usage from each device and make the remaining
  time per device available to the parent and to the child.

#### Application Control (input FR-005)

- **FR-029**: Parents MUST be able to maintain application allowlists and blocklists within a policy.
- **FR-030**: Application rules MUST identify applications by executable name or by SHA-256 hash of
  the executable; malformed identifiers MUST be rejected.
- **FR-031**: Each application rule MUST carry a human-readable reason that can be shown to the child
  when the application is blocked.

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

#### Exempted Resources (input FR-004, FR-006, FR-010)

- **FR-038**: System MUST maintain a set of permanently exempted educational and emergency resources
  (applications and domains) that no ordinary block rule, schedule restriction, quota lock, or lock
  command can override; conflicting rules MUST be reported to the parent and the exemption preserved.
  Every policy delivered to a device MUST carry the exemption set, so exemptions remain in force
  while the device is offline for any length of time and under every lock state.

#### Policy Versioning, Integrity, and Distribution (input FR-004, FR-007)

- **FR-039**: Every published policy MUST carry a version identifier that increases monotonically for
  its scope (child or device).
- **FR-040**: Every published policy MUST carry integrity information that lets the agent detect any
  alteration, and its content MUST be serialized identically every time it is produced.
- **FR-041**: A publication based on an outdated version MUST be refused as a conflict rather than
  overwrite a newer change.
- **FR-042**: Where a child has both a child-level and a device-level policy, the device-level policy
  MUST govern that device (exempted resources always remain exempt).
- **FR-043**: System MUST accept a heartbeat from each authorized device every 60 seconds; each
  heartbeat MUST validate device identity, update connectivity status, receive reported usage and
  applied policy version, indicate whether policy synchronization is required, and return pending
  authorized commands and deletion instructions.
- **FR-044**: Authorized devices MUST be able to retrieve their currently assigned policy; all other
  retrieval attempts MUST be denied.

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

#### Child Requests (input FR-011)

- **FR-063**: An authorized child identity or the child's enrolled device MUST be able to submit
  requests of type "additional screen time" or "incorrectly blocked website" (identifying the domain).
- **FR-064**: Each request MUST record its child, parent, type, submission time, status, and — once
  resolved — the decision, deciding parent, and decision time.
- **FR-064a**: A pending request MUST expire 30 days after submission. An expired request is
  final, MUST NOT be approved or rejected, and MUST be shown to the child as expired. Expiry and
  approval of the same request MUST NOT both succeed.
- **FR-065**: Parents MUST be able to list pending requests and approve or reject each one; a
  resolved request MUST NOT be resolved again.
- **FR-066**: Approving an additional-screen-time request MUST issue a Grant 15 additional minutes
  command (FR-056–FR-062, same lifecycle and expiry) to the device the request was submitted from;
  the amount is fixed and neither the child nor the parent chooses another amount. If that device is
  no longer active, the approval MUST be refused with a conflict error and the request MUST remain
  pending. Approving a blocked-website request MUST let the parent add an allow rule through the normal,
  audited policy change.
- **FR-067**: The decision MUST be made available to the child.

#### Reporting (input FR-012)

- **FR-068**: System MUST provide daily and weekly usage duration, top 10 applications, top 10
  domains, count of blocked application events, count of blocked website events, and child request
  history. Daily and weekly usage duration MUST be derived from device-reported per-device daily
  usage (FR-028), shown per device and as a labelled sum across devices; application event
  durations MUST NOT be presented as screen time.
- **FR-069**: Reports MUST be filterable by authorized child, device, and date range, and long result
  lists MUST be paginated with a bounded page size.
- **FR-070**: Reports MUST be computed only from stored, non-deleted, deduplicated events.
- **FR-071**: Top domains MUST be ranked by query count and presented as counts, never as time spent.
- **FR-072**: A child MUST be able to see the same activity information for themselves that their
  parent can see.

#### Audit and Policy History (input FR-013)

- **FR-073**: Every policy creation and modification MUST produce an audit record with actor,
  timestamp, source network address, previous value, and new value, saved together with the change.
  When a change is caused by a user's request (including the default policy created together with a
  child profile), the actor MUST be that user and the source network address MUST be the
  request's. A network address MUST never be invented. An administrator change to the domain
  classification dataset or the exempted resources that changes a household's effective policy MUST
  produce exactly one history record per affected household. The record carries the administrator
  as actor, the source network address, the time, the affected policy revisions, and the change
  details. It is saved together with the change.
- **FR-073a**: Every change to a parent account (provisioning, temporary-password reset, password
  change, profile update) and every creation, update, and deletion of a child profile MUST produce
  an audit record with actor, timestamp, source network address, previous value, and new value,
  saved together with the change. Personal fields (email address, display names) and every
  child-profile field (display name, age band, time zone) MUST be recorded only as "changed", never
  with their values, so that no child data survives a child deletion in audit records; secrets MUST
  never be recorded (FR-077). The record of a child deletion MUST contain identifiers only.
  Household audit records MUST be viewable only by the parent of that household (read access is
  planned with User Story 7); child-view identities and administrators MUST NOT see them.
- **FR-074**: Audit records MUST NOT be modifiable or deletable through any system function.
- **FR-075**: Parents MUST be able to review the policy history of their children; children MUST be
  able to review the history of policies that apply to them, with source network addresses redacted
  and administrator identities anonymized; all others MUST be denied.
- **FR-076**: Security-relevant events (sign-ins, lockouts, enrollments, revocations, denied access)
  MUST be recorded separately from activity events and from policy audit records.
- **FR-076a**: Policy audit records MUST be retained for as long as the owning parent account exists
  and deleted together with it; security events MUST be automatically deleted 1 year after they
  occur. Neither is subject to the 90-day activity retention, and the parent's activity-data
  deletion requests (FR-079) MUST NOT delete them.
- **FR-077**: Audit and security records MUST NOT contain passwords, credentials, or prohibited
  surveillance data.

#### Data Retention and Deletion (input FR-014)

- **FR-078**: System MUST automatically delete activity events and per-device daily usage older than
  90 days; terminal remote commands, resolved or expired child requests, and deletion-request metadata MUST be
  deleted 90 days after reaching a terminal state, and administrative audit records after 365 days.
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

#### Administration (input §3 Administrator)

- **FR-084**: Administrators MUST be able to provision parent accounts (FR-010), manage the domain
  classification dataset and the set of permanently exempted resources, and view operational
  health; these changes MUST be audited.
- **FR-085**: Administrators MUST NOT be able to read children's profiles, activity data, reports,
  requests, or issue commands; no role may bypass child privacy restrictions.
- **FR-086**: System MUST provide a health check that reveals no credentials, stored data, or
  sensitive infrastructure details.
- **FR-087**: Administrators MUST be able to disable and re-enable a parent account. Disabling MUST
  end all of the parent's sessions and refuse sign-in, pairing-code generation, and every parent
  action; the household's enrolled devices MUST keep authenticating and enforcing their policies.
  Both actions MUST be recorded in the administrative audit trail.
- **FR-088**: Administrators MUST be able to purge a disabled parent account; purging an active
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
| FR-008 | US1.20, US10.7, US12.3 |
| FR-009 | US1.19, US10.5 |
| FR-010 | US1.1, US1.2, US1.3, US1.4, US12.1; disabling and re-enabling accounts: US12.5 (FR-087) |
| FR-011 | US10.7 |
| FR-012 | US1.15, US1.17, US1.18, US1.19 |
| FR-013 | US1.15, US1.16 |
| NFR-003 | US1.6, US1.22, US2.22 |
| FR-014 | US2.15 |
| FR-015, FR-042 | US3.8 |
| FR-016, FR-016a | US2.1, US2.2, US2.3, US2.4, US2.26 |
| FR-017 | US2.6 |
| FR-018 | US2.6, US2.9 |
| FR-019 | US2.5, US2.7, US2.9, US2.15 |
| FR-020 | US2.10 – US2.14, US2.24 |
| FR-021 | US2.15 – US2.20, US2.25 |
| FR-021a | US2.19, US2.27 |
| FR-022 | US2.18, US2.19, US2.27 |
| FR-022a | US2.21, US2.23 |
| FR-023, FR-026 | US3.1, US3.2 |
| FR-024 | US3.2 |
| FR-025 | US3.9 |
| FR-027 | US3.9, US9.3 |
| FR-028 | US9.1, US9.3 |
| FR-029, FR-031 | US4.1 |
| FR-030 | US4.1, US4.2 |
| FR-032, FR-037 | US4.3 |
| FR-033, FR-035 | US4.6 |
| FR-034, FR-036 | US4.4 |
| FR-038 | US3.9, US4.5, US6.6 |
| FR-039 | US3.1, US3.8 |
| FR-040 | US3.6 |
| FR-041 | US3.5 |
| FR-043 | US3.3, US3.4 |
| FR-044 | US3.1, US3.7 |
| FR-045, FR-047 | US9.1 |
| FR-046 | US9.2 |
| FR-048, FR-055 | US5.3 |
| FR-049, FR-050 | US5.4 |
| FR-051 | US5.5 |
| FR-052, FR-054 | US5.1, US5.2 |
| FR-053 | US5.6 |
| FR-053a | US5.7 |
| FR-056 | US6.1, US6.2 |
| FR-057, FR-059 | US6.1, US6.3 |
| FR-058, FR-061, FR-062 | US6.5 |
| FR-060 | US6.4 |
| FR-063, FR-064 | US10.1 |
| FR-064a | US10.8 |
| FR-065 | US10.2, US10.4 |
| FR-066 | US10.3, US10.6 |
| FR-067 | US10.2 |
| FR-068, FR-070 | US11.1 |
| FR-069 | US11.4 |
| FR-071 | US11.3 |
| FR-072 | US11.2 |
| FR-073 | US7.1, US3.10, US7.7 |
| FR-073a | US1.21, US8.9 |
| FR-074 | US7.2 |
| FR-075 | US7.3, US7.4, US7.7 |
| FR-076, FR-077 | US7.6 |
| FR-076a | US7.5 |
| FR-078 | US8.1 |
| FR-079 | US8.2, US8.5 |
| FR-079a | US8.9 |
| FR-080, FR-081 | US8.2, US8.3 |
| FR-082 | US8.4, US8.6, US8.8 |
| FR-083 | US8.7 |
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
  Versions.
- **Policy Version**: An immutable, published snapshot of a Policy with a monotonically increasing
  version number and integrity information.
- **Weekly Schedule**: A 7 × 48 matrix of half-hour slots marked permitted or restricted.
- **Screen-Time Quota**: Weekday and weekend daily allowances applied separately to each Device, warning thresholds (10/5/1 min), and a
  60-second grace period.
- **Application Rule**: Allow or block entry identified by executable name or SHA-256 hash, with a
  human-readable reason.
- **Domain Rule**: Allow or block entry for a domain, optionally including subdomains, with a reason.
- **Domain Category**: One of six categories; each classified domain in the dataset belongs to one.
- **Exempted Resource**: An educational or emergency application or domain that no ordinary
  restriction can block.
- **Activity Event**: A permitted metadata record with exactly `ts`, `device_id`, `child_id`, `type`,
  `subject`, `duration_sec`, `policy_id`; retained for at most 90 days. Deduplication metadata is
  kept separately from the event content.
- **Remote Command**: Lock, Unlock, or Grant-15-minutes instruction from a Parent to one Device, with
  identifier, status lifecycle, and expiry.
- **Child Request**: Additional-time or blocked-website request from a Child to their Parent, with
  status and decision.
- **Audit Record**: Immutable record of a policy (or administrative) change: actor, time, source
  address, previous and new value; linked to the affected Policy.
- **Security Event**: Record of a security-relevant occurrence (sign-in, lockout, revocation, denied
  access), kept separately from audit records and activity events.
- **Device Daily Usage**: Device-reported screen time for one Device and one local date; the
  source of screen-time reports and remaining time; retained 90 days and covered by deletion.
- **Data Deletion Request**: A Parent's request to delete a Child's activity data for a range;
  tracks server-side completion and per-Device confirmation of deletion instructions.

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
- **SC-004**: In 20 consecutive trials with a connected agent under normal conditions, every lock,
  unlock, and grant-time command is executed within 5 seconds of being issued.
- **SC-005**: Re-submitting any previously accepted event batch up to 10 times produces zero
  additional activity records and zero change in reported usage.
- **SC-006**: For any child and period, the parent's and the child's reports show identical figures.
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
- **SC-014**: After a purge, zero records belonging to the purged household remain (other than
  unlinked security events), and 100% of the household's device credentials are refused.

## Assumptions

Each assumption below is a provisional default chosen to keep the specification testable. They are
listed explicitly (not silently implemented) and SHOULD be confirmed in `/speckit-clarify` before
planning.

- **Policy precedence**: One child-level policy applies to all of the child's devices; a device-level
  policy, when assigned, replaces it for that device. Exempted resources always remain exempt.
- **Prolonged offline operation**: The agent keeps enforcing the last valid published policy it
  holds, including its exempted resources (FR-038); the backend takes no special action other than
  delivering the newest version and any pending commands and deletion instructions on reconnection.
- **Usage backfill**: Devices report usage for up to 7 previous days on reconnection; usage for
  days a device was offline longer than that is not recovered.
- **Offline status timeout**: A device is shown offline after 180 seconds (3 missed heartbeats).
- **Command retry**: Pending commands (expiry per FR-062) are re-offered on each connection/heartbeat until acknowledged or expired; expired
  commands are never re-issued automatically.
- **Additional screen-time approval**: There is no automatic approval and no daily cap on approved
  requests in this version (amount fixed per FR-066).
- **Domain query reporting**: Top domains are ranked by query count; no time-on-site figures are
  produced.
- **Time zone and daily reset**: Each child has a household time zone set by the parent; daily
  quotas reset at local midnight; weekdays are Monday–Friday and weekends Saturday–Sunday.
- **Deletion completion for offline devices**: Server-side deletion completes immediately; the
  request stays "awaiting device confirmation" per device until each confirms; for removed devices
  the instruction is marked unconfirmable and the parent is informed.
- **Administrator boundaries**: Administrators provision parent accounts and manage classifications,
  exempted resources, system configuration, and health monitoring only; they have no access to household data and cannot
  issue commands.
- **Classification dataset**: An initial dataset of at least 200 domains is supplied with the
  system; tests use only safe, neutral domains.
- **Dependencies**: A Windows agent implementing the agent-server protocol is required to validate
  end-to-end targets (60-second policy propagation, 5-second commands); parent and child user
  interfaces are separate clients consuming the backend.

## Out of Scope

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
