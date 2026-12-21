# Implementation Plan: OpenGuard Kids Backend Management System

**Branch**: `001-backend-management-system` (spec directory; User Story 3 planned on `feat/us3-policies`) | **Date**: 2026-11-29, User Story 3 update 2026-12-07 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/001-backend-management-system/spec.md`

**Companion artifacts**:

- [research.md](./research.md): decisions and ADRs R-01 … R-48 (User Story 3: §6d, R-39 – R-48).
- [data-model.md](./data-model.md): ER diagram, tables, and state machines.
- [contracts/openapi.yaml](./contracts/openapi.yaml)
- [contracts/websocket-protocol.md](./contracts/websocket-protocol.md)
- [contracts/agent-sync-protocol.md](./contracts/agent-sync-protocol.md)
- [quickstart.md](./quickstart.md)

## Summary

The OpenGuard Kids backend is the central, privacy-preserving management platform that connects
administrator-provisioned parents, their children (through a restricted, device-based child view),
and enrolled Windows agents.

**Approach**: a **modular monolith** with **Clean Architecture**, organized package-by-feature into
**12 modules** (research R-04). It runs on FastAPI with synchronous SQLAlchemy 2.x over SQLite in
WAL mode (R-01, R-03), as a **single Uvicorn process**. That process holds an in-memory WebSocket
registry and in-process maintenance jobs (R-02, R-07), so no broker, cache, or queue is needed.

The decisions that carry the hardest requirements:

- **Policies** are immutable, signed (Ed25519) canonical-JSON documents. Each device gets an
  anti-rollback `effective_revision` (R-16 – R-18). Changes are pushed over WebSocket, designed to
  meet the **60 s propagation acceptance target** (R-20).
- **Commands** are persisted with a per-device sequence, supersession, and type-specific expiry,
  designed to meet the **5 s execution acceptance target** on connected devices (R-22).
- Both targets are validated by SC-003 and SC-004; the budgets in research.md are design estimates,
  not measured results.
- **Activity events** contain only the seven permitted fields. Their idempotency metadata is stored
  separately, a batch can be partially accepted, and deletion tombstones guarantee that deleted
  data can never be restored (R-23 – R-26).

## Technical Context

**Language/Version**: Python 3.11+ (CI matrix: 3.11 and 3.12)

**Primary Dependencies**:

- FastAPI, Uvicorn[standard], Pydantic v2 and pydantic-settings
- SQLAlchemy 2.x and Alembic
- argon2-cffi and cryptography (AES-GCM, Ed25519)
- tldextract (offline public-suffix list) and tzdata
- Dev: pytest, pytest-cov, hypothesis, httpx, ruff, mypy, import-linter, pip-audit

**Storage**: a single SQLite file on a persistent volume. Pragmas: WAL, `foreign_keys=ON`,
`synchronous=FULL`, `busy_timeout=5000`. Every write runs under `BEGIN IMMEDIATE`.

**Testing**: pytest, with unit, use-case, repository, API, WebSocket, concurrency, privacy,
simulated-agent, and performance suites. Each test module gets its own isolated file-based SQLite
database.

**Target Platform**: Linux container (Docker, `python:3.12-slim`, non-root). Development also runs
on Windows and macOS through uv.

**Project Type**: Web service (REST + WebSocket API). There is no frontend in this repository.

**Performance Goals** (acceptance targets, still to be validated):

- Policy effective on connected devices in ≤ 60 s (design estimate ≈ 8 s).
- Commands executed in ≤ 5 s (design estimate ≈ 2–3 s).
- Heartbeats every 60 s from ≤ 300 devices (≈ 5 req/s).
- Report queries take ≤ 500 ms for 90 days of data per child.

**Constraints**:

- Single writer (SQLite) and a single process (WebSocket registry).
- TLS ≥ 1.2.
- No third-party data egress.
- No blocking of the event loop.
- Bounded batches (500 events or 512 KiB), page sizes (≤ 100), and report ranges (≤ 92 days).

**Scale/Scope**: academic deployment of ≤ 100 households, ≤ 300 devices, and ≤ 50 k events per
device per 90 days. The 90 functional requirements (FR-001 – FR-088, plus FR-053a and FR-076a) and
16 non-functional requirements are delivered by **one backend developer**. The
estimate is 668 h of mandatory effort at 35 h/week (662 h approved, plus the 6 h staging
safeguard task T257 added on 2026-11-29). The project owner approved **option A**
(research P-4): keep the full scope, deliver an interim academic increment at week 7 (M1a plus
about 55 % of US2), and complete the full backend at about week 19. Details are in [tasks.md](./tasks.md)
under "Workload, Capacity, and Milestones".

All earlier unknowns, such as async versus sync database access, HMAC versus signatures, the
WebSocket deployment model, and the screen-time data source, are resolved in research.md. **No
NEEDS CLARIFICATION remains.**

## Constitution Check

*GATE: must pass before Phase 0 research and again after Phase 1 design.*

### Pre-design gate (evaluated against constitution v1.0.0; User Story 3 re-checked against v1.1.0)

| # | Principle | Gate | Status |
|---|---|---|---|
| I | Clean Architecture | 4 layers per module; inward dependencies; DI in the composition root; ORM models never returned | **PASS**: enforced by import-linter (R-05) |
| II | Modular Monolith | Explicit module boundaries; `public.py` only; no brokers or microservices | **PASS**: 14 capabilities → 12 modules, justified in R-04 |
| III | Code quality | Ruff, mypy strict, typed public APIs, no secrets | **PASS**: CI gates |
| IV | API-first | `/api/v1`, Pydantic schemas, uniform error body, pagination, OpenAPI, WebSocket contract | **PASS**: contracts/ |
| V | Database integrity | Alembic only, FKs on, constraints, short transactions, no network I/O inside transactions | **PASS**: R-03, data-model §4 |
| VI | AuthN/AuthZ (NON-NEGOTIABLE) | Argon2id, ≥ 10-character passwords, 5 failures → 15 min lock, IP rate limit, secure cookie, 12 h sessions, CSRF, 15 min device tokens, revocation, three roles, ownership checked at the data-access layer | **PASS**: R-08 – R-11, R-28 |
| VII | Privacy (NON-NEGOTIABLE) | 7-field events, prohibited-field rejection, 90-day retention, agent-side deletion, child transparency, PRIVACY.md | **PASS**: R-23 – R-26; the extra dataset `device_daily_usage` is justified in R-25 and documented |
| VIII | Policy integrity | Versioned, monotonic, signed, deterministic, conflict-safe, atomic with audit, exemptions win | **PASS**: R-16 – R-19 |
| IX | Device communication & enrollment | TLS ≥ 1.2, 8-character single-use code with 10 min lifetime, brute-force protection, consent recorded, 60 s heartbeat, pinning documented | **PASS**: agent-sync-protocol |
| X | Idempotency | Event-level idempotency, partial-batch rules, validation, out-of-order tolerance | **PASS**: R-23, R-24 |
| XI | Command reliability | WebSocket delivery, required fields, lifecycle, no duplicate execution, expiry, restart-safe, 5 s target | **PASS**: R-22 |
| XII | Audit & observability | Five-field audit, tamper protection, child history, JSON logs with redaction, separated stores, health checks; from 1.1.0, system changes record their origin and `SYSTEM` is never request-triggered | **PASS**: R-14, R-15. US3 (2026-12-07): first **FAILED** on 1.0.0 (the US3.2 backfill has no request IP), resolved by the approved amendment 1.1.0 (R-39) |
| XIII | Test-first | pytest suites listed; critical tests written before implementation; isolated databases; no real children | **PASS**: §Testing |
| XIV | Performance & reliability | Targets budgeted and tested; bounded sizes; idempotent background jobs; commit before acknowledgement | **PASS**: the heartbeat-only path is noted in R-20 |
| XV | Configuration & dependencies | Validated settings, `.env.example`, `pyproject.toml` + `uv.lock`, documented dependencies | **PASS**: research §7 |
| XVI | Documentation & traceability | README, PRIVACY, SECURITY, ADRs, protocol docs, FR → test map | **PASS**: §Traceability |

**No violations.** Two interpretations are recorded rather than treated as violations:

- `device_daily_usage` is a separate, minimal usage dataset rather than an activity event (R-25).
- The child view shows the parent's source IP in policy history as the parent sees it
  (superseded G-4 on 2026-12-13: Contract Pack v1.6.0, spec FR-123, research R-82).

## Architecture

### System context

```mermaid
flowchart LR
    subgraph Household devices
        AG[Windows Agent service\nSYSTEM] -- local IPC --> TR[Tray UI\nchild session]
    end
    PUI[Parent client\nbrowser/app] -- HTTPS cookie+CSRF --> API
    ADM[Admin client] -- HTTPS cookie+CSRF --> API
    AG -- HTTPS Bearer device token\nREST + WSS --> API
    TR -- HTTPS Bearer child-view token --> API
    subgraph Server [Single container]
        API[FastAPI + Uvicorn\n1 process / 1 worker\nTLS ≥1.2]
        JOBS[In-process jobs\nexpiry · retention · cleanup]
        REG[(In-memory\nWS registry)]
        DB[(SQLite WAL\n/data/ogk.sqlite3)]
        API --- REG
        API --- DB
        JOBS --- DB
    end
```

### Layering inside each module

```mermaid
flowchart TB
    P[presentation\nFastAPI routers · Pydantic schemas · WS handlers] --> A
    A[application\nuse cases · DTOs · ports · UnitOfWork] --> D
    D[domain\nentities · value objects · rules · errors · repository Protocols]
    I[infrastructure\nSQLAlchemy models + repositories · crypto adapters] --> A
    I --> D
    CR[bootstrap.py composition root] -.wires.-> P
    CR -.wires.-> I
    X[other modules] -- only via --> PUB[module/public.py]
