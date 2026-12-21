# Phase 0 Research & Architecture Decisions

**Feature**: OpenGuard Kids Backend Management System
**Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)
**Date**: 2026-11-29

Each entry follows the format **Decision / Rationale / Alternatives considered / Trade-offs**.
Entries marked **ADR** are architecture decision records and MUST be copied into
`docs/adr/NNNN-*.md` during implementation (Constitution XVI).

All "NEEDS CLARIFICATION" items from the Technical Context are resolved below. Remaining
items that need *team confirmation* (not blockers) are collected in §9.

---

## 1. Runtime, Concurrency, and Deployment Model

### R-01 (ADR-0001) Synchronous SQLAlchemy + FastAPI thread pool

- **Decision**: Use SQLAlchemy 2.x **synchronous** ORM sessions with the `pysqlite` driver. REST
  endpoints are declared as plain `def` (FastAPI runs them in its thread pool). WebSocket handlers
  are `async def` and call use cases through `anyio.to_thread.run_sync(...)`.
- **Rationale**:
  - SQLite allows only one writer at a time; async drivers (`aiosqlite`) run each connection on a
    background thread anyway, so async gives no extra throughput and adds complexity.
  - Synchronous code is easier to type-check under `mypy --strict`, debug, and test for a
    three-person team in seven weeks.
  - The thread pool keeps blocking I/O off the event loop (Constitution XIV).
- **Alternatives considered**: `AsyncSession` + `aiosqlite` (rejected: no real concurrency gain,
  harder session lifecycle, fewer examples for SQLite edge cases); mixing sync and async repositories
  (rejected: two code paths for the same rule).
- **Trade-offs**: Thread-pool size (default 40) caps concurrent blocking requests, which is far above
  the expected load. Post-commit notifications from worker threads must hop back onto the event loop
  (R-06).

### R-02 (ADR-0002) Single-process deployment, in-memory connection registry

- **Decision**: Production runs exactly **one Uvicorn process with one worker**. The WebSocket
  connection registry, rate-limit counters, and background maintenance jobs live in that process.
- **Rationale**: Command routing to a device's WebSocket needs a shared registry. With one process
  the registry is a dict, with no broker needed (Constitution II forbids brokers without a
  justification). The expected scale (tens of households, under 200 devices) fits easily.
- **Alternatives considered**: Several workers or replicas plus Redis pub/sub for command routing and
  a distributed lock for jobs (rejected: no mandatory requirement needs them, and they add
  operational risk); sticky sessions (rejected: they still need cross-worker fan-out for
  parent-issued commands).
- **Trade-offs / limitations** (documented in README "Operations"):
  - No horizontal scaling. Scaling out later needs a pub/sub channel and a job-lease owner (the
    `job_leases` table already exists to make jobs duplicate-safe).
  - A restart drops every WebSocket. Agents reconnect with backoff, and pending commands are
    persisted (FR-061).
  - **Single-instance enforcement** (the same rule everywhere: README, plan, quickstart). When
    `OGK_ENV` is `production` or `development`, startup **refuses to run** (exit code 78) if
    either of these checks fails:
    1. `WEB_CONCURRENCY` or `OGK_WORKERS` is set to a value other than 1.
    2. The process cannot take an exclusive OS file lock on `<data dir>/ogk.instance.lock`,
       using `fcntl.flock` on POSIX and `msvcrt.locking` on Windows.

    The lock also catches `uvicorn --workers N`, a second container on the same volume, or a
    second `ogk serve`, because every extra worker process fails to get the lock and exits before
    serving. The lock is released on shutdown, and the OS releases it if the process crashes.
    `OGK_ENV=testing` skips the lock, so tests can create app instances one after another. The
    Docker entrypoint passes `--workers 1` explicitly. This uses only the stdlib and adds no
    infrastructure.

### R-03 SQLite configuration and write strategy

- **Decision**: Set these pragmas on every connection: `journal_mode=WAL`, `foreign_keys=ON`,
  `synchronous=FULL`, `busy_timeout=5000`, `temp_store=MEMORY`. Writes:
  - Every write use case opens its transaction with **`BEGIN IMMEDIATE`**, so it takes the write
    lock up front and never fails a deferred-to-write upgrade.
  - Reads use ordinary deferred transactions; under WAL they never block writers.
  - On `SQLITE_BUSY`, retry with a bounded policy (3 attempts, 50/150/400 ms jitter). If all fail,
    return HTTP 503 `DATABASE_BUSY` with `Retry-After: 1`.
  - Transactions never wrap network I/O. WebSocket sends happen only **after** commit.
  - Bulk deletes (retention, parent-requested deletion) run in **chunks of 1 000 rows**, one short
    transaction each.
- **Rationale**: These settings address SQLite's single-writer limit (Constitution V).
  `synchronous=FULL` ensures a committed transaction survives power loss before we acknowledge it
  (Constitution XIV, FR-054).
- **Alternatives considered**: `synchronous=NORMAL` (faster, but can lose the last commits on power
  loss); PostgreSQL (rejected by the constitution's stack).
- **Trade-offs**: FULL costs one extra fsync per commit, which is acceptable at this scale. The
  write throughput ceiling is roughly hundreds of small transactions per second, far above the
  load (200 devices × 1 heartbeat/min ≈ 3.3 writes/s).

### R-04 (ADR-0003) Module consolidation: 14 requested capabilities → 12 modules

| Requested capability | Module | Reason |
|---|---|---|
| Authentication & Authorization + Parent Account Management | `identity` | Same aggregate (User): credentials, sessions, lockout, roles, provisioning |
| Child Profile Management | `households` | Ownership root for children |
| Device Management & Enrollment | `devices` | Enrollment produces the Device and its credentials; one aggregate lifecycle |
| Policy Management | `policies` | Includes exemptions, compilation, signing |
| Domain Classification | `classification` | Admin-owned dataset with its own revision |
| Device Communication | `device_gateway` | WebSocket and heartbeat orchestration only; owns no tables (in-memory connection registry) |
| Activity Event Synchronization | `activity` | Ingestion plus per-device daily usage |
| Remote Command Management | `commands` | |
| Child Request Management | `child_requests` | |
| Reporting | `reporting` | Read-only queries |
| Audit & Security Events | `audit` | Policy audit, admin audit, security events (three separate stores) |
| Privacy & Data Retention | `privacy` | Deletion requests, tombstones, instructions, retention jobs |
| System Administration | *(dissolved)* | Admin endpoints live in the owning modules (`identity`, `classification`, `policies`) under a shared `/api/v1/admin` router prefix, and health checks in `platform` |

- **Rationale**: A separate "admin" module would need write access to other modules' data, which
  breaks Constitution II. Merging auth with parent accounts avoids two modules sharing one table.
- **Alternatives considered**: Exactly 14 modules (rejected: two would be empty pass-throughs);
  merging `reporting` into `activity` (rejected: reporting is read-only and also reads `commands`,
  `child_requests`, and `households` through their public interfaces).

### R-05 (ADR-0004) Module boundaries and the public-interface rule

- **Decision**: Each module exposes exactly one importable public surface,
  `ogk/modules/<name>/public.py`. It holds Protocol interfaces, frozen DTO dataclasses, and
  domain errors meant for other modules. Other modules may import **only** `public.py`. The
  composition root (`ogk/bootstrap.py`) wires the concrete implementations.
- **Enforcement**: `import-linter` contracts run in CI:
  1. *layers*: `presentation → application → domain` inside each module, with `infrastructure`
     depending inward only.
  2. *independence*: `ogk.modules.X` must not import `ogk.modules.Y` except `ogk.modules.Y.public`.
  3. *forbidden*: `**.domain` must not import `fastapi`, `sqlalchemy`, `pydantic`, or `starlette`.
- **Rationale**: Constitution I and II need machine-checked boundaries, not just conventions.
- **Alternatives considered**: Separate installable packages per module (rejected: too much
  packaging overhead for a monolith).

### R-06 (ADR-0005) Transactions across modules and post-commit notifications

- **Decision**:
  - A **Unit of Work** port (`application/ports.py: UnitOfWork`) wraps one SQLAlchemy `Session` and
    one `BEGIN IMMEDIATE` transaction. The use case that owns the business operation opens it.
  - When an operation must be atomic across modules (policy publish + audit record; request
    approval + grant command; enrollment + code consumption + security event), the owning use case
    passes its active `UnitOfWork` to the other module's public *transactional* function (for
    example `AuditRecorder.record_policy_change(uow, …)` or `CommandIssuer.issue_in(uow, …)`). That
    function builds its own repository on the shared session, so it never reaches into another
    module's repository class.
  - Side effects that must happen only after a commit (WebSocket push, connection close on
    revocation) are registered with `uow.on_commit(callback)`. Callbacks run after a successful
    commit and are scheduled onto the event loop with `anyio.from_thread.run_sync` (or
    `loop.call_soon_threadsafe`). They are best-effort; heartbeats provide eventual delivery.
- **Rationale**: Keeps transaction boundaries inside application use cases (Constitution V), makes
  them atomic (Constitution VIII: policy + audit), and uses no message broker.
- **Alternatives considered**: An outbox table plus a dispatcher (rejected for now: persisted
  command and instruction rows already act as the outbox, because heartbeats re-deliver them);
  domain events through a global bus (rejected: hidden coupling, and harder to type).

### R-07 In-process background jobs

- **Decision**: The FastAPI `lifespan` starts asyncio tasks that call use cases in the thread pool:

  | Job | Interval | Work |
  |---|---|---|
  | `expire_commands` | 10 s (US6, R-73; was 15 s) | Move overdue commands to `EXPIRED` and push nothing |
  | `retention_activity` | 1 h | Delete activity events, sync records, and daily usage older than 90 days; delete expired tombstones |
  | `retention_security` | 24 h | Delete security events and admin audit records older than 365 days |
  | `cleanup_auth` | 1 h | Delete expired sessions, credentials, and enrollment codes |
  | `retention_operational` | 24 h | Delete finished commands, resolved deletion requests, and child requests past their retention |

  Each run first takes a `job_leases` row lease (`UPDATE … WHERE lease_until < now`), so a second
  process or an overlapping run is a no-op. Every job is an idempotent, range-bounded `DELETE` or
  `UPDATE`.
- **Rationale**: Satisfies "background tasks MUST be safe against duplicate execution" without
  Celery or cron.
- **Alternatives considered**: APScheduler (rejected: one more dependency for five loops); host
  cron calling a CLI (kept as a fallback because `ogk maintenance run <job>` exists for operators).

---

## 2. Security

### R-08 Parent and admin sessions, CSRF

