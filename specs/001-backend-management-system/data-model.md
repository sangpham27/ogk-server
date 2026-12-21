# Data Model: OpenGuard Kids Backend

**Spec**: [spec.md](./spec.md) | **Research**: [research.md](./research.md) | **Date**: 2026-11-29

Persistence: SQLite (WAL, `foreign_keys=ON`) via SQLAlchemy 2.x, schema managed only by Alembic.
Conventions (R-27):

- `UUID` is stored as `TEXT(36)`.
- `TS` is a UTC instant stored as ISO-8601 text.
- `DATE` is a local `YYYY-MM-DD`.
- `ENC` is an AES-GCM ciphertext `BLOB` (R-12).
- `HASH` is a 32-byte SHA-256 or HMAC `BLOB`.

`version` columns are optimistic-concurrency counters. Every table has `created_at TS NOT NULL`
unless noted.

## 1. Candidate Entity Evaluation

| Candidate | Decision | Table(s) |
|---|---|---|
| User | Persisted | `users` (role = `PARENT` or `ADMIN`) |
| Parent | **Merged into `users`** (role `PARENT`); a household *is* the parent user (one-account-per-household clarification) | — |
| Child | Persisted | `children` |
| Device | Persisted | `devices` |
| EnrollmentCode | Persisted | `enrollment_codes` |
| Session | Persisted (parent and admin only) | `sessions` |
| DeviceCredential | Persisted (ACCESS, REFRESH, CHILD_VIEW) | `device_credentials` |
| Policy | Persisted header | `policies` |
| PolicyVersion | Persisted, immutable | `policy_versions` |
| EffectiveDevicePolicy | Persisted per-device state and cache | `device_policy_state` |
| ScreenTimeQuota | **Columns of `policy_versions`** (1:1 with a version, no identity of its own) | — |
| WeeklySchedule | **Column of `policy_versions`** (336-char bitmap) | — |
| ApplicationRule | Persisted per version | `policy_app_rules` |
| DomainRule | Persisted per version | `policy_domain_rules` |
| Category setting | Persisted per version | `policy_category_settings` |
| DomainCategory | Persisted reference data (6 fixed rows) | `domain_categories` |
| Domain classification | Persisted dataset (≥ 200 rows) | `domain_classifications` |
| ExemptedResource | Persisted, global | `exempted_resources` |
| System revisions | Persisted counters (classification and exemption dataset revisions) | `system_revisions` |
| ActivityEvent | Persisted, the 7 permitted fields only | `activity_events` |
| EventSynchronizationMetadata | Persisted separately | `event_sync_records` |
| Device daily usage | Persisted (heartbeat-reported screen time) | `device_daily_usage` |
| Device status | Persisted latest state | `device_status` |
| RemoteCommand | Persisted | `remote_commands` |
| ChildRequest | Persisted | `child_requests` |
| AuditRecord | **Split**: policy audit, household audit (FR-073a), admin audit | `policy_audit_records`, `household_audit_records`, `admin_audit_records` |
| SecurityEvent | Persisted, separate | `security_events` |
| DataDeletionRequest | Persisted | `data_deletion_requests` |
| Deletion tombstone | Persisted (prevents restoration) | `deletion_tombstones` |
| DeviceDeletionInstruction | Persisted | `device_deletion_instructions` |
| Deletion journal state | Persisted (one row; coverage of the journal, R-93) | `deletion_journal_state` |
| Job lease | Persisted (duplicate-safe background jobs) | `job_leases` |
| Rate-limit counters | **Not persisted** (in-memory, R-09) | — |
| WebSocket connections | **Not persisted** (in-memory registry, R-02) | — |

## 2. Entity Relationship Diagram

```mermaid
erDiagram
    users ||--o{ sessions : "has"
    users ||--o{ children : "owns (PARENT)"
    users ||--o{ enrollment_codes : "issues"
    children ||--o{ enrollment_codes : "for"
    children ||--o{ devices : "enrolled for"
    users ||--o{ devices : "owns (denormalized parent_id)"
    devices ||--o{ device_credentials : "authenticates with"
    devices ||--|| device_status : "reports"
    devices ||--o{ device_daily_usage : "reports"
    children ||--o{ policies : "child-scope (1 active)"
    devices ||--o{ policies : "device override (0..1 active)"
    policies ||--o{ policy_versions : "versions"
    policy_versions ||--o{ policy_app_rules : "contains"
    policy_versions ||--o{ policy_domain_rules : "contains"
    policy_versions ||--o{ policy_category_settings : "contains"
    domain_categories ||--o{ policy_category_settings : "referenced by"
    domain_categories ||--o{ domain_classifications : "classifies"
    devices ||--|| device_policy_state : "effective policy"
    policies ||--o{ device_policy_state : "governs"
    devices ||--o{ activity_events : "emits"
    children ||--o{ activity_events : "about"
    policies ||--o{ activity_events : "referenced"
    devices ||--o{ event_sync_records : "dedup"
    activity_events |o--o| event_sync_records : "stored as"
    devices ||--o{ remote_commands : "targets"
    users ||--o{ remote_commands : "issued by"
    child_requests |o--o| remote_commands : "grants"
    children ||--o{ child_requests : "submits"
    devices ||--o{ child_requests : "from"
    users ||--o{ policy_audit_records : "household chain"
    policies ||--o{ policy_audit_records : "audited"
    users ||--o{ admin_audit_records : "actor (ADMIN)"
    users |o--o{ security_events : "subject"
    devices |o--o{ security_events : "subject"
    children ||--o{ data_deletion_requests : "for"
    data_deletion_requests ||--o{ device_deletion_instructions : "fan-out"
    devices ||--o{ device_deletion_instructions : "receives"
    data_deletion_requests ||--|| deletion_tombstones : "creates"
```

## 3. Tables

Notation: **PK** primary key, **FK** foreign key (with `ON DELETE` action), **UQ** unique,
**CK** check, **IX** index, **NN** not null. Every "Owner" column identifies the household
(`parent_id`) used by `OwnerScope` predicates (R-28).

### 3.1 Identity

#### `users`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| role | TEXT | ✔ | CK `IN ('PARENT','ADMIN')` |
| email_index | HASH | ✔ | UQ; HMAC of lower(email) (blind index) |
| email_enc | ENC | ✔ | |
| display_name_enc | ENC | ✔ | |
| password_hash | TEXT | ✔ | Argon2id PHC string |
| must_change_password | BOOL | ✔ | default true for provisioned parents |
| temp_password_expires_at | TS | | set while the temporary password is active |
| status | TEXT | ✔ | CK `IN ('ACTIVE','DISABLED','PURGING')` |
| failed_login_count | INT | ✔ | CK `>= 0`, default 0 |
| locked_until | TS | | |
| password_changed_at | TS | ✔ | |
| created_by_user_id | UUID | | FK users SET NULL (provisioning admin) |
| version | INT | ✔ | |
| updated_at | TS | ✔ | |

Lifecycle: `ACTIVE ⇄ DISABLED → PURGING → (row deleted)`. **In v1 an account stays `ACTIVE`**:
disable, re-enable and purge (FR-087, FR-088) are deferred with User Story 12, out of v1 scope,
and no v1 code writes `DISABLED` or `PURGING` (the PURGING writer guard enforces the latter); the
statuses stay in the schema for a later version. Retention: for the life of the account; account
deletion is not available in v1 (only per-child deletion, User Story 8).
Admins are bootstrapped through the CLI (`ogk admin create`).

#### `sessions`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| user_id | UUID | ✔ | FK users CASCADE |
| token_hash | HASH | ✔ | UQ |
| csrf_token_hash | HASH | ✔ | |
| expires_at | TS | ✔ | CK `expires_at <= created_at + 12h` (enforced in the domain; DB CK `expires_at > created_at`) |
| revoked_at | TS | | |
| password_change_only | BOOL | ✔ | true while `must_change_password` |
| last_used_at | TS | ✔ | set at sign-in; updated at most once per 60 s by requests without `X-OGK-Background: 1`; the session is idle-expired when `now − last_used_at > 30 min` (FR-005, R-08) |

IX `(user_id, revoked_at)`. Retention: deleted 24 h after expiry or revocation (`cleanup_auth`).

### 3.2 Households