```

Small modules (`reporting`, `device_gateway`) omit layers they do not need. Reporting has no
domain entities. The gateway has no infrastructure layer, because the registry is in memory. No
layer is created empty.

### Module dependency graph (research R-33)

Modules form a strict layer order and import only lower-layer `public.py` modules:

`device_gateway` > `reporting` > `activity` | `child_requests` > `commands` | `privacy` >
`devices` > `policies` > `classification` | `households` > `identity` > `audit`.

Every upward call is inverted through a consumer-owned Protocol (port) bound in `bootstrap.py`,
for example `DeviceConnectionTerminator`, `DeviceLifecycleListener`, `ChildPolicyInitializer`,
`DeviceScopeReader` (`DatasetChangeListener` and the account purge's `HouseholdPurger` are deferred
with User Story 12, out of v1). The full table is in R-33. Ports
that join a business transaction receive the active `UnitOfWork`. import-linter's `layers`
contract enforces the order, which also guarantees there are no cycles.

**Where the module catalog below says "Dependencies: → X" for a higher-layer X, the call goes
through such a port. The direction of the import is always downward.**

### Module catalog

The common transaction rule is that one write use case equals one `UnitOfWork` (`BEGIN IMMEDIATE`)
(R-06). "→ X" means the module calls module X's `public.py`.

#### 1. `identity`: authentication, sessions, roles, parent and admin accounts

- **Responsibilities**:
  - login and logout, sessions, and CSRF;
  - password policy, lockout, and IP rate limits;
  - admin provisioning, disable, enable, and purge orchestration (FR-087, FR-088);
  - principal resolution and the authorization guard used by every router.
- **Domain**:
  - `User` aggregate (role, status, lockout state);
  - value objects `EmailAddress`, `Password` (strength rules), `SessionToken`, `Role`,
    `Principal` (`ParentPrincipal`, `AdminPrincipal`, `DevicePrincipal`, `ChildViewPrincipal`);
  - errors `InvalidCredentials` (also returned while an account is locked, R-09),
    `PasswordChangeRequired`.
- **Use cases**:
  - `Login`, `Logout`, `GetSession`, `ChangePassword`;
  - `ProvisionParent`, `DisableParent`, `EnableParent`, `ResetTemporaryPassword`, `PurgeParent`;
  - `BootstrapAdmin` (CLI).
- **Ports**: `UserRepository`, `SessionRepository`, `PasswordHasher`, `FieldCipher`, `BlindIndexer`,
  `RateLimiter`, `Clock`, `TokenGenerator`.
- **Adapters**: SQLAlchemy repositories, Argon2id hasher, AES-GCM cipher, HMAC indexer, in-memory
  sliding-window limiter.
- **Endpoints**: `/auth/*`, `/parents/me`, `/admin/parents/*`.
- **Dependencies**: → `audit` (security and admin events); → `devices` (revoke all on
  disable/purge); → `privacy` (purge household data).
- **Transactions**:
  - Login updates the counters and inserts the session and a security event.
  - Provisioning inserts the user and an admin audit record.
  - Disable runs in one transaction: set the status, revoke sessions, write an admin audit record.
    Devices are untouched.
  - Purge is multi-step:
    1. **Tx 1**: check the account is `DISABLED`, set `PURGING`, revoke device credentials, write
       an admin audit record.
    2. Append the deletion-journal entry.
    3. `on_commit`: close the household's sockets with `4403`.
    4. Chunked deletes through `privacy.PurgeHouseholdData`.
    5. Unlink security events.
    6. Delete the user.

    A crash mid-purge is resumed on startup, because the status stays `PURGING`.
- **Security**: constant-time comparisons, dummy hash for unknown emails, and a session cookie
  limited to `Path=/api`.
- **Tests**:
  - unit: password and lockout rules;
  - use case: `Login` with a fake clock;
  - API: cookie flags, CSRF, 429 responses, identical 401 for locked, wrong-password, and
    unknown-email sign-ins, and the 30-minute idle timeout;
  - security: the `PASSWORD_CHANGE_REQUIRED` gate.

#### 2. `households`: child profiles

- **Responsibilities**: CRUD for child profiles and their default policy at creation (TA-09).
- **Domain**:
  - `Child` (display name, `AgeBand`, `TimeZone` value object);
  - `OwnerScope` value objects, shared from `ogk/shared/domain`.
- **Use cases**: `CreateChild`, `UpdateChild`, `GetChild`, `ListChildren`.
- **Ports**: `ChildRepository`.
- **Dependencies**: owns the `ChildPolicyInitializer` port, implemented by `policies` and called in
  `CreateChild`'s transaction (R-33, R-41; `households` is below `policies` in the layer order, so
  it never imports it); → `audit` (`POLICY_CREATED` is written by `policies`, with the requesting
  parent as actor and the trusted request IP; C1, R-14).
- **Transactions**: `CreateChild` inserts the child, policy v1, and an audit record atomically.
- **Endpoints**: `/children`, `/children/{id}`.
- **Tests**: ownership (404 for another household), concurrency (version conflict), and data
  minimization (no extra fields accepted).

#### 3. `devices`: enrollment, credentials, device registry, status

- **Responsibilities**:
  - pairing codes, enrollment, and consent records;
  - access, refresh, and child-view tokens (rotation and reuse detection);
  - revoke and remove;
  - device authentication for `/device/**` and the WebSocket;
  - heartbeat state and daily-usage persistence;
  - connectivity view.
- **Domain**:
  - `Device` aggregate (status machine);
  - `EnrollmentCode` (expiry, single use);
  - `DeviceCredential` (kind, family);
  - value objects `PairingCode` (Crockford alphabet), `Fingerprint`, `UsageReport`.
- **Use cases**:
  - `IssueEnrollmentCode`, `EnrollDevice`, `RefreshDeviceTokens`, `IssueChildViewToken`;
  - `AuthenticateDevice`, `AuthenticateChildView`;
  - `RevokeDevice`, `RemoveDevice`, `RenameDevice`;
  - `RecordHeartbeatState`, `GetDeviceStatus`.
- **Ports**: `DeviceRepository`, `EnrollmentCodeRepository`, `CredentialRepository`,
  `DeviceStatusRepository`, `UsageRepository`, `TokenGenerator`, `Hmac`.
- **Endpoints**:
  - `/children/{id}/enrollment-codes`, `/children/{id}/devices`, `/devices/{id}`,
    `/devices/{id}/revoke`;
  - `/device/enrollments`, `/device/tokens/refresh`, `/device/child-view-tokens`.
- **Dependencies**:
  - no dependency on `policies` for policy state: `policies` creates `device_policy_state` lazily
    on first use (R-41); `devices` reads revisions and quotas only through `policies.public`
    for the `Device` read model (T318);
  - → `audit` (security events);
  - → `privacy` (mark instructions `UNCONFIRMABLE` on revoke or remove);
  - → `commands` (fail open commands on remove);
  - `on_commit` → `device_gateway.close(device_id, 4403)`.
- **Transactions**:
  - Enrollment is atomic: consume the code, then insert the device, status, policy state,
    credentials, and a security event.
  - Revocation is atomic: set the device status, revoke credentials, update instructions.
- **Tests**:
  - concurrency: 10 parallel enrollments with one code produce exactly 1 success;
  - expiry: a 10-minute boundary test with a fake clock;
  - refresh-token reuse revokes the whole family;
  - a revoked device gets 403 and its WebSocket closes.

#### 4. `policies`: authoring, validation, versions, exemptions, compilation, signing

- **Responsibilities**:
  - child policy and device overrides;
  - validation (FR-024 – FR-038);
  - immutable versions and optimistic concurrency;
  - effective-policy resolution and `effective_revision`;
  - compilation to canonical JSON, Ed25519 signing, and caching;
  - exempted resources (admin).
- **Domain**:
  - aggregate `Policy` with `PolicyVersion`;
  - value objects `WeeklySchedule` (336 bitmap), `ScreenTimeQuota`, `AppRule` (`ExeName` or
    `Sha256`), `DomainRule` (`Hostname`), `CategorySettings`, `ExemptionSet`;
  - service `PolicyValidator`;
  - `EffectivePolicyCompiler` (pure function: inputs → document);
  - `CanonicalJson`.
- **Use cases**:
  - `PublishChildPolicy`, `PublishDeviceOverride`, `RemoveDeviceOverride`;
  - `GetPolicy`, `ListPolicyVersions`, `GetDevicePolicyView`, `GetSignedDevicePolicy`;
  - `AddExemption`, `RemoveExemption`;
  - `BumpEffectiveRevisions` (internal).
- **Ports**: `PolicyRepository`, `DevicePolicyStateRepository`, `ExemptionRepository`,
  `PolicySigner`, `ClassificationReader` (from `classification.public`).
- **Endpoints**: `/children/{id}/policy*`, `/devices/{id}/policy*`, `/domain-categories`,
  `/device/policy`, `/admin/exempted-resources*`.
- **Dependencies**: → `classification` (read dataset and revision); → `audit`
  (`record_policy_change`); `on_commit` → `device_gateway.notify_policy_updated`.
- **Transactions**:
  - A publish runs in one transaction: conditional version bump, version and rules insert, audit
    record, and the device-state revision bump.
  - Compilation is cached lazily, in a separate short write after a read.
- **Tests**:
  - property tests: canonical JSON stability, schedule validation;
  - publish conflict race (2 threads produce 1 × 201 and 1 × 409);
  - anti-rollback: override switch sequences;
  - exemption precedence matrix;
  - signature verification against a golden file.

#### 5. `classification`: domain categories and dataset

- **Responsibilities**: the six fixed categories, the ≥ 200-entry dataset, admin CRUD, the dataset
  revision, and lookups.
- **Domain**: `DomainCategory` (closed enum), `Classification`, value object `RegistrableDomain`
  (validated with the public-suffix list).
- **Use cases**: `ClassifyDomain`, `RemoveClassification`, `ListClassifications`, `LookupDomain`.
- **Ports**: `ClassificationRepository`, `SuffixList`.
- **Endpoints**: `/admin/domain-classifications*`, `/domain-classifications/{domain}`.
- **Dependencies**: → `audit` (admin audit); → `policies.public.bump_for_dataset_change(uow)` in the
  same transaction.
- **Tests**: the seed has ≥ 200 rows covering every category; a change bumps the revision of every
  active device.

#### 6. `device_gateway`: WebSocket and heartbeat orchestration

- **Responsibilities**:
  - the WebSocket endpoint and message routing;
  - the connection registry (one connection per device), token-expiry tracking, and close codes;
  - the heartbeat use case composed from other modules;
  - delivery fan-out for commands, policy notifications, and deletion instructions.
- **Application**:
  - `ProcessHeartbeat`:
    1. `devices.record_heartbeat_state` and usage;
    2. `policies.latest_revision`;
    3. `commands.pending_for_delivery` (and mark `DELIVERED`);
    4. `privacy.pending_instructions` (and mark `DELIVERED`).

    All four run in one transaction.
  - `HandleAgentMessage` (ack, result, confirm, refresh).
- **Presentation**: the `/device/ws` handler (async), and `/device/heartbeats`, `/device/commands/*`,
  `/device/deletion-instructions/*` (REST fallbacks).
- **Infrastructure**: `ConnectionRegistry` (in-memory, event-loop owned).
- **Dependencies**: → `devices`, `policies`, `commands`, `privacy` (all through their public
  interfaces). It owns no tables.
- **Security**: authenticate on upgrade, re-check revocation, rate-limit inbound messages, enforce
  frame size, and never accept a token in the query string.
- **Tests**: WebSocket contract tests (TestClient), close-code tests, reconnect re-delivery,
  revocation while connected, and an expiry-without-refresh test (closes `4401`).

#### 7. `activity`: event ingestion and usage data

- **Responsibilities**:
  - batch validation (R-24), dedup, partial acceptance, and tombstone and retention checks;
  - storage of events and sync records;
  - the read models used by reporting.
- **Domain**:
  - `ActivityEvent` (the 7 fields; strict factory);
  - `EventEnvelope` (`event_id` + raw mapping);
  - `EventValidator` (pure, returns an `Outcome` and a reason code);
  - value objects `AppSubject`, `DomainSubject`, `EventType`, `Duration`.
- **Use cases**: `IngestEventBatch`.
- **Ports**: `ActivityEventRepository`, `SyncRecordRepository`, `TombstoneReader` (from
  `privacy.public`), `PolicyMembership` (from `policies.public`), `SuffixList`.
- **Endpoints**: `/device/event-batches`.
- **Dependencies**: → `privacy` (tombstones); → `policies` (does a `policy_id` belong to this
  child or device?).
- **Transactions**: one transaction per batch (≤ 500 rows), using
  `INSERT … ON CONFLICT DO NOTHING` on the sync records. The response is built only after commit.
- **Security and privacy**: Pydantic `extra="forbid"` is applied per event inside the envelope.
  Rejected payloads are never logged; logs carry only counts.
- **Tests**:
  - idempotency: the same batch three times produces one record each;
  - partial batch: a mixed batch;
  - prohibited fields: a hypothesis-generated extra key always produces `REJECTED`;
  - out-of-order and late events;
  - restoration prevention after deletion.

#### 8. `commands`: remote commands

- **Responsibilities**: issuing, sequencing, supersession, expiry (type-specific), the state
  machine, idempotent ack and result handling, and listing.
- **Domain**:
  - `RemoteCommand` aggregate (state machine in data-model §3.7);
  - `CommandType`;
  - `ExpiryPolicy` (LOCK and UNLOCK +10 min; GRANT → next local midnight, given the child's time
    zone).
- **Use cases**: `IssueCommand` (parent), `IssueGrantForApprovedRequest` (internal, inside the
  caller's transaction), `AcknowledgeCommand`, `RecordCommandResult`, `ExpireDueCommands` (job),
  `ListCommands`, `GetCommand`, `PendingForDelivery`.
- **Ports**: `CommandRepository`, `DeviceDirectory` (from `devices.public`, for ownership, status,
  and sequence), `ChildTimeZoneReader` (from `households.public`).
- **Endpoints**: `/devices/{id}/commands`, `/commands/{id}`.
- **Dependencies**: → `devices`, `households`; `on_commit` → `device_gateway.deliver`.
- **Security**: parent principal only. The admin role is rejected by the guard and by the use case.
- **Tests**:
  - state machine (all transitions, terminal immutability);
  - supersession ordering;
  - midnight expiry across DST, with the time zone fixed in the test;
  - restart recovery (a new app instance re-delivers);
  - a duplicate result is a no-op.

#### 9. `child_requests`: child requests and decisions

- **Responsibilities**: child submission (rate-limited to ≤ 3 pending per type), the parent review
  list, approve and reject, and the child-visible status.
- **Domain**: `ChildRequest` aggregate (`PENDING → APPROVED | REJECTED`); value object
  `RequestType`.
- **Use cases**: `SubmitRequest`, `ApproveRequest`, `RejectRequest`, `ListRequests`, `GetRequest`.
- **Ports**: `ChildRequestRepository`; `CommandIssuer` (from `commands.public`).
- **Endpoints**: `/children/{id}/requests`, `/child-requests/{id}[/approve|/reject]`,
  `/child-view/requests`.
- **Transactions**: approval runs in one transaction. A conditional update
  (`WHERE status='PENDING'`) and the insert of exactly one `GRANT_EXTRA_TIME` (UQ on
  `child_request_id`) are atomic. The command lifecycle then proceeds independently.
- **Tests**:
  - concurrency: 5 parallel approvals produce 1 approval and 1 command;
  - approve after rejection returns 409;
  - an approval for a revoked device returns 409 `TARGET_DEVICE_INACTIVE` (G-6).

#### 10. `reporting`: read-only reports

- **Responsibilities**: screen-time (daily and weekly, per device and summed), top applications,
  top domains, blocked counts, and request history, for both the parent and the child view
  through the same use cases.
- **Application**: `ReportQueryService(scope: ParentScope | ChildViewScope)`. The aggregation
  rules are in R-25 and the section "Reporting rules" below.
- **Infrastructure**: SQLAlchemy Core read queries (parameterized `GROUP BY`) that respect
  tombstones.
- **Dependencies**: → `households` (time zone, ownership); reads the activity and usage tables
  through `activity.public` read ports.
- **Tests**: golden datasets with exact expected numbers; a parent-and-child equivalence test; a
  test that the labels are present; a range-limit test (≤ 92 days).

#### 11. `audit`: policy audit, admin audit, security events

- **Responsibilities**: append-only recording (hash chain), queries for the parent, child (with
  the IP, as the parent sees it, from Contract Pack v1.6.0), and admin, and the `ogk audit verify`
  command.
- **Domain**: `PolicyAuditRecord`, `AdminAuditRecord`, `SecurityEvent`; `HashChain`.
- **Public transactional API**: `record_policy_change(uow, …)`, `record_admin_action(uow, …)`,
  `record_security_event(uow, …)`.
- **Endpoints**: `/children/{id}/policy-history`, `/child-view/policy-history`,
  `/admin/audit-records`, `/admin/security-events`.
- **Tests**: the trigger blocks UPDATE and DELETE; chain verification detects a modified row; the
  child view has no IP; the admin cannot read policy audit records.

#### 12. `privacy`: retention and deletion

- **Responsibilities**:
  - deletion requests, tombstones, and device instructions;
  - confirmations (CONFIRMED only from the agent);
  - retention jobs for activity, security, operational data, and auth cleanup;
  - account-purge data removal;
  - the `ogk privacy replay-deletions` command.
- **Domain**: `DataDeletionRequest`, `DeletionTombstone`, `DeviceDeletionInstruction` (state
  machine), `RetentionPolicy` (constants: 90 d and 365 d).
- **Use cases**:
  - `RequestActivityDeletion`, `ExecuteServerDeletion` (chunked), `ConfirmDeviceDeletion`;
  - `PendingInstructions`, `MarkUnconfirmable`;
  - `RunRetention(job)`, `PurgeHouseholdData`.
- **Endpoints**: `/children/{id}/activity-deletions`, `/activity-deletions/{id}`.
- **Dependencies**: → `devices` (device list for the child); `on_commit` → `device_gateway.deliver`.
- **Tests**:
  - retention boundaries (89 and 91 days);
  - offline device confirmation;
  - replay after deletion returns DUPLICATE or DISCARDED;
  - backup-retention documentation test (PRIVACY.md lists every table, via a schema
    introspection test).

#### Platform (shared kernel, not a business module)

`ogk/platform/` holds:

- configuration (pydantic-settings, validated at startup);
- the database engine and session factory, pragmas, and the UoW implementation;
- error handling (exceptions mapped to error codes);
- middleware for request ids, JSON logging, and redaction;
- security primitives (tokens, AES-GCM, HMAC, Ed25519);
- the clock and id providers;
- pagination cursors;
- health endpoints;
- the background job runner and the CLI;
- the single-instance guard (worker-count check and exclusive `ogk.instance.lock`, R-02);
- the `restore-pending` startup check and the deletion-journal writer (R-32);
- the idempotency-key and request-hash helper (R-31).

`ogk/shared/domain/` holds the value objects every module uses: `OwnerScope`, `Uuid`, `UtcInstant`,
`LocalDate`, `TimeZone`.

### Permission matrix

✔ = allowed (with the ownership scope noted), ✖ = denied (403 `ROLE_NOT_PERMITTED`, or 404 for a
resource outside the household), — = not applicable.

| Capability | Parent | Child-view | Admin | Device |
|---|---|---|---|---|
| Login / logout / change own password | ✔ | — | ✔ | — |
| Provision / disable / purge parents | ✖ | ✖ | ✔ (metadata only) | ✖ |
| Manage classifications and exemptions | ✖ (lookup only) | ✖ | ✔ | ✖ |
| View admin audit and security events | ✖ | ✖ | ✔ | ✖ |
| Create / view / update children | ✔ own | ✖ (own minimal profile via `/child-view/me`) | ✖ | ✖ |
| Generate pairing code | ✔ own child | ✖ | ✖ | ✖ |
| Enroll device | — | — | — | ✔ (with a valid code, unauthenticated) |
| View / revoke / remove devices | ✔ own | ✖ | ✖ | ✖ |
| Publish policies and overrides | ✔ own | ✖ | ✖ | ✖ |
| Read effective signed policy | ✔ (view) own | ✔ (readable, own device) | ✖ | ✔ self |
| Heartbeat / events / command ack and result / deletion confirm | ✖ | ✖ | ✖ | ✔ self |
| Issue commands | ✔ own device | ✖ | **✖** | ✖ |
| Submit child request | ✖ | ✔ self | ✖ | ✖ (only via a child-view token) |
| Approve / reject child request | ✔ own | ✖ | ✖ | ✖ |
| Reports | ✔ own children | ✔ self (same data) | **✖** | ✖ |
| Policy history | ✔ own (with IP) | ✔ self (with IP) | ✖ | ✖ |
| Request activity deletion / view status | ✔ own | ✖ | ✖ | ✖ |
| Issue child-view token | ✖ | ✖ | ✖ | ✔ self |

**Enforcement** has three layers:

1. A route-family guard: each router prefix accepts exactly one principal type.
2. A use-case role check.
3. Repository `OwnerScope` predicates.

All three are tested independently. A full matrix test iterates over every route and every
principal.

## Key Flows

The enrollment, WebSocket, command, and heartbeat sequences are in the contracts. The flows
specific to this plan follow.

### Policy publish → propagation

```mermaid
sequenceDiagram
    autonumber
    participant P as Parent
    participant R as policies router
    participant UC as PublishChildPolicy
    participant DB as SQLite
    participant AU as audit.public
    participant GW as device_gateway
    participant A as Agent(s)
    P->>R: POST /children/{c}/policy/versions {expected_version: 4, content}
    R->>UC: execute(ParentScope, cmd)
    UC->>UC: PolicyValidator (schedule, quotas, rules, categories, exemptions)
    alt invalid
        UC-->>R: ValidationFailed → 422 (prior version stays active)
    end
    UC->>DB: BEGIN IMMEDIATE
    UC->>DB: UPDATE policies SET current_version=5 WHERE id=? AND current_version=4
    alt 0 rows
        UC->>DB: ROLLBACK
        UC-->>R: 409 VERSION_CONFLICT {current_version}
    end
    UC->>DB: INSERT policy_versions v5 + rules
    UC->>AU: record_policy_change(uow, prev=v4, new=v5, actor, ip)
    UC->>DB: UPDATE device_policy_state SET effective_revision+=1 WHERE governed by this policy
    UC->>DB: COMMIT
    UC-->>R: 201 {version 5, warnings, affected_devices}
    UC-)GW: on_commit notify_policy_updated(devices, revisions)
    GW-)A: policy.updated {effective_revision}
    A->>R: GET /device/policy → signed doc (compiled + cached)
```

### Approve an additional-time request

```mermaid
sequenceDiagram
    autonumber
    participant P as Parent
    participant UC as ApproveRequest
    participant DB as SQLite
    participant CI as commands.public.CommandIssuer
    participant GW as device_gateway
    P->>UC: approve(request_id)
    UC->>DB: BEGIN IMMEDIATE
    UC->>DB: UPDATE child_requests SET status=APPROVED,… WHERE id=? AND parent_id=? AND status='PENDING'
    alt 0 rows
        UC-->>P: 409 REQUEST_ALREADY_RESOLVED (or 404)
    end
    UC->>CI: issue_in(uow, GRANT_EXTRA_TIME, 15 min, device=request.device_id, child_request_id)
    CI->>DB: device ACTIVE? next seq; INSERT command (UQ child_request_id)
    UC->>DB: COMMIT
    UC-)GW: on_commit deliver(command)
    Note over P,GW: request = APPROVED (final); command proceeds PENDING→…→EXECUTED independently
```

### Parent activity deletion

> Superseded for User Story 8 by "Flow: request, delivery, replay" (2026-12-14, R-89 – R-93).

```mermaid
sequenceDiagram
    autonumber
    participant P as Parent
    participant UC as RequestActivityDeletion
    participant DB as SQLite
    participant J as ExecuteServerDeletion (chunks)
    participant GW as device_gateway
    participant A1 as Agent online
    participant A2 as Agent offline
    P->>UC: POST /children/{c}/activity-deletions {range}
    UC->>DB: Tx1 INSERT request, tombstone, instructions (PENDING / UNCONFIRMABLE)
    UC-->>P: 202 {server_status: IN_PROGRESS, devices[…]}
    UC-)J: run (thread pool)
    loop until done
        J->>DB: DELETE ≤1000 events/usage in range; NULL sync links; COMMIT
    end
    J->>DB: server_status=COMPLETED
    UC-)GW: deliver deletion.instruction
    GW-)A1: deletion.instruction
    A1-->>GW: deletion.confirm → CONFIRMED
    Note over A2: later reconnect → instruction re-sent → confirm → CONFIRMED
```

### Reporting rules

The full rules are in R-25.

| Report | Source | Rule | Label |
|---|---|---|---|
| Daily screen time | `device_daily_usage` | `used_sec` per (device, local_date); summed across devices as a separate field | `SUM_COUNTS_SIMULTANEOUS_USE_TWICE` note |
| Weekly screen time | `device_daily_usage` | Sum of daily values Monday–Sunday in the child's time zone | same |
| Top 10 applications | `app_stop` events | `SUM(duration_sec)` grouped by subject, with `COUNT(app_start)` as launches; ties broken by subject | `APPLICATION_RUNNING_TIME_SEC` (not screen time) |
| Top 10 domains | `domain_query` events | `COUNT(*)` grouped by subject | `DNS_LOOKUP_COUNT` (never a duration) |
| Blocked counts | `blocked_app` / `blocked_domain` | `COUNT(*)` per local date | — |
| Request history | `child_requests` | Paginated, newest first | — |

All event-based reports bucket `ts` into child-local dates using the IANA time zone and exclude
tombstoned ranges. Duplicates cannot occur, because ingestion is deduplicated. Limitations are
documented in R-25: lost `app_stop` events, and offline days that arrive later through backfill.

## Project Structure

### Documentation (this feature)

```text
specs/001-backend-management-system/
├── spec.md
├── plan.md                      # this file
├── research.md                  # Phase 0 — decisions / ADR sources
├── data-model.md                # Phase 1 — ER, tables, state machines
├── quickstart.md                # Phase 1 — run & validation guide
├── contracts/
│   ├── openapi.yaml
│   ├── websocket-protocol.md
│   └── agent-sync-protocol.md
├── checklists/requirements.md
└── tasks.md                     # Phase 2 — created by /speckit-tasks (not yet)
```

### Source Code (repository root)

```text
pyproject.toml  uv.lock  .env.example  Dockerfile  docker-compose.yml  alembic.ini
.importlinter                          # architecture contracts (R-05)
README.md  PRIVACY.md  SECURITY.md
docs/
├── adr/0001-sync-sqlalchemy.md …      # ADR-0001..0014 from research.md
├── architecture.md  database.md       # generated ER + table docs
├── protocol/                          # published copies of contracts/*.md
└── acceptance/                        # agent E2E results
src/ogk/
├── main.py                            # create_app(): FastAPI app, lifespan (jobs, registry), routers
├── bootstrap.py                       # composition root: builds adapters, wires use cases, DI providers
├── cli.py                             # ogk serve | admin create | keys | backup | maintenance | audit verify | privacy replay-deletions
├── platform/
│   ├── config.py                      # Settings (pydantic-settings), startup validation
│   ├── db/ engine.py  uow.py  types.py (UtcInstant, Uuid TypeDecorators)  base.py
│   ├── security/ tokens.py  cipher.py (AES-GCM)  hmac_index.py  signing.py (Ed25519)  passwords.py (Argon2id)
│   ├── web/ errors.py  middleware.py (request-id, logging, body limits)  auth_guards.py  pagination.py  csrf.py
│   ├── logging.py                     # JSON formatter + redaction filter
│   ├── jobs.py                        # periodic runner + job leases
│   ├── clock.py  ids.py  ratelimit.py
│   └── health.py
├── shared/domain/                     # OwnerScope, value objects, base errors
└── modules/
    ├── identity/        domain/ application/ infrastructure/ presentation/ public.py
    ├── households/      domain/ application/ infrastructure/ presentation/ public.py
    ├── devices/         domain/ application/ infrastructure/ presentation/ public.py
    ├── policies/        domain/ (validator.py, compiler.py, canonical_json.py) application/ infrastructure/ presentation/ public.py
    ├── classification/  domain/ application/ infrastructure/ presentation/ public.py
    ├── device_gateway/  application/ presentation/ (ws.py, rest_fallback.py) registry.py public.py
    ├── activity/        domain/ application/ infrastructure/ presentation/ public.py
    ├── commands/        domain/ application/ infrastructure/ presentation/ public.py
    ├── child_requests/  domain/ application/ infrastructure/ presentation/ public.py
    ├── reporting/       application/ infrastructure/ presentation/ public.py
    ├── audit/           domain/ application/ infrastructure/ presentation/ public.py
    └── privacy/         domain/ application/ infrastructure/ presentation/ public.py
migrations/                            # Alembic env + versions 0001..0008 (data-model §6)
tests/
├── conftest.py                        # temp-file DB per module, fake clock/ids, app factory, principals
├── unit/<module>/                     # domain + pure application logic (no DB)
├── integration/<module>/              # repositories + UoW on real SQLite
├── api/<module>/                      # REST contract tests (schema, status codes, errors)
├── ws/                                # WebSocket protocol tests
├── security/                          # authz matrix, household isolation, CSRF, lockout, tokens
├── privacy/                           # prohibited fields, retention, deletion, log redaction
├── concurrency/                       # enrollment/publish/approve races
├── acceptance/                        # Q1..Q17 from quickstart
├── perf/                              # SC-003 / SC-004 latency with simulated agent
└── agent_sim/                         # simulated Windows agent (also a CLI)
.github/workflows/ci.yml               # lint · type · import-linter · tests+coverage · migrations · pip-audit · docker build
```

**Structure decision**: single backend project, package-by-feature under `src/ogk/modules`.

- Each module has a `public.py` facade and only the layers it needs.
- Cross-cutting technical code lives in `platform`, and cross-module value objects live in
  `shared/domain`.

Allowed dependencies:

- `presentation → application → domain`;
- `infrastructure → application/domain`;
- any module → `platform` and `shared`, but never the reverse;
- module A → module B **only** through `B.public`;
- `bootstrap` and `main` → everything.

All of these are enforced by `.importlinter`.

## Testing Strategy

**Principles** (Constitution XIII):

- Critical security and privacy tests are written **first** in each work package; the red-green
  order is visible in the commit history.
- Tests are deterministic, with an injected `Clock` and `IdGenerator`.
- Each test module gets an isolated temporary SQLite file.
- Tests are order-independent (`pytest -p randomly` is used in CI on the nightly job).
- No real children or devices are used.

| Suite | Scope | Tooling |
|---|---|---|
| Domain unit | Validators, state machines, expiry, canonical JSON, compiler | pytest + hypothesis |
| Use case | Use cases with in-memory fakes of the ports | pytest |
| Repository integration | SQLAlchemy repositories, constraints, triggers, `OwnerScope` predicates | Temporary SQLite file + Alembic |
| API contract | Every OpenAPI operation: status codes, error schema, validation, response schema conformance | TestClient + schema assertion against `openapi.yaml` |
| WebSocket | Handshake, messages, close codes, revocation, expiry | TestClient websocket |
| Security | Authorization matrix (every route × principal), household isolation, CSRF, lockout, rate limits, token reuse | pytest parametrized |
| Concurrency | Enrollment, publish, approve, and event-batch races | ThreadPoolExecutor on a file DB |
| Privacy | Prohibited fields (fuzzed), subject validation, log redaction (capture logs and assert no `subject`, tokens, or PII), retention, deletion, no restoration | pytest + caplog |
| Restart recovery | Pending commands and instructions survive app re-creation on the same DB | Two app instances in sequence |
| Simulated agent (backend E2E) | Enroll → WS → policy → commands → events → deletion, with steady and flaky profiles | `tests/agent_sim` |
| Performance | SC-003 (≤ 60 s), SC-004 (≤ 5 s), 20 trials each; heartbeat load for 300 simulated devices | `perf` marker |
| **Agent E2E (manual, week 7)** | Real Windows agent in a test VM | `e2e_agent` marker + checklist |

Backend-only suites run in CI on every push. `perf` runs nightly. `e2e_agent` is run manually
against the real agent, and it is the only validation of the end-to-end targets the constitution
requires.

### Requirement traceability

The **authoritative** requirement → task → test mapping is the "Requirement Traceability Matrix"
in [tasks.md](./tasks.md) (finding U1). The test file names in the module catalog above are
indicative only. Every test declares `@pytest.mark.req(...)`.
`scripts/check_traceability.py` enforces progressive coverage (`--mode milestone`) during
development and 100 % mandatory coverage (`--mode release`) at release (R-34).

## Deployment & Operations

| Concern | Design |
|---|---|
| Container | Multi-stage Dockerfile: `uv sync --frozen --no-dev` → `python:3.12-slim`, non-root uid 10001, read-only root filesystem, `/data` volume (database and backups), `/certs` read-only |
| Entrypoint | `alembic upgrade head` (a migration lock prevents concurrent runs) → `uvicorn ogk.main:app --workers 1 --ssl-* --timeout-graceful-shutdown 10 --proxy-headers` (only with trusted proxies) |
| TLS | Native Uvicorn `SSLContext` with minimum TLS 1.2 (R-13). The certificate key is the SPKI pinned by agents |
| Configuration | Environment variables or Docker secrets, validated with pydantic-settings. Startup **refuses** (exit 78) on: a missing or malformed key; `OGK_ENV=production` without TLS; a worker count other than 1 (`WEB_CONCURRENCY` / `OGK_WORKERS`); failure to take the exclusive `ogk.instance.lock` (a second worker or instance); or an existing `restore-pending` marker (R-02, R-32) |
| Health | `/health/live` (process) and `/health/ready` (DB `SELECT 1`, Alembic head matches, keys loaded). Both return only `{status}`. The Docker `HEALTHCHECK` uses `live` |
| Logging | JSON to stdout with redaction (R-15). Retention is a host concern and is documented as ≤ 30 days |
| Background jobs | In-process with leases (R-07). `ogk maintenance run <job>` is available for manual runs |
| Backup | Nightly `ogk backup create` (SQLite online backup API) from a host cron or compose sidecar, keeping 7 copies on the same volume plus an encrypted off-host copy if one is available. Backups are covered in PRIVACY.md (deleted data disappears from backups within 7 days) |
| Restore | `ogk backup restore` (quickstart §8): replace the database → migrate → replay the deletion journal (`/data/journal/deletions.jsonl`, 30 days, ids and ranges only) → retention → serve. Startup is blocked until the replay completes (R-32) |
| Graceful shutdown | Lifespan stops new upgrades, closes sockets with 1001, cancels jobs at a safe point (between chunks), and disposes the engine |
| WebSocket lifecycle | In-memory registry. A restart disconnects every agent, and agents reconnect with backoff. Pending state is in the DB |
| Limitations (README) | One process. No horizontal scaling without introducing pub/sub and a job owner. SQLite has a single writer. Backups are point-in-time. A host disk failure loses data written after the last backup |

## Implementation Roadmap (one backend developer)

The roadmap, effort figures, and milestones are maintained in [tasks.md](./tasks.md) ("Workload,
Capacity, and Milestones"). The original 3-developer roadmap was **withdrawn** (finding K1),
because the backend has a single developer. Summary:

| Milestone | Content | Cumulative effort |
|---|---|---|
| C0 | Contract Pack v1 to external teams (week 1) | about 40 h (Setup) |
| M0 | Foundations, progressive gates | 146 h |
| Post-M0 gate | Cloud staging safeguards (T257, Option A) | 152 h |
| M1a / M1 | US1 / US2 | 213 h / 270 h |
| M-S | Integrated skeleton (login → child → enroll → heartbeat → signed policy) | 329 h |
| M2 (MVP) | US3 complete, including WebSocket push | 355 h |
| M3 – M5 | US4 – US12 | up to 607 h |
| M6 | Final phase; external validations PENDING | 668 h |

At 35 h/week, 7 weeks = 245 h reaches M1a plus about 55 % of US2. That is the **approved academic
delivery** (P-4 option A). Full implementation lands at about week 19; final readiness at about week 20.

### Major risks

| Risk | Impact | Mitigation |
|---|---|---|
| Agent team slips, so the E2E targets cannot be validated | High | Simulated agent implements the full protocol and gives backend-side latency evidence; protocol frozen in week 1 |
| SQLite lock contention under bursty uploads | Medium | `BEGIN IMMEDIATE`, short transactions, bounded batches, retry with 503, and a perf test with 300 devices in week 6 |
| Cross-module transaction design leaks repositories | Medium | `public.py` transactional functions, import-linter, a design review at M1 |
| Canonical JSON mismatch between server and agent | High | Golden test vectors (document bytes and signature) shared with the agent team in week 3 |
| Scope creep (optional features, UI) | Medium | Optional enhancements are explicitly gated behind M6 |
| Time-zone and DST bugs in expiry and reports | Medium | `zoneinfo` + `tzdata`, tests at DST boundaries for two zones |
| Single-process limits are misunderstood in deployment | Low | Startup refuses more than one worker; README limitations section |
| Key loss (signing or data keys) | High | Key backup procedure in SECURITY.md; key ids allow rotation |

### Security & privacy risk register (residual)

| Threat | Control | Residual |
|---|---|---|
| A child extracts device tokens | SYSTEM-only storage, Tray UI gets only child-view tokens (R-11) | A local administrator child could still extract them. They cannot forge policies (Ed25519), and refresh reuse detection limits replay |
| Pairing code brute force | 32⁸ space, 10 min lifetime, IP limit, ≤ 3 active codes | Negligible |
| Session theft | HttpOnly, Secure, SameSite cookie; 12 h lifetime; logout revokes | Device-level malware on the parent's machine is out of scope |
| Cross-household access | Three-layer enforcement and a matrix test | Low |
| Surveillance-data creep | Schema `extra="forbid"`, a schema-introspection test, log redaction | Low |
| Deleted data in backups | Deletion journal replayed on every restore (R-32); 7-day backup rotation | Deleted data stays in backup files at rest for up to 7 days, but is never served again |
| Admin overreach | No household routes for admins; admin audit trail | An admin with direct DB or host access is an operational trust issue, documented in SECURITY.md |

## Post-Design Constitution Check

Re-evaluated after Phase 1 (data model and contracts):

| Principle | Evidence in design | Status |
|---|---|---|
| I / II | Module catalog, `public.py` rule, import-linter contracts, composition root | **PASS** |
| III | CI gates in quickstart §4 | **PASS** |
| IV | `openapi.yaml` (62 paths, 75 operations, uniform `ErrorResponse`, pagination); every idempotency claim is backed by persisted keys (R-31); WebSocket contract with authentication, types, ids, acks, and reconnection | **PASS** |
| V | data-model.md: PKs and FKs, CHECK and UNIQUE constraints, indexes, Alembic plan, `BEGIN IMMEDIATE`, chunked deletes; single-writer safety guaranteed by the single-instance guard | **PASS** |
| VI | Permission matrix; session, CSRF, and lockout design; 15 min device tokens; revocation and purge close the socket; refresh grace re-issue does not weaken reuse detection | **PASS** |
| VII | `activity_events` has exactly the 7 fields; separate sync records; independent tombstones covering events **and** usage; 90-day jobs; agent-side wipe on revocation; deletion journal replayed on restore; child-view parity; PRIVACY.md generated from the retention summary and checked by a test | **PASS** |
| VIII | Immutable versions, conditional publish, atomic audit, Ed25519 over canonical JSON, anti-rollback revision, exemption precedence including prolonged offline operation and an installer baseline | **PASS** |
| IX | Enrollment sequence, uniform code errors, rate limit, consent fields, heartbeat contract, pinning section | **PASS** |
| X | Per-event outcomes, batch-level error rules, out-of-order tolerance, deletion-aware ingestion | **PASS** |
| XI | Command state machine, seq and supersession, type-specific expiry, restart recovery, 5 s budget | **PASS** |
| XII | Three separate append-only stores, hash chain, triggers, JSON logs with redaction, health checks. US3: all policy history in one child-readable chain; `SYSTEM` + origin only for the 0005 backfill; refresh-reuse as `DEVICE`; enforcement test (R-39, R-40) | **PASS** (v1.1.0) |
| XIII | Testing strategy, FR → test map, traceability enforcement | **PASS** |
| XIV | Targets stated as acceptance targets with design estimates, to be validated by SC-003 and SC-004 (simulated agent, then real agent); bounded limits; idempotent jobs; commit-before-acknowledgement | **PASS** |
| XV | Dependency table with purposes, `.env.example`, startup validation | **PASS** |
| XVI | ADR list, protocol docs, required documents, traceability | **PASS** |

## Complexity Tracking

No constitution violations. The deliberate additions beyond the minimum are justified here for
reviewers:

| Addition | Why needed | Simpler alternative rejected because |
|---|---|---|
| `device_policy_state.effective_revision` | Prevents rollback errors when switching between override and child policy (FR-039, user requirement §10) | Comparing policy versions breaks when the governing policy changes |
| Ed25519 instead of HMAC | The child must not be able to forge their own policy | HMAC puts the signing secret on the attacked device |
| Separate `event_sync_records` | Event-level idempotency while keeping events to exactly 7 fields | Adding `event_id` to events violates Constitution VII |
| Tombstones | No restoration through delayed sync (FR-082) | Sync records alone do not cover events never seen before |
| Hash chain + triggers on audit | "Protected against unauthorized modification" | Application-only protection does not stop accidental or manual SQL |
| Child-view tokens issued through the agent | Keep device credentials away from the Tray UI | Sharing the device token lets the child impersonate the agent |
| Persisted idempotency keys + request hash (R-31) | Retry guarantees must survive restarts (NFR-016) | An in-memory cache loses guarantees on restart; a generic response store would hold secrets |
| Deletion journal file + restore-pending marker (R-32) | Backup restore must not resurrect deleted data (FR-082) | A journal inside SQLite is rolled back by the restore; logs are not durable |
| Exclusive instance lock file (R-02) | Production must reject multi-worker setups that break WS routing and job ownership | Checking only an environment variable misses `--workers N` and second containers |

## Plan Review Record (2026-11-29)

**Accepted decisions**: G-1 … G-6 (research §9). They are recorded in spec.md under
"Clarifications → plan review decisions".

| # | Check | Result |
|---|---|---|
| 1 | Artifacts synchronized | spec, plan, research, data-model, openapi, websocket, agent-sync, and quickstart updated together. The OpenAPI file re-parses and its references resolve |
| 2 | Single-worker enforcement | Was inconsistent: research said "log a warning", the plan said "fail". Now **refuse** everywhere: worker count ≠ 1 or no exclusive instance lock → exit 78 (R-02) |
| 3 | Prolonged offline exemptions | Verified and tightened: every document carries the exemptions, all lock states honor them, there is an installer baseline when the cache is invalid, and Q20 tests it (R-19, agent-sync §5 rule 6) |
| 4 | No restoration of deleted data | Gaps fixed: (a) usage backfill could re-create deleted usage, now covered by the tombstone usage rule (R-26); (b) a tombstone could be cascade-deleted with its request metadata, now `SET NULL` with independent retention; (c) backup restore relied on logs, now uses a durable deletion journal plus a blocked startup until replay (R-32); (d) agent-side wipe on revocation or purge |
| 5 | Idempotency backed by persistence | Gaps fixed: the in-memory refresh window is now the persisted `rotation_key` grace re-issue; keys and request hashes are persisted for children, commands, deletions, and child requests; unbackable claims removed (admin provisioning, batch-level key) (R-31) |
| 6 | Targets worded as targets | Plan, research, websocket protocol, and quickstart now call 60 s and 5 s *acceptance targets* with *design estimates*. No result is claimed before SC-003 and SC-004 run |
| 7 | FR → acceptance → test | spec has a traceability table: all 90 FRs map to scenarios (checked by script). Eighteen scenarios were added and three were
tightened. The plan maps all 90 FRs plus NFR-016 to tests |
| 8 | Constitution gates | Pre-design and post-design: **PASS**, no violations. Complexity Tracking is unchanged apart from R-31 and R-32, which add no infrastructure |
| 9 | Quality checklist | Updated (iteration 3), 16/16 passing |

## Post-Analysis Remediation Record (2026-11-29)

These records answer the `/speckit-analyze` findings. Details: research R-33 – R-37 and P-1 – P-4,
plus tasks.md.

| Finding | Status | Where |
|---|---|---|
| K1 capacity | RESOLVED: option A approved (P-4) | Technical Context, Roadmap, tasks.md |
| C1 audit actor and IP | RESOLVED | R-14, data-model `policy_audit_records`, spec FR-073 and US3.1 |
| C2 dataset-change history | RESOLVED: P-1 approved; spec FR-073, FR-075, US7.7 | research P-1, tasks.md |
| D1, D2 dependencies and cycles | RESOLVED | R-33, Module dependency graph, tasks.md |
| Q1 progressive gates | RESOLVED | R-34, tasks.md DoD and CI |
| I1, G3 Contract Pack | RESOLVED (backend side); external sign-off PENDING | R-35, tasks.md Setup |
| F1, M1, M2, M3 | RESOLVED | data-model §6, tasks.md |
| G1 keys CLI | RESOLVED | R-36, tasks.md |
| G2 retention | RESOLVED: removed-device purge; P-2 approved (spec FR-064a, US10.12) | data-model, tasks.md |
| A1 structured authorization | RESOLVED: P-3 approved and applied to openapi.yaml | openapi.yaml |
| U1, U2 | RESOLVED | This plan's traceability section; tasks.md consolidation |
| L1 – L4 | RESOLVED | tasks.md, spec SC-002 |

The architecture is unchanged: 12 modules, synchronous SQLAlchemy, SQLite WAL, a single worker,
and Ed25519. The constitution is unchanged.

## User Story 3 Design Update (2026-12-07)

**Input**:
- spec.md US3 as rewritten and clarified on 2026-12-07 (scenarios US3.1 – US3.23, FR-089 –
  FR-100, SC-015 – SC-019);
- Contract Pack v1.3.1.

US1 and US2 decisions are kept. The one approved exception is the refresh-reuse audit actor
(R-39). Details and alternatives are in research §6d (R-39 – R-48); table changes are in
data-model §3.4, §3.9 and §6.

### Constitution amendment 1.1.0 (approved 2026-12-07)

**What changed** (XII): a change no request triggered (a migration, a scheduled job) records
`SYSTEM`, no source IP, and its origin (revision id or job name, plus the run time). `SYSTEM` is
never used for request-triggered changes, and a test enforces this.

**Named exception**: the refresh-reuse revocation records the device as actor, its IP when known,
and origin `refresh-reuse`.

**Why**: the US3.2 backfill is the first policy change no request triggers, and constitution
1.0.0 XII required a source IP for every policy change. R-14 had reserved this case for an
amendment.

**Pending follow-ups** (Sync Impact Report):
- spec.md: ✅ done 2026-12-07 (FR-022a, US2.21, the 2026-12-05 clarification, FR-090, FR-100);
- tasks.md: three new items (the actor change, the origin columns, the enforcement test).

### Decisions

| # | Area | Decision | Research |
|---|---|---|---|
| 1 | Migration | Everything in **`0005_policies`**: the policy tables and `device_policy_state`, the audit-table rebuilds (origin columns, hash versions), and as its last step the **idempotent default-policy backfill** for live children without a policy. No later revision is renumbered | R-41, data-model §6 |
| 2 | Default policy | Created in the `CreateChild` transaction through `households.ChildPolicyInitializer`. Profile v1: quotas 120 (weekday) / 180 (weekend) minutes, 22:00–06:00 restricted every day, `AGE_INAPPROPRIATE` blocked, SafeSearch on, no rules. The backfill embeds a frozen copy, and a test pins both to these values | R-41 |
| 3 | Device policy state | Created lazily by `policies` (`effective_revision = 1`) on first fetch, heartbeat or bump. No backfill rows; `devices` does not depend on `policies` | R-41 |
| 4 | Audit store | **All** policy history goes in `policy_audit_records`, including the backfill (`SYSTEM` + origin): one chain the child can read (FR-075, XII). Full snapshots of old and new values. `503 CLIENT_ADDRESS_UNAVAILABLE` before any write. The household chain keeps account, child and device changes. `ogk audit verify` covers both chains | R-39, R-40 |
| 5 | Signing | Canonical JSON; Ed25519 with `OGK_POLICY_SIGNING_KEY`; `signing_key_id` from `OGK_POLICY_SIGNING_KEY_ID`. Compiled at most once per revision and cached under a revision guard. `ETag: "rev-<n>"`; `If-None-Match` gives `304`. A key rotation raises every revision. Golden vectors v1.3.1 are reproduced byte for byte | R-42 |
| 6 | WebSocket | `/api/v1/device/ws`, header-only auth, one connection per device (`4409`). A loop-owned registry for a single worker and one replica. `policy.updated` is sent from `on_commit`. `4403` comes from the gateway adapter replacing the US2 no-op (T119, T122). Ping 30 s / pong 20 s; 64 KiB frames; queue of 8, overflow closes with `1011`. Memory is checked at 300 sockets ≤ 64 MiB RSS | R-43 |
| 7 | Heartbeat fallback | Unchanged protocol (60 s, `sync_required`). Bound decided 2026-12-07: WebSocket path within seconds (≤ 60 s); heartbeat-only path **by the first heartbeat after publication plus the fetch** (US3.14, FR-098, SC-015). No contract or constitution change | R-44 |
| 8 | Usage | Per device and local day in the child's time zone; window today − 7 … today + 1, with out-of-window dates dropped silently (contract §6); max-merge. One invalid value gives `422` for the whole heartbeat; the agent drops the entries named in `details[].field` and retries at once, so usage never blocks policy sync. `used_today_sec`, `remaining_today_sec` and `latest_effective_revision` per device; the Dashboard computes the labelled sum | R-45 |
| 9 | Concurrency | `BEGIN IMMEDIATE`; conditional version update gives `409 VERSION_CONFLICT` with `current_version`. Revisions are only ever `+1`, and only for ACTIVE devices. Revoke wins in both commit orders | R-46 |
| 10 | Deployment | nginx WebSocket location with Upgrade/Connection and 120 s timeouts. The **shared header include** keeps the `X-Forwarded-For` overwrite, because a location that sets headers drops the inherited ones. Plus an upgrade rate-limit zone, a migration rehearsal on a VPS-side copy of the backup (acceptance: `ogk audit verify` before and after, household chain counts unchanged, policy chain = the backfill records, 0 breaks on both; an explicit evidence item), and `scripts/vps_smoke_us3.py` (one HTTP connection plus one WebSocket) | R-47 |
| 11 | Tests | RED first per area. Simulated-agent WebSocket transport, usage reporter and one-byte mutation at every position. The 60 s checks use event waits (WebSocket path) and a virtual clock (heartbeat path), with no real sleeps. Race tests with barriers; revision property test; migration tests from 0004 | R-48 |

### Flow: publish and revoke race (revoke wins)

```mermaid
sequenceDiagram
    autonumber
    participant P as Parent (publish)
    participant Q as Parent (revoke)
    participant DB as SQLite (single writer)
    participant GW as device_gateway (loop)
    participant A as Agent
    par serialized by BEGIN IMMEDIATE
        P->>DB: publish: version +1, audit, bump ACTIVE devices
        Q->>DB: revoke: status REVOKED, tokens revoked, audit
    end
    alt revoke committed first
        Note over DB: publish sees REVOKED: no bump, no notification
        DB-)GW: on_commit(revoke): mark revoked, close 4403
    else publish committed first
        DB-)GW: on_commit(publish): policy.updated queued
        DB-)GW: on_commit(revoke): mark revoked, close 4403
        Note over GW,A: sends after the revoke mark are dropped; fetch → 403
    end
```

### Module impact

- **policies**: as in the module catalog, plus:
  - `ChildPolicyInitializer` (implements the households port);
  - lazy `device_policy_state`;
  - the compile cache guard;
  - `latest_revision_for(device)` for heartbeats.
- **device_gateway**:
  - the WebSocket endpoint, registry and `notify_policy_updated`;
  - the `DeviceConnectionTerminator` adapter (binding replaces the US2 no-op);
  - the heartbeat `usage` / `usage_backfill` path.
- **audit**:
  - `AuditContext.system(origin, run_at)` and the `DEVICE` actor (refresh-reuse only without an IP);
  - the child-view policy-history query and route (T333), exposed through `audit/public.py`;
    `policies` never reads `policy_audit_records` directly (import contracts, `.importlinter`);
  - origin columns, household hash version 3, policy hash formula;
  - `verify` covers policy chains.
- **devices**:
  - the refresh-reuse revocation becomes actor `DEVICE` with the IP when known and origin
    `refresh-reuse`;
  - `latest_effective_revision`, `used_today_sec` and `remaining_today_sec` in the `Device`
    response (from the policies and usage read ports).
- **households**: `CreateChild` calls `ChildPolicyInitializer` in its transaction.

### US3 risks

| Risk | Impact | Mitigation |
|---|---|---|
| Heartbeat-only path exceeds 60 s in the worst case (R-44) | Low after the decision | Bound restated in spec (first heartbeat plus fetch); tests assert both paths |
| One invalid usage entry rejects the whole heartbeat (`422`) | High: a buggy agent entry could block policy sync | Contract kept; agent drops the entries named in `details[].field` and retries at once; agent_sim test: invalid entry plus publish still ends on the new version (R-45, R-48) |
| Default limits reach existing children at the backfill (120 / 180 min, 22:00–06:00) | Medium: enrolled children get limits without a parent action | Same profile as new children by decision; visible in the parent's policy view; the parent relaxes it with one publish; release note |
| nginx location drops the inherited `X-Forwarded-For` overwrite | High: spoofable client IP in audit records | Shared header include, config test, smoke check of the audited source IP |
| Migration 0005 rebuilds two audit tables on live data | High: a broken chain or lost triggers | Precondition (policy audit empty), trigger re-creation asserted by the schema-at-head test, rehearsal on a VPS-side backup copy with `ogk audit verify` before and after (counts unchanged, 0 breaks, evidence item), rollback = restore the backup |
| Backfill default drifts from the domain default | Medium: two different v1 profiles | Frozen copy plus a test pinning it to the domain constant at the time of writing |
| WebSocket memory on the 1 GiB VPS | Medium | Bounded queues, 300-socket RSS test, `MemoryMax=600M` unchanged |
| `on_commit` posting from worker threads to the loop | Medium: lost or late notifications | Heartbeat fallback; tests force both race orders |
| Spec and tasks out of sync with the amendment and renumbered US3 scenarios | Medium | Sync Impact Report follow-ups; `/speckit-tasks` regenerates US3 |

## User Story 4 Design Update (2026-12-10)

**Input**:
- spec.md US4 as rewritten and clarified on 2026-12-10 (US4.1 – US4.17, FR-101 – FR-110,
  SC-020 – SC-023);
- Contract Pack v1.3.9.

US1 – US3 decisions are kept; constitution 1.1.0 applies unchanged (no amendment). Details and
alternatives are in research §6e (R-49 – R-57); table notes are in data-model §3.5, §3.9 and §6.
US4.1 – US4.5 are regression of User Story 3: their US3 tests are re-tagged, not duplicated.

### Constitution Check (US4)

| # | Principle | US4 gate | Status |
|---|---|---|---|
| I, II | Clean architecture, modular monolith | Propagation lives in migration 0006 only (no application use case, no new port); `classification` never imports `policies`; migrations import no application code (frozen copies pinned by tests) | **PASS** |
| IV | API-first | No new route or field; contract documentation in v1.3.9; v1.3.10 is additive (one golden vector, two documentation notes) | **PASS** |
| V | Database integrity | Data-only migration, idempotent, tested downgrade; revisions and append-only audit untouched by downgrade | **PASS** |
| VII | Privacy | The dataset holds domain names only; the child view sees only its own devices in `DATASET_CHANGED` records | **PASS** |
| VIII | Policy integrity | Deterministic expansion, signed, revision +1 on every dataset change, exemptions win in the agent's evaluation | **PASS** |
| XII | Audit | Migration change recorded as `SYSTEM` with origin `migration:0006_seed_classification` (1.1.0); administrator editing is deferred with User Story 12 (out of v1) | **PASS** |
| XIII | Test-first | RED first with per-function red markers; no real sleeps (R-57) | **PASS** |
| XIV | Performance | ≤ 1 MiB document, ≤ 1 s compile, 300-document herd within 60 s and +64 MiB RSS | **PASS** (to be measured) |

### Decisions

| # | Area | Decision | Research |
|---|---|---|---|
| 1 | Dataset | `data/classification/v1/domains.json` (version, sorted entries `{domain, category}`) with `PROVENANCE.md` (sources, curator, licence). Hand-curated: ≥ 200 registrable domains, ≥ 20 per classified category, Vietnamese sites in every category where they exist. The project owner reviews the list before release; the `AGE_INAPPROPRIATE` entries are printed separately at the dataset task; no descriptive comments in the file. A version directory is never edited; a new dataset is `v2/` plus a migration | R-49 |
| 2 | Build-time check | A gate test validates the file: valid hostnames (`INVALID_HOSTNAME` rules), registrable (bundled suffix snapshot, offline), no duplicates, one category, never `UNCLASSIFIED`, counts, no exempted resource or parent of one, sorted, provenance present | R-49 |
| 3 | Migration 0006 | Data only. Frozen copy of v1 pinned to the file; `system_revisions.classification` 0 → 1; idempotent by revision guard; propagation in the same transaction | R-50 |
| 4 | Propagation | ACTIVE devices with a state row +1 (one statement); REVOKED, REMOVED and row-less devices unchanged. One `DATASET_CHANGED` record per affected child policy (each child with a raised device): `SYSTEM`, origin `migration:0006_seed_classification` + run time, change summary and per-device revisions; origin verified, not exposed | R-51 |
| 5 | Delivery after restart | No push during the migration (service stopped). After restart every agent gets `sync_required` on its first heartbeat (a WebSocket agent sends it at once on reconnect, agent-sync §9) → fetch; `hello.latest_effective_revision` is informational. Bound (2026-12-10): one heartbeat interval (60 s ± 5 s) from the device's first successful contact after the restart, plus the fetch; the agent resets its backoff and sends a heartbeat at once on every successful (re)connection (Contract Pack v1.4.0); tested with the virtual clock from the worst-case backoff | R-51 |
| 6 | Migrations only (revised 2026-12-10) | User Story 12 is deferred (out of v1), so the dataset changes only by release and migration and the propagation serves migrations only: no `PropagateDatasetChange` use case and no `DatasetChangeListener` binding in US4. Pin tests freeze the dataset copy (to the file) and the hash formula (to the audit module's) | R-51 |
| 7 | Expansion | Every category lists its domains (needed for `UNCLASSIFIED` = BLOCK), sorted, from the dataset version in force; compile once per revision (R-42 cache); maximum document ≤ 1 MiB and ≤ 1 s p95 tested | R-52 |
| 8 | Golden vectors | Done in v1.3.10: `policy-populated-categories`; published vectors pinned. Still a task: the backend compiler reproduces it byte for byte. One new vector with populated categories, additive (Contract Pack v1.3.10); existing vectors unchanged | R-52 |
| 9 | Precedence | Time limits are absolute (2026-12-10, Contract Pack v1.4.0): `EXEMPTION` > `LOCK_COMMAND` > `SCHEDULE_OR_QUOTA` > `ALLOW_RULE` > `BLOCK_RULE` > `CATEGORY_BLOCK` > `DEFAULT_ALLOW`, signed by the server (`PRECEDENCE`) and reflected in the regenerated vectors. The simulated agent evaluates applications and hosts from the signed document and its lock state, reading `precedence`; tests for the US4.15 examples (including bedtime, `LOCK` and an exemption at bedtime) and a property test where exemptions are never blocked and nothing else passes a lock | R-19, R-53 |
| 10 | Exemptions view | `PolicyView.exemptions` (label, purpose) in the parent and child views; removed from `NOT_YET_PRODUCED` (T138) | R-54 |
| 11 | Validation | Codes unchanged (`INVALID_HOSTNAME`, `INVALID_EXE_NAME`, `INVALID_SHA256`, `DUPLICATE`). New: a host whose last label is all digits is refused as `INVALID_HOSTNAME` (IP literals, US4.8) | R-55 |
| 12 | Deployment | 0006 rehearsal on a backup copy (second `EnvironmentFile`, T330 method); `scripts/vps_smoke_us4.py` after the update (one run; revised 2026-12-10); `MemoryCurrent` and database size recorded | R-56 |
| 13 | Tests | RED first, per-function red markers, no real sleeps; migration tests from 0005 with ACTIVE, REVOKED, REMOVED and row-less devices | R-57 |

### Flow: dataset release (migration 0006) → devices

```mermaid
sequenceDiagram
    autonumber
    participant Op as Operator
    participant M as alembic 0006 (service stopped)
    participant DB as SQLite
    participant S as ogk.service
    participant A as Agent (WS)
    participant H as Agent (heartbeat only)
    Op->>M: upgrade head
    M->>DB: insert dataset v1, classification 0 → 1
    M->>DB: ACTIVE devices with state +1, compiled_revision = NULL
    M->>DB: DATASET_CHANGED per affected child policy (SYSTEM, origin)
    Op->>S: start
    A->>S: reconnect (backoff)
    S-->>A: hello {latest_effective_revision = n+1}
    A->>S: heartbeat (at once, agent-sync §9)
    S-->>A: sync_required = true
    A->>S: GET /device/policy → compile once, sign, cache
    H->>S: heartbeat (first after restart)
    S-->>H: sync_required = true
    H->>S: GET /device/policy (cached bytes)
```

### Module impact

- **classification**: the dataset reader for the compiler (snapshot per revision), the lookup
  routes, the dataset-file validation; admin CRUD is deferred with User Story 12.
- **policies**:
  - category expansion in `EffectivePolicyCompiler`;
  - the all-digit last-label check in `hostname_issue`;
  - `PolicyView.exemptions` in parent and child views.
- **audit**: no query change; `DATASET_CHANGED` records are per child and read by `child_id`.
- **device_gateway**: no change (`hello` and the heartbeat's `sync_required` already use the
  device's latest revision).
- **migrations**: `0006_seed_classification` with frozen copies (dataset, hash formula) and
  the propagation statements, which live only there.
- **tests/agent_sim**: precedence evaluator; the reconnect sequence of agent-sync §9 (heartbeat
  at once after `hello`, then fetch on `sync_required`) for the restart delivery test.
- **scripts**: `vps_smoke_us4.py`.

### US4 risks

| Risk | Impact | Mitigation |
|---|---|---|
| Real `AGE_INAPPROPRIATE` and other domain names in the repository; curation errors or licence doubts | Medium | Hand-curated, provenance per group, project-owner approval before release; tests rely on invariants, not on real names |
| Reconnect herd after the restart: every device fetches and compiles at once on one SQLite writer | Medium: 60 s bound and memory on the 1 GiB VPS | Compile once per revision; perf test 300 documents within 60 s and +64 MiB RSS; `MemoryCurrent` recorded in the smoke |
| Worst-case cached documents grow the database (300 × ≤ 1 MiB) | Low | Typical documents are a few KiB; database size recorded in the rehearsal |
| `UNCLASSIFIED` = BLOCK blocks most of the web | Medium: a parent could cut off almost everything | All categories listed (R-52); meaning documented in Contract Pack v1.3.10; Dashboard warns before enabling it; exemptions stay reachable |
| Contract `Hostname` pattern accepts `1.2.3.44` | Low | Validator refuses all-digit last labels (`INVALID_HOSTNAME`, approved 2026-12-10); documented in v1.3.10 |
| Frozen copies drift from the file or the audit formula | Medium | Pin tests (dataset file, hash formula), as for 0005 |
| A later dataset version reclassifies a domain a parent allowed | Low | Allow rules beat category blocks by precedence while use is permitted (FR-108); tested |

## User Story 5 Design Update (2026-12-11)

**Input**:
- spec.md US5 as rewritten and clarified on 2026-12-11 (US5.1 – US5.12, FR-048 – FR-055,
  FR-078 for events, FR-111 – FR-114, SC-024 – SC-026);
- Contract Pack v1.4.0, plus v1.4.1 (values and documentation only, published with this plan).

US1 – US4 decisions are kept; constitution 1.1.0 applies unchanged (no amendment). Details and
alternatives are in research §6f (R-58 – R-66, with R-23, R-24 and R-25 revised); tables in
data-model §3.6.

**Done vs new**

| Reused (no re-implementation) | From |
|---|---|
| Device bearer authentication, 401/403 `DEVICE_REVOKED`, revoke wins inside the write transaction | US2, US3 (publish/revoke race) |
| `FieldCipher` (AES-GCM, AAD per column) and `BlindIndexer` (HMAC-SHA256) | US1 (R-12) |
| `SlidingWindowRateLimiter` keyed by device (as token refresh) | US2 (R-09) |
| `JobRunner` with leases; `SYSTEM` origin rule | US1 (R-07), constitution 1.1.0 |
| Executable-name and hostname checks, bundled suffix list | US4 (FR-101, FR-102, R-55) |
| Body-limit middleware (1 MiB, 413 `PAYLOAD_TOO_LARGE`), request log without bodies | US1 (R-15) |
| nginx shared header include, proxy 429 in the contract format, `limit_req` zones | US3 |
| Second-`EnvironmentFile` rehearsal, smoke-script pattern, perf harness | US3, US4 (T330, R-35) |

New: migration 0007 (`activity_events`, `event_sync_records`), the `activity` module's
ingestion use case and route, the per-event validator, the `retention_activity` job for events,
the events nginx location and its 413 handler, the agent_sim event queue,
`scripts/vps_smoke_us5.py`, Contract Pack v1.4.1.

### Constitution Check (US5)

| # | Principle | US5 gate | Status |
|---|---|---|---|
| I, II | Clean architecture, modular monolith | Ingestion in `activity` (domain validator, application use case, infrastructure repositories, presentation route); `activity` reads device and policy ownership through `devices.public` and `policies.public` only; migration imports no application code | **PASS** |
| IV | API-first | No new route or field: the route and schemas exist in the contract; v1.4.1 adds values and documentation only (rate limits, subject per type, duration rule, the existing `PAYLOAD_TOO_LARGE`) | **PASS** |
| V | Database integrity | CHECKs for type, duration, subject pair; PK dedup; FKs with CASCADE; tested upgrade, idempotence and downgrade | **PASS** |
| VII | Privacy | Seven fields only; subject encrypted with a blind index; no content in logs, errors or responses (sentinel tests); 90-day retention; admins never read events | **PASS** |
| X | Data minimisation | No `event_id`, batch, address or extra key stored with the event; sync metadata separate | **PASS** |
| XII | Audit | Retention runs are `SYSTEM` with origin `job:retention_activity` (a structured log entry per run, counts only); events are not audited state, so no audit record (R-62) | **PASS** (to confirm, see risks) |
| XIII | Test-first | RED first, per-function red markers, no real sleeps (R-66) | **PASS** |
| XIV | Performance | 500-event batch p95 ≤ 0.5 s including encryption and HMAC; one write transaction per batch | **PASS** (to be measured) |

### Decisions

| # | Area | Decision | Research |
|---|---|---|---|
| 1 | Dedup | The contract's `event_id`, unique per device: `event_sync_records` PK `(device_id, event_id)`; looked up for the whole batch before validation, so a known `event_id` is `DUPLICATE` whatever its body; REJECTED events are not recorded | R-23, R-59 |
| 2 | Storage | Migration 0007, DDL only: `activity_events` (seven fields; `subject_enc` AES-GCM + `subject_index` HMAC, both NULL for an empty subject) and `event_sync_records`; indexes `(child_id, ts)`, `(device_id, ts)`, covering `(child_id, type, ts, subject_index, duration_sec)`, `(ts)` | R-58 |
| 3 | Reports (Story 11) | Group and rank by `subject_index` in the database; decrypt only the shown rows | R-25 |
| 4 | Pipeline | auth → rate limit → size (413) → envelope (422) → dedup → per-event checks in a fixed order → one `BEGIN IMMEDIATE` transaction with an in-transaction device status read → response after commit, by `event_id` | R-59 |
| 5 | Subject and duration | Subject by type (executable name per FR-101, registrable domain per FR-102, or empty); `duration_sec` non-zero only for `app_stop` | R-24 (revised) |
| 6 | No content | Request log without bodies; fixed error messages; content-free per-event results; the event route re-raises unexpected errors without their message; sentinel searches of logs, database file and responses | R-60 |
| 7 | Rate limits | App: 30 batches per device per 10 min → 429 with `Retry-After`. nginx: `ogk_events_rate` 60 r/min per address, burst 120, on `= /api/v1/device/event-batches`, inheriting the shared header include; an `error_page 413` location answers in the contract format | R-61 |
| 8 | Size above 1 MiB | The body-limit middleware (or the proxy) answers 413 `PAYLOAD_TOO_LARGE`; documented in v1.4.1; agent action unchanged | R-59, R-61 |
| 9 | Retention | `retention_activity` built now for events and sync records (1 h, chunks of 1 000, lease); daily usage and tombstones join in Story 8 | R-62 |
| 10 | Performance | Perf test: 100 batches of 500 events, p95 ≤ 0.5 s, RSS ≤ +32 MiB, bytes per event reported | R-63 |
| 11 | Simulated agent | Event queue with stable `event_id`s, thresholds, split on 413, lost-response retry, backoff on 429/503 | R-64 |
| 12 | Deployment | 0007 rehearsal (second `EnvironmentFile`), nginx site with the events location, `vps_smoke_us5.py`, sentinel check of the service log, `MemoryCurrent` and database size | R-65 |
| 13 | Tests | RED first, per-function red markers, no real sleeps | R-66 |
| 14 | Retention record (approved 2026-12-11) | One structured log entry per retention or purge run (job name, run time, counts, no content); Constitution XII's `SYSTEM` record applies to audited state, which events and usage are not | R-67 |
| 15 | Device purge (approved 2026-12-11) | A US5 task: the purge deletes a due device's daily usage, events and sync records with it, so REVOKED and REMOVED devices are purged after 90 days as PRIVACY.md promises (pre-existing gap since US3) | R-68 |
| 16 | Disk | ≈ 1 KiB per event (≈ 50 MiB per device at the TA-01 bound); the 24 GB droplet disk (19 GB free) holds about 40 devices with the backups on it (vps.md "Disk budget", corrected 2026-12-13); `df` and the database size are checked in the US5 rehearsal, update and smoke | R-58, R-65 |

### Flow: event batch upload

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent
    participant N as nginx
    participant R as Route (activity)
    participant U as IngestEventBatch
    participant DB as SQLite
    A->>N: POST /device/event-batches (≤ 1 MiB)
    N->>R: limit_req 60/min burst 120; X-Forwarded-For overwritten
    R->>R: device token; 30 per 10 min per device (429)
    R->>R: ≤ 512 KiB, ≤ 500 events (413); envelope, unique event_ids (422)
    R->>U: batch (no content in logs)
    U->>DB: SELECT event_sync_records WHERE device_id AND event_id IN (…)
    U->>U: DUPLICATE for hits; per-event checks for the rest
    U->>DB: BEGIN IMMEDIATE; device still ACTIVE? (else rollback, 403)
    U->>DB: INSERT events (subject_enc, subject_index) + sync records; COMMIT
    U-->>R: outcomes by event_id
    R-->>A: 200 {batch_id, summary, results}
```

### Module impact

- **activity** (new content in an existing empty module): domain (`EventEnvelope`, per-event
  validator, reasons), application (`IngestEventBatch`, `RetainActivity`), infrastructure
  (`activity_events` and `event_sync_records` models and repositories using `FieldCipher` and
  `BlindIndexer`), presentation (the route with its own body reading and error bodies).
- **devices**, **policies**: a read-only query in `public.py` each (device owner and status;
  "is this policy the child's or the device's"), if not already exposed.
- **platform**: none expected (cipher, indexer, rate limiter, job runner, middleware reused).
- **migrations**: `0007_activity_events`.
- **deploy/vps**: the events `limit_req_zone` and location, the 413 `error_page` location.
- **tests/agent_sim**: event queue; **scripts**: `vps_smoke_us5.py`.
- **PRIVACY.md**: `activity_events` and `event_sync_records` rows, 90 days in the retention table.

### US5 risks

| Risk | Impact | Mitigation |
|---|---|---|
| Content leaks through an exception message, a library error or a debug log | High (Constitution VII) | No pydantic messages on this route; unexpected errors re-raised without their message; sentinel searches of logs at every level, the database file and responses (R-60) |
| Database growth: ≈ 1 KiB per event, ≈ 50 MiB per device at the TA-01 bound | Medium on a small VPS disk (≈ 15 GiB at 300 devices) | Retention every hour; size recorded in the rehearsal and smoke; bytes per event measured in the perf test |
| Single SQLite writer: a 500-event batch holds the write lock | Medium: heartbeats and policy writes wait | One short transaction; p95 ≤ 0.5 s measured; busy → 503 `DATABASE_BUSY` (retryable) |
| Blind index reveals equal subjects (frequency) to a database reader without keys; with the index key, a dictionary of domains can be tested | Low–Medium | Keys outside the database (R-12); domain-separated index; documented limitation |
| Retention runs leave no audit record, only a structured log entry | Low | Approved 2026-12-11: Constitution XII's rule covers audited state (R-67) |
| REVOKED or REMOVED devices with usage rows are never purged (pre-existing since US3) | Medium: breaks the 90-day promise in PRIVACY.md | Fixed in US5: the purge deletes the device's usage, events and sync records (R-68) |
| The 24 GB droplet disk fills | Medium: ≈ 400 MiB per device with 8 daily backups on the same disk, so about 40 devices fit in the 19 GB free; the TA-01 bound needs a larger disk or a backup volume | `df` and database size in the rehearsal, update and smoke; storage estimate in vps.md |
| 413 above 1 MiB carries `PAYLOAD_TOO_LARGE` (or the proxy's) instead of `BATCH_TOO_LARGE` | Low | Documented in v1.4.1; same agent action; nginx 413 in the contract format |
| Agents behind one address share the nginx limit | Low | 60/min with burst 120 is far above a household's normal rate (every 5 min per device) |

## User Story 6 Design Update (2026-12-13)

**Input**:
- spec.md US6 as rewritten and clarified on 2026-12-13 (US6.1 – US6.20, FR-056 – FR-062,
  FR-078 for commands, FR-115 – FR-121, SC-004 as revised, SC-027 – SC-029);
- Contract Pack v1.5.0 (additive, parent routes only: 429 and 503 on `issueCommand`, 10 commands
  per device per minute, no grant cap). No further contract change is needed.

US1 – US5 decisions are kept; constitution 1.1.0 applies unchanged (no amendment; D-1 unchanged).
Details and alternatives are in research §6g (R-69 – R-80, refining R-22); tables in
data-model §3.7.

**Done vs new**

| Reused (no re-implementation) | Where | From |
|---|---|---|
| WebSocket endpoint and `ConnectionRegistry`: one socket per device, outbox, `post`/`notify` from any thread, `4403` on revoke | `src/ogk/modules/device_gateway/presentation/ws.py`, `src/ogk/modules/device_gateway/registry.py` | US3 |
| REST heartbeat with the `commands` list (empty until now) | `src/ogk/modules/device_gateway/presentation/rest_fallback.py`, `application/heartbeat.py` | US3 |
| `Idempotency-Key` persisted on the created row | `src/ogk/platform/web/idempotency.py` | US1 (R-31) |
| `SlidingWindowRateLimiter` per device, 429 with `Retry-After` | `src/ogk/platform/ratelimit.py` | US2, US5 |
| Audit with the client IP; 503 without it | `src/ogk/platform/web/request_context.py`, `src/ogk/modules/audit/application/recorder.py` | US1 |
| `JobRunner` with leases, `SYSTEM` origin, one log entry per retention run | `src/ogk/platform/jobs.py`, `src/ogk/modules/activity/application/retention.py` | US1, US5 (R-62, R-67) |
| `devices.command_seq`, `DeviceDirectory` | `migrations/versions/0003_devices.py`, `src/ogk/modules/devices/infrastructure/directory.py` | US2 |
| Device read model with `remaining_today_sec`; the child's time zone | `src/ogk/modules/devices/application/manage_devices.py` (T318), `src/ogk/modules/households/public.py` | US3 |
| Lifecycle and purge ports | `src/ogk/modules/devices/application/ports.py` | US2, US5 (R-68) |
| Simulated agent and precedence evaluator | `tests/agent_sim/client.py`, `state.py`, `enforcement.py` | US3, US4 |
| Smoke script with a WebSocket | `scripts/vps_smoke_us3.py` | US3 |

New: `src/ogk/modules/commands/` (domain state machine, use cases, repository, routes,
adapters), migration `0008_commands` (with the household-audit rebuild for `COMMAND_ISSUED`), the
jobs `expire_commands` and `retention_operational`, `scripts/vps_smoke_us6.py`, and three small
extensions of existing code: a "written" callback on registry outbox entries, the
new in-transaction `DeviceDeactivationStep` port (the existing after-commit ports unchanged), and a `GrantedTimeReader` port for the
device read model.

### Constitution Check (US6)

| # | Principle | US6 gate | Status |
|---|---|---|---|
| I, II | Clean architecture, modular monolith | All command logic in `commands`; it reads devices and children through `devices.public` / `households.public`; `devices` learns about grants and command closure only through its own ports (no cycle); the gateway calls `commands.public` | **PASS** |
| IV | API-first | Routes, schemas, messages and statuses exactly as Contract Pack v1.5.0; no new field or route | **PASS** |
| V | Database integrity | CHECKs for type, status, origin, grant pair, failure code, `closed_origin`; UQ `(device_id, seq)`; FKs; conditional updates; tested upgrade, idempotence and downgrade, incl. the audit rebuild keeping the chain | **PASS** |
| VII | Privacy | Failure codes only, no agent text; nothing sent to the device or child view names the parent or the address; admins cannot reach commands | **PASS** |
| VIII | Atomicity | Issue = sequence + supersession + insert + audit in one transaction; revoke closes open commands in its own transaction | **PASS** |
| XII | Audit | `COMMAND_ISSUED` with actor `PARENT` and client IP (503 without it); jobs `expire_commands` and `retention_operational` are `SYSTEM` with their origin and a log entry (R-67); command status changes are operational, not audited state | **PASS** (reading of R-67 extended to command rows, see risks) |
| XIII | Test-first | RED first with red markers; no real sleeps; property test of the state machine | **PASS** |
| XIV | Performance | p95 ≤ 5 s per type over 20 trials (SC-004) with the simulator and on the VPS; memory impact < 1 MiB on the single worker (peak ~158 MiB after US5) | **PASS** (to be measured) |
| D-1 | `ogk.policy/1` | Unchanged: no policy document change | **PASS** |

### Decisions

| # | Area | Decision | Research |
|---|---|---|---|
| 1 | Storage | `remote_commands` with `closed_origin` (`SUPERSEDED`, `EXPIRY`, `DEVICE_REVOKED`, `DEVICE_REMOVED`) and `completed_at` for every terminal status; partial indexes for open commands by `(device_id, seq)` and by `expires_at`; `(completed_at)` for retention | R-69 |
| 2 | Sequence | `devices.command_seq + 1 … WHERE status = 'ACTIVE' RETURNING` inside the issuing `BEGIN IMMEDIATE`; never reused after retention | R-69 |
| 3 | Supersession | Same transaction; every open `LOCK`/`UNLOCK` of the device; `command.cancelled SUPERSEDED` after commit (best effort); grants untouched | R-70 |
| 4 | Delivery | Push after commit; every open command not yet acknowledged (`PENDING`, `DELIVERED`) re-sent in `seq` order after each `hello` (6 at a time, more after ack/result/heartbeat) and listed in every REST heartbeat until acknowledged or closed, so a lost response never loses a command (clarified 2026-12-13) | R-71 |
| 5 | `DELIVERED` | WebSocket: when the frame was written to the socket (writer callback, conditional update); REST: in the heartbeat transaction before the response | R-71 |
| 6 | Transitions | One domain function; conditional updates; repeats no-ops; result for `EXPIRED` → `LATE_COMMAND_RESULT`; failure codes only | R-72 |
| 7 | Expiry | Fixed at issue (10 min; next local midnight in the child's time zone); lazy check on every read and use; job `expire_commands` every 10 s, log entry only when rows changed | R-73 |
| 8 | Grants | Executed grants of the child's current local date (by creation) added to `remaining_today_sec` through a `devices` port; no cap; schedule never relaxed | R-74 |
| 9 | Audit | `COMMAND_ISSUED` household record (parent, IP, `{command_id, type}`); 0008 rebuilds `household_audit_records` for the new action | R-75 |
| 10 | Revoke / remove | New in-transaction `DeviceDeactivationStep` port (existing after-commit ports unchanged) → open commands `EXPIRED` with `closed_origin` `DEVICE_REVOKED` / `DEVICE_REMOVED`; the `4403` close stays after commit; existing revoke/remove tests unchanged; a failed revoke leaves commands open and the socket untouched (clarified 2026-12-13) | R-76 |
| 11 | Rate limit | In memory, 10 per device per 60 s, 429 with `Retry-After`; restart clears it | R-77 |
| 12 | Retention and purge | `retention_operational` (24 h) with the US5 pattern deletes terminal commands after 90 days; a `DeviceDataEraser` for the purge | R-78 |
| 13 | Latency | Perf test (`tests/perf/test_command_latency.py`, T170): 20 trials per type, p95 ≤ 5 s, evidence JSON; VPS smoke: three agents round-robin, 20 trials each | R-79 |
| 14 | Deployment and tests | 0008 rehearsal incl. the audit-chain check; no nginx change; test strategy | R-80 |

### Flow: issue, deliver, execute

```mermaid
sequenceDiagram
    autonumber
    participant P as Parent (Dashboard)
    participant R as Route (commands)
    participant U as IssueCommand
    participant DB as SQLite
    participant G as Gateway (registry)
    participant A as Agent
    P->>R: POST /devices/{id}/commands {type} (+ Idempotency-Key)
    R->>R: session, CSRF, client IP (503); owner (404); 10/min (429)
    R->>U: issue
    U->>DB: BEGIN IMMEDIATE; command_seq+1 WHERE ACTIVE (else 409)
    U->>DB: supersede open LOCK/UNLOCK; INSERT PENDING; COMMAND_ISSUED audit; COMMIT
    U-->>R: command (PENDING)
    R-->>P: 201
    U->>G: on_commit: command.deliver (+ command.cancelled for superseded)
    G-->>A: command.deliver (frame written → DELIVERED)
    A-->>G: command.ack → ACKNOWLEDGED
    A-->>G: command.result EXECUTED → EXECUTED
    P->>R: GET /commands/{id} → EXECUTED
```

### Module impact

- **commands** (new content in an existing empty module): domain (`Command`, `transition`,
  expiry instants), application (`IssueCommand`, `ListCommands`, `GetCommand`,
  `AcknowledgeCommand`, `ReportResult`, `OpenCommandsFor`, `MarkDelivered`, `ExpireCommands`,
  `RetainCommands`), infrastructure (`remote_commands` model and repository; adapters for the
  `DeviceDeactivationStep` port, the purge eraser and the grants port), presentation (the three parent routes
  and the two device routes).
- **devices**: `allocate_command_seq` in `public.py`; a new `DeviceDeactivationStep` port
  called inside the revoke, remove and refresh-reuse transactions (with `uow` and origin);
  `DeviceLifecycleListener` and `DeviceConnectionTerminator` unchanged (after commit);
  `GrantedTimeReader` port used by the read model.
- **device_gateway**: `command.ack` / `command.result` handled; deliveries after `hello`, after
  issue and on heartbeat; the registry's written-callback; the REST heartbeat fills `commands`.
- **audit**: `COMMAND_ISSUED` action; `LATE_COMMAND_RESULT` security event.
- **platform**: none (rate limiter, jobs, idempotency reused).
- **migrations**: `0008_commands`. **deploy/vps**: none. **scripts**: `vps_smoke_us6.py`.
- **PRIVACY.md**: the `remote_commands` row (90 days after a terminal status).

### US6 risks

| Risk | Impact | Mitigation |
|---|---|---|
| The household-audit rebuild in 0008 breaks the hash chain or drops triggers | High (Constitution XII) | Same rebuild pattern as 0003 / 0005; the migration test verifies the chain and triggers after upgrade and downgrade; rehearsal on a VPS backup copy checks both chains with 0 breaks |
| Many open grants on reconnect fill the 8-frame outbox | Low–Medium: a closed socket (1011) and a reconnect | At most 6 posted at a time, the rest after acks or the next heartbeat; the REST heartbeat lists up to 50 |
| `DELIVERED` marked late because the callback write waits for the single writer | Low | The mark is a conditional update; an ack or result that arrives first wins; status reads never show `EXECUTED` early |
| Command status changes are not audit records (only the issue is) | Low | Reading of R-67 extended to command rows (operational records); to confirm with the project owner at plan approval |
| Rate limiter in memory resets on restart | Low | At most 10 more commands per device in that minute (R-77) |
| SC-004 measured with an instant simulated execution | Medium until the real agent | The VPS smoke measures the network path; the real-agent run remains the external validation |
| A late result after the lazy expiry | Low | Answered `EXPIRED`, `LATE_COMMAND_RESULT` recorded, nothing applied |

## User Story 7 Design Update (2026-12-13)

**Input**:
- spec.md US7 as rewritten and clarified on 2026-12-13 (US7.1 – US7.10, FR-073a read access
  out of scope, FR-074 – FR-077, FR-122 – FR-125, SC-030 – SC-032);
- Contract Pack v1.6.0 (child view only: `source_ip` is shown as the parent sees it; no schema
  change). The parent route `listPolicyHistory` exists since v1.0.0. No further contract change
  is needed; `PolicyAuditRecord` gets **no** `origin` field (decided 2026-12-13: `actor_role`
  `SYSTEM` is enough).

US1 – US6 decisions are kept; constitution 1.1.0 applies unchanged (no amendment; D-1
unchanged). Details and alternatives are in research §6h (R-81 – R-87); tables in data-model
§3.9 and §5.

**Done vs new**

| Reused (no re-implementation) | Where | From |
|---|---|---|
| `policy_audit_records`: writer, hash chain, triggers (`policy_audit_records_no_update`, `_no_delete` only while the owner is `PURGING`), `ogk audit verify` | `src/ogk/modules/audit/application/recorder.py`, `infrastructure/store.py`, `migrations/versions/0005_policies.py`, `src/ogk/cli.py` | US3 |
| Child history query and read model (newest first by `seq`, keyset cursor, snapshot mapping incl. the `OVERRIDE_REMOVED` `new_value` null) | `src/ogk/modules/audit/application/policy_history.py` (`ChildPolicyHistory`), `infrastructure/store.py:112` (`child_policy_history`) | US3 (T333) |
| Child-view route and the `PolicyAuditRecord` / `PolicyAuditPage` response models | `src/ogk/modules/audit/presentation/child_view.py` | US3 |
| IP encryption with per-table AAD (`POLICY_IP_AAD`, `SECURITY_IP_AAD`) and `_dec` | `src/ogk/modules/audit/infrastructure/store.py:27–42`, `src/ogk/platform/security/cipher.py` | US1, US3 |
| Cursor codec, `Limit` (1–100, default 50), `InvalidCursor` 400 | `src/ogk/platform/web/pagination.py` | US1 |
| Identity boundaries: parent session + child ownership (404), admin 403, child-view token 401 on parent routes | `src/ogk/platform/web/auth_guards.py`, `src/ogk/modules/households/public.py` | US1, US2 |
| `security_events` table (no CHECK on `type`), its retention-window and pseudonymize-only triggers, `record_security_event` | `migrations/versions/0001_identity_audit.py:41–50` (re-created in `0003_devices.py:71–80`), `src/ogk/modules/audit/infrastructure/models.py:201`, `application/recorder.py:250` | US1, US2 |
| Security-event writers: `LOGIN_FAILED`, `ACCOUNT_LOCKED`, `LOGIN_SUCCEEDED`, `LOGOUT`, `PASSWORD_CHANGED`, `PASSWORD_CHANGE_FAILED`, `RATE_LIMITED`, enrollment outcomes, `DEVICE_REFRESH_REUSE`, `LATE_COMMAND_RESULT` | `identity/application/auth.py`, `context.py:38`, `devices/application/enroll_device.py:129,149`, `tokens.py:271`, `commands/application/device_events.py:51` | US1, US2, US6 |
| Device revoke and removal transaction (`change_device`, household audit, in-transaction deactivation step) | `src/ogk/modules/devices/application/manage_devices.py:143–235` | US2, US6 |
| Retention-job pattern: chunked delete, `CancelToken` checked before each chunk, one `SYSTEM` log entry with origin | `src/ogk/modules/commands/application/retention.py`, `src/ogk/modules/activity/application/retention.py` | US5, US6 (R-67, R-78) |
| `JobRunner` with leases and the bounded shutdown wait | `src/ogk/platform/jobs.py`, job registration in `src/ogk/bootstrap.py:420–456` | US1, US6 (PR #24) |
| Log-privacy test pattern with sentinels | `tests/unit/platform/test_log_privacy.py` | US1 |

New: the parent route `GET /children/{child_id}/policy-history` sharing one history use case and
one record mapper with the child view (FR-122, FR-123); `source_ip` decrypted for both readers;
`DEVICE_REVOKED` and `DEVICE_REMOVED` security events in the parent's revoke and removal
transactions (FR-124); the `retention_security` job (FR-125); a guard test that no job deletes
policy audit records (SC-031); a sentinel test for security events (SC-032). **No migration**
(R-83): the planned US8 migration keeps the number `0009_privacy`.

### Constitution Check (US7)

| # | Principle | US7 gate | Status |
|---|---|---|---|
| I, II | Clean architecture, modular monolith | History and retention stay in `audit`; `audit` reads child ownership and device membership through `households.public` / `devices.public`; `devices` writes security events through the existing `ctx.audit` port | **PASS** |
| IV | API-first | Routes and fields exactly as Contract Pack v1.6.0; no new field (no `origin`), no new route | **PASS** |
| V | Database integrity | No schema change; the retention delete states the trigger's own window, so a chunk never aborts; triggers unchanged | **PASS** |
| VII | Privacy | The child sees the parent's address (brief F4 + NT5, v1.6.0); `SYSTEM` records none; security events never reach the child view and hold no secret or unknown e-mail (SC-032); PRIVACY.md updated in tasks | **PASS** (approved change of G-4) |
| VIII | Atomicity | The revoke/remove security event is written in the same transaction as the status change and its household record | **PASS** |
| XII | Audit | Children review the history (child view); policy audit records are never deleted by a job (SC-031); `retention_security` is `SYSTEM` with origin `job:retention_security` and one log entry; security events stay separate from audit and activity | **PASS** |
| XIII | Test-first | RED first with `red(story="US7", task=…)`; existing tests changed only where approved (below) | **PASS** |
| XIV | Performance | Read routes page at most 100 records; retention chunks of 1 000 rows; memory impact below 1 MiB at rest (peak ~168 MiB after US6) | **PASS** (to be measured) |
| D-1 | `ogk.policy/1` | Unchanged | **PASS** |

The interpretation recorded under the first Constitution Check ("The child view redacts the
parent's source IP in policy history (G-4)") is **superseded** by Contract Pack v1.6.0; its text
is edited in tasks (list below).

### Decisions

| # | Area | Decision | Research |
|---|---|---|---|
| a | Parent route | `GET /children/{child_id}/policy-history`: child of this parent (404 otherwise, also for a deleted child), optional `device_id` that is this child's device in any status, or one that appears in this child's records after a purge (404 otherwise); same query as the child view (`parent_id`, `child_id`, optional `device_id`, `seq < cursor`, `ORDER BY seq DESC`, `limit + 1`); one use case `PolicyHistory.page` and one mapper for both routes | R-81 |
| b | `source_ip` | Decrypted (`POLICY_IP_AAD`) for both readers; `SYSTEM` records null; only difference kept: the child view nulls `actor_user_id` of `ADMIN` records (none exist in v1) | R-82 |
| c | FR-124 | `DEVICE_REVOKED` / `DEVICE_REMOVED` security events (parent id, device id, client IP, reason `PARENT`) inside `change_device`; `type` has no CHECK → **no migration**; 0009 stays `0009_privacy` | R-83 |
| d | FR-125 | Job `retention_security`, every 24 h, deletes `security_events` with `occurred_at` before both the clock's `now − 365 d` and the trigger's own window, 1 000 rows per transaction, token checked before each chunk; worst case after `stop()`: one chunk | R-84 |
| e | No policy-audit deletion | The `_no_delete` trigger plus a guard test that runs every registered job on aged data and asserts the policy-audit count and chain unchanged, and fails if a new job is registered without being added to it | R-85 |
| f | SC-032 | Sentinel password, token, cookie and unknown e-mail driven through every security-event writer; no sentinel in any `security_events` column (IP decrypted) or in the captured logs | R-86 |
| — | Deployment, memory, tests, approved edits | No rehearsal needed (no migration); update; smokes incl. US3 (fixed) and a US7 smoke; approved changes listed below | R-87 |

### Flow: one history, two readers

```mermaid
sequenceDiagram
    autonumber
    participant P as Parent (Dashboard)
    participant C as Child view (Tray UI)
    participant R as Routes (audit)
    participant H as PolicyHistory.page
    participant DB as SQLite
    P->>R: GET /children/{child_id}/policy-history?device_id&limit&cursor
    R->>R: session; child is this parent's (404); device is this child's (404)
    C->>R: GET /child-view/policy-history?limit&cursor
    R->>R: child-view token decides parent and child
    R->>H: page(parent_id, child_id, device_id?, before_seq, limit)
    H->>DB: policy_audit_records WHERE parent, child [, device] AND seq < s ORDER BY seq DESC LIMIT n+1
    H-->>R: entries (source_ip decrypted; SYSTEM → null)
    R-->>P: PolicyAuditPage (to_record(entry, viewer=PARENT))
    R-->>C: PolicyAuditPage (to_record(entry, viewer=CHILD): ADMIN actor id null)
```

### Module impact

- **audit**: `PolicyHistory` replaces `ChildPolicyHistory` (one query with an optional device
  filter; `source_ip` decrypted); one `to_record` mapper; the new parent route module
  `presentation/policy_history.py`; `RetainSecurityEvents` and the store method
  `delete_security_events_before(cutoff, chunk)`.
- **devices**: `change_device` records `DEVICE_REVOKED` / `DEVICE_REMOVED` through
  `ctx.audit.record_security_event` (the refresh-reuse auto-revocation keeps its single
  `DEVICE_REFRESH_REUSE` event); `devices.public` gains `child_has_device(parent_id, child_id,
  device_id)` (any status).
- **households**: none (the existing child-ownership lookup is reused).
- **bootstrap**: registers the parent route and `retention_security`.
- **migrations**: none. **deploy/vps**: none. **scripts**: `vps_smoke_us7.py`, and the fixed
  US3 smoke check.

### Approved changes to existing artifacts (edited in tasks / implement, not in this plan)

| Artifact | Change |
|---|---|
| `data-model.md:731` ("Child view (P-1, G-4): `source_ip` is redacted") | The child view shows `source_ip` as the parent sees it (v1.6.0); `ADMIN` actor id stays null |
| `data-model.md` §5 row "Policy versions and policy audit" ("source IP redacted, G-4") | Viewers: parent and child, both with the source address |
| `research.md:1150–1152` and §9 row G-4 | Superseded by Contract Pack v1.6.0 (spec FR-123) |
| `plan.md:120` (interpretation G-4) and `plan.md:533` (matrix: "self (IP redacted)") | Superseded; matrix "✔ self (with IP)" |
| tasks.md: the G-4 row of the requirement matrix and the US12 tasks T233 / T234 | Done in the `tasks(us7)` commit (2026-12-13) |
| `PRIVACY.md`, the two `policy_audit_records` rows | The child view shows the parent's source address; who can see it: the parent and the child |
| `tests/api/policies/test_child_view_policy_minimal.py:7,140` | Expect the request IP on parent records and null only on `SYSTEM` records |
| `tests/acceptance/test_q05_q07_policies.py:568` | Same rule |
| `scripts/vps_smoke_us3.py:20,244`, `tests/sim_agent/test_vps_smoke_us3.py:49`, `docs/deployment/vps.md:609` | "every source address empty" → "every parent change shows a source address, every `SYSTEM` record none" (the next US3 smoke must not fail) |
| `docs/deployment/vps.md` (new items from the 2026-12-13 maintenance) | (1) SSH hardening: `/etc/ssh/sshd_config.d/01-ogk-hardening.conf` with `PermitRootLogin no` (the name sorts before `50-cloud-init.conf`, so its value wins); check with `sshd -T` and a second session before closing the first. (2) Release retention: keep only the current and previous release in `/opt/ogk/releases`, delete older ones by explicit name |
| `quickstart.md` Q12 and Q17a | Updated in this plan (validation guide) |

### US7 risks

| Risk | Impact | Mitigation |
|---|---|---|
| The child now sees the parent's IP address (privacy change) | Medium: the parent may not expect it | Decided by brief F4 + NT5; Contract Pack v1.6.0; PRIVACY.md updated; the consent text wording is checked by its owner (spec Assumption); Tray UI and Dashboard teams told after deploy |
| The retention delete hits the trigger when the app clock runs ahead of SQLite's `now` (virtual clocks in tests, a skewed host) | Medium: the chunk aborts, the job logs an error | The delete states the trigger's own window as a second condition (R-84); tests seed rows relative to the real time |
| A future job deletes policy audit records | High (Constitution XII) | Trigger allows deletes only while purging; the guard test enumerates registered jobs (R-85) |
| Large policy snapshots make a history page heavy (2 snapshots × up to 100 records) | Low–Medium: memory spike on one request | Existing `Limit` maximum of 100 kept; measured in the US7 smoke (MemoryPeak); a smaller page is a client choice |
| Device filter for a purged device | Low | Accepted when the device appears in that child's records (R-81) |
| US3 smoke fails after deploy until updated | Medium | Changed with US7 before the deploy (approved list) |

## User Story 8 Design Update (2026-12-14)

**Input**:
- spec.md US8 as rewritten and clarified on 2026-12-14 (US8.1 – US8.15, FR-078 – FR-083,
  FR-126 – FR-132, SC-033 – SC-036; FR-127 revised in this plan: the deletion day's usage is
  accepted only while that date is still today);
- Contract Pack v1.7.0 (parent routes only: 503 on `requestActivityDeletion`; wording: the
  `/health/ready` journal replay, the heartbeat example, the agent-sync §6 usage rule). No
  further contract change is needed.

US1 – US7 decisions are kept, except where R-26 and R-32 are revised (marked there);
constitution 1.1.0 applies unchanged (no amendment; D-1 unchanged). Details and alternatives are in
research §6i (R-88 – R-97); tables in data-model §3.10 and §5.

**Done vs new**

| Reused (no re-implementation) | Where | From |
|---|---|---|
| `DELETION_PENDING` status and 403 `DEVICE_DELETION_PENDING` on every device route except token refresh (heartbeats and deletion instructions for such a device are new: `require_device` passes no `allow_deletion_pending` today; T267) | `src/ogk/modules/devices/domain/lifecycle.py`, `devices/application/authenticate.py`, `devices/application/tokens.py`, `policies/application/signed_policy.py`, `devices/infrastructure/directory.py` (a deleted child's device is missing for parents) | US2, US3 |
| `children.deleted_at` (unused until now) | `src/ogk/modules/households/infrastructure/models.py` | US1 (0002) |
| `CHILD_DELETED` action with its identifiers-only guard; child-profile fields only as `"[changed]"` | `src/ogk/modules/audit/application/recorder.py` (`record_household_change`), `audit/domain/records.py` (`protected_values_only_marked`) | US1, US2 |
| `DISCARDED` `DELETED_RANGE` reason value | `src/ogk/modules/activity/domain/events.py` | US5 |
| Heartbeat `deletion_instructions` field (always empty until now) | `src/ogk/modules/device_gateway/presentation/rest_fallback.py` | US3 |
| WebSocket registry and outbox with the *written* callback; redelivery after `hello` and in every REST heartbeat until settled; `deletion.confirm` already parsed (`NOT_YET`) | `src/ogk/modules/device_gateway/registry.py`, `presentation/ws.py` (`_top_up`), `application/heartbeat.py`, `application/commands.py` | US3, US6 (R-71) |
| `Idempotency-Key` persisted on the created row | `src/ogk/platform/web/idempotency.py` | US1 (R-31) |
| Audit with the client IP; 503 `CLIENT_ADDRESS_UNAVAILABLE` without it | `src/ogk/platform/web/request_context.py`, `audit/application/recorder.py` | US1 |
| Retention pattern: chunks of 1 000, `CancelToken` before each chunk, one `SYSTEM` log entry; bounded shutdown wait | `src/ogk/modules/activity/application/retention.py`, `commands/application/retention.py`, `audit/application/security_retention.py`, `src/ogk/platform/jobs.py` | US5 – US7 |
| `JobRunner` with `job_leases`, job registration | `src/ogk/platform/jobs.py`, `src/ogk/bootstrap.py` | US1, US6 |
| Device ports: in-transaction `DeviceDeactivationStep`, `DeviceReferenceChecker`, `DeviceDataEraser`; device purge | `src/ogk/modules/devices/application/ports.py`, `devices/application/purge.py` | US5, US6 |
| Event ingestion in one unit of work, sync records kept (`DUPLICATE`), retention check | `src/ogk/modules/activity/application/ingest.py`, `activity/domain/events.py` | US5 |
| Usage writes (maximum, date window today − 7 … today + 1) | `src/ogk/modules/devices/application/record_heartbeat.py`, `devices/infrastructure/usage.py` | US3 |
| Startup checks in the lifespan (`StartupRefused`), readiness | `src/ogk/main.py`, `src/ogk/platform/health.py` | US1 |
| Household audit rebuild pattern (rows, order, hashes, triggers kept) | `migrations/versions/0008_commands.py` | US6 |
| Simulated agent with local tombstones; smoke scripts with a WebSocket | `tests/agent_sim/client.py`, `tests/agent_sim/state.py`, `scripts/vps_smoke_us6.py` | US3 – US7 |
| Backups (online copy, integrity check, 7 days) and the systemd unit (`UMask=0077`, `ReadWritePaths=/var/lib/ogk`) | `deploy/vps/ogk-backup.sh`, `deploy/vps/ogk.service` | US1 |

New: the `privacy` module (today an empty skeleton: `src/ogk/modules/privacy/`) with the
request and child-deletion use cases, routes, repositories, the journal, the start-up replay and
four jobs (`privacy_deletions`, `revoke_deleted_child_devices`, `purge_deleted_children`, `retention_privacy`);
migration `0009_privacy` (three tables, `deletion_journal_state`, the household-audit rebuild);
small extensions: tombstone ports in `activity` (ingestion) and `devices` (heartbeat usage), the
gateway's instruction delivery and confirmation, `retention_activity` (usage) and a fourth job
`retention_privacy` (tombstones, requests, journal pruning), the readiness flag, the CLI `ogk privacy
journal-status`, `OwnerScope` children queries with `deleted_at IS NULL`, the PRIVACY.md test,
`scripts/vps_smoke_us8.py`, and vps.md (backup, restore, rollback).

### Constitution Check (US8)

| # | Principle | US8 gate | Status |
|---|---|---|---|
| I, II | Clean architecture, modular monolith | All deletion logic in `privacy` (layer 6), which calls the lower `households`, `policies` and `devices` through `public.py` and reaches `activity` (layer 7) and `commands` (same layer) only through eraser ports it defines, bound in `bootstrap`; `activity` and `device_gateway` read `privacy.public` (higher layers); `devices` reads tombstones through its own port; `.importlinter` layers unchanged (R-33) | **PASS** |
| IV | API-first | Routes, schemas, statuses and messages exactly as Contract Pack v1.7.0; no new field or route | **PASS** |
| V | Database integrity | CHECKs for scope, statuses, time pairs, ranges, the one-row journal state; FKs (`child_id` deliberately without FK, data-model); conditional updates; tested upgrade, no-op, downgrade and refusals; the audit rebuild keeps every chain; `children` is not rebuilt (cascade risk, R-88) | **PASS** |
| VI | AuthN/AuthZ | Parent session and household ownership (404), admin 403, device token and own instruction (404) | **PASS** |
| VII | Privacy | Server and agent deletion; offline devices on reconnection; no restoration through late sync (tombstones) or backups (journal); the child profile erased in place; audit and journal hold identifiers only; PRIVACY.md completeness test | **PASS** |
| X | Idempotency | `Idempotency-Key`; instruction redelivery and confirmation idempotent; replay idempotent | **PASS** |
| XII | Audit | `ACTIVITY_DELETION_REQUESTED` and `CHILD_DELETED` with the parent and IP (503 without); revocations by the confirmation or the 30-day job are `SYSTEM` with origin; the four jobs log one `SYSTEM` entry with counts; no job deletes a policy audit record (R-85 guard extended) | **PASS** |
| XIII | Test-first | RED first with `red(story="US8", task=…)`; fake clock; existing tests changed only where approved (below) | **PASS** |
| XIV | Performance | Chunks of 1 000; replay bounded by a week-old backup; memory impact a few MiB at most (peak ~168 MiB after US7) | **PASS** (to be measured) |
| D-1 | `ogk.policy/1` | Unchanged | **PASS** |

### Decisions

| # | Area | Decision | Research |
|---|---|---|---|
| a | Migration | `0009_privacy`: `data_deletion_requests` (+`scope`, `created_at`), `device_deletion_instructions` (+`closed_at`), `deletion_tombstones` (+`end_local_date`, `end_day_cleared_at`, `created_at`), `deletion_journal_state` (one row); `household_audit_records` rebuilt for `ACTIVITY_DELETION_REQUESTED` as in 0008; downgrade refuses with data. **STOP before its first run; VPS rehearsal on a backup copy required** | R-88 |
| b | Activity deletion | One transaction: request, tombstone, instructions (ACTIVE → `PENDING`, revoked/removed → `UNCONFIRMABLE`), `ACTIVITY_DELETION_REQUESTED` (IP first, 503); then journal, push, `202`; job `privacy_deletions` deletes events and past-day usage in chunks, then `COMPLETED` | R-89 |
| c | Instructions | WebSocket `deletion.instruction` after commit, after `hello` and after each heartbeat until settled (written callback → `DELIVERED`); REST heartbeat lists open ones; idempotent confirm over WS and REST; revoke/remove → `UNCONFIRMABLE` (deactivation step); a `CHILD` confirmation revokes the device (actor `DEVICE` with the request address, no origin; corrected 2026-12-16, R-91); earlier instructions stay confirmable | R-91 |
| d | Late data | Ingestion: `DISCARDED DELETED_RANGE` inside a tombstone (after duplicate and retention checks); heartbeat usage for covered dates discarded except the deletion day while still today; day end deletes that day's rows; a deleted child's devices: uploads 403, usage ignored | R-90 |
| e | Child deletion | One transaction: `deleted_at`, the profile erased with fixed placeholders, request and tombstone, devices `DELETION_PENDING` with `CHILD` instructions, open commands deleted, `CHILD_DELETED`; the job deletes events, usage, commands, policies; policy audit kept (FR-076a); `revoke_deleted_child_devices` after 30 days (`SYSTEM`, origin); `purge_deleted_children` once no device row remains | R-92 |
| f | Journal | `<OGK_DATA_DIR>/journal/deletions.jsonl`, `0700`/`0600`, owner `ogk`; ids, ranges, a date, timestamps; fsync after commit, before `202`; replayed at **every** start in the lifespan before jobs and before connections (never ready until done: no connection, or 503; the readiness flag stays as a guard); re-applied deletions get one `SYSTEM` household record each (origin `startup:replay`), none when already present; coverage: 30-day retention against 7-day backups **and** refusal when `applied_seq < pruned_through`; reconciliation of unjournaled requests; `ogk privacy journal-status` | R-93 |
| g | vps.md | Backup section: the journal is not in backups and never replaced; restore = copy and start (replay is automatic); rollback within US8+ releases unchanged; back to the US7 release only while the journal is empty, otherwise roll forward | R-94 |
| h | Retention | `retention_activity` deletes usage with `local_date < today_utc − 91 d` (T190); the new `retention_privacy` (24 h) deletes expired tombstones, requests 90 days after completion and closure, and prunes the journal (`retention_operational` is in `commands`, same layer, so it cannot) | R-95 |
| i | PRIVACY.md test | Every metadata `(table, column)` must be in the notice and every notice row must exist; no exemptions (technical tables listed as "no personal data"); the FR-132 statements present | R-96 |
| j | Simulator and smoke | `agent_sim` handles instructions (delete, tombstone, `CHILD` stop, confirm); `vps_smoke_us8.py`: online and offline confirmation, idempotency, late replay, child deletion and revocation on confirmation; 30-day, day-end and 90-day effects checked only by lease rows and read-only counts | R-97 |

### Flow: request, delivery, replay

```mermaid
sequenceDiagram
    autonumber
    participant P as Parent
    participant R as privacy routes
    participant DB as SQLite
    participant JF as Journal file
    participant GW as device_gateway
    participant A1 as Agent online (WS)
    participant A2 as Agent offline
    participant J as privacy_deletions
    P->>R: POST /children/{c}/activity-deletions (Idempotency-Key)
    R->>R: client IP (503), child is this parent's (404), range (422)
    R->>DB: Tx: request, tombstone, instructions, ACTIVITY_DELETION_REQUESTED
    R->>JF: append line, fsync; DB: journal_seq, applied_seq
    R-)GW: post deletion.instruction (written → DELIVERED)
    R-)J: kick
    R-->>P: 202 DeletionRequest (IN_PROGRESS)
    GW-)A1: deletion.instruction
    A1-->>GW: deletion.confirm → CONFIRMED → deletion.confirm.ok
    loop chunks of 1 000
        J->>DB: delete events in range, past-day usage
    end
    J->>DB: COMPLETED
    Note over A2: reconnects: REST heartbeat lists the instruction → confirm (REST) → CONFIRMED
    Note over DB,JF: every start: coverage check, replay missing entries, finish deletions, then ready
```

The older "Parent activity deletion" flow under Key Flows is superseded by this one (the journal and
the written callback were added).

### Module impact

- **privacy** (new): domain (scopes, statuses, transitions, range rules, the deletion-day rule);
  application (`RequestActivityDeletion`, `DeleteChild`, `ReadDeletion`, `ListDeletions`,
  `ConfirmInstruction`, `OpenInstructions`, `ExecuteServerDeletions` with the day-end step,
  `RevokeDeletedChildDevices`, `PurgeDeletedChildren`, `ReplayJournal`, `JournalWriter`);
  infrastructure (models, repositories, the journal file); presentation (the four parent routes,
  the device confirmation route); `public.py` (tombstone readers, instruction ports, the
  deactivation step, the reference checker).
- **households**: every `OwnerScope` children query adds `deleted_at IS NULL`; `erase_child` (in
  place, placeholders) and the purge delete through `households.public`.
- **devices**: `DELETION_PENDING` transition for a child's devices; a consumer-owned usage port
  for tombstones (implemented by `privacy`); revoke helpers reused by the confirmation and the
  30-day job; a usage-retention method in `devices.public`.
- **activity**: ingestion reads tombstones from `privacy.public`; implements `privacy`'s event
  eraser port; `retention_activity` gains usage (through `devices.public`).
- **commands**: implements `privacy`'s command eraser port (open commands of given devices; a
  child's commands); no delivery to `DELETION_PENDING` devices.
- **policies**: delete a child's policy and overrides (versions follow).
- **device_gateway**: `deletion.instruction` posting with the written callback; `deletion.confirm`
  out of `NOT_YET`; REST heartbeat list; the `4403` close after a `CHILD` confirmation.
- **audit**: action `ACTIVITY_DELETION_REQUESTED`; the R-85 guard's job list.
- **platform**: readiness checks the privacy flag; the lifespan runs the replay.
- **bootstrap / cli**: routes, jobs, ports; `ogk privacy journal-status`.
- **migrations**: `0009_privacy`. **deploy/vps**: none (the unit already allows the data dir).
  **scripts**: `vps_smoke_us8.py`.

### Approved changes to existing artifacts (edited in tasks / implement, not in this plan)

| Artifact | Change |
|---|---|
| `docs/deployment/vps.md` step 10 (backups) and "Updating to a new release" items 6 – 7 and the rollback procedure | The journal; restore = copy and start; rollback to the US7 release only while the journal is empty; `journal-status`, the journal's mode, the new lease rows (R-94) |
| `PRIVACY.md` | Rows for the four new tables and the journal; the deletion-day usage rule; rule reasons kept in the policy history for the account's life (with the Dashboard advice); the erased child row; any column the new test finds missing |
| `tests/integration/audit/test_no_job_deletes_policy_audit.py` (US7, R-85) | The pinned job list gains `privacy_deletions`, `revoke_deleted_child_devices`, `purge_deleted_children`, `retention_privacy` |
| `src/ogk/platform/health.py` summary text | Mentions the journal replay (Contract Pack v1.7.0 wording) |
| `src/ogk/modules/device_gateway/presentation/ws.py` (`NOT_YET`), `rest_fallback.py` (`deletion_instructions=[]`) | Replaced by the real delivery and confirmation |
| Any test asserting that `deletion.confirm` is `NOT_FOUND` or that the heartbeat's list is always empty | Updated to the US8 behaviour (listed in tasks) |
| `quickstart.md` §8, Q13, Q19, §14 | Updated in this plan |

### US8 risks

| Risk | Impact | Mitigation |
|---|---|---|
| Rollback to the US7 release after a deletion would bring deleted data back (it cannot replay) | High (privacy) | vps.md: roll back to US7 only while the journal is empty; otherwise roll forward; checked with `wc -l` before any rollback |
| The journal is lost or deleted on the VPS | High: a later restore could serve deleted data | Outside the backup folder, `0600`, documented as never to be deleted; `journal-status` in every update; the `applied_seq` check refuses a database the remaining journal does not cover |
| Start-up replay is slow after a restore | Medium: readiness late, nginx 502 meanwhile | Bounded by a week-old backup; chunked; measured in Q19 |
| The 0009 audit rebuild breaks a chain | High | The 0008 pattern; rehearsal on a copy with both chains and counts before and after; stop on any difference |
| Placeholder age band and time zone on the hidden child row are taken for real data | Low | Fixed constants for every deleted child, never shown (`deleted_at` filter), row purged after the devices; documented in PRIVACY.md and data-model |
| The `policy_versions_no_delete` trigger refuses the child-policy deletion | Medium | A test proves the cascade order (policy first); if it fails, tasks stop and report before any change to the trigger |
| A crash between commit and the journal append | Medium: one deletion missing from the journal | Start-up reconciliation journals every request without `journal_seq` |
| The 30-day and day-end effects cannot be watched on the VPS in one session | Low | Fake-clock tests; lease rows and a read-only count the next day |

## User Story 10 Design Update (2026-12-17)

**Input**:
- spec.md US10 as rewritten and clarified on 2026-12-17 (US10.1 – US10.13, FR-063 – FR-067,
  FR-133 – FR-137, SC-037 – SC-039);
- Contract Pack v1.8.0 (child view and parent API only: the reported host normalised to its
  registrable domain; 503 and 422 on approve and reject; the note follows the rule-reason
  character rules; the pending cap per type per device). No further contract change is needed.

US1 – US9 decisions are kept; constitution 1.1.0 applies unchanged (no amendment; D-1 unchanged).
Details and alternatives are in research §6j (R-98 – R-104); the table in data-model §3.8. The
module catalog entry "9. `child_requests`" and the flow "Approve an additional-time request" under
Key Flows are refined by the flow below (in-transaction grant step, expiry predicate, audit).

**Done vs new**

| Reused (no re-implementation) | Where | From |
|---|---|---|
| Child-view token (15 min, tied to an ACTIVE device; 401 for a revoked, removed or `DELETION_PENDING` device) and the principal `child_id`, `device_id`, `parent_id`; `self_child` ownership; 401 for a child-view token on any parent or device route | `src/ogk/platform/web/auth_guards.py` (`require_child_view`, `ChildViewPrincipal`), `src/ogk/modules/devices/application/child_view.py`, `devices/presentation/resolvers.py`; `tests/security/test_child_view_tokens.py` | US2, US3 |
| `Idempotency-Key` persisted on the created row, replay `200` and `IDEMPOTENCY_KEY_REUSED` | `src/ogk/platform/web/idempotency.py` | US1 (R-31) |
| The grant command path: device ACTIVE and `seq` allocation, expiry at the child's next local midnight, `COMMAND_ISSUED`, delivery after commit over the WebSocket or heartbeat; the `origin` CHECK already allows `CHILD_REQUEST` | `src/ogk/modules/commands/application/issue.py` (`_write`), `commands/domain/command.py` (`expires_at_for`), `commands/application/ports.py` (`CommandNotifier`), `migrations/versions/0008_commands.py` | US6 |
| Registrable-domain normalisation (eTLD+1, offline suffix list; `INVALID_HOSTNAME` for malformed, IP literal, bare suffix) | `src/ogk/modules/classification/domain/registrable.py` (`RegistrableDomain.of_host`), `classification/infrastructure/suffix_list.py` | US4 |
| Rule-reason character rules for the note | `src/ogk/modules/policies/domain/content.py` (`reason_issue`) | US3 |
| Audit with the client IP; 503 `CLIENT_ADDRESS_UNAVAILABLE` without it | `src/ogk/platform/web/request_context.py`, `src/ogk/modules/audit/application/recorder.py` (`record_household_change`) | US1 |
| `SYSTEM` job pattern: `JobRunner` lease, `CancelToken` between chunks of 1 000, bounded shutdown, one log entry with origin; the SYSTEM-actor guard and the R-85 job list | `src/ogk/platform/jobs.py`, `commands/application/expiry.py`, `tests/conftest.py`, `tests/integration/audit/test_no_job_deletes_policy_audit.py` | US1, US6 – US8 |
| `retention_operational` (24 h, terminal commands after 90 days) | `src/ogk/modules/commands/application/retention.py` | US6 |
| Child deletion's chunked server deletion and its eraser ports; activity deletion that touches only events and usage | `src/ogk/modules/privacy/application/server_deletion.py`, `privacy/application/ports.py` | US8 |
| Device purge with `DeviceReferenceChecker` and the purge-safety test | `src/ogk/modules/devices/application/purge.py`, `devices/application/ports.py` | US5, US6 |
| Household audit rebuild pattern (rows, order, hashes, triggers kept) | `migrations/versions/0009_privacy.py` | US6, US8 |
| PRIVACY.md completeness test | `tests/privacy/test_privacy_md_covers_schema.py` | US8 |
| Cursor pagination | `src/ogk/platform/web/pagination.py` | Foundation |
| Simulated agent with `child_view_token()`; smoke scripts with a WebSocket | `tests/agent_sim/client.py`, `scripts/vps_smoke_us6.py`, `scripts/vps_smoke_us8.py` | US2 – US8 |
| The `child_requests` module skeleton (empty layers and `public.py`) | `src/ogk/modules/child_requests/` | Foundation |

New: the `child_requests` domain, use cases (`SubmitRequest`, `ApproveRequest`, `RejectRequest`,
`ListRequests`, `GetRequest`, `ExpireRequests`), repository, the five routes, and adapters for
three ports owned by lower modules; migration `0010_child_requests`; small extensions:
`commands.public.ChildRequestGrants.issue_in` (the US6 write factored into an in-transaction step
with origin `CHILD_REQUEST`), the `OperationalRetentionStep` port in `retention_operational`, the
`ChildRequestsEraser` port in `privacy_deletions`, `classification.public.registrable_domain`,
`policies.public.reason_issue`, the command response's `child_request_id`, the job
`expire_child_requests`, PRIVACY.md rows, `agent_sim` request calls, `scripts/vps_smoke_us10.py`,
and vps.md (rehearsal, rollback rule).

### Constitution Check (US10)

| # | Principle | US10 gate | Status |
|---|---|---|---|
| I, II | Clean architecture, modular monolith | `child_requests` (layer 7, with `activity`) calls the lower `commands`, `privacy`, `devices`, `policies`, `classification`, `households` and `audit` through `public.py`; `commands` (retention), `privacy` (child deletion) and `devices` (purge) reach it only through ports they own, bound in `bootstrap`; `.importlinter` unchanged (R-33) | **PASS** |
| IV | API-first | Routes, schemas, statuses and codes exactly as Contract Pack v1.8.0; no further change | **PASS** |
| V | Database integrity | CHECKs for type, status, domain, decision fields and the note; FKs with CASCADE / SET NULL; the partial unique index on `child_request_id` (one grant per approval); conditional transitions; tested upgrade, no-op, downgrade and refusals; the audit rebuild keeps every chain | **PASS** |
| VI | AuthN/AuthZ | Child view (`self_child`) for submit and own list; parent session, CSRF and household ownership (404) for the rest; admin 403; the child view on any other write 401 | **PASS** |
| VII | Privacy | No free text from the child; the registrable domain only; the note and domain never copied into the long-lived audit; deleted with the child, 90-day retention; PRIVACY.md rows | **PASS** |
| X | Idempotency | `Idempotency-Key` per device on submit; decisions by conditional transition (a repeat is 409, never a second effect); exactly one grant per approval (unique index) | **PASS** |
| XII | Audit | Approve and reject are household records with the parent and the client IP (503 without); a submission is not an audited change (R-99); expiry and retention are `SYSTEM` jobs with origin in the log and no audit record; no request-triggered change is `SYSTEM` | **PASS** |
| XIII | Test-first | RED first with `red(story="US10", task=…)`; fake clock; existing tests changed only where approved (below) | **PASS** |
| XIV | Performance | Indexed lists and cap count; chunks of 1 000; no in-memory state | **PASS** (to be measured) |
| D-1 | `ogk.policy/1` | Unchanged; the grant is an ordinary US6 command | **PASS** |

### Decisions

| # | Area | Decision | Research |
|---|---|---|---|
| a | Migration | `0010_child_requests`: `child_requests`; `remote_commands.child_request_id` by raw `ADD COLUMN` with FK SET NULL and a one-directional CHECK, uniqueness by a partial unique index (no rebuild); `household_audit_records` rebuilt for `CHILD_REQUEST_APPROVED` / `CHILD_REQUEST_REJECTED`; downgrade refuses with data. **STOP before its first run; VPS rehearsal on a backup copy required** | R-98 |
| b | Audit | Approve and reject audited (parent, client IP, target the child, ids and type only); a submission is not audited: no policy or household change, the row is its own record, and the contract has no 503 for the child (XII) | R-99, R-100 |
| c | Submit | Schema → registrable domain (422) → idempotency replay (200) → one immediate transaction: live pending count per type per device ≥ 3 → 409, else insert → 201; device from the token | R-99 |
| d | Decide | Client IP (503), ownership and live child (404), note (422); one transaction: conditional transition from live `PENDING` (409 resolved / expired), the in-transaction grant for `ADDITIONAL_TIME` (`Conflict` → 409 `TARGET_DEVICE_INACTIVE`, whole rollback, request stays pending), the audit record; `BLOCKED_SITE` records the decision only | R-100 |
| e | Expiry, retention, deletion | Reads derive `EXPIRED`; `expire_child_requests` (hourly, `SYSTEM`, origin, no audit) persists it; `retention_operational` deletes terminal requests after 90 days through a commands-owned port; `privacy_deletions` deletes a deleted child's requests through a privacy-owned port; activity deletion keeps them; device purge waits (`DeviceReferenceChecker`) | R-101 |
| f | Reads | Parent list per child with the derived status filter, child list of own requests, one request by id; newest first `(created_at, id)`, opaque cursor, `limit` 1 – 100; `grant_command` with the effective command status | R-102 |
| g | PRIVACY.md | Rows for every `child_requests` column and `remote_commands.child_request_id`; the note's viewers (parent and child) and retention (with the request); the two audit actions without note or domain | R-103 |
| h | Simulator and smoke | `agent_sim` submits and lists through the child view; `vps_smoke_us10.py`: both types, approve and reject with a note, the grant delivered, replay, double resolve 409, inactive device 409 still pending, the cap 409 | R-104 |
| i | Rollback | Back to the US8 release `eccc8834e789` **at any time** by restoring the pre-update backup and switching `current`: US8 replays the deletion journal at start; US10 does not change the journal. Switching back without the restore is not possible (database at 0010) | R-104 |

### Flow: submit, approve, grant

```mermaid
sequenceDiagram
    autonumber
    participant C as Child view (Tray UI)
    participant R as child_requests routes
    participant P as Parent
    participant DB as SQLite
    participant CM as commands (issue_in)
    participant GW as device_gateway
    participant A as Agent (originating device)
    C->>R: POST /child-view/requests {ADDITIONAL_TIME} (Idempotency-Key)
    R->>DB: Tx: live PENDING count for (device, type) < 3 → INSERT PENDING
    R-->>C: 201 ChildRequest
    P->>R: POST /child-requests/{id}/approve (CSRF, client IP)
    R->>DB: Tx: UPDATE … SET APPROVED WHERE status='PENDING' AND created_at > now − 30 d
    R->>CM: issue_in(uow, device, child_request_id) → device ACTIVE? seq, GRANT 15 min, COMMAND_ISSUED
    R->>DB: CHILD_REQUEST_APPROVED {request_id, type, command_id}; commit
    CM-)GW: on commit: command.deliver
    GW-)A: command.deliver (GRANT_EXTRA_TIME)
    R-->>P: 200 ChildRequest (grant_command PENDING)
    Note over R,CM: device not ACTIVE → Conflict → rollback → 409 TARGET_DEVICE_INACTIVE (request stays PENDING)
    Note over DB: hourly expire_child_requests (SYSTEM); 24 h retention_operational step; child deletion via privacy_deletions
```

### Module impact

- **child_requests** (new content): domain (`ChildRequest`, statuses and the derived expiry, the
  decision transition, the cap of 3); application (the six use cases, the three port adapters);
  infrastructure (model, repository); presentation (child-view submit and list, parent list, get,
  approve, reject); `public.py` (the adapters for `bootstrap`).
- **commands**: `ChildRequestGrants.issue_in` (factored from `IssueCommand._write`, origin
  `CHILD_REQUEST`, no rate limit); the command row and response gain `child_request_id`;
  `OperationalRetentionStep` port in `retention_operational` (log key `deleted_child_requests`).
- **privacy**: `ChildRequestsEraser` port, called by `privacy_deletions` for a `CHILD` request only.
- **devices**: a bound `DeviceReferenceChecker` for `child_requests` (no code change in devices).
- **classification**: `public.registrable_domain(host)`. **policies**: `public.reason_issue`.
- **audit**: actions `CHILD_REQUEST_APPROVED`, `CHILD_REQUEST_REJECTED`.
- **bootstrap**: routes, the job `expire_child_requests`, the three ports.
- **migrations**: `0010_child_requests`. **deploy/vps**: none. **scripts**: `vps_smoke_us10.py`.
- **device_gateway**: none (the grant is an ordinary command).

### Approved changes to existing artifacts (edited in tasks / implement, not in this plan)

| Artifact | Change |
|---|---|
| `docs/deployment/vps.md` "Updating to a new release" | The 0010 rehearsal block (as 0009) and the US10 rollback rule: back to `eccc8834e789` at any time by restoring the backup (R-104) |
| `PRIVACY.md` | The rows of R-103 and the two audit actions |
| `tests/integration/audit/test_no_job_deletes_policy_audit.py` (R-85) and the SYSTEM-guard allowance | The pinned job list gains `expire_child_requests` |
| The `retention_operational` log test | Expects one more details key, `deleted_child_requests` |
| Older migration tests' upgrade-to-head calls | Pinned to their own revision (standing approval) |
| `tests/security/test_authz_matrix.py` `EXAMPLE_BODIES` | Bodies for the new routes with a body (standing approval) |
| `quickstart.md` Q15 and §15 | Updated in this plan |

### US10 risks

| Risk | Impact | Mitigation |
|---|---|---|
| The 0010 audit rebuild breaks a chain | High | The 0009 pattern; rehearsal on a copy with both chains and counts before and after; stop on any difference |
| `ADD COLUMN` with a REFERENCES clause and a CHECK behaves differently on the VPS's SQLite | Medium | Proven locally (3.53); the rehearsal checks the column, the index, `foreign_key_check` and `integrity_check` on the server; a failed rehearsal stops the update |
| The grant step leaves a request approved without a grant (or the reverse) | High | One transaction for the transition, the command and both audit records; a test injects a failure after each write |
| Approval and expiry race at the 30-day boundary | Medium | Complementary predicates (live while `created_at > now − 30 d`, expired at `<=`) in both conditional updates and in reads; reads derive expiry; tests at `30 d − 1 s`, `30 d` and `30 d + 1 s` |
| The child's report or the parent's note carries personal data | Medium | Registrable domain only; no child free text; the note is kept only with the request (90 days), never in the audit; the Dashboard advises against personal data (as for rule reasons) |
| A rollback to US8 after deletions | Low | US8 replays the journal; vps.md records the rule; the journal format is unchanged by US10 |
| The device purge waits up to ~120 days for a device's requests | Low | Accepted: the parent's 90-day history wins; the purge retries every run |

## User Story 11 Design Update (2026-12-20)

**Research**: R-105 – R-112.  **Contract Pack v1.9.0** (additive; parent and child-view report
routes, response schemas only; `contracts/proposals/openapi-v1.9.0.patch`).  **No migration**:
benchmark on 500 000 events (100 000 target child, 2 devices, 90 days) gives worst p95 = 53.5 ms
(macOS dev, nice +19); the existing `ix_activity_events_report` covering index from 0007 suffices
(R-110, G-7).

### Constitution Check (US11)

| # | Principle | US11 gate | Status |
|---|---|---|---|
| I, II | Clean architecture, modular monolith | `reporting` reads ONLY through `activity.public`, `devices.public`, `households.public`, `privacy.public`, `policies.public`; no direct model import from any other module; `.importlinter` unchanged (R-108) | **PASS** |
| IV | API-first | Routes, schemas, statuses and codes exactly as Contract Pack v1.9.0 (`openapi-v1.9.0.patch`); `childViewScreenTime` closes the US9 `/child-view/screen-time` gap | **PASS** |
| VI | AuthN/AuthZ | Parent session + household ownership (200); administrator 403; child-view `self_child` 200; wrong household 404; wrong device 404; bad range 422 (R-109) | **PASS** |
| VII | Privacy | Aggregation over blind index — no subject/domain in memory or in logs; FieldCipher decrypts only the top-N results; reads trigger no audit event and no security event; quota_sec null for past days (no quota history) | **PASS** |
| XIII | Test-first | RED first with `red(story="US11", task=…)`; perf test after implementation; fake clock for day-status tests | **PASS** |
| XIV | Performance | p95 < 500 ms on dev (R-110); `bench_reports.py` blocks VPS update if any p95 > 1 s (SC-040) | **PASS** (to be measured on VPS) |
| D-1 | `ogk.policy/1` | Unchanged | **PASS** |

### Decisions

| # | Area | Decision | Research |
|---|---|---|---|
| a | No migration | `ix_activity_events_report(child_id, type, ts, subject_index, duration_sec)` from 0007 covers all whole-child aggregations; device-filtered queries use `ix_activity_events_device_id_ts`; worst dev-machine p95 = 53.5 ms | R-110, G-7 |
| b | TimeZone helper | `TimeZone.day_bounds(date) → (UtcInstant, UtcInstant)` added to `shared/domain/value_objects.py`; computes DST-correct local midnight boundaries | R-105 |
| c | ReportQueryService | New service in `reporting/application/`; four methods (screen_time, top_apps, top_domains, blocked_counts); raw SQL through `activity.public` and `devices.public` ports; decrypts only top-N after aggregation | R-106 |
| d | Day status | RETENTION (day_start < now − 90 d) wins over DELETED (tombstone overlap); computed in application layer from tombstones fetched once per request; UNAVAILABLE days contribute zero | R-107 |
| e | Module isolation | `reporting` reads through five `public.py` ports; writes nothing, issues no events, records no audit; `.importlinter` unchanged | R-108 |
| f | Access control | One code path; parent and child-view routes share `ReportQueryService`; `/child-view/screen-time` stays in `devices` module (closes US9 gap; reads quota from `policies.public`, usage from own infrastructure) | R-109 |
| g | bench_reports.py | Synthetic scratch DB from real schema; seeds 500 k events; times 8 queries × 25 trials; prints p95 + peak RSS; deletes temp folder; run on VPS before update — p95 > 1 s blocks update | R-110 |
| h | vps_smoke_us11.py | Follows `smoke_devices.py`; ≤ 3 sign-ins, 1 enrollment; seeds 7 days via API; calls all 8 report routes; prints p95; follows vps.md pacing | R-112 |
| i | Rollback | Switch `current` back to `ee207c7c6f3a` (US10 release) and restart; no DB restore (no migration added) | R-112 |

### Flow: report query (screen-time example)

```mermaid
sequenceDiagram
    autonumber
    participant P as Parent (or Child view)
    participant R as reporting routes
    participant Q as ReportQueryService
    participant HH as households.public
    participant PR as privacy.public
    participant DV as devices.public
    participant DB as SQLite
    P->>R: GET /children/{id}/reports/screen-time?from=&to=
    R->>R: resolve child_id; check household ownership (404) or admin (403); validate range (422)
    R->>Q: screen_time(child_id, from_date, to_date, device_id?)
    Q->>HH: time_zone_for_child(child_id) → "Asia/Ho_Chi_Minh"
    Q->>Q: day_bounds for each day in range (TimeZone helper)
    Q->>PR: tombstones_for_child(child_id, range_start_utc, range_end_utc) → list[TombstoneRow]
    Q->>Q: classify each day: RETENTION / DELETED / DATA / EMPTY
    Q->>DV: weekly_usage(child_id, start_date, end_date, device_id?) → weekly rows
    Q-->>R: ScreenTimeReport (rows + unavailable_days)
    R-->>P: 200 ScreenTimeReport
```

### Module impact

- **reporting** (content added): application (`ReportQueryService`, ports for the five adapters,
  day-status evaluator); presentation (parent GET routes for screen-time / top-apps /
  top-domains / blocked-counts + child-view twins, FR-072 one code path); `public.py` (empty,
  no other module reads reporting).
- **shared.domain.value_objects**: `TimeZone.day_bounds(date)` method (R-105).
- **devices** (extend): `/child-view/screen-time` route body (closes US9 gap; FR-072): reads
  today's `device_daily_usage` and `policies.public.screen_time_quota_today` for ACTIVE devices.
  `devices.public`: `weekly_usage(session, child_id, start, end, device_id?)` port.
- **activity.public**: `query_top_apps`, `query_top_domains`, `query_blocked_counts` ports (raw
  SQL over covering index; return aggregated blobs, not decrypted strings).
- **households.public**: `time_zone_for_child(session, child_id)` port.
- **privacy.public**: `tombstones_for_child(session, child_id, range_start_utc, range_end_utc)`
  port.
- **policies.public**: `screen_time_quota_today(session, child_id)` port (device → quota_sec for
  today only; null for past days per FR-068).
- **bootstrap**: bind the five port adapters to `ReportQueryService`.
- **scripts**: `bench_reports.py` (committed), `vps_smoke_us11.py`.
- **migrations**: none.

### Approved changes to existing artifacts (edited in tasks / implement, not in this plan)

| Artifact | Change |
|---|---|
| `docs/deployment/vps.md` "Updating to a new release" | US11 update runbook (plain; no migration step) + rollback rule: switch `current` back to `ee207c7c6f3a` (R-112) |
| `docs/deployment/vps.md` pacing / bench section | The `bench_reports.py` pre-update step and the p95 > 1 s stop rule |
| `tests/security/test_authz_matrix.py` `EXAMPLE_QUERIES` | Query params for the eight GET report routes with valid `from`/`to` dates (standing approval) |
| `tests/integration/activity/conftest.py` or the existing `Uploader` | Helper to seed known events by type for US11 integration tests (standing approval) |
| `quickstart.md` Q16 and §16 | Updated in this plan (see below) |

### US11 risks

| Risk | Impact | Mitigation |
|---|---|---|
| VPS p95 > 1 s for device-filtered queries (macOS dev gave 50-54 ms; 1 vCPU SQLite may be slower) | Medium | `bench_reports.py` blocks the update; fallback: add `(child_id, device_id, type, ts, subject_index, duration_sec)` composite index as an emergency migration |
| DST edge: a local day at a DST transition is 23 h or 25 h | Low | `TimeZone.day_bounds` uses `datetime.combine(date, time(0,0), tzinfo=zone)` which handles DST correctly; `test_report_tz_change.py` covers the edge case |
| A tombstone's `range_start IS NULL` (delete-all request) mis-classifies some days | Medium | `tombstones_for_child` checks `range_start IS NULL OR range_start < day_end_utc`; test: US8.3-style full-delete tombstone marks all 90 days DELETED |
| `/child-view/screen-time` returns stale quota (US9 open gap closed by US11) | Low | Route reads `policies.public.screen_time_quota_today` at request time; no cache; tested in existing US9 tests once updated |
| Subject/domain leaks into application logs | High | `test_report_reads_only.py` captures log output during report calls and asserts no captured log line contains any app/domain string from the seed set |

## Readiness for `/speckit-tasks`

> **User Story 11 (2026-12-20)**: design complete (R-105 – R-112); constitution gates pass on
> 1.1.0 (D-1 unchanged); spec markers resolved (all decisions FINAL per session brief).
> Contract Pack v1.9.0 is written as `contracts/proposals/openapi-v1.9.0.patch` (additive;
> response fields and declared statuses only).  **No migration** (benchmark p95 ≤ 54 ms on
> 500 k events, well under 500 ms threshold; G-7).  Ready for `/speckit-tasks`, which generates
> the US11 phase: `TimeZone.day_bounds`, `ReportQueryService`, the five public-port adapters,
> eight report routes (parent + child-view), `/child-view/screen-time` body (closes US9 gap),
> `vps_smoke_us11.py`, vps.md update + rollback rule, perf / equality / writes-only /
> tz-change tests, authz matrix params.

> **User Story 10 (2026-12-17)**: design complete (R-98 – R-104); constitution gates pass on
> 1.1.0 (D-1 unchanged); spec without markers (2026-12-17 clarifications). Contract Pack v1.8.0 is
> published with the spec (child view and parent API only); no further contract change. Ready for
> `/speckit-tasks`, which regenerates the US10 phase (migration 0010 with the audit rebuild and its
> rehearsal, submit, decide with the in-transaction grant, reads, the expiry job, the retention,
> eraser and reference-checker ports, PRIVACY.md, agent_sim, the US10 smoke, vps.md, deployment).
> **Implementation stops before the first run of 0010.** Rollback to the US8 release by backup
> restore is allowed at any time (R-104).

> **User Story 8 (2026-12-14)**: design complete (R-88 – R-97; R-26 and R-32 revised);
> constitution gates pass on 1.1.0 (D-1 unchanged); spec markers resolved by the 2026-12-14
> clarifications; FR-127 revised in this plan (the deletion day's usage only while it is today).
> Contract Pack v1.7.0 is published with the spec and this plan (parent routes only, plus wording);
> no further contract change. Ready for `/speckit-tasks`, which regenerates the US8 phase
> (migration 0009 with the audit rebuild and its rehearsal, the request and child-deletion use
> cases, delivery and confirmation, late-data checks, the day-end step, the four jobs, the journal
> and the start-up replay, usage and privacy retention, the PRIVACY.md test, agent_sim, the US8
> smoke, vps.md and PRIVACY.md, deployment). **Implementation stops before the first run of 0009.**
> To confirm at approval: the erased child row keeps fixed placeholders for `age_band` and
> `time_zone` (R-92) instead of a `children` rebuild.

> **User Story 7 (2026-12-13)**: design complete (R-81 – R-87); constitution gates pass on
> 1.1.0 (D-1 unchanged); spec markers resolved by the 2026-12-13 clarifications. Contract Pack
> v1.6.0 is published with the spec (child view only); no further contract change, no `origin`
> field. No migration: US8 keeps `0009_privacy`. Ready for `/speckit-tasks`, which regenerates
> the US7 phase (shared history and parent route, `source_ip` for both readers, revoke/remove
> security events, `retention_security`, the no-deletion guard, the sentinel test, the approved
> edits of existing artifacts and tests, the VPS doc items, the US7 smoke). Decided
> 2026-12-13: `retention_security` deletes security events only; deleting administrator audit
> records after 365 days (FR-078) is deferred to User Story 12 with the admin chain verifier
> (`admin_audit_records` is one hash chain; research R-84). Tasks generated on 2026-12-13
> (T171 – T175, T390 – T407).

> **User Story 6 (2026-12-13)**: design complete (R-69 – R-80, refining R-22); constitution
> gates pass on 1.1.0 (D-1 unchanged); spec markers resolved by the 2026-12-13 clarifications.
> Contract Pack v1.5.0 is already published with the spec (additive, parent routes only); no
> further contract change. Ready for `/speckit-tasks`, which regenerates the US6 phase
> (migration 0008 with the audit rebuild, the state machine, issue/list/read routes, delivery
> and the written-callback, ack and result over WebSocket and REST, expiry job, grants in the
> read model, revoke closure, rate limit, retention and purge eraser, agent_sim, latency
> evidence, deployment); done on 2026-12-13 (tasks T154 – T170, T369 – T389). To confirm
> at approval: command status changes are operational records, not audit records (R-75).
> Approved at plan review (2026-12-13): only the issue is audited (R-75); the `DEVICE_REVOKED`
> record format is unchanged; the separate `retention_operational` job (R-78); the column
> names `completed_at` and `parent_id`; SC-004 measured with an instantly executing simulated
> agent. Clarified: redelivery until acknowledged (R-71) and the revoke hook order (R-76).

> **User Story 5 (2026-12-11)**: design complete (R-58 – R-66; R-23, R-24, R-25 revised);
> constitution gates pass on 1.1.0; spec markers resolved by the 2026-12-11 clarifications.
> Contract Pack v1.4.1 is published with this plan (values and documentation only). Ready for
> `/speckit-tasks`, which regenerates the US5 phase (migration 0007, the validator, ingestion
> and route, no-content tests, rate limits and nginx, retention for events, perf, agent_sim
> queue, deployment) and adds the device-purge fix (R-68). Approved 2026-12-11: the retention
> record (R-67), the purge fix (R-68) and the disk checks.

> **User Story 4 (2026-12-10)**: design complete (R-49 – R-57); constitution gates pass on
> 1.1.0; spec markers resolved by the 2026-12-10 clarifications. Ready for `/speckit-tasks`,
> which regenerates the US4 phase (dataset, migration 0006, propagation, expansion, precedence
> in the simulated agent, `PolicyView.exemptions`, IP-literal check, the backend reproducing
> the v1.3.10 vector, deployment). Contract Pack v1.3.10 is published (2026-12-10). Open before
> release, not before tasks: the project owner's review of the dataset, with the
> `AGE_INAPPROPRIATE` entries printed separately at the dataset task.

> **User Story 3 (2026-12-07)**: design complete (R-39 – R-48), and constitution gates pass
> on v1.1.0. R-44 is decided and the amendment follow-ups are applied to spec.md. Ready for
> `/speckit-tasks`, which regenerates the US3 phase, including the stale US3.x references and
> the three tasks.md follow-ups of the amendment.

> **Superseded for implementation**: tasks.md exists. All analysis findings are resolved or
> approved. Confirm readiness by re-running `/speckit-analyze`.

- **Ready.** No NEEDS CLARIFICATION remains, no decisions are open, and both constitution gates
  pass. The 12-module architecture and the technology stack are unchanged.
- **Remaining blockers**: none for task generation.
- **External dependencies** (tracked as risks, not blockers):
  - agent-team sign-off of the protocol at M0;
  - an agent build with pinning and offline-exemption behavior by week 6;
  - a test VM in week 7.

  Until the real-agent run passes, SC-003 and SC-004 remain unvalidated targets.
- **Feasibility**: R-31 and R-32 add about 2 developer-days; they are absorbed in weeks 1 and 6.
  Superseded: see "Post-Analysis Remediation Record" below (K1).
- **Suggested next command**: `/speckit-tasks`.