- **Decision**:
  - Use opaque, random 256-bit session tokens in cookie `ogk_session`, flagged `HttpOnly; Secure;
    SameSite=Lax; Path=/api`. The DB stores only `SHA-256(token)`.
  - Sessions have an absolute lifetime of 12 h that is never extended, and an idle timeout of
    30 min (FR-005, Session 2026-11-30). `sessions.last_used_at` records the last activity; the
    session resolver rejects a session whose `last_used_at` is more than 30 min old, or that is
    past its 12 h limit, as `401 SESSION_EXPIRED`, and revokes it in the same step; later use of
    the revoked session gets `401 UNAUTHENTICATED`, like a logged-out one (Contract Pack v1.1.2).
    To limit SQLite writes, `last_used_at` is written at most once per 60 s
    per session, in its own short transaction after authentication succeeds. Requests carrying
    `X-OGK-Background: 1` (the dashboard's automatic refresh) are authenticated but never update
    `last_used_at`. Logout sets `revoked_at`. A password change revokes all other sessions of that
    user.
  - **CSRF**: use a synchronizer token. On login the server creates a random CSRF token, stores
    its hash on the session, and returns it in the JSON body (and from `GET /auth/session`).
    Clients send it in `X-CSRF-Token` on every POST/PUT/PATCH/DELETE. The comparison runs in
    constant time. `SameSite=Lax` is defense in depth.
  - **Temporary password**: an admin-provisioned account receives a random 16-character temporary
    password that is valid for 72 h. While `must_change_password` is set, the session can only call
    `GET /auth/session`, `POST /auth/password`, and `POST /auth/logout`; everything else returns
    403 `PASSWORD_CHANGE_REQUIRED`.
- **Rationale**: Server-side sessions make logout and revocation immediate (FR-006), and the cookie
  flags match Constitution VI.
- **Alternatives considered**: JWT in cookies (rejected: revocation needs a server lookup anyway);
  double-submit cookie (rejected: the synchronizer token is stronger against subdomain cookie
  injection).

### R-09 Password hashing, lockout, rate limiting

- **Decision**:
  - Hash with **Argon2id** (`argon2-cffi`) using `time_cost=3, memory_cost=64 MiB, parallelism=2`,
    and rehash on login if the parameters change.
  - Passwords must be 10–128 characters (the upper bound blocks hash-DoS) and are rejected if
    they equal the email (FR-002). A new password must also differ from the current one.
  - Email addresses are trimmed and compared case-insensitively, at sign-in and at provisioning
    (the keyed blind index is computed over the normalized address).
  - **Lockout**: persistent `failed_login_count` / `locked_until` on the user. The fifth
    consecutive failure sets `locked_until = now + 15 min`. While locked, every attempt, even with
    a correct password, returns the same 401 `INVALID_CREDENTIALS` as a wrong password or an
    unknown email, after the same dummy hash verification, so a lock reveals nothing about whether
    the account exists (Session 2026-11-30). The lock is recorded as security event
    `LOGIN_FAILED` with reason `ACCOUNT_LOCKED` (internal only). The counter resets to zero on a
    successful sign-in and when a lock expires; failures do not otherwise age out.
  - **IP rate limiting**: an in-memory sliding window keyed by client IP (from the TLS peer, or from
    `X-Forwarded-For` only when `OGK_TRUSTED_PROXIES` is configured):
    - login: 20 attempts per 15 min per IP, counting every attempt, successful or not;
    - enrollment: 10 attempts per 10 min per IP;
    - device token refresh: 30 per 10 min per device.

    Exceeding a limit returns 429 `RATE_LIMITED` with `Retry-After`.
  - Unknown emails take the same time as wrong passwords (a dummy hash verification) and return the
    same `INVALID_CREDENTIALS` code.
  - **Security events for a lock**: the failure that sets the lock records `ACCOUNT_LOCKED` once;
    every attempt during the lock records `LOGIN_FAILED` with reason `ACCOUNT_LOCKED`.
  - **Lockout recovery**: an administrator's temporary-password reset also clears
    `failed_login_count` and `locked_until`. This is the recovery path when someone keeps a
    victim's account locked by sending wrong passwords on purpose (a lockout attack).
  - **Requests without a client IP** share one rate-limit bucket. This fails closed: having no
    address never escapes the limit.
- **Alternatives considered**: scrypt (allowed by the constitution; Argon2id is the OWASP first
  choice); DB-backed rate limits (rejected: write amplification on SQLite. In-memory is fine for a
  single process, and the counters reset on restart, which is acceptable because the lockout is
  persistent).

### R-10 (ADR-0006) Device credentials

- **Decision**:
  - **Access token**: opaque random 256-bit token with a TTL of **15 min**, stored as SHA-256 in
    `device_credentials(kind=ACCESS)`. It is validated on every request and every WebSocket message
    batch with one indexed lookup that also checks device status.
  - **Refresh token**: opaque random 256-bit token, valid **90 days** from issue and **rotated on
    every use**: each refresh issues a new token with a fresh 90 days, and there is no absolute cap
    on the chain (TA-04). Tokens belong to a *family*. Presenting a refresh token that was already
    used revokes every credential of the device and marks the device `REVOKED` (actor `SYSTEM`,
    household audit `DEVICE_REVOKED`), records security event `DEVICE_REFRESH_REUSE`, and requires
    re-enrollment (FR-020).
  - **Lost-response recovery (persisted, restart-safe)**: the agent sends `Idempotency-Key` with
    each refresh. When a token is rotated, the server stores the key (`rotation_key`), the time
    (`used_at`), and the successor pair (`replaced_by_id`) on the old token's row.
    - **Grace re-issue**: the old token comes back with the **same key**, within **60 s**, and the
      successor refresh token has **not been used yet**. The server revokes the unused successor
      pair and issues a fresh pair. The response is equivalent but not byte-identical.
      The pair is found exactly: each access row names the refresh row issued with it
      (`issued_with_id`, added 2026-12-05), because issue times alone cannot tell two pairs apart.
      The window counts from the first rotation and is not extended by a re-issue.
    - **Reuse**: any other repeated use of the old token is treated as reuse.
    - **No secret storage**: plaintext tokens are never stored, so a re-issue always generates new
      tokens.
  - **Binding**: the refresh request must include `device_id` and the original
    `device_fingerprint`. The server compares `HMAC(fingerprint)` with the stored value. Every
    token row carries `device_id`, and the authenticated principal is always derived from the token
    row, never from request fields. A fingerprint mismatch returns `401 REFRESH_INVALID`, records
    security event `DEVICE_REFRESH_INVALID`, and leaves the chain valid: a mismatch alone does not
    show that a token was stolen.
  - **Revocation**: revoking or removing a device revokes all of its credential rows in the same
    transaction. An `on_commit` hook closes any open WebSocket for that device with close code
    `4403`. Revoked or expired tokens fail lookup immediately (FR-022).
  - **Revocation list (course brief F5)**: revoked credential rows are kept, as hashes, until
    `expires_at + 24 h`. Lookup finds the row by hash and checks, in this order: no row → `401`;
    an expired row → `401` (`TOKEN_EXPIRED` for access, `REFRESH_INVALID` for refresh), even if it
    is also revoked; a revoked row, or a device that is not `ACTIVE` → `403 DEVICE_REVOKED`. So an
    agent that was offline when it was revoked still learns it, as long as its credential has not
    expired, and wipes its cache (US2.27). **Exception**: a `DELETION_PENDING` device (its child
    was deleted) is still served on token refresh, heartbeats, and deletion instructions
    (FR-079a); only its other routes return `403 DEVICE_DELETION_PENDING`. Revocation is
    final: no status returns to `ACTIVE`, and enrolling the same computer again creates a new
    device (FR-021).
  - **Consent**: the parent acknowledges the consent text version set in
    `OGK_CONSENT_TEXT_VERSION` when requesting a code; any other version is `422 VALIDATION_FAILED`
    and no code is issued. A parent holds at most 3 unused, unexpired codes across all children; a
    4th request is `409 ENROLLMENT_CODE_LIMIT_REACHED`. The code stores `consent_at` (the request
    time) and the version; enrollment copies both to the device and records `enrolled_at`
    separately. Removing a device withdraws consent for it (FR-016a, FR-019).
- **Rationale**: Opaque tokens make revocation immediate without a deny-list. A 90-day refresh
  lifetime covers long offline periods, such as school holidays.
- **Alternatives considered**: JWT access tokens (rejected: 15-minute revocation latency would
  break "revoked credentials MUST NOT authorize new requests"); mTLS client certificates (rejected
  for v1: PKI overhead. Listed as a future hardening option).

### R-11 (ADR-0007) Child-view authorization without exposing device credentials

- **Decision**: The Windows **agent service** (running as SYSTEM) is the only holder of device
  access and refresh tokens. The child-facing **Tray UI** gets a **child-view token** like this:
  1. The Tray UI asks the agent service over local IPC (the agent's concern; documented in the
     protocol).
  2. The agent calls `POST /api/v1/device/child-view-tokens` with its device access token.
  3. The backend issues an opaque token with `kind=CHILD_VIEW`, a TTL of 15 min, bound to
     `device_id` and `child_id`, role `child-view`, and no refresh token.
  4. The Tray UI calls `/api/v1/child-view/**` with `Authorization: Bearer <child-view token>`.

  Child-view tokens are rejected on every `/device/**`, parent, and admin route. Device tokens are
  rejected on `/child-view/**`, so each identity has exactly one route family.
- **Rationale**: Implements clarification Q2 (the child authenticates through the enrolled device)
  while keeping privileged credentials away from a process the child controls (user requirement §8).
- **Alternatives considered**: The Tray UI uses the device token directly (rejected: a child could
  extract it and impersonate the agent, for example by sending fake usage or command results);
  a child PIN (rejected by the clarification).

### R-12 Field encryption and key management

- **Decision**:
  - **AES-256-GCM** (`cryptography`) encrypts fields that identify people:
    - `users.email` and `users.display_name`;
    - `children.display_name`;
    - `source_ip` in audit and security records.

    The ciphertext format is `version(1B) | key_id_len(1B) | key_id | nonce(12B) | ciphertext+tag`. The column
    name is used as associated data (AAD), which prevents swapping ciphertexts between columns.
  - **Blind index** for login lookup: `users.email_index = HMAC-SHA256(index_key, lower(email))`,
    unique.
  - **Not encrypted**:
    - Activity `subject` (an application name or registrable domain): reports must group by it,
      it already passes the minimization rule, and it is documented in PRIVACY.md.
    - Device fingerprint: stored only as an HMAC.
  - **Keys** come from the environment or Docker secrets: `OGK_DATA_KEYS` (a JSON map of
    `key_id → base64 32 B`, plus `OGK_ACTIVE_DATA_KEY_ID`), `OGK_INDEX_KEY`, and
    `OGK_POLICY_SIGNING_KEY` (Ed25519 PEM). Configuration validation fails startup if any key is
    missing or malformed. Keys never appear in the repository, and `.env.example` holds placeholders
    only.
  - **Rotation**: add a new key id, switch the active id, and let `ogk keys reencrypt` rewrite the
    rows of **mutable** tables. Append-only audit and security tables cannot be rewritten (R-14),
    so their ciphertexts keep the old key id. A retired key therefore stays **decrypt-only** until
    `ogk keys status` reports zero rows referencing it; details in R-36.
- **Alternatives considered**: SQLCipher whole-database encryption (rejected: native build issues
  on Windows and CI; field-level encryption plus disk encryption is enough); encrypting `subject`
  (rejected: it breaks aggregation and would need client-side reporting).

### R-13 TLS and certificate pinning

- **Decision**:
  - Uvicorn terminates TLS directly (`--ssl-certfile/--ssl-keyfile`). An `ssl.SSLContext` sets
    `minimum_version = TLSVersion.TLSv1_2` and modern cipher suites.
  - Development uses a local CA (`mkcert`) or HTTP on `127.0.0.1` only when `OGK_ENV=development`.
    Startup refuses `OGK_ENV=production` without TLS material.
  - A reverse proxy (Caddy or nginx) is a documented alternative. The proxy must enforce TLS ≥ 1.2,
    and `OGK_TRUSTED_PROXIES` must be set.
  - **Pinning** (agent side, specified in `contracts/agent-sync-protocol.md`): the agent pins the
    **SHA-256 of the server certificate's SubjectPublicKeyInfo (SPKI)** and ships **two pins**
    (current and backup key). It fails closed on mismatch and never falls back to system trust
    alone. Rotating to a new key requires an agent release that contains the backup pin first.
- **Rationale**: Native TLS keeps the deployment to one container and gives the team control over
  the pinned key.

### R-14 Audit immutability and tamper evidence

- **Decision**:
  - Four separate append-only tables: `policy_audit_records`, `household_audit_records`,
    `admin_audit_records`, and `security_events`.
  - **Account and child-profile audit (FR-073a)**: changes made by an administrator to a parent
    account (provisioning, temporary-password reset) go to `admin_audit_records`. Changes made by
    the parent (password change, profile update, child create, update, and delete) go to
    `household_audit_records`, chained per household like policy audit records and kept for the
    life of the parent account. Values are canonical JSON. Personal fields (email, display names)
    and every child-profile field (display name, age band, time zone) are written only as the
    marker `"[changed]"`, never their values; passwords and tokens appear as `"[changed]"` too. A `CHILD_DELETED` record holds identifiers only, so deleting a child
    leaves none of the child's personal data in an audit record that cannot be modified.
  - **Device audit (FR-022a)**: device changes go to `household_audit_records` too: code issued,
    device enrolled, renamed, revoked, removed. `actor_type` is `PARENT`, `DEVICE` (enrollment),
    or `SYSTEM` (revocation after refresh reuse). A CHECK enforces
    `actor_type = 'SYSTEM' OR source_ip_enc IS NOT NULL`, so a parent or device entry without a
    source address is rejected by the database. Status changes keep old and new values; device
    names are written only as `"[changed]"`; pairing codes, fingerprints, and credentials never.
  - **Household hash versions (decision 2026-12-05)**: each `household_audit_records` row
    stores `hash_version`.
    - `1`: the US1 formula. It covers `actor_user_id` but not `actor_type` or `actor_device_id`.
      Only the rows written before migration 0003 use it, and a CHECK limits it to `PARENT`
      entries, so their chains keep verifying unchanged.
    - `2`: the US1 formula plus `actor_type`, `actor_user_id` and `actor_device_id`. **Every** new
      entry uses it, parent entries included. Hashing the actor only for device and system
      entries would let a parent entry's actor be rewritten without breaking the chain.
    - Relabelling a version-2 row as version 1 changes the formula and breaks the chain too.
    - Consequence: once the application has written a version-2 entry, the 0003 downgrade
      refuses (0002 would check it with the US1 formula). Going back means restoring the backup
      taken before the update. Tests: T287.
  - **Immutability**: SQLite triggers `BEFORE UPDATE` → `RAISE(ABORT)` on all four. A
    `BEFORE DELETE` trigger on `policy_audit_records` and `household_audit_records` aborts
    unless the owning parent user has
    `status = 'PURGING'` (account deletion). The retention purge for admin audit and security
    events goes through a `retention_window` check in its trigger (it deletes only rows older than
    365 days).
  - **Tamper evidence**: each policy audit record stores
    `record_hash = SHA-256(prev_hash || canonical_json(record_fields))`, chained per household.
    The hash covers **plaintext** field values (the source IP is decrypted for hashing), so it is
    independent of which encryption key protects the stored ciphertext. `ogk audit verify`
    re-computes the chain.
  - **Actor and source IP** (Constitution XII; fixes analysis finding C1):
    - A change triggered by an authenticated request, including the default policy created inside
      `CreateChild`, is recorded with that user as the actor (`actor_role = PARENT` or `ADMIN`)
      and the **trusted** request source IP. The IP is resolved once per request by the platform
      `RequestContext`, which honors `OGK_TRUSTED_PROXIES` and is passed into the use case.
    - `SYSTEM` is reserved for changes no request triggered. In v1 **no policy modification is
      system-initiated**.
    - A CHECK constraint enforces this: `actor_role = 'SYSTEM' OR source_ip_enc IS NOT NULL`.
    - An IP is never fabricated.
    - A change that needs an audit record with its source address is therefore **refused**
      when its request has no resolvable client IP: a parent's password change, profile
      update, or child create, update, or delete (household audit, FR-073a; spec edge case
      "Account or child-profile change without a client address"), and every admin change
      (admin audit). The refusal comes before anything is written, so nothing changes. The
      response is `503 CLIENT_ADDRESS_UNAVAILABLE` (Contract Pack v1.1.3): a server or proxy
      configuration problem, not a client fault, and retrying through the same path does not
      help (see `docs/deployment/client-ip.md`). An admin's own password change writes no
      audit record and is not refused.
    - **Contract rule**: every write operation that records an audit entry with a source address
      (household, admin, or policy audit) declares `'503': ClientAddressUnavailable` in
      `contracts/openapi.yaml`. Later stories (US3 onward, including policy changes) add it to
      each new audited operation in their own contract task. This includes the US2 device writes:
      code request, rename, revoke, remove, and `/device/enrollments` (a refused enrollment leaves
      its code unused). The automatic revocation after refresh reuse is never refused.
  - **System-initiated changes** (resolved 2026-12-07 by constitution 1.1.0, R-39): a change no
    request triggered (a migration, a scheduled job) records `SYSTEM`, no source IP, and its
    origin (revision id or job name, and the run time). The refresh-reuse revocation is recorded
    as the device, with its IP when known.
  - The application layer exposes no update or delete operation for audit records (FR-074).
- **Alternatives considered**: An external write-once store (overkill); a hash chain alone without
  triggers (detects tampering but does not prevent it).

### R-15 Structured logging and redaction

- **Decision**:
  - Use the stdlib `logging` module with a JSON formatter (in-house, about 40 lines). Fields: `ts`,
    `level`, `logger`, `request_id`, `operation`, `status`, `duration_ms`, `error_code`, and
    `principal_kind`.
  - A **redaction filter** drops or masks the keys `password`, `token`, `access_token`,
    `refresh_token`, `cookie`, `authorization`, `csrf`, `subject`, `key`, and `fingerprint`.
  - Request and response bodies are **never** logged.
  - Uvicorn's access log is replaced by the app's middleware log line, so query strings are never
    printed.
  - **Operational logging policy, approved by the project owner on 2026-11-29** (added after a
    client address reached staging logs). It applies to operational logs:
    1. public IPv4 and IPv6 addresses are redacted;
    2. private-network and link-local addresses are redacted;
    3. loopback and unspecified server bind addresses may appear;
    4. a client-address argument of a server log template is never rendered;
    5. recognised credential forms are redacted;
    6. request ids and legitimate operational diagnostics are preserved;
    7. authorized security audit records keep their encrypted source IP and access controls
       (R-12, R-14). They are not operational logs.
  - **How**: arguments are rendered only for allowlisted `uvicorn.error` templates and Alembic's
    migration logger (`uvicorn.error` is shared with the websockets library, whose debug messages
    carry request headers). As a last step every emitted string is sanitised. A record that cannot
    be formatted or written is replaced by a fixed notice without its content. Library handlers
    present at startup are removed, and Python's last-resort printer uses the same formatter.
  - **Limits. This is not comprehensive secret detection.**
    - Only recognised forms are removed. A secret in free text with no recognisable label or
      scheme is not detected.
    - Some forms are not recognised: for example an IPv4 address glued to a dotted number
      (`v1.10.0.0.1` also reads as a five-part version), or addresses encoded in other ways, such as
      inside host names or percent-encoding.
    - Redaction can hide a harmless word that follows a credential label (`token: signature`).
    - A handler that a library adds **after** startup bypasses the formatter. A test shows that the
      current dependencies add none while serving requests; nothing prevents it.
    - Output before logging is configured, `print`, and logs written by a platform or its edge are
      not covered.
- **Alternatives considered**: `structlog` (rejected: one more dependency; stdlib is enough).

---

## 3. Policies

### R-16 (ADR-0008) Policy integrity: Ed25519 signatures, not HMAC

- **Decision**: Sign the compiled effective policy document with **Ed25519** (`cryptography`). The
  agent holds only the public key, which is delivered at enrollment and also shipped in the agent
  installer.
- **Rationale**:

  | Criterion | HMAC-SHA256 | Ed25519 |
  |---|---|---|
  | Secret on the device | Yes (shared key) | No (public key only) |
  | A child with local admin rights could forge their own policy | **Yes** | No |
  | Per-device keys needed to limit blast radius | Yes (key distribution and rotation) | No |
  | Performance | Faster | About 50 µs per signature, negligible |
  | Library | stdlib | `cryptography` (already needed for AES-GCM) |

  The threat model includes a technically capable child tampering with the local policy cache.
  HMAC cannot prevent that.
- **Alternatives considered**: HMAC with a per-device key (rejected: the key would still be on the
  attacked device); RSA-PSS (rejected: larger keys and signatures for no benefit).

### R-17 Deterministic serialization

- **Decision**: Use **canonical JSON following RFC 8785 (JCS)**, restricted to integers, strings,
  booleans, arrays, objects, and null. **Floats are forbidden** in policy documents: quotas are
  integer minutes and the schedule is a 336-character `"0"/"1"` string. Object keys are sorted by
  code point, there is no insignificant whitespace, the encoding is UTF-8 with NFC-normalized
  strings, and arrays are sorted by an explicit key before serialization (rules sorted by
  `(action, match_type, value)`). The in-house serializer is about 60 lines and covered by
  property-based tests (`hypothesis`).
- **Rationale**: Byte-identical output is required for signature verification (FR-040,
  Constitution VIII). Banning floats removes the hardest part of JCS.
- **Alternatives considered**: Signing protobuf or CBOR (rejected: an extra schema toolchain for
  the agent team).

### R-18 (ADR-0009) Policy versions, effective policy, and anti-rollback revision

- **Decision**:
  - **Policy**: a mutable header, either child-scope (exactly one active per child) or device-scope
    (at most one active per device, as an override).
  - **PolicyVersion**: an immutable snapshot with `version` = 1, 2, 3, … per policy. Its rules live
    in normalized child tables that are copied for each version (copy-on-write).
  - **Publishing** uses optimistic concurrency: the request carries `expected_version`, and the
    write is `UPDATE policies SET current_version = current_version + 1 WHERE id = :id AND
    current_version = :expected`. If 0 rows change, the server returns 409
    `VERSION_CONFLICT` (FR-041).
  - **EffectiveDevicePolicy** (`device_policy_state`): for each device it stores the governing
    `policy_id` and `version` and a monotonically increasing **`effective_revision`**. Any change to
    an input of the compiled document increments it:
    - a publish of the governing policy;
    - an override created or removed;
    - a new classification dataset revision;
    - a new exemption-set revision.
  - The agent compares **`effective_revision` only**. It rejects any document whose revision is
    lower than the one it has applied, or whose signature or `device_id` does not match.
- **Rationale**: Switching from a device override (say version 7) back to the child policy (say
  version 3) would otherwise look like a rollback. A per-device revision counter makes every switch
  strictly increasing (user requirement §10).
- **Alternatives considered**: Global timestamps (rejected: clock dependence); a hash comparison
  only (rejected: it cannot order two documents).

### R-19 Exemptions and rule precedence

- **Decision**:
  - The **exempted resource set** is global, changed only by release and migration in v1
    (administrator management is deferred with User Story 12), seeded with neutral educational and
    emergency resources (placeholder entries in tests). Its revision is tracked in
    `system_revisions('exemptions')`.
  - **Compile-time precedence**, from highest to lowest (revised 2026-12-10, Contract Pack
    v1.4.0: time limits are absolute):
    1. exempted (`EXEMPTION`);
    2. LOCK command in force (`LOCK_COMMAND`, reserved before remote commands are built);
    3. schedule or quota lock (`SCHEDULE_OR_QUOTA`);
    4. explicit allow rule (`ALLOW_RULE`);
    5. explicit block rule (`BLOCK_RULE`);
    6. blocked category (`CATEGORY_BLOCK`);
    7. default allow (`DEFAULT_ALLOW`).

    A LOCK command, a restricted schedule slot and an exhausted quota block everything except
    exempted resources; allow and block rules apply only while use is permitted. (Before
    2026-12-10 the array put allow and block rules above the schedule and quota lock, which let an
    allowed site through at bedtime; the order and the sentence now agree.)
  - **Validation**: a block rule that *exactly* matches an exempted resource is rejected with 422
    `EXEMPTION_CONFLICT`. A broader rule that would cover an exempted resource (a parent domain with
    `include_subdomains`, or a blocked category that contains an exempted domain) is accepted with a
    `warnings[]` entry, `EXEMPTION_PRESERVED`, and the exemption still wins at compile time
    (FR-038, SC-012).
  - `LOCK` commands and agent session locks keep exempted resources reachable. The compiled document
    carries `exemptions[]` so the agent can enforce this.
  - **Prolonged offline enforcement** (verified): every signed document carries the full
    `exemptions[]`, and the agent enforces its last valid document indefinitely. Exemptions
    therefore stay in force through quota locks, schedule locks, LOCK commands, expired device
    credentials, and revocation-pending periods.
    - **No valid document**: if the agent has none (for example a corrupted cache), it falls back
      to the installer-embedded baseline exemption list and never to "block everything".
    - **Removed exemption**: removing an exemption reaches an offline device only on its next sync,
      so the offline device errs on the side of access to educational and emergency resources.
    - **Test coverage**: agent-sync-protocol §5 and §9 state these rules, and the simulated agent's
      `offline_long` profile asserts them.

### R-20 (ADR-0010) Policy propagation within 60 seconds

- **Decision**: **Push first, heartbeat as fallback.** After a publish commits, an `on_commit` hook
  sends `policy.updated {effective_revision}` to every affected connected device. The agent then
  fetches `GET /device/policy`. Heartbeats (every 60 s) carry `sync_required` for devices without a
  live WebSocket.
- **Design latency budget** (connected device). These are **estimates used for design, not
  measured results**. The target is validated by the SC-003 acceptance tests: simulated agent in
  week 4, real agent in week 7.

  | Step | Budget |
  |---|---|
  | Publish transaction commit | ≤ 0.2 s |
  | WS push | ≤ 0.5 s |
  | Agent fetch and verify | ≤ 2 s |
  | Agent apply (agent-side) | ≤ 5 s |
  | **Estimated total** | **≈ 8 s (target ≤ 60 s)** |

- **Heartbeat-only path** (see R-44, resolved 2026-12-07): worst case = 60 s
  heartbeat interval + fetch + apply, about 61 s plus the apply time (R-44), which **would exceed 60 s**. SC-003 / NFR-011 are therefore defined and tested for *connected* devices,
  meaning devices with an open WebSocket, as the spec states. Without a socket, the agent should
  reconnect immediately, and protocol guidance says to send heartbeats over the WebSocket.
- **Alternatives considered**: Shortening the heartbeat to 30 s (rejected: the constitution fixes
  60 s, and it doubles write load); long polling (rejected: WS is already required for commands).

---

## 4. Device Communication and Commands

### R-21 WebSocket design

- **Decision**:
  - **Connection**: one socket per device at `wss://<host>/api/v1/device/ws`, authenticated with an
    `Authorization: Bearer <access token>` header on the upgrade request. The token never goes in
    the URL, so it never reaches logs.
  - **Superseding**: a new connection for the same device closes the old one with `4409`.
  - **Token expiry**: the agent sends `auth.refresh {access_token}` with a new access token before
    expiry. The server sends `auth.expiring` 60 s before expiry, and on expiry closes the socket
    with `4401`.
  - **Revocation**: an `on_commit` hook closes the socket with `4403`. Every inbound message is also
    re-authorized against a revocation status kept in memory per connection, which the hook updates.
  - **Heartbeats**: sent as WS messages, processed by the same use case as
    `POST /device/heartbeats`.
  - **Message format**: JSON text frames ≤ 64 KiB, with an envelope containing `type`, `id`, `ts`,
    and `payload`. Unknown types are answered with `error`; malformed frames close the socket with
    `4400`.
  - Full contract: [contracts/websocket-protocol.md](./contracts/websocket-protocol.md).
- **Alternatives considered**: Authenticating with a first message (kept as an alternative if a
  proxy strips headers); a token in the query string (rejected: logs).

### R-22 (ADR-0011) Command lifecycle, ordering, and supersession

- **Decision**:
  - **Ordering**: each device has a monotonically increasing `command_seq`, and each command gets
    the next value inside the issuing transaction.
  - **States**: `PENDING → DELIVERED → ACKNOWLEDGED → EXECUTED | FAILED`. Any non-terminal state
    can also move to **`EXPIRED`** or **`SUPERSEDED`**.
  - **Supersession**: a new `LOCK` or `UNLOCK` supersedes every earlier non-terminal `LOCK` or
    `UNLOCK` for the same device. `GRANT_EXTRA_TIME` never supersedes and is never superseded,
    because grants are additive. The agent also refuses to execute a lock-family command whose
    `seq` is lower than the highest lock-family `seq` it has already executed, which protects
    against out-of-order delivery.
  - **Expiry**: `LOCK` and `UNLOCK` expire at `created_at + 10 min`. `GRANT_EXTRA_TIME` expires
    at the **next local midnight** in the child's time zone. The server sweeps every 15 s, and the
    agent checks `expires_at` (corrected for clock skew using `server_time`) before executing.
  - **Duplicate protection**:
    - the agent keeps executed command ids (30 days);
    - the server's ack and result handlers are idempotent, so a repeated result for a terminal
      command returns 200 without changing state;
    - parent POSTs take an optional `Idempotency-Key`.
  - **Delivery**: commands are sent immediately after commit if the device is connected. On every
    (re)connect and every heartbeat, all non-terminal, non-expired commands are re-sent in `seq`
    order. A command that is `DELIVERED` but not acknowledged is re-sent, and the agent dedupes it.
  - **Restart recovery**: all state is in the DB, so on reconnect the server re-sends.
  - **Reporting**: `EXECUTED` is set **only** from the agent's `command.result` (FR-059).
- **Design budget for the 5-second acceptance target** (connected device; estimates, **not
  measured**): commit 0.2 s + push 0.3 s + agent execution about 1–2 s + result 0.3 s. To be
  measured by the SC-004 acceptance tests (20 trials), first with the simulated agent and then
  end-to-end with the real agent.

---

## 5. Activity Events and Usage

### R-23 (ADR-0012) Event idempotency and separate sync metadata

- **Decision**:
  - The batch request wraps each event: `{"event_id": "<UUIDv4>", "event": {seven permitted
    fields}}`. The agent generates `event_id` once and stores it with the cached event, so it stays
    the same across retries.
  - The `event` object is validated with `extra="forbid"`. Any additional key rejects **that
    event** with `PROHIBITED_FIELD` (FR-048), and neither the key name nor its value is echoed.
  - **Storage**:
    - `activity_events` holds exactly the seven fields plus a surrogate integer PK;
    - `event_sync_records(device_id, event_id) PK` holds the dedup metadata (`outcome`, `event_ts`,
      `received_at`, `activity_event_id`).
  - **Per-event outcomes**:

    | Outcome | Meaning | Agent action |
    |---|---|---|
    | `ACCEPTED` | Stored | Drop from cache |
    | `DUPLICATE` | Same `event_id` already processed | Drop |
    | `DISCARDED` | Valid, but inside a deleted range or past retention | Drop, never resend |
    | `REJECTED` | Permanent validation failure, with a reason code | Drop, record locally without content |

  - **Batch-level outcomes**:

    | Status | Meaning | Agent action |
    |---|---|---|
    | 401/403 | Authentication | Refresh or re-enroll |
    | 413 `BATCH_TOO_LARGE` (> 500 events or > 512 KiB) | Batch too big | Split |
    | 422 `MALFORMED_BATCH` | Batch cannot be parsed | Fix |
    | 429 / 503 | Retryable | Exponential backoff, max 6 attempts per cycle |

  - The whole batch commits in **one short transaction** (≤ 500 inserts, < 100 ms). The response is
    sent only after commit (FR-054).
- **Confirmed 2026-12-11 (US5)**: the dedup key is the contract's `event_id`, unique per device
  (`event_sync_records` PK `(device_id, event_id)`); an `event_id` already recorded is
  `DUPLICATE` whatever the body; `batch_id` is echoed only.
- **Rationale**: Event-level idempotency is confirmed (user requirement §5). Separating the dedup
  metadata keeps the event record restricted to the seven fields (Constitution VII and X).
- **Alternatives considered**: A content hash of the seven fields as the key (rejected: two
  legitimate identical events would collapse, for example two `quota_warning` events in the same
  second); batch-level idempotency only (rejected: it does not survive re-batching after a
  partial failure).

### R-24 Event validation rules

| Rule | Detail | Reason code |
|---|---|---|
| Fields | Exactly the 7 keys | `PROHIBITED_FIELD` / `MISSING_FIELD` |
| `device_id` | Equals the authenticated device | `DEVICE_MISMATCH` |
| `child_id` | Equals the device's enrolled child | `CHILD_MISMATCH` |
| `type` | One of the 9 types | `INVALID_TYPE` |
| `ts` | RFC 3339 UTC; `now − 90 d ≤ ts ≤ now + 5 min` | `TS_IN_FUTURE` (reject) / older than 90 d → `DISCARDED` |
| `duration_sec` | Integer, 0 ≤ d ≤ 86 400; must be 0 for `domain_query`, `blocked_*`, `quota_warning`, `locked`, `unlock_request`, `override_granted`, `app_start` | `INVALID_DURATION` |
| `subject` (app types) | 1–128 chars, regex `^[A-Za-z0-9 ._()+\-]+$`, no path separators, no `://` | `INVALID_SUBJECT` |
| `subject` (domain types) | Lowercase IDNA A-label, ≤ 253 chars, equal to its **registrable domain** (eTLD+1) per the public-suffix list, no port, path, `@`, or scheme | `INVALID_SUBJECT` |
| `subject` (other types) | Empty string, or an app name for `locked` / `quota_warning` | `INVALID_SUBJECT` |
| `policy_id` | A policy (any version, including a retired override) belonging to this child or this device | `UNKNOWN_POLICY` |
| Deleted range | `ts` inside a tombstone for (child, device) | `DISCARDED` |

- **Public-suffix list**: `tldextract` with its **bundled snapshot** and network fetching
  disabled (`suffix_list_urls=()`).
- **Revised 2026-12-11 (US5, Contract Pack v1.4.1)**: an application subject follows the FR-101
  executable-name rule (a bare file name, lower-case, ending in `.exe`, no path separator), not
  the wider pattern above; a domain subject follows FR-102 and must equal its own registrable
  domain; `locked` and `quota_warning` take an executable name or the empty string;
  `unlock_request` and `override_granted` the empty string. `duration_sec` is non-zero only for
  `app_stop`. All failures keep the contract's reasons `INVALID_SUBJECT` / `INVALID_DURATION`.
  The check order is fixed in R-59.

### R-25 (ADR-0013) Screen-time measurement source and report semantics

- **Decision**:
  - **Screen time** (daily and weekly, per device) comes from the agent's **heartbeat-reported
    per-device daily usage** (`usage_today_sec` for `local_date`), stored in `device_daily_usage`.
    The agent measures active, unlocked time. The server keeps the max value seen for
    (device, local_date), because the value never decreases within a day.
  - **Aggregated screen time** across devices is the **sum of per-device values**, labelled "sum of
    per-device screen time (simultaneous use on two devices is counted twice)".
  - **Top applications** are ranked by the summed `duration_sec` of `app_stop` events and labelled
    "application running time". Applications can overlap, so this is **not screen time**, and the
    report never presents it as such.
  - **Top domains** are ranked by the count of `domain_query` events and labelled "DNS lookups".
    They are never shown as time (FR-071).
  - **Blocked counts** count `blocked_app` and `blocked_domain` events.
  - Day buckets use the child's IANA time zone, and weeks run Monday–Sunday.
- **Rationale**: The seven-field event schema cannot produce non-overlapping screen time.
  Heartbeat usage is the only source that measures it directly (FR-028).
- **Limitation**: If an `app_stop` event never arrives (for example after a crash), that session's
  running time is lost. Daily usage for days when a device was offline arrives only through the
  agent's next heartbeat for that date. The agent sends `usage_backfill[]` for up to 7 previous days
  (see the agent protocol).
- **Privacy**: `device_daily_usage` is listed in PRIVACY.md, follows the 90-day retention, and is
  included in parent deletion requests.
- **Revised 2026-12-11 (US5)**: `subject` is stored encrypted (AES-GCM) with an HMAC blind index
  (R-58). Top applications and top domains are grouped and ranked in the database by
  `subject_index` (sum of `duration_sec` of `app_stop`, count of `domain_query`, in the child's
  day buckets); only the shown rows (at most 10 per list) are decrypted, from any one ciphertext
  of the group. Events never feed screen time (FR-113).
- **Consistency rules** (accepted decision G-5):

  | Concern | Rule |
  |---|---|
  | Offline backfill | A heartbeat carries `usage` for today plus `usage_backfill[]` for ≤ 7 previous local dates. Older days are not recovered (spec assumption) |
  | Deduplication | The value is cumulative per (device, local_date), and the server stores `max(existing, reported)`. A repeated or reordered heartbeat cannot double-count, and an older lower value cannot lower the stored value |
  | Validation | `local_date` within [child-local today − 7 d, today + 1 d] (clock-skew tolerance) is stored, and other dates are silently dropped; `0 ≤ used_sec ≤ 86 400`, otherwise 422 (R-45) |
  | Retention | Rows whose `local_date` is older than 90 days are deleted. Backfill for a date older than 90 days is discarded |
  | Deletion | See R-26 (usage rule) |
  | Restore | See R-32 |

### R-26 (ADR-0014) Deletion without restoration

> **Revised 2026-12-14 (User Story 8, spec FR-127 – FR-131; details in R-88 – R-97).** Server
> deletions run in the `privacy_deletions` job (R-89), not inline; the usage rule below keeps the
> deletion day's usage only while that date is still *today* (R-90); the child row is erased with
> constant placeholders, its devices are revoked by `revoke_deleted_child_devices` and the row
> is purged only after its devices are purged (R-92). The struck items are marked below.

- **Decision**: A parent deletion request runs as follows:
  1. **Tx 1**: insert the `data_deletion_request`, a `deletion_tombstone` (child, optional range),
     and one `device_deletion_instruction` per device of the child. Devices whose status is
     `ACTIVE` get `PENDING`; `REMOVED` and `REVOKED` devices get `UNCONFIRMABLE`.
  2. **Chunked deletes** of `activity_events` and `device_daily_usage` in the range, using
     `event_sync_records.activity_event_id → NULL`. The sync rows are **kept**, so a re-submission
     returns `DUPLICATE` and nothing is restored.
  3. **Final tx**: set `server_completed_at`.
  4. Instructions are pushed immediately and also included in heartbeats. The agent replies with
     `deletion.confirm`, and only then is the instruction marked `CONFIRMED` (FR-081).
  5. While step 2 is running, report queries exclude tombstoned ranges.
- **Usage rule** (revised 2026-12-14, R-90; spec FR-127):
  - On deletion, server-side `device_daily_usage` rows are deleted for every child-local date that
    intersects the range, **except** the date containing `range_end` while that date is still
    today in the child's time zone.
  - Heartbeat usage for any date the tombstone covers is **discarded**, and nothing is stored.
  - The date containing `range_end` (normally *today*, for an "all data" request) is accepted
    **only while it is still today** in the child's time zone: today's cumulative counter is live
    enforcement state, needed so the quota keeps working after deletion. When that date ends, its
    row is deleted and every later report for it is discarded. ~~Later reports for that date are
    accepted again.~~ (A child deletion deletes all usage at once, today's included.)
  - The deletion instruction tells the agent to delete its usage **history** for the range.
  - This trade-off is documented in PRIVACY.md.
- **Retention**:
  - **Tombstones are independent of the request row.** `deletion_request_id` uses
    `ON DELETE SET NULL`, so deleting request metadata never removes a tombstone. A tombstone is
    deleted only when `range_end + 90 d < now`, which is exactly when the 90-day `ts` floor alone
    guarantees non-restoration (G-3).
  - Sync records are kept until `event_ts + 90 d`.
  - Deletion-request metadata and instructions are deleted **90 days** after all instructions
    reach a terminal state (G-3).
- **Child deletion (FR-079a, Session 2026-11-30)**:
  1. **Tx 1**: set `children.deleted_at` and overwrite `display_name_enc` with the encryption of
     an empty string (soft delete; every `OwnerScope` query adds `deleted_at IS NULL`, so the child
     returns 404 immediately). In the same transaction, write a `data_deletion_request` covering all
     data and a tombstone with no range start, move every `ACTIVE` device of the child to
     `DELETION_PENDING`, create one deletion instruction per device, and write the `CHILD_DELETED`
     household audit record (identifiers only).
  2. **Chunked deletes** of the child's activity events, daily usage, policies, child requests,
     and remote commands, as in step 2 above.
  3. **Devices**: a `DELETION_PENDING` device may refresh its tokens, connect over WebSocket,
     send heartbeats (usage is ignored), and receive and confirm deletion instructions. Every other
     device route (policy fetch, event batches, command acknowledgements and results, child-view
     tokens) returns 403 `DEVICE_DELETION_PENDING`. The instruction carries `scope: CHILD`, and the
     agent stops enforcing policy and stops recording events when it receives it
     (agent-sync-protocol §8). On confirmation, or 30 days after the request, the device becomes
     `REVOKED` (an unconfirmed instruction becomes `UNCONFIRMABLE`). An agent that receives a
     revoked response wipes its local cache, which covers devices offline for more than 30 days
     (agent-sync-protocol §9).
  4. **Purge** (revised 2026-12-14, R-92): the `purge_deleted_children` job deletes the child row
     once **no device row of the child remains**: the revoked devices are purged by
     `purge_removed_devices` (90 days after revocation, after their credentials left the
     revocation list), so a revoked device keeps answering 403 `DEVICE_REVOKED` until then.
     ~~Cascading to devices and credentials once all devices are `REVOKED` or `REMOVED`~~ (that
     would turn the agent's 403 into a 401 and the agent would never wipe).
  5. **Survivors**: `deletion_tombstones.child_id` and `data_deletion_requests.child_id` have no
     cascading FK, so the tombstone and the request metadata outlive the child row and follow their
     own retention.
- **Alternatives considered**: Soft-delete flags on events (rejected: the data would still be
  stored). For child deletion, revoking devices immediately (rejected: a revoked device cannot
  receive its deletion instruction, FR-022, so the agent cache would never be cleared).

---

## 6. Data and API Conventions

### R-27 Identifiers, time, pagination, errors

- **IDs**: UUIDv4 stored as `TEXT(36)`. `activity_events` uses `INTEGER PRIMARY KEY` for
  compactness and is never exposed.
- **Time**: all instants are UTC. A TypeDecorator stores ISO-8601 `YYYY-MM-DDTHH:MM:SS.ffffffZ`,
  which sorts lexicographically. Local dates are `YYYY-MM-DD`. Time zones use the stdlib `zoneinfo`
  with the `tzdata` package, so behavior is identical on Windows and slim containers.
- **Clock and ID providers** are injected ports (`Clock`, `IdGenerator`) so tests are deterministic.
- **Pagination**: keyset cursors (`?limit=1..100`, default 50, plus an opaque `cursor`
  that encodes `(sort_key, id)` base64url and is integrity-protected with HMAC). Responses are
  `{"items": [...], "next_cursor": "..."|null}`.
- **Errors**: `{"error": {"code": "UPPER_SNAKE", "message": "...", "request_id": "...", "details":
  [{"field": "...", "issue": "..."}]}}`. Validation errors map to 422 with field paths. Rejected
  values are **never** echoed back.
- **Existence hiding**: another household's resource returns **404 `NOT_FOUND`**, the same as a
  missing one (NFR-004).

### R-28 Ownership enforcement at the data-access layer

- **Decision**:
  - Every repository method that loads household data takes an **`OwnerScope`** value object, one
    of:
    - `ParentScope(parent_id)`;
    - `ChildViewScope(child_id, device_id)`;
    - `DeviceScope(device_id, child_id)`.

    The method adds the matching `WHERE` predicate (`parent_id = :p`, `child_id = :c`, …).
  - There are no unscoped household queries outside the `privacy` retention jobs, which are
    system-scoped and audited in logs.
  - `devices.parent_id` is denormalized and kept consistent with a composite FK `(child_id,
    parent_id) → children(id, parent_id)`.
- **Rationale**: Constitution VI requires ownership validation at the data-access layer, not just
  in controllers.

### R-29 Account lifecycle (admin)

- **Decision**:
  - Admins can **disable** a parent: sessions are revoked, the parent's devices keep enforcing their
    cached policy, and enrollment is blocked. They can also **re-enable** the parent.
  - Admins can **purge** a parent, but only when the account is disabled:
    1. set `users.status = PURGING`;
    2. revoke all device credentials and close their sockets;
    3. delete household data in chunks (children cascade to devices, policies, events, and audit
       records; the trigger allows the audit deletion because the status is `PURGING`);
    4. null out `user_id` on security events (they are kept ≤ 365 days, pseudonymized);
    5. delete the user row.

    Admins never see household content during any of these steps.
- **Agent-side data on revocation, removal, or purge**: the agent receives close code `4403` or
  `403 DEVICE_REVOKED`, either immediately or on its next connection. It must then delete its
  cached activity events, usage history, request drafts, and credentials, because it can no longer
  upload them (agent-sync-protocol §9). The backend reports those devices' deletion as
  `UNCONFIRMABLE` and never as confirmed.
- **Disabled accounts**: devices keep authenticating, sending heartbeats, and enforcing policy.
  Only parent actions are blocked (FR-087).
- **Journal**: each purge is appended to the deletion journal (R-32).
- **Spec**: now covered by FR-087 and FR-088 (accepted decision G-1).

### R-30 Testing tooling

- **pytest**, `pytest-cov` (fail under 80 %), `httpx` / FastAPI `TestClient` (REST and WS),
  `hypothesis` (canonical JSON, schedule validation, subject validation).
- **Database isolation**: a temporary SQLite **file** per test module (not `:memory:`, because WAL
  and concurrency behavior must be real), migrated by Alembic once per session, then copied for
  each test.
- **Concurrency tests**: `concurrent.futures.ThreadPoolExecutor` with 2–10 threads racing on
  enrollment, publish, and approve against the file DB.
- **Simulated agent** (`tests/agent_sim/`): a scriptable client implementing the full agent
  protocol (enroll, WS, heartbeat, verify signatures, execute commands, events, deletion). It is used
  for backend-side end-to-end tests and latency measurements.

### R-31 (ADR-0015) API idempotency: every guarantee is persisted

Every operation the contracts call safe to retry is backed by database state, so it survives a
restart (NFR-016). There is no in-memory idempotency cache and no generic response store; storing
responses would mean storing plaintext secrets.

| Operation | Mechanism | Replay result |
|---|---|---|
| `POST /children` | `children.idempotency_key` + `request_hash`, UQ `(parent_id, idempotency_key)` | 200 with the current child, header `Idempotent-Replayed: true` |
| `POST /devices/{id}/commands` | `remote_commands.idempotency_key` + `request_hash`, UQ `(issued_by_user_id, idempotency_key)` | 200 with the current command state |
| `POST /children/{id}/activity-deletions` | `data_deletion_requests.idempotency_key` + `request_hash`, UQ `(parent_id, idempotency_key)` | 200 with the current deletion request |
| `POST /child-view/requests` | `child_requests.idempotency_key` + `request_hash`, UQ `(device_id, idempotency_key)` | 200 with the current request |
| `POST /device/tokens/refresh` | `device_credentials.rotation_key` (R-10 grace re-issue) | Fresh equivalent pair within 60 s |
| `POST /device/event-batches` | `event_sync_records` PK `(device_id, event_id)` | Per-event `DUPLICATE` |
| Heartbeat | `max()` usage merge; status overwrite | Naturally idempotent |
| Command ack and result, deletion confirm | Conditional state transitions; terminal states are immutable | Current status |
| Approve / reject request | Conditional `WHERE status='PENDING'` | 409 `REQUEST_ALREADY_RESOLVED` (not a duplicate effect) |
| Policy publish | `expected_version` | 409 `VERSION_CONFLICT` on a retry after success; the client re-reads |
| Enrollment | Single-use code | Not retry-safe by design: a lost response needs a new code (agent-sync-protocol §3) |

- The same key with a different body (`request_hash` mismatch) returns 422
  `IDEMPOTENCY_KEY_REUSED`.
- A key stays effective for as long as the created row exists, which is at least 24 h. That
  satisfies the "≥ 24 h" contract wording.
- **Removed**: `Idempotency-Key` on `POST /admin/parents`. Email uniqueness already prevents
  duplicates (409 `EMAIL_ALREADY_EXISTS`), and replaying the one-time temporary password would
  need storing it. The admin uses `temporary-password` reset instead.
- **Removed**: the batch-level `Idempotency-Key` on event uploads. Correctness relies on
  `event_id` only.

### R-32 (ADR-0016) No restoration of deleted data from backups

> **Revised 2026-12-14 (User Story 8, spec FR-129; details in R-93, R-94).** The journal is
> re-applied at **every** start before readiness, so any restore path is covered, including the
> vps.md rollback that copies a backup file into place. The `ogk backup restore` command, the
> `restore-pending` marker and `ogk privacy replay-deletions --since` of the first version are
> dropped (none was built).

- **Decision**: maintain an append-only **deletion journal** at
  `<OGK_DATA_DIR>/journal/deletions.jsonl` on the same volume as the database but outside the
  database file, so a restore never rolls it back.
  - **Contents**: one line per deletion (activity-data deletion or child deletion; the account
    purge of User Story 12 later), with identifiers, ranges, a date and timestamps only (R-93).
    There is no activity content and no personal field.
  - **Durability**: each line is written and fsynced **after** the transaction that created the
    request commits and **before** the `202` response; a request committed without its line is
    journaled by the start-up reconciliation (R-93).
  - **Lifetime**: entries are kept for **30 days**, against backups kept for **7 days**
    (`deploy/vps/ogk-backup.sh`, `KEEP_DAYS=7`): a 23-day margin.
  - **Coverage guarantee**: the database records the highest journal sequence it has applied
    (the single row of `deletion_journal_state`). If a database is older than the journal covers
    (its sequence is below the journal's pruned-through sequence), the start is refused with a
    clear error; the operator restores a newer backup.

  At every start, before any job starts and before the app accepts connections, the service
  re-applies the journal idempotently: it re-creates missing requests, tombstones and
  instructions, re-applies child erasures, completes every server deletion, and records the new
  sequence; the service never reports ready until this is done (no connection is accepted, or
  readiness answers 503).
- **Why this is sufficient**:
  - Deleted events cannot come back from agents, because agents deleted their caches and keep
    local tombstones.
  - Events uploaded after the backup are lost, which is the documented point-in-time limitation.
  - Re-uploads of events that were never deleted are accepted normally.
  - Usage history for deleted dates is discarded by the R-26 usage rule once the tombstone is
    replayed.
- **Alternatives considered**: storing the journal inside SQLite (rejected: the backup would roll
  it back too); not supporting restore (rejected: Constitution XIV and operational need); an
  explicit restore command with a marker file (rejected 2026-12-14: a plain file copy, as in the
  vps.md rollback, would bypass it).

---

## 6a. Post-Analysis Decisions (2026-11-29)

### R-33 (ADR-0017) Acyclic module dependency graph and consumer-owned ports (fixes D1, D2)

- **Decision**: modules form a strict layer order. A module may import only the `public.py` of a
  module in a **lower** layer. Modules in the same layer are independent of each other.

  | Layer (top → bottom) | Modules |
  |---|---|
  | 9 | `device_gateway` |
  | 8 | `reporting` |
  | 7 | `activity`, `child_requests` |
  | 6 | `commands`, `privacy` |
  | 5 | `devices` |
  | 4 | `policies` |
  | 3 | `classification`, `households` |
  | 2 | `identity` |
  | 1 | `audit` |

  ```mermaid
  flowchart TB
    GW[device_gateway] --> DEV[devices]
    GW --> POL[policies]
    GW --> CMD[commands]
    GW --> PRV[privacy]
    REP[reporting] --> ACT[activity]
    REP --> REQ[child_requests]
    REP --> DEV
    REP --> HH[households]
    ACT --> PRV
    ACT --> POL
    ACT --> CLS[classification]
    REQ --> CMD
    REQ --> DEV
    CMD --> DEV
    CMD --> HH
    PRV --> DEV
    DEV --> POL
    DEV --> HH
    POL --> HH
    POL --> CLS
    HH --> AUD[audit]
    CLS --> AUD
    ID[identity] --> AUD
    POL --> AUD
    DEV --> AUD
  ```

- **Upward calls are inverted** through narrow Protocols that the *calling* (lower) module owns.
  The higher module implements each one in its infrastructure, and `bootstrap.py` wires it. Every
  port that takes part in a business transaction receives the active `UnitOfWork`, so the operation
  stays atomic (R-06).

  | Port (owner → implementer) | Purpose |
  |---|---|
  | `households.ChildPolicyInitializer` → `policies` | Create the default policy inside the `CreateChild` transaction |
  | `policies.DeviceScopeReader` → `devices` | Device ownership, status, and child for override and `GetDevicePolicyView` |
  | `classification.DatasetChangeListener` → `policies` | *Deferred with User Story 12 (out of v1): not built; migration 0006 raises revisions itself (R-51).* Bump revisions and write household audit records (P-1) on dataset change |
  | `devices.DeviceConnectionTerminator` → `device_gateway` | Close the socket with 4403 after commit on revoke or remove |
  | `devices.PresenceProvider` → `device_gateway` | Online status |
  | `devices.DeviceDeactivationStep` → `commands` | In the revoke/remove transaction: close open commands (R-76; T380, T166) |
  | `devices.DeviceLifecycleListener` → `privacy` | After commit: mark instructions `UNCONFIRMABLE` (T192) |
  | `devices.UsageTombstonePolicy` → `privacy` | Discard usage for tombstoned dates |
  | `devices.GrantedTimeReader` → `commands` | Executed grants for remaining time |
  | `devices.DeviceReferenceChecker` → `activity`, `commands`, `privacy`, `child_requests` | Removed-device purge (G2) |
  | `identity.HouseholdDeviceRevoker` → `devices` | *Deferred with User Story 12 (out of v1).* Purge step 2 |
  | `identity.HouseholdPurger` → `privacy` | *Deferred with User Story 12 (out of v1).* Purge data deletion |

- **Enforcement**: import-linter `layers` contract across `ogk.modules` with the order above, which
  guarantees acyclicity. A `forbidden` contract blocks imports of another module's `domain`,
  `application`, `infrastructure`, or `presentation` packages. `tests/integration/test_bootstrap_wiring.py`
  asserts every port is bound exactly once.
- **Not added**: no event bus, no generic mediator, no dependency-injection framework.
  Constructor injection in `bootstrap.py` is enough.

### R-34 (ADR-0018) Progressive quality gates (fixes Q1)

- **RED tests** are marked `@pytest.mark.red(story="USn")`. In CI, `conftest.py` turns them into
  `xfail(strict=True)`:
  - a RED test that fails is reported as expected;
  - a RED test that **unexpectedly passes** fails the build, so the marker must be removed;
  - a story whose manifest status is `done` may contain **zero** `red` markers.

  Regressions in already-green tests are never hidden.
- **Milestone manifest** `tests/traceability/manifest.yml` lists each story's status
  (`pending`, `in_progress`, `done`) with its FR, NFR, and SC ids. External items are flagged
  `external: pending|verified`.
- `scripts/check_traceability.py` has two modes:
  - `--mode milestone` (every push): every requirement of a `done` story has at least one passing,
    non-`red` test tagged `req(...)`. Requirements of `in_progress` stories need at least one
    tagged test, which may be red. `pending` requirements are listed as pending.
  - `--mode release` (T256): 100 % of mandatory requirements are done and verified. Only the
    `external` items may remain `pending`, and they are listed in the release checklist.
- `scripts/check_performance.py` has the same two modes, over the requirements listed in
  `tests/traceability/performance_gate.yml`:
  - `milestone` (nightly): a performance test is mandatory once its story is `done` or its task is
    ticked. Before that, having none is `NOT_APPLICABLE`.
  - `--mode release` (release tags): every listed test is mandatory and its task must be ticked;
    `NOT_APPLICABLE` is impossible.

  In both modes, performance tests that exist must execute and pass: failures, errors, skips,
  expected failures, and unmarked tests under `tests/perf` fail the gate. A passing gate shows that
  the tests ran and passed, not that they assert the right targets.
- **Coverage**: the ≥ 80 % threshold applies to the packages of `done` stories plus `platform` and
  `shared`, starting at M1. At release it applies to all of `src/ogk`.
- **Checkpoints**: a story checkpoint passes when its manifest entry is `done`, it has zero `red`
  tests, all gates are green, and the milestone-mode checker passes.

### R-35 (ADR-0019) Contract Pack v1 in week 1 (fixes I1, G3)

- **Location**: `docs/contract-pack/v1/`, versioned `1.0.0`. Contents:
  - frozen copies of `openapi.yaml`, `websocket-protocol.md`, and `agent-sync-protocol.md`;
  - example payloads for enrollment, refresh (including grace re-issue), heartbeat (WS and REST),
    the signed policy envelope, command deliver, ack, and result, the event batch and its result,
    and deletion instruction and confirm. Every example is validated against the OpenAPI and WS
    schemas in CI;
  - **Ed25519 golden vectors**: canonical document bytes, signature, and public key, generated with
    a dedicated **test-only** key by `scripts/contract_pack/make_vectors.py`. The backend
    `CanonicalJson` and signer must later reproduce these bytes exactly (T103);
  - **test TLS material**: a test CA, current and backup leaf keys, and SPKI SHA-256 pins, for
    fixtures only;
  - the **mandatory exemption baseline** `exemption-baseline.json`. This is the single source used
    by the 0005 seed migration (`0005_policies`) and exported for the agent installer.
- **Never included**: production keys, certificates, or secrets.
- **Sign-off**: external sign-off by the agent, Dashboard, and Tray teams is recorded in
  `SIGNOFF.md` and is **separate** from backend completion.

### R-36 (ADR-0020) Key management CLI (fixes G1)

- `ogk keys generate` writes development keys to an env file: data keys plus key id, index key, and
  an Ed25519 signing key. It refuses to overwrite existing values without `--force` and refuses to
  run with `OGK_ENV=production`.
- `ogk keys reencrypt`:
  1. Re-encrypts the mutable encrypted columns (`users.email_enc`, `users.display_name_enc`,
     `children.display_name_enc`) from any non-active key id to the active key id. It works in
     batches, one short transaction per batch, and is idempotent: rows already under the active
     key are skipped.
  2. Is resumable after a crash. Progress is implied by each row's key id, so no separate
     checkpoint file is needed.
  3. Never touches append-only tables. Their ciphertexts keep their key ids.
- `ogk keys status` reports the row count per key id and table. A key may be removed from
  `OGK_DATA_KEYS` only when its count is 0. For audit and security tables that happens through
  retention (365 days), or for policy audit, at account purge.
- The blind index key (`OGK_INDEX_KEY`) is not rotated in v1. Rotating it would require
  re-indexing every email and is documented as out of scope.

### R-37 Just-in-time infrastructure and the integrated skeleton (fixes K1 partly)

- **Moved later, to the point of first use**:
  - the authorization matrix harness, to US1;
  - the simulated-agent foundation, to US2;
  - the WebSocket registry and endpoint, from US2 to US3, where policy push first needs them.

  REST device authentication and revocation (FR-021, FR-022) stay in US2. The WebSocket half of
  FR-022 (close `4403`) is verified when the endpoint exists.
- **Integrated skeleton checkpoint M-S** (inside US3, before WebSocket work): admin provisions a
  parent → parent logs in → creates a child (default policy, audited) → generates a code → the
  simulated agent enrolls → REST heartbeat → `GET /device/policy` returns a signed, verified
  document.

  Every security mechanism an active feature needs is already in place at M-S: lockout, rate
  limits, CSRF, ownership checks, token expiry, and audit. TLS is enforced for any non-loopback
  bind from Foundational onward.
- **Effect**: M-S is the earliest end-to-end integration point for the agent team. It reorders
  work but reduces total effort only slightly.

## 6b. Approved Proposals (project owner, 2026-11-29)

All four proposals below were **approved**: P-1, P-2, and P-3 as written, and P-4 with option A.
They are recorded in spec.md (Clarifications → analysis remediation decisions), and their tasks are
mandatory.

### P-1 (finding C2): household-visible audit of dataset changes. APPROVED

- **Trigger**: an admin changes a domain classification or the exempted-resource set.
- **Records written** in the same transaction as the dataset change and the
  `effective_revision` bump:
  - **one** `policy_audit_records` row per **affected household**, *not* per device and *not* per
    policy, with `action = 'DATASET_CHANGED'`;
  - fields: `actor_user_id` (the admin), `actor_role = 'ADMIN'`, the trusted `source_ip_enc`,
    `occurred_at`, `previous_value` and `new_value` holding the **change details** (for example
    `{"dataset":"classification","domain":"example.org","category":{"from":"GAMING","to":"EDUCATION"}}`),
    and the affected `effective_revision` range per device in `new_value.revisions`;
  - `child_id` set to each affected child.

  The single admin record in `admin_audit_records` is unchanged.
- **Affected household**: one with at least one active device whose compiled document would change.
  For a classification change, that means a policy blocking or allowing that category. For an
  exemption change, it means every household with an active device. Unaffected households get
  no record, which prevents noise.
- **Visibility**: parents and the child view see the record with the IP (superseded 2026-12-13
  by Contract Pack v1.6.0 and spec FR-123: the child sees the address as the parent does); the
  child view shows the admin only as "Administrator" (no admin id). Same rules as R-14 and R-82.
- **Volume**: with ≤ 100 households, ≤ 100 rows per change, inserted in one transaction.
- **Schema**: `'DATASET_CHANGED'` is part of the `policy_audit_records.action` CHECK from migration
  0001. No later rebuild is needed, so the table's triggers stay intact.
  `policy_id` refers to the child-scope policy of the affected child.
- **Spec change on approval**: amend FR-073 and FR-075 to state that dataset changes affecting a
  household's effective policy appear in its history.

### P-2 (finding G2): expiry of pending child requests. APPROVED

- A `PENDING` child request **expires after 30 days**. Status becomes `EXPIRED`, which is
  terminal. Expired requests cannot be approved or rejected, and approval returns 409
  `REQUEST_EXPIRED`.
- Terminal requests (`APPROVED`, `REJECTED`, `EXPIRED`) are deleted 90 days after reaching the
  terminal state (G-3).
- The expiry job is idempotent:
  `UPDATE … SET status='EXPIRED' WHERE status='PENDING' AND created_at <= now − 30 d` (boundary made one rule in R-100, 2026-12-17).
- **Concurrency**: approval and expiry use the same conditional transition from `PENDING`, so
  exactly one wins and the loser sees a 409.
- **Schema**: `'EXPIRED'` is part of the `child_requests.status` CHECK from migration 0008. No later
  rebuild is needed, which preserves the `remote_commands.child_request_id` FK. The CHECK becomes
  `(status='PENDING') = (decided_at IS NULL)`, with `decided_at` meaning "resolved at" for
  `EXPIRED`.
- **Spec change on approval**: a new FR-064a and a scenario in US10.

### P-3 (finding A1): structured `x-authorization`. APPROVED and applied

- Replace the free-text `x-authorization` with a structured object on every operation:

  ```yaml
  x-authorization:
    access: authenticated        # public | authenticated
    principals: [session]        # session | device | child_view
    roles: [PARENT]              # PARENT | ADMIN (session only)
    ownership: household         # none | self_account | household | self_device | self_child
    csrf: true                   # required on unsafe session methods
    account_state: active        # optional (enrollment codes, commands)
  ```

- The mapping is now embedded in `openapi.yaml` for all 75 operations. The file
  `contracts/proposals/x-authorization.v1.yaml` is kept as the derivation record. Authorization semantics are unchanged. The
  authorization matrix test (T055) reads this object instead of parsing prose.

### P-4 (finding K1): capacity and schedule. APPROVED: option A

- The full mandatory scope is kept, with **one backend developer** at 35 h/week.
- **Full backend implementation** is planned for about **week 19**. **Final release readiness**
  also depends on the external validations.
- The **7-week academic milestone** is an interim increment:
  - Contract Pack v1;
  - Foundational (M0);
  - US1 complete (M1a);
  - US2 in progress, about 65 %, completing in early week 8.
  - **Update accepted 2026-11-29:** adding the 6 h staging safeguard task T257 (R-38) makes the
    estimate 668 h. The week-7 increment now reaches **T089** (about 55 % of US2), after T257.
    Final release readiness is about week 20.
- No mandatory requirement is removed or deferred beyond the extended date.

---

## 6c. Managed-Cloud Staging (ACCEPTED for staging only, 2026-11-29)

### R-38 (ADR-0021) FastAPI Cloud staging environment. ACCEPTED with staging-only limitations

- **Project-owner decision**: FastAPI Cloud hosts staging, for integration testing and
  demonstrations with synthetic data. SQLite remains.
- **Design**: an additional environment, `staging`, valid only with `OGK_DEPLOYMENT_MODE=cloud`
  and `OGK_TLS_MODE=managed`, served by `ogk.asgi:app` through the shared `create_app`. It adds a
  managed-edge transport policy (named hosts, refusal of reported plaintext, HSTS), a health-only
  route gate, startup migration (no pre-start step is documented), and `stg-` key ids. Production
  keeps all its rules and now also refuses the public Contract Pack signing key, non-production
  key labels, wildcard CORS origins, and wildcard trusted proxies.
- **Approved scope**: the M0 health endpoints (and API docs only if explicitly enabled; off by
  default). Any other route refuses startup and is not served. The route gate alone does not
  cover migrations or jobs.
- **Option A** (docs/deployment/option-a-staging-composition.md; architecture approved
  2026-11-29, task T257; **accepted 2026-11-29, not yet deployed to cloud staging**): the exposure
  profile is derived
  from the environment alone. Health-only staging constructs no business or authentication
  service (including the audit recorder), registers no login handler, business route, or job,
  and refuses startup otherwise, before the database is touched and again before jobs start.
  Its database is pinned to revision `0001` **and** to that revision's structure: tables,
  columns, constraints, foreign keys, indexes, and triggers, compared as SQL tokens. Only an
  empty database is initialized; every other state is refused and left unchanged. Other
  environments are unchanged. Cloud verification is pending; every deployment needs approval. STG-4
  conditionally allows shipping inactive Phase 3 code only after its tests prove no business
  migration, service, or job can run there. STG-6 remains blocking.
- **Approved STG-1 hostname**: `ogk-server-527cb4e6.fastapicloud.dev`, exact match only.
- **Approved exceptions** (2026-11-29, staging only, conditions in
  docs/deployment/fastapi-cloud.md): STG-1 no pinning, in a dedicated staging agent build for the
  approved hostname only; STG-2 managed TLS; STG-3 disposable SQLite; STG-4 overlapping
  instances, M0 health testing only, to be reassessed before stateful features; STG-5 scale to
  zero; STG-6 unverified client IPs, M0 health only, authentication blocked until trusted proxy
  handling is verified or an approved alternative exists; STG-7 synthetic data only. They are
  exceptions to R-02, R-13, NFR-001, NFR-002, and Constitution V, VI, VII, IX, XI, XII, and XIV.
- **Not changed**: the constitution, spec requirements, and agent contracts. This acceptance is not
  evidence of production readiness.
- **Alternatives considered**: another hosting provider (excluded by the project owner);
  accepting forwarded headers as proof of HTTPS (rejected: unverifiable).

---

## 6d. User Story 3 Design Decisions (2026-12-07)

Planning for User Story 3 after the spec rewrite and clarification of 2026-12-07. US1 and US2
decisions are kept, except where R-39 changes how one US2 audit entry is written (approved).

### R-39 (ADR-0022) Changes no request triggered: constitution 1.1.0

- **Context**: Constitution 1.0.0 XII required a source IP for every policy change, and R-14 left
  open how a system-initiated change would be audited. The US3.2 backfill (default policy v1 for
  children created before US3) is the first such policy change.
- **Decision** (constitution amendment 1.1.0, approved by the project team on 2026-12-07):
  - A change that no user or device request triggered (a data migration, a scheduled retention or
    purge job) records actor `SYSTEM`, **no** source IP, and its **origin**: `origin` (the
    migration revision id, for example `migration:0005_policies`, or the job name, for example
    `job:retention_activity`) and `origin_run_at` (the run timestamp).
  - Any change a user or device request triggered records that request's source IP. `SYSTEM` is
    never used for request-triggered changes.
  - **Enforcement**:
    - `AuditContext` gets a single `SYSTEM` constructor, `AuditContext.system(origin, run_at)`.
    - `RequestContext` can never produce `SYSTEM`.
    - An architecture test asserts that only `migrations/` and the background-job modules call
      `AuditContext.system`.
    - An API-level test drives every audited route and asserts that no record it writes has
      actor `SYSTEM`.
  - **Named exception, refresh-token reuse**: the automatic revocation after refresh-token reuse
    (US2.12) is triggered by a device request. From now on it is recorded as actor `DEVICE` (the
    device the reused token belongs to), with the request's source IP when one is resolvable, and
    origin `refresh-reuse`.
    - It is never refused for lack of an address, because revocation protects the child.
    - It is the only entry, other than `SYSTEM`, that may lack an address; a database CHECK
      enforces this (data-model §3.9).
  - **Legacy rows**: household audit rows written as `SYSTEM` before this change (hash version 2,
    no origin) stay valid and verifiable. They are never rewritten, because the audit tables are
    immutable.
- **Rationale**: an origin makes a system change as traceable as a request's address (who or what
  ran it, and when) without inventing an address. Recording the reused-token revocation as the
  device keeps "SYSTEM means nothing requested it" true.
- **Alternatives considered**:
  - A one-off deviation for the backfill (rejected: retention jobs and future migrations would
    each need their own).
  - Lazy default policies created on the parent's first request (rejected: until the parent
    acts, the child's devices would have no signed policy).
  - Keeping the reuse revocation as `SYSTEM` (rejected by the team).

### R-40 Policy history storage: one chain in `policy_audit_records`

- **Decision**: every policy change is recorded in `policy_audit_records`, hash-chained per
  household. This covers:
  - the default v1 at child creation (`POLICY_CREATED`, the parent, with IP);
  - the US3.2 backfill (`POLICY_CREATED`, `SYSTEM`, origin `migration:0005_policies`);
  - child-policy publishes (`POLICY_PUBLISHED`);
  - override creation, republish and removal (`OVERRIDE_CREATED`, `POLICY_PUBLISHED` with
    `device_id`, `OVERRIDE_REMOVED`).

  `household_audit_records` keeps account, child-profile and device changes only. A child
  time-zone change stays a `CHILD_UPDATED` household record. It raises the devices' effective
  revision, but it is not a policy content change, so it writes no policy audit record.
- **Why not the household chain for the backfill**:
  - FR-075 and Constitution XII require the child to review the history of the policies that
    apply to them, and the child-view history reads `policy_audit_records`.
  - `household_audit_records` is parent-only (FR-073a). A backfilled v1 recorded there would be
    missing from the child's view of their own policy history, which weakens transparency (the
    non-weakening clause).
  - `policy_audit_records` already permits `SYSTEM` without an address, so no new actor rule is
    needed there.
- **Values**: canonical JSON (R-17) **full snapshots** of the policy content:
  - `previous_value` is the previous version's content (`NULL` on creation);
  - `new_value` is the new content;
  - an override removal stores the override content as `previous_value` and
    `{"governed_by": {"policy_id": …, "version": …}}` (the child policy that takes over) as
    `new_value`.

  Policy content holds no personal data, so the FR-073a `"[changed]"` masking does not apply.
- **Address**: policy writes resolve the client IP through `RequestContext` before any write.
  Without one they answer `503 CLIENT_ADDRESS_UNAVAILABLE` (Contract Pack v1.3.1) and nothing is
  stored.
- **Hash formula**: defined fresh for policy records. The table has had no writer before US3, and
  migration 0005 refuses to run if it holds any row. The formula covers every column except the
  hashes themselves, including `actor_role`, `actor_user_id`, `origin` and `origin_run_at`, so no
  actor or origin can be rewritten without breaking the chain. Its `hash_version` is 1.
- **Verification**: `ogk audit verify` reports household and policy chains together (households,
  records, breaks), so SC-017's "0 breaks" covers both.

### R-41 Default policy at child creation, and the backfill in migration 0005

- **At creation**: `CreateChild` calls the households-owned port `ChildPolicyInitializer`
  (R-33), implemented by `policies`, in the same unit of work. It inserts the child-scope
  `policies` row, `policy_versions` v1 with the default profile, and the `POLICY_CREATED` audit
  record (FR-089). One transaction: either the child exists with its policy, or neither exists.
- **Default profile v1** (TA-09, FR-034):
  - filtering: `AGE_INAPPROPRIATE` blocked, the other categories allowed, SafeSearch on, no
    application or domain rules;
  - screen time (decided 2026-12-07; FR-034 and T106 fix only the filtering part): weekday quota
    120 minutes, weekend quota 180 minutes, and a schedule restricting 22:00–06:00 every day in
    the child's time zone. Each day is `000000000000111111111111111111111111111111110000`
    (slots 0–11 and 44–47 restricted), repeated 7 times.

  New children and the backfill get the same profile. Children that existed before 0005 thus
  get limits at the backfill; their parent can relax them with the first publish (risk in
  plan.md).
- **Backfill** (US3.2, FR-090), the last step of `0005_policies` (the spec calls it "the
  policies migration", so no separate revision):
  - **Scope**: every child with `deleted_at IS NULL` and no child-scope policy. Deleted
    (deletion-pending) children are skipped.
  - **Rows written**: the policy, v1 from a **frozen copy** of the default profile, and one
    `SYSTEM` audit record (`POLICY_CREATED`, origin `migration:0005_policies`, `origin_run_at` =
    the migration start time). Records are chained per household with a frozen copy of the R-40
    hash formula.
  - **No key needed**: the migration needs neither the data key (no address to encrypt) nor the
    signing key (no document is compiled).
  - **Idempotent**: guarded by `WHERE NOT EXISTS`. Running the backfill function twice creates
    nothing new. A test checks this, and another asserts that the frozen default equals the
    domain default and both equal the decided values: 120 / 180 minutes, the 22:00–06:00
    schedule string above, `AGE_INAPPROPRIATE` blocked, SafeSearch on, no rules.
- **Device policy state**: `policies` creates a device's `device_policy_state` row **lazily**,
  with `effective_revision = 1`. It does so the first time it needs it: a policy fetch, a
  heartbeat's revision compare, or a publish bump over the child's ACTIVE devices.
  - Devices enrolled before US3 therefore need no backfill row.
  - `devices` gains no dependency on `policies`, so the R-33 graph stays acyclic.
  - A device that never had a document cannot see a rollback.

### R-42 Compilation, signing, and the ETag

- **Compile**: `EffectivePolicyCompiler`, a pure function, builds the document from:
  - the governing version (override if active, otherwise the child policy);
  - the exemption set and the classification snapshot (empty category domain lists until US4
    seeds the dataset);
  - the child's time zone, `warning_thresholds_min` [10, 5, 1] and `grace_period_sec` 60;
  - `issued_at` (the shape is in agent-sync-protocol §5).

  Bytes are canonical JSON (R-17).
- **Sign**: Ed25519 with `OGK_POLICY_SIGNING_KEY` (PEM, validated at startup by
  `platform/config.py`). `signing_key_id` = `OGK_POLICY_SIGNING_KEY_ID` (default `k1`). Production
  startup keeps refusing the public Contract Pack test key.
- **Cache**: the document is compiled at most once per revision.
  - `GET /device/policy` serves `device_policy_state.compiled_document` when
    `compiled_revision = effective_revision` and the stored key id is the current one.
  - Otherwise it compiles and signs, then caches in a short write guarded by
    `WHERE effective_revision = :rev`. A concurrent bump is never cached under the old revision.
  - `issued_at` is therefore stable for a revision.
- **ETag**: the strong tag `"rev-<effective_revision>"`, as in the contract example.
  - `If-None-Match` that matches the current tag (or `*`) answers `304` with the same `ETag`.
  - A signing-key rotation must raise every device's effective revision (operations runbook),
    so the ETag always changes when the bytes do.
- **Order of checks**: authentication, then revoked or removed (`403 DEVICE_REVOKED`), then
  compile. The document is always built for the authenticated device id; no route parameter can
  name another device.
- **Golden vectors**: a backend test reproduces every Contract Pack v1.3.1 vector byte for byte
  with the public test seed, covering the canonical bytes, SHA-256 and signature. The simulated
  agent verifies them with the pinned test key (T087). A drift test keeps the vectors frozen.

### R-43 WebSocket runtime on the single-process VPS

- **Endpoint and auth**: as R-21 and websocket-protocol §§ 2, 7–10.
  - `wss://<host>/api/v1/device/ws` is authenticated only by `Authorization: Bearer` on the
    upgrade request. A query-string token is refused.
  - There is one connection per device; a newer one closes the older with `4409`.
  - Ping every 30 s, closing after 20 s without a pong, as Uvicorn WebSocket settings
    (`ws_ping_interval=30`, `ws_ping_timeout=20`, `ws_max_size=65536`) passed by `ogk serve`. The
    `websockets` implementation comes with `uvicorn[standard]`.
- **Registry**: `ConnectionRegistry` is a dict owned by the event loop (R-02, single worker and
  one replica, enforced at startup). Use cases in the thread pool reach it only from `on_commit`
  hooks, through `anyio.from_thread.run_sync`. The registry holds no state that is not also in
  the database.
- **`policy.updated`**: after the publish commits, the hook posts `(device_id, revision)` pairs to
  the loop. The loop sends `{"effective_revision": n}` only when the device has a connection that
  is not marked revoked. A lost or duplicate notification is harmless, because the heartbeat
  carries `sync_required` and the agent ignores revisions that are not higher.
- **Close `4403`**: the gateway adapter for `devices.DeviceConnectionTerminator` replaces the
  US2 no-op binding (T122). Revoke and remove run its `on_commit` hook: mark the connection
  revoked, then close with `4403`. Reconnection then fails at the upgrade with the revoked
  credential (403 `DEVICE_REVOKED` before upgrade, so the socket never opens).
- **Reconnect**: the agent backs off as in websocket-protocol §8. A restart closes every socket
  with `1001`, and agents reconnect. REST heartbeats every 60 s cover the gap (R-44).
- **Memory budget** (VPS: 1 GiB RAM, `ogk.service` `MemoryHigh=450M`, `MemoryMax=600M`):
  - an idle connection is estimated at ≤ 100 KiB (protocol objects and buffers), so 300 devices
    take about 30 MiB;
  - the outbound queue per connection is bounded at 8 messages, typically under 1 KiB each;
  - a connection whose queue is full is closed with `1011`, which the contract already defines
    (the agent reconnects with backoff and has the heartbeat meanwhile).
  - **Check**: a performance test opens 300 sockets and asserts the process RSS grows by
    ≤ 64 MiB. Above that, the budget is revisited before deployment.

### R-44 Heartbeat fallback and the 60-second target (resolved 2026-12-07: option a)

- **WebSocket path**: the design estimate is about 8 s (R-20), well within 60 s.
- **Heartbeat-only path**: the interval is fixed at 60 s (Constitution IX; contract
  `next_heartbeat_sec: const 60`). If a publish lands just after a heartbeat, the next one comes
  up to 60 s later, then the fetch and verify add about 1 s. The worst case is therefore
  **about 61 s plus the agent's apply time**. Before the 2026-12-07 decision, US3.14 and SC-015 required ≤ 60 s on this path too,
  which the protocol cannot guarantee in the worst case. R-20 recorded the same limit before the
  2026-12-07 rewrite.
- **Decision** (2026-12-07): option (a). The heartbeat-only bound is "by the first heartbeat
  after publication, plus the fetch"; the WebSocket path keeps "within seconds, at most 60 s"
  (US3.14, FR-098, SC-015 updated). No contract or constitution change.
- **Rejected**: (b) a shorter REST heartbeat while the WebSocket is down, which needs a contract
  and constitution change.
- **Tests**:
  - WebSocket path: each of 20 trials asserted at ≤ 60 s, with the measured values reported;
  - heartbeat path: each of 20 trials asserts that the new version is held after the **first**
    heartbeat following publication (virtual clock), i.e. ≤ one interval plus the fetch.

### R-45 Usage per device and day

- **Storage**: `device_daily_usage (device_id, local_date)` with max-merge (R-25). It is written
  in the heartbeat transaction.
- **Local date**: computed in the child's time zone (`zoneinfo`, DST-safe).
- **Window and validation**:
  - accepted local dates run from today − 7 to today + 1; an entry dated outside that window is
    **silently dropped** and the rest of the heartbeat is stored (agent-sync-protocol §6; decided
    2026-12-07, the contract wins);
  - `used_sec` must be 0–86 400;
  - `usage_backfill` holds at most 7 entries (the contract schema).
  - An invalid value (negative, above 86 400, or more than 7 backfill entries) rejects the
    **whole heartbeat** with `422 VALIDATION_FAILED`: nothing from it is stored, connectivity
    included (FR-095).
  - Dates with a deletion tombstone are dropped silently (R-26, from US8).
- **Agent recovery from 422** (risk: one bad usage entry must never block policy sync): the
  whole-heartbeat 422 is kept as the contract says. The agent drops the entries named in
  `details[].field` (e.g. `usage_backfill[3].used_sec`, or `usage` itself) and retries the
  heartbeat at once, so the retried heartbeat still returns `sync_required`. The simulated agent
  implements this, and a test proves that a heartbeat with one invalid entry followed by a
  publish still ends with the device holding the new version (R-48).
- **Read model**, per device (`Device.connectivity`):
  - `used_today_sec`: the device's row for the child's current local date, or `null` when there
    is none;
  - `remaining_today_sec`: the quota in seconds for that weekday or weekend day from the
    device's governing version, plus granted extra time (0 until US6), minus used, floored at 0;
  - `latest_effective_revision`: added to the Device response model now (the T300 open note).
- **Sum across devices**: the spec requires a sum "labelled as a sum". The contract has per-device
  values only (`Device.connectivity`, `RemainingTime.devices[]`), so the Dashboard computes and
  labels the sum. No contract field is added.

### R-46 Concurrency under the single SQLite writer

- **Serialization**: every write is `BEGIN IMMEDIATE` (R-03), so publishes, override changes,
  revocations and heartbeats are serialized.
- **Version conflict**: the publish is the conditional `UPDATE policies SET current_version =
  current_version + 1 WHERE id = :id AND current_version = :expected` (R-18). When 0 rows change,
  the current version is re-read in the same transaction and returned as
  `409 VERSION_CONFLICT` with `details[0].context.current_version`.
- **Monotonic revision**: every bump is the single statement `effective_revision =
  effective_revision + 1`, never an assigned value, and it applies only to the devices the
  `DeviceScopeReader` port reports ACTIVE inside the same transaction. A property test
  (hypothesis) runs random sequences of publishes, override sets and removals, and time-zone
  changes, and asserts that no device's revision ever decreases (SC-018).
- **Publish against revoke (revoke wins)**:
  - **Revoke commits first**: the publish sees the device as REVOKED, so there is no bump and no
    notification.
  - **Publish commits first**: its notification is queued on the loop before the revocation's
    close (`on_commit` order). A notification already sent went to a device that was still
    ACTIVE, which is allowed. Once the revocation has committed, the connection is marked
    revoked, nothing more is sent, and any fetch gets `403`.
  - Tests force both orders with a barrier in the `on_commit` hooks (SC-019).

### R-47 Deployment impact on the VPS

- **nginx**: a new `location = /api/v1/device/ws` with `proxy_http_version 1.1`,
  `Upgrade $http_upgrade`, `Connection "upgrade"`, and `proxy_read_timeout` /
  `proxy_send_timeout` of 120 s (server pings every 30 s keep a live socket busy).
  - **Pitfall**: any `proxy_set_header` in a location drops **all** headers inherited from the
    server block (`deploy/vps/nginx-ogk.conf` says so).
  - **Fix**: the header set, including `X-Forwarded-For $remote_addr` (overwrite) and the
    cleared `Forwarded`, `X-Real-IP` and similar, moves into one include file used by both
    locations.
  - **Check**: a configuration test asserts that every location that sets headers includes it.
  - A per-address `limit_req` zone protects the upgrade, like the refresh zone.
- **Service**: `ogk serve --workers 1` gains the WebSocket settings of R-43; the memory limits
  stay as they are, subject to the R-43 check.
- **Migration rehearsal** (before the VPS update):
  - It runs on the VPS, because the data key never leaves it: copy the latest nightly backup to
    a scratch directory owned by `ogk`, then run the new release's `alembic upgrade head` against
    the copy.
  - Then on the copy:
    - **acceptance** (2026-12-07): `ogk audit verify` runs on the copy **before** the upgrade
      (current release) and **after** it (new release). The household chain's household and
      record counts are unchanged; the policy chain holds exactly the new backfill records
      (one per live child without a policy, 0 before); breaks are 0 for both chains;
    - children without a child policy = 0;
    - backfill records = live children;
    - legacy `SYSTEM` household rows are counted and reported;
    - the upgrade duration is recorded (downtime estimate).
  - Run the upgrade again to confirm it is a no-op, then delete the copy.
  - **Evidence item**: the before and after verify counts, the backfill count, the second-run
    no-op and the duration go to `docs/evidence/vps-us3.txt`, section "Migration 0005
    rehearsal" (counts only; no host, no paths, no data).
  - Rollback stays "restore the pre-update backup"; `alembic downgrade` is never run on the VPS.
- **Smoke test**: `scripts/vps_smoke_us3.py`, built like the US2 script: host and admin email as
  arguments, the password through `getpass`, `@example.test` data only.
  - **Steps**:
    - child created, then default v1;
    - simulated enrollment, then WebSocket with the header token;
    - publish, then `policy.updated` received, then fetch, then verify with the enrollment key;
    - `If-None-Match` gives `304`;
    - heartbeat usage, then `used_today_sec` in the device view;
    - override set and removed, with the revision rising each time;
    - revoke, then close `4403` and `403`;
    - wipe.
  - It uses exactly **one HTTP connection plus one WebSocket** (the WebSocket needs its own
    connection).
  - Evidence goes to `docs/evidence/vps-us3.txt`.

### R-48 Test strategy for User Story 3

- **RED first**: each area's tests are written and fail before the code:
  - validator and canonical JSON;
  - publish conflict;
  - effective revision;
  - signing and vectors;
  - device policy and ETag;
  - WebSocket and close codes;
  - heartbeat usage;
  - backfill migration;
  - the "no SYSTEM from requests" check.
- **Simulated agent** (`tests/agent_sim`):
  - its WebSocket transport runs against the real endpoint (in-process ASGI);
  - fetch, verify, anti-rollback and apply;
  - a usage reporter driven by an injectable clock;
  - the `offline_long` profile (FR-096);
  - a one-byte mutation at **every** byte position of a compiled document (SC-016);
  - **422 recovery**: on a heartbeat 422 the agent drops the offending usage entries and
    retries; a test injects one invalid backfill entry, publishes, and asserts that the device
    still reaches the new version and that the valid entries are stored (R-45).
- **60 s without real sleeps**:
  - WebSocket path: 20 trials publish, wait for the push event, then fetch and verify, with
    event-based waits bounded at 5 s instead of sleeps, asserting each trial at ≤ 60 s (SC-015).
  - Heartbeat path: an injectable clock drives the simulated agent's heartbeat scheduler and the
    server's `Clock`. Virtual time is advanced to the next heartbeat; then `sync_required`, the
    fetch are asserted to happen on the first heartbeat after publication (R-44).
- **Concurrency**: the publish race (two threads give one `201` and one `409`); publish against
  revoke in both orders; the revision property test.
- **Migration**: on a database at revision 0004 holding children, devices, household audit rows
  and a legacy `SYSTEM` row, the tests check:
  - upgrade, then backfill counts;
  - running the backfill again adds nothing;
  - `ogk audit verify` reports 0 breaks;
  - downgrade, then upgrade;
  - the precondition that `policy_audit_records` must be empty.
- **Memory**: the 300-socket RSS check (R-43) is in the performance suite.

---

## 6e. User Story 4 Design Decisions (2026-12-10)

Input: spec.md US4 (US4.1 – US4.17, FR-101 – FR-110, SC-020 – SC-023) with the clarifications
of 2026-12-10, and Contract Pack v1.3.9. US1 – US3 decisions are kept; no constitution
amendment is needed.

### R-49 Classification dataset: format, location, provenance, curation

- **Decision**: one versioned, append-only file per dataset version:
  `data/classification/v1/domains.json`, with `PROVENANCE.md` next to it (source of every
  entry, curator, date, licence).
  - Shape: `{"version": 1, "entries": [{"domain": "…", "category": "GAMING"}, …]}`, entries
    sorted by domain, one entry per domain, no `UNCLASSIFIED` entries (absence means
    unclassified, data-model §3.5).
  - A version directory is never edited after release; a new dataset is `v2/` plus a new
    migration (R-50).
- **Curation**: hand-curated by the project, not imported from a third-party blocklist.
  - At least 200 domains and at least 20 per category (FR-103), with sites popular in Vietnam
    in every category where they exist (for example Vietnamese news, education and
    entertainment sites).
  - Domain names are facts; the file (a list of domain names) is released under CC0-1.0, while
    the repository is under MIT (`LICENSE`; decided 2026-12-10). `PROVENANCE.md` records the
    licence and where each group came from (the curator's review, public rankings consulted).
  - The project owner reviews the whole domain list before release, as for the exemption
    baseline. At the dataset task the `AGE_INAPPROPRIATE` entries are printed separately for
    that review. The file holds no descriptive comments: domain and category only. Tests
    never depend on a particular real domain; they use the file's invariants and `.example` /
    `.test` fixtures.
- **Build-time validation** (`tests/unit/classification/test_dataset_file.py`, runs in the
  gates):
  - every domain passes the policy hostname check (`INVALID_HOSTNAME` rules, R-55), so it is
    already normalised: lower-case, no trailing dot, punycode, ≤ 253 / 63;
  - every domain is a registrable domain (eTLD+1, data-model §3.5), checked with `tldextract`
    using its bundled suffix snapshot only (no network fetch in tests or migrations);
  - no duplicate domain; one category per domain; categories from the six codes, never
    `UNCLASSIFIED`;
  - counts: ≥ 200 in total and ≥ 20 per classified category;
  - no entry equals an exempted resource of the baseline, or is a parent domain of one
    (`include_subdomains` would cover it);
  - sorted, `version` equals the directory, `PROVENANCE.md` exists and names a licence.
- **Alternatives**: a third-party list such as a CC BY-SA blocklist (rejected: share-alike
  terms on a mixed dataset, foreign-centric, much larger than needed); CSV (rejected: JSON
  carries the version and validates with the existing tooling).

### R-50 Migration `0006_seed_classification`

- **Content**: inserts the v1 entries into `domain_classifications` and sets
  `system_revisions.classification` to the dataset version (1; seeded 0 by 0005). No schema
  change.
- **Frozen copy**: the migration embeds the v1 entries as a frozen tuple, as 0005 embeds the
  exemption baseline; migrations never import application code or read files that may change.
  A test pins the frozen tuple to `data/classification/v1/domains.json` (same entries, same
  version).
- **Idempotent**: guarded by the version. When `system_revisions.classification` is already
  ≥ 1 the migration changes nothing; inserts are `INSERT … WHERE NOT EXISTS`. Running it twice
  adds 0 rows, 0 revisions, 0 audit records (SC-020).
- **Propagation**: the same transaction performs the dataset-change propagation of R-51 with a
  `SYSTEM` actor and origin `migration:0006_seed_classification`.
- **Downgrade**: deletes the v1 rows and resets the counter to 0; device revisions only rise and
  audit records are append-only, so both are left as they are. Tested in CI like every revision,
  never run on the VPS.

### R-51 Dataset change propagation (FR-107), reusable for administrator edits

- **What changes**: every document carries `classification_revision`, so a dataset change
  alters every compiled document. All **ACTIVE devices with a `device_policy_state` row** are
  raised by exactly one (`effective_revision + 1`, `compiled_revision = NULL`, one statement,
  data-model §3.5). A device without a row has never held a document; it compiles the new
  dataset on its first fetch. REVOKED and REMOVED devices are unchanged.
- **History** (approved 2026-12-10): one `DATASET_CHANGED` record per **affected child policy**:
  the child-scope policy of each child with at least one raised device (including devices
  governed by an override).
  - `actor_role = 'SYSTEM'`, no address, `origin = 'migration:0006_seed_classification'`,
    `origin_run_at` = the upgrade start; chained per household with a frozen copy of the R-40
    hash formula (as 0005).
  - `new_value` holds the change summary, not the entries:
    `{"dataset":"classification","from_version":0,"to_version":1,"added":n,"removed":0,"changed":0,"revisions":{"<device_id>":r,…}}`.
  - `child_id` and `policy_id` are that child and its child policy, `device_id` is NULL;
    `revisions` lists only that child's raised devices. The child view reads the record through
    the existing `child_id` query: no household matching, no sibling data.
  - The origin is stored and verified by `ogk audit verify`; it is not returned by the API.
- **Delivery after a migration**: 0006 runs while the service is stopped, so no socket is open
  and no `policy.updated` can be sent; nothing is lost.
  - WebSocket agents reconnect after the restart (backoff, websocket-protocol §8) and follow the
    contract's reconnect sequence (agent-sync-protocol §9): heartbeat at once, `sync_required`
    is true, fetch. `hello.latest_effective_revision` is already higher; since v1.3.10 the agent
    SHOULD fetch on it, but the design does not rely on it (the simulated agent follows §9).
  - Heartbeat-only agents get `sync_required` on their first heartbeat after the restart.
  - **Bound** (revised 2026-12-10): within one heartbeat interval (60 s ± 5 s) of the device's
    first successful contact after the restart, plus the fetch. Contract Pack v1.4.0 makes the
    agent reset its heartbeat and reconnect backoff and send a heartbeat at once on every
    successful (re)connection, so the backoff built up while the app was stopped adds nothing
    after that contact. A test restarts the in-process app over a database upgraded by 0006 and
    asserts both paths under the virtual clock, starting from the agent's maximum backoff.
- **Migrations only** (revised 2026-12-10): User Story 12 is deferred (out of v1), so the
  dataset changes only by release and migration. The raise statement and the record writing live
  in migration 0006 alone: no application use case (`PropagateDatasetChange`) and no
  `DatasetChangeListener` binding are built. Pin tests freeze the dataset copy (to the file) and
  the hash formula (to the audit module's); the migration imports no application code.
- **Alternatives**: bump at the first request after start-up (rejected: a hidden write on a read
  path, and the history record would have no clear origin); a post-start job (rejected: more
  moving parts for the same result, and devices could fetch the new dataset under the old
  revision in between).

### R-52 Category expansion in the compiler

- **Lists**: `categories.<code>.domains[]` comes from the dataset version in force
  (`classification_revision`). **Every** category lists its domains, allowed or blocked. The
  agent needs the full classified set to apply `UNCLASSIFIED` = BLOCK ("a domain in no list"),
  which an allowed-only-empty layout cannot express. FR-105 requires the blocked lists; the
  allowed ones are a superset at small cost (≈ 200 domains, a few KiB).
  - `UNCLASSIFIED` = BLOCK blocks every host in no category list unless an allow rule or an
    exemption applies; documented in Contract Pack v1.3.10 (agent-sync §5, `PolicyContent`),
    with a Dashboard note to warn the parent before enabling it.
- **Determinism**: domains sorted by code point within each category; categories keyed by code;
  canonical JSON (R-17). The snapshot is read in the same transaction as the revision.
- **Size**: worst case = every category blocked, 500 application rules and 1000 domain rules,
  each reason 200 characters, plus the dataset. Estimate ≈ 0.6 MiB; a test builds that document
  and asserts ≤ 1 MiB (contract v1.3.9) and compile ≤ 1 s p95 over 20 trials (SC-021). The
  dataset-growth headroom is the test's margin.
- **Compile once per revision**: unchanged R-42 cache in `device_policy_state.compiled_document`
  (stored in SQLite, not in process memory); a test counts compiler calls across repeated
  fetches of one revision (0 extra).
- **Golden vectors**: add one vector with populated categories (both actions, subdomain-bearing
  domains, all six codes) as an **additive** Contract Pack change; existing vectors stay byte
  for byte. It lets the agent team test parsing of non-empty lists before the dataset ships.

### R-53 Precedence in the simulated agent

- The simulated agent's enforcement evaluator reads the order from the signed document's
  `precedence` array only (no hard-coded order) and decides an application or a host from the
  document alone.
- Host matching: a rule or category domain matches the host and, with `include_subdomains`
  (always true for category lists), its subdomains; the first matching kind in `precedence`
  decides.
- Lock state (v1.4.0): the evaluator also takes the agent's state: a `LOCK` command in force
  (`LOCK_COMMAND`), a restricted schedule slot or an exhausted quota (`SCHEDULE_OR_QUOTA`). Either
  matches every host and application, so only an exemption ranks above it.
- Tests: the US4.15 examples (`GAMING` blocked + `vn.example-game.com` allowed → allowed;
  `example.com` allowed with subdomains + `ads.example.com` blocked → allowed; an allowed host at
  bedtime → blocked; the same host under `LOCK` → blocked; an exempted resource at bedtime →
  allowed); and a property
  test with random rules, categories, schedule lock, quota lock and LOCK command where every
  exempted resource is always allowed and every non-exempted one is blocked while a lock applies
  (SC-023). A mutated `precedence` in an unsigned test
  document changes the outcome, proving the evaluator reads it.

### R-54 `PolicyView.exemptions` (T138)

- The parent policy views and the child view return `exemptions[]` (`kind`, `value`,
  `include_subdomains`, `purpose`, `label`, `id` per the contract), sorted by `(kind, value)`,
  read from `exempted_resources` through the existing exemption reader. The child view shows
  the same list as the parent's (FR-110).
- `PolicyView.exemptions` leaves `NOT_YET_PRODUCED` in `tests/api/test_response_models.py`, so
  the response-model test enforces it from then on.

### R-55 Validation codes (no new code) and IP literals

- Codes stay `INVALID_HOSTNAME`, `INVALID_EXE_NAME`, `INVALID_SHA256`, `DUPLICATE` (deployed
  since US3). US4.1 – US4.5 are regression: the US3 tests are re-tagged with the US4 scenario ids
  rather than duplicated.
- **Gap found**: the contract `Hostname` pattern and the US3 validator accept a dotted-quad
  whose last label has two or more digits (`1.2.3.44`), but US4.8 refuses IP literals. Decision:
  the validator refuses a host whose last label is all digits, with `INVALID_HOSTNAME` (no new
  code; IPv6 already fails the pattern). The server becomes stricter than the schema pattern,
  so the next pack version documents it (R-56). A regression test covers `1.2.3.44` and
  `10.0.0.1`.

### R-56 Deployment for User Story 4

- **Rehearsal** of 0006 on a VPS-side copy of the nightly backup, with the database URL
  overridden through a second `EnvironmentFile` (the T330 method, docs/deployment/vps.md).
  Acceptance: `ogk audit verify` before and after with 0 breaks; `domain_classifications` count
  = the v1 count; `system_revisions.classification` = 1; raised devices = ACTIVE devices with a
  state row; `DATASET_CHANGED` records = children with a raised device; a second upgrade is a
  no-op; duration recorded. Counts only in `docs/evidence/vps-us4.txt`.
- **Smoke** (revised 2026-12-10, owner): new `scripts/vps_smoke_us4.py`, one run after the
  update, like the US3 script (one HTTP connection plus one WebSocket, `@example.test` data
  only): dataset revision ≥ 1; `/domain-categories` counts (≥ 20 per classified category);
  lookup `m.youtube.com` → the category of `youtube.com`; an IP literal → 422
  `INVALID_HOSTNAME`; a policy blocking a category carries its domains in the signed document
  (signature verified); `precedence` is the v1.4.0 order; `exemptions[]` in the parent and child
  views; an allowed host is blocked by the simulated evaluator during a blocked schedule slot;
  revoke → `4403`. Delivery to an already-enrolled device after the restart is covered offline
  by T343 (no state file is carried across the update).
- **Memory** on the 1 GiB VPS: documents are cached in SQLite, not in RAM; the risk is the
  reconnect herd after the restart (every device fetches and compiles once). A performance
  test compiles and serves 300 maximum-size documents in a row and asserts process RSS grows by
  ≤ 64 MiB and all finish within 60 s; on the VPS the smoke records `MemoryCurrent` of
  `ogk.service` before and after. The database grows by at most 300 × 1 MiB in the worst case
  (≈ a few KiB per device in practice); the disk check is part of the rehearsal.
- **Contract Pack v1.3.10** (additive, published 2026-12-10): the populated-categories golden
  vector `policy-populated-categories` (R-52; the five published vectors unchanged and pinned
  by SHA-256 in the drift test), the `UNCLASSIFIED` meaning with a Dashboard warning, the
  all-digit last label refused as `INVALID_HOSTNAME` (R-55), and websocket-protocol §6.1: the
  agent SHOULD fetch when `hello.latest_effective_revision` is higher than its applied
  revision; the server does not depend on it (R-51).

### R-57 Test strategy for User Story 4

- **RED first**, with the per-function red markers already used by the gates: dataset-file
  invariants, frozen-copy pin, migration 0006 (counts, idempotency, revision, records,
  downgrade), propagation (revisions, REVOKED and REMOVED untouched, one record per affected
  child policy, none for a child without a raised device, each child sees only its own record), compiler expansion and determinism, size and compile-once, IP literal,
  `PolicyView.exemptions`, simulated-agent precedence.
- **No real sleeps**: the restart delivery test uses the virtual clock for heartbeats and event
  waits bounded at 5 s for `hello` and fetch, as R-48.
- **Migration tests** start from a database at 0005 holding children, ACTIVE, REVOKED and
  REMOVED devices, devices with and without a state row, and existing policy audit records;
  `ogk audit verify` must report 0 breaks after the upgrade.
- **Performance** (perf marker): size and compile time (SC-021), the 300-document herd RSS.

---

## 6f. User Story 5 Design Decisions (2026-12-11)

Input: spec.md US5 (US5.1 – US5.12, FR-048 – FR-055, FR-078 for events, FR-111 – FR-114,
SC-024 – SC-026) and the clarifications of 2026-12-11; Contract Pack v1.4.0, with v1.4.1 adding
values and documentation only. Reused without change: device authentication and the
revoke-wins check (US2, US3), `FieldCipher` and `BlindIndexer` (US1, R-12), the
`SlidingWindowRateLimiter` (R-09), the `JobRunner` with leases (R-07), `hostname_issue` and the
executable-name check (US4, FR-101, FR-102), the bundled suffix list (R-24), the nginx shared
header include and the 429 proxy body (US3), and the second-`EnvironmentFile` rehearsal (T330).
Existing decisions kept: R-23 (event-level idempotency), R-24 (rules, revised), R-25 (report
semantics, revised), R-26 (tombstones; Story 8).

### R-58 Event storage and migration `0007_activity_events`

- **Decision**:
  - Migration 0007 creates `activity_events` and `event_sync_records` (data-model §3.6): DDL
    only, no data, imports nothing from `ogk`; downgrade drops both tables (tested locally,
    never run on the VPS).
  - `subject` is stored as `subject_enc` (AES-GCM, field key, AAD `activity_events.subject`)
    plus `subject_index` (HMAC-SHA256 with the index key over `activity.subject\0` + subject),
    both NULL for an empty subject. Equal subjects share an index, so reports group and rank
    in SQL; decryption happens only for the rows shown (R-25).
  - Dedup is the PK `(device_id, event_id)` of `event_sync_records` (`INSERT … ON CONFLICT DO
    NOTHING` is not used: the lookup is done first for the whole batch, R-59).
  - Indexes: `(child_id, ts)`, `(device_id, ts)`, covering `(child_id, type, ts, subject_index,
    duration_sec)`, `(ts)`; `event_sync_records (event_ts)`.
  - Storage: about 1 KiB per event including the sync record and indexes; ≈ 0.55 MiB per
    device per day at the TA-01 bound (560 events), ≈ 50 MiB per device at steady state.
- **Rationale**: the e-mail mechanism already proves the cipher and the index; a blind index
  keeps top-N in the database instead of decrypting 90 days of events per report.
- **Alternatives considered**: subject in clear (rejected by the 2026-12-11 clarification);
  encrypted without an index (every report would decrypt every row); a per-household key (no
  key hierarchy exists; out of v1).
- **Limitation**: the index is deterministic, so whoever holds the database without the index
  key sees which events share a subject (frequency) but not the subject; with the index key a
  dictionary of known domains can be tested. Both keys live outside the database (R-12).

### R-59 Ingestion pipeline (`POST /device/event-batches`)

- **Decision**, in this order; the first failing check decides:
  1. **Authentication** (reused): device bearer token; REVOKED or REMOVED → 403
     `DEVICE_REVOKED`; expired → 401.
  2. **Rate limit**: 30 batches per device per 10 minutes (sliding window, keyed by device id)
     → 429 `RATE_LIMITED` with `Retry-After` (R-61).
  3. **Size**: the body is read with a cap: `Content-Length` over 512 KiB, or more bytes read,
     → 413 `BATCH_TOO_LARGE` before parsing; more than 500 events → 413 `BATCH_TOO_LARGE`.
     Above 1 MiB the existing body-limit middleware answers first, with 413
     `PAYLOAD_TOO_LARGE` (R-15), and above nginx's `client_max_body_size 1m` the proxy does;
     the agent's action is the same (split). Contract Pack v1.4.1 states this, and nginx gets
     an `error_page 413` location that answers in the contract's error format (as for 429).
  4. **Envelope**: not JSON, not an object, no `batch_id` UUID, no or empty `events`, an entry
     without an `event_id` UUID or `event` object, or a repeated `event_id` → 422
     `MALFORMED_BATCH` (no detail values echoed).
  5. **Dedup**: one query for the batch's `event_id`s against `event_sync_records` for this
     device; each hit is `DUPLICATE`, without validating its body.
  6. **Per event**, first failure wins: `PROHIBITED_FIELD` (any key other than the seven),
     `MISSING_FIELD`, `INVALID_TYPE`, `INVALID_SUBJECT` (by type, R-24 revised),
     `INVALID_DURATION`, `INVALID_TS` (not RFC 3339 UTC), `TS_IN_FUTURE` (> now + 5 min),
     `DISCARDED` `RETENTION_EXPIRED` (< now − 90 d), `DEVICE_MISMATCH`, `CHILD_MISMATCH`,
     `UNKNOWN_POLICY`; `DISCARDED` `DELETED_RANGE` is added by Story 8. The per-event check
     never uses a library error message, so no value can leak into a reason.
  7. **One write transaction** (`BEGIN IMMEDIATE`, ≤ 500 rows each table): re-read the device
     status inside it (revoke wins: a batch reaching this point after the revoke committed is
     rolled back and answered 403, nothing stored); insert the accepted events and the
     `ACCEPTED` and `DISCARDED` sync records; commit.
  8. **Response** after the commit: `batch_id`, `summary`, `results` in request order by
     `event_id`, `reason` only for `REJECTED` and `DISCARDED`.
- **Rationale**: cheap refusals first; dedup before validation makes `DUPLICATE` independent of
  the body (contract); the in-transaction status read is the US3 publish/revoke pattern.
- **Alternatives considered**: validate with the pydantic model and map errors (rejected: error
  messages carry input values); one transaction per event (rejected: 500 commits per batch on
  the single writer).

### R-60 No-content guarantee (FR-111, SC-025)

- **Decision**:
  - The request log writes method, route template, status, duration and request id only, never
    bodies, query values or headers other than the request id (already true; asserted for this
    route).
  - Error bodies for 413 and 422 carry the code and a fixed message only; `details` is empty.
  - Per-event results carry `event_id`, `outcome`, `reason` only.
  - No exception message that could contain request content reaches a log: the route catches
    parse and validation errors itself and logs the code only. The global handler for
    unexpected errors logs `exc_info` (a traceback with the exception message); the event route
    therefore wraps its work and re-raises an unexpected error as a content-free error that
    keeps only the exception type, and a test forces such an error with a sentinel in the body.
  - Tests send sentinel strings (in prohibited keys and values, in invalid subjects, in a
    malformed body) and assert that none appears in the captured logs (every level), in any
    table of the database file (a byte search of the file after a WAL checkpoint), or in the
    response.
- **Rationale**: Constitution VII; the contract says rejected events are never echoed.

### R-61 Rate limits and Contract Pack v1.4.1

- **Decision**:
  - Application: 30 batches per device per 10 minutes → 429 `RATE_LIMITED`, `Retry-After` in
    seconds. A normal agent uploads every 5 minutes or at 100 queued events, so 30 leaves room
    for a reconnect catch-up (15 000 events).
  - nginx flood guard: `limit_req_zone $binary_remote_addr zone=ogk_events_rate:1m
    rate=60r/m;` and `location = /api/v1/device/event-batches { limit_req
    zone=ogk_events_rate burst=120 nodelay; proxy_pass https://ogk_app; }`. The location sets no
    header, so it inherits the server-level include of the shared header file (the
    `X-Forwarded-For` overwrite); the nginx config test checks it. `client_max_body_size 1m`
    stays: the application refuses 512 KiB – 1 MiB with its own 413 `BATCH_TOO_LARGE`; above
    1 MiB, the proxy's 413 goes through a new `error_page 413` location that answers
    `{"error":{"code":"PAYLOAD_TOO_LARGE",…}}` like the application's body limit.
  - Contract Pack v1.4.1 (documentation and values only, no schema change): the rate limits,
    the subject per event type, the `duration_sec` rule, executable names per FR-101.
- **Alternatives considered**: per-IP limit in the app (rejected: one household's devices share
  an address); no proxy limit (rejected: the route accepts the largest bodies).

### R-62 Event retention (`retention_activity`)

- **Decision**: the `retention_activity` job (R-07 table, 1 h) is built in US5 for events: it
  deletes `activity_events` with `ts < now − 90 d` and `event_sync_records` with
  `event_ts < now − 90 d`, in chunks of 1 000 rows per transaction, through the existing
  `JobRunner` with its lease. Each run is a `SYSTEM` change with origin
  `job:retention_activity` and its run time: it writes one structured log entry (origin,
  run time, deleted counts, no content). No household or policy audit record is written:
  events are not audited state (Constitution XII lists policy and household changes).
  Daily usage and tombstones join the job in Story 8 (T190). PRIVACY.md states 90 days.
  Approved 2026-12-11; the reading of Constitution XII is recorded in R-67.
- **Alternatives considered**: deleting at upload time (rejected: a device that stops
  uploading would keep its old events).

### R-63 Performance of a 500-event batch

- **Decision**: a perf test (`-m perf`, R-35 harness) uploads 100 batches of 500 valid events
  of mixed types through the app on one device each: targets p95 ≤ 0.5 s per batch (from the
  request to the response, including validation, 500 encryptions and 500 HMACs, and the
  commit), RSS growth ≤ 32 MiB over the run, and bytes per event (database size growth ÷
  events) reported. The VPS smoke records one batch's time.
- **Rationale**: AES-GCM and HMAC cost microseconds per value; the commit dominates. 0.5 s keeps
  the single writer free for heartbeats.

### R-64 Simulated agent: event queue

- **Decision**: `tests/agent_sim` gains an event queue (agent-sync §7.1): events get a UUIDv4
  `event_id` once; upload at ≥ 100 queued, every 5 minutes (virtual clock) or on reconnect; at
  most 500 per batch, split on 413; `ACCEPTED`, `DUPLICATE`, `DISCARDED`, `REJECTED` are removed
  from the queue; a lost response (the request committed, the reply never arrived) resends the
  same events with the same `event_id`s and gets `DUPLICATE`; 429 and 503 back off with the REST
  backoff.

### R-65 Deployment for User Story 5

- **Decision**: rehearse 0007 on a backup copy as for 0005 and 0006 (second `EnvironmentFile`):
  both chains unchanged, `alembic current` 0007, both tables present and empty, second upgrade a
  no-op, the real database at 0006. Install the new nginx site (the events location) with
  `nginx -t` and the config test. `scripts/vps_smoke_us5.py` (one HTTP connection,
  `@example.test` only, PASS/FAIL without content): a valid batch, a mixed batch with sentinel
  values, a replay (`DUPLICATE`), 501 events (413), a repeated `event_id` (422), another
  device's id (`DEVICE_MISMATCH`), revoke → 403 with nothing stored; the operator then checks
  the service log for the sentinel (0 lines) and records `MemoryCurrent` and the database size.

### R-67 Retention runs and Constitution XII (approved 2026-12-11, project owner)

- **Decision**: Constitution XII's rule for changes no request triggered (`SYSTEM` actor, no
  source IP, origin and run time) applies to changes of **audited state**: policies, household
  and account data, devices, and the other records the audit stores cover. Activity events,
  their sync records and daily usage are not audited state. Deleting them on schedule fulfils
  the retention promise of PRIVACY.md and is recorded by **one structured log entry per run**:
  actor `SYSTEM`, no source address, job name (the origin, `job:retention_activity` or
  `job:purge_removed_devices`), run time and deleted counts, never content. These are exactly the
  elements XII requires for a scheduled retention or purge job. No household, policy or security audit record is written for
  it.
- **Rationale**: an hourly audit record per run would grow the append-only chains with entries
  that name no audited change; the log entry gives the operator the same evidence.
- **Not to be re-opened** without a constitution amendment; a later story that deletes audited
  state on schedule still writes the `SYSTEM` record with its origin.

### R-68 Device purge deletes the device's usage and events (approved 2026-12-11)

- **Context**: since US3 the purge (FR-021a) skips a REVOKED or REMOVED device while any
  `device_daily_usage` row refers to it, and no job deletes usage before Story 8, so such a
  device is never purged: this breaks the 90-day promise of PRIVACY.md. With US5, events and
  sync records would block it the same way.
- **Decision** (a US5 task, not deferred to Story 8): when a device is due
  (`coalesce(removed_at, revoked_at) + 90 d < now`), the purge deletes, in the same transaction
  and before the device row, that device's `device_daily_usage`, `activity_events` and
  `event_sync_records` rows; the other reference checks (credentials, commands, privacy, child
  requests) still make it wait. The run is logged per R-67. A revoked device cannot upload after
  the revoke, so everything deleted is at least 90 days old except a usage day at most one day
  newer, which is within the promise "deleted 90 days after the change".
- **Tests** (RED first): a REMOVED device with usage rows, events and sync records older than 90
  days after removal is purged with all of them; one inside the 90 days is kept with all of
  them; an ACTIVE device's rows are never touched; another device's rows are untouched.

### R-66 Test strategy for User Story 5

- RED first; each RED function carries `red(story="US5", task=…)` naming its GREEN task.
- R-68's purge change is tested RED first like any other US5 task.
- Unit: the per-event validator (every reason, the order, the per-type subject rule), the
  envelope checks, the blind index (domain separation, equality).
- API against the contract: outcomes, summary, 413, 422, 429, 401/403; partial batches.
- Integration: migration 0007 (upgrade, idempotent, downgrade), dedup across batches, revoke
  race (revoke committed before the write transaction → 403, 0 rows), retention job with the
  virtual clock, the no-content sentinel search (logs, database file, responses).
- Property: random batches replayed in random order store each `event_id` once (SC-024).
- Simulated agent: queue, split, lost-response retry. Perf: R-63. No real sleeps.

## 6g. User Story 6 Design Decisions (2026-12-13)

Input: spec.md US6 (US6.1 – US6.20, FR-056 – FR-062, FR-078 for commands, FR-115 – FR-121,
SC-004 as revised, SC-027 – SC-029) and the clarifications of 2026-12-13; Contract Pack v1.5.0
(additive: 429 and 503 on `issueCommand`; the agent protocol is unchanged). R-22 (command
lifecycle, ordering, supersession) stays the base and is refined below; R-06 (commit hooks),
R-07 (jobs), R-31 (idempotency), R-67 (retention record) and R-68 (purge) are kept.

Reused without change (no re-implementation):

| What | Where | From |
|---|---|---|
| WebSocket endpoint, `ConnectionRegistry` (one socket per device, outbox of 8, `4403` on revoke, `post` / `notify` from any thread) | `src/ogk/modules/device_gateway/presentation/ws.py`, `src/ogk/modules/device_gateway/registry.py` | US3 (T121 – T123) |
| REST heartbeat with a `commands` list (empty until now) | `src/ogk/modules/device_gateway/presentation/rest_fallback.py`, `src/ogk/modules/device_gateway/application/heartbeat.py` | US3 (T116) |
| `Idempotency-Key`: key and request hash stored on the created row, 200 replay, 422 reuse | `src/ogk/platform/web/idempotency.py` (pattern: `children`, migration 0002) | US1 (R-31) |
| `SlidingWindowRateLimiter` keyed per device, 429 with `Retry-After` | `src/ogk/platform/ratelimit.py` (as in `src/ogk/modules/activity/application/services.py`) | US2 (R-09), US5 |
| Audit with the client IP; 503 `CLIENT_ADDRESS_UNAVAILABLE` before the use case runs | `src/ogk/platform/web/request_context.py`, `src/ogk/modules/audit/application/recorder.py` | US1 |
| Security events (free `type`, no CHECK) | `src/ogk/modules/audit/infrastructure/models.py` (`SecurityEventRow`) | US1 |
| `JobRunner` with leases; `SYSTEM` origin; one log entry per retention run | `src/ogk/platform/jobs.py`, `src/ogk/modules/activity/application/retention.py` | US1 (R-07), US5 (R-62, R-67) |
| `devices.command_seq` (last used sequence per device), read by `DeviceDirectory` | `migrations/versions/0003_devices.py`, `src/ogk/modules/devices/infrastructure/directory.py` | US2 |
| Device read model with `remaining_today_sec`; the child's time zone | `src/ogk/modules/devices/application/manage_devices.py` (T318), `src/ogk/modules/households/public.py` (`time_zone_of`) | US3 |
| Port pattern (`DeviceLifecycleListener`, `DeviceDataEraser`); a new in-transaction `DeviceDeactivationStep` follows it (R-76) | `src/ogk/modules/devices/application/ports.py` | US2, US5 (R-68) |
| Simulated agent: WebSocket transport, executed-command ids, precedence evaluator (`LockState.lock_command`) | `tests/agent_sim/client.py`, `tests/agent_sim/state.py`, `tests/agent_sim/enforcement.py` | US3, US4 |
| Smoke-script pattern with a WebSocket (`websockets.sync.client`, already a dependency through `uvicorn[standard]`) | `scripts/vps_smoke_us3.py` | US3 |

New: the content of `src/ogk/modules/commands/` (empty until now), migration 0008, and small
extensions named in each decision (a write callback in the registry, a new in-transaction deactivation
step port, a grants port for the device read model).

### R-69 Storage: `remote_commands` and migration `0008_commands`

- **Decision**:
  - Table `remote_commands` (data-model §3.7): `id` (the contract's `command_id`), `parent_id`
    (the household owner, as on every household table; there is no separate household id),
    `device_id` (FK devices CASCADE), `type`, `grant_minutes`, `seq`, `status`, `origin`
    (`PARENT`, `CHILD_REQUEST`; only `PARENT` is written in US6), `issued_by_user_id`
    (FK users SET NULL), `idempotency_key`, `request_hash`, `created_at`, `expires_at`,
    `delivered_at`, `acknowledged_at`, `completed_at` (the contract's field name; the plan
    request called it `finished_at`), `failure_code`, `closed_origin`, `superseded_by_id`
    (FK remote_commands SET NULL).
  - `closed_origin` records why a command that never ran was closed: `SUPERSEDED`, `EXPIRY`
    (the job or a lazy check), `DEVICE_REVOKED`, `DEVICE_REMOVED`; NULL for `EXECUTED` and
    `FAILED` and for open commands. CHECK: `closed_origin IS NOT NULL` exactly when status is
    `EXPIRED` or `SUPERSEDED`; `SUPERSEDED` ⇔ `closed_origin = 'SUPERSEDED'`.
  - Other CHECKs: type, status, origin, the grant pair (`GRANT_EXTRA_TIME` ⇔ `grant_minutes =
    15`), `failure_code` only with `FAILED` and from the contract's four codes, `expires_at >
    created_at`.
  - Indexes: UQ `(device_id, seq)`; partial `ix_remote_commands_open` on `(device_id, seq)`
    WHERE status IN (`PENDING`, `DELIVERED`, `ACKNOWLEDGED`) for delivery; partial
    `ix_remote_commands_open_expiry` on `(expires_at)` with the same predicate for the expiry
    job; `ix_remote_commands_completed_at` on `(completed_at)` for retention; `(device_id,
    created_at)` for the parent's list; UQ `(issued_by_user_id, idempotency_key)`.
  - `completed_at` is set for every terminal status (the time it became terminal), so one
    retention index covers all of them.
  - **Sequence**: inside the issuing `BEGIN IMMEDIATE` transaction, `UPDATE devices SET
    command_seq = command_seq + 1 WHERE id = ? AND parent_id = ? AND status = 'ACTIVE'
    RETURNING command_seq`, through a new `devices.public` operation
    (`allocate_command_seq`). No row → the device is not ACTIVE (409) or not the parent's
    (404, decided by a read before). SQLite has one writer and `BEGIN IMMEDIATE` takes the
    write lock first, so two issues can never get the same number; the in-transaction status
    check is also the revoke-wins check (US3 pattern).
  - **Migration 0008 is DDL only** (plus the audit rebuild of R-75): `remote_commands`.
    `child_requests` and the `child_request_id` column come with User Story 10 (SQLite allows
    `ADD COLUMN … REFERENCES` with a NULL default, and the one-grant-per-approval rule becomes a
    unique index then), so US6 does not create an empty table for a later story. The `origin`
    CHECK already allows `CHILD_REQUEST`, so US10 needs no rebuild of this table.
- **Rationale**: the contract's names where it has them; one partial index each for the two hot
  queries keeps them small (open commands are few, terminal rows grow until retention).
- **Alternatives considered**: `MAX(seq) + 1` from `remote_commands` (rejected: retention
  deletes old rows, so numbers could repeat and the agent's "lower than the highest executed
  lock-family `seq`" rule would refuse new commands); a status history table (rejected: the
  contract exposes the step times only, and the spec says the step times are the history);
  creating `child_requests` now as data-model §6 first planned (rejected: an empty table for
  US10, and US5 set the precedent of moving later-story tables to their story).

### R-70 Supersession

- **Decision**: in the issuing transaction, after the sequence is allocated and before the
  insert, a new `LOCK` or `UNLOCK` runs `UPDATE remote_commands SET status = 'SUPERSEDED',
  closed_origin = 'SUPERSEDED', superseded_by_id = :new, completed_at = :now WHERE device_id =
  ? AND type IN ('LOCK','UNLOCK') AND status IN ('PENDING','DELIVERED','ACKNOWLEDGED')`.
  `GRANT_EXTRA_TIME` neither supersedes nor is superseded. After commit, for each superseded
  command the gateway posts `command.cancelled {command_id, reason: "SUPERSEDED"}` to a
  connected agent (best effort; websocket §6.5). A superseded command is terminal, so it is
  never re-sent (R-71); a late result for it returns `SUPERSEDED` unchanged (R-72).
- **Rationale**: the contract's rule (openapi `issueCommand`, R-22); one transaction means the
  parent never sees two open lock-family commands for one device.
- **Alternatives considered**: superseding only `PENDING` ones of the opposite kind (the
  author's draft; rejected: the contract is wider and the agent's `seq` rule assumes it).

### R-71 Delivery and the moment a command becomes `DELIVERED`

- **Decision**:
  - **On issue**: after commit (R-06 hook), the gateway posts `command.deliver` (websocket
    §6.4: `command_id`, `seq`, `type`, `grant_minutes`, `created_at`, `expires_at`,
    `server_time`) if the device has a connection.
  - **WebSocket, exact moment**: a command becomes `DELIVERED` when the connection's writer has
    handed the frame to the socket (`send_text` returned without error). The registry's
    outbox entries gain an optional "written" callback; for a `command.deliver` frame it runs
    `MarkDelivered` in the thread pool: `UPDATE … SET status = 'DELIVERED', delivered_at = :now
    WHERE id = ? AND status = 'PENDING'`. A frame that is discarded (socket closed, outbox
    cleared, revocation) is never marked. If the ack arrives first, the conditional update
    changes nothing.
  - **Redelivery rule (clarified 2026-12-13)**: every open command **not yet acknowledged**
    (`PENDING` and `DELIVERED`, not expired) is re-sent on each WebSocket `hello` and listed in
    every REST heartbeat response until it is acknowledged or closed. `DELIVERED` is therefore
    never a reason to stop sending: a lost heartbeat response, or a frame written to a socket
    that died before the agent read it, can never lose a command; the agent's `command_id`
    dedup (websocket §6.4 rule 1) keeps execution at most once. `ACKNOWLEDGED` commands are not
    re-sent: the agent acknowledged them only after queuing them durably (§5.3, §6.4 "re-sends
    un-acked commands").
  - **On every (re)connection**, right after `hello`: those unacknowledged commands of the
    device, in `seq` order. The outbox holds 8 frames; the gateway posts at most 6 at a time (2 stay free for replies)
    and posts the next ones after each `command.ack` / `command.result` and on each WebSocket
    `heartbeat`. The connection remembers which command ids it already posted, so a command is
    posted once per connection (and again on the next connection).
  - **REST heartbeat**: inside the heartbeat's transaction, the same unacknowledged list (seq
    order, at most 50) is returned in `commands` of **every** response, and the `PENDING` ones
    become `DELIVERED` before the response (agent-sync §6). A `DELIVERED` command stays in the
    list of the next heartbeat until its ack arrives.
  - **Test** (RED first): a command marked `DELIVERED` through a REST heartbeat whose response
    is dropped is listed again in the next heartbeat; the simulated agent then executes it once
    and its status ends `EXECUTED` with one result applied.
  - Nothing in a delivered command names the parent, the origin, the issuer or the source
    address (FR-121).
- **Rationale**: "written to the socket" is the last point the server can observe; marking
  after the write keeps `DELIVERED` honest (US6.8) without blocking the writer on the database.
- **Alternatives considered**: marking `DELIVERED` when posted to the outbox (rejected: a
  closed socket would leave a never-sent command `DELIVERED`); raising the outbox limit
  (rejected: it protects memory against slow readers, US3).

### R-72 Transitions, at most once and idempotency

- **Decision**:
  - One domain function, `commands.domain.transition(command, event, now)`, holds the whole
    state machine of data-model §3.7 and is the only code that changes a status. Events:
    `delivered`, `acknowledged`, `result(EXECUTED | FAILED, failure_code)`, `expired(origin)`,
    `superseded(by)`. A move the machine does not allow from the current status is a no-op
    that returns the current status; terminal statuses never change. Each write is a
    conditional `UPDATE … WHERE id = ? AND status = :seen`, so a concurrent change wins once.
    A result may arrive while the command is still `PENDING` (the written-callback has not run
    yet and the ack was lost): `PENDING → EXECUTED | FAILED` is allowed (the contract is silent
    on it; added at analysis, 2026-12-13).
  - Ack and result arrive over the WebSocket (`command.ack`, `command.result`, replacing the
    US3 `NOT_FOUND` answer) or REST (`POST /device/commands/{id}/acknowledgements` and
    `/results`); both call the same use cases. A command of another device, or an unknown id,
    is `NOT_FOUND` (WebSocket `error NOT_FOUND`, REST 404).
  - The result body is the contract's `CommandResult` with no other field: `FAILED` needs one
    of the four failure codes; `EXECUTED` with a failure code, or `FAILED` without one, is
    invalid (REST 422 `VALIDATION_FAILED`, WebSocket `error INVALID_MESSAGE`); values are never
    echoed or logged.
  - A result for a command that is `EXPIRED`, stored or due (R-73), changes nothing, answers
    `EXPIRED`, and records security event `LATE_COMMAND_RESULT` (device id, reason code only).
  - The agent dedupes by `command_id` (contract); the server makes repeats harmless:
    a repeated ack or result returns the current status. `Idempotency-Key` on the parent's
    `POST` follows R-31 (replay 200 with `Idempotent-Replayed: true`; same key, other body
    422 `IDEMPOTENCY_KEY_REUSED`).
- **Rationale**: one place for the rules makes SC-027 provable with a property test over random
  event orders.
- **Alternatives considered**: per-route status checks (rejected: the WebSocket and REST paths
  would drift).

### R-73 Expiry

- **Decision**:
  - `expires_at` is fixed at issue: `LOCK`, `UNLOCK` → `created_at + 10 min`;
    `GRANT_EXTRA_TIME` → the first instant of the next local date in the **child's time zone**
    (`children.time_zone`, the household time zone set by the parent, read through
    `households.public.time_zone_of`), computed with `zoneinfo`; if local midnight does not
    exist that day (a DST jump at midnight), the first existing instant after it. A later
    change of the child's time zone does not move an issued command's expiry.
  - **Lazy check**: every read and use (status and list reads, delivery, ack, result) treats a
    non-terminal command with `expires_at <= now` as `EXPIRED`; a write path (ack, result,
    delivery) persists it with `closed_origin = 'EXPIRY'`. The parent's reads report it
    `EXPIRED` at once, so the 15 s of SC-029 hold for what the parent sees.
  - **Job `expire_commands`** (the R-07 job, interval **10 s**, lease): `UPDATE … SET status =
    'EXPIRED', closed_origin = 'EXPIRY', completed_at = expires_at WHERE status IN (open) AND
    expires_at <= now` through the partial expiry index. It is a `SYSTEM` change with origin
    `job:expire_commands`; it writes one structured log entry only when it changed rows
    (R-67's elements, counts only), not every 10 s. It pushes nothing (the agent checks
    `expires_at` itself, websocket §6.4 rule 2): `command.cancelled {reason: EXPIRED}` is never
    sent, neither on expiry nor on revoke; the contract makes it best effort (§6.5) and only
    `SUPERSEDED` cancellations are sent.
- **Rationale**: 10 s (not R-07's 15 s) keeps stored statuses within SC-029 even without a
  read; the lazy check covers the gap between runs.
- **Alternatives considered**: only the job (rejected: a read just after expiry could still
  show `PENDING`); only lazy checks (rejected: stored rows would stay open and keep counting as
  open for delivery queries).

### R-74 The grant's effect on remaining time

- **Decision**: an executed `GRANT_EXTRA_TIME` always belongs to the child's local date on
  which it was **created**, since it expires at the next local midnight. The device read model
  (`manage_devices.py`, T318) adds, through a new consumer-owned port in `devices`
  (`GrantedTimeReader`, adapter in `commands`, bound in `ogk.bootstrap`), the sum of
  `grant_minutes × 60` over that device's `EXECUTED` grants created on the child's current local
  date: `remaining_today_sec = max(0, quota_sec + granted_sec − used_sec)`; with no quota it
  stays `null`. Grants add up with no cap. The schedule is never relaxed: the server reports
  quota time only, and the agent never lets granted time be used inside a restricted slot (the
  agent's rule; US6.18). The agent applies the grant to its own counter when it executes it.
  FR-117's "local day on which it executed" and the creation date are the same day: a grant
  expires at the next local midnight, so it can only execute on the day it was created.
- **Rationale**: the `devices` → `commands` direction would be a cycle in the module graph
  (R-33; `commands` already uses `devices.public`), so a port keeps `devices` independent, as
  `DeviceDataEraser` did in US5.
- **Alternatives considered**: storing granted seconds in `device_daily_usage` (rejected: usage
  is device-reported only, R-25/R-26); counting grants by execution date (rejected: the result
  can arrive after midnight while the grant was for the day before).

### R-75 Audit of issued commands

- **Decision**: each issued command writes one household audit record in the issuing
  transaction: actor `PARENT`, the parent's user id, the client IP (encrypted, as for every
  household record), action `COMMAND_ISSUED`, target `DEVICE` / device id, values
  `{command_id, type}` (no grant amount choice exists; `grant_minutes` is implied).
  `household_audit_records` allows a fixed set of actions (CHECK), so migration 0008 rebuilds
  that table to add `COMMAND_ISSUED`, keeping every row, its order and hash chain, all
  constraints, and re-creating both immutability triggers (the 0003 / 0005 pattern, data-model
  §6). Status changes after the issue (delivery, results, expiry, supersession, revoke closure)
  are operational records of the command, not audited state (R-67's reading): they are kept on
  the command row (`closed_origin`, step times) and, for jobs, in the job's log entry.
- **Rationale**: FR-121 (actor and address); the rebuild is the only way SQLite changes a CHECK.
- **Alternatives considered**: a security event per command (rejected: security events are not
  the parent's audit trail); dropping the CHECK (rejected: Constitution V).

### R-76 Revoke and removal close open commands

- **Decision**: a **new in-transaction port** in `devices`, `DeviceDeactivationStep`:
  `on_deactivation(uow, device_id, origin)` with origin `DEVICE_REVOKED` or `DEVICE_REMOVED`,
  called by every use case that moves a device out of `ACTIVE` (parent revoke, parent remove,
  the refresh-reuse revocation) inside its transaction, before commit. The existing
  `DeviceLifecycleListener` is **not changed**: it stays an after-commit call, exactly as T086's
  tests assert (`tests/integration/devices/test_revocation_ports.py`), and remains free for
  privacy (T192). (Corrected 2026-12-13 at task generation: changing that port's timing would
  have changed T086's tests, which must stay unchanged.) The commands adapter runs `UPDATE … SET
  status = 'EXPIRED', closed_origin = :origin, completed_at = :now WHERE device_id = ? AND
  status IN (open)`. Nothing is pushed. **Order (clarified 2026-12-13)**: the command closure
  is part of the revoke's transaction; the WebSocket close `4403` (`DeviceConnectionTerminator`)
  and the `DeviceLifecycleListener` stay **after-commit** hooks as today, so a revoke that rolls back closes nothing and leaves
  the commands open. All existing US2/US3 revoke and remove tests stay green **unchanged**; a
  new test forces the revoke transaction to fail after the hook ran and asserts the device stays
  `ACTIVE`, its commands stay open (status and `closed_origin` unchanged) and its socket stays
  open and served.
  The revoke's own `DEVICE_REVOKED` / `DEVICE_REMOVED` household record is unchanged; the
  commands' `closed_origin` distinguishes them from a natural expiry (`EXPIRY`). Privacy's
  planned consumer (T192) uses the same in-transaction call.
- **Rationale**: the spec requires the same transaction (US6.3, FR-119); a separate port leaves
  the after-commit contract of the existing ports, and their tests, untouched.
- **Alternatives considered**: the existing after-commit call (rejected: a crash between commit
  and the call would leave open commands of a revoked device); a new `CANCELLED` status
  (rejected: not in the contract).

### R-77 Issue limit: 10 commands per device per minute

- **Decision**: a `SlidingWindowRateLimiter(limit=10, window=60 s)` keyed by device id, checked
  after ownership (404) and before the transaction; over the limit → 429 `RATE_LIMITED` with
  `Retry-After` (seconds until the oldest hit leaves the window), nothing created. Idempotent
  replays do not count. Memory only: one worker (R-02), so one limiter; a restart clears it,
  which at worst allows 10 more commands to a device in the minute of the restart — acceptable
  for a limit that protects the agent and the parent's own device from bursts.
- **Alternatives considered**: a persisted window (rejected: a write per issue for no security
  gain); counting rows in `remote_commands` (rejected: idempotent replays and superseded rows
  would complicate the count, and it adds a query to every issue).

### R-78 Retention of terminal commands (FR-078)

- **Decision**: the R-07 job `retention_operational` (24 h, lease), built now for commands
  only, with the US5 retention pattern (`RetainActivity`: chunks of 1 000 rows per transaction,
  one structured log entry per run with origin `job:retention_operational`, run time and
  counts, R-67): `DELETE FROM remote_commands WHERE completed_at < now − 90 d` (terminal rows
  only; open rows have no `completed_at`). Resolved child requests (US10) and deletion requests
  (US8) join the same job later. For the device purge, `commands` binds a `DeviceDataEraser`
  (R-68 pattern) instead of the reference checker planned for T236: when a REVOKED or REMOVED
  device is due, its commands (all terminal since R-76) are deleted with it.
- **Rationale**: the job that R-07 and data-model §5 already assign to commands; the module that
  owns the rows deletes them (R-33), with the same code shape as `retention_activity`.
- **Alternatives considered**: adding commands to `retention_activity` (rejected: the activity
  module would delete another module's rows; the plan request said "reuse the US5 job", and
  this reuses its pattern and runner, not its module); a reference checker (rejected: the purge
  would wait up to one more retention run for nothing).

### R-79 Latency: SC-004 (p95 ≤ 5 s over 20 trials per type)

- **Decision**:
  - **Local latency test** (`tests/perf/test_command_latency.py`, required for T170 by
    tests/traceability/performance_gate.yml; run with `-m perf` at its group and before release): one simulated agent
    connected by WebSocket to the app; for each type, 20 trials: issue → `command.deliver` →
    `command.ack` → execute (instant in the simulator) → `command.result` → the parent's
    `GET /commands/{id}` shows `EXECUTED`. Each trial's wall time (monotonic clock, no sleeps)
    is recorded; p95 per type must be ≤ 5 s (it is expected in milliseconds; the budget is for
    the real agent and network). Values go to `docs/evidence/perf/command_latency.json`.
  - **VPS smoke** (`scripts/vps_smoke_us6.py`, US3 pattern with `websockets.sync.client`):
    three synthetic agents, one per type, round-robin, 20 trials each over the real network
    and nginx; at most 10 per device per minute, so about 2 minutes; prints the p95 per type
    and PASS/FAIL, no content. The real-agent run stays the external validation of SC-004.
- **Alternatives considered**: a test in the normal suite (rejected: the performance gate
  already lists T170's file under `tests/perf`; the Q10 acceptance journey (T154) still checks
  the functional path in every run).

### R-80 Deployment, memory and tests for User Story 6

- **Deployment**: rehearse 0008 on a backup copy (second `EnvironmentFile`, as for 0005 –
  0007): both chains verify with 0 breaks before and after the household-audit rebuild, the
  record count unchanged, `remote_commands` present and empty, a second upgrade a no-op, the
  real database at 0007. No nginx change (the command routes sit under the existing
  `/api/v1/` location). Then the update and `vps_smoke_us6.py` (R-79), revoke with an open
  command → `EXPIRED`, a late result → `LATE_COMMAND_RESULT`.
- **Memory**: one worker. New state in memory: the rate limiter (≤ 10 timestamps per device)
  and each connection's set of posted command ids (open commands only): well under 1 MiB for a
  household-sized VPS; the measured peak (~158 MiB after US5) is expected to stay within a few
  MiB of it, far below `MemoryHigh` 450M. Recorded in the smoke evidence.
- **Tests** (RED first; `red(story="US6", task=…)` naming the GREEN task; no real sleeps):
  unit (the state machine, every allowed and refused move; expiry instants incl. a DST
  midnight; the grant sum); property (random orders of deliver / ack / result / expiry /
  supersede: at most one terminal move, never `EXECUTED` without a result, SC-027); API against
  the contract (201, 404, 409, 422, 429, 503, replay, admin 403, list paging); integration
  (migration 0008 upgrade / idempotent / downgrade and the audit rebuild keeping the chain;
  supersession; revoke closes open commands in the same transaction; restart keeps `PENDING`
  and delivers on reconnect, SC-028; the expiry job with the virtual clock, SC-029; retention
  and the purge eraser); simulated agent (deliver, ack, result, duplicate frames over WebSocket
  and heartbeat, `command.cancelled`, `LOCK` with the evaluator: exemptions allowed, everything
  else blocked; `UNLOCK` under a schedule slot still restricted); acceptance Q10, Q11 (R-79).

## 6h. User Story 7 Design Decisions (2026-12-13)

Input: spec US7 (US7.1 – US7.10, FR-122 – FR-125, SC-030 – SC-032), Contract Pack v1.6.0. US1 –
US6 decisions are reused, not re-planned. Decided on 2026-12-13: no `origin` field in
`PolicyAuditRecord` (`actor_role` `SYSTEM` is enough); the consent wording is checked by its
owner; external teams are told after deploy.

### R-81 Parent policy history and one shared query (FR-122, FR-123, SC-030)

- **Decision**: `GET /children/{child_id}/policy-history` (`listPolicyHistory`) in
  `audit/presentation/policy_history.py`. Guards: parent session (admin 403, child-view token
  401, as every parent route); the child must be this parent's and not deleted
  (`households.public`, else 404). Optional `device_id`: accepted when `devices.public` reports
  a device of this child in any status (ACTIVE, REVOKED, REMOVED), or, after the device was
  purged, when this child's policy records name it; otherwise 404 (contract `DeviceFilter`).
  `ChildPolicyHistory` becomes `PolicyHistory.page(parent_id, child_id, device_id=None,
  before_seq, limit)`, one store query: `WHERE parent_id = ? AND child_id = ? [AND device_id =
  ?] [AND seq < ?] ORDER BY seq DESC LIMIT limit + 1` (the unique `(parent_id, seq)` index
  serves it; no new index). Cursor `{"s": seq}` through the existing `CursorCodec`. Both routes
  map entries with one `to_record(entry, viewer)` function; the only branch is the `ADMIN`
  actor id for the child (R-82). The child view calls the same use case without a device
  filter, so SC-030 holds by construction; a test compares both pages field by field.
- **Rationale**: one query and one mapper cannot drift; keyset on the per-household `seq` is
  already stable and used by the child view.
- **Rejected**: a second parent-only query (two code paths to keep equal); offset pagination
  (unstable while records are written); refusing a purged device's filter (its history stays
  in the unfiltered list, so the filter should still work).

### R-82 Source address for both readers (FR-123; Contract Pack v1.6.0)

- **Decision**: the store decrypts `source_ip_enc` with `POLICY_IP_AAD` for both readers;
  `SYSTEM` records have none (the CHECK of 0005 already guarantees it), so `source_ip` is null
  only for them. The child view still returns `actor_user_id` null for `ADMIN` actors (contract
  wording kept; no such record exists in v1). `previous_value` / `new_value` keep the US3
  mapping for both (`OVERRIDE_REMOVED` → `new_value` null, as the contract states).
- **Rationale**: brief F4 + NT5 (spec clarification 2026-12-13).
- **Rejected**: masking part of the address for the child (not what F4 says; would break
  SC-030).

### R-83 Security events for a parent's revoke and removal (FR-124)

- **Decision**: `change_device` (`devices/application/manage_devices.py`) records, in the same
  transaction as the status change and the household record, a security event through
  `ctx.audit.record_security_event`: type `DEVICE_REVOKED` or `DEVICE_REMOVED` (already in
  data-model's list of types), `user_id` the parent, `device_id`, the request's client IP,
  `reason_code` `PARENT`. The refresh-reuse auto-revocation keeps its single
  `DEVICE_REFRESH_REUSE` event. `security_events.type` is `String(40)` with **no CHECK**
  (`migrations/versions/0001_identity_audit.py`, rebuilt without one in `0003_devices.py`), so
  **no migration** is needed; the planned US8 migration keeps the number `0009_privacy` and
  nothing is renumbered.
- **Rationale**: the store and writer exist; the event is cheap and atomic with the change.
- **Rejected**: writing it after commit (could be lost; FR-124 is about the change itself); a
  CHECK on `type` (needs a table rebuild with its triggers for no gain).

### R-84 `retention_security` (FR-125, SC-031)

- **Decision**: `audit/application/security_retention.py`, job name `retention_security`,
  every 24 h through the `JobRunner` lease (US6 shutdown fix applies). `cutoff = clock.now() −
  365 d`; each transaction deletes at most 1 000 rows `WHERE occurred_at < :cutoff AND
  occurred_at < strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-365 days')` (the trigger's own window,
  `RETENTION_WINDOW` in 0001), so a chunk never aborts on the trigger. The token is checked
  before each chunk; the worst case after `stop()` is one 1 000-row delete, far below
  `TimeoutStopSec=20`. One log entry per run: actor `SYSTEM`, origin `job:retention_security`,
  run time, deleted count; never an id, type or address. The `ix_security_events_occurred_at`
  index serves the delete.
- **Rationale**: same pattern as `retention_activity` and `retention_operational` (R-67, R-78);
  the double condition makes the job and the trigger agree whatever the app clock says.
- **Rejected**: folding it into `retention_operational` (different store and window); dropping
  the trigger window (weakens append-only); a 1-hour interval (no requirement for it).
- **Scope**: security events only. Deleting administrator audit records after 365 days
  (FR-078) is **deferred to User Story 12** (decided 2026-12-13): `admin_audit_records` is one
  hash chain across all records (`prev_hash`, `record_hash`, `last_admin_hash`), so deleting its
  oldest records cuts the chain's start. The admin chain verifier, built with US12, must define
  how a chain whose head records were deleted by retention is verified (for example, starting
  from the oldest remaining record's `prev_hash`). No administrative record reaches 365 days
  before December 2027.

### R-85 No job deletes policy audit records (FR-125, SC-031)

- **Decision**: two layers. (1) The existing `policy_audit_records_no_delete` trigger aborts
  any delete unless the owner is `PURGING` (account purge, deferred with US12). (2) A guard test
  builds the container, seeds aged rows of every kind (activity, commands, removed devices,
  expired credentials, security events older than a year) together with policy audit records,
  runs **every registered job** (`container.jobs.names()`) once, and asserts the policy-audit
  count unchanged and `ogk audit verify` clean. The test pins the set of job names
  (`cleanup_auth`, `purge_removed_devices`, `retention_activity`, `expire_commands`,
  `retention_operational`, `retention_security`): a new job fails it until added. A static
  check asserts no module outside `audit` names `policy_audit_records`.
- **Rationale**: the trigger proves it for SQL; the job sweep proves the behaviour.
- **Rejected**: relying on the trigger alone (a job could still try and fail noisily every day).

### R-86 No secrets in security events (SC-032)

- **Decision**: an integration test drives each writer with sentinel values: a wrong password
  `sentinel-pw-…`, an unknown e-mail `sentinel-…@example.test`, a forged refresh token, a session
  cookie and a CSRF token with sentinel content, a reused refresh token, a late command result,
  a revoke and a removal. It then reads every `security_events` row (with `source_ip`
  decrypted) and the captured log records, and asserts no sentinel appears; the unknown-e-mail
  failure has `user_id` null and a reason code only. Reuses the sentinel pattern of
  `test_log_privacy.py`.
- **Rejected**: a schema-only argument (the columns allow free text in `reason_code`).

### R-87 Deployment, memory and tests for User Story 7

- **Deployment**: no migration, so no rehearsal; the usual update (backup, install, switch,
  restart). After it: `alembic current` 0008, both chains verify, `retention_security` logs
  its first run with origin `job:retention_security`. Smokes: US2 – US6 (US3 with its fixed
  address check) and `vps_smoke_us7.py`: the parent and the child read the same history with
  the request address on parent changes; a device filter; another household's child 404; a
  revoke writes a `DEVICE_REVOKED` security event (counted on the VPS with a read-only query,
  numbers only).
- **Docs**: `docs/deployment/vps.md` gains the SSH hardening drop-in and the release-retention
  rule (plan.md, approved changes).
- **Memory**: no new state in memory; a history page holds at most 100 records with their
  snapshots. Peak after US6 ~168 MiB; expected within a few MiB; recorded in the smoke
  evidence.
- **Tests** (RED first; `red(story="US7", task=…)`; no real sleeps): API against the contract
  (parent 200 with pages and filter, 404 child / device, 403 admin, 401 child-view token, 400
  bad cursor; parent and child pages equal, SC-030); integration (revoke and removal security
  events in the same transaction, none on a rolled-back revoke; `retention_security` with
  rows at 364 and 366 days, the token stopping between chunks; the job sweep of R-85; the
  sentinels of R-86); acceptance Q12. Existing tests changed only as approved (plan.md).

## 6i. User Story 8 Design Decisions (2026-12-14)

Input: spec.md US8 as rewritten and clarified on 2026-12-14 (US8.1 – US8.15, FR-078 – FR-083,
FR-126 – FR-132, SC-033 – SC-036) and Contract Pack v1.7.0 (parent routes only). These
decisions revise R-26 and R-32 (marked there) and add R-88 – R-97.

### R-88 Migration `0009_privacy` (spec FR-126; data-model §3.10)

- **Decision**: one revision, `0009_privacy`:
  1. **`data_deletion_requests`**, **`device_deletion_instructions`**, **`deletion_tombstones`**
     as in data-model §3.10, with these additions to the planned tables: `scope`
     (`ACTIVITY`, `CHILD`) and `created_at` on the request; `closed_at` on the instruction (set
     for `CONFIRMED` and `UNCONFIRMABLE`, used by retention); `end_local_date` and
     `end_day_cleared_at` on the tombstone (the deletion-day rule, R-90). CHECKs encode the
     contract's vocabulary and single-row rules (scope, statuses, `COMPLETED` ⇔
     `server_completed_at`, `CONFIRMED` ⇔ `confirmed_at`, terminal ⇔ `closed_at`, `range_start <
     range_end`, a `CHILD` request has no range). `child_id` has no foreign key on the request
     and the tombstone (they outlive the child).
  2. **`household_audit_records` rebuilt** so its action CHECK accepts
     `ACTIVITY_DELETION_REQUESTED`, exactly as 0008 did for `COMMAND_ISSUED`: every row copied
     in its original order with its stored hashes (each household's chain unchanged), every
     constraint keeps its name, the index re-created, both append-only triggers re-created word
     for word. No table references `household_audit_records`, so the rename rewrites nothing
     else; `PRAGMA foreign_key_check` and `integrity_check` are clean afterwards.
  3. **`deletion_journal_state`**, one row (`id = 1`, CK), `applied_seq` 0: the highest journal
     sequence the database has applied (R-93). A table of its own, because `system_revisions`
     has a CHECK on `name` and belongs to `classification` (adding a name would rebuild it).
  - **Downgrade** (local throwaway databases only; the VPS rolls back by restoring a backup):
    refuses while any request, instruction or tombstone row exists, or any
    `ACTIVITY_DELETION_REQUESTED` record exists (dropping a tombstone could restore deleted data;
    removing an audit record would break a chain); otherwise drops them and
    `deletion_journal_state`, and restores the exact 0008 household table. Tested: upgrade, a
    second upgrade is a no-op, downgrade on an empty copy, refusal with data.
  - **Gate**: the implementation stops before the first run of 0009 against any database other
    than a test one; a rehearsal on a copy of the VPS backup is required before the deploy
    (R-97).
- **Rationale**: the tables were designed in data-model since 2026-11-29 and moved out of 0007 on
  2026-12-11; the audit rebuild is the proven 0005 / 0008 pattern.
- **Rejected**: a separate revision for the audit rebuild (two rehearsals for one release); a
  table of allowed actions instead of a CHECK (changes the audit design for one value);
  rebuilding `children` to make `age_band` and `time_zone` nullable (R-92: with
  `foreign_keys=ON` during migrations, dropping `children` would cascade-delete every device,
  policy and usage row).

### R-89 Activity-data deletion request (spec FR-079, FR-080, FR-126, FR-128; US8.2 – US8.4)

- **Decision**: `POST /children/{child_id}/activity-deletions` in the new `privacy` module.
  1. Parent session and CSRF; the client IP is resolved first (503
     `CLIENT_ADDRESS_UNAVAILABLE` before any write); the body: both bounds omitted = all data
     (the tombstone ends at the request time), `range_end` alone = from the beginning,
     `range_start < range_end ≤ now` (422 `VALIDATION_FAILED` otherwise, field paths only); a
     `range_end` at most 5 minutes after the server clock (a parent clock running ahead) is
     stored as now, further ahead is 422 (decided 2026-12-15); `range_start` alone ends now;
     `Idempotency-Key` as R-31 (same key and body → `200` with the same request).
  2. **One `BEGIN IMMEDIATE` transaction**: the child is this parent's and not deleted (404);
     insert the request (`scope ACTIVITY`, `IN_PROGRESS`), its tombstone (`end_local_date` = the
     child-local date of the end), one instruction per device of the child (ACTIVE →
     `PENDING`; REVOKED or REMOVED → `UNCONFIRMABLE` with `closed_at`), and the household record
     `ACTIVITY_DELETION_REQUESTED` (actor the parent, the client IP, target the child,
     `new_value {deletion_request_id, range_start, range_end}`: identifiers and the range only).
  3. After commit: append the journal line (fsync) and store its `journal_seq` (R-93); post
     `deletion.instruction` to connected devices (R-91); kick the `privacy_deletions` job.
  4. Answer `202` with `DeletionRequest` (`server_status IN_PROGRESS`, per-device statuses).
  - **Server deletion**: job `privacy_deletions` (every 60 s, and kicked after each request;
    job lease; `CancelToken` checked before each chunk, R-67 pattern): for each `IN_PROGRESS`
    request, oldest first, delete the child's events in the range (their sync records are kept
    with `activity_event_id` NULL, so a re-upload stays `DUPLICATE`) and the usage rows of the
    range's past local dates, 1 000 rows per transaction. `privacy` (layer 6) cannot import
    `activity` (layer 7) or `commands` (same layer), so it defines eraser ports that those
    modules implement and `bootstrap` binds; `devices`, `policies` and `households` are lower
    and called through their `public.py`; then `COMPLETED` with
    `server_completed_at`. The same job runs the day-end step of R-90. One `SYSTEM` log entry per
    run that changed anything (origin `job:privacy_deletions`, counts only).
  - Reads: no route returns past-day usage or events yet (reports are User Story 11), so nothing
    is visible while a request is `IN_PROGRESS`; US11 must exclude tombstoned ranges (R-26 step
    5, unchanged).
- **Rationale**: the contract answers `202`; chunks keep heartbeats and uploads waiting at most
  one short transaction; a crash leaves `IN_PROGRESS` rows that the next run (or the start-up
  replay) completes.
- **Rejected**: deleting inline before answering (long request, one large transaction blocking
  every writer); a background task tied to the request (lost on restart); soft-delete flags
  (R-26).

### R-90 Late data and the deletion-day rule (spec FR-082, FR-127; US8.2, US8.7, US8.8)

- **Decision**:
  - **Events**: inside the upload's existing unit of work (`activity/application/ingest.py`),
    after the duplicate check and the validator (so `RETENTION_EXPIRED` keeps priority), an event
    whose `ts` lies in a tombstone of its child (`[range_start or −∞, range_end]`) is
    `DISCARDED` `DELETED_RANGE`; its `event_id` is recorded like any discarded one, so a replay
    is `DUPLICATE`. The tombstones are read once per batch from `privacy.public` (`activity`
    is layer 7, `privacy` layer 6, so the import is allowed; `.importlinter`, R-33).
  - **Usage** (`devices/application/record_heartbeat.py`, through a consumer-owned port that
    `devices` (layer 5) defines and `privacy` implements, bound in `bootstrap`): an entry of `usage` or `usage_backfill` whose local date a tombstone covers is
    discarded silently (like dates outside today − 7 … today + 1), **except** the date containing
    `range_end` while that date is still today in the child's time zone. "Covered" = from the
    local date of `range_start` (or the beginning) through `end_local_date`.
  - **Day end**: the `privacy_deletions` job deletes, for each tombstone with
    `end_day_cleared_at` NULL whose `end_local_date` is before the child's today, the usage rows
    of that date, and sets `end_day_cleared_at`; from then on every report for the date is
    discarded by the rule above. A `CHILD` tombstone is cleared at creation (all usage goes at
    once).
  - **Deleted child**: its devices are `DELETION_PENDING`: uploads are 403
    `DEVICE_DELETION_PENDING` (existing), heartbeats are served but their usage is ignored, and
    after revocation everything is 403 `DEVICE_REVOKED` (existing).
  - The agent side is unchanged (agent-sync-protocol §6 wording revised in Contract Pack v1.7.0,
    no message shape change; agents never see a usage outcome).
- **Rationale**: the decision of 2026-12-14 (spec FR-127): today's counter is enforcement state,
  past days are history.
- **Rejected**: accepting the deletion day's reports after it ended (deleted usage would come
  back through the next day's backfill); deleting today's row at once (the quota would restart
  from zero until the next heartbeat).

### R-91 Delivering and confirming instructions (spec FR-080, FR-081, FR-128; US8.5, US8.6, US8.12)

- **Decision** (the US6 command pattern, R-71):
  - **WebSocket**: `deletion.instruction` frames, payload exactly the contract's
    `DeletionInstruction` (`scope` from the request). Posted after the creating commit to a
    connected device (`registry.post` with a *written* callback), after every `hello`, and after
    every WebSocket heartbeat for each open instruction (`PENDING`, `DELIVERED`) not yet posted
    on this connection. The written callback moves `PENDING → DELIVERED` with a conditional
    update. Agents deduplicate by `instruction_id`.
  - **REST heartbeat**: `deletion_instructions` lists every open instruction of the device; they
    become `DELIVERED` in the heartbeat's transaction. Listed until confirmed or closed, so a
    lost response never loses one.
  - **Confirm**: `deletion.confirm` (WebSocket, answered `deletion.confirm.ok`; removed from
    `NOT_YET` in `device_gateway/presentation/ws.py`) or `POST
    /device/deletion-instructions/{id}/confirmations` (`200`). Another device's or an unknown
    instruction → `NOT_FOUND`. A conditional update moves an open instruction to `CONFIRMED`
    (`confirmed_at` and `closed_at` = server time; the agent's `deleted_at` is validated, not
    stored); a repeat, or a closed instruction, answers OK with nothing changed.
  - **`CHILD` confirmation**: in the same transaction the device becomes `REVOKED` (credentials
    revoked; household `DEVICE_REVOKED` with actor `DEVICE` and the request's client address,
    no origin, like any change a device's request causes; security event `DEVICE_REVOKED`
    reason `CHILD_DELETED` with the same address). Corrected during T267 (2026-12-16): the
    earlier `SYSTEM` actor with origin `deletion-confirmed` broke constitution XII (SYSTEM is
    never request-triggered, R-39); no new exception to that rule, and the existing origin and
    address CHECKs hold unchanged. The address is resolved exactly like a REST request's, from
    the WebSocket handshake too (`X-Forwarded-For` only from a trusted proxy). Without an
    address the confirmation is refused before anything changes (REST `503
    CLIENT_ADDRESS_UNAVAILABLE`, WebSocket `error INTERNAL`); the agent retries, and the 30-day
    job remains the backstop. Its other open instructions become
    `UNCONFIRMABLE`; after commit the socket is closed with `4403` once
    `deletion.confirm.ok` was written, and the revocation is published to the registry.
  - **Revoke or removal** (parent, refresh reuse, the 30-day job): `privacy` binds an
    in-transaction `DeviceDeactivationStep` (US6 port, `devices/application/ports.py`) that
    closes the device's open instructions as `UNCONFIRMABLE`.
  - **Child deletion over earlier requests**: earlier instructions stay open and deliverable in
    deletion-only mode; whichever is confirmed first, the revocation closes the rest.
  - Purge: `privacy` binds a `DeviceReferenceChecker`, so a device is not purged while
    instructions still name it (they go with their request's retention, R-95).
- **Rationale**: the same guarantees as commands (delivered at once when possible, redelivered
  until settled) with code that already exists.
- **Rejected**: marking `DELIVERED` when posted (a frame queued on a dying socket would count);
  a window as for commands (instructions are few and small); storing the agent's `deleted_at`
  (agent clock, no use).

### R-92 Child deletion end to end (spec FR-079a, FR-130, FR-131; US8.10 – US8.13)

- **Decision**: `DELETE /children/{child_id}` (owned by `privacy`, which calls
  `households.public`, `devices.public` and `policies.public`, and reaches commands and activity
  data only through its eraser ports, R-89).
  1. Session, CSRF, client IP (503 first); the child is this parent's and not deleted (404, also
     for a repeat).
  2. **One transaction**: `children.deleted_at` = now; the profile is erased in place:
     `display_name_enc` = the encryption of `""`, `age_band` = the constant `AGE_6_11` and
     `time_zone` = `UTC` (fixed placeholders, the same for every deleted child; the row is never
     shown again, and every `OwnerScope` children query adds `deleted_at IS NULL`); a request
     (`scope CHILD`, no range) with its tombstone (no start, end = now, cleared at once); every
     ACTIVE device → `DELETION_PENDING` with a `PENDING` instruction (REVOKED or REMOVED →
     `UNCONFIRMABLE`); the devices' **open** commands are deleted (they could no longer be
     acknowledged; their `COMMAND_ISSUED` records stay); the household record `CHILD_DELETED`
     with identifiers only (existing guard).
  3. After commit: journal line, `deletion.instruction` (`scope CHILD`) to connected devices,
     kick `privacy_deletions`, `202` with the request.
  - **Server data** (`privacy_deletions`, chunks): all events, all usage (today's included),
    the remaining commands, the devices' `device_policy_state` rows, the child policy and every
    device override (versions go with their policy; the `policy_versions_no_delete` trigger
    allows it because the policy row is gone first, proven by a test), child requests when User
    Story 10 exists. Kept: policy audit records (FR-076a), household records, security events
    (FR-125), event sync records (no content, 90-day retention). `device_policy_state` is
    deleted here, not kept until purge (corrected during T267, 2026-12-15): its key to `policies`
    has no cascade, so the policies cannot go while it stays, and its compiled document is the
    child's policy. After a `CHILD` request completes, the WAL is checkpointed (`TRUNCATE`) and
    the database runs with `secure_delete=ON`, so no freed page keeps the erased profile (SC-035).
  - **WebSocket for a `DELETION_PENDING` device** (decided 2026-12-15, analysis M2; no contract
    change, agent-sync §102): the device may open the WebSocket; it is served only `hello`,
    `heartbeat`, `deletion.instruction`, `deletion.confirm` and token refresh (REST, and
    `auth.refresh` over the socket, allowed in deletion-only mode, decided 2026-12-16); never
    `policy.updated` or `command.deliver`; any other message is refused with the protocol's
    existing error. A `deletion.confirm` whose client address cannot be resolved (R-91) is
    answered `error INTERNAL`: the protocol's error codes are a closed set (`INVALID_MESSAGE`,
    `UNKNOWN_TYPE`, `RATE_LIMITED`, `NOT_FOUND`, `INTERNAL`, websocket-protocol §6) with no
    address or unavailable code, so the nearest existing code is used and the contract is
    unchanged (confirmed 2026-12-17). Its REST heartbeat is served too (usage ignored). Both allowances are new
    (T267): today `require_device` and the socket authentication refuse such a device.
  - **Devices**: deletion-only mode as built (`devices/application/authenticate.py`); the
    gateway delivers no command to a `DELETION_PENDING` device. Revoked on confirmation (R-91)
    or by the new job **`revoke_deleted_child_devices`** (hourly, lease, `SYSTEM`, origin
    `job:revoke_deleted_child_devices`): a `DELETION_PENDING` device whose `CHILD` request is
    more than 30 days old becomes `REVOKED` (household `DEVICE_REVOKED` actor `SYSTEM` with
    origin, security event `DEVICE_REVOKED` reason `CHILD_DELETED`, open instructions
    `UNCONFIRMABLE`, `4403` after commit), one log entry with counts.
  - **Purge**: the new job **`purge_deleted_children`** (hourly) deletes a deleted child's row
    once its `CHILD` request is `COMPLETED` (or already gone with `retention_privacy`, R-95; added
    2026-12-16) and no device row of the child remains (revoked devices are purged by
    `purge_removed_devices` 90 days after revocation, R-68), so the erased row lives at most
    about 120 days.
  - **No child data in audit** (verified 2026-12-14): household records hold child fields only
    as `"[changed]"` and `CHILD_DELETED` ids only (`audit/domain/records.py`,
    `audit/application/recorder.py`); policy audit content has no profile field. A test scans
    every table after a deletion for the child's original display name, a unique time zone and
    age band (SC-035).
- **Rationale**: devices must stay addressable to receive their `CHILD` instruction (R-26); the
  erased placeholders remove the child's data without a risky table rebuild.
- **Rejected**: a `children` rebuild with nullable fields (cascade risk, R-88); deleting the row
  at once (devices cascade, no instruction delivery); cascading the child purge to devices
  (R-26 revised); keeping the real age band and time zone on the hidden row (personal data,
  FR-079a).

### R-93 The deletion journal (spec FR-129; US8.9; revises R-32)

- **Decision**:
  - **File**: `<OGK_DATA_DIR>/journal/deletions.jsonl` (VPS: `/var/lib/ogk/journal/`). The
    directory is created `0700` and the file `0600` by the service user (`ogk`; `umask 077`
    under systemd), never by root.
  - **Line** (canonical JSON, one per deletion): `{"seq", "scope", "deletion_request_id",
    "parent_id", "child_id", "range_start", "range_end", "end_local_date", "created_at"}`:
    identifiers, timestamps and one date; nothing else. After pruning the first line is
    `{"pruned_through": N}`.
  - **Write**: after the request's commit, under a process lock: `seq` = last + 1 (from the file,
    never from the database, so a restored database cannot reuse a number), `write` + `fsync`
    (and `fsync` of the directory when the file is created), then a short transaction stores
    `journal_seq` and raises `deletion_journal_state.applied_seq`. Only then `202`. If the append
    fails the request is still committed: the answer is a plain 500 and the start-up
    reconciliation journals it (a request without `journal_seq`).
  - **Start-up replay** (`main.py` lifespan, after the schema check, before jobs and the
    gateway start, before the app accepts connections):
    1. read and validate the journal (a malformed line refuses the start);
    2. **coverage**: `H` = `deletion_journal_state.applied_seq`, `P` =
       `pruned_through` (0 if none); `H < P` refuses the start: "the database is older than the
       deletion journal covers; restore a newer backup" (`StartupRefused` in the lifespan, like
       the existing schema-head refusal: the service stops and systemd shows the error);
    3. for every entry whose request is missing: re-create the request, tombstone and
       instructions (child's ACTIVE devices → `PENDING`); for `CHILD`, re-apply the erasure and
       `DELETION_PENDING`; for each deletion **actually re-applied** one household record
       (`ACTIVITY_DELETION_REQUESTED` or `CHILD_DELETED`, actor `SYSTEM`, origin
       `startup:replay`, identifiers and range only, no address; decided 2026-12-15, analysis
       M3), and **none** when the database already contains the deletion, so a normal restart
       adds no record; one `SYSTEM` log entry with counts;
    4. complete every `IN_PROGRESS` server deletion and the due day-end steps (bounded: the
       restored database is at most a week old);
    5. journal every request without `journal_seq` (reconciliation);
    6. set `H` to the last sequence, then mark the privacy state ready.
    The service never reports ready until the replay is done: during the lifespan it accepts
    no connection at all (nginx answers 502, as seen on 2026-12-14), and `/health/ready` answers
    503 unless both the schema check and this flag hold (the flag stays as a guard; decided
    2026-12-15, analysis H3).
  - **Coverage choice**: both mechanisms. Retention 30 days against 7 days of backups (a 23-day
    margin) means a normal restore never hits the refusal; the `H < P` refusal is the hard
    guarantee for an older copy kept elsewhere.
  - **Pruning**: `retention_privacy` (24 h, R-95) rewrites the file atomically (temporary file in
    the same directory, `fsync`, `rename`, `fsync` of the directory), keeping entries younger
    than 30 days and recording the highest dropped `seq` as `pruned_through`.
  - **CLI**: `ogk privacy journal-status` (read-only): entries, `pruned_through`, the database's
    `H`, entries a start would replay, the file mode and owner check; counts only.
  - **Tests**: a normal restore (backup before a deletion → start → deleted data absent, ready);
    a too-old restore (journal pruned past the backup's `H` → start refused, never ready); two
    starts in a row (idempotent); a crash between commit and append (reconciled); file and
    directory modes.
- **Rationale**: the plain file copy of the vps.md rollback is covered with no operator step.
- **Rejected**: the restore command and marker of R-32 v1 (bypassed by a file copy); the
  journal inside SQLite (rolled back with it); time-based coverage (`backup age > 30 d`; the file
  sequence is exact and needs no clock); writing the journal before the commit (a failed commit
  would leave a deletion the parent never got).

### R-94 Backup and rollback on the VPS (spec FR-129; docs/deployment/vps.md)

- **Decision** (edited in tasks, in vps.md):
  - **Backups** (step 10): the journal lives in `/var/lib/ogk/journal/` and is not part of the
    backup; it must never be deleted or replaced. A restore = stop `ogk`, install the backup over
    `/var/lib/ogk/ogk.sqlite3`, remove `-wal`/`-shm`, start: the replay runs by itself; readiness
    may take longer. Check with `ogk privacy journal-status` (counts only).
  - **Rollback** (Updating, item 7 and the "only like this" procedure): between releases that
    contain User Story 8 the procedure is unchanged and the replay covers it. **Back to a release
    without User Story 8** (the US8 deploy's own rollback): only while the journal is absent or
    empty (`sudo wc -l /var/lib/ogk/journal/deletions.jsonl`); otherwise roll forward, because an
    older release cannot replay deletions.
  - **Update** (item 6) adds: `ogk privacy journal-status` (0 to replay, `H` = last sequence),
    `stat` of the journal (`600 ogk`), the new jobs' lease rows.
- **Rejected**: copying the journal next to each backup (a restore would then roll it back too).

### R-95 Retention for usage and privacy records (spec FR-078; US8.1)

- **Decision**:
  - `retention_activity` (hourly, existing) gains **daily usage**: rows with
    `local_date < today_utc − 91 days` (every time zone's day ended more than 90 days ago, at most
    about 1.6 days late), deleted through `devices.public` (lower than `activity`). Same chunk
    size, token check and one log entry with the new count. This is T190.
  - New job **`retention_privacy`** (24 h, `privacy` module, the R-84 pattern) deletes
    **tombstones** with `range_end < now − 90 d` (never with their request, R-26), **deletion
    requests** (instructions cascade) 90 days after the request is `COMPLETED` and every
    instruction is closed (`max(closed_at)`), and prunes the journal (R-93). It is a job of its
    own because `retention_operational` belongs to `commands`, which is in the same layer as
    `privacy` and may not touch its tables (`.importlinter`, R-33). One log entry per run (every
    run, like `retention_activity`), 1 000 rows per transaction. Implemented 2026-12-16: a
    `CHILD` request can go (day ~120 at the latest) before its child's revoked device row
    (revocation + 90 days), so `purge_deleted_children` treats a request already gone as
    completed (it asks "no unfinished `CHILD` request"; asked only for a deleted child, which
    always had one).
  - The US7 guard (R-85) enumerates registered jobs: its pinned job list gains
    `privacy_deletions`, `revoke_deleted_child_devices`, `purge_deleted_children` and
    `retention_privacy` (approved
    change to an existing test); none of them deletes a policy audit record.
- **Rationale**: PRIVACY.md already promises the usage retention; the jobs and their pattern
  exist.
- **Rejected**: a separate usage job (one more lease for the same pattern); extending
  `retention_operational` (layer rule above); computing each
  child's own time zone (the deleted child's placeholder zone would be wrong; one day of margin is
  simpler).

### R-96 PRIVACY.md completeness test (spec FR-083, FR-132, SC-036)

- **Decision**: `tests/privacy/test_privacy_md_covers_schema.py` (the name tasks.md T185 uses)
  collects every `(table, column)`
  from the application's SQLAlchemy metadata (all modules imported through `bootstrap`; the
  existing `tests/integration/platform/test_schema_at_head.py` already proves that the migrated
  schema equals that metadata) and parses the PRIVACY.md data table (first cell
  `table.column, column, …`). It fails on a column missing from the notice and on a notice row
  naming a column that does not exist. **No exemptions**: technical tables (`job_leases`,
  `system_revisions`, `alembic_version` is not in the metadata) are listed with "no personal data"
  as their purpose. It also checks that the notice contains the three statements of FR-132.
- **Rejected**: an allow-list in the test (silent gaps); reading the live database (slower, and
  equal by the schema test).

### R-97 Simulator, smoke, deployment, memory and tests for User Story 8

- **Simulated agent** (`tests/agent_sim/`; local tombstones already exist in `state.py`):
  handles `deletion.instruction` (WebSocket) and `deletion_instructions` (REST heartbeat):
  deletes cached events and usage history in the range, keeps today's counter, adds the
  tombstone, stops enforcing and recording on `CHILD` (unknown scope = `CHILD`), confirms over the
  socket or REST.
- **Smoke** `scripts/vps_smoke_us8.py` (one HTTP connection plus WebSockets, synthetic data,
  counts only): child A with agent 1 online and agent 2 offline; events uploaded; a deletion
  request → agent 1 gets it over the socket and confirms, agent 2 gets it in its next REST
  heartbeat and confirms; the request shows `COMPLETED` and both `CONFIRMED`; the same
  `Idempotency-Key` returns the same request; re-uploading the old events gives `DUPLICATE`, new
  events in the range `DISCARDED DELETED_RANGE`; child B with agent 3: delete → `202`, the child
  is 404, agent 3's policy fetch is 403 `DEVICE_DELETION_PENDING`, it receives the `CHILD`
  instruction, confirms, is then 403 `DEVICE_REVOKED` / closed `4403` and wipes; child A's
  devices are revoked and removed at the end.
  **Not checkable on the VPS without waiting**: the 30-day revocation, the day-end clearing (next
  day: a read-only count of tombstones with `end_day_cleared_at`), the 90-day retentions; their
  jobs are checked by their lease rows moving, as for `expire_commands`.
- **Deployment**: rehearsal of 0009 on a copy of the backup (as 0008: both chains and the
  household record count unchanged, triggers 2, the three tables `[]` → `[0, 0, 0]`,
  `deletion_journal_state.applied_seq` 0, integrity ok, foreign keys 0, the second upgrade a no-op,
  duration); `ogk privacy journal-status` on the copy (no journal: 0 entries). Update, then:
  readiness, `ogk audit verify`, `journal-status`, the smokes US2 – US7 and US8, the journal's
  line count (2 per smoke run) and mode, `systemctl restart ogk` → ready again with nothing to
  replay. No nginx change (the routes are under `/api/v1/`).
- **Memory**: no new state in memory except the journal writer's last sequence; replay reads
  the journal line by line. Peak after US7 ~168 MiB; expected within a few MiB; recorded.
- **Tests** (RED first, `red(story="US8", task=…)`, no real sleeps, fake clock): migration
  (upgrade, no-op, downgrade, refusals, chain and integrity checks); API against the contract
  (202, 404 other household, 403 admin, 503 without address, 422 ranges, idempotency, 200 on
  read, 404 after child deletion for the child routes); integration (transaction contents, the
  job's chunks and token, the day-end step, ingestion and usage discards, delivery and
  confirmation over WebSocket and REST, `UNCONFIRMABLE`, `CHILD` confirmation revoke, 30-day
  job, purge, journal and replay, coverage refusal); privacy (SC-035 scan, the notice test);
  acceptance Q13 and Q19.

## 6j. User Story 10 Design Decisions (2026-12-17)

Input: spec US10.1 – US10.13, FR-063 – FR-067, FR-133 – FR-137, SC-037 – SC-039 and
"Clarifications — Session 2026-12-17 (US10)"; Contract Pack v1.8.0 (child view and parent API
only). P-2 (expiry), TA-08 (pending cap), G-6 (inactive device), R-26 (deletion), R-31
(idempotency) and R-33 (layers) are kept. `child_requests` sits in layer 7 with `activity`, above
`commands` and `privacy` (`.importlinter`), so it calls `commands.public`, `privacy.public`,
`classification.public`, `households.public`, `devices.public` and `audit.public` directly; the
lower modules reach it only through ports they own, bound in `bootstrap`.

### R-98 Migration 0010 (spec FR-064, FR-066, FR-135; data-model §3.8)

- **Decision**: `0010_child_requests`, one revision after `0009_privacy`:
  1. `child_requests` as data-model §3.8 (with `created_at`, which §3.8 lacked; without `version`,
     which had no stated purpose: decisions use the conditional transition, analysis L4): composite FK
     `(child_id, parent_id)` → `children` CASCADE, `device_id` → `devices` CASCADE,
     `decided_by_user_id` → `users` SET NULL; CHECKs for the type, the status, domain iff
     `BLOCKED_SITE`, `(status = 'PENDING') = (decided_at IS NULL)`, `decided_by_user_id` only for
     `APPROVED`/`REJECTED`, `decision_note` only when decided by a parent and 1 – 200 characters;
     UQ partial `(device_id, idempotency_key)` WHERE the key is not null; IX `(child_id, created_at)`,
     `(parent_id, status, created_at)`, partial `(device_id, type)` WHERE `status = 'PENDING'` (the
     pending cap) and partial `(created_at)` WHERE `status = 'PENDING'` (expiry).
  2. `remote_commands.child_request_id` **without rebuilding `remote_commands`**: raw
     `ALTER TABLE remote_commands ADD COLUMN child_request_id TEXT REFERENCES child_requests(id)
     ON DELETE SET NULL CONSTRAINT ck_remote_commands_child_request CHECK (child_request_id IS NULL
     OR (origin = 'CHILD_REQUEST' AND type = 'GRANT_EXTRA_TIME'))`. SQLite allows a `REFERENCES`
     column in `ADD COLUMN` when its default is NULL, and a CHECK (every existing row is NULL, so it
     holds); it forbids `UNIQUE` there, so uniqueness is a **partial unique index**
     `uq_remote_commands_child_request_id ON remote_commands(child_request_id) WHERE
     child_request_id IS NOT NULL`. Verified on SQLite 3.53 on 2026-12-17 (duplicate, wrong
     origin or type and unknown request refused; deleting the request sets NULL;
     `foreign_key_check` and `integrity_check` clean); the VPS rehearsal proves it on the
     server's SQLite. The existing `origin` CHECK already allows `CHILD_REQUEST` (0008).
     A deleted request leaves the command with origin `CHILD_REQUEST` and a NULL link, which is why
     the CHECK is one-directional.
  3. `household_audit_records` rebuilt so the action CHECK accepts `CHILD_REQUEST_APPROVED` and
     `CHILD_REQUEST_REJECTED` (R-100): rows copied in order with their stored hashes, constraint
     names kept, index and both append-only triggers re-created word for word (the 0008 and 0009
     pattern; `target_type` unchanged: the target is the `CHILD`).
  4. **Downgrade** (local throwaway databases only; the VPS rolls back by restoring the backup):
     refuses while any `child_requests` row, any non-null `child_request_id` or any record with
     the two new actions exists; otherwise drops the index, the column (`DROP COLUMN`, SQLite ≥
     3.35), the table, and restores the 0009 household table.
- **Rationale**: no rebuild of `remote_commands` (its own FKs, partial indexes and the
  supersession self-reference stay untouched); the raw SQL is justified as in 0008 (Constitution
  V: SQLite constraint syntax and triggers). **STOP before its first run; VPS rehearsal on a copy
  of the backup required** (R-104).
- **Rejected**: rebuilding `remote_commands` to add the column with a table-level UNIQUE (cascade
  and trigger risk for no gain); a plain (non-partial) unique index (equivalent in SQLite, but the
  partial form states the intent); a separate grant link table (two writes for one fact);
  creating the table in 0008 (rejected in R-75: an empty table for a later story).

### R-99 Submitting a request (spec US10.1 – US10.3, FR-063, FR-133, FR-134)

- **Decision**: `POST /child-view/requests` with the child-view principal (`child_id`,
  `device_id`, `parent_id` from the token; `require_child_view`). In order:
  1. body schema: `type` and, iff `BLOCKED_SITE`, `domain`; any other field 422 (contract
     `additionalProperties: false`);
  2. `domain` → `classification.public.registrable_domain(host)` (new public wrapper around
     `RegistrableDomain.of_host` with the offline suffix list, US4): `INVALID_HOSTNAME` (malformed,
     IP literal, bare public suffix) → 422 `domain`; a host under an unknown suffix is kept as sent,
     as the lookup does;
  3. `Idempotency-Key` replay (R-31: UQ `(device_id, idempotency_key)`, hash of the normalised
     body): same body → `200` with the current request, other body → 422 `IDEMPOTENCY_KEY_REUSED`;
     a replay is answered even when the cap is reached;
  4. one `BEGIN IMMEDIATE` transaction: count the device's live `PENDING` requests of the type
     (live: `created_at > now − 30 d`); 3 or more → 409 `TOO_MANY_PENDING_REQUESTS`, nothing written;
     else insert (`status PENDING`, `created_at` now) → `201`.
  The token's device is ACTIVE by construction (a child-view token of a revoked, removed or
  `DELETION_PENDING` device is 401, US2), so a deleted child can never submit.
- **Not audited** (decision b): a submission writes no household audit record. Constitution XII
  requires an audit record for policy modifications and, for any audited change a request
  causes, that request's address; a submission changes no policy or household configuration,
  and the request row itself is the record (child, device, type, time, kept 90 days after
  resolution). Auditing it would store the child's address with no use, and refusing a child
  without an address would need a 503 the contract does not declare (v1.8.0 is frozen). `SYSTEM`
  is never used for it.
- **Rejected**: a household record with actor `DEVICE` and the child's address (needs a contract
  503, keeps the child's address for the account's life); a time-based rate limit (G2: the cap and
  the key bound abuse); storing the host as typed (v1.8.0: registrable domain only).