#### `children`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| parent_id | UUID | ✔ | FK users CASCADE; **Owner** |
| display_name_enc | ENC | ✔ | nickname permitted (FR-013) |
| age_band | TEXT | ✔ | CK `IN ('UNDER_6','AGE_6_11','AGE_12_14','AGE_15_17')` |
| time_zone | TEXT | ✔ | IANA name, validated with `zoneinfo` |
| idempotency_key | TEXT | | UQ `(parent_id, idempotency_key)` (R-31) |
| request_hash | HASH | | SHA-256 of the canonical request body |
| version | INT | ✔ | |
| created_at | TS | ✔ | returned by the API; pagination key `(created_at, id)` |
| updated_at | TS | ✔ | |
| deleted_at | TS | | soft delete (FR-079a, R-26, R-92). Every `OwnerScope` query adds `deleted_at IS NULL`; at deletion the profile is erased in place: `display_name_enc` = the encryption of an empty string, `age_band` = `AGE_6_11` and `time_zone` = `UTC` (fixed placeholders, the same for every deleted child; US8, 2026-12-14) |

UQ `(id, parent_id)` (target of the composite FK). IX `(parent_id)`. A deleted child's row is removed
by the `purge_deleted_children` job once **no device row** of the child remains (revoked devices are
purged by `purge_removed_devices` 90 days after revocation; R-92, revised 2026-12-14). The table is
not rebuilt for US8: with `foreign_keys=ON` during migrations a rebuild would cascade-delete every
device, policy and usage row (R-88). No birth date, photo, school,
or contact data (FR-013).

### 3.3 Devices

#### `enrollment_codes`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| code_hash | HASH | ✔ | UQ; HMAC(index_key, code). The plaintext is never stored |
| parent_id | UUID | ✔ | **Owner** |
| child_id | UUID | ✔ | composite FK `(child_id, parent_id)` → children CASCADE |
| consent_text_version | TEXT | ✔ | the parent's consent was recorded at issue; must equal `OGK_CONSENT_TEXT_VERSION` |
| consent_at | TS | ✔ | when the parent acknowledged the consent text, i.e. the code request (FR-019) |
| created_at | TS | ✔ | |
| expires_at | TS | ✔ | `created_at + 10 min`; CK `expires_at > created_at` |
| consumed_at | TS | | |
| consumed_device_id | UUID | | FK devices SET NULL |
| revoked_at | TS | | set when the child is deleted (US8) or the parent account is disabled (US12) (FR-016a) |

IX `(parent_id, consumed_at, expires_at)` (limits a parent to 3 unused, unexpired codes across all
children; a 4th request is 409 `ENROLLMENT_CODE_LIMIT_REACHED`, FR-016a). Code alphabet:
Crockford Base32 (no I, L, O, U), 8 characters, from the `secrets` module (32⁸ ≈ 1.1 × 10¹²).
Retention: deleted 24 h after expiry or consumption.

#### `devices`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| parent_id | UUID | ✔ | **Owner**; composite FK `(child_id, parent_id)` → children(id, parent_id) CASCADE |
| child_id | UUID | ✔ | |
| fingerprint_hmac | HASH | ✔ | |
| name | TEXT | ✔ | 1–64 characters |
| agent_version | TEXT | ✔ | |
| os_version | TEXT | ✔ | |
| status | TEXT | ✔ | CK `IN ('ACTIVE','DELETION_PENDING','REVOKED','REMOVED')` |
| consent_by_user_id | UUID | ✔ | FK users CASCADE |
| consent_at | TS | ✔ | copied from `enrollment_codes.consent_at` (code request time) |
| consent_text_version | TEXT | ✔ | copied from the code |
| command_seq | INT | ✔ | default 0; incremented per command |
| enrolled_at | TS | ✔ | enrollment time, separate from consent |
| revoked_at / removed_at | TS | | |
| version | INT | ✔ | |

UQ partial `(fingerprint_hmac) WHERE status = 'ACTIVE'` (no double enrollment).
IX `(child_id, status)` and `(parent_id)`.
Lifecycle: `ACTIVE → REVOKED → REMOVED`, or `ACTIVE → REMOVED`, or, when the child is deleted,
`ACTIVE → DELETION_PENDING → REVOKED` (on confirmation of the deletion instruction or after 30 days).
A `DELETION_PENDING` device's credentials are accepted only for token refresh, WebSocket,
heartbeats (usage ignored), and deletion instructions; other device routes return 403
`DEVICE_DELETION_PENDING` (FR-079a, R-26).
Removal withdraws consent: `removed_at` is the withdrawal time, and the `DEVICE_REMOVED` household
audit record stores `{"status": "REMOVED", "consent": "WITHDRAWN"}` (FR-016a, FR-021). Parent views hide
`DELETION_PENDING` devices (their child is deleted): they answer 404 like a missing device.
Refresh reuse moves `ACTIVE → REVOKED` (actor `SYSTEM`). The parent may revoke only an `ACTIVE`
device (otherwise 409) and remove an `ACTIVE` or `REVOKED` one; removing a `REMOVED` device is 404.
No transition returns to `ACTIVE`: enrolling the same computer again inserts a new row (FR-021).
Enrollment is one transaction, so a refusal (409 `DEVICE_ALREADY_ENROLLED`) leaves the code unused.

- **Why removed rows are kept**: for event attribution and deletion tracking.
- **Purge rule**: the devices job `purge_removed_devices` deletes a `REVOKED` or `REMOVED` row when
  `coalesce(removed_at, revoked_at) + 90 d < now` (FR-021a) **and** every `DeviceReferenceChecker` port (privacy, child_requests; activity and commands delete their rows through a `DeviceDataEraser` instead, R-68, R-78;
  R-33) reports no remaining rows. Normally the references are gone by then through their own
  90-day retention. Otherwise the device is retried on the next run.
- **No cascade**: because device FKs cascade, the job must never rely on the cascade to delete
  referencing data early.

#### `device_credentials`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| device_id | UUID | ✔ | FK devices CASCADE |
| kind | TEXT | ✔ | CK `IN ('ACCESS','REFRESH','CHILD_VIEW')` |
| token_hash | HASH | ✔ | UQ |
| family_id | UUID | ✔ | groups refresh rotations |
| expires_at | TS | ✔ | ACCESS and CHILD_VIEW: +15 min; REFRESH: +90 d |
| used_at | TS | | set when a REFRESH token is rotated |
| rotation_key | TEXT | | the `Idempotency-Key` of the rotating request (R-10 grace re-issue) |
| replaced_by_id | UUID | | FK device_credentials SET NULL; the successor REFRESH row |
| revoked_at | TS | | |
| issued_with_id | UUID | | FK device_credentials SET NULL; ACCESS rows only (CK): the REFRESH row issued in the same pair, so the R-10 grace re-issue revokes exactly the unused successor pair |

IX `(device_id, kind, revoked_at)`. Lookup finds the row by `token_hash`, joins its device, and
checks in this order (R-10):
1. no row → 401;
2. an expired row → 401 `TOKEN_EXPIRED` (access) or `REFRESH_INVALID` (refresh), even if it is also
   revoked;
3. a revoked row, or a device that is not `ACTIVE` → 403 `DEVICE_REVOKED`, except a
   `DELETION_PENDING` device on its allowed routes (token refresh, heartbeats, deletion
   instructions; FR-079a);
4. otherwise authenticated.
Retention: deleted 24 h after expiry. A revoked row is kept until its `expires_at + 24 h`, so its
device keeps getting 403 `DEVICE_REVOKED` until then (revocation list, course brief F5, FR-022).

#### `device_status` (1:1 with devices)

| Column | Type | NN | Notes |
|---|---|---|---|
| device_id | UUID | ✔ | PK, FK devices CASCADE |
| last_heartbeat_at | TS | | |
| reported_state | TEXT | | CK `IN ('ACTIVE','LOCKED','QUOTA_LOCKED','SCHEDULE_LOCKED','IDLE')` |
| applied_effective_revision | INT | | |
| reported_at | TS | | agent clock (informational) |

The online flag is derived, not stored: `ws_connected OR last_heartbeat_at > now − 180 s`.
`is_stale = NOT online` (FR-046).

#### `device_daily_usage`

| Column | Type | NN | Notes |
|---|---|---|---|
| device_id | UUID | ✔ | PK part, FK devices CASCADE |
| local_date | DATE | ✔ | PK part |
| child_id | UUID | ✔ | FK children CASCADE (deletion and reporting) |
| used_sec | INT | ✔ | CK `0 <= used_sec <= 86400`; stored as max(existing, reported) |
| updated_at | TS | ✔ | |

IX `(child_id, local_date)`.

- **Accepted local dates**: today − 7 d … today + 1 d in the child's local time. Entries dated
  outside are silently dropped, not refused (agent-sync-protocol §6, R-45).
- **Writes**: upsert with
  `ON CONFLICT(device_id, local_date) DO UPDATE SET used_sec = max(used_sec, excluded.used_sec)`,
  which makes repeated or reordered reports idempotent.