### R-100 Deciding: approve and reject (spec US10.4 – US10.8, FR-065, FR-066, FR-135)

- **Decision**: parent session, CSRF, client IP first (503 `CLIENT_ADDRESS_UNAVAILABLE`, nothing
  changes); the request is loaded by `parent_id` and its child must not be deleted
  (`households.public`; otherwise 404, as another household's); note validated with the policy
  rule-reason rules (`reason_issue`, newly exported by `policies.public`: 1 – 200 characters after
  NFC, BMP only) → 422. Then **one transaction**:
  1. conditional transition `UPDATE child_requests SET status = :decision, decided_at = now,
     decided_by_user_id, decision_note WHERE id = :id AND status = 'PENDING' AND created_at > now
     − 30 d`. No row: re-read → `APPROVED`/`REJECTED` → 409 `REQUEST_ALREADY_RESOLVED`; `EXPIRED`,
     or `PENDING` but past 30 days → 409 `REQUEST_EXPIRED` (the approval never expires it: that is
     the job's `SYSTEM` change). The expiry job uses the complement (`created_at <= now − 30 d`), so
     exactly one wins (P-2). **One rule everywhere** (analysis H2, 2026-12-17): a request is live
     while `created_at > now − 30 d` (approve, reject, the cap count, the derived status); at
     exactly 30 days it is expired. Tests at `30 d − 1 s`, `30 d` and `30 d + 1 s`.
  2. `ADDITIONAL_TIME` approval: `commands.public.ChildRequestGrants.issue_in(uow, scope, audit,
     device_id, child_request_id)` — the US6 issue path factored into an in-transaction step:
     device ACTIVE and next `seq` (no row: revoked, removed or `DELETION_PENDING` → `Conflict`),
     expiry at the child's next local midnight, origin `CHILD_REQUEST`, `child_request_id`, the
     `COMMAND_ISSUED` record, `notifier.deliver` on commit. A `Conflict` is mapped to 409
     `TARGET_DEVICE_INACTIVE` and **rolls the whole transaction back**, so the request stays
     `PENDING` (G-6). Approvals are not rate-limited: the contract declares no 429 on approve, and
     the pending cap bounds them (3 per device).
  3. `BLOCKED_SITE` approval: the decision only; no policy call (FR-066).
  4. household record `CHILD_REQUEST_APPROVED` or `CHILD_REQUEST_REJECTED`, actor `PARENT` with the
     client IP, target `CHILD`, `new_value {request_id, type, command_id}` (`command_id` null
     unless a grant). The note and the domain are **not** copied: the audit record lives for the
     account's life, the request only 90 days after resolution.
  The response is the `ChildRequest` with `grant_command {command_id, status}` read in the same
  unit of work.
- **Rejected**: calling `IssueCommand.execute` after the approval commits (two transactions: an
  approved request without its grant on a crash); a second "pending grant" state; counting
  approvals in the US6 per-device limit (a 429 the contract does not declare); one audit record
  only (`COMMAND_ISSUED` must exist for every command, US6 invariant).

### R-101 Expiry, retention and deletion (spec US10.12, US10.13, FR-064a, FR-136, FR-137)

- **Decision**:
  - **Reads derive expiry** like commands (`Command.effective`): a `PENDING` request with
    `created_at <= now − 30 d` is shown `EXPIRED`, with `decided_at` = `created_at + 30 d`, before the job has run.
  - **Job `expire_child_requests`** (`child_requests`, hourly, `JobRunner` lease, `CancelToken`
    between chunks of 1 000): `UPDATE … SET status = 'EXPIRED', decided_at = created_at + 30 d
    WHERE status = 'PENDING' AND created_at <= now − 30 d`; one structured log entry, actor
    `SYSTEM`, origin `job:expire_child_requests`, run time and count; **no audit record** (as
    `expire_commands`: a status change of the request, not a policy or household change).
  - **Retention** in the existing `retention_operational` (`commands`, layer 6): `commands` owns
    a new port `OperationalRetentionStep` (`delete_before(uow, cutoff, limit) -> int`, a name for
    the log), bound in `bootstrap` to the `child_requests` adapter; the job deletes terminal
    requests with `decided_at < now − 90 d` in chunks after the commands, and its log gains
    `deleted_child_requests`. A deleted request sets its grant's `child_request_id` to NULL.
  - **Child deletion** (US8): `privacy` owns a new eraser port `ChildRequestsEraser`
    (`delete_some(uow, child_id, limit)`), bound to the `child_requests` adapter; the
    `privacy_deletions` job deletes the child's requests in chunks with its other data (R-92). In
    the meantime every request route answers 404 (deleted child). An **activity-data deletion
    never calls it** (R-26).
  - **Device purge**: `child_requests` binds a `DeviceReferenceChecker` (`tables =
    ('child_requests',)`), as data-model §3.3 planned: a device is purged only once its requests are
    gone through their own retention (the purge-safety test requires every device-referencing table
    to be covered).
- **Rejected**: expiring on read (a request-triggered write recorded as `SYSTEM`, XII); a separate
  `retention_child_requests` job (one more job for the same 24 h sweep; the author asked for
  `retention_operational`); deleting a deleted child's requests in the deletion's first
  transaction (unbounded; the job's chunks already exist); a `DeviceDataEraser` (it would shorten
  the parent's 90-day history at device purge).

### R-102 Reading requests (spec US10.9 – US10.11, FR-065, FR-067)

- **Decision**: parent `GET /children/{child_id}/requests` (`status` filter, `limit` 1 – 100,
  default 50, opaque `cursor` from `platform/web/pagination.py`), `GET /child-requests/{id}`;
  child `GET /child-view/requests` (`limit`, `cursor`; all of the token's child's requests, from
  every device). Order: newest first, `(created_at DESC, id DESC)`, on IX `(child_id,
  created_at)`. The status filter uses the derived status (`PENDING` excludes overdue ones,
  `EXPIRED` includes them). Each item: the contract's `ChildRequest`, with `grant_command`
  `{command_id, status}` (the effective command status) or null. Another household's child or
  request: 404; an administrator session: 403; a deleted child: 404; the child view of another
  child cannot address a request at all (no id route for it).
- **Rejected**: offset pagination (unstable under inserts); separate pending and history routes
  (not in the contract; the filter does it).

### R-103 PRIVACY.md rows for child requests (spec FR-083, FR-132)

Added in implementation (the privacy-notice test fails at migration head until they exist):

| Columns | Purpose | Retention | Viewers |
|---|---|---|---|
| `child_requests.id, parent_id, child_id, device_id, type, status, created_at` | The child's request for more time or about a blocked website, from which computer, and where it stands | Pending: expires after 30 days; deleted 90 days after resolution or expiry, or at once with the child | Parent of that household; the child sees their own |
| `child_requests.domain` | The registrable domain of the website the child reports (never a full address, path or free text) | As the request | Parent and the child |
| `child_requests.decided_by_user_id, decided_at, decision_note` | Who decided and when (for an expired request, the expiry time), and the parent's optional note, which the child sees | As the request | Parent and the child (the note) |
| `child_requests.idempotency_key, request_hash` | Technical: a retried submission is not recorded twice; no personal data | As the request | System |
| `remote_commands.child_request_id` | The approved request a grant came from | As the command (90 days after a terminal status) | Parent |

The household audit rows gain the two decision actions (identifiers, type and the grant's id only;
no note, no domain).

### R-104 Simulator, smoke, deployment, rollback and tests for User Story 10

- **Simulated agent** (`tests/agent_sim/`): `child_view_token()` exists; add `submit_request(type,
  domain=None, key=None)` and `my_requests()` for the Tray UI calls; the grant arrives as an
  ordinary `command.deliver` (no new message).
- **Smoke** `scripts/vps_smoke_us10.py` (one HTTP connection plus one WebSocket, synthetic data,
  counts only): two agents for one child; agent 1 submits `ADDITIONAL_TIME`, the parent approves
  → the grant is delivered over agent 1's socket, executed, and the request shows `APPROVED` with
  the grant's status; a replay with the same key → 200; a `BLOCKED_SITE` report with `m.` host →
  stored as the registrable domain, rejected with a note, which the child view shows; a second
  approval → 409 `REQUEST_ALREADY_RESOLVED`; agent 2 submits, the parent revokes agent 2, approval →
  409 `TARGET_DEVICE_INACTIVE` and the request stays `PENDING`, then is rejected; a fourth pending
  request of a type → 409 `TOO_MANY_PENDING_REQUESTS`; devices revoked and removed at the end.
  **Not checkable without waiting**: the 30-day expiry and 90-day retention (lease rows moving,
  read-only counts the next day).
- **Deployment**: rehearsal of 0010 on a copy of the backup (as 0009: both chains and the
  household record count unchanged, triggers 2, `child_requests` absent → 0 rows,
  `remote_commands` gains `child_request_id` (all NULL) and the unique index, integrity ok,
  foreign keys 0, the second upgrade a no-op, duration). Update, then readiness, `ogk audit
  verify`, `ogk privacy journal-status` (unchanged), the `expire_child_requests` lease row, the
  smokes US2 – US8 and US10. No nginx change.
- **Rollback to the US8 release (`eccc8834e789`)** (decision i): **allowed at any time, by
  restoring the pre-update backup** and pointing `current` back, unlike the US7 rule. The US8
  release replays the deletion journal at every start, so a deletion made under US10 is
  re-applied to the restored database; US10 adds no journal entry kind and never changes the
  journal format (a format change would make the US8 replay refuse the start). Only pointing
  `current` back without restoring is not possible: the database is then at 0010, which the US8
  release does not know (not ready). Lost on rollback: requests, decisions and grants written
  since the backup (as for any restore). Recorded for vps.md in tasks.
- **Memory**: no in-memory state; peak after US8 ~168 MiB (the VPS measured 140.6 MiB after a
  restart); expected unchanged within a few MiB; recorded after the smoke.
- **Tests** (RED first, `red(story="US10", task=…)`, fake clock, no real sleeps): migration
  (upgrade, no-op, downgrade, refusals, chains, the unique index and CHECK); API against the
  contract (201, 200 replay, 409 cap, 422 domain and fields and note, 404 other household and
  deleted child, 403 admin, 401 child view on parent routes, 503 without address, 409 resolved,
  expired and inactive device); integration (one transaction with the grant, concurrent approvals
  → one grant, approve vs expiry, derived expiry, the job, retention through the port, child
  deletion via the eraser, activity deletion keeps requests, device purge waits); acceptance
  Q15; the SYSTEM-guard and R-85 job list gain `expire_child_requests`.

## 7. Dependencies (all declared in `pyproject.toml`, locked with `uv.lock`)

| Package | Purpose |
|---|---|
| fastapi | HTTP and WS framework |
| uvicorn[standard] | ASGI server (websockets, httptools) |
| pydantic ≥ 2, pydantic-settings | Schemas and configuration validation |
| sqlalchemy ≥ 2 | ORM and Core |
| alembic | Migrations |
| argon2-cffi | Argon2id password hashing |
| cryptography | AES-GCM, Ed25519, HMAC helpers |
| tldextract | Registrable-domain validation (offline bundled PSL) |
| tzdata | IANA time-zone database for `zoneinfo` |
| **dev:** pytest, pytest-cov, hypothesis, httpx, ruff, mypy, import-linter, pip-audit | Testing, quality, architecture checks, vulnerability audit |

No Redis, Celery, Kafka, RabbitMQ, or Kubernetes (Constitution II and the user constraint).

---

## 8. Technical Assumptions

| ID | Assumption |
|---|---|
| TA-01 | Scale: ≤ 100 households, ≤ 300 devices, ≤ 50 k events per device per 90 days |
| TA-02 | The agent stores `event_id`, the executed command ids, the policy cache, and the pinned keys in protected local storage that is unreadable by the child's user account |
| TA-03 | The agent's clock may drift. The server returns `server_time` in every heartbeat and WS hello, and the agent corrects expiry checks with it |
| TA-04 | Refresh-token lifetime is 90 days from issue, renewed on every refresh, with no absolute cap. Devices offline for longer must be removed by the parent and enrolled again |
| TA-05 | Temporary-password lifetime is 72 hours |
| TA-06 | Batch limits: 500 events and 512 KiB. Request body limit: 1 MiB. WS frame limit: 64 KiB |
| TA-07 | Policy limits: 500 application rules, 1 000 domain rules, quotas 0–1 440 min |
| TA-08 | Pending child requests: at most 3 pending per device per type, to stop request spam |
| TA-09 | Child age is stored as an age band (`UNDER_6`, `AGE_6_11`, `AGE_12_14`, `AGE_15_17`). Every band starts from the 6–11 default profile (Age-inappropriate blocked, SafeSearch on), which the parent can relax |
| TA-10 | Report date ranges are limited to 92 days per request |
| TA-11 | One active WebSocket per device. A newer connection replaces the older one |

---

## 9. Accepted Decisions (plan review, 2026-11-29)

All proposed defaults were **accepted** and recorded in spec.md (Clarifications → plan review
decisions).

| ID | Decision | Where reflected |
|---|---|---|
| G-1 | Admin disable, enable, and purge of parent accounts (deferred with User Story 12, out of v1) | spec FR-087, FR-088, US12.5–7, SC-014; R-29; openapi `/admin/parents/*` |
| G-2 | Admin audit records retained 365 days | spec FR-078; data-model §3.9, §5 |
| G-3 | Terminal commands, resolved requests, and deletion-request metadata retained 90 days after reaching a terminal state; tombstones independent and kept until `range_end + 90 d` | spec FR-078, FR-082; R-26; data-model §3.6, §3.10, §5 |
| G-4 | ~~Parent source IP redacted in the child-view policy history~~ superseded 2026-12-13: the child view shows the address as the parent sees it (Contract Pack v1.6.0, spec FR-123, R-82) | spec FR-123; openapi `PolicyAuditRecord.source_ip` |
| G-5 | Heartbeat-reported per-device usage is the authoritative screen-time source, with backfill, dedup, retention, and deletion rules | spec FR-068, FR-082, US8.6; R-25, R-26 |
| G-6 | Approval for an inactive device returns 409 `TARGET_DEVICE_INACTIVE`, and the request stays pending | spec FR-066, US10.8; openapi approve 409 |
| G-7 | No new migration for US11: the covering index `ix_activity_events_report(child_id, type, ts, subject_index, duration_sec)` from migration 0007 covers all report aggregations; worst measured p95 = 53.5 ms on 500 000 events (macOS dev machine), well under the 500 ms planning threshold | spec SC-040; R-110 |

No item conflicts with the constitution or with confirmed clarifications. **No open decisions
remain.**

---

## User Story 11 Research (2026-12-20)

Input: spec US11.1 – US11.8, FR-068 – FR-072, FR-138 – FR-142, SC-040 – SC-042.

### R-105 TimeZone.day_bounds helper (spec FR-139; US11.8)

- **Decision**: Add `day_bounds(date: dt.date) -> tuple[UtcInstant, UtcInstant]` to the existing
  `TimeZone` dataclass in `src/ogk/shared/domain/value_objects.py`.  Returns `(start, end)` where
  `start` is the UTC instant of local midnight at the start of `date` and `end` is local midnight
  at the start of `date + 1 day` (i.e., `[start, end)` is the DST-correct local calendar day).
  Uses `datetime.combine(date, time(0,0), tzinfo=zone)` for DST-correctness.
- **Rationale**: Reuses the validated `ZoneInfo` already held by `TimeZone`; the existing
  `next_local_midnight` already shows the pattern; placing it in the shared kernel keeps it
  accessible to the reporting module without circular imports.
- **Alternatives**: A standalone function in a new `reporting/domain/timezone.py`; rejected
  because `TimeZone` already owns the zone and already has `local_date()` and
  `next_local_midnight()`.
- **Trade-offs**: The dataclass gets a third method; still < 10 lines; no new dependency.

### R-106 ReportQueryService — SQL aggregation on blind index (spec FR-071, FR-140, FR-068)

- **Decision**: A new `ReportQueryService` class in `reporting/application/` holds the four report
  methods.  Each method issues raw SQL through an `activity.public` port that returns aggregated
  `(subject_index, metric)` tuples — the query runs entirely within the covering index (no table
  heap access for the aggregation itself).  After aggregation, `FieldCipher.decrypt_str` decrypts
  only the returned top-N `subject_enc` values via a second query on the primary key.
  For screen-time, an analogous `devices.public` port returns weekly usage rows from
  `device_daily_usage`.
- **Rationale**: Aggregation in SQL on the blind index satisfies FR-141 (no subjects/domains
  logged or in memory during aggregation) and SC-040 (p95 latency).  Decrypting only the top-N
  keeps compute minimal.  Using `activity.public` preserves the import-linter boundary.
- **Alternatives**: An in-memory aggregation over all events — O(n) decryptions, violates FR-141
  and SC-040 for large data sets.
- **Query plans from benchmark** (500 000 total events, 100 000 target child):
  - `top_apps/top_domains/blocked_counts (whole child)`: `SEARCH activity_events USING COVERING
    INDEX ix_activity_events_report (child_id=? AND type=? AND ts>? AND ts<?)` — no heap access.
  - `top_apps/top_domains/blocked_counts (device-filtered)`: `SEARCH activity_events USING INDEX
    ix_activity_events_device_id_ts (device_id=? AND ts>? AND ts<?)` — heap access for
    `child_id`, `subject_index`, `duration_sec`; still p95 ≤ 54 ms.
  - `screen_time (child/device)`: `SEARCH device_daily_usage USING INDEX
    ix_device_daily_usage_child_id_local_date` — trivial (≤ 180 rows for 90 days × 2 devices).
- **Trade-offs**: Two round-trips per report (aggregate + decrypt); acceptable given the sub-100 ms
  measurements.

### R-107 Day status evaluation (spec FR-138, FR-070; US11.5, US11.6)

- **Decision**: For each local calendar day in [from_date, to_date]:
  1. Compute `[day_start_utc, day_end_utc)` via `TimeZone.day_bounds(date)`.
  2. Classify RETENTION if `day_start_utc < now_utc − 90 days`.
  3. Classify DELETED if any `TombstoneRow` for the child overlaps `[day_start_utc, day_end_utc)`.
     A partial overlap marks the whole day unavailable.
  4. RETENTION wins when both apply.
  5. Otherwise DATA if the day's aggregate contains any events, EMPTY otherwise.
  Classification is performed in the application layer using tombstone rows fetched once per request
  through `privacy.public`.
- **Rationale**: Matches spec FR-138 (RETENTION wins), FR-070 (every day appears once).  Fetching
  tombstones once per request (at most ~90 days of data × small tombstone count) is O(1) in
  practice and avoids per-day DB round-trips.
- **Alternatives**: Classification in SQL — requires joining on tombstones inline; more complex,
  no measurable performance benefit for this data size.

### R-108 Module reads-only isolation (spec FR-141; Constitution I, II)

- **Decision**: The `reporting` module imports ONLY from:
  - `reporting/application/ports.py` (its own ports, bound in bootstrap)
  - `shared.domain.*`  
  The ports it declares are fulfilled by adapters in `activity.public`, `devices.public`,
  `households.public`, `privacy.public`, `policies.public`.  No `infrastructure/models` import
  from other modules.  `.importlinter` configuration is **unchanged** (the existing `reporting`
  layer already sits at the correct depth; R-33).
- **Rationale**: Constitution I/II (clean arch); the reporting module is read-only by design
  (FR-141: writes nothing, issues no events, records no audit).
- **Trade-offs**: Each of the five source modules needs a small `public.py` addition; this is
  three-to-five additional functions total, all trivial SQL wrappers.

### R-109 Access control (spec FR-142, FR-072; US11.2, US11.4)

- **Decision**: All eight report routes share one authorization table:
  - Parent session + household ownership → 200.
  - Administrator session → 403 `ROLE_NOT_PERMITTED`.
  - Child-view token + self_child ownership → 200 (same response object as parent).
  - Child-view token + wrong child → 404 `CHILD_NOT_FOUND`.
  - Parent session + wrong household → 404 `CHILD_NOT_FOUND`.
  - device_id query param not belonging to the child → 404 `DEVICE_NOT_FOUND`.
  - Invalid range (end < start, range > 92 days) → 422 `VALIDATION_FAILED`.
  One code path: the route resolves `child_id` from the URL for parent routes and from the token
  for child-view routes, then delegates to `ReportQueryService`.  `/child-view/screen-time` is in
  the `devices` module (closes US9 gap; FR-072): it reads today's quota from `policies.public`
  and today's device_daily_usage from `devices` infrastructure directly (same module).
- **Rationale**: FR-072 (one code path); FR-142 (access rules); spec US11.2 (child sees same as
  parent).

### R-110 Benchmark and migration decision (spec SC-040; bench_reports.py)

- **Decision**: No new migration needed.  Planning benchmark (macOS dev machine, nice +19):

  | Query | min ms | p95 ms | max ms |
  |---|---|---|---|
  | screen-time (whole child, 90 days) | 0.2 | 0.2 | 0.2 |
  | screen-time (device-filtered) | 0.1 | 0.1 | 0.1 |
  | top-apps (whole child) | 11.0 | **12.2** | 12.4 |
  | top-apps (device-filtered) | 44.7 | **53.5** | 55.2 |
  | top-domains (whole child) | 8.6 | **9.8** | 11.2 |
  | top-domains (device-filtered) | 43.7 | **50.2** | 67.9 |
  | blocked-counts (whole child) | 9.5 | **10.2** | 11.1 |
  | blocked-counts (device-filtered) | 45.5 | **51.6** | 52.1 |

  Seed: 500 000 total events; 100 000 for the target child (2 devices, 90 days, real
  AES-256-GCM subject_enc + HMAC-SHA256 subject_index); 400 000 background events (random bytes).
  Scratch DB built via `alembic upgrade head` with `OGK_DATABASE_PATH` pointing at a temp file;
  `PRAGMA foreign_keys=OFF` during seed only; deleted on exit.  25 timed trials per query.

  EXPLAIN QUERY PLAN highlights:
  - Whole-child (top-apps/top-domains/blocked-counts): `USING COVERING INDEX
    ix_activity_events_report (child_id=? AND type=? AND ts>? AND ts<?)` — no heap access.
  - Device-filtered: `USING INDEX ix_activity_events_device_id_ts (device_id=? AND ts>? AND
    ts<?)` — non-covering (heap for child_id, subject_index, duration_sec).
  - device_daily_usage: `USING INDEX ix_device_daily_usage_child_id_local_date` — trivial.

  Worst planning p95 = 53.5 ms < 500 ms threshold → no migration.
  A prior Windows dev run measured 190–240 ms p95 for the same device-filtered queries.
  The VPS (1 vCPU / 512 MiB) is slower again; `bench_reports.py` re-runs the check on the VPS
  before each update and blocks if any p95 > 1 s — that is the **real gate**, not these numbers.

  **Note on the final bench_reports.py implementation** (delivered in its own task): the queries
  timed must be the real report queries, using `day_bounds` for per-local-day bucketing and
  excluding unavailable days via disjoint `ts` range parameters, for both whole-child and
  device-filtered variants.  The planning queries above omit day-status filtering and use a
  simplified UTC-offset bucketing; the VPS gate still applies to the production query form.

- **Alternatives**: A composite index on `(child_id, device_id, type, ts, subject_index,
  duration_sec)` would make device-filtered queries covering; not needed at current timings, but
  available as an emergency migration if the VPS gate is ever missed.

### R-111 Tests — perf, equality, writes/logs (spec SC-040 – SC-042; US11.1, US11.2, US11.3)

- **Decision**: Three test modules in `tests/`:
  1. `tests/perf/test_reports.py` (marked `@pytest.mark.perf, @pytest.mark.req("SC-040")`):
     end-to-end HTTP route, 25 trials, asserts p95 < 1 s.  Run after implementation.
  2. `tests/integration/reporting/test_report_equality.py` (marked `req("SC-041")`):
     seeds known events, calls parent and child-view routes, asserts byte-for-byte JSON equality.
  3. `tests/integration/reporting/test_report_reads_only.py` (marked `req("SC-042")`):
     seeds events, calls all four routes, asserts zero new rows in `household_audit_records` and
     zero new rows in `security_events`; asserts no DEBUG log line contains any app/domain name
     (sentinel pattern).
  4. `tests/integration/reporting/test_report_tz_change.py`: seeds events for a child whose
     time-zone is changed mid-range; verifies that `day_bounds` uses the zone stored on the child
     at query time (FR-139's "time-zone change" edge case, flagged T214).
- **Alternatives**: A single combined test — rejected; three separate concerns, cleaner isolation.

### R-112 Deployment: scripts, runbook, rollback (spec; vps.md)

- **Decision**:
  - `scripts/bench_reports.py`: runs before the update; any report p95 > 1 s stops the update.
  - `scripts/vps_smoke_us11.py`: follows `scripts/smoke_devices.py` patterns; at most 3 sign-ins
    and 1 enrollment; seeds 7 days of events via the API; calls all four parent and all four
    child-view report routes; prints p95 per report; follows the pacing section of `vps.md`.
  - **Update runbook** (plain; no migration step): backup → install → restart → readiness →
    bench_reports.py (p95 all < 1 s) → ogk audit verify → vps_smoke_us11.py.
  - **Rollback**: switch `current` back to `ee207c7c6f3a` (US10 release) and restart.  No
    database restore required (US11 adds no migration; the schema is binary-compatible).
- **Rationale**: Matches the spec runbook section; the no-migration rollback is simpler than US8/10.