- **Tombstones** (R-26, R-90; FR-127): reports for dates a tombstone covers are discarded, except
  the date containing `range_end` while it is still today in the child's time zone; when that date
  ends, `privacy_deletions` deletes its rows and later reports for it are discarded. A deleted
  child's devices (`DELETION_PENDING`) have their heartbeat usage ignored.
- **Retention**: 90 days: `retention_activity` deletes rows with `local_date < today_utc − 91 d`
  (every time zone's day ended more than 90 days ago; R-95, US8). Included in deletion requests and
  purge.
- **Validation** (US3, R-45): `used_sec` 0–86 400 and `usage_backfill` ≤ 7 entries. One invalid
  entry rejects the whole heartbeat (422) and nothing from it is stored.
- **Read model** (`Device.connectivity`, R-45):
  - `used_today_sec`: the row for the child's current local date, or `null`;
  - `remaining_today_sec`: max(0, the governing version's weekday or weekend quota × 60 +
    granted extra (0 until US6) − used).

  Values are per device; the Dashboard computes the labelled sum across devices.

### 3.4 Policies

#### `policies`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| parent_id | UUID | ✔ | **Owner** |
| child_id | UUID | ✔ | composite FK → children CASCADE |
| scope | TEXT | ✔ | CK `IN ('CHILD','DEVICE')` |
| device_id | UUID | | FK devices CASCADE; CK `(scope='CHILD' AND device_id IS NULL) OR (scope='DEVICE' AND device_id IS NOT NULL)` |
| current_version | INT | ✔ | CK `>= 1`; the optimistic-concurrency anchor |
| retired_at | TS | | set when an override is removed |
| updated_at | TS | ✔ | |

UQ partial `(child_id) WHERE scope='CHILD' AND retired_at IS NULL`.
UQ partial `(device_id) WHERE scope='DEVICE' AND retired_at IS NULL`.
A child-scope policy is created together with the child (default profile, TA-09), in the same
transaction through `households.ChildPolicyInitializer` (R-41). Children that existed before
migration 0005 receive theirs from the 0005 backfill (R-41). Default profile v1:

- quotas: weekday 120, weekend 180 minutes;
- schedule: 22:00–06:00 restricted every day in the child's time zone; each day is
  `000000000000111111111111111111111111111111110000`, repeated 7 times;
- `AGE_INAPPROPRIATE` blocked, other categories allowed;
- SafeSearch on;
- no rules.

The backfill uses a frozen copy of this profile; a test pins both to these values (R-41).

#### `policy_versions` (immutable; UPDATE always blocked by trigger; DELETE refused while the owning policy exists, except while the owning user is `PURGING`, so a version goes only with its policy: the account purge, or the child or device purge cascade)

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| policy_id | UUID | ✔ | FK policies CASCADE |
| version | INT | ✔ | UQ `(policy_id, version)` |
| weekday_quota_min | INT | ✔ | CK `0..1440` |
| weekend_quota_min | INT | ✔ | CK `0..1440` |
| schedule_slots | TEXT | ✔ | CK `length = 336 AND schedule_slots NOT GLOB '*[^01]*'`; index = day×48 + slot, Monday = 0, slot 0 = 00:00–00:30 local |
| safesearch_enabled | BOOL | ✔ | |
| content_hash | HASH | ✔ | SHA-256 of the canonical content JSON |
| created_by_user_id | UUID | | FK users SET NULL |
| created_at | TS | ✔ | `PolicyView.created_at` (contract) |

The delete trigger (0005, T107) checks that the policy row still exists: in the child purge and
the removed-device purge, SQLite deletes the policy before its versions through the cascade, so
the purges work while a direct delete is still refused (tests/integration/platform/
test_migration_0005.py).

Warning thresholds (10, 5, 1 minutes) and the 60 s grace period are constants of policy schema
v1, emitted in the compiled document (FR-025) and not stored per row.

#### `policy_app_rules`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| policy_version_id | UUID | ✔ | FK policy_versions CASCADE |
| action | TEXT | ✔ | CK `IN ('ALLOW','BLOCK')` |
| match_type | TEXT | ✔ | CK `IN ('EXE_NAME','SHA256')` |
| value | TEXT | ✔ | EXE_NAME: lowercase, 1–128 chars, ends `.exe`; SHA256: CK `length=64 AND value NOT GLOB '*[^0-9a-f]*'` |
| reason | TEXT | ✔ | 1–200 chars, shown to the child |

UQ `(policy_version_id, match_type, value)`.

#### `policy_domain_rules`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| policy_version_id | UUID | ✔ | FK CASCADE |
| action | TEXT | ✔ | CK `IN ('ALLOW','BLOCK')` |
| domain | TEXT | ✔ | lowercase IDNA A-label hostname, ≤ 253 chars |
| include_subdomains | BOOL | ✔ | |
| reason | TEXT | ✔ | 1–200 chars |

UQ `(policy_version_id, domain)`.

#### `policy_category_settings`

| Column | Type | NN | Notes |
|---|---|---|---|
| policy_version_id | UUID | ✔ | PK part, FK CASCADE |
| category_code | TEXT | ✔ | PK part, FK domain_categories RESTRICT |
| action | TEXT | ✔ | CK `IN ('ALLOW','BLOCK')` |

A version always contains all 6 rows (validated). `UNCLASSIFIED` defaults to ALLOW.

#### `device_policy_state` (EffectiveDevicePolicy, 1:1 with devices)

| Column | Type | NN | Notes |
|---|---|---|---|
| device_id | UUID | ✔ | PK, FK devices CASCADE |
| policy_id | UUID | ✔ | FK policies NO ACTION (checked at the end of the statement): the governing policy (override if active, otherwise the child policy) cannot be deleted on its own, but goes with its child in one statement (RESTRICT would block the child purge) |
| policy_version | INT | ✔ | |
| effective_revision | INT | ✔ | CK `>= 1`; **monotonic** (R-18) |
| classification_revision | INT | ✔ | input snapshot |
| exemption_revision | INT | ✔ | input snapshot |
| compiled_revision | INT | | revision of the cached document |
| compiled_document | BLOB | | canonical JSON bytes |
| signature | BLOB | | Ed25519 (64 B) |
| signing_key_id | TEXT | | |
| updated_at | TS | ✔ | |

Invariant: `effective_revision` only increases. All updates use
`SET effective_revision = effective_revision + 1`.

- **Creation**: `policies` creates the row lazily with `effective_revision = 1`, the first time
  it needs it: a policy fetch, a heartbeat revision compare, or a publish bump. Devices
  enrolled before US3 therefore need no backfill, and `devices` does not depend on
  `policies` (R-41).
- **Bumps**: a bump applies only to devices the `DeviceScopeReader` reports ACTIVE in the
  same transaction (R-46).
- **ETag**: `"rev-<effective_revision>"` (R-42). The compiled document is cached under a
  guard on `effective_revision`.

### 3.5 Classification and Exemptions

#### `domain_categories` (reference data, seeded by migration)

| Column | Type | NN | Notes |
|---|---|---|---|
| code | TEXT | ✔ | PK; CK `IN ('EDUCATION','ENTERTAINMENT','SOCIAL_NETWORKING','GAMING','AGE_INAPPROPRIATE','UNCLASSIFIED')` |
| label | TEXT | ✔ | |

#### `domain_classifications`

| Column | Type | NN | Notes |
|---|---|---|---|
| domain | TEXT | ✔ | PK; a registrable domain |
| category_code | TEXT | ✔ | FK domain_categories RESTRICT; CK `<> 'UNCLASSIFIED'` (absence means unclassified) |
| updated_by_user_id | UUID | | FK users SET NULL |
| updated_at | TS | ✔ | |

IX `(category_code)`. A seed migration loads ≥ 200 entries (FR-035).

- **US4 (R-49, R-50)**: migration 0006 loads dataset v1 from a frozen copy of
  `data/classification/v1/domains.json`: ≥ 200 entries, ≥ 20 per classified category, one
  category per domain (the PK), every domain a valid policy hostname (`INVALID_HOSTNAME` rules),
  no exempted resource or parent domain of one. Source and licence are in `PROVENANCE.md` next
  to the file. A domain covers its subdomains when compiled (R-52).
- `updated_by_user_id` is NULL for rows loaded by a migration. The dataset changes only by
  release and migration in v1 (administrator editing, FR-084, is deferred with User Story 12),
  so the column stays NULL.

#### `exempted_resources`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| kind | TEXT | ✔ | CK `IN ('EXE_NAME','SHA256','DOMAIN')` |
| value | TEXT | ✔ | UQ `(kind, value)` |
| include_subdomains | BOOL | ✔ | false unless kind = DOMAIN |
| purpose | TEXT | ✔ | CK `IN ('EDUCATION','EMERGENCY')` |
| label | TEXT | ✔ | |
| created_by_user_id | UUID | | FK users SET NULL |

#### `system_revisions`

| Column | Type | NN | Notes |
|---|---|---|---|
| name | TEXT | ✔ | PK; CK `IN ('classification','exemptions')` |
| revision | INT | ✔ | |

Changing classifications or exemptions increments this counter **and**, in the same transaction,
runs `UPDATE device_policy_state SET effective_revision = effective_revision + 1, compiled_revision
= NULL` for active devices (one statement).

- **US4 (R-50, R-51)**: `classification` equals the dataset version in force: 0 from 0005
  (empty dataset), 1 after 0006. A device without a `device_policy_state` row is not raised; it
  has never held a document. The same transaction writes one `DATASET_CHANGED` record per
  affected child policy, i.e. each child with a raised device (`policy_audit_records`). The
  statements live in the migration only (dataset changes by release and migration; User Story
  12 deferred).

### 3.6 Activity

#### `activity_events` (the 7 permitted fields only, plus a surrogate PK; migration 0007, US5)

| Column | Type | NN | Notes |
|---|---|---|---|
| id | INTEGER | ✔ | PK (internal, never exposed) |
| ts | TS | ✔ | the agent's original time (UTC); never rewritten |
| device_id | UUID | ✔ | FK devices CASCADE |
| child_id | UUID | ✔ | FK children CASCADE |
| type | TEXT | ✔ | CK `IN ('app_start','app_stop','domain_query','blocked_app','blocked_domain','quota_warning','locked','unlock_request','override_granted')` |
| subject_enc | BLOB | | AES-GCM with the field key, AAD `activity_events.subject` (the e-mail mechanism, R-12); NULL exactly when the subject is empty (`unlock_request`, `override_granted`, and `locked` / `quota_warning` without an application). Format validated in the domain before encryption (R-24, Contract Pack v1.4.1) |
| subject_index | BLOB(32) | | HMAC-SHA256 with the index key over `activity.subject` + subject (the `BlindIndexer` mechanism, domain-separated from e-mail indexes); NULL exactly when `subject_enc` is NULL. CK `(subject_enc IS NULL) = (subject_index IS NULL)` |
| duration_sec | INT | ✔ | CK `0 <= duration_sec <= 86400`; CK `duration_sec = 0 OR type = 'app_stop'` (Contract Pack v1.4.1) |
| policy_id | UUID | ✔ | FK policies CASCADE (a policy of the child, any version, or an override of the device, retired included) |

Indexes:

- `(child_id, ts)` for reports by child and day range (day buckets in the child's time zone, R-25);
- `(device_id, ts)` for reports by device and for deletion by device;
- `(child_id, type, ts, subject_index, duration_sec)` covering: top-N applications (sum of
  `duration_sec` of `app_stop`) and top-N domains (count of `domain_query`) are grouped and ranked
  in the database by `subject_index`; only the shown rows (at most 10) are decrypted (R-25, R-58);
- `(ts)` for retention.

No column holds the `event_id`, the batch, the client address or any received key other than the
seven (FR-048, FR-111). Retention: 90 days by `ts` (`retention_activity`, R-62).

#### `event_sync_records` (idempotency metadata, kept separate from the event)

| Column | Type | NN | Notes |
|---|---|---|---|
| device_id | UUID | ✔ | PK part, FK devices CASCADE |
| event_id | UUID | ✔ | PK part (agent-generated UUIDv4); the PK is the contract's dedup key, unique per device (2026-12-11) |
| outcome | TEXT | ✔ | CK `IN ('ACCEPTED','DISCARDED')` (REJECTED events are not recorded, so a corrected resend is validated again) |
| event_ts | TS | ✔ | for retention |
| activity_event_id | INTEGER | | FK activity_events SET NULL (set to NULL on deletion, so no restoration) |
| received_at | TS | ✔ | |

IX `(event_ts)`. Retention: deleted when `event_ts < now − 90 d` (after which the timestamp rule
answers `DISCARDED` `RETENTION_EXPIRED` anyway). An `event_id` with a record is `DUPLICATE` on
every later upload, whatever the body.

**Storage estimate (R-58)**: about 1 KiB per event: the event row (≈ 230 B), its four indexes
(≈ 280 B), its sync record with the primary key and `event_ts` index (≈ 240 B), at about 70 % page
fill (UUIDs are stored as 36-character text, as elsewhere). At the planning bound of TA-01
(50 k events per device per 90 days, about 560 per day) that is about 0.55 MiB per device per
day and about 50 MiB per device at steady state; 10 devices ≈ 0.5 GiB, 300 devices ≈ 15 GiB. The
rehearsal and the smoke record the database size; the perf test measures bytes per event.

#### `deletion_tombstones`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| deletion_request_id | UUID | | FK data_deletion_requests **SET NULL** (tombstone outlives request metadata, R-26); UQ |
| child_id | UUID | ✔ | **no FK**: the tombstone outlives a purged child (FR-079a, R-26) |
| range_start | TS | | NULL = from the beginning |
| range_end | TS | ✔ | an "all data" request uses the request time |
| end_local_date | DATE | ✔ | the child-local date containing `range_end`, fixed at creation (US8, R-90) |
| end_day_cleared_at | TS | | set when that date's usage rows were deleted after the date ended; set at creation for a child deletion |
| created_at | TS | ✔ | |

IX `(child_id, range_end)`; partial IX `(end_local_date) WHERE end_day_cleared_at IS NULL`.
Retention: deleted only when `range_end + 90 d < now` (`retention_privacy`, R-95), never with the
request row. Tombstones apply to `activity_events` (by `ts`, `DISCARDED DELETED_RANGE`) and to
`device_daily_usage`: usage for every child-local date the tombstone covers is discarded, except
`end_local_date` while it is still today (R-26 revised, R-90).

### 3.7 Commands

#### `remote_commands`

Revised for User Story 6 (2026-12-13; research R-69 – R-78). Migration `0008_commands`.

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK; the contract's `command_id` |
| parent_id | UUID | ✔ | **Owner** (the household) |
| device_id | UUID | ✔ | FK devices CASCADE |
| type | TEXT | ✔ | CK `IN ('LOCK','UNLOCK','GRANT_EXTRA_TIME')` |
| grant_minutes | INT | | CK `(type='GRANT_EXTRA_TIME' AND coalesce(grant_minutes, 0)=15) OR (type<>'GRANT_EXTRA_TIME' AND grant_minutes IS NULL)` |
| seq | INT | ✔ | UQ `(device_id, seq)`; from `devices.command_seq` (allocated in the issuing transaction, never reused) |
| status | TEXT | ✔ | CK `IN ('PENDING','DELIVERED','ACKNOWLEDGED','EXECUTED','FAILED','EXPIRED','SUPERSEDED')` |
| origin | TEXT | ✔ | CK `IN ('PARENT','CHILD_REQUEST')`; US6 writes `PARENT` only |
| issued_by_user_id | UUID | | FK users SET NULL |
| idempotency_key | TEXT | | UQ `(issued_by_user_id, idempotency_key)` (R-31) |
| request_hash | HASH | | |
| created_at | TS | ✔ | |
| expires_at | TS | ✔ | CK `expires_at > created_at`; `LOCK`/`UNLOCK` +10 min; `GRANT_EXTRA_TIME` the next local midnight in the child's time zone, fixed at issue (R-73) |
| delivered_at / acknowledged_at | TS | | set by the first move into that status |
| completed_at | TS | | set when the command becomes terminal (any of the four terminal statuses); CK `(completed_at IS NULL) = (status IN ('PENDING','DELIVERED','ACKNOWLEDGED'))` |
| failure_code | TEXT | | CK `IN ('EXPIRED_ON_DEVICE','SUPERSEDED_ON_DEVICE','ENFORCEMENT_ERROR','NOT_APPLICABLE')`; CK `(failure_code IS NOT NULL) = (status='FAILED')` |
| closed_origin | TEXT | | CK `IN ('SUPERSEDED','EXPIRY','DEVICE_REVOKED','DEVICE_REMOVED')`; CK `(closed_origin IS NOT NULL) = (status IN ('EXPIRED','SUPERSEDED'))`; CK `(closed_origin = 'SUPERSEDED') = (status = 'SUPERSEDED')` |
| superseded_by_id | UUID | | FK remote_commands SET NULL; set with `SUPERSEDED` |

IX partial `ix_remote_commands_open` `(device_id, seq)` WHERE status IN
(`PENDING`,`DELIVERED`,`ACKNOWLEDGED`) for delivery. IX partial `ix_remote_commands_open_expiry`
`(expires_at)` with the same predicate for `expire_commands`. IX `(completed_at)` for
`retention_operational`. IX `(device_id, created_at)` for the parent's list (newest first).
`child_request_id` (FK child_requests SET NULL, unique: exactly one grant per approval) is added
by `0010_child_requests` with a raw `ADD COLUMN … REFERENCES child_requests(id) ON DELETE SET NULL`
and CK `ck_remote_commands_child_request` `child_request_id IS NULL OR (origin='CHILD_REQUEST' AND
type='GRANT_EXTRA_TIME')`, and uniqueness by the partial unique index
`uq_remote_commands_child_request_id` WHERE `child_request_id IS NOT NULL` (SQLite forbids `UNIQUE`
in `ADD COLUMN`); no rebuild is needed (R-98). The CHECK is one-directional: a deleted request leaves
its grant with origin `CHILD_REQUEST` and a NULL link.
Retention: 90 days after a terminal status (G-3, R-78); the purge deletes a due device's
commands through a `DeviceDataEraser` (R-78).

**State machine** (one domain function applies it; every write is a conditional update on the
status read, R-72)

```mermaid
stateDiagram-v2
    [*] --> PENDING : issued (commit)
    PENDING --> DELIVERED : WS frame written / returned in a heartbeat
    DELIVERED --> DELIVERED : re-sent (reconnect / heartbeat)
    DELIVERED --> ACKNOWLEDGED : agent command.ack
    PENDING --> ACKNOWLEDGED : ack before the written-callback
    ACKNOWLEDGED --> EXECUTED : agent command.result EXECUTED
    ACKNOWLEDGED --> FAILED : agent command.result FAILED
    DELIVERED --> EXECUTED : result without separate ack
    DELIVERED --> FAILED : result without separate ack
    PENDING --> EXECUTED : result before the delivery mark (written-callback lag, ack lost)
    PENDING --> FAILED : result before the delivery mark
    PENDING --> EXPIRED : expiry (EXPIRY) or device revoked / removed
    DELIVERED --> EXPIRED : expiry or device revoked / removed
    ACKNOWLEDGED --> EXPIRED : expiry (no result) or device revoked / removed
    PENDING --> SUPERSEDED : newer LOCK/UNLOCK for the device
    DELIVERED --> SUPERSEDED : newer LOCK/UNLOCK for the device
    ACKNOWLEDGED --> SUPERSEDED : newer LOCK/UNLOCK for the device
    EXECUTED --> [*]
    FAILED --> [*]
    EXPIRED --> [*]
    SUPERSEDED --> [*]
```

Rules:

- Terminal states are immutable. A transition from a terminal state is an idempotent no-op that
  returns the current state.
- A non-terminal command with `expires_at <= now` is `EXPIRED` for every read and use (lazy
  check); a write path persists it with `closed_origin = 'EXPIRY'` and `completed_at =
  expires_at`. The job `expire_commands` (10 s) does the same for the rest.
- A result for an `EXPIRED` command (stored or due) is recorded as security event
  `LATE_COMMAND_RESULT` and does not change the state.
- Revoking or removing a device moves its open commands to `EXPIRED` with `closed_origin`
  `DEVICE_REVOKED` / `DEVICE_REMOVED` in the same transaction (R-76).
- A new `LOCK`/`UNLOCK` supersedes every open `LOCK`/`UNLOCK` of the device in its issuing
  transaction; `GRANT_EXTRA_TIME` never supersedes and is never superseded (R-70).
- Only `GRANT_EXTRA_TIME` may be created with `origin = CHILD_REQUEST` (User Story 10).
- Issuing writes one household audit record `COMMAND_ISSUED` (actor `PARENT`, client IP, values
  `{command_id, type}`); later status changes are operational and not audited (R-75).
- Executed grants of the child's current local date (by `created_at`) add
  `grant_minutes × 60` to the device's `remaining_today_sec` (R-74).

### 3.8 Child Requests

#### `child_requests`

Created by migration `0010_child_requests` (User Story 10, R-98). Rebuilt by migration
`0011_blocked_app_requests` (Contract Pack v1.10.0) to add `executable` and the `BLOCKED_APP`
type; `remote_commands.child_request_id` links are preserved across the rebuild.

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| parent_id | UUID | ✔ | **Owner** |
| child_id | UUID | ✔ | composite FK `(child_id, parent_id)` → children CASCADE |
| device_id | UUID | ✔ | FK devices CASCADE (the originating device: the child view's own) |
| type | TEXT | ✔ | CK `IN ('ADDITIONAL_TIME','BLOCKED_SITE','BLOCKED_APP')` |
| domain | TEXT | | the registrable domain of the reported host (Contract Pack v1.8.0); CK `(type='BLOCKED_SITE') = (domain IS NOT NULL)` (Contract Pack v1.10.0 generalised the 0010 form; unchanged for the two older types) |
| executable | TEXT(128) | | for an application report only: the reported program's file name, lower case, ending `.exe`, no path, the FR-101 application-name rule; the server never rewrites it (Contract Pack v1.10.0). CK `(type='BLOCKED_APP') = (executable IS NOT NULL) AND (executable IS NULL OR length(executable) BETWEEN 1 AND 128)` |
| status | TEXT | ✔ | CK `IN ('PENDING','APPROVED','REJECTED','EXPIRED')` (P-2) |
| created_at | TS | ✔ | submission time (server clock) |
| decided_by_user_id | UUID | | FK users SET NULL; CK set only for `APPROVED`/`REJECTED` |
| decided_at | TS | | CK `(status='PENDING') = (decided_at IS NULL)`. For `EXPIRED` it holds the expiry time, `created_at + 30 d` |
| decision_note | TEXT | | the parent's optional note, shown to the child; CK `decision_note IS NULL OR (status IN ('APPROVED','REJECTED') AND length(decision_note) BETWEEN 1 AND 200)`; the character rules of policy rule reasons are checked by the application |
| idempotency_key | TEXT | | UQ partial `(device_id, idempotency_key)` WHERE the key is not null (R-31) |
| request_hash | HASH | | hash of the normalised body |

IX `(child_id, created_at)` (both lists, newest first), `(parent_id, status, created_at)`, partial
`(device_id, type)` WHERE `status='PENDING'` (the pending cap: at most 3 per type per device,
TA-08) and partial `(created_at)` WHERE `status='PENDING'` (the expiry job).

- **Retention**: 90 days after resolution or expiry (G-3).
- **Retention**: deleted by `retention_operational` through the `OperationalRetentionStep` port
  (R-101); at once with a deleted child (`privacy_deletions`, `ChildRequestsEraser` port); kept by
  an activity-data deletion (R-26). A device is purged only once its requests are gone
  (`DeviceReferenceChecker`).
- **Expiry** (P-2, FR-064a): a `PENDING` request becomes `EXPIRED` after 30 days. Reads derive it at
  once (`created_at <= now − 30 d`); the `SYSTEM` job `expire_child_requests` (hourly, origin `job:expire_child_requests`, no
  audit record) persists it with `UPDATE … SET status='EXPIRED', decided_at = created_at + 30 d
  WHERE status='PENDING' AND created_at <= now − 30 d`. Approval and rejection use `WHERE
  status='PENDING' AND created_at > now − 30 d`, so only one of them can win (R-100, R-101). One
  rule everywhere: a request is live while `created_at > now − 30 d` (approve, reject, the cap
  count, the derived status); at exactly 30 days it is expired. No `version` column: decisions use
  the conditional transition.

```mermaid
stateDiagram-v2
    [*] --> PENDING : child submits
    PENDING --> APPROVED : parent approves (ADDITIONAL_TIME also creates exactly one GRANT command)
    PENDING --> REJECTED : parent rejects
    PENDING --> EXPIRED : 30 days without decision (P-2)
    APPROVED --> [*]
    REJECTED --> [*]
    EXPIRED --> [*]
```

Approval is a conditional update (`WHERE id=? AND status='PENDING'`), so concurrent approvals
result in exactly one winner (FR-065). The command lifecycle is independent of the request
lifecycle.

### 3.9 Audit and Security

#### `policy_audit_records` (append-only; trigger-protected; hash-chained per household)

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| parent_id | UUID | ✔ | FK users CASCADE (purge only; trigger requires `status='PURGING'`) |
| seq | INT | ✔ | UQ `(parent_id, seq)` (chain order) |
| child_id | UUID | ✔ | |
| policy_id | UUID | ✔ | |
| device_id | UUID | | set for device-scope policies |
| action | TEXT | ✔ | CK `IN ('POLICY_CREATED','POLICY_PUBLISHED','OVERRIDE_CREATED','OVERRIDE_REMOVED','DATASET_CHANGED')`. `DATASET_CHANGED` is included from migration 0001 (P-1); no rebuild, which preserves the triggers: one row per affected child policy (R-51, 2026-12-10; P-1 said per household), actor `SYSTEM` with origin (migrations only in v1; administrator edits are deferred with User Story 12), `child_id` is the affected child, and `policy_id` is that child's child-scope policy |
| policy_version | INT | | |
| actor_user_id | UUID | | |
| actor_role | TEXT | ✔ | CK `IN ('PARENT','ADMIN','SYSTEM')`. A request-triggered change (including the default policy created by `CreateChild`) records the requesting user. `SYSTEM` only for changes no request triggered (constitution 1.1.0, R-39); in v1 that is the 0005 backfill |
| occurred_at | TS | ✔ | |
| source_ip_enc | ENC | | the trusted request IP. CK `(actor_role = 'SYSTEM') = (source_ip_enc IS NULL)` |
| origin | TEXT | | from 0005. CK `(actor_role = 'SYSTEM') = (origin IS NOT NULL)`; the migration revision or job, e.g. `migration:0005_policies` (R-39) |
| origin_run_at | TS | | from 0005. CK `(origin IS NULL) = (origin_run_at IS NULL)`; when the migration or job ran |
| previous_value | TEXT | | canonical JSON of the previous version content (NULL for created) |
| new_value | TEXT | | canonical JSON |
| prev_hash | HASH | ✔ | |
| record_hash | HASH | ✔ | |
| hash_version | INT | ✔ | from 0005. CK `IN (1)`; formula 1 covers every column but the hashes, including `actor_role`, `actor_user_id`, `origin`, `origin_run_at` (R-40) |

IX `(child_id, occurred_at)`. Retention: for the lifetime of the parent account (FR-076a).

- **Scope** (R-40): every policy change, the only policy history, read by both the parent and
  the child view:
  - `POLICY_CREATED`: at child creation (parent, IP) and by the 0005 backfill (`SYSTEM`,
    origin);
  - `POLICY_PUBLISHED`: child policy, or an override republish with `device_id`;
  - `OVERRIDE_CREATED` and `OVERRIDE_REMOVED`;
  - `DATASET_CHANGED` (US4, R-51): one per affected child policy (each child with a raised
    device). From migration 0006:
    `SYSTEM`, no address, origin `migration:0006_seed_classification`, `origin_run_at` = the
    upgrade start. No other writer in v1 (administrator edits, P-1, are deferred with User
    Story 12).
    `child_id` and `policy_id` are the affected child and its child-scope policy, `device_id`
    NULL; `new_value` holds the change summary (`dataset`, `from_version`, `to_version`,
    `added`, `removed`, `changed`) and `revisions` (that child's device id → new effective
    revision), never the entries. The child view reads it by `child_id` like every other
    record.
    The origin is stored and verified (`ogk audit verify`), not returned by the API (no
    `origin` field, decided 2026-12-13).
- **Readers (User Story 7, R-81, R-82)**: the parent (`listPolicyHistory`, per child, optional
  device filter incl. revoked, removed and purged devices) and the child view read the same
  query and mapping, newest first by `seq`; both see `source_ip` (Contract Pack v1.6.0), null
  for `SYSTEM`. No job deletes these rows (R-85).

  A child time-zone change is a household record, not a policy record.
- **Values**: full canonical-JSON snapshots of the policy content. An override removal stores
  `{"governed_by": {"policy_id": …, "version": …}}` as `new_value`.
- **0005 rebuild**: the table has had no writer before US3. Migration 0005 aborts if it holds
  any row, rebuilds it with the three new columns and CHECKs, and re-creates both triggers.
- **Address**: a policy write without a resolvable client IP is refused with
  `503 CLIENT_ADDRESS_UNAVAILABLE` before anything is written.
Excluded from activity deletion requests.

- **Purge order**: the purge deletes these rows explicitly while the owner's `status = 'PURGING'`,
  *before* deleting the user row. It does not rely on the FK cascade, because the trigger check
  needs the user row to still exist.
- **Hashing and keys**: `record_hash` covers plaintext values (R-14). Ciphertexts keep their
  original key id permanently (R-36).
- **Child view** (P-1; FR-123, Contract Pack v1.6.0, superseding G-4): the same records, order and content as the parent's, `source_ip` included (null for `SYSTEM`); for `ADMIN` actors `actor_user_id` is returned as null.

#### `household_audit_records` (append-only; trigger-protected; hash-chained per household)

Account, child-profile, and device changes (FR-073a, FR-022a, R-14).

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| parent_id | UUID | ✔ | FK users CASCADE (purge only; trigger requires `status='PURGING'`) |
| seq | INT | ✔ | UQ `(parent_id, seq)` (chain order) |
| action | TEXT | ✔ | CK `IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED','CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED','DEVICE_REVOKED','DEVICE_REMOVED','COMMAND_ISSUED','ACTIVITY_DELETION_REQUESTED','CHILD_REQUEST_APPROVED','CHILD_REQUEST_REJECTED')` (device actions from 0003, FR-022a; `COMMAND_ISSUED` from 0008; `ACTIVITY_DELETION_REQUESTED` from 0009, FR-126: actor the parent, the client IP, target the child, `new_value {deletion_request_id, range_start, range_end}`; a deletion re-applied by the start-up replay is recorded once as actor `SYSTEM`, origin `startup:replay`, no address, R-93; `CHILD_REQUEST_APPROVED` and `CHILD_REQUEST_REJECTED` from 0010, FR-135: actor the parent, the client IP, target the child, `new_value {request_id, type, command_id}` (`command_id` null unless a grant; no note, no domain), R-100) |
| target_type | TEXT | ✔ | CK `IN ('PARENT_ACCOUNT','CHILD','DEVICE','ENROLLMENT_CODE')` |
| target_id | UUID | ✔ | no FK (survives child deletion) |
| actor_type | TEXT | ✔ | CK `IN ('PARENT','DEVICE','SYSTEM')`; rows written before 0003 become `PARENT`; no default from 0004: every writer states it |
| actor_user_id | UUID | | the requesting parent; CK set exactly when `actor_type = 'PARENT'` |
| actor_device_id | UUID | | no FK; CK set exactly when `actor_type = 'DEVICE'` (enrollment; from 0005 also the refresh-reuse revocation) |
| occurred_at | TS | ✔ | |
| source_ip_enc | ENC | | the trusted request IP. Until 0005: CK `actor_type = 'SYSTEM' OR source_ip_enc IS NOT NULL`. From 0005, for `hash_version = 3`: absent only for `SYSTEM`, or for `DEVICE` + `DEVICE_REVOKED` + origin `refresh-reuse` when no address was resolvable (constitution 1.1.0, R-39) |
| origin | TEXT | | from 0005. For `hash_version = 3`: required for `SYSTEM` (migration or job), `refresh-reuse` for the reuse revocation, otherwise NULL |
| origin_run_at | TS | | from 0005. CK `(origin IS NULL) = (origin_run_at IS NULL)` |
| previous_value | TEXT | | canonical JSON; NULL for creation. Personal fields (email, display names), every child-profile field (display name, age band, time zone), device names, and secrets appear only as `"[changed]"`; device status changes keep both values; pairing codes, fingerprints, and credentials never appear |
| new_value | TEXT | | same rule; NULL for `CHILD_DELETED`, which holds identifiers only |
| prev_hash | HASH | ✔ | |
| record_hash | HASH | ✔ | |
| hash_version | INT | ✔ | CK `IN (1, 2, 3)`; CK `hash_version = 2 OR actor_type = 'PARENT'` extended to allow 3. 1 = US1 formula (rows from before 0003); 2 = rows from 0003 until 0005, also hashing `actor_type`, `actor_user_id`, `actor_device_id`; 3 = every entry from 0005, also hashing `origin` and `origin_run_at`; no default: every writer states it (R-14, R-39) |

IX `(parent_id, occurred_at)`. Retention: for the lifetime of the parent account, deleted by the
account purge like policy audit records. Triggers: no UPDATE; DELETE only while the owner is
`PURGING`.

- **Refresh-reuse revocation** (R-39, from 0005): recorded as `actor_type = 'DEVICE'` with
  `actor_device_id` set to the revoked device, the source IP when one is resolvable, and
  origin `refresh-reuse`. It is never refused for lack of an address.
- **Legacy rows**: `SYSTEM` rows written before 0005 (hash version 2, no origin) are kept
  unchanged and verify with formula 2. The new CHECKs apply to `hash_version = 3` only.
- **0005 rebuild**: a batch rebuild keeps rows, order and the chain, and re-creates both
  triggers.

#### `admin_audit_records` (append-only)

Columns: `id`, `actor_user_id`, `action` (`PARENT_PROVISIONED`, `PARENT_DISABLED`,
`PARENT_ENABLED`, `PARENT_PURGED`, `TEMP_PASSWORD_RESET`, `CLASSIFICATION_CHANGED`,
`EXEMPTION_CHANGED`), `target_type`, `target_id`, `occurred_at`, `source_ip_enc`, `previous_value`,
`new_value`, `prev_hash`, `record_hash`. Values never contain household content.
Retention: 365 days (G-2).

#### `security_events` (append-only except retention and pseudonymization)

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| type | TEXT | ✔ | e.g. `LOGIN_SUCCEEDED`, `LOGIN_FAILED`, `ACCOUNT_LOCKED`, `LOGOUT`, `PASSWORD_CHANGED`, `RATE_LIMITED`, `ENROLLMENT_SUCCEEDED`, `ENROLLMENT_FAILED`, `DEVICE_REVOKED`, `DEVICE_REMOVED`, `DEVICE_REFRESH_REUSE`, `DEVICE_REFRESH_INVALID`, `ACCESS_DENIED`, `CSRF_FAILED`, `LATE_COMMAND_RESULT` |
| user_id | UUID | | FK users SET NULL |
| device_id | UUID | | FK devices SET NULL |
| occurred_at | TS | ✔ | IX |
| source_ip_enc | ENC | | |
| reason_code | TEXT | | machine code only, never free text |

Retention: 365 days (FR-076a). The `BEFORE UPDATE` trigger allows only setting `user_id` and
`device_id` to NULL.

User Story 7 (R-83 – R-86): no schema change (`type` has no CHECK). New writers: a parent's
revoke and removal record `DEVICE_REVOKED` / `DEVICE_REMOVED` (`user_id` the parent,
`device_id`, client IP, `reason_code` `PARENT`) in the same transaction as the change. The job
`retention_security` (every 24 h, 1 000 rows per transaction) deletes rows with `occurred_at`
older than both `now − 365 d` and the trigger's window. No read route in v1; never in the
child view; no password, token, cookie or unknown e-mail in any column (SC-032).

### 3.10 Privacy

#### `data_deletion_requests`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| parent_id | UUID | ✔ | **Owner** |
| child_id | UUID | ✔ | **no FK**: the request metadata outlives a purged child and follows its own retention (FR-079a) |
| range_start / range_end | TS | | NULL / NULL = all data |
| requested_by_user_id | UUID | | FK users SET NULL |
| idempotency_key | TEXT | | UQ `(parent_id, idempotency_key)` (R-31) |
| request_hash | HASH | | |
| scope | TEXT | ✔ | CK `IN ('ACTIVITY','CHILD')` (US8, R-88); CK a `CHILD` request has no range |
| server_status | TEXT | ✔ | CK `IN ('IN_PROGRESS','COMPLETED')`; CK `(server_status = 'COMPLETED') = (server_completed_at IS NOT NULL)` |
| server_completed_at | TS | | |
| journal_seq | INT | | sequence number of the deletion-journal line (R-32, R-93); NULL until journaled (the start-up reconciliation journals it) |
| created_at | TS | ✔ | returned by the API; list order `(created_at, id)` |

CK `range_start < range_end` when both are set. IX `(parent_id, child_id, created_at)`; partial IX
`(created_at) WHERE server_status = 'IN_PROGRESS'` (the `privacy_deletions` job). Retention:
deleted 90 days after the request is `COMPLETED` and every instruction is closed (`max(closed_at)`;
`retention_privacy`, R-95; G-3). The tombstone survives (`SET NULL`).

The household audit records the request as `ACTIVITY_DELETION_REQUESTED` (identifiers and range
only, FR-126); a child deletion as `CHILD_DELETED` (identifiers only).

#### `device_deletion_instructions`

| Column | Type | NN | Notes |
|---|---|---|---|
| id | UUID | ✔ | PK |
| deletion_request_id | UUID | ✔ | FK CASCADE |
| device_id | UUID | ✔ | FK devices CASCADE; UQ `(deletion_request_id, device_id)` |
| status | TEXT | ✔ | CK `IN ('PENDING','DELIVERED','CONFIRMED','UNCONFIRMABLE')` |
| delivered_at / confirmed_at | TS | | CK `(status = 'CONFIRMED') = (confirmed_at IS NOT NULL)`; `confirmed_at` is the server's time (the agent's `deleted_at` is validated, not stored; R-91) |
| closed_at | TS | | CK `(status IN ('CONFIRMED','UNCONFIRMABLE')) = (closed_at IS NOT NULL)`; used by retention (US8, R-88) |

IX `(device_id, status)`. `DELIVERED` is set when the WebSocket frame was written (writer callback,
conditional update) or in the REST heartbeat's transaction (R-91). A `CHILD` confirmation revokes the
device in the same transaction; any revocation or removal closes the device's open instructions as
`UNCONFIRMABLE` (in-transaction `DeviceDeactivationStep`). The device purge waits while an
instruction names the device (`DeviceReferenceChecker`).

#### `deletion_journal_state` (US8, R-88, R-93)

| Column | Type | NN | Notes |
|---|---|---|---|
| id | INT | ✔ | PK; CK `id = 1` (one row, inserted by 0009) |
| applied_seq | INT | ✔ | the highest deletion-journal sequence this database has applied; 0 from 0009 |

A restored database carries the value of its backup. At start, `applied_seq < pruned_through` of the
journal refuses the start (the database is older than the journal covers); otherwise the journal is
re-applied and `applied_seq` raised before readiness.

**Deletion journal** (file, not a table): `<OGK_DATA_DIR>/journal/deletions.jsonl`, directory `0700`,
file `0600`, owner the service user. One canonical-JSON line per deletion:
`{seq, scope, deletion_request_id, parent_id, child_id, range_start, range_end, end_local_date,
created_at}`; after pruning the first line is `{pruned_through}`. Written and fsynced after the
request's commit, before the `202`. Kept 30 days (backups: 7), pruned atomically by
`retention_privacy` (R-93, R-95).

```mermaid
stateDiagram-v2
    [*] --> PENDING : request created (device ACTIVE)
    [*] --> UNCONFIRMABLE : request created (device REVOKED/REMOVED)
    PENDING --> DELIVERED : pushed on WS / in heartbeat
    DELIVERED --> DELIVERED : re-sent until confirmed
    DELIVERED --> CONFIRMED : agent deletion.confirm
    PENDING --> CONFIRMED : confirm via heartbeat path
    PENDING --> UNCONFIRMABLE : device revoked/removed before confirming (incl. 30 days in DELETION_PENDING)
    DELIVERED --> UNCONFIRMABLE : device revoked/removed before confirming
    CONFIRMED --> [*]
    UNCONFIRMABLE --> [*]
```

`CONFIRMED` is set **only** from an agent confirmation, never inferred (user requirement §16).

### 3.11 Operations

#### `job_leases`

`name TEXT PK`, `owner TEXT NN`, `lease_until TS NN`. To acquire the lease:
`UPDATE job_leases SET owner=?, lease_until=? WHERE name=? AND lease_until < now`.

## 4. Cross-Cutting Integrity Rules

| Concern | Mechanism |
|---|---|
| FK enforcement | `PRAGMA foreign_keys=ON` on connect; a startup self-check fails if it is off |
| Cross-household access | `parent_id` on every household root, composite FKs `(child_id, parent_id)`, and `OwnerScope` predicates in every repository (R-28) |
| Atomic multi-record operations | One `BEGIN IMMEDIATE` UoW per use case (R-06) |
| Concurrent update protection | `version` / `current_version` conditional updates; partial unique indexes; conditional status transitions |
| Event deduplication | PK `(device_id, event_id)` in `event_sync_records`, with `INSERT … ON CONFLICT DO NOTHING` |
| Report performance | Composite indexes on `(child_id, ts)`, `(child_id, type, ts)`, `device_daily_usage(child_id, local_date)` |
| Retention | Chunked deletes by indexed timestamp (R-07) |
| Immutability | Triggers on `policy_versions`, `policy_audit_records`, `household_audit_records`, `admin_audit_records`, `security_events` |
| Restoration prevention | Kept sync records, independent tombstones (events and usage), the 90-day timestamp floor (R-26), and the deletion journal re-applied at every start before readiness (R-32, R-93) |
| API idempotency | Idempotency key + request hash columns with unique constraints, the refresh `rotation_key` (R-31) |
| Single instance | Exclusive OS file lock `<data dir>/ogk.instance.lock` at startup (R-02) |

## 5. Retention Summary (input to PRIVACY.md)

| Data | Retention | Deleted by | Viewers |
|---|---|---|---|
| Activity events | 90 days | `retention_activity`; parent request | Parent, the child (child view) |
| Device daily usage | 90 days | `retention_activity`; parent request | Parent, the child |
| Event sync records | `event_ts` + 90 days | `retention_activity` | System only |
| Deletion tombstones | Until `range_end` + 90 days (independent of request metadata) | `retention_privacy` | System only |
| Deletion journal (file, outside the DB) | 30 days (backups: 7 days); re-applied at every start (R-93) | `retention_privacy` | Operator only (ids, ranges and timestamps, no content) |
| Policy versions and policy audit | Life of parent account | Policy versions go with a deleted child's policy (User Story 8); otherwise none in v1: account purge is deferred with User Story 12 | Parent and the child, both with the source address (FR-123, Contract Pack v1.6.0); none for `SYSTEM` records |
| Household audit (account, child-profile, and device changes) | Life of parent account | None in v1: account purge is deferred with User Story 12 | Parent |
| Admin audit | 365 days (automatic deletion deferred with User Story 12 and its admin chain verifier, which must define verification after head records are deleted; no record reaches 365 days before December 2027) | — in v1 | Administrators only; no read route in v1 |
| Security events | 365 days | `retention_security` (User Story 7, R-84) | No read route in v1 (administrator listing deferred with User Story 12); never the child |
| Remote commands | 90 days after terminal | `retention_operational` | Parent |
| Child requests | Pending: expire after 30 days. Resolved or expired: deleted 90 days later | `retention_operational` and the expiry job | Parent, the child |
| Deletion requests and instructions | `COMPLETED` and all instructions closed + 90 days | `retention_privacy` | Parent |
| Deleted child profile (row with the name erased, placeholder age band and time zone) | Until no device row of the child remains (revocation ≤ 30 days, then the device purge 90 days later) | `purge_deleted_children` | — |
| Revoked and removed devices | 90 days after revocation or removal, once nothing refers to them (FR-021a) | `purge_removed_devices` | Parent (status filter) |
| Sessions, credentials, enrollment codes | Expiry + 24 h (revoked device credentials too: kept until their expiry, so they answer 403, F5) | `cleanup_auth` | — |
| Backups | 7 daily copies | Rotation | Operator only |

## 6. Migration Plan

The revisions follow dependency order: audit and security tables are created first because US1
already writes security events and policy audit records (tasks.md). The table definitions above
are unchanged.

| Revision | Content | First needed by |
|---|---|---|
| `0001_identity_audit` | users, sessions, security_events (FK to devices added in 0003), admin_audit_records, policy_audit_records, job_leases, audit immutability triggers | Foundational / US1 |
| `0002_households` | children (with `created_at`, `deleted_at`), household_audit_records and its triggers, `sessions.last_used_at` (added with a batch alter; `sessions` has no triggers). Deployed on the VPS (2026-12-04); never edited again | US1 |
| `0003_devices` | enrollment_codes, devices (status includes `DELETION_PENDING`), device_credentials, device_status, device_daily_usage. Adds the `security_events.device_id` FK with a batch alter. SQLite rebuilds the table, which drops its triggers, so the migration **re-creates** the `security_events` immutability and retention-window triggers in the same revision. Also (US2 decisions 2026-12-05): `enrollment_codes.consent_at` and `created_at`; rebuilds `household_audit_records` for FR-022a (new `actor_type`, existing rows `PARENT`; `actor_device_id`; nullable `actor_user_id` and `source_ip_enc` with their CHECKs, including `actor_type = 'SYSTEM' OR source_ip_enc IS NOT NULL`; extended action and target CHECKs) and **re-creates** its immutability and purge triggers; the hash chain of existing rows stays verifiable | US2 |
| `0004_audit_actor_required` | drops the `actor_type` DEFAULT `'PARENT'` and the `hash_version` DEFAULT 1 on `household_audit_records` (rebuild keeping rows, order, the hash chain, constraints and both triggers): every writer states its actor and hash version (T296) | US2 |
| `0005_policies` | domain_categories (seed of 6), domain_classifications, exempted_resources (+ initial exemption seed from the Contract Pack baseline), system_revisions, policies, policy_versions, rule tables, device_policy_state, policy-version immutability triggers. Audit (R-39, R-40): rebuilds `policy_audit_records` (aborts unless empty; adds `origin`, `origin_run_at`, `hash_version` and the actor and address CHECKs) and `household_audit_records` (adds `origin`, `origin_run_at`, `hash_version` 3 and the version-3 CHECKs), re-creating every trigger on both. Last step: the idempotent **default-policy backfill** for every live child without a child policy, with one `SYSTEM` `POLICY_CREATED` record per child (origin `migration:0005_policies`), chained per household with a frozen copy of the default profile and the hash formula (R-41). Rehearsed on a copy of the VPS backup before deployment (R-47) | US3 |
| `0006_seed_classification` | Data migration, no schema change (R-50): dataset v1 from a frozen copy of `data/classification/v1/domains.json` (≥ 200 rows, ≥ 20 per classified category), `system_revisions.classification` 0 → 1, and in the same transaction the propagation of R-51: every ACTIVE device with a state row raised by one, one `SYSTEM` `DATASET_CHANGED` record per affected child policy (origin `migration:0006_seed_classification`), chained with the frozen R-40 hash formula. Idempotent (guarded by the revision). Rehearsed on a copy of the VPS backup (R-56) | US4 |
| `0007_activity_events` | activity_events, event_sync_records (activity only since 2026-12-11; the privacy tables moved to `0009_privacy`) | US5 |
| `0008_commands` | remote_commands; rebuilds `household_audit_records` to add the action `COMMAND_ISSUED` (rows, order and hash chain kept; both triggers re-created). `child_requests` and `remote_commands.child_request_id` move to User Story 10's migration (R-69) | US6 |
| — | User Story 7 needs no migration (R-83): the security-event types are not constrained, and the history reads use the existing `(parent_id, seq)` index | US7 |
| `0009_privacy` | data_deletion_requests (with `scope`, `created_at`), deletion_tombstones (`child_id` without FK; `end_local_date`, `end_day_cleared_at`, `created_at`), device_deletion_instructions (with `closed_at`), deletion_journal_state (one row, 0); rebuilds `household_audit_records` to add the action `ACTIVITY_DELETION_REQUESTED` (rows, order and hash chain kept; both triggers re-created; `foreign_key_check` and `integrity_check` clean). Downgrade refuses while privacy rows or an `ACTIVITY_DELETION_REQUESTED` record exist. Rehearsed on a copy of the VPS backup (R-88, R-97) | US8 |
| `0010_child_requests` | child_requests (with `created_at`); `remote_commands.child_request_id` by `ADD COLUMN` with its FK (SET NULL) and CHECK, plus the partial unique index (no rebuild of `remote_commands`); rebuilds `household_audit_records` to add `CHILD_REQUEST_APPROVED` and `CHILD_REQUEST_REJECTED` (rows, order and hash chain kept; both triggers re-created); the downgrade refuses while any request, link or new action exists. Rehearsed on a copy of the VPS backup before the update (R-98) | US10 |
| — | User Story 11 needs no migration (R-110, G-7): the covering index `ix_activity_events_report(child_id, type, ts, subject_index, duration_sec)` from 0007 covers all report aggregations; benchmark p95 ≤ 54 ms on 500 000 events (100 000 for the target child) on a macOS dev machine at nice +19. `bench_reports.py` re-runs this check on the VPS before every update; p95 > 1 s blocks the update | US11 |
| `0011_blocked_app_requests` | rebuilds `child_requests` to add `executable` and the `BLOCKED_APP` type (new `type`, `domain` and `executable` CHECKs; the five indexes re-created with their names). The only referencing table, `remote_commands.child_request_id` (SET NULL), has its links saved to a temp table and written back after the rebuild, so `foreign_key_check` is clean; one transaction, so a mid-way failure leaves 0010 intact. The downgrade refuses while any `BLOCKED_APP` request exists | BLOCKED_APP (Contract Pack v1.10.0, assignment NT3) |

The chain is **strictly linear**: each revision's `down_revision` is the previous row.

- **Batch rebuilds**: any revision that rebuilds a table with a SQLite batch operation must
  re-create every trigger defined on that table.
- **Schema test at head**: `tests/integration/platform/test_schema_at_head.py` asserts at
  migration head that every expected trigger, CHECK, UNIQUE, and FK exists.

Every revision has a tested `downgrade`. CI runs `alembic upgrade head`, then
`alembic downgrade base`, then `alembic upgrade head` on an empty database, and an
`alembic check` for model and migration drift.
