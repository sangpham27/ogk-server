---
description: "Dependency-ordered implementation tasks for the OpenGuard Kids backend (spec 001)"
---

# Tasks: OpenGuard Kids Backend Management System

**Input**: Design documents in `specs/001-backend-management-system/`. The sources are:

- plan.md and research.md (decisions R-01 … R-48, ADR-0001 … ADR-0022);
- data-model.md;
- contracts/openapi.yaml, contracts/websocket-protocol.md, contracts/agent-sync-protocol.md;
- quickstart.md (Q1 … Q21, Q5a – Q5c, §9);
- spec.md (US1 … US12, FR-001 … FR-100, NFR-001 … NFR-016, SC-001 … SC-019);
- the constitution, v1.1.0 (User Story 3 phase regenerated 2026-12-07).

**Owner**: all tasks belong to **Developer 2**, the single backend developer.

**Tests**: tests are mandatory (Constitution XIII). Every phase is test-first, in the order RED →
GREEN → REFACTOR.

## Format: `[ID] [P?] [Story] Description … Deps: … ~effort`

- **[P]**: technically independent. It touches different files and has no unfinished
  prerequisite. It does **not** mean extra developers are available.
- **[USn]**: the user story in spec.md the task belongs to. Setup, Foundational, and Final tasks
  carry no story label.
- **Deps**: predecessor task ids. Earlier tasks in the same phase are implied predecessors
  unless the task is marked [P].
- **~Nh**: estimated developer-hours, covering implementation, tests, debugging, and local docs.
  This is effort, not elapsed time.
- **Write …** marks a test-writing (RED) task. **Implement …** tasks cite the test tasks they must
  turn green.
- Constrained columns are cited as `data-model.md Entity.field`. The canonical rules live there and
  are not restated here.

## Task Definition of Done (by task type)

| Type | Done when |
|---|---|
| Test (RED) | The tests exist, are tagged `req(...)` and `red(story=...)`, and fail for the intended reason. CI runs them as strict expected failures (R-34), so they never block other work, and an unexpected pass fails the build |
| Implementation (GREEN) | The behavior is implemented, the cited tests pass, and `ruff check`, `ruff format --check`, `mypy src`, and `lint-imports` pass. Migrations upgrade and downgrade cleanly. Authorization, ownership, and privacy rules are enforced. Behavior matches the contracts |
| Refactor | Quality improves with no test regression and no boundary violation |
| Infrastructure | The configuration works and its verification command succeeds |
| Documentation | Accurate and consistent with the implemented behavior |
| Integration | The integration checks were executed and passed |
| External acceptance | **Stays PENDING** until the external dependency (real agent, VM, frontends) is available and the criteria are verified. Simulated results never close it |

Tests must never be weakened, skipped, or deleted just to get to green. A **story checkpoint** passes when the story is `done` in tests/traceability/manifest.yml, it has zero `red` tests, all quality gates (quickstart §4) are green, and `check_traceability.py --mode milestone` passes. Release requires `--mode release` (R-34).

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Repository, toolchain, packaging, container, CI, and documentation skeletons.

- [X] T001 Initialize `pyproject.toml`: src layout, `ogk` console script, runtime dependencies from research.md §7, and dev dependencies, including `jsonschema` and `pyyaml` for contract-test validation (purpose documented in README). Generate `uv.lock`. Target: pyproject.toml. Deps: —. ~3h
- [X] T002 Configure Ruff (lint and format), mypy strict for `src/`, pytest markers (`unit`, `integration`, `api`, `ws`, `security`, `privacy`, `concurrency`, `sim_agent`, `perf`, `e2e_agent`, `req(...)`, and `red(story=...)` for RED-phase tests per research R-34), and coverage settings (threshold 80 %, with the measured scope set per milestone by the traceability checker). Target: pyproject.toml. Deps: T001. ~2h
- [X] T003 [P] Define import-linter contracts (research R-33, ADR-0017; R-05):
  - a `layers` contract over `ogk.modules`: device_gateway > reporting > activity | child_requests > commands | privacy > devices > policies > classification | households > identity > audit. This also rules out cycles;
  - a `forbidden` contract blocking imports of another module's `domain`, `application`, `infrastructure`, or `presentation` packages;
  - a ban on `fastapi`, `sqlalchemy`, `pydantic`, and `starlette` imports in `**.domain`.

  Target: .importlinter. Deps: T001. ~3h
- [X] T004 [P] Create the package skeleton from the plan.md Project Structure: `platform/`, `shared/domain/`, and the 12 modules, each with a `public.py` facade and only the layers the plan lists. Target: src/ogk/. Deps: T001. ~2h
- [X] T005 [P] Document every `OGK_*` setting with placeholder values and no real secrets. Target: .env.example. Deps: —. ~1h
- [X] T006 [P] Write a multi-stage, non-root Dockerfile: `uv sync --frozen --no-dev`, uid 10001, read-only root filesystem, `/data` and `/certs` volumes, `HEALTHCHECK` on `/api/v1/health/live`, and an entrypoint that migrates and then runs `uvicorn --workers 1`. Target: Dockerfile. Deps: T001. ~3h
- [X] T007 Write the single-service compose file mounting `./data` and `./certs`, with no extra infrastructure. Target: docker-compose.yml. Deps: T006. ~1h
- [X] T008 Write the CI workflow with progressive gates (research R-34):
  - `ruff check` and `ruff format --check`, `mypy src`, `lint-imports`;
  - `pytest -m "not perf and not e2e_agent"`, with `red` tests run as strict expected failures, so an unexpected pass fails the build;
  - coverage ≥ 80 % over the packages the manifest marks as implemented;
  - `scripts/check_traceability.py --mode milestone` on every push, and `--mode release` on release tags;
  - `alembic upgrade head`, `downgrade base`, `upgrade head`, then `alembic check`;
  - Contract Pack example validation, `uvx pip-audit`, and a Docker build;
  - a nightly job running `perf` and the suite in random order.

  Target: .github/workflows/ci.yml. Deps: T002, T003. ~5h
- [X] T009 [P] Write the README skeleton: local development, testing, and operational limitations (single process, SQLite single writer, point-in-time backups). Target: README.md. Deps: —. ~2h
- [X] T010 [P] Write the PRIVACY.md skeleton with columns for field, purpose, retention, and viewers. Target: PRIVACY.md. Deps: —. ~1h
- [X] T011 [P] Write the SECURITY.md skeleton: threat model, key management and backup, admin trust boundary, vulnerability reporting. Target: SECURITY.md. Deps: —. ~1h
- [X] T012 [P] Write ADR-0001 … ADR-0020 as short records that link to their research.md sections instead of repeating them (U2). Target: docs/adr/. Deps: —. ~2h
### Contract Pack v1 (week 1, research R-35)

- [X] T013 [P] Write Contract Pack validation tests: every example validates against the openapi.yaml component schemas or the WebSocket message schemas, and every golden vector verifies with the published **test-only** public key. Target: tests/contract_pack/test_examples.py. Deps: T001. ~2h
- [X] T014 [P] Write the golden-vector generator: a dedicated test-only Ed25519 key and a reference canonical-JSON serializer (sorted keys, no insignificant whitespace, NFC, integers only, no floats). Target: scripts/contract_pack/make_vectors.py. Deps: T001. ~3h
- [X] T015 Author Contract Pack v1, to pass T013:
  - frozen copies (version `1.0.0`) of openapi.yaml, websocket-protocol.md, and agent-sync-protocol.md;
  - examples for enrollment, refresh (including grace re-issue), heartbeat over WebSocket and REST, the signed policy envelope, command deliver, ack, and result, the event batch and its result, and deletion instruction and confirm;
  - the golden vectors produced by T014.

  Target: docs/contract-pack/v1/. Deps: T013, T014. ~5h
- [X] T016 Produce the test-only TLS material (a test CA, current and backup leaf keys) with their SPKI SHA-256 pins, and the mandatory exemption baseline. The baseline is the single source later seeded by T107 and embedded by the agent installer (G3). No production keys or secrets. Target: docs/contract-pack/v1/tls/ and docs/contract-pack/v1/exemption-baseline.json. Deps: T015. ~3h
- [X] T017 Record the external review status of the Contract Pack for the agent, Dashboard, and Tray teams. This stays **PENDING external sign-off** and is tracked separately from backend completion. Target: docs/contract-pack/v1/SIGNOFF.md. Deps: T016. ~1h

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: The shared platform every story needs, plus the *minimum* audit foundation, because
US1 already records security events and policy audit records. No story work starts until this
checkpoint passes.

### Tests (RED)

- [X] T018 [P] Write Settings validation tests: missing or malformed keys, `OGK_ENV` values, production without TLS material, worker settings. Target: tests/unit/platform/test_config.py. Deps: T002. ~2h
- [X] T019 [P] Write security primitive tests:
  - AES-GCM: AAD binding, key-id rotation, tamper detection;
  - HMAC blind index;
  - 256-bit token generation;
  - Ed25519 sign and verify against a golden vector;
  - Argon2id parameters and rehash.

  Target: tests/unit/platform/test_security_primitives.py. Deps: T002. ~3h
- [X] T020 [P] Write JSON log and redaction tests: password, token, cookie, authorization, csrf, subject, key, and fingerprint values are never emitted, and bodies and query strings are never logged. Target: tests/unit/platform/test_logging_redaction.py. Deps: T002. ~2h
- [X] T021 [P] Write DB and UoW tests:
  - pragmas (WAL, `foreign_keys`, `synchronous=FULL`, `busy_timeout`) and the startup FK self-check;
  - `BEGIN IMMEDIATE` commit and rollback;
  - `on_commit` runs only after commit;
  - bounded `SQLITE_BUSY` retry ending in 503 `DATABASE_BUSY`.

  Target: tests/integration/platform/test_db_uow.py. Deps: T002. ~3h
- [X] T022 [P] Write single-instance guard tests (research R-02, R-32):
  - `WEB_CONCURRENCY=2` and `OGK_WORKERS=2` exit with code 78 in `production` and `development`;
  - a second process failing to acquire `ogk.instance.lock` exits with code 78;
  - the lock is released after shutdown;
  - `testing` is exempt;
  - an existing `restore-pending` marker refuses startup.

  Target: tests/integration/platform/test_instance_guard.py. Deps: T002. ~3h
- [X] T023 [P] Write web primitive tests:
  - `ErrorResponse` carries `request_id` and never echoes values;
  - 422 responses carry field paths;
  - a 1 MiB body produces 413;
  - tampering with an HMAC cursor is rejected;
  - `RequestContext` resolves the trusted client IP, honoring `OGK_TRUSTED_PROXIES`, and never invents one (C1);
  - the idempotency helper: replay returns 200 with `Idempotent-Replayed`, and a body mismatch returns 422 `IDEMPOTENCY_KEY_REUSED` (R-31).

  Target: tests/unit/platform/test_web_primitives.py. Deps: T002. ~3h
- [X] T024 [P] Write shared value object tests: the `OwnerScope` variants, IANA `TimeZone` validation, `UtcInstant`, `LocalDate`. Target: tests/unit/shared/test_value_objects.py. Deps: T002. ~2h
- [X] T025 [P] Write auth guard tests: each route family accepts exactly one principal kind, access is denied by default, the role guard works, and CSRF comparison is constant-time. Target: tests/unit/platform/test_auth_guards.py. Deps: T002. ~2h
- [X] T026 [P] Write tests for the sliding-window rate limiter (trusted-proxy handling) and the job runner (an overlapping run is a no-op, lease expiry, safe-point cancellation). Target: tests/unit/platform/test_ratelimit_jobs.py. Deps: T002. ~2h
- [X] T027 [P] Write audit foundation tests:
  - a per-household hash chain;
  - `record_*` participates in the caller's UoW (a rollback removes both the business write and the audit row);
  - the hash covers plaintext values, and a non-`SYSTEM` record without a source IP is rejected (C1);
  - triggers abort UPDATE and DELETE on audit tables, except a delete while the owner is `PURGING`.

  Target: tests/integration/audit/test_atomic_audit.py. Deps: T002. ~3h
- [X] T028 [P] Write TLS context tests: minimum `TLSv1_2`, and `production` without a certificate or key refuses to start (NFR-001). Target: tests/security/test_tls_config.py. Deps: T002. ~1h
- [X] T029 [P] Write `ogk keys generate` tests: refuses `OGK_ENV=production`, never overwrites existing values without `--force`, and emits valid key material with key ids (research R-36). Target: tests/unit/platform/test_keys_cli.py. Deps: T002. ~1h

### Implementation (GREEN)

- [X] T030 Implement Settings with pydantic-settings, validated at startup, to pass T018. Target: src/ogk/platform/config.py. Deps: T004, T018. ~3h
- [X] T031 [P] Implement the `Clock` and `IdGenerator` ports with system and fake implementations, used by every later test. Target: src/ogk/platform/clock.py and src/ogk/platform/ids.py. Deps: T004. ~1h
- [X] T032 [P] Implement the security primitives: AES-GCM cipher, HMAC index, token generator, Ed25519 signer, Argon2id hasher. Must pass T019. Target: src/ogk/platform/security/. Deps: T004, T019. ~6h
- [X] T033 [P] Implement the JSON formatter and redaction filter to pass T020. Target: src/ogk/platform/logging.py. Deps: T004, T020. ~3h
- [X] T034 [P] Implement the shared value objects and the `DomainError` hierarchy to pass T024. Target: src/ogk/shared/domain/. Deps: T004, T024. ~3h
- [X] T035 Implement the engine and session factory, the pragmas and startup FK self-check, the `UtcInstant`, `Uuid`, and `LocalDate` TypeDecorators, and a declarative base with naming conventions (part of T021). Target: src/ogk/platform/db/. Deps: T021, T030. ~4h
- [X] T036 Implement the UnitOfWork (ADR-0005): `BEGIN IMMEDIATE`, `on_commit` callbacks dispatched to the event loop through anyio, and a bounded busy retry. Must pass T021. Target: src/ogk/platform/db/uow.py. Deps: T035. ~4h
- [X] T037 Configure the Alembic environment: batch mode for SQLite, naming conventions, and a migration lock. Target: migrations/env.py and alembic.ini. Deps: T035. ~2h
- [X] T038 Implement the web primitives to pass T023: error handlers, request-id and logging middleware (replacing Uvicorn's access log), the body limit, cursor pagination, the idempotency key and request-hash helper, and the `RequestContext` (request id, trusted client IP, principal) from which use cases build an `AuditContext` (C1). Target: src/ogk/platform/web/. Deps: T023, T033, T034. ~5h
- [X] T039 Implement authorization infrastructure to pass T025: principal types, the `PrincipalResolver` port (session, device, and child-view resolvers are registered later), route-family and role guards, and the CSRF verifier. Target: src/ogk/platform/web/auth_guards.py and src/ogk/platform/web/csrf.py. Deps: T025, T038. ~4h
- [X] T040 [P] Implement the in-memory sliding-window rate limiter keyed by trusted client IP, to pass T026. Target: src/ogk/platform/ratelimit.py. Deps: T026, T030. ~2h
- [X] T041 Implement the periodic job runner (asyncio tasks, execution in the thread pool, `job_leases`) to pass T026. Target: src/ogk/platform/jobs.py. Deps: T026, T036. ~3h
- [X] T042 [P] Implement the single-instance guard to pass T022: worker-count check, exclusive `fcntl`/`msvcrt` lock on `<data dir>/ogk.instance.lock`, exit code 78, the testing exemption, and the `restore-pending` marker check. Target: src/ogk/platform/instance.py. Deps: T022, T030. ~3h
- [X] T043 [P] Implement the TLS `SSLContext` builder (minimum TLS 1.2, modern ciphers) used by `ogk serve`, to pass T028. Target: src/ogk/platform/security/tls.py. Deps: T028, T032. ~2h
- [X] T044 Write migration `0001_identity_audit`. Target: migrations/versions/0001_identity_audit.py. Deps: T037, T027. ~5h
  - **Fields** (data-model.md):
    - `users.id`, `users.role`, `users.email_index`, `users.email_enc`, `users.display_name_enc`, `users.password_hash`, `users.must_change_password`, `users.temp_password_expires_at`, `users.status`, `users.failed_login_count`, `users.locked_until`, `users.password_changed_at`, `users.created_by_user_id`, `users.version`;
    - `sessions.user_id`, `sessions.token_hash`, `sessions.csrf_token_hash`, `sessions.expires_at`, `sessions.revoked_at`, `sessions.password_change_only`;
    - `security_events.type`, `security_events.user_id`, `security_events.device_id`, `security_events.occurred_at`, `security_events.source_ip_enc`, `security_events.reason_code`;
    - `admin_audit_records.actor_user_id`, `admin_audit_records.action`, `admin_audit_records.target_type`, `admin_audit_records.target_id`, `admin_audit_records.occurred_at`, `admin_audit_records.source_ip_enc`, `admin_audit_records.previous_value`, `admin_audit_records.new_value`, `admin_audit_records.prev_hash`, `admin_audit_records.record_hash`;
    - `policy_audit_records.parent_id`, `policy_audit_records.seq`, `policy_audit_records.child_id`, `policy_audit_records.policy_id`, `policy_audit_records.device_id`, `policy_audit_records.action`, `policy_audit_records.policy_version`, `policy_audit_records.actor_user_id`, `policy_audit_records.actor_role`, `policy_audit_records.occurred_at`, `policy_audit_records.source_ip_enc`, `policy_audit_records.previous_value`, `policy_audit_records.new_value`, `policy_audit_records.prev_hash`, `policy_audit_records.record_hash`, including the CHECK `actor_role = 'SYSTEM' OR source_ip_enc IS NOT NULL` (C1) and the full `policy_audit_records.action` CHECK with `DATASET_CHANGED` (P-1), so no later rebuild of this table is needed (M2);
    - `job_leases.name`, `job_leases.owner`, `job_leases.lease_until`.
  - **Triggers**: UPDATE aborts on all three audit tables; DELETE on `policy_audit_records` requires the owner to be `PURGING`; deletes on admin audit and security events are limited to the retention window; security events may only have `user_id` or `device_id` set to NULL.
  - **Narrowed for this revision**: the `security_events.device_id` FK is added in T088, which must re-create these triggers (M2).
- [X] T045 Implement the audit foundation to pass T027 (ADR-0005):
  - domain: `PolicyAuditRecord`, `AdminAuditRecord`, `SecurityEvent`, `HashChain`;
  - SQLAlchemy models and repositories;
  - the transactional `public.py` API: `record_policy_change`, `record_admin_action`, `record_security_event`. Each takes an `AuditContext` (actor, role, trusted source IP), and the hash covers plaintext values (R-14).

  Target: src/ogk/modules/audit/. Deps: T044, T036, T032. ~5h
- [X] T046 [P] Write health endpoint tests (FR-086): `live` and `ready` work, the response is only `{status}`, and an unreachable DB or a migration head mismatch produces 503. Target: tests/api/platform/test_health.py. Deps: T002. ~1h
- [X] T047 Implement the app factory and lifespan (instance guard, engine, job runner, connection-registry slot, graceful shutdown, the docs-exposure flag), the composition-root skeleton, and the CLI commands `serve` (TLS through T043, `--workers 1`) and `maintenance run <job>`. Target: src/ogk/main.py, src/ogk/bootstrap.py, src/ogk/cli.py. Deps: T036, T038, T039, T041, T042, T043. ~5h
- [X] T048 Implement `ogk keys generate` to pass T029. Target: src/ogk/platform/security/keys_cli.py and src/ogk/cli.py. Deps: T029, T047, T032. ~2h
- [X] T049 Implement the health endpoints to pass T046. Target: src/ogk/platform/health.py. Deps: T046, T047. ~2h
- [X] T050 Implement the test infrastructure:
  - a temporary SQLite file per module, migrated once and copied for each test;
  - FakeClock and id fixtures;
  - app and client factories (`OGK_ENV=testing`) using an `https://testserver` base URL, so `Secure` cookies are sent (L3);
  - conversion of `red` tests into strict expected failures (R-34);
  - principal factories;
  - `req` marker enforcement.

  Target: tests/conftest.py. Deps: T037, T047. ~4h
- [X] T051 Implement the contract-test harness: load contracts/openapi.yaml, validate response bodies against component schemas with `jsonschema`, and provide `assert_error(code)`. Target: tests/api/conftest.py. Deps: T050. ~3h
- [X] T052 [P] Write the schema-at-head test: at migration head, every trigger, CHECK, UNIQUE, and FK listed in data-model.md exists. It is extended whenever a migration task lands (T066, T088, T107, T135, T146, T161). Target: tests/integration/platform/test_schema_at_head.py. Deps: T050. ~2h
- [X] T053 [P] Write the bootstrap wiring test: every port declared in a module's `application/ports.py` is bound exactly once in `bootstrap.py` (R-33). Target: tests/integration/test_bootstrap_wiring.py. Deps: T050. ~1h
- [X] T054 [P] Implement the progressive traceability checker and its manifest (research R-34):
  - `--mode milestone`: every requirement of a `done` story needs a passing, non-`red` test tagged `req(...)`; `in_progress` stories may use tagged `red` tests; `pending` requirements are listed;
  - `--mode release`: 100 % of mandatory requirements; only `external` items may stay pending;
  - the manifest starts with every story `pending`.

  Target: scripts/check_traceability.py and tests/traceability/manifest.yml. Deps: T002. ~4h

**Checkpoint (M0)**: the app boots, the guard refuses more than one worker, the audit foundation is atomic, `ogk keys generate` works, and the milestone-mode gates are green. RED tests may exist only for the active story.

---

## Post-M0 gate: Cloud staging safeguards (Option A, approved 2026-11-29)

**Goal**: cloud health-only staging cannot execute business migrations, initialize business
services, or start business jobs, even when Phase 3 code is part of the build (research R-38,
ADR-0021). **Start only after M0 is closed** (an actual GitHub Actions run passes). **Finish and
have it reviewed before T066.** Until then, only M0-based builds may be deployed to cloud staging.
This is not a user story and enables no business feature.

- [X] T257 Make cloud health-only staging fail closed, following docs/deployment/option-a-staging-composition.md. Write the regression tests first and confirm they fail for the intended reason, then implement inside the existing application factory:
  - staging composes only the approved health routes: no business services, authentication handlers (principal resolvers), or background jobs; the request-level health-only allowlist stays;
  - startup refuses unexpected routes, services, resolvers, jobs, or database revisions;
  - staging uses an explicitly approved database revision, initially `0001`, and never migrates to the latest schema: an empty database is initialized to that revision only, an existing database at any other revision is refused, nothing is ever downgraded, and readiness checks the approved revision;
  - local development, testing, and production keep full composition and the schema-at-head requirement;
  - the tests show that, with a later revision, a business service, and a business job present, staging runs none of them (the STG-4 condition).

  Target: tests/integration/platform/test_staging_composition.py, src/ogk/platform/config.py, src/ogk/platform/db/migrate.py, src/ogk/platform/health.py, src/ogk/main.py, src/ogk/bootstrap.py, and src/ogk/asgi.py. Deps: T044, T047, T049, T054. ~6h

**Checkpoint (staging safeguards)**: T257 passes every quality gate and has been reviewed. It does
not authorize deploying stateful business features (STG-4), and STG-6 still blocks authentication,
IP-based rate limiting, and business audit operations on cloud staging.

---

## Phase 3: User Story 1: Parent accounts, authentication, child profiles, household isolation (Priority: P1) 🎯 MVP

**Goal**: an admin provisions a parent. The parent signs in with a temporary password, must change
it, and then manages child profiles. No household can ever reach another household's data.

**Independent test**: quickstart Q1 and Q2 using two provisioned parents; spec scenarios
US1.1 – US1.22 (renumbered by the 2026-11-30 spec revision; the original T056 covered the former
US1.1 – US1.10).

### Tests (RED)

- [X] T055 [P] [US1] Write the authorization matrix harness. It enumerates every registered route against every principal kind (none, parent, other parent, admin, device, child-view), checks each against `x-authorization`, and grows automatically as routes are added (FR-008, FR-009). It reads the structured `x-authorization` objects in openapi.yaml (P-3). Target: tests/security/test_authz_matrix.py. Deps: T051. ~3h
- [X] T056 [P] [US1] Write journey-level acceptance tests (endpoint detail stays in the contract tests, U2) for Q1 (provisioning, the temporary-password gate, cross-household 404) and Q2 (lockout), covering the former US1.1 – US1.10; tags renumbered by T265 to US1.1, US1.3, US1.5, US1.7, US1.9 – US1.12, US1.14 – US1.16, US1.19, US1.20 (finding I6). Target: tests/acceptance/test_q01_q02_accounts.py. Deps: T051 (uses the `contract` fixture; corrected 2026-11-30). ~3h
- [X] T057 [P] [US1] Write auth contract tests:
  - login, logout, session, and password change;
  - cookie flags `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/api`;
  - 401 `INVALID_CREDENTIALS`, 423, 429, and 403 `CSRF_FAILED`. (The 423 part is superseded by T258: a locked account now returns 401.)

  Target: tests/api/identity/test_auth_contract.py. Deps: T051. ~3h
- [X] T058 [P] [US1] Write admin provisioning contract tests:
  - 201 returns the one-time temporary password;
  - 409 `EMAIL_ALREADY_EXISTS`;
  - `Idempotency-Key` is **not** honored on this endpoint (R-31);
  - the list returns account metadata only;
  - temporary-password reset works.

  Target: tests/api/identity/test_admin_provisioning.py. Deps: T051. ~2h
- [X] T059 [P] [US1] Write children contract tests:
  - create with `Idempotency-Key`: a replay returns 200 with the header, a different body returns 422 `IDEMPOTENCY_KEY_REUSED`;
  - extra personal fields return 422 (FR-013);
  - a `version` mismatch returns 409;
  - the list is paginated.

  Target: tests/api/households/test_children.py. Deps: T051. ~3h
- [X] T060 [P] [US1] Write domain tests:
  - password policy: 10–128 characters, not equal to the email;
  - lockout: 5 failures lock the account for 15 min, and a correct password is rejected while locked;
  - the temporary password expires after 72 h.

  Target: tests/unit/identity/test_password_and_lockout.py. Deps: T002. ~2h
- [X] T061 [P] [US1] Write child entity tests: minimization, age band, time zone. Target: tests/unit/households/test_child.py. Deps: T002. ~1h
- [X] T062 [P] [US1] Write session security tests:
  - 12 h absolute expiry;
  - logout revokes the session on the server;
  - a password change revokes other sessions;
  - unknown and wrong-password logins take the same time (dummy hash);
  - security events contain no secrets.

  Target: tests/security/test_sessions.py. Deps: T050. ~3h
- [X] T063 [P] [US1] Write CSRF, IP rate-limit (20 per 15 min), and `PASSWORD_CHANGE_REQUIRED` gate tests. Target: tests/security/test_csrf_ratelimit_gate.py and tests/security/conftest.py (re-exports the `contract` fixture). Deps: T051 (corrected 2026-11-30). ~2h
- [X] T064 [P] [US1] Write household isolation tests: Parent B on every route for Parent A's child receives 404 with no existence leak (SC-001, SC-010). Target: tests/security/test_household_isolation.py. Deps: T050. ~2h
- [X] T065 [P] [US1] Write a no-plaintext-PII test: an inspection of the raw database file shows no readable email or display name (NFR-003). Target: tests/integration/identity/test_no_plaintext_pii.py. Deps: T050. ~1h

### Implementation (GREEN)

- [X] T066 [US1] Write migration `0002_households` for data-model.md children.parent_id, children.display_name_enc, children.age_band, children.time_zone, children.idempotency_key, children.request_hash, children.version, plus UQ `(id, parent_id)`. Target: migrations/versions/0002_households.py. Deps: T044, T257. ~2h
- [X] T067 [P] [US1] Implement the identity domain to pass T060: the User aggregate and the `EmailAddress`, `Password`, and `Role` value objects, lockout rules, and errors. Target: src/ogk/modules/identity/domain/. Deps: T060, T034. ~4h
- [X] T068 [US1] Implement identity infrastructure: user and session models and repositories, encrypted `users.email_enc` and `users.display_name_enc`, and the `users.email_index` blind index (data-model.md). Must pass T065. Target: src/ogk/modules/identity/infrastructure/. Deps: T067, T044, T032. ~4h
- [X] T069 [US1] Implement identity use cases to pass T057, T058, T062, T063:
  - `Login`, `Logout`, `GetSession`, `ChangePassword`;
  - `ProvisionParent`, `ResetTemporaryPassword`, `BootstrapAdmin`;
  - security events through `audit.public`, admin audit records for provisioning.

  Target: src/ogk/modules/identity/application/. Deps: T068, T045, T040. ~6h
- [X] T070 [US1] Implement identity routers and register the session `PrincipalResolver`:
  - `/auth/*`, `/parents/me`;
  - `POST` and `GET /admin/parents`, `POST /admin/parents/{id}/temporary-password`.

  Target: src/ogk/modules/identity/presentation/. Deps: T069, T039. ~5h
- [X] T071 [US1] Implement the `ogk admin create` CLI command (password prompt, at least 10 characters). Target: src/ogk/cli.py. Deps: T069. ~1h
- [X] T072 [P] [US1] Implement the households domain to pass T061: the `Child` entity and an `OwnerScope`-aware `ChildRepository` Protocol. Target: src/ogk/modules/households/domain/. Deps: T061, T034. ~2h
- [X] T073 [US1] Implement households infrastructure: models and a scoped repository that adds a `parent_id` predicate to every query (R-28). Target: src/ogk/modules/households/infrastructure/. Deps: T072, T066. ~3h
- [X] T074 [US1] Implement households use cases to pass T059 and T064: `CreateChild` (idempotent), `UpdateChild` (versioned), `GetChild`, `ListChildren`. Add `public.py` exposing ownership and a time-zone reader. Target: src/ogk/modules/households/application/ and src/ogk/modules/households/public.py. Deps: T073, T038. ~3h
- [X] T075 [US1] Implement the households routers `/children` and `/children/{id}`. Target: src/ogk/modules/households/presentation/. Deps: T074, T070. ~2h
- [X] T076 [US1] Implement the `cleanup_auth` job for expired or revoked sessions (24 h after expiry). Target: src/ogk/modules/identity/application/cleanup.py. Deps: T069, T041. ~1h
- [X] T077 [US1] Wire identity and households in the composition root. Mark US1 `done` in the manifest: T055 and T056 – T065 pass, no `red` tests remain for US1, and the milestone-mode gates are green. Target: src/ogk/bootstrap.py. Deps: T070, T071, T075, T076. ~3h

### Follow-up: Session 2026-11-30 clarifications and analysis (US1 reopened)

US1 is `in_progress` again in the manifest. T055 – T077 stay ticked for what they delivered; these
tasks change the behavior that the clarifications superseded. Run them before Phase 4.

- [X] T258 [US1] (RED) Write the locked-account tests (FR-003, US1.9, US1.10):
  - a locked account, a wrong password, and an unknown email give the same `401 INVALID_CREDENTIALS`, the same headers (no `Retry-After`), and the same number of hash verifications (extend tests/security/test_sessions.py);
  - replace the 423 assertions in tests/api/identity/test_auth_contract.py and tests/acceptance/test_q01_q02_accounts.py;
  - domain: the counter resets on success and when a lock expires, and four failures followed by one failure 30 days later still lock the account (no decay) in tests/unit/identity/test_password_and_lockout.py.

  Deps: T057, T060, T062. ~2h
- [X] T259 [US1] (GREEN) Make a locked sign-in indistinguishable to pass T258: run the dummy hash verification on the locked path, raise `InvalidCredentials`, keep security event `LOGIN_FAILED` with reason `ACCOUNT_LOCKED`, and remove `AccountLocked` and its 423 mapping. Target: src/ogk/modules/identity/application/auth.py, src/ogk/modules/identity/domain/errors.py, src/ogk/modules/identity/presentation/routers.py. Deps: T258. ~2h
- [X] T260 [US1] (RED) Write the idle-timeout tests (FR-005, US1.7): a session unused for more than 30 minutes returns `401 SESSION_EXPIRED`; requests with `X-OGK-Background: 1` do not refresh `last_used_at`; `last_used_at` is written at most once per 60 s; the 12 h absolute limit still applies to an active session. Target: tests/security/test_sessions.py and tests/unit/identity/test_password_and_lockout.py. Deps: T062. ~2h
- [X] T261 [US1] Amend the unreleased migration `0002_households` for data-model.md sessions.last_used_at, children.created_at, children.deleted_at, and the household_audit_records table with its no-update and purge-only delete triggers; extend `EXPECTED` in the schema-at-head test. Staging stays pinned at `0001`. Target: migrations/versions/0002_households.py and tests/integration/platform/test_schema_at_head.py. Deps: T066, T052. ~3h
- [X] T262 [US1] (GREEN) Implement the idle timeout to pass T260: `Session.last_used_at`, the 30-minute check in `ResolveSession` (idle or 12 h expiry returns `401 SESSION_EXPIRED` once and revokes the session; update the existing 12 h test from `UNAUTHENTICATED` first, as a RED step), and a throttled touch in a separate short transaction that skips background requests. Target: src/ogk/modules/identity/domain/model.py, src/ogk/modules/identity/application/auth.py, src/ogk/modules/identity/infrastructure/repositories.py, src/ogk/modules/identity/presentation/resolver.py. Deps: T260, T261. ~3h
- [X] T263 [US1] (RED) Write the account and child-profile audit tests (FR-073a, US1.21): password change, profile update, child create and update each write one household audit record in the same transaction (actor, time, trusted IP, previous and new values); email, display names, age band, and time zone appear only as `"[changed]"`, so the records hold no child data; no secret appears; UPDATE is refused and DELETE is refused unless the owner is `PURGING`; the admin audit values for provisioning and temporary-password reset follow the same marker rule. Target: tests/integration/audit/test_household_audit.py. Deps: T051. ~3h
- [X] T264 [US1] (GREEN) Implement the household audit writer in the audit module (exposed through `audit/public.py`, with the per-household hash chain) and call it from `ChangePassword`, `UpdateProfile`, `CreateChild`, and `UpdateChild`, to pass T263. Target: src/ogk/modules/audit/, src/ogk/modules/identity/application/, src/ogk/modules/households/application/. Deps: T263, T261. ~4h
- [X] T265 [US1] Update quickstart Q2 evidence and the `req` tags of the US1 tests to the new scenario numbering, then mark US1 `done` again in the manifest once T258 – T264 pass and the milestone-mode gates are green. Target: tests/traceability/manifest.yml. Deps: T259, T262, T264. ~1h

**Checkpoint (M1a)**: US1 is fully testable on its own.

---

## Phase 4: User Story 2: Secure device enrollment and device identity (Priority: P1) 🎯 MVP

**Goal**: pairing codes, atomic enrollment with recorded consent, device and child-view tokens,
and revocation that takes effect immediately over REST. The WebSocket half of revocation is verified in US3, when the endpoint exists (R-37).

**Independent test**: quickstart Q3 and Q4 with the simulated agent; spec scenarios US2.1 – US2.27 (T292).

### Tests (RED)

- [X] T078 [P] [US2] Write journey-level acceptance tests for Q3 (enrollment) and Q4 (revocation), covering US2.1 – US2.7 (old numbering; see T292). Target: tests/acceptance/test_q03_q04_enrollment_revocation.py. Deps: T050. ~2h Done 2026-12-05 with T292, in the current numbering US2.1 – US2.27 (tests/acceptance/test_q03_q04_enrollment_revocation.py).
- [X] T079 [P] [US2] Write enrollment contract tests:
  - code format, at most 3 active codes, consent required;
  - `/device/enrollments` returns the uniform 400 `PAIRING_CODE_INVALID`, 409 `DEVICE_ALREADY_ENROLLED`, or 429;
  - the response fields, including the signing key.

  Target: tests/api/devices/test_enrollment.py. Deps: T051. ~3h
- [X] T080 [P] [US2] Write device management contract tests: get, rename (version), revoke, remove, the child's device list, and 404 across households. Target: tests/api/devices/test_device_management.py. Deps: T051. ~2h
- [X] T081 [P] [US2] Write pairing-code and device-lifecycle domain tests: the Crockford alphabet, normalization, the 10-minute boundary, single use, and `ACTIVE → REVOKED → REMOVED`. Target: tests/unit/devices/test_pairing_and_lifecycle.py. Deps: T002. ~2h
- [X] T082 [P] [US2] Write the concurrent enrollment race test: 10 threads using one code produce exactly one success (SC-002). Target: tests/concurrency/test_enrollment_race.py. Deps: T050. ~2h
- [X] T083 [P] [US2] Write device token tests:
  - access tokens expire after 15 min;
  - refresh rotates the token;
  - reuse revokes the family and records `DEVICE_REFRESH_REUSE`;
  - fingerprint binding;
  - refresh is limited to 30 requests per 10 minutes per device (L1, R-09);
  - a revoked device receives 403 (FR-020 – FR-022);
  - a refresh token expires 90 days after issue, and each refresh issues one with a fresh 90 days (US2.24).

  Target: tests/security/test_device_tokens.py. Deps: T050. ~3h
- [X] T084 [P] [US2] Write durable refresh-retry tests (R-10):
  - the same key within 60 s with an unused successor returns a fresh pair, and the successor is revoked;
  - this works across app re-creation;
  - after 60 s, with a different key, or once the successor has been used, the result is `REFRESH_REUSED`.

  Target: tests/security/test_refresh_grace_reissue.py. Deps: T050. ~2h
- [X] T085 [P] [US2] Write child-view token tests: issued only through a device token, isolated route families in both directions, 15 min TTL, `/child-view/me`, and revocation ends child-view access (FR-011). Target: tests/security/test_child_view_tokens.py. Deps: T050. ~2h Done 2026-12-05: 11 tests (issue only through a device ACCESS token; route families isolated both ways; 15 min TTL with 200 at 14:59 and 401 at 15:00; `/child-view/me`; revoke and remove end child-view access; only hashes stored).
- [X] T086 [P] [US2] Write port-invocation tests for revocation: a fake `DeviceConnectionTerminator` and a fake `DeviceLifecycleListener` are each called exactly once after commit with the device id, and never after a rollback (D1). Target: tests/unit/devices/test_revocation_ports.py (written as tests/integration/devices/test_revocation_ports.py: it needs the database to show the call happens after commit). Deps: T002. ~1h
### Implementation (GREEN)

- [X] T087 [P] [US2] Implement the simulated-agent foundation: HTTP and WS transports, a hook for verifying the pinned signing key, and a local state store holding tokens, an event queue with stable `event_id`s, executed command ids, local tombstones, and the applied revision. Add a CLI entry point. Target: tests/agent_sim/client.py, tests/agent_sim/state.py, tests/agent_sim/__main__.py. Deps: T050. ~5h Done 2026-12-05: HTTP and WebSocket transports (the WS one tested against a stand-in endpoint until the gateway, US3), `PolicyVerifier` (pinned Ed25519 key, own device id, anti-rollback; passes the Contract Pack golden vectors), an atomic JSON state store (tokens, event queue with stable `event_id`s, executed command ids, tombstones, applied revision) and `python -m tests.agent_sim` (tests/sim_agent/test_agent_foundation.py).
- [X] T088 [US2] Write migration `0003_devices`. Target: migrations/versions/0003_devices.py. Deps: T066. ~4h
  - **Fields** (data-model.md):
    - `enrollment_codes.code_hash`, `enrollment_codes.parent_id`, `enrollment_codes.child_id`, `enrollment_codes.consent_text_version`, `enrollment_codes.expires_at`, `enrollment_codes.consumed_at`, `enrollment_codes.consumed_device_id`, `enrollment_codes.revoked_at`;
    - `devices.parent_id`, `devices.child_id`, `devices.fingerprint_hmac`, `devices.name`, `devices.agent_version`, `devices.os_version`, `devices.status`, `devices.consent_by_user_id`, `devices.consent_at`, `devices.consent_text_version`, `devices.command_seq`, `devices.enrolled_at`, `devices.revoked_at`, `devices.removed_at`, `devices.version`;
    - `device_credentials.device_id`, `device_credentials.kind`, `device_credentials.token_hash`, `device_credentials.family_id`, `device_credentials.expires_at`, `device_credentials.used_at`, `device_credentials.rotation_key`, `device_credentials.replaced_by_id`, `device_credentials.revoked_at`;
    - `device_status.device_id`, `device_status.last_heartbeat_at`, `device_status.reported_state`, `device_status.applied_effective_revision`, `device_status.reported_at`;
    - `device_daily_usage.device_id`, `device_daily_usage.local_date`, `device_daily_usage.child_id`, `device_daily_usage.used_sec`.
  - **Constraints**: the partial UQ on `devices.fingerprint_hmac` and the composite FK `(child_id, parent_id)`.
  - **Also**: add the `security_events.device_id` FK deferred from T044 with a batch alter, and **re-create** the `security_events` immutability and retention-window triggers dropped by the SQLite table rebuild (M2). Extend T052 (schema-at-head) to assert them.

- [X] T089 [P] [US2] Implement the devices domain to pass T081: the Device aggregate, `EnrollmentCode`, `PairingCode`, `Fingerprint`, and `DeviceCredential` (kinds, families, rotation and grace rules). Target: src/ogk/modules/devices/domain/. Deps: T081, T034. ~4h
- [X] T090 [US2] Implement devices infrastructure: scoped repositories, and a token lookup joined to an `ACTIVE` device. Target: src/ogk/modules/devices/infrastructure/. Deps: T089, T088. ~4h Done 2026-12-05: scoped repositories (groups a-f) and the CHILD_VIEW token lookup joined to an `ACTIVE` device (group h).
- [X] T091 [US2] Implement `IssueEnrollmentCode`, `EnrollDevice` (atomic code consumption, registration, consent, credentials, and a security event), `AuthenticateDevice`, and `AuthenticateChildView`, to pass T079 and T082. Target: src/ogk/modules/devices/application/. Deps: T090, T045, T040. ~4h Done 2026-12-05: `AuthenticateChildView` added in group (h) (src/ogk/modules/devices/application/child_view.py); the rest in groups (b)-(c).
- [X] T092 [US2] Implement `RefreshDeviceTokens` (rotation, reuse detection, the persisted `rotation_key` grace re-issue, and the limit of 30 requests per 10 minutes per device) and `IssueChildViewToken`, to pass T083 – T085. Target: src/ogk/modules/devices/application/tokens.py. Deps: T091. ~4h Done 2026-12-05: `IssueChildViewToken` (CHILD_VIEW credential, 15 min, hash only) passes T085.
- [X] T093 [US3] Implement `RevokeDevice` and `RemoveDevice`, `RenameDevice`, and list and get (D1, R-33): Status 2026-12-05: rename, revoke, remove, list and get are done, with both ports and their no-op bindings (T080, T086, T285 pass); `DeviceDirectory` in `devices/public.py` remains, for its first consumer (US3/US6). Checked 2026-12-05 (group h): no US2 code consumes it, so it stays open. Re-tagged US2 → US3 on 2026-12-05: its first consumer is T110's `DeviceScopeReader` (device ownership, status and child; R-33); the next command `seq` is first read by US6 (T158 onward). The US2 parts above were delivered and verified in US2.
  - revoke and remove revoke every credential inside the transaction;
  - after commit they call the consumer-owned `DeviceConnectionTerminator` and `DeviceLifecycleListener` ports, which are defined here;
  - `devices/public.py` exposes `DeviceDirectory` (ownership, status, next command `seq`);
  - a no-op terminator is bound until the gateway adapter exists (T122).

  Must pass T080 and T086. The real socket close is verified by T119 at T122. Target: src/ogk/modules/devices/application/revoke_remove.py, src/ogk/modules/devices/application/ports.py, src/ogk/modules/devices/public.py. Deps: T092, T086. ~3h
  Done 2026-12-09: (group e) `DeviceDirectory` in devices/public.py, implemented by devices/infrastructure/directory.py: a household's device (child, status, `command_seq`, last applied revision; `DELETION_PENDING` and other households' devices are missing) and a child's ACTIVE devices. First consumer: T111.
- [X] T094 [US2] Implement the device routers and register the Bearer device and child-view `PrincipalResolver`s: Status 2026-12-05: done. The Bearer device and child-view `PrincipalResolver`s are registered in `register_business_resolvers`; the authorization matrix now runs with real device and child-view tokens.
  - the parent device routes;
  - `/device/enrollments`, `/device/tokens/refresh`, `/device/child-view-tokens`;
  - `/child-view/me`.

  Target: src/ogk/modules/devices/presentation/. Deps: T093, T039. ~5h
- [X] T095 [US2] Extend `cleanup_auth` to expired credentials and enrollment codes. Target: src/ogk/modules/devices/application/cleanup.py. Deps: T091, T076. ~1h Done 2026-12-05 with T289's rule: credentials are deleted 24 h after expiry, revoked or not; pairing codes 24 h after expiry or use (src/ogk/modules/devices/application/cleanup.py, run inside `cleanup_auth`; tests/integration/devices/test_device_cleanup.py).
- [X] T096 [US2] Extend the simulated agent over REST: enroll, persist tokens, refresh with `Idempotency-Key` and grace retry, and handle 403 `DEVICE_REVOKED` with a local wipe. Target: tests/agent_sim/client.py. Deps: T087, T094. ~2h Done 2026-12-05: enroll, persisted tokens, refresh with `Idempotency-Key` and the lost-response retry, transparent refresh on 401 TOKEN_EXPIRED, child-view token for the Tray UI, and a local wipe on 403 `DEVICE_REVOKED`.
- [X] T097 [US2] Write and pass the simulated-agent REST integration test (enroll → refresh → revoke → 403 → local wipe). Wire US2 in bootstrap and mark it `done` in the manifest with the milestone-mode gates green. Target: tests/sim_agent/test_enroll_and_refresh.py. Deps: T096. ~2h Done 2026-12-05: tests/sim_agent/test_enroll_and_refresh.py (enroll → refresh → lost-response retry → child-view → revoke → 403 → wipe → re-enroll as a new device; refresh after revoke; removed device offline 10 days). US2 manifest status: see tests/traceability/manifest.yml.

**Checkpoint (M1)**: a parent provisions, signs in, creates a child, and enrolls the simulated
agent. Revocation is immediate.

---

## Phase 5: User Story 3: Screen-time policy authoring and distribution (Priority: P1) 🎯 MVP

**Regenerated 2026-12-07** by `/speckit-tasks` from the rewritten and clarified US3 (spec
US3.1 – US3.23, FR-089 – FR-100, SC-015 – SC-019), plan.md "User Story 3 Design Update",
research R-39 – R-48, and constitution 1.1.0. IDs T098 – T127 are kept with updated content;
new tasks are T303 – T333. T093 (US2 phase, re-tagged US3) stays where it is and is done in
group (e).

**Goal**: versioned, validated, signed, anti-rollback policies with a default for every child,
published atomically with their audit record, pushed over WebSocket, and reconciled through
heartbeats that also carry per-device usage.

**Independent test**: quickstart Q5, Q5a, Q5b, Q5c, Q6 and Q7 with the simulated agent; spec
scenarios US3.1 – US3.23 (T098). US3.23 (child-view policy and history) gets minimal read-only
routes here (T332, T333), extended later by T138 (US4) and T174 (US7). Propagation is measured on both paths
(SC-015).

**Groups**: (a) – (k) are implemented in order. Inside a group every RED task comes before the
GREEN task that cites it. Each group ends with a **gate run**:
`scripts/check_gates.py` (ruff, format, mypy, import contracts, contract drift, red markers,
traceability milestone) and the full suite on seeds 1, 2 and 3, with the RED output and the gate
output saved as `docs/evidence/us3-<group>-red.txt` and `docs/evidence/us3-<group>-gates.txt`
(counts only; no local paths).

### Group (a): acceptance journeys and migration 0005 schema

- [X] T098 [P] [US3] (RED) Write journey-level acceptance tests for the integrated skeleton M-S and for quickstart Q5 (WebSocket and heartbeat-only paths), Q5a (signed delivery, ETag and 304), Q5b (default policy and backfill), Q5c (usage and the 422 recovery), Q6 (conflict, invalid input, 503 without a client IP) and Q7 (anti-rollback and the revoke race), covering US3.1 – US3.23, tagged `red(story="US3")` until group (j). Target: tests/acceptance/test_q05_q07_policies.py. Deps: T050. ~4h Done 2026-12-07: 10 journeys, RED (`red(story="US3", task="T326")`); evidence docs/evidence/us3-a-red.txt. Red markers are allowed only for the one `in_progress` story (US3 from 2026-12-07); each names the task that turns it green, a story cannot be `done` while one remains, and an unexpected pass fails the run (scripts/check_gates.py, tests/unit/test_red_marker_rules.py).
- [X] T303 [P] [US3] (RED) Write migration 0005 schema tests on a database at 0004 holding children, devices, household audit rows and one legacy `SYSTEM` row: every new table and partial UQ exists at head; the `policy_versions` immutability triggers and both audit tables' immutability and purge triggers are re-created after the rebuilds; the CHECKs on `data-model.md policy_audit_records.actor_role`, `policy_audit_records.source_ip_enc`, `policy_audit_records.origin`, `policy_audit_records.origin_run_at`, `policy_audit_records.hash_version`, `household_audit_records.origin`, `household_audit_records.origin_run_at` and `household_audit_records.hash_version` reject bad raw INSERTs (IntegrityError, bypassing the application); the upgrade aborts when `policy_audit_records` holds any row; household rows, order and chains are unchanged and `ogk audit verify` stays green; downgrade then upgrade round-trips on 0004 data only, and a downgrade refuses with a clear message once any `hash_version` 3 household row exists, because 0004's CHECK allows only 1 and 2 (local tests only; the VPS never downgrades) (R-39, R-40, R-41). Extend T052 schema-at-head. Target: tests/integration/platform/test_migration_0005.py, tests/integration/platform/test_schema_at_head.py. Deps: T296. ~3h Done 2026-12-07: tests/integration/platform/test_migration_0005.py (39 tests) and the T052 rows for the ten new tables and both rebuilt audit tables; RED evidence docs/evidence/us3-a-red.txt. Also: the device and child purge cascades (see T107).
- [X] T107 [US3] (GREEN) Write migration `0005_policies` (schema part; the backfill step is T311), seeding `exempted_resources` from the Contract Pack baseline (T016), to pass T303. Target: migrations/versions/0005_policies.py. Deps: T303, T296, T016. ~6h Done 2026-12-07: migrations/versions/0005_policies.py and the models in policies, classification and audit. Deviations recorded in data-model.md §3.4: `policy_versions.created_at` (for `PolicyView.created_at`); the version delete trigger refuses while the policy exists (except the account purge), because the purge cascades delete the policy first; `device_policy_state.policy_id` is NO ACTION, not RESTRICT, so the child purge works. `policies` and `device_policy_state` are listed in devices `HANDLED_BY_PURGE`. The existing policy-audit writer states `hash_version` 1 until T307.
  - **Fields** (data-model.md):
    - `domain_categories.code`, `domain_categories.label` (seed the 6 rows);
    - `domain_classifications.domain`, `domain_classifications.category_code`, `domain_classifications.updated_by_user_id`;
    - `exempted_resources.kind`, `exempted_resources.value`, `exempted_resources.include_subdomains`, `exempted_resources.purpose`, `exempted_resources.label`, `exempted_resources.created_by_user_id`;
    - `system_revisions.name`, `system_revisions.revision`;
    - `policies.parent_id`, `policies.child_id`, `policies.scope`, `policies.device_id`, `policies.current_version`, `policies.retired_at` (partial UQs);
    - `policy_versions.policy_id`, `policy_versions.version`, `policy_versions.weekday_quota_min`, `policy_versions.weekend_quota_min`, `policy_versions.schedule_slots`, `policy_versions.safesearch_enabled`, `policy_versions.content_hash`, `policy_versions.created_by_user_id`;
    - `policy_app_rules.policy_version_id`, `policy_app_rules.action`, `policy_app_rules.match_type`, `policy_app_rules.value`, `policy_app_rules.reason`;
    - `policy_domain_rules.policy_version_id`, `policy_domain_rules.action`, `policy_domain_rules.domain`, `policy_domain_rules.include_subdomains`, `policy_domain_rules.reason`;
    - `policy_category_settings.policy_version_id`, `policy_category_settings.category_code`, `policy_category_settings.action`;
    - `device_policy_state.device_id`, `device_policy_state.policy_id`, `device_policy_state.policy_version`, `device_policy_state.effective_revision`, `device_policy_state.classification_revision`, `device_policy_state.exemption_revision`, `device_policy_state.compiled_revision`, `device_policy_state.compiled_document`, `device_policy_state.signature`, `device_policy_state.signing_key_id`.
  - **Audit rebuilds** (constitution 1.1.0 follow-up "origin columns"; R-39, R-40): rebuild `policy_audit_records` (abort unless empty) with `policy_audit_records.origin`, `policy_audit_records.origin_run_at`, `policy_audit_records.hash_version` and the `policy_audit_records.actor_role` / `policy_audit_records.source_ip_enc` CHECKs; rebuild `household_audit_records` with `household_audit_records.origin`, `household_audit_records.origin_run_at`, the extended `household_audit_records.hash_version` CHECK and the version-3 `household_audit_records.source_ip_enc` rule. Keep rows, order and chains; re-create every trigger on both tables.
  - **Triggers**: `policy_versions` immutability.

**Gate (a)**: T303 green; T098 red as expected.

### Group (b): constitution 1.1.0 audit follow-ups

- [X] T304 [P] [US3] (RED) Write audit-core tests: `AuditContext.system(origin, run_at)` is the only way to build a `SYSTEM` context and requires both values; household hash version 3 covers `origin` and `origin_run_at` (altering either, or relabelling a v3 row as v2, breaks verification; v1 and v2 rows still verify); the policy-chain hash formula (version 1) covers every column but the hashes; `ogk audit verify` reports household and policy chains together, counts only, and exits non-zero on a break in either (R-39, R-40; FR-100, SC-017). Also, one test each: an `AuditContext` with actor `DEVICE` requires `actor_device_id` and no user id; a `DEVICE` context without a source IP is accepted only with origin `refresh-reuse` and refused otherwise; the request-context check accepts a request with no resolvable client IP only for that refresh-reuse context, and still refuses PARENT, ADMIN and every other DEVICE write with 503 (FR-022a). Target: tests/integration/audit/test_audit_origin_and_policy_chain.py, tests/integration/audit/test_audit_verify_cli.py, tests/unit/shared/test_audit_context.py, tests/unit/platform/test_request_context.py. Deps: T107. ~4h Done 2026-12-07: tests/unit/shared/test_audit_context.py, tests/unit/platform/test_request_context.py, tests/integration/audit/test_audit_origin_and_policy_chain.py, test_audit_verify_cli.py (two lines, household and policy); T287/T297 expectations moved from hash version 2 to 3 (R-39). RED: docs/evidence/us3-b-red.txt.
- [X] T305 [P] [US3] (RED) Write the enforcing test for constitution 1.1.0 "SYSTEM is never request-triggered": a test fixture installs an insert listener on both audit tables for the whole API, security, acceptance and simulated-agent suites, and fails any request whose transaction writes an audit row with actor `SYSTEM`; a static check fails if `AuditContext.system(` is called outside `migrations/` and the scheduled-job modules (an AST scan of `src/`). Confirm it fails first by temporarily routing one request-triggered write through `SYSTEM` in a test double (FR-100, XII). Target: tests/architecture/test_system_actor_not_request_triggered.py, tests/conftest.py. Deps: T304. ~2h Done 2026-12-07: tests/architecture/test_system_actor_not_request_triggered.py (AST scan: `AuditContext.system(` only in modules defining `JOB_NAME`; guard test double; API refresh reuse under the guard, red until T308) and tests/_support/system_actor_guard.py, installed by tests/conftest.py for tests/api, security, acceptance and sim_agent: a SYSTEM household or policy audit insert raises inside the flush. RED: every refresh-reuse request in those suites.
- [X] T306 [P] [US3] (RED) Write the refresh-reuse audit test. Constitution 1.1.0 (R-39, approved 2026-12-07) names the refresh-reuse revocation as the one exception recorded with the device as actor, so T286's expectation changes from `SYSTEM` to `DEVICE` because the principle changed, not to make a test pass: after refresh reuse the device is REVOKED and the household audit record has `actor_type = 'DEVICE'`, `actor_device_id` = the device, the request's source IP when resolvable, origin `refresh-reuse` with `origin_run_at`, `hash_version` 3; with no resolvable client IP the revocation still happens and the record has no source IP; no `SYSTEM` record is written (FR-022a, US2.21). Update the matching T286 assertion in the same commit. Target: tests/security/test_device_revocation_list.py, tests/integration/audit/test_device_audit.py. Deps: T304. ~1.5h Done 2026-12-07: T286 (two tests: with and without a client address) and T287 updated, plus the US2 acceptance journey (US2.21 amended) and a new sim_agent reuse journey (with and without an address).
- [X] T307 [US3] (GREEN) Implement the audit-core changes to pass T304 (T305 turns green with T308): `AuditContext.system(origin, run_at)`; a `DEVICE` actor in `ActorRole` with `actor_device_id` (no user id); a device context may lack the source IP **only** with origin `refresh-reuse`; relax the request-context check in src/ogk/platform/web/request_context.py to exactly that case, keeping 503 for every other actor without a client IP; writers fill `household_audit_records.origin`, `household_audit_records.origin_run_at` and `household_audit_records.hash_version` 3 (data-model.md); the policy-chain writer and hash formula for `policy_audit_records` (data-model.md `policy_audit_records.hash_version`); `ogk audit verify` over both chains. Target: src/ogk/modules/audit/, src/ogk/shared/domain/audit_context.py, src/ogk/platform/web/request_context.py, src/ogk/cli.py. Deps: T304, T107. ~5h Done 2026-12-07: `AuditContext.system()` (private key; direct SYSTEM construction refused), `AuditContext.device()`, `REFRESH_REUSE`; `RequestContext.audit_context` refuses SYSTEM/DEVICE, `device_audit_context` goes ahead without an address only for origin `refresh-reuse`; household hash version 3 (origin, origin_run_at); policy formula 1 over every column but the hashes (incl. origin, origin_run_at, hash_version, created_at); `ogk audit verify` prints one line per chain kind and exits 1 on a break in either; docs/deployment/vps.md output updated. Note: the refresh route still passes the client IP to the use case, which builds the device context at revocation time (`AuditContext.device`, same rule).
- [X] T308 [US3] (GREEN) Change the US2 refresh-reuse revocation to the device actor with the IP when known and origin `refresh-reuse`, removing the module-level `SYSTEM` context from `devices/application/tokens.py`, to pass T306 and T305 (the last request-triggered `SYSTEM` write disappears here) and keep T083, T084, T286 green (FR-022a). Update SECURITY.md's refresh-reuse line. Target: src/ogk/modules/devices/application/tokens.py, SECURITY.md. Deps: T305, T306, T307. ~1.5h Done 2026-12-07: module-level SYSTEM removed; reuse revocation audited as DEVICE + IP when known + origin `refresh-reuse`, `origin_run_at` = revocation time; never refused; SECURITY.md updated. T083, T084, T286 green. Evidence: docs/evidence/us3-b-gates.txt.

**Gate (b)**: T304 – T306 green; no `SYSTEM` record from any request in the whole suite.

### Group (c): policies domain, canonical JSON and signing vectors

- [X] T101 [P] [US3] (RED) Write canonical JSON property tests with hypothesis: output is deterministic, keys are sorted, strings are NFC, and floats are rejected (FR-040, R-17). Target: tests/unit/policies/test_canonical_json.py. Deps: T002. ~2h. Done 2026-12-08: hypothesis properties (deterministic, round trip, sorted keys, no whitespace, NFC raw UTF-8, floats and out-of-subset values refused) and agreement with the Contract Pack reference serializer; the serializer is the shared one (ogk.shared.domain.canonical_json, already used by the audit chains), exposed as policies.domain.canonical. RED: docs/evidence/us3-c-red.txt.
- [X] T102 [P] [US3] (RED) Write validator tests: the schedule is exactly 336 slots of `0` or `1`; quotas are 0–1440; unknown fields are rejected; all six categories are present; the limits of 500 application and 1000 domain rules hold; rule formats follow the contract schema; a block rule on an exempt resource is `EXEMPTION_CONFLICT` and a wildcard covering one gives warning `EXEMPTION_PRESERVED`; every failure yields one `details[]` entry with `field` and `issue` (US3.3, US3.4, US3.7; FR-023 – FR-026, FR-038). Target: tests/unit/policies/test_validator.py. Deps: T002. ~3h Done 2026-12-08: issue codes listed in policies/domain/validator.py; details sorted by field; a wider domain rule (include_subdomains) covering an exempted domain warns, a rule naming an exempted resource or a host inside a subdomain exemption conflicts.
- [X] T103 [P] [US3] (RED) Write effective-policy tests:
  - the revision rises strictly across every sequence of override switches (FR-039, FR-042, FR-097);
  - the document contains `device_id`, `warning_thresholds_min` [10, 5, 1], `grace_period_sec` 60, `exemptions[]`, the precedence order, and no offline mode (US3.3, US3.20, FR-025, FR-096);
  - the backend serializer and signer reproduce the Contract Pack v1.3.1 golden vectors byte for byte (T015, R-42).

  Target: tests/unit/policies/test_effective_policy.py. Deps: T002, T015. ~3h

  Done 2026-12-08: revision property test over random override/publish/dataset/exemption/time-zone sequences; document equals the `policy-basic` vector (exemptions compared in the compiler's (kind, value) order; the vector lists them in another order, arrays being producer-ordered per R-17); all five Contract Pack v1.3.2 vectors reproduced byte for byte (bytes, SHA-256, signatures; tampered fails).
- [X] T309 [P] [US3] (RED) Write the default-profile test: the domain default equals the decided values (weekday 120, weekend 180 minutes; each day `000000000000111111111111111111111111111111110000` repeated 7 times, i.e. 22:00–06:00 restricted; `AGE_INAPPROPRIATE` blocked, other categories allowed; SafeSearch on; no rules) for every age band (US3.1, FR-034, FR-089; R-41). The frozen copy used by the backfill is pinned to the same values in T310. Target: tests/unit/policies/test_default_profile.py. Deps: T002. ~1h Done 2026-12-08.
- [X] T108 [US3] (GREEN) Implement the policies domain to pass T101 – T103 and T309:
  - value objects `WeeklySchedule`, `ScreenTimeQuota`, `CategorySettings`, `ExemptionSet`;
  - `PolicyValidator` for the full content the contract requires (US3 validates and signs everything; US4 owns the dataset);
  - `CanonicalJson`;
  - `EffectivePolicyCompiler` for screen time, the category action map, exemptions, thresholds, grace period and precedence;
  - the `DEFAULT_PROFILE` constant.

  Target: src/ogk/modules/policies/domain/. Deps: T101, T102, T103, T309, T034. ~7h

  Done 2026-12-08: policies/domain/{canonical,content,exemptions,validator,default_profile,effective}.py (`DevicePolicyRevision`, `governing_source`, `EffectivePolicyCompiler`). Domain only; signing stays the platform `PolicySigner` (adapter in T109). Evidence: docs/evidence/us3-c-gates.txt.

**Gate (c)**.

### Group (d): persistence, lazy device state and the backfill

- [X] T310 [P] [US3] (RED) Write the backfill tests on a database at 0004 holding live children, a deletion-pending child and devices: after upgrade every live child has exactly one child-scope policy v1 with the default profile, the deletion-pending child none; each has one `POLICY_CREATED` record in `policy_audit_records` with `actor_role = 'SYSTEM'`, no source IP, origin `migration:0005_policies` and `origin_run_at`, chained per household; `ogk audit verify` reports 0 breaks on both chains; running the backfill function a second time creates 0 versions and 0 records; the frozen default in the migration equals the T309 values; no `device_policy_state` row is created (US3.2; FR-090, SC-017; R-41). Target: tests/integration/platform/test_migration_0005_backfill.py. Deps: T107, T307. ~3h Done 2026-12-08: 11 tests on a 0004 copy with three households (US1 v1 chains, a US2 v2 DEVICE entry, live and deletion-pending children, a device, a household without children); also checks `ogk audit verify` (household counts as before, policy records = live children, 0 breaks), a selective second run (a child added since gets its policy, chained after the household's records), and downgrade/re-upgrade. RED: docs/evidence/us3-d-red.txt.
- [X] T109 [US3] (GREEN) Implement policies infrastructure:
  - copy-on-write version repository and the conditional `policies.current_version` bump (data-model.md);
  - the `device_policy_state.effective_revision` increment, always `+ 1`, only for devices reported ACTIVE in the same transaction (R-46);
  - an exemption repository;
  - an Ed25519 `PolicySigner` adapter with `OGK_POLICY_SIGNING_KEY` and `OGK_POLICY_SIGNING_KEY_ID`.

  Target: src/ogk/modules/policies/infrastructure/. Deps: T108, T107, T032. ~5h

  Done 2026-12-08: policies/infrastructure/{repositories,device_policy_state,exemptions,signing}.py and policies/domain/records.py; the `exemptions` and `classification` revisions are read through `classification.public.read_system_revisions`. Signing: `PolicyDocumentSigner` (from settings) and `SignedPolicyCache`: compiled and signed at most once per revision (again after a key-id change), ETag `"rev-<n>"`. Not yet wired in bootstrap (first consumers T110/T314). Tests: tests/integration/policies/test_policy_infrastructure.py.
- [X] T114 [US3] (GREEN; replaces the earlier "initialize in `EnrollDevice`", superseded by R-41) Create the `device_policy_state` row lazily in `policies`, with `device_policy_state.effective_revision` = 1 (data-model.md), the first time a fetch, a heartbeat revision compare or a publish bump needs it; `devices` gains no dependency on `policies` (import contracts stay green). Covered by T100, T315 and T103. Target: src/ogk/modules/policies/infrastructure/device_policy_state.py. Deps: T109. ~1h Done 2026-12-08: `SqlDevicePolicyStateRepository` (`ensure`, `bump` for the devices named, `cache` guarded by the revision); the caller passes the ACTIVE devices (`DeviceScopeReader`, T110).
- [X] T311 [US3] (GREEN) Add the default-policy backfill as the last step of `0005_policies`, to pass T310: live children without a child policy get v1 from a frozen copy of the default profile and one `SYSTEM` `POLICY_CREATED` record built with `AuditContext.system("migration:0005_policies", run_at)` semantics and a frozen copy of the policy hash formula; idempotent through `WHERE NOT EXISTS`; needs neither the data key nor the signing key (R-41). Target: migrations/versions/0005_policies.py. Deps: T310, T109. ~3h Done 2026-12-08: `backfill_default_policies(bind, run_at)` with `DEFAULT_CONTENT` (frozen copy) and a frozen copy of canonical JSON and the hash formula; `origin_run_at` = upgrade start. The 0005 downgrade (local only) now accepts the backfill's own records (origin `migration:0005_policies`) and still refuses any other policy record or a version-3 household entry, so Gate (d)'s downgrade/re-upgrade works on a database with children. The T098 Q5b journey turned green and moved unchanged to tests/acceptance/test_q05b_backfill.py (the other journeys stay red, task T326). Existing 0005 schema tests now write their own rows for a child added after the upgrade. Evidence: docs/evidence/us3-d-gates.txt.

**Gate (d)**: includes `alembic check` and upgrade, downgrade, re-upgrade of a copy of a 0004 database with US1 and US2 chains.

### Group (e): authoring, publishing, overrides and their audit

- [X] T099 [P] [US3] (RED) Write policy contract tests:
  - publish returns 201 with `version`, `effective_revision`, `warnings` and `affected_devices`; identical content is a new version and 201 (US3.3, FR-091);
  - 409 `VERSION_CONFLICT` with `details[0].context.current_version` (US3.5);
  - 422 with `field` and `issue` (US3.4, US3.7);
  - another household's child or device is 404; a child-view token is 401; nothing is audited (US3.6, FR-092);
  - versions list and get; device override create (`expected_version` 0), remove and get (US3.8);
  - each of the three write routes is 503 `CLIENT_ADDRESS_UNAVAILABLE` with nothing stored when no client IP resolves (US3.22).

  Target: tests/api/policies/test_publish_and_override.py. Deps: T051. ~4h
  Done 2026-12-09: tests/api/policies/test_publish_and_override.py, 14 tests: default v1, versions page and get, publish 201 (identical content too), 409 with `current_version` (stale and ahead), 422 per field, `EXEMPTION_CONFLICT` and the `EXEMPTION_PRESERVED` warning, +1 for ACTIVE devices only (an explicit REVOKED/REMOVED test), override 1 -> 2 -> 3 -> 4 for its device only, 404 across households, 401 for child-view and device tokens, 503 on the three write routes with versions, policies, revisions and audit rows unchanged. RED: docs/evidence/us3-e1-red.txt.
- [X] T104 [P] [US3] (RED) Write the publish race test: two threads produce one 201 and one 409, with exactly one audit record (FR-041, SC-007; R-46). Target: tests/concurrency/test_publish_conflict.py. Deps: T050. ~1h
  Done 2026-12-09: two threads on version 1: one 201, one 409 with `current_version` 2, exactly one `POLICY_PUBLISHED` record and two versions.
- [X] T106 [P] [US3] (RED) Write the audit actor and IP test (C1, FR-073, FR-089, US3.1), parameterized over all four age bands, each starting from the default profile (T309): the default policy created by `CreateChild` is audited in `policy_audit_records` with the requesting parent as actor and the trusted request IP; never `SYSTEM`; the child, the policy and the audit row commit or roll back together; with no client IP child creation is 503 and nothing is stored. Target: tests/integration/audit/test_audit_actor_ip.py. Deps: T050. ~1.5h
  Done 2026-12-09: the four age bands; the parent and the exact request address; never SYSTEM; a failing policy insert and a failing policy-audit write each leave no child, household-audit, policy or policy-audit row (HTTP 500); no address: 503, nothing stored.
- [X] T312 [P] [US3] (RED) Write policy-audit tests: every child-policy publish and override set or removal writes one `policy_audit_records` row with actor, time, encrypted source IP, child, device (overrides), and full canonical-JSON snapshots in `policy_audit_records.previous_value` and `policy_audit_records.new_value` (data-model.md); an override removal stores `{"governed_by": {...}}` as the new value; the chain verifies with mixed actions; a child time-zone change writes a household record, not a policy record (US3.21; FR-100, SC-007; R-40). Target: tests/integration/audit/test_policy_audit.py. Deps: T307. ~2h
  Done 2026-12-09: tests/integration/audit/test_policy_audit.py: publish, override create, republish and removal each write one record (parent, address, child, device for overrides, full canonical snapshots; removal `governed_by` the child policy and its version); refused changes write none; the chain verifies; `ogk audit verify` reports 2 households, 8 records, 0 breaks after a publish sequence; a time-zone change is a household record only.
**T093** (US2 phase, tagged US3) is completed in this group: `DeviceDirectory` in `devices/public.py` for its first consumer, T111.
- [X] T110 [US3] (GREEN) Implement policies use cases to pass T099, T104 and T312 (ADR-0008, ADR-0009, R-46):
  - `PublishChildPolicy`, `PublishDeviceOverride`, `RemoveDeviceOverride`: each atomic with its policy-audit record and revision bump under `BEGIN IMMEDIATE`, then `on_commit` notify (a no-op until T123);
  - the audit values: `policy_audit_records.previous_value` and `policy_audit_records.new_value` (data-model.md) as full canonical-JSON snapshots; an override removal's new value is `{"governed_by": {...}}` (R-40);
  - client IP resolved before any write, else 503;
  - `GetPolicy`, `ListPolicyVersions`, `GetDevicePolicyView`;
  - the consumer-owned `DeviceScopeReader` port (device ownership, status and child; R-33).

  Target: src/ogk/modules/policies/application/, src/ogk/modules/policies/public.py. Deps: T109, T114, T045, T307, T099, T104, T312. ~7h
  Done 2026-12-09: policies/application/{ports,context,publish,queries,default_policy,services}.py and domain/{errors,repositories}.py. A child publish raises the child's ACTIVE devices that have no active override (an override governs those; FR-097 raises on changes that alter what the device enforces). A device without a state row counts as revision 1 and goes to 2. `PolicyChangeNotifier` is bound to a no-op until T123, so a publish needs no push adapter. `ExemptionConflict` is now a `ValidationFailed` (422).
- [X] T111 [US3] (GREEN) Implement the devices adapter for `policies.DeviceScopeReader` on top of T093's `DeviceDirectory` and bind it in bootstrap, to pass T099 (override) and T053. Target: src/ogk/modules/devices/infrastructure/policy_scope_adapter.py. Deps: T110, T093. ~1h
  Done 2026-12-09: devices/infrastructure/policy_scope_adapter.py on the T093 `SqlDeviceDirectory`; bound in `PORT_BINDINGS` (T053 passes).
- [X] T112 [US3] (GREEN) Implement the parent policy routers `/children/{id}/policy*` and `/devices/{id}/policy*` with response models matching contracts/openapi.yaml (T300 rule), to pass T099. `/device/policy` is T314. Target: src/ogk/modules/policies/presentation/. Deps: T110, T094. ~3h
  Done 2026-12-09: policies/presentation/{routers,responses}.py; seven routes, models checked by T300. `PolicyView.exemptions` is not produced until T138 (listed in `NOT_YET_PRODUCED`); `Hostname` joins the primitive schemas there. The authorization matrix gained the two publish bodies and the `{version}` path value.
- [X] T113 [US3] (GREEN) Bind `households.ChildPolicyInitializer` (a port owned by households and implemented by policies, R-33), so `CreateChild` creates the default policy v1 with its parent-and-IP audit record in the same transaction, to pass T106. Target: src/ogk/modules/households/application/create_child.py, src/ogk/modules/policies/infrastructure/child_policy_initializer.py. Deps: T110, T074, T106. ~2h
  Done 2026-12-09: households/application/ports.py `ChildPolicyInitializer`, called by `CreateChild` after the household record; policies/infrastructure/child_policy_initializer.py, bound in `PORT_BINDINGS` as a class constructed with the policies context. Tests that counted policy-audit rows or created a second child policy now account for the default policy (test_audit_verify_cli.py, test_policy_infrastructure.py).

- [X] T332 [P] [US3] (RED) Write child-view policy contract tests (US3.23; FR-011, FR-075): `GET /child-view/policy` returns the `PolicyView` shape for the token's own child (the policy governing that device: override if active, else the child policy); `GET /child-view/policy-history` returns a `PolicyAuditPage` of that child's `policy_audit_records` only, paginated with `limit` and `cursor`, `source_ip: null` on every entry, including the backfill's `SYSTEM` entry; a parent session or device token is 401 on both; no route parameter can reach another child; both are read-only (no audit record written). Target: tests/api/policies/test_child_view_policy_minimal.py. Deps: T051, T312. ~2h
  Done 2026-12-09: tests/api/policies/test_child_view_policy_minimal.py, 6 tests: the governing policy (child, then override, a sibling device still on the child policy); the own child's history only (no sibling, no other household), newest first, `source_ip` null on every entry including the backfill's SYSTEM entry; `limit`/`cursor` over 3 pages and 422 `INVALID_CURSOR`; an override removal entry; 401 for a parent session, a device token and no token; query parameters and other paths cannot reach another child; reading writes nothing. RED: docs/evidence/us3-e2-red.txt.
- [X] T333 [US3] (GREEN) Implement minimal read-only `GET /child-view/policy` (screen-time, categories, SafeSearch and rules as stored; no reasons or exemption texts yet) and `GET /child-view/policy-history` (own child, IP redacted, contract pagination), with response models matching `PolicyView` and `PolicyAuditPage`, to pass T332. `/child-view/policy` stays in `policies`. The history query and its route live in `audit` (the module that owns `policy_audit_records`, plan.md module 11), exposed through `audit/public.py`; no other module reads the audit tables (import contracts, `.importlinter`). T138 (US4) later adds reasons and exemptions; T174 (US7) later extends the audit query to the parent scope and adds the parent route. Target: src/ogk/modules/policies/presentation/child_view.py, src/ogk/modules/policies/application/child_view.py, src/ogk/modules/audit/application/policy_history.py, src/ogk/modules/audit/presentation/child_view.py, src/ogk/modules/audit/public.py. Deps: T332, T110, T094, T307. ~3h
  Done 2026-12-09: policies/application/child_view.py and presentation/child_view.py; audit/application/policy_history.py (`ChildPolicyHistory`, newest first, cursor on `seq`), audit/presentation/child_view.py, exposed through audit/public.py; the store reads no address for it. An administrator actor is shown without `actor_user_id`. An override removal's stored `governed_by` is not `PolicyContent`, so the child view shows `new_value: null` for it (the removed override stays as `previous_value`). The T098 US3.23 journey is green; T098 now marks its other journeys red one by one.

**Gate (e)**: T099, T104, T106, T312, T332 green; T305 still green.

### Group (f): signed delivery

- [X] T100 [P] [US3] (RED) Write device-side contract tests for `/device/policy`: the signed envelope verifies with the key returned at enrollment; `ETag: "rev-<n>"` and `If-None-Match` gives 304; a revoked device gets 403 `DEVICE_REVOKED`; a device never receives another child's or household's policy; a key rotation raises every device's revision so the ETag changes with the bytes (US3.10, US3.12; FR-044; R-42). Target: tests/api/device/test_device_policy.py. Deps: T051. ~2h
  Done 2026-12-09: tests/api/device/test_device_policy.py, 8 tests: the envelope verifies with the enrollment key under its key id, canonical bytes, `ETag: "rev-<n>"`; `If-None-Match` with the tag, `*`, its weak form or a list is 304 with the same ETag and no body; a publish gives 200 with new bytes; compiled once per revision (same bytes later); override and removal; only a device token (session, child-view, none, query string: 401); REVOKED and REMOVED 403 `DEVICE_REVOKED`, an expired token 401 `TOKEN_EXPIRED` first; own child only, query parameters ignored, no audit record; a key rotation (same database, new key `k2`) raises each device's revision by one, the bytes and ETag change, then 304. RED: docs/evidence/us3-f-red.txt.
- [X] T313 [P] [US3] (RED) Write the one-byte mutation test: for a compiled and signed document, the simulated agent rejects a copy altered at **every** byte position (and in the signature) and keeps its last valid policy in every case; it also rejects a document with a lower or equal revision (US3.9, US3.11; SC-016, SC-018 agent side). Target: tests/sim_agent/test_policy_integrity.py. Deps: T087. ~1.5h
  Done 2026-12-09: tests/sim_agent/test_policy_integrity.py, 6 tests: every byte of a newer served document and of its signature flipped in turn is rejected (`signature`), as are unknown key ids and another device's document; revision, policy and the state file stay byte-identical; the unaltered envelope is then accepted; lower and equal revisions are ignored; ETag sync (304); a heartbeat with `sync_required` fetches; offline keeps the last valid policy. RED: docs/evidence/us3-f-red.txt.
- [X] T314 [US3] (GREEN) Implement `GetSignedDevicePolicy` with the compile-and-sign cache guarded by `device_policy_state.compiled_revision` (data-model.md) and the `/device/policy` route with `ETag` and `If-None-Match`, to pass T100. Target: src/ogk/modules/policies/application/signed_policy.py, src/ogk/modules/policies/presentation/device_policy.py. Deps: T110, T094, T100. ~3h
  Done 2026-12-09: policies/application/signed_policy.py (`GetSignedDevicePolicy`: read-only fast path for 304 and the cached document; otherwise one write unit of work that ensures the state row, raises the revision by one when the cached document was signed under another key id, compiles, signs and caches under the revision guard; the device must still be ACTIVE inside the unit of work) and policies/presentation/device_policy.py. The policies context carries the platform `PolicySigner` (one instance, shared with enrollment's public key); `DevicePolicyStateRepository.cache` joins the domain protocol. The T098 Q5a journey turned green (its revoke expected 204; the contract and the route answer 200). Evidence: docs/evidence/us3-f-gates.txt.
- [X] T117 [US3] (GREEN) Extend the simulated agent over REST: verify the signature against the enrollment key and the `device_id`, enforce anti-rollback, apply the policy, run the REST heartbeat loop, and fetch when `sync_required` is set; keep enforcing the last valid policy while offline (`offline_long` profile, FR-096). Must pass T313. Target: tests/agent_sim/client.py, tests/agent_sim/state.py. Deps: T314, T096, T313. ~2h
  Done 2026-12-09: tests/agent_sim/client.py (`apply_envelope`, `sync_policy` with the stored ETag, `heartbeat` that fetches on `sync_required`, `enforced_policy`; installer-embedded keys plus the enrollment key; a rejection changes nothing; offline answers `offline` and keeps the last valid policy) and tests/agent_sim/state.py (`policy_etag`). The heartbeat is exercised through a scripted transport until the REST route exists (T116, group (g)); the named `offline_long` profile stays with T241 (tests/agent_sim/profiles.py).

**Gate (f)**.

### Group (g): heartbeats, usage and the Device read model

- [X] T105 [P] [US3] (RED) Write heartbeat-usage persistence tests (FR-027, FR-028, FR-093, FR-094, R-25, R-45): max-merge of `device_daily_usage.used_sec`, out-of-order reports, `device_daily_usage.local_date` in the child's time zone including a DST day (data-model.md), the window today − 7 to today + 1, at most 7 backfill entries, and independent values per device. Target: tests/integration/devices/test_daily_usage.py. Deps: T050. ~2h
  Done 2026-12-09: tests/integration/devices/test_daily_usage.py, 12 tests: status overwrite; max-merge (a restart reporting less never lowers the value) and out-of-order backfill; window today − 7 .. today + 1 in the child's local date, also across both 2026 DST changes in Berlin; validation names `usage.used_sec`, `usage_backfill[i].used_sec`, or `usage_backfill` for more than 7 entries; boundaries accepted; two devices of one child independent. RED: docs/evidence/us3-g-red.txt.
- [X] T315 [P] [US3] (RED) Write `/device/heartbeats` contract tests: result fields `sync_required` and `latest_effective_revision` against the device's revision; `usage` and `usage_backfill` accepted (US3.14, US3.17, US3.18); both halves of US3.19 / FR-095: (1) entries dated before today − 7 or after today + 1 (child's local date) are silently dropped: the heartbeat is 200 and its valid entries and connectivity are stored; (2) one entry above 86 400 s or negative makes the whole heartbeat 422 `VALIDATION_FAILED` with `details[].field` naming the entry, and nothing from it is stored, connectivity included. Target: tests/api/device/test_heartbeat.py. Deps: T051. ~2h
  Done 2026-12-09: tests/api/device/test_heartbeat.py, 12 tests: `sync_required` and `latest_effective_revision` against the reported revision (before and after a publish); after a signing-key rotation a heartbeat-only agent gets `sync_required` with revision 2, fetches 200 with ETag `"rev-2"` verifiable with the new key, then is in sync; usage and backfill stored per device and day; out-of-window entries dropped with the rest and the status stored; one invalid entry (negative, above 86 400, in `usage` or `usage_backfill[i]`, or 8 backfill entries) is 422 naming it and stores nothing, connectivity included; unknown fields 422; heartbeats are not audited and are served without a client address (R-14 applies to audited writes only); device token only, 403 `DEVICE_REVOKED`, 401 `TOKEN_EXPIRED` first. RED: docs/evidence/us3-g-red.txt.
- [X] T316 [P] [US3] (RED) Write Device read-model tests: `Device.connectivity.latest_effective_revision`, `used_today_sec` (`null` without a row for today) and `remaining_today_sec` (quota of the governing version for that weekday or weekend day minus used, floored at 0) per device; values for two devices of one child are independent (US3.17, FR-093; R-45). Remove `("Device.connectivity", "latest_effective_revision")` from `NOT_YET_PRODUCED` in tests/api/test_response_models.py so the structure check expects it. Target: tests/api/devices/test_device_connectivity.py, tests/api/test_response_models.py. Deps: T051. ~1.5h
  Done 2026-12-09: tests/api/devices/test_device_connectivity.py, 4 tests (revision 1 and no usage for a new device; used and remaining per day's quota, floored at 0 after a publish; a new local day at midnight in Berlin starts without usage and with the weekday quota; two devices independent, an override governs its device only, the list route carries the same values); `("Device.connectivity", "latest_effective_revision")` removed from `NOT_YET_PRODUCED`. RED: docs/evidence/us3-g-red.txt.
- [X] T317 [P] [US3] (RED) Write the simulated-agent 422 recovery test: the agent queues one invalid backfill entry, the parent publishes, the heartbeat gets 422; the agent drops exactly the entries named in `details[].field`, retries at once, gets `sync_required`, fetches and holds the new version; the valid entries are stored. A buggy usage entry never blocks policy sync (plan risk; R-45, R-48). Target: tests/sim_agent/test_usage_422_recovery.py. Deps: T087. ~1.5h
  Done 2026-12-09: tests/sim_agent/test_usage_422_recovery.py, 2 tests: one invalid backfill entry queued, a publish, then one heartbeat call path 422 → 200 (`sync_required`) → policy 200; the agent holds version 2, the valid entries are stored, the bad date is gone from the agent and the next heartbeat is in sync; a bad counter for today is reset to 0 and sync still happens. RED: docs/evidence/us3-g-red.txt.
- [X] T115 [US3] (GREEN) Implement `RecordHeartbeatState` to pass T105: the status overwrite, the `device_daily_usage.used_sec` max-merge upsert, and the window rule for `device_daily_usage.local_date` (data-model.md): out-of-window entries are dropped silently, never refused. Target: src/ogk/modules/devices/application/record_heartbeat.py. Deps: T105, T093. ~2h
  Done 2026-12-09: devices/application/record_heartbeat.py (`validate` before any write; `record` in the caller's unit of work: status overwrite, window in the child's time zone, max-merge) and devices/infrastructure/usage.py (`SqlDeviceUsageRepository`, one `ON CONFLICT ... max(...)` upsert per entry); exposed through devices/public.py. The contract already says the server keeps the maximum (agent-sync-protocol §6) and data-model.md documents the max-merge upsert, so no documentation change.
- [X] T116 [US3] (GREEN) Implement `ProcessHeartbeat` (whole-heartbeat validation first, then device state, usage, latest revision through the policies read port, `sync_required`) and the REST `/device/heartbeats` route, to pass T315. Target: src/ogk/modules/device_gateway/application/heartbeat.py, src/ogk/modules/device_gateway/presentation/rest_fallback.py. Deps: T115, T110, T094, T315. ~3h
  Done 2026-12-09: device_gateway/application/{context,heartbeat,services}.py and presentation/rest_fallback.py: validation first, then one write unit of work (device still ACTIVE, status and usage, revision through `policies.public.DevicePolicyFacts.revision_for_sync`). Key-rotation decision (T116 note): a device whose cached document was signed under another key id is raised by one in the heartbeat, so `sync_required` reaches heartbeat-only agents. `commands` and `deletion_instructions` are empty until US6 and US8. Heartbeats are not audited, so no 503 without a client address. The T098 M-S and Q5c journeys turned green. Evidence: docs/evidence/us3-g-gates.txt.
  Note 2026-12-09 (group (f)): a signing-key rotation raises a device's revision only when it fetches (T314 compares the cached key id). For `sync_required` to reach agents that do not fetch, the heartbeat's latest revision must account for a cached document signed under another key id, or the operations runbook's rotation step must raise every device's revision; decide here.
- [X] T318 [US3] (GREEN) Add `latest_effective_revision` to the `Device` response model (`DeviceConnectivity`) and fill `used_today_sec` and `remaining_today_sec` from the policies and usage read ports, to pass T316 and the response-model structure test; this closes the T300 open note for this field (`Child.device_count` stays in the list). Target: src/ogk/modules/devices/presentation/responses.py, src/ogk/modules/devices/application/. Deps: T316, T116. ~2h
  Done 2026-12-09: `DeviceConnectivity.latest_effective_revision`; `used_today_sec` and `remaining_today_sec` computed in the same unit of work for get, list, rename and revoke (devices/application/manage_devices.py, through `DevicePolicyFacts.facts` and the usage repository); Saturday and Sunday use the weekend quota. The response-model checker gained `CommandType` as a primitive schema (an enum `$ref` in `DeliveredCommand`).
- [X] T319 [US3] (GREEN) Extend the simulated agent with the usage reporter (injectable clock) and the 422 drop-and-retry, to pass T317. Target: tests/agent_sim/client.py, tests/agent_sim/usage.py. Deps: T317, T117, T116. ~1.5h
  Done 2026-12-09: tests/agent_sim/usage.py (`UsageReporter` on an injectable clock: today's counter, up to 7 earlier dates, `drop` of the entries a 422 names; a named `usage` resets today's counter to 0 because `usage` is required) and the drop-and-retry in `SimulatedAgent.heartbeat` (one immediate retry).
  Correction 2026-12-09 (after group (g) review): a 422 naming today's `usage` never resets or lowers the agent's local counter (that would hand the child a fresh daily quota). The agent clamps only the reported value into 0–86 400 for that date and resends at once; enforcement (`SimulatedAgent.remaining_today_sec`) keeps using the local count. Test: tests/sim_agent/test_usage_422_recovery.py::test_a_bad_count_for_today_is_clamped_in_the_report_only. Contract Pack v1.3.6 states the rule in agent-sync-protocol §6.

**Gate (g)**.

**Checkpoint (M-S, integrated skeleton)**: an admin provisions a parent, the parent logs in and
creates a child (default policy audited with the parent and IP), the simulated agent enrolls,
sends REST heartbeats with usage, and fetches and verifies a signed policy. This is the first
end-to-end integration point for the agent team (R-37).

### Group (h): WebSocket channel, push and close 4403

- [X] T118 [P] [US3] (RED) Write WebSocket handshake and protocol tests:
  - Bearer upgrade; an invalid or expired token gets 401 with no upgrade; a query-string token is rejected (US3.16, FR-099);
  - `hello`;
  - a second connection replaces the first with `4409`;
  - binary, oversize (over 64 KiB), or unknown-key frames get `4400`;
  - the inbound rate limit closes with `4429`;
  - `auth.expiring`, `auth.refresh`, and `4401` on expiry.

  Target: tests/ws/test_ws_handshake.py. Deps: T050. ~4h
  Done 2026-12-09: tests/ws/test_ws_handshake.py, 29 tests: Bearer upgrade and `hello` (device id, server time, interval 60, token expiry, revision); HTTP 401 with no upgrade and the error code for no header, unknown or refresh token, expired token (`TOKEN_EXPIRED`), and any query string, with or without a header; a second connection closes the first with `4409` and keeps the newer one; binary, over 64 KiB, non-JSON, or an envelope other than `type`/`id` (UUIDv4)/`ts`/object `payload` close `4400`, exactly 64 KiB is read; `error UNKNOWN_TYPE` and `INVALID_MESSAGE` without echoing values; 20 per 10 s, then `RATE_LIMITED` for 21 - 40, `4429` at the 41st; `auth.expiring` once 60 s before expiry, `auth.refresh` → `auth.ok` with the new expiry, `4401` at expiry, on the next frame after expiry, and for an invalid, foreign or refresh token; 8 queued messages delivered and a 9th closes `1011`; shutdown closes `1001`; `ogk serve` sets ping 30 s, pong timeout 20 s, 64 KiB. RED: docs/evidence/us3-h-red.txt.
- [X] T119 [P] [US3] (RED) Write the revocation test: revoke or remove closes the open socket with `4403` as the revocation commits, REST requests get 403 at the same moment, and reconnection is refused (US3.15, US2.18; FR-022, FR-099, SC-019). Target: tests/ws/test_revocation_closes_socket.py. Deps: T050. ~1h
  Done 2026-12-09: tests/ws/test_revocation_closes_socket.py, 4 tests: revoke and remove each close the socket `4403` before anything else reaches it, the same token's fetch is 403 `DEVICE_REVOKED`, the household's other device keeps its socket, reconnection is HTTP 401 `DEVICE_REVOKED`; a revoke without a socket is fine; the bound terminator is the gateway's, not the US2 no-op. RED: docs/evidence/us3-h-red.txt.
- [X] T120 [P] [US3] (RED) Write WebSocket tests for `heartbeat`, `heartbeat.ack` (`sync_required`), and the `policy.updated` push after commit carrying only `effective_revision`, never before the commit and never after a rollback (US3.13, FR-098). Target: tests/ws/test_heartbeat_and_policy_push.py. Deps: T050. ~2h
  Done 2026-12-09: tests/ws/test_heartbeat_and_policy_push.py, 5 tests: `heartbeat` → `heartbeat.ack` (exact keys, `online_threshold_sec` 180) with status and usage stored as over REST; `policy.updated` with only `effective_revision` to the raised devices (child publish, override publish, then a child publish that skips the overridden device), nothing to another household; while the publish transaction is held open nothing is posted and the revision is not committed; a publish rolled back after its bump posts nothing; 8 plain threads posting at once all arrive (event waits, no sleeps). RED: docs/evidence/us3-h-red.txt.
- [X] T320 [P] [US3] (RED) Write the publish-against-revoke race test with a barrier in the `on_commit` hooks, in both commit orders: revoke first gives no bump and no notification; publish first may notify while ACTIVE, and after the revocation commits 0 `policy.updated` reach the device, the socket closes `4403` and a fetch is 403 (US3.15, edge case "Concurrent publish and revoke"; FR-098, SC-019; R-46). Target: tests/concurrency/test_publish_vs_revoke.py. Deps: T050. ~2h
  Done 2026-12-09: tests/concurrency/test_publish_vs_revoke.py, 3 tests. A gate in the commit dispatcher holds one transaction's `on_commit` hooks until the other has committed. Revoke first: no bump, not in `affected_devices`, nothing posted even while the close hook is held, then `4403`. Publish first: raised while ACTIVE, its push held, the revoke closes `4403`, the released push is dropped (0 `policy.updated`). Without a gate, a push sent while ACTIVE arrives before the `4403`. Each ends with a fetch 403. RED: docs/evidence/us3-h-red.txt.
- [X] T121 [P] [US3] (GREEN) Implement the `ConnectionRegistry`: owned by the event loop, one connection per device, `close(device_id, code)`, a revoked flag that drops later sends, token-expiry tracking, and an outgoing queue of 8 whose overflow closes with `1011` (R-43). Target: src/ogk/modules/device_gateway/registry.py. Deps: T047. ~3h
  Done 2026-12-09: src/ogk/modules/device_gateway/registry.py. Loop-owned; `terminate` and `notify` hop onto the loop with `call_soon_threadsafe` from other threads and run inline on it; one connection per device (`4409` to the older); a revoked set that drops every later post and refuses registration for the process lifetime; outbox of 8, the 9th closes `1011` and queued messages are discarded on close; `sweep` every second sends `auth.expiring` once and closes `4401` at expiry; `shutdown` closes `1001` and waits up to 5 s. Tests may nest a second application lifespan on one container, so the registry keeps one sweep task per lifespan loop.
  Correction 2026-12-09 (group (h) review): the revoked set is bounded. Each mark is kept for the access-token lifetime plus 2 min of clock skew (`ACCESS_TTL + CLOCK_SKEW`, 17 min), evicted by `sweep` and on each new revocation; afterwards the handshake's database check alone refuses the device. Tests: tests/ws/test_revocation_closes_socket.py (eviction after the TTL with reconnection still refused, no growth over five spaced revocations, mark held within the TTL).
- [X] T122 [US3] (GREEN) Implement the WebSocket endpoint `/api/v1/device/ws` to pass T118 and T119: header-authenticated upgrade, `hello`, envelope validation, frame and rate limits, `auth.refresh` and `auth.expiring`, close codes, graceful shutdown (`1001`), and `ogk serve` WebSocket settings (ping 30 s, pong timeout 20 s, max frame 64 KiB). Also provide the gateway adapter for `devices.DeviceConnectionTerminator` (close with `4403`) and bind it in bootstrap in place of the no-op (D1; completes US2.18). Target: src/ogk/modules/device_gateway/presentation/ws.py, src/ogk/modules/device_gateway/adapters.py, src/ogk/cli.py. Deps: T121, T093, T094, T118, T119. ~6h
  Done 2026-12-09: device_gateway/presentation/ws.py (`/api/v1/device/ws`), application/sessions.py, adapters.py (`SocketTerminator`, bound in PORT_BINDINGS in place of `NoConnectionTerminator`; completes US2.18), main.py lifespan (`registry.start()` / `shutdown()`), cli.py (`ws_ping_interval` 30, `ws_ping_timeout` 20, `ws_max_size` 64 KiB). `devices.DevicePrincipal` gained `expires_at`. Refused handshakes are HTTP 401 for every cause, as the protocol's handshake diagram says (the body keeps the code, e.g. `DEVICE_REVOKED`). `command.ack`, `command.result` and `deletion.confirm` answer `error NOT_FOUND` until US6 and US8. Evidence: docs/evidence/us3-h-gates.txt.
- [X] T123 [US3] (GREEN) Add the WebSocket `heartbeat` handler (the same `ProcessHeartbeat` use case) and the `policy.updated` push through `on_commit`, exposing `PolicyPushNotifier` (the `policy.updated` adapter of `policies.PolicyChangeNotifier`) in the gateway `public.py` and binding it in place of T110's no-op, to pass T120 and T320. Target: src/ogk/modules/device_gateway/application/heartbeat.py, src/ogk/modules/device_gateway/public.py. Deps: T122, T116, T120, T320. ~2h
  Done 2026-12-09: the WebSocket `heartbeat` handler runs `ProcessHeartbeat` (same validation; a heartbeat refused by validation is `error INVALID_MESSAGE`, and the agent resends over REST, where the 422 names the entries). `PolicyPushNotifier` (exported by device_gateway/public.py) is bound in place of `NoPolicyChangeNotifier` and posts from the publish's `on_commit` hook. The T098 Q5 push, Q5 handshake and Q7 revoke-race journeys turned green; Q7 expected 204 from revoke and now expects the contract's 200.
- [X] T124 [US3] (GREEN) Extend the simulated agent with WebSocket connect, reconnect backoff `min(60 s, 1 s × 2^n) ± 20 %`, `policy.updated` handling, WebSocket heartbeats, and a local wipe on close `4403`. Target: tests/agent_sim/client.py. Deps: T123, T117. ~3h
  Done 2026-12-09: tests/agent_sim/client.py: `SimulatedAgent.socket()` (`AgentSocket`: `hello`, `heartbeat`, `pump`, `policy.updated` → fetch/verify/apply, duplicates ignored, `auth.expiring` → REST refresh + `auth.refresh`), `after_close` (4403 wipe and stop, 4409 none, 4400 30 s, 4429 60 s, 4401 refresh then 0, otherwise `Backoff`), `Backoff` (`min(60, 2^n)` ± 20 %, reset after 5 min). Tests: tests/sim_agent/test_agent_websocket.py, 13 tests.
  Correction 2026-12-09 (group (h) review): a handshake refused with 401 `DEVICE_REVOKED` wipes the local state like the REST 403, and `1009` is handled exactly like `4400` (Contract Pack v1.3.7). Tests in tests/sim_agent/test_agent_websocket.py.

**Gate (h)**.

### Group (i): propagation, monotonic revisions and capacity

- [X] T125 [US3] (lock-in, passes at once: T124 already delivers the behaviour) Write and pass the offline policy synchronization test: publish twice while the agent is offline; on reconnect only the latest arrives, no lower revision is ever applied, and while offline the last valid policy stays enforced (US3.20, FR-096). Target: tests/sim_agent/test_policy_sync.py. Deps: T124. ~1h
  Done 2026-12-10 (lock-in, passed at once): tests/sim_agent/test_policy_sync.py, 5 tests: two publishes while offline (heartbeat and fetch `offline`, the enforced document unchanged, a synthetic exemption still in it); back online the first heartbeat applies revision 3 directly (applied 1 → 3), the revision-1 envelope offered again is ignored; offline for 1 h, 1 day, 30 days and 365 days the enforced document, its exemptions and the copy on disk stay the same.
- [X] T126 [US3] Implement the shared performance measurement harness (repeated trials, wall-clock and virtual timing, percentiles, and a JSON report artifact), reused by every perf test (U2). Target: tests/perf/harness.py. Deps: T124. ~3h
  Done 2026-12-10: tests/perf/harness.py (`Measurement` with wall or virtual clock, nearest-rank p50/p95, JSON report to `$OGK_PERF_REPORT_DIR`, default build/perf; `stopwatch`; `rss_bytes` from the OS without a new dependency) and tests/perf/test_harness.py (3 unit tests, run with the ordinary suite).
- [X] T127 [US3] (SC-015, WebSocket path; lock-in, passes at once) Write the propagation measurement with the simulated agent on WebSocket: 20 trials, publish then wait on the push event (bounded at 5 s, no sleeps), fetch and verify; each trial asserted at ≤ 60 s and the values written to the report artifact (US3.13; SC-015; SC-003 and NFR-011 simulated **only**, the real-agent validation is T255). Target: tests/perf/test_policy_propagation.py. Deps: T126. ~1.5h
  Done 2026-12-10 (lock-in, passed at once): tests/perf/test_policy_propagation.py, 20 trials on one socket, wall clock from the publish request to the agent holding the new version; event wait bounded at 5 s. Dev machine (gate run): p50 0.021 s, p95 0.023 s, max 0.023 s (limit 60 s). Report: docs/evidence/perf/policy_propagation_ws.json.
- [X] T321 [US3] (SC-015, heartbeat-only path; lock-in, passes at once) Write the heartbeat-path timing test with an injectable clock driving both the simulated agent's heartbeat scheduler and the server `Clock`: 20 trials with the publish at varied offsets inside the 60 s interval; each asserts that the **first** heartbeat after publication returns `sync_required` and the agent holds the new version after that fetch, never a later heartbeat, so ≤ one interval plus the fetch (US3.14; FR-098, SC-015; R-44). Target: tests/perf/test_policy_propagation_heartbeat.py. Deps: T126, T319. ~2h
  Done 2026-12-10 (lock-in, passed at once): tests/perf/test_policy_propagation_heartbeat.py, 20 trials with the publish 1 - 59 s after an in-sync heartbeat on one virtual clock; each time the first heartbeat after the publish applies the new version. Virtual latency min 1 s, p50 28 s, max 59 s (limit 60 s). Report: docs/evidence/perf/policy_propagation_heartbeat.json.
- [X] T322 [P] [US3] (RED) Write the revision property test (hypothesis): random sequences of child publishes, override sets and removals, child time-zone changes and device revocations; a device's `effective_revision` never decreases, every change that alters an ACTIVE device's document raises it by exactly one, revoked devices are never bumped, and the simulated agent accepts 0 documents with a lower or equal revision (US3.8, US3.9, edge case "Time zone change"; FR-097, SC-018). Target: tests/property/test_effective_revision_monotonic.py. Deps: T110. ~2h
  Done 2026-12-10: tests/property/test_effective_revision_monotonic.py (hypothesis, 30 examples of up to 8 operations on a fresh child with 3 devices: publish, override set/remove, revoke, remove, key rotation in place, time-zone change), checked after each operation and after every ACTIVE agent synced, plus re-offering every seen envelope (all ignored). Focused tests: tests/api/policies/test_time_zone_change.py (4). RED: docs/evidence/us3-i-red.txt (falsifying example `[('timezone',)]`). The test model follows the code for a REVOKED device's override: editable (201/204) without a raise; REMOVED is 404.
- [X] T323 [US3] (GREEN) Raise the revision of the child's ACTIVE devices when the child's time zone changes: a households-owned `ChildTimeZoneChanged` port implemented by policies, called in the `UpdateChild` transaction (R-33), to pass T322. Target: src/ogk/modules/households/application/, src/ogk/modules/policies/infrastructure/. Deps: T322, T110. ~2h
  Done 2026-12-10: households `ChildTimeZoneChanged` port (application/ports.py), called by `UpdateChild` in its unit of work only when the zone changed; implemented by policies (application/time_zone.py `RaiseForTimeZoneChange`, infrastructure/time_zone_listener.py), bound in PORT_BINDINGS. Each ACTIVE device of the child is raised by one with its governing source kept (override devices included); `policy.updated` after commit. The usage day already follows the child's current zone (computed per read and per heartbeat).
- [X] T324 [US3] (lock-in, passes at once) Write the WebSocket memory check in the performance suite: 300 open sockets with heartbeats add at most 64 MiB RSS to one worker, and every queue stays bounded (R-43; plan risk "WebSocket memory on the 1 GiB VPS"). Target: tests/perf/test_ws_memory.py. Deps: T126, T122. ~2h
  Done 2026-12-10 (lock-in, passed at once): tests/perf/test_ws_memory.py: 300 sockets, one heartbeat each, largest outbox ≤ 8; RSS growth on the dev machine (Windows, server and 300 test clients in one process) 15.92 MiB in the gate run (13.65 MiB in a first run) (limit 64 MiB). Report: docs/evidence/perf/ws_memory_300.json; group (k) re-measures on the VPS. `ConnectionRegistry` gained `connection_count` and `largest_queue` for the check.

**Gate (i)**: includes the performance suite once, with the report artifacts saved as evidence.

### Group (j): documentation, traceability and story done

- [X] T325 [P] [US3] Update PRIVACY.md (policy audit records and their child visibility, per-device usage days, the backfill `SYSTEM` record), SECURITY.md (policy signing key and rotation, WebSocket header authentication and 4403), and docs/deployment/client-ip.md (policy writes are 503 without a client IP; the WebSocket location keeps the address overwrite). Target: PRIVACY.md, SECURITY.md, docs/deployment/client-ip.md. Deps: T314, T122. ~1.5h
  Done 2026-12-10: PRIVACY.md (rows for the policy tables, `policy_audit_records` with child visibility and the address never shown to the child, per-device usage days, the backfill `SYSTEM` record, the household origin fields and hash version 3), SECURITY.md ("Policy signing and the device WebSocket": signing, key rotation under a new key id, header-only WebSocket authentication, 4401/4409/4403, limits, 503 without an address), docs/deployment/client-ip.md (policy writes 503 without a client address; the WebSocket location keeps the overwrite through the shared include). Also README.md (`ogk audit verify` prints two lines; the perf suite) and quickstart §4 and §9.
- [X] T326 [US3] Turn T098 green (remove its red markers), refresh the Requirement Traceability Matrix rows for FR-089 – FR-100 and SC-015 – SC-019 with the final test files, mark US3 `done` in tests/traceability/manifest.yml once every milestone-mode gate is green on seeds 1, 2 and 3, and save the evidence. Target: tests/acceptance/test_q05_q07_policies.py, specs/001-backend-management-system/tasks.md, tests/traceability/manifest.yml, docs/evidence/us3-j-gates.txt. Deps: T098 – T127, T303 – T325, T332, T333. ~1.5h
  Done 2026-12-10: T098 has no red marker left (the red-marker gate passes; none in the suite). Matrix rows FR-089 – FR-100 and SC-015 – SC-019 list the final test files. US3 `done` in tests/traceability/manifest.yml: milestone traceability OK (every US3 requirement has a passing, non-red tagged test) on the full gates and seeds 1, 2, 3. Evidence: docs/evidence/us3-j-gates.txt.
  Note 2026-12-09 (group (e) follow-ups): the Q6 journey is green (valid wildcard `school.example` over a synthetic exemption; its audit count reads `policy_audit_records`), so its red marker was removed; 7 journeys stay red.
  Note 2026-12-09 (group (f)): Q5a is green (T314). The Q7 override journey calls `apply` twice at the same revision (the second verify returns `None` for an equal revision), besides reading the parent policy-history route (T174); fix the journey before T326. 6 journeys stay red.
  Note 2026-12-09 (group (f) follow-ups): M-S and Q7 read the audit table instead of the parent route; Q7 asserts that the same revision fetched again is ignored (US3.9). The Q7 override journey is green and its marker removed; M-S stays red until the heartbeat (group (g)). 5 journeys stay red.
  Note 2026-12-09 (group (g)): M-S and Q5c are green (T116, T318); 3 journeys stay red, all WebSocket (Q5 push, Q5 handshake, Q7 revoke race), for group (h).
  Note 2026-12-09 (group (h)): the Q5 push, Q5 handshake and Q7 revoke-race journeys are green (T122, T123), so every T098 journey is green and the module's `RED` marker is gone; T326 keeps the traceability refresh, the manifest `done` and the group (j) evidence.

**Gate (j)**: US3 `done`; zero red markers for US3.

**Checkpoint (M2, MVP)**: US1 – US3 are independently green. A signed policy reaches the
simulated agent over WebSocket and over heartbeats.

### Group (k): deployment of the US3 release (each VPS step needs explicit approval)

- [X] T327 [P] [US3] (RED) Write the nginx configuration test: every `location` in deploy/vps/nginx-ogk.conf that sets any `proxy_set_header` includes the shared header file; the shared file overwrites `X-Forwarded-For` with `$remote_addr` and clears `Forwarded` and `X-Real-IP`; the WebSocket location exists with `proxy_http_version 1.1`, `Upgrade` and `Connection` headers, 120 s read and send timeouts, and a `limit_req` zone. Target: tests/integration/platform/test_nginx_config.py. Deps: —. ~1.5h
  Done 2026-12-10: tests/integration/platform/test_nginx_config.py (a small nginx parser), 5 tests; RED 5 failed (docs/evidence/us3-k-red.txt).
- [X] T328 [US3] (GREEN) Add the WebSocket location `= /api/v1/device/ws` and the upgrade rate-limit zone, and move the proxy header set into one shared include used by every location that sets headers, to pass T327 (R-47). On the VPS (approved step): back up the config, `nginx -t`, `nginx -T` check that every location keeps the address overwrite, reload. Target: deploy/vps/nginx-ogk.conf, deploy/vps/ogk-proxy-headers.conf, docs/deployment/vps.md. Deps: T327. ~1.5h
  Done 2026-12-10 (code and documentation; the VPS step is T331's update): deploy/vps/ogk-proxy-headers.conf (Host, the `X-Forwarded-For` overwrite, `X-Forwarded-Proto`, six address headers cleared), included by the HTTPS server block and by `location = /api/v1/device/ws` (`proxy_http_version 1.1`, `Upgrade $http_upgrade`, `Connection $connection_upgrade` from a map, 120 s read and send timeouts, `proxy_buffering off`, `limit_req zone=ogk_ws_rate` 30/min burst 60). `nginx -t` passed on nginx 1.30.9 in a throwaway container with synthetic names. vps.md: layout, the shared file, the ufw + DigitalOcean Cloud Firewall `ogk-vps-fw` table (22/80/443 in from all IPv4/IPv6, all out; 8443 never opened in either layer; the WebSocket uses 443), the WebSocket limit row, the update procedure (two-line `ogk audit verify`, the 0005 rehearsal before the first US3 deploy, the nginx install with backup, `nginx -t` and the `nginx -T` include count), the US3 smoke test.
- [X] T329 [US3] (lock-in, passes at once against the finished release) Write `scripts/vps_smoke_us3.py` like the US2 script (host and admin email as arguments, password through `getpass`, `@example.test` data only, exactly one HTTP connection plus one WebSocket): child created with v1; enroll; WebSocket with the header token; publish, `policy.updated`, fetch, verify with the enrollment key; 304 on `If-None-Match`; heartbeat usage in the device view; override set and removed with the revision rising; revoke, close `4403` and 403; wipe. Test it offline against the in-process app, like tests/sim_agent/test_vps_smoke_us2.py (R-47). Target: scripts/vps_smoke_us3.py, tests/sim_agent/test_vps_smoke_us3.py. Deps: T326. ~3h
  Done 2026-12-10 (lock-in, passed at once): scripts/vps_smoke_us3.py (one HTTP connection plus one WebSocket; a `websockets` sync adapter for `wss://` with the Bearer header; also checks the child-view policy and history with every address empty) and tests/sim_agent/test_vps_smoke_us3.py, 8 tests (the flow in-process, the adapter's URL, header and close codes, the arguments).
- [X] T330 [US3] Migration 0005 rehearsal **on the VPS**, as for T298 (private `mktemp -d` folder owned by `ogk`, mode 700, under /var/tmp; `systemd-run` with the service's settings, overriding only `OGK_DATABASE_PATH` and `OGK_DATA_DIR`; the data key never leaves the VPS): copy the latest backup; run `ogk audit verify` with the **current** release on the copy (before); `alembic upgrade head` with the new release; `ogk audit verify` again (after); acceptance: household chain household and record counts unchanged, policy chain = exactly the backfill records (one per live child without a policy, 0 before), 0 breaks on both; children without a child policy = 0; legacy `SYSTEM` household rows counted; upgrade duration recorded; a second upgrade is a no-op; delete the folder. Evidence item: section "Migration 0005 rehearsal" in docs/evidence/vps-us3.txt (counts only; no host, no paths). Deps: T326. ~1.5h
  Done 2026-12-10 on the VPS: copy at 0004 household 5/16/0 (households/records/breaks); after 0005 household 5/16/0 unchanged, policy 3/3/0 = one backfill record per child (3 children); second upgrade a no-op; the real database still at 0004 afterwards. The overrides used a second EnvironmentFile after ogk.env, because systemd lets EnvironmentFile= win over Environment=; vps.md now documents that recipe. Evidence: docs/evidence/vps-us3.txt.
- [X] T331 [US3] Update the VPS to the US3 release per docs/deployment/vps.md "Updating to a new release" (backup, install, migrate, switch, restart; rollback = restore the pre-update backup, never `alembic downgrade`), then readiness through nginx, `ogk audit verify`, and `scripts/vps_smoke_us3.py`; after the smoke, record the service's `MemoryCurrent` and `MemoryPeak` (`systemctl show ogk`) against `MemoryHigh=450M` / `MemoryMax=600M`, numbers only (R-43, analysis D1); record the outcome in docs/evidence/vps-us3.txt (no host, no local paths). Deps: T328, T329, T330. ~2h
  Done 2026-12-10: release 8b5249337ff6 (merge of PR #17; previous 2d93ff5bd8bf), backup ogk-20261210T031447Z.sqlite3, nginx include count 2, alembic 0005 (head), ready 200, audit household 5/16/0 and policy 3/3/0; smoke US2 d06e4745 and US3 a4299c42 all passed; audit afterwards household 7/28/0, policy 5/8/0; MemoryCurrent about 82 MiB, MemoryPeak about 145 MiB (MemoryHigh 450M, MemoryMax 600M); 0 ERROR lines. Then the public name changed to api.openguardkids.com (vps.md "Changing the public host"). Evidence: docs/evidence/vps-us3.txt.

**Note (US3.23)**: T333 delivers minimal `/child-view/policy` and `/child-view/policy-history`.
T138 (US4) extends the first with reasons and exemptions (verified by T342); T174 (US7) extends
the second, which already lives in `audit`, to the parent scope (verified by T172). Neither may break T332.

---

## Phase 6: User Story 4: Application and website rules with classifications (Priority: P2)

**Regenerated 2026-12-10** by `/speckit-tasks` from the rewritten and clarified US4 (spec
US4.1 – US4.17, FR-101 – FR-110, SC-020 – SC-023), plan.md "User Story 4 Design Update",
research R-49 – R-57, data-model.md §3.5, §3.9 and §6, and Contract Pack v1.3.10. IDs T128 –
T139 are kept with updated content; new tasks are T334 – T350 (T337 and T338 dropped
2026-12-10; T350 split from T343 after the analysis, 2026-12-10). The analysis decisions of
2026-12-10 apply: time limits are absolute (precedence `EXEMPTION` > `LOCK_COMMAND` >
`SCHEDULE_OR_QUOTA` > `ALLOW_RULE` > `BLOCK_RULE` > `CATEGORY_BLOCK` > `DEFAULT_ALLOW`, Contract
Pack v1.4.0; the server's signed array and the golden vectors were updated with the
specification), at least 20 domains in each of the five classified categories, and the delivery
bound measured from the device's first successful contact after the restart. US4.1 – US4.5 are regression of
User Story 3: their US3 tests are re-tagged (T130), with no new implementation.

**Goal**: rules get their meaning. Strict validation, the server never rewriting a value (IP
literals refused), the shipped classification dataset (migration 0006, version 1), every
category expanded in the signed document, a dataset release raising the revision of every ACTIVE
device that has received a document (delivered by the first heartbeat after the restart) with
one `SYSTEM` record per affected child policy, the contract's precedence applied by the
simulated agent, and the exemption list shown to parents and children.

**Independent test**: quickstart Q8, Q8a – Q8d with the API and the simulated agent only; spec
scenarios US4.1 – US4.17 (T128).

**Groups**: (a) – (k) are implemented in order. Inside a group every RED task comes before the
GREEN task that cites it, and each RED test function carries its own
`red(story="US4", task="<GREEN task>")` marker, removed by that GREEN task (an unexpected pass
fails the run). Each group ends with a **gate run**: the full `scripts/check_gates.py` (ruff,
format, mypy, import contracts, contract drift, red markers, traceability milestone) and the
full suite on seeds 1, 2 and 3, with the RED output and the gate output saved as
`docs/evidence/us4-<group>-red.txt` and `docs/evidence/us4-<group>-gates.txt` (counts only; no
local paths). No test sleeps: clocks are injected and waits are event-based, bounded at 5 s
(R-57).

### Group (a): acceptance journeys and US3 regression

- [X] T128 [P] [US4] (RED) Write journey-level acceptance tests for quickstart Q8, Q8a, Q8b, Q8c and Q8d (Q8b and Q8c, which need a database at 0005, are in tests/acceptance/test_q08b_q08c_dataset_release.py), covering US4.1 – US4.17, each journey function marked `red(story="US4", task=…)` with the GREEN task that completes it; set US4 to `in_progress` in tests/traceability/manifest.yml (red markers are allowed only for the in-progress story). Target: tests/acceptance/test_q08_rules_exemptions.py, tests/traceability/manifest.yml. Deps: T326. ~3h
- [X] T130 [P] [US4] (lock-in, passes at once) Re-tag the US3 tests that already prove US4.1 – US4.5, without changing their assertions: `@pytest.mark.req` gains FR-029, FR-030, FR-031, FR-032, FR-034, FR-036, FR-037 and FR-038 where they apply, and each docstring names the US4 scenario (US4.1 rule with reason in the document, US4.2 malformed SHA-256 / empty name 422 with `field` and `issue`, US4.3 domain rule with `include_subdomains`, US4.4 default profile for new and backfilled children, US4.5 `EXEMPTION_CONFLICT` / `EXEMPTION_PRESERVED`). No new implementation. Target: tests/unit/policies/test_validator.py, tests/unit/policies/test_default_profile.py, tests/unit/policies/test_effective_policy.py, tests/api/policies/ (publish and delivery tests), tests/integration/platform/test_migration_0005_backfill.py. Deps: —. ~1.5h

**Gate (a)**: T130 green; T128 red as expected.

### Group (b): input validation (US4.6 – US4.9)

- [X] T131 [P] [US4] (RED for IP literals; lock-in for the rest) Write validator tests for FR-101 and FR-102 on data-model.md `policy_app_rules.value` and `policy_domain_rules.domain`: `Game.exe`, `c:\games\game.exe`, `game`, an empty name → `INVALID_EXE_NAME`; an upper-case or 63-character hash → `INVALID_SHA256`; `Example.com`, `example.com.`, a Unicode name, `https://example.com/x`, `example.com:443`, `a..example`, `1.2.3.44` and `10.0.0.1` → `INVALID_HOSTNAME`; the same domain allowed and blocked → `DUPLICATE`; a valid value is stored and signed exactly as sent (never rewritten); ALLOW and BLOCK application rules coexist (FR-109). Only the `1.2.3.44` case is expected to fail (R-55). Target: tests/unit/policies/test_app_rules.py, tests/unit/policies/test_domain_rules.py. Deps: T130. ~2h
- [X] T136 [US4] (GREEN) Refuse a host whose last label is all digits with `INVALID_HOSTNAME` in `hostname_issue` (no new code; the contract documents it in v1.3.10), to pass T131. Target: src/ogk/modules/policies/domain/content.py. Deps: T131. ~1h

**Gate (b)**.

### Group (c): classification dataset file (US4.10, US4.11)

- [X] T133 [P] [US4] (RED) Write the dataset-file gate test for `data/classification/v1/domains.json` (R-49): `version` = 1 and matches the directory; entries sorted by domain; every domain passes the policy hostname check (`INVALID_HOSTNAME` rules; values are validated, never rewritten) and is a registrable domain per `tldextract` with its bundled suffix snapshot only (no network); no duplicate domain, one category per domain (data-model.md `domain_classifications.domain`), categories from the five classified codes, never `UNCLASSIFIED` (data-model.md `domain_classifications.category_code`); ≥ 200 entries in total and ≥ 20 in each of the five classified categories (`UNCLASSIFIED` holds none; FR-103 and SC-020 as revised 2026-12-10); no entry equals, or is a parent domain of, an exempted resource of docs/contract-pack/v1/exemption-baseline.json; entries hold `domain` and `category` only (no comments or other keys); `PROVENANCE.md` exists next to it and names sources and a licence (FR-035, FR-103, FR-104, SC-020). Target: tests/unit/classification/test_dataset_file.py. Deps: —. ~2.5h
- [X] T334 [US4] (GREEN) Curate dataset v1 to pass T133: `data/classification/v1/domains.json` (hand-curated, ≥ 200 domains, ≥ 20 per classified category, sites popular in Vietnam in every category where they exist; domain and category only, no descriptive comments) and `data/classification/v1/PROVENANCE.md` (sources and public rankings consulted per group, curator, date, licence). Print the `AGE_INAPPROPRIATE` entries separately in the session for the project owner's review; the owner reviews the whole list before release, and T349 does not start until that review is recorded in this task's Done note (R-49). Target: data/classification/v1/domains.json, data/classification/v1/PROVENANCE.md. Deps: T133. ~8h Status 2026-12-10: draft v1 committed (210 domains: EDUCATION 50, ENTERTAINMENT 41, SOCIAL_NETWORKING 37, GAMING 44, AGE_INAPPROPRIATE 38; T133 green); `data/` un-ignored for `data/classification/` only. **Review recorded 2026-12-10**: approved as is by the project team (the 38 AGE_INAPPROPRIATE entries reviewed one by one, the other categories skimmed). Licence: the dataset is CC0-1.0 (PROVENANCE.md), the repository MIT (`LICENSE`). T349 may start once its other dependencies are met.

**Gate (c)**.

### Group (d): classification module, reader and lookups

- [X] T129 [P] [US4] (RED) Write contract tests for `GET /domain-categories` (`listCategories`: the six categories with `classified_domains` counts from the dataset; PARENT and ADMIN) and `GET /domain-classifications/{domain}` (`lookupClassification`: PARENT; any normalised hostname, answered for its registrable domain as enforcement does, e.g. `m.youtube.com` → `youtube.com` and its category; `UNCLASSIFIED` when absent, an unknown suffix included). A malformed host, an IP literal or a bare public suffix returns 422 `VALIDATION_FAILED`, `field` `domain`, `issue` `INVALID_HOSTNAME` (declared in Contract Pack v1.4.0; no new issue code). Also unit tests for `RegistrableDomain.of_host` (IDNA A-labels, ≤ 253, offline suffix list, reduction to eTLD+1) and the `ClassificationReader` snapshot (code → sorted domains, read in the caller's transaction with the revision) (FR-033, FR-035). Target: tests/api/classification/test_categories_and_lookup.py, tests/unit/classification/test_registrable_domain.py, tests/integration/classification/test_reader.py. Deps: T334. ~2h Revised 2026-12-10 (owner): the lookup reduces a host to its registrable domain; `NOT_REGISTRABLE` dropped; the strict registrable-only rule stays for the dataset file and its gate test (T133).
- [X] T134 [US4] (GREEN) Implement the classification module to pass T129: `DomainCategory`, `RegistrableDomain`, a `SuffixList` adapter (tldextract with the bundled snapshot, network disabled), `ClassificationReader` (snapshot of data-model.md `domain_classifications.domain` / `domain_classifications.category_code` with `system_revisions.revision`), lookup and list use cases, the two routers, `public.py`, (admin CRUD and the `DatasetChangeListener` binding are deferred with User Story 12, out of v1). Target: src/ogk/modules/classification/. Deps: T129. ~5h

**Gate (d)**.

### Group (e): migration 0006 and dataset-change propagation (US4.11, US4.14)

T337 and T338 (an application `PropagateDatasetChange` use case behind the
`DatasetChangeListener` port, for administrator edits) were dropped on 2026-12-10: User Story 12
is deferred (out of v1), so the propagation serves migrations only and lives in T135.

- [X] T335 [P] [US4] (RED) Write migration 0006 tests on a database at 0005 holding two households, children with and without devices, ACTIVE, REVOKED and REMOVED devices, an ACTIVE device without a `device_policy_state` row, a device under an override, and existing policy audit records (R-50, R-51): after upgrade `domain_classifications` holds the v1 entries and data-model.md `system_revisions.revision` (`classification`) = 1; every ACTIVE device with a state row has data-model.md `device_policy_state.effective_revision` + 1 and `device_policy_state.compiled_revision` NULL; REVOKED, REMOVED and row-less devices unchanged; exactly one `DATASET_CHANGED` record per affected child policy, i.e. per child with a raised device (data-model.md `policy_audit_records.action`, `policy_audit_records.actor_role` `SYSTEM`, `policy_audit_records.source_ip_enc` NULL, `policy_audit_records.origin` `migration:0006_seed_classification`, `policy_audit_records.origin_run_at`, `policy_audit_records.child_id`, `policy_audit_records.policy_id` the child-scope policy, `policy_audit_records.device_id` NULL, `policy_audit_records.new_value` with the change summary and only that child's devices in `revisions`, `policy_audit_records.hash_version` 1), none for a child without a raised device, chained per household after existing records; `ogk audit verify` 0 breaks; each child's history view (`/child-view/policy-history`) shows only its own record and devices; a second upgrade adds 0 rows, revisions and records; locally only (the VPS never downgrades), downgrade (rows removed, counter 0, device revisions and `DATASET_CHANGED` records kept) then upgrade again: the rows return, the counter is 1, every ACTIVE device with a state row is raised by one more, and a second `DATASET_CHANGED` record is written per affected child policy, chained after the first, with `ogk audit verify` 0 breaks (a re-applied release is a new dataset event) (FR-104, FR-107, SC-020, SC-022). Extend T052 schema-at-head with the data. Target: tests/integration/platform/test_migration_0006.py, tests/integration/platform/test_schema_at_head.py. Deps: T334, T107. ~4h
- [X] T336 [US4] (RED) Write the frozen-copy pin tests: the migration's embedded v1 entries equal `data/classification/v1/domains.json`; the migration's frozen hash formula equals the audit module's policy formula 1; the migration imports nothing from `ogk.` (AST scan) (R-50, R-51). Target: tests/integration/platform/test_migration_0006_frozen.py. Deps: T335. ~2h
- [X] T135 [US4] (GREEN) Write data migration `0006_seed_classification` to pass T335 and T336: frozen v1 entries for data-model.md `domain_classifications.domain`, `domain_classifications.category_code` (`domain_classifications.updated_by_user_id` NULL), `system_revisions.revision` 0 → 1, idempotent by the revision guard, and in the same transaction the propagation (raise over data-model.md `device_policy_state.effective_revision` / `device_policy_state.compiled_revision` for ACTIVE devices with a state row; one `DATASET_CHANGED` record per affected child policy) with `SYSTEM`, origin `migration:0006_seed_classification` and `origin_run_at` = the upgrade start, chained with the frozen policy hash formula; no import of application code; tested downgrade (R-50). The propagation serves migrations only (no application use case; User Story 12 deferred). Target: migrations/versions/0006_seed_classification.py. Deps: T335, T336. ~5h

**Gate (e)**: also `alembic upgrade head` / `downgrade base` / `upgrade head` on an empty database and `alembic check`.

### Group (f): category expansion and the document limits (US4.12, US4.13)

- [X] T339 [P] [US4] (RED) Write compiler and delivery tests: every category's `domains[]` is filled from the `ClassificationReader` snapshot at the document's `classification_revision` (allowed and blocked alike, R-52), sorted by code point, `UNCLASSIFIED` always empty; identical inputs give identical bytes; the backend serializer and signer reproduce the Contract Pack v1.3.10 vector `policy-populated-categories` byte for byte (bytes, SHA-256, signature); repeated `GET /device/policy` of one revision compiles 0 extra times (a compiler call counter) and keeps `issued_at` (FR-105, FR-106). Target: tests/unit/policies/test_effective_policy.py, tests/api/policies/test_device_policy_categories.py. Deps: T134. ~3h
- [X] T340 [P] [US4] (RED) Write the document-limit tests: the maximum document (every category blocked, 500 application and 1000 domain rules with 200-character reasons, the full dataset) is ≤ 1 MiB (ordinary suite, so every gate checks it); its compile and sign take ≤ 1 s p95 over 20 trials, written to the report artifact (perf marker, T126 harness); the same measurement is repeated on the 1 GiB VPS in T349 (FR-106, SC-021). Target: tests/unit/policies/test_document_size.py, tests/perf/test_policy_compile_time.py. Deps: T334. ~2h
- [X] T137 [US4] (GREEN) Feed the compiler from `ClassificationReader` (category domains at the revision in force, read in the fetch's transaction) so T339 and T340 pass; the R-42 cache stays the only compile-once mechanism. Target: src/ogk/modules/policies/application/signed_policy.py, src/ogk/modules/policies/domain/effective.py. Deps: T339, T340, T134. ~3h

**Gate (f)**: includes the performance suite once (compile-time report saved as evidence).

### Group (g): precedence and application mode in the simulated agent (US4.15, US4.16)

- [X] T132 [P] [US4] (RED) Write simulated-agent enforcement tests (R-53, Contract Pack v1.4.0): the evaluator decides a host or an application from the signed document and the agent's lock state alone and reads the order from `precedence` (a test document with a permuted `precedence` changes the outcome; the array is `EXEMPTION` > `LOCK_COMMAND` > `SCHEDULE_OR_QUOTA` > `ALLOW_RULE` > `BLOCK_RULE` > `CATEGORY_BLOCK` > `DEFAULT_ALLOW`); `GAMING` blocked plus an allow rule for `vn.example-game.com` → allowed; `example.com` allowed with subdomains plus `ads.example.com` blocked → allowed; time limits are absolute: the allowed `vn.example-game.com` in a restricted schedule slot (bedtime) → blocked, after the quota and grace are used up → blocked, under a `LOCK` command (`LOCK_COMMAND`, reserved; the simulated agent sets the state directly) → blocked; an exempted resource at bedtime, after the quota and under `LOCK` → allowed; an application named in an ALLOW rule at bedtime → blocked; ALLOW and BLOCK application rules side by side while use is permitted, an unnamed application allowed unless a lock, schedule or quota restricts it (FR-109); `UNCLASSIFIED` blocked blocks a host in no list unless an allow rule (while use is permitted) or an exemption applies; a parent allow rule still wins over a category after a dataset version adds the domain to a blocked category; the `policy-populated-categories` vector decides as its note says; a hypothesis property: across random rules, categories, schedule lock, quota lock and LOCK, 0 exempted resources are blocked and, while any lock applies, 0 non-exempted resources are allowed (FR-038, FR-108, SC-012, SC-023). Target: tests/sim_agent/test_precedence.py, tests/property/test_exemptions_never_blocked.py. Deps: T137. ~4.5h
- [X] T341 [US4] (GREEN) Implement the simulated agent's enforcement evaluator (inputs: the signed document and the agent's lock state, i.e. a `LOCK` command in force, the current schedule slot and the quota; `LOCK_COMMAND` and `SCHEDULE_OR_QUOTA` match every host and application while in force; hosts: rule and category domains match the host and, with `include_subdomains`, its subdomains; category lists always cover subdomains; the first matching kind in `precedence` decides) to pass T132. Test code only. Target: tests/agent_sim/enforcement.py, tests/agent_sim/client.py. Deps: T132. ~4h
- [X] T139 [US4] (GREEN) Make the simulated agent keep exemptions reachable in every lock state (quota, schedule, LOCK, grace, expired credentials, offline) and fall back to the installer baseline (docs/contract-pack/v1/exemption-baseline.json) when no valid document is cached (agent-sync §5 rule 6), through the T341 evaluator; completes the T132 property and quickstart Q20's exemption part. Target: tests/agent_sim/client.py, tests/agent_sim/enforcement.py. Deps: T341, T117. ~2h

**Gate (g)**.

### Group (h): exemptions and reasons visible (US4.17)

- [X] T342 [P] [US4] (RED) Write view tests: the parent policy views and `GET /child-view/policy` return `exemptions[]` with `id`, `kind`, `value`, `include_subdomains`, `purpose` and `label` (data-model.md `exempted_resources.id`, `exempted_resources.kind`, `exempted_resources.value`, `exempted_resources.include_subdomains`, `exempted_resources.purpose`, `exempted_resources.label`), sorted by `(kind, value)`, the child's list equal to the parent's; the child view now also shows each rule's and blocked category's reason (FR-031, FR-037); remove `("PolicyView", "exemptions")` from `NOT_YET_PRODUCED` so the response-model test fails until T138 (FR-110). Target: tests/api/policies/test_policy_view_exemptions.py, tests/api/test_response_models.py. Deps: T332, T333. ~2h
- [X] T138 [US4] (GREEN) Produce `PolicyView.exemptions` (label and purpose, the contract's names) in the parent policy routes and `/child-view/policy`, read through the existing exemption reader, and add rule and category reasons to the child view, to pass T342 and keep T129 and T332 green. Target: src/ogk/modules/policies/presentation/responses.py, src/ogk/modules/policies/presentation/routers.py, src/ogk/modules/policies/presentation/child_view.py, src/ogk/modules/policies/application/queries.py. Deps: T342. ~3h

**Gate (h)**: `NOT_YET_PRODUCED` no longer lists `PolicyView.exemptions`.

### Group (i): delivery after a restart and the reconnect load

- [X] T343 [US4] (RED) Write the restart-delivery test (R-51, Contract Pack v1.4.0), each function marked `red(story="US4", task="T350")`: a WebSocket agent and a heartbeat-only agent hold a document on one virtual clock and start from the **worst-case state**: their reconnect and REST heartbeat backoff at its maximum (REST `min(10 min, 5 s × 2^n)` after failed heartbeats while the app was stopped; WebSocket `min(60 s, 1 s × 2^n)`), with a heartbeat just sent before the stop; the in-process app stops; the database is upgraded through 0006 (fixture at 0005); the app starts. For each agent, measured from its **first successful contact** after the restart (the WebSocket `hello`, or the first REST heartbeat that gets a response): it resets its backoff and sends a heartbeat at once, gets `sync_required` and fetches, and holds the new revision within one heartbeat interval (60 s + 5 s jitter) plus the fetch; `hello.latest_effective_revision` is one higher; no `policy.updated` was needed (FR-107, SC-022). Target: tests/sim_agent/test_dataset_update_restart.py. Deps: T135, T137. ~2.5h
- [X] T350 [US4] (GREEN) Make the simulated agent follow Contract Pack v1.4.0 on every successful (re)connection: reset the heartbeat and reconnect backoff, send a heartbeat at once (agent-sync §9, websocket-protocol §8), and fetch on a higher `hello` revision (websocket-protocol §6.1 SHOULD), to pass T343; remove T343's red markers. Test code only. Target: tests/agent_sim/client.py. Deps: T343. ~1h
- [X] T344 [US4] (lock-in, perf) Write the reconnect-load test: 300 ACTIVE devices with state rows are raised by a dataset change, then each fetches once with maximum-size documents: all hold the new revision within 60 s, each compiles exactly once, process RSS grows by ≤ 64 MiB; values in the report artifact (R-56; plan risk "Reconnect herd"). Target: tests/perf/test_restart_herd.py. Deps: T126, T137, T135. ~3h

**Gate (i)**: includes the performance suite once, with the report artifacts saved as evidence.

### Group (j): documentation, traceability and story done

- [X] T345 [P] [US4] Update PRIVACY.md (the account-deletion and administrator wording was corrected on 2026-12-10 with the US12 deferral, together with SECURITY.md and data-model.md; keep it consistent) with: the classification dataset holds domain names only; `DATASET_CHANGED` records per child policy, their origin, what the child sees), README.md (dataset location and review rule) and docs/deployment/vps.md (0006 rehearsal with the second `EnvironmentFile`, the US4 smoke in two phases, `MemoryCurrent` and database size checks). Target: PRIVACY.md, README.md, docs/deployment/vps.md. Deps: T135, T138. ~1.5h
- [X] T346 [US4] Turn T128 green (no US4 red marker left), refresh the Requirement Traceability Matrix rows FR-029 – FR-038, FR-101 – FR-110 and SC-012, SC-020 – SC-023 with the final test files, mark US4 `done` in tests/traceability/manifest.yml once every milestone-mode gate is green on seeds 1, 2 and 3, and save the evidence. Target: tests/acceptance/test_q08_rules_exemptions.py, specs/001-backend-management-system/tasks.md, tests/traceability/manifest.yml, docs/evidence/us4-j-gates.txt. Deps: T128 – T139, T334 – T336, T339 – T345, T350. ~1.5h

**Gate (j)**: US4 `done`; zero red markers for US4.

### Group (k): deployment of the US4 release (each VPS step needs explicit approval)

- [X] T347 [US4] (lock-in, passes at once against the finished release) Write `scripts/vps_smoke_us4.py` like the US3 script (host and admin e-mail as arguments, password through `getpass`, `@example.test` data only, one HTTP connection plus one WebSocket, PASS/FAIL without secrets), one run after the update: dataset revision ≥ 1; `/domain-categories` counts; lookup `m.youtube.com` → the category of `youtube.com`; an IP literal → 422 `INVALID_HOSTNAME`; a policy blocking a category carries that category's domains in the signed document (signature verified); `precedence` is the v1.4.0 order; `exemptions[]` in the parent and child views; an allowed host during a blocked schedule slot is decided "blocked" by the simulated evaluator; revoke → `4403`. Offline tests against the in-process app, as for US3. Target: scripts/vps_smoke_us4.py, tests/sim_agent/test_vps_smoke_us4.py. Deps: T346. ~3h Revised 2026-12-10 (owner): one run instead of `--phase before/after`; delivery to an enrolled device after the restart is covered offline by T343. Done 2026-12-10.
- [X] T348 [US4] Migration 0006 rehearsal **on the VPS**, as T330 (private `mktemp -d` folder owned by `ogk`, mode 700, under /var/tmp; `systemd-run` with the service's settings and a second `EnvironmentFile` overriding only `OGK_DATABASE_PATH` and `OGK_DATA_DIR`; the data key never leaves the VPS): copy the latest backup; `ogk audit verify` with the current release (before); `alembic upgrade head` with the new release; `ogk audit verify` (after). Acceptance: 0 breaks on both chains; `domain_classifications` = the v1 count; classification revision 1; raised devices = ACTIVE devices with a state row; `DATASET_CHANGED` records = children with a raised device; REVOKED and REMOVED unchanged; second upgrade a no-op; duration and database size before and after recorded; delete the folder. Evidence: section "Migration 0006 rehearsal" in docs/evidence/vps-us4.txt (counts only; no host, no paths). Deps: T346. ~1.5h Done 2026-12-10 by the project owner on the VPS: counts as expected (N = 0), see docs/evidence/vps-us4.txt.
- [X] T349 [US4] Update the VPS to the US4 release per docs/deployment/vps.md "Updating to a new release" (backup, install, migrate, switch, restart; rollback = restore the pre-update backup, never `alembic downgrade`), only after the project owner's dataset review is recorded (T334): `MemoryCurrent` and the database size before, the update, readiness through nginx, `ogk audit verify`, `vps_smoke_us4.py` (one run, revised 2026-12-10) and `vps_smoke_us3.py`; record `MemoryCurrent` and `MemoryPeak` and the database size, numbers only; acceptance: `MemoryPeak` stays below `MemoryHigh=450M` (and so below `MemoryMax=600M`) through the update and the smoke tests; run the compile-time measurement of T340 once on the VPS (`ogk` helper or `systemd-run` with the service settings, synthetic document) and record its p95 (target ≤ 1 s, SC-021); record the outcome in docs/evidence/vps-us4.txt (no host, no local paths). Deps: T334, T347, T348. ~2h Done 2026-12-10 by the project owner: release 75e76665bc87, smoke us2/us3/us4 all passed; US4 complete; see docs/evidence/vps-us4.txt.

**Checkpoint (M3 prerequisite)**: US1 – US4 are independently green; a dataset release reaches
every ACTIVE device after a restart.

---

## Phase 7: User Story 5: Privacy-safe activity event synchronization (Priority: P2)

**Regenerated 2026-12-11** by `/speckit-tasks` from the rewritten and clarified US5 (spec
US5.1 – US5.12, FR-048 – FR-055, FR-078 for events, FR-111 – FR-114, SC-024 – SC-026), plan.md
"User Story 5 Design Update", research R-58 – R-68 (R-23, R-24, R-25 revised), data-model.md
§3.6 and Contract Pack v1.4.1. IDs T140 – T153 are kept with updated content, except T147 (the
tombstone foundation), which moves to User Story 8 with the privacy tables: deleted ranges
(`DISCARDED` `DELETED_RANGE`) belong to Story 8 (R-59). New tasks are T351 – T368.

Reused without re-implementation (regression or re-tag only, T351): device authentication and
revocation (US2, US3), `FieldCipher` and `BlindIndexer` (US1), the per-device rate limiter
(US2), the `JobRunner` (US1), the FR-101 and FR-102 checks and the bundled suffix list (US4),
the body-limit middleware and the request log (US1), the nginx shared header include and proxy
429 (US3), heartbeat usage as the only screen-time source (US3).

**Rules for every group**: RED before GREEN; each RED test function carries
`@pytest.mark.red(story="US5", task="Tnnn")` naming its GREEN task, and the marker is removed
when that task is green; no real sleeps (virtual clock); synthetic data only. Every group ends
with the **full** `scripts/check_gates.py` and one commit; seeds 1 – 3 run once at the end of
the story (T365) and before the VPS update.

**Goal**: an enrolled agent's batches are stored exactly once per `event_id`, partially
accepted with content-free per-event outcomes, committed before the answer, refused whole only
for batch-level problems, with the subject encrypted and indexed, nothing of a rejected event in
logs, storage or responses, events kept 90 days, and no effect on screen time or policy.

**Independent test**: quickstart Q9 and section 11, with the API and the simulated agent only;
spec scenarios US5.1 – US5.12 (T140).

### Group (a): acceptance journey and regression of reused parts

- [X] T140 [P] [US5] (RED) Write the journey-level acceptance tests for Q9 covering US5.1 – US5.12, each function marked `red(story="US5", task=…)` with the GREEN task that makes it pass (T150, T151, T356, T357, T359): a valid batch, a replay (`DUPLICATE`), delayed and out-of-order events, a mixed batch with a `window_title` field and a full-URL subject, a cross-child event, 501 events, the 31st batch in 10 minutes, revoke then upload, events past 90 days removed by the job, usage and revisions unchanged. Target: tests/acceptance/test_q09_events.py. Deps: T050. ~3h
- [X] T351 [P] [US5] (regression, no new code) Re-tag the reused tests with the US5 requirements they now also prove and confirm they pass unchanged: the authorization matrix includes `deviceUploadEvents` (device principal, `self_device`) once the route exists (FR-051); the body-limit middleware's 1 MiB `PAYLOAD_TOO_LARGE` (FR-114); the request log carries no body (FR-111); the cipher and blind-index unit tests (FR-112); heartbeat usage as the screen-time source (FR-113). Record the mapping in the matrix. The authorization matrix covers every registered route, so the `deviceUploadEvents` cells are checked when T151 registers the route (group (e)); in this group only the `req` markers change. Target: tests/security/test_authz_matrix.py, tests/unit/platform/test_web_primitives.py (body limit), tests/unit/platform/test_log_privacy.py (request log), tests/unit/platform/test_security_primitives.py (cipher, index), tests/api/device/test_heartbeat.py and tests/integration/devices/test_daily_usage.py (usage source) (markers only). Deps: —. ~1h

**Gate (a)**: the acceptance tests are collected and strict-xfail; nothing else changes.

### Group (b): migration 0007

- [X] T352 [P] [US5] (RED, marked for T146) Write the migration tests: from 0006 an upgrade creates `activity_events` and `event_sync_records` with every column, CHECK, FK, PK and index of data-model.md §3.6 (`activity_events.ts`, `activity_events.device_id`, `activity_events.child_id`, `activity_events.type`, `activity_events.subject_enc`, `activity_events.subject_index`, `activity_events.duration_sec`, `activity_events.policy_id`; `event_sync_records.device_id`, `event_sync_records.event_id`, `event_sync_records.outcome`, `event_sync_records.event_ts`, `event_sync_records.activity_event_id`, `event_sync_records.received_at`), no other column (no `event_id`, address or subject in clear on the event); the CHECKs refuse a non-zero duration for a type other than `app_stop` and a subject pair with one NULL; a second upgrade is a no-op; downgrade to 0006 drops both and upgrade works again; the migration imports nothing from `ogk`. Extend the schema-at-head test (T052). Target: tests/integration/platform/test_migration_0007.py, tests/integration/platform/test_schema_at_head.py. Deps: T135. ~2h
- [X] T146 [US5] (GREEN) Write migration `0007_activity_events` (DDL only; R-58): the two tables of data-model.md §3.6 with the fields cited in T352, their CHECKs, FKs (CASCADE; `event_sync_records.activity_event_id` SET NULL) and indexes `(child_id, ts)`, `(device_id, ts)`, covering `(child_id, type, ts, subject_index, duration_sec)`, `(ts)`, `event_sync_records (event_ts)`; down revision 0006. The privacy tables formerly listed here move to Story 8 (T147). Remove T352's markers. Target: migrations/versions/0007_activity_events.py. Deps: T352. ~2h

**Gate (b)**: migration tests green; head is 0007.

### Group (c): per-event validator

- [X] T142 [P] [US5] (RED, marked for T149) Write the validator unit tests for every reason and the fixed order of R-59 step 6 (first failure wins): `PROHIBITED_FIELD` for any extra key (hypothesis), `MISSING_FIELD`, `INVALID_TYPE`, `INVALID_SUBJECT` by type (R-24 revised, Contract Pack v1.4.1: executable names per FR-101 for `app_start`, `app_stop`, `blocked_app`; registrable domains per FR-102 equal to their own registrable domain for `domain_query`, `blocked_domain`; executable name or empty for `locked`, `quota_warning`; empty for `unlock_request`, `override_granted`; URLs, paths, ports, subdomains, IP literals, window titles refused), `INVALID_DURATION` (outside 0 – 86 400, or non-zero except `app_stop`), `INVALID_TS`, `TS_IN_FUTURE` (> now + 5 min), `DISCARDED` `RETENTION_EXPIRED` (< now − 90 d), `DEVICE_MISMATCH`, `CHILD_MISMATCH`, `UNKNOWN_POLICY`; the server never rewrites a value; no reason or result carries a value of the event. Target: tests/unit/activity/test_event_validator.py. Deps: T002. ~3h
- [X] T353 [P] [US5] (RED, marked for T148) Write the policy-membership tests: a policy of the child (any version) and an override of the device (retired included) belong; another child's policy, another device's override and an unknown id do not. Target: tests/integration/policies/test_policy_membership.py. Deps: T110. ~1h
- [X] T148 [P] [US5] (GREEN) Implement `PolicyMembership` in `policies/public.py` (read-only query) to pass T353; remove its markers. Target: src/ogk/modules/policies/public.py, src/ogk/modules/policies/infrastructure/. Deps: T353. ~1h
- [X] T149 [US5] (GREEN) Implement the activity domain to pass T142: `EventEnvelope`, the per-event `EventValidator` (pure, with injected `SuffixList`, clock and ownership facts; reuses the FR-101 and FR-102 checks, no pydantic messages), the reasons and outcomes as enums. Remove T142's markers. Target: src/ogk/modules/activity/domain/. Deps: T142, T134. ~4h

**Gate (c)**: validator and membership tests green; import contracts kept (`activity` reads `policies` and `devices` through `public.py` only).

### Group (d): ingestion transaction

- [X] T144 [P] [US5] (RED, marked for T150) Write the idempotency tests (SC-005, SC-024): the same batch three times, events re-batched in other batches, across app re-creation, two concurrent uploads of the same `event_id`s (one stores, the other answers `DUPLICATE`), a known `event_id` with a different body is `DUPLICATE` and the stored event is unchanged, two identical events with different `event_id`s both stored, uniqueness per device (the same `event_id` from two devices stores twice). Target: tests/integration/activity/test_idempotency.py. Deps: T050. ~2h
- [X] T145 [P] [US5] (RED, marked for T150) Write the ingestion rule tests: partial batches (FR-053a); commit before the answer with failure injection after the inserts (FR-054: nothing stored, no 200); late and out-of-order events keep their `ts`; retention floor → `DISCARDED`; results in request order by `event_id` with the summary counts; the subject stored as `subject_enc` + `subject_index` (decrypts to the sent value, equal subjects share an index, the index differs from the e-mail index of the same string) and both NULL for an empty subject (data-model.md §3.6 `activity_events.subject_enc`, `activity_events.subject_index`). Target: tests/integration/activity/test_ingestion_rules.py. Deps: T050. ~3h
- [X] T354 [P] [US5] (RED, marked for T150) Write the revoke-race and no-side-effect tests: a revoke committed after the request passed authentication but before the write transaction → 403 `DEVICE_REVOKED`, 0 rows in both tables; events never change `device_daily_usage`, remaining quota, policy versions or effective revisions and push nothing (FR-113, SC-026). Target: tests/integration/activity/test_revoke_race_and_isolation.py. Deps: T050. ~2h
- [X] T150 [US5] (GREEN) Implement `IngestEventBatch` and its repositories (R-59 steps 5 – 8): one dedup lookup for the batch, the validator, one `BEGIN IMMEDIATE` transaction that re-reads the device status (revoke wins), inserts events with `FieldCipher` (AAD `activity_events.subject`) and `BlindIndexer` (`activity.subject\0` prefix) and the `ACCEPTED` / `DISCARDED` sync records, then builds the results after commit. Remove the markers of T144, T145, T354. Target: src/ogk/modules/activity/application/, src/ogk/modules/activity/infrastructure/. Deps: T149, T148, T146, T144, T145, T354. ~5h

**Gate (d)**: ingestion, idempotency and race tests green.

### Group (e): the route

- [X] T141 [P] [US5] (RED, marked for T151) Write the contract tests for `POST /device/event-batches` (Contract Pack v1.4.1): 200 bodies valid against `EventBatchResult`; more than 500 events or a body over 512 KiB → 413 `BATCH_TOO_LARGE` (by `Content-Length` and by bytes read); over 1 MiB → 413 `PAYLOAD_TOO_LARGE` (existing middleware); not JSON, no `batch_id`, empty `events`, a missing or repeated `event_id` → 422 `MALFORMED_BATCH` with no detail values; the 31st batch from one device within 10 minutes → 429 `RATE_LIMITED` with `Retry-After`, another device unaffected; 401 expired token; 403 revoked; no batch-level `Idempotency-Key`; 503 `DATABASE_BUSY` retryable. Target: tests/api/device/test_event_batches.py. Deps: T051. ~2h
- [X] T151 [US5] (GREEN) Implement the route (R-59 steps 1 – 4 and 8): device authentication, the per-device `SlidingWindowRateLimiter` (30 per 600 s), its own capped body reading (512 KiB), envelope checks, fixed error messages, the `IngestEventBatch` call, the response model; register it in `bootstrap.py`. Remove T141's markers. Target: src/ogk/modules/activity/presentation/, src/ogk/bootstrap.py. Deps: T150, T141. ~3h

**Gate (e)**: contract and acceptance parts for the route green; the authorization matrix lists the operation.

### Group (f): nginx location and 413 handler

- [X] T355 [P] [US5] (RED, marked for T356) Extend the nginx config test: a `limit_req_zone` `ogk_events_rate` at 60 r/min keyed by `$binary_remote_addr`; `location = /api/v1/device/event-batches` with `limit_req zone=ogk_events_rate burst=120 nodelay`, no `proxy_set_header` of its own (so it inherits the shared include and its `X-Forwarded-For` overwrite); an `error_page 413` named location answering `{"error":{"code":"PAYLOAD_TOO_LARGE",…}}` with HSTS, `Cache-Control: no-store` and the request id, like the 429 one; `client_max_body_size 1m` unchanged. Target: tests/integration/platform/test_nginx_config.py. Deps: —. ~1h
- [X] T356 [US5] (GREEN) Add the zone, the location and the 413 handler to the site; run `nginx -t` of the installed form in a throwaway container (as for T328). Remove T355's markers. Target: deploy/vps/nginx-ogk.conf. Deps: T355. ~1h

**Gate (f)**: nginx config test green.

### Group (g): no-content guarantee

- [X] T143 [P] [US5] (RED only for the crash-path functions, marked for T357; the other functions are lock-in tests without a marker, because T151 is already green when this group runs) Write the no-content tests (FR-055, FR-111, SC-010, SC-025; R-60): sentinel strings in prohibited keys and values, invalid subjects, a malformed body and an oversized body; capture logs at every level (DEBUG included) and assert no sentinel in any log record, in any response, or in the database file (byte search of the file after a WAL checkpoint); schema introspection shows `activity_events` holds only `id` and the seven fields (subject as `subject_enc` + `subject_index`); the crash path: an unexpected error forced inside validation with a sentinel in the body leaves no sentinel in the logs (the traceback included) and answers 500 `INTERNAL`. Target: tests/privacy/test_prohibited_fields_and_schema.py. Deps: T050. ~3h
- [X] T357 [US5] (GREEN) Make the event route re-raise an unexpected error as a content-free error that keeps only the exception type, so the global handler's traceback carries no request content (R-60). Remove the remaining T143 markers. Target: src/ogk/modules/activity/presentation/. Deps: T143, T151. ~1h

**Gate (g)**: no-content tests green.

### Group (h): retention of events

- [X] T358 [P] [US5] (RED, marked for T359) Write the retention job tests with the virtual clock: events and sync records with `ts` / `event_ts` older than 90 days are deleted, newer ones kept, in chunks of 1 000 per transaction; the lease prevents an overlapping run; each run writes one structured log entry with actor `SYSTEM`, no address, origin `job:retention_activity`, run time and counts and no content, and no audit record (R-62, R-67); daily usage untouched (Story 8). Target: tests/privacy/test_retention_activity.py (T180, Story 8, extends it with usage and tombstones). Deps: T050. ~2h
- [X] T359 [US5] (GREEN) Implement and register the `retention_activity` job (1 h) for events and sync records, to pass T358; remove its markers. Target: src/ogk/modules/activity/application/retention.py, src/ogk/bootstrap.py. Deps: T358, T146. ~2h

**Gate (h)**: retention tests green.

### Group (i): device purge deletes usage and events

- [X] T360 [P] [US5] (RED, marked for T361) Write the purge tests (R-68): a REVOKED or REMOVED device past 90 days with daily usage rows, events and sync records is purged with all of them in one transaction; one inside the 90 days keeps everything; an ACTIVE device's rows are never touched; another device's rows are untouched; credentials, commands, privacy and child-request references still make it wait; the run writes one structured log entry with actor `SYSTEM`, no address, origin `job:purge_removed_devices`, run time and counts (R-67). Target: tests/integration/devices/test_purge_usage_and_events.py. Deps: T288, T146. ~2h
- [X] T361 [US5] (GREEN) Extend `purge_removed_devices`: before the device row, delete its `device_daily_usage`, `activity_events` and `event_sync_records` rows (the activity rows through an `activity.public` deleter, not the foreign-key cascade); keep the other reference checks. Remove T360's markers. Target: src/ogk/modules/devices/application/purge.py, src/ogk/modules/devices/infrastructure/, src/ogk/modules/activity/public.py. Deps: T360, T150. ~2h

**Gate (i)**: purge tests green; PRIVACY.md's 90-day promise for removed devices holds.

### Group (j): property and performance (lock-in)

- [X] T362 [P] [US5] (lock-in) Write the property test: random batches of valid and invalid events, replayed in random order and re-batched, store each `event_id` once per device and report `DUPLICATE` for each stored before (SC-024). Target: tests/property/test_event_dedup.py. Deps: T151. ~2h
- [X] T363 [P] [US5] (lock-in, perf) Write the event-batch perf test (R-63): 100 batches of 500 valid mixed events through the app; p95 ≤ 0.5 s per batch, RSS growth ≤ 32 MiB, bytes per event from the database size growth; values in the report artifact. Target: tests/perf/test_event_batches.py. Deps: T151, T126. ~2h

**Gate (j)**: includes the performance suite once, with the report artifacts saved as evidence.

### Group (k): simulated agent event queue

- [X] T153 [P] [US5] (RED, marked for T152) Write the simulated event-sync tests: events get a stable `event_id`; upload at ≥ 100 queued, every 5 minutes (virtual clock) or on reconnect; at most 500 per batch, split on 413; outcomes remove events from the queue; a lost response (committed, reply dropped) resends the same `event_id`s and gets `DUPLICATE`; 429 and 503 back off with the REST backoff. Target: tests/sim_agent/test_event_sync.py. Deps: T151. ~2h
- [X] T152 [US5] (GREEN) Implement the event queue in the simulated agent to pass T153; remove its markers. Target: tests/agent_sim/client.py, tests/agent_sim/events.py. Deps: T153. ~3h

**Gate (k)**: simulated-agent tests green.

### Group (l): documentation, traceability and story done

- [X] T364 [P] [US5] Update PRIVACY.md (rows for `activity_events` with the encrypted subject and its blind index, and `event_sync_records`; 90 days in the retention table; removed devices purged with their usage and events; rejected events never stored or logged), README.md (event upload and its limits), docs/deployment/vps.md (0007 rehearsal with the second `EnvironmentFile`, the events location and `nginx -t`, the US5 smoke, the sentinel check of the service log, `df` and database size, pointing to the "Disk budget" section; the droplet disk is 24 GB, corrected from 10 GB on 2026-12-13). Target: PRIVACY.md, README.md, docs/deployment/vps.md. Deps: T359, T361, T356. ~1.5h
- [X] T365 [US5] Turn T140 green (no US5 red marker left), refresh the matrix rows FR-048 – FR-055, FR-111 – FR-114, SC-024 – SC-026 (and FR-078's event part) with the final test files, mark US5 `done` in tests/traceability/manifest.yml once every milestone-mode gate is green on seeds 1, 2 and 3, and save the evidence. Target: tests/acceptance/test_q09_events.py, specs/001-backend-management-system/tasks.md, tests/traceability/manifest.yml, docs/evidence/us5-l-gates.txt. Deps: T140 – T153 (without T147), T351 – T364. ~1.5h

**Gate (l)**: US5 `done`; zero red markers for US5.

### Group (m): US5 smoke script

- [X] T366 [US5] (lock-in) Write `scripts/vps_smoke_us5.py` like the US4 script (host and admin e-mail as arguments, password through `getpass`, `@example.test` only, one HTTP connection, PASS/FAIL without content): a valid batch; a mixed batch with a per-run sentinel in a prohibited field and an invalid subject (outcomes only); a replay → `DUPLICATE`; 501 events → 413; a repeated `event_id` → 422; another device's id → `DEVICE_MISMATCH`; revoke → 403 and nothing stored; one batch's time; it prints the sentinel's run id so the operator can count it in the service log, and a closing reminder to record `df -h /var/lib/ogk /var/backups/ogk` and the database size (vps.md "Disk budget"; the script itself never reads the server's disk). Offline tests against the in-process app, as for US4. Target: scripts/vps_smoke_us5.py, tests/sim_agent/test_vps_smoke_us5.py. Deps: T365. ~3h

**Gate (m)**: script and its offline tests green (full gates).

### Group (n): deployment of the US5 release (the project owner runs every VPS command)
- [X] T367 [US5] Migration 0007 rehearsal **on the VPS** on a copy of the latest backup, as T348 (second `EnvironmentFile`, private folder, the data key never leaves the VPS). Acceptance: both chains unchanged with 0 breaks; `alembic current` 0007; both tables present and empty; second upgrade a no-op; the real database still at 0006; database size, `df -h /var/lib/ogk /var/backups/ogk` and duration before and after. Evidence: section "Migration 0007 rehearsal" in docs/evidence/vps-us5.txt (counts only). Target: docs/evidence/vps-us5.txt. Deps: T146, T364. ~1h
- [X] T368 [US5] Update the VPS to the US5 release per docs/deployment/vps.md (backup, install, new nginx site with `nginx -t`, migrate, switch, restart; rollback = restore the pre-update backup, never `alembic downgrade`): readiness, `ogk audit verify`, `vps_smoke_us5.py`, `vps_smoke_us4.py`, the service log holds 0 lines with the smoke's sentinel, `MemoryCurrent` / `MemoryPeak` below `MemoryHigh`, database size and `df -h /var/lib/ogk /var/backups/ogk` before the update and after the smoke, compared with vps.md "Disk budget" (the droplet disk is 24 GB, corrected from 10 GB on 2026-12-13), the perf test's batch time once on the VPS. Evidence: docs/evidence/vps-us5.txt (no host, no local paths). Deps: T366, T367. ~2h

**Gate (n)**: smoke passed on the VPS; evidence recorded.

---

## Phase 8: User Story 6: Remote emergency commands (Priority: P2)

**Regenerated 2026-12-13** by `/speckit-tasks` from the rewritten and clarified US6 (spec
US6.1 – US6.20, FR-056 – FR-062, FR-078 for commands, FR-115 – FR-121, SC-004 as revised,
SC-027 – SC-029), plan.md "User Story 6 Design Update", research R-69 – R-80 (refining R-22),
data-model.md §3.7 and Contract Pack v1.5.0. IDs T154 – T170 are kept with updated content;
new tasks are T369 – T389. No administrator task (User Story 12 is deferred) and no child-request
task (User Story 10): `child_requests` and `remote_commands.child_request_id` come with US10.

Reused without re-implementation (regression or re-tag only, T369): the WebSocket endpoint and
`ConnectionRegistry` (US3), the REST heartbeat (US3), `Idempotency-Key` handling (US1), the
per-device `SlidingWindowRateLimiter` (US2, US5), audit with the client IP and the 503 (US1),
the `JobRunner` and the retention pattern (US1, US5), `devices.command_seq` and
`DeviceDirectory` (US2), the device read model (US3, T318), the existing after-commit device
ports (T086, unchanged), the simulated agent and its precedence evaluator (US3, US4).

**Rules for every group**: RED before GREEN; every implementation task has a preceding test
task whose functions carry `@pytest.mark.red(story="US6", task="Tnnn")` naming the GREEN task,
and the marker is removed when that task is green. **A red marker goes only on functions that
fail before their GREEN task**; invariants that already hold when the test is written (for
example "nothing is listed" while delivery does not exist yet) go in **unmarked regression
functions in the same file**, seeding `remote_commands` rows directly where the use case does
not exist yet, because red markers are strict xfail and an unexpected pass fails the gate.
Only US6 is `in_progress` in
tests/traceability/manifest.yml (set in group (a)); no real sleeps (virtual clock); synthetic
data only (`@example.test`). Every group ends with the **full** `scripts/check_gates.py`, one
commit, and **its own evidence file** `docs/evidence/us6-<group>-gates.txt` (plus
`us6-<group>-red.txt` for the RED run; never overwritten, no local paths). Seeds 1 – 3 run once
at the end of the story (T385) and before the VPS update.

**Stop points** (wait for the project owner): **STOP 1** before migration 0008 is run for the
first time anywhere: between T370 (whose red run cannot execute 0008, which does not exist yet)
and T161; **STOP 2** before the deployment group (o).

**Goal**: a parent locks, unlocks or grants 15 minutes to one of their ACTIVE devices; the
command is delivered over WebSocket or heartbeat until acknowledged, executed at most once,
reported only from the agent's result, superseded, expired or closed by a revoke as the contract
says, audited at issue, and deleted 90 days after it ends.

**Independent test**: quickstart Q10, Q11 and section 12, with the API and the simulated agent
only; spec scenarios US6.1 – US6.20 (T154).

### Group (a): acceptance journeys, regression of reused parts, story in progress

- [X] T369 [US6] (regression, no new code; first task of the story) Set US6 `in_progress` in tests/traceability/manifest.yml (requirements unchanged: FR-056 – FR-062, FR-115 – FR-121, SC-027 – SC-029). Re-tag the reused tests with the US6 requirements they now also prove and confirm they pass unchanged: the WebSocket handshake, registry and `4403` tests (FR-058); the `Idempotency-Key` tests (FR-056); the client-address 503 tests (FR-121); the rate-limiter unit tests (FR-118); T086's after-commit port tests stay **unchanged** with their FR-022 tag only (FR-119 is proven by T379); the evaluator's `LOCK_COMMAND` cases (FR-116). Record the mapping in the matrix. Target: tests/traceability/manifest.yml, the re-tagged test files (markers only). Deps: —. ~1h
- [X] T154 [P] [US6] (RED) Write the journey-level acceptance tests for Q10 and Q11 covering US6.1 – US6.20, each function marked `red(story="US6", task=…)` with the **last** GREEN task it needs: route-only journeys (404, 409, admin 403, 503, 429, idempotent replay, list paging) → T164; `DELIVERED` never shown as `EXECUTED` → T165; revoke closes open commands → T166; LOCK and GRANT expiry → T378; retention → T167; every journey that needs the simulated agent to reach `EXECUTED` or `FAILED` (each type executed, status order and step times, failure codes, duplicate delivery, offline and restart, supersession, LOCK with exemptions, UNLOCK in a restricted slot, the grant's 900 s, which also needs T382) → T168. Journeys: issue each type to a connected agent → `EXECUTED`; another household 404, REVOKED/REMOVED 409, admin 403; revoke closes open commands; no client IP → 503; the 11th command in a minute → 429; idempotent replay; `DELIVERED` never shown as `EXECUTED`; status order and step times; `FAILED` with a code only; list paging; duplicate delivery executes once; offline → `PENDING` survives a restart and is delivered on reconnect; LOCK expiry after 10 min and GRANT at local midnight; LOCK then UNLOCK offline → `SUPERSEDED`; LOCK effect with exemptions; UNLOCK in a restricted slot stays restricted; GRANT adds 900 s for the day; retention after 90 days. Target: tests/acceptance/test_q10_q11_commands.py. Deps: T369. ~4h

**Gate (a)**: the acceptance tests are collected and strict-xfail; nothing else changes. Evidence: docs/evidence/us6-a-red.txt, docs/evidence/us6-a-gates.txt.

### Group (b): migration 0008 — **STOP 1 before the first run of 0008**

- [X] T370 [P] [US6] (RED, marked for T161) Write the migration tests: from 0007 an upgrade creates `remote_commands` with every column, CHECK, FK, UQ and index of data-model.md §3.7 (`remote_commands.id`, `remote_commands.parent_id`, `remote_commands.device_id`, `remote_commands.type`, `remote_commands.grant_minutes`, `remote_commands.seq`, `remote_commands.status`, `remote_commands.origin`, `remote_commands.issued_by_user_id`, `remote_commands.idempotency_key`, `remote_commands.request_hash`, `remote_commands.created_at`, `remote_commands.expires_at`, `remote_commands.delivered_at`, `remote_commands.acknowledged_at`, `remote_commands.completed_at`, `remote_commands.failure_code`, `remote_commands.closed_origin`, `remote_commands.superseded_by_id`) and no `child_request_id`; the CHECKs refuse a grant without 15 minutes, a failure code without `FAILED`, an `EXPIRED` row without `closed_origin`, a terminal row without `completed_at`; the partial indexes exist with their predicates; `household_audit_records` accepts `COMMAND_ISSUED`, keeps every row in order with an unbroken hash chain (`ogk audit verify` on a seeded database with records of every action), keeps all its constraints and both immutability triggers (UPDATE and DELETE still abort); `policy_audit_records` untouched; a second upgrade is a no-op; downgrade to 0007 drops the table and restores the previous action CHECK with the chain intact; upgrade works again; the migration imports nothing from `ogk`. Extend the schema-at-head test (T052). Target: tests/integration/platform/test_migration_0008.py, tests/integration/platform/test_schema_at_head.py. Deps: T146. ~3h
- [X] T161 [US6] (GREEN) Write migration `0008_commands` (R-69, R-75): `remote_commands` per data-model.md §3.7 with `remote_commands.id`, `remote_commands.parent_id`, `remote_commands.device_id`, `remote_commands.type`, `remote_commands.grant_minutes`, `remote_commands.seq`, `remote_commands.status`, `remote_commands.origin`, `remote_commands.issued_by_user_id`, `remote_commands.idempotency_key`, `remote_commands.request_hash`, `remote_commands.created_at`, `remote_commands.expires_at`, `remote_commands.delivered_at`, `remote_commands.acknowledged_at`, `remote_commands.completed_at`, `remote_commands.failure_code`, `remote_commands.closed_origin`, `remote_commands.superseded_by_id` (no `child_request_id`), each with the CHECK, FK, UQ and index stated there; rebuild `household_audit_records` so its action CHECK (data-model.md, `household_audit_records.action`; 0005's `HOUSEHOLD_ACTIONS`) adds `COMMAND_ISSUED` (the 0005 rebuild pattern: rows, order and hash chain kept, constraints and both triggers re-created); down revision 0007. Declare the same constraints and indexes on the ORM models so `alembic check` reports no drift (the gate's migration step). Remove T370's markers. Target: migrations/versions/0008_commands.py, src/ogk/modules/commands/infrastructure/models.py, src/ogk/modules/audit/infrastructure/models.py. Deps: T370, **STOP 1**. ~4h

**Moved into group (b) (approved 2026-12-13)**: the US5 purge-safety test requires a bound checker or eraser in the same change as a new table referencing `devices`. So the purge part of T160 (tests/integration/devices/test_purge_commands.py, red first) and the commands `DeviceDataEraser` of T167 (src/ogk/modules/commands/infrastructure/device_eraser.py, bound in `bootstrap.PORT_BINDINGS` through `commands.public`) are done here; group (j) keeps retention. `test_migration_0007.py` pins its two head upgrades to `"0007"` (approved). T370 also asserts that no table references `household_audit_records`, that 0008 sets no PRAGMA (as 0005), and that `foreign_key_check` and `integrity_check` are clean after the upgrade and the downgrade.

**Gate (b)**: migration tests green; head is 0008; the gate's up/down/up and `alembic check` pass. Evidence: docs/evidence/us6-b-red.txt, docs/evidence/us6-b-gates.txt.

### Group (c): command domain

- [X] T157 [P] [US6] (RED, marked for T162) Write the domain unit tests: every allowed move of the state machine (data-model §3.7), including `PENDING → EXECUTED` and `PENDING → FAILED` when the agent's result arrives before the delivery mark, and every refused one as a no-op returning the current status; terminal statuses immutable; `closed_origin` set exactly with `EXPIRED` / `SUPERSEDED`; `completed_at` set on every terminal move; a `FAILED` result needs one of the four failure codes, `EXECUTED` refuses one; lazy expiry (a non-terminal command with `expires_at <= now` is `EXPIRED`); LOCK/UNLOCK supersede each other and themselves, GRANT never; expiry instants: +10 min, and the next local midnight in two time zones including a DST change and a zone where midnight does not exist that day (first existing instant). Target: tests/unit/commands/test_command_domain.py. Deps: T002. ~3h
- [X] T162 [P] [US6] (GREEN) Implement the commands domain (R-72, R-73): `Command`, `CommandType`, `CommandStatus`, `ClosedOrigin`, the single `transition(command, event, now)` function, `expires_at_for(type, created_at, time_zone)`, the supersession rule. Remove T157's markers. Target: src/ogk/modules/commands/domain/. Deps: T157. ~3h

**Gate (c)**: domain tests green; import contracts kept. Evidence: docs/evidence/us6-c-red.txt, docs/evidence/us6-c-gates.txt.

### Group (d): issuing, listing and reading commands (parent)

- [X] T155 [P] [US6] (RED, marked for T164) Write the contract tests for `POST /devices/{device_id}/commands`, `GET /devices/{device_id}/commands`, `GET /commands/{command_id}` (Contract Pack v1.5.0): 201 bodies valid against `Command` (`PENDING`, `seq`, `expires_at`, `grant_minutes` 15 only for grants); another household's device or one of a deleted child → 404; REVOKED / REMOVED → 409 `CONFLICT`; unknown `type` or extra field → 422; the 11th command to one device within 60 s → 429 `RATE_LIMITED` with `Retry-After`, another device unaffected, an idempotent replay not counted; no client IP → 503 `CLIENT_ADDRESS_UNAVAILABLE` and nothing created; `Idempotency-Key` replay → 200 with `Idempotent-Replayed: true` and one command, other body → 422 `IDEMPOTENCY_KEY_REUSED`; CSRF required; admin session → 403 on all three routes; the ownership check runs before the rate limiter (another household's device → always 404, never 429, even after 10 requests); refused requests (404, 409, 422, 503) and idempotent replays do not count toward the 10 per minute; 201 bodies carry `origin: PARENT` and `child_request_id: null`; the list newest first with `limit`/`cursor`; reads show lazy `EXPIRED`. Target: tests/api/commands/test_issue_and_status.py. Deps: T051. ~3h
- [X] T371 [P] [US6] (RED, marked for T372 and T163) Write the issue integration tests. One function calls `devices.public.allocate_command_seq` directly (increments by one; refused for a REVOKED or REMOVED device; nothing changed then), marked T372; the others are marked T163: `seq` is `devices.command_seq + 1`, never reused after the device's commands are deleted, unique under two concurrent issues; a LOCK supersedes every open LOCK/UNLOCK (`PENDING`, `DELIVERED`, `ACKNOWLEDGED`) in the same transaction with `superseded_by_id`, grants untouched; one `COMMAND_ISSUED` household audit record (actor `PARENT`, user id, encrypted client IP, values `{command_id, type}`, nothing else); a revoke committed before the issue's write transaction → 409 and nothing written (revoke wins); a failure after the insert rolls back the sequence, the supersession, the command and the audit record together; the idempotency key survives an app re-creation; nothing the device receives names the parent (FR-121). Target: tests/integration/commands/test_issue_command.py. Deps: T050. ~3h
- [X] T372 [US6] (GREEN) Add `allocate_command_seq(uow, parent_id, device_id)` to `devices.public` (`UPDATE … SET command_seq = command_seq + 1 WHERE … AND status = 'ACTIVE' RETURNING command_seq`); remove its T371 markers. Target: src/ogk/modules/devices/public.py, src/ogk/modules/devices/infrastructure/directory.py. Deps: T371. ~1h
- [X] T163 [US6] (GREEN) Implement the commands repository and the use cases `IssueCommand` (owner check, `BEGIN IMMEDIATE`, sequence, supersession, insert, audit, `on_commit` delivery and `command.cancelled` hooks), `ListCommands`, `GetCommand` (lazy expiry on read); `commands.public` for the gateway. Remove the remaining T371 markers. Target: src/ogk/modules/commands/application/, src/ogk/modules/commands/infrastructure/, src/ogk/modules/commands/public.py. Deps: T162, T161, T372, T371. ~5h
- [X] T164 [US6] (GREEN) Implement the three parent routes with the per-device `SlidingWindowRateLimiter` (10 per 60 s), `Idempotency-Key`, CSRF and the response models; register them in `bootstrap.py`. Remove T155's markers and T154's markers for the route-only journeys. Target: src/ogk/modules/commands/presentation/, src/ogk/bootstrap.py. Deps: T163, T155. ~3h

**Approved 2026-12-13**: `tests/api/test_response_models.py` (US3) accepts the scalar enum `$ref` `CommandStatus` (one line); any other scalar enum `$ref` of the v1.5.0 command schemas may be added there in later US6 groups, reported at STOP 2.

**Gate (d)**: contract and issue tests green; the authorization matrix lists the three operations (PARENT only). Evidence: docs/evidence/us6-d-red.txt, docs/evidence/us6-d-gates.txt.

### Group (e): acknowledgements and results

- [X] T156 [P] [US6] (RED, marked for T374) Write the device ack and result tests (REST `POST /device/commands/{id}/acknowledgements` and `/results`, and the same use cases as the WebSocket will call): `PENDING|DELIVERED → ACKNOWLEDGED`, results `EXECUTED` / `FAILED` with `completed_at`; repeats return the current status and change nothing; a result for a terminal command is a no-op; a result for an `EXPIRED` command (stored or due) answers `EXPIRED`, changes nothing and records one `LATE_COMMAND_RESULT` security event (device id and reason only); `FAILED` without a code, `EXECUTED` with one, an unknown code or any extra field → 422 with no value echoed and nothing logged; another device's or an unknown command → 404; 401 / 403 `DEVICE_REVOKED` as for other device routes. Target: tests/api/device/test_command_ack_result.py. Deps: T051. ~2h
- [X] T374 [US6] (GREEN) Implement `AcknowledgeCommand` and `ReportCommandResult` (conditional updates through `transition`, the security event) and the two device routes; register them. Remove T156's markers. Target: src/ogk/modules/commands/application/, src/ogk/modules/commands/presentation/, src/ogk/bootstrap.py. Deps: T163, T156. ~3h

**Gate (e)**: ack and result tests green. Evidence: docs/evidence/us6-e-red.txt, docs/evidence/us6-e-gates.txt.

### Group (f): delivery over WebSocket and heartbeat

- [X] T375 [P] [US6] (RED, marked for T377) Write the registry unit tests for the written-callback. Red: an outbox entry's callback runs once after its frame was written; never for a frame discarded by close, overflow or revocation. Unmarked regression: frames without a callback behave as before (the existing registry tests stay unchanged). Target: tests/unit/device_gateway/test_registry_written_callback.py. Deps: T121. ~1h
- [X] T158 [P] [US6] (RED, marked for T165) Write the WebSocket delivery tests. Unmarked regression (already true): nothing is sent after an issue that rolled back; an unknown command id in `command.ack` → `error NOT_FOUND`. Red: `command.deliver` (contract fields, `server_time`, no parent data) right after the issue commits, nothing after a rollback; `DELIVERED` only once the frame was written; on every `hello` all unacknowledged open commands (`PENDING`, `DELIVERED`) in `seq` order, at most 6 posted at a time and the next after each ack, result or heartbeat, `ACKNOWLEDGED` ones not re-sent; `command.ack` / `command.result` over the socket answered `command.ack.ok` / `command.result.ok` (no longer `NOT_FOUND`); a superseded command → `command.cancelled {reason: SUPERSEDED}` to a connected agent. Target: tests/ws/test_command_delivery.py. Deps: T050. ~3h
- [X] T376 [P] [US6] (RED, marked for T165) Write the REST redelivery tests (research R-71, clarified 2026-12-13). Unmarked regression (rows seeded directly; already true while the list is empty): `EXPIRED` and `SUPERSEDED` commands are never listed. Red: every heartbeat response lists the unacknowledged open commands (seq order, at most 50) and marks `PENDING` ones `DELIVERED`; a command marked `DELIVERED` through a heartbeat whose response is dropped is listed again in the next heartbeat, then the simulated agent executes it **once** and one result is applied; an acknowledged command is no longer listed; with 51 open commands the 51st is listed once earlier ones are acknowledged. Target: tests/integration/device_gateway/test_heartbeat_redelivery.py. Deps: T050. ~2h
- [X] T377 [US6] (GREEN) Add the optional written-callback to registry outbox entries and call it from the connection's writer after `send_text` returns. Remove T375's markers. Target: src/ogk/modules/device_gateway/registry.py, src/ogk/modules/device_gateway/presentation/ws.py. Deps: T375. ~1h
- [X] T165 [US6] (GREEN) Implement gateway delivery (R-71): post after commit, `MarkDelivered` from the written-callback, the unacknowledged list after `hello` with the 6-frame window and its continuation, `command.ack` / `command.result` handling through T374's use cases, `command.cancelled`, and the REST heartbeat's `commands` list with the `DELIVERED` marking. Remove the red markers of T158 and T376, and T154's marker for "`DELIVERED` never shown as `EXECUTED`". Target: src/ogk/modules/device_gateway/application/, src/ogk/modules/device_gateway/presentation/. Deps: T377, T374, T158, T376. ~4h

**Note (2026-12-13)**: to keep red journeys from blocking, the WebSocket tests bound every wait with a heartbeat whose ack ends the read; the gateway tops up the in-flight commands before it answers a heartbeat, so those deliveries come before the ack.

**Approved 2026-12-13**: `tests/sim_agent/test_dataset_update_restart.py` (US4, T343) runs today's application on a 0005 database before its update; its pre-update app now gets an empty command queue (`NoCommandsYet`), since the heartbeat lists commands from 0008's table. The scenario and its assertions are unchanged.

**Gate (f)**: delivery tests green; the US3 WebSocket and heartbeat tests pass unchanged. Evidence: docs/evidence/us6-f-red.txt, docs/evidence/us6-f-gates.txt.

### Group (g): expiry and restart

- [X] T159 [P] [US6] (RED, marked for T378) Write the restart and expiry tests with the virtual clock. Unmarked regression (already true after T165): `PENDING` commands survive an app re-creation and are delivered on the next connection or heartbeat (SC-028); a command stored `EXPIRED` is never delivered. Red: the `expire_commands` job (10 s, lease) moves overdue open commands to `EXPIRED` with `closed_origin = 'EXPIRY'` and `completed_at = expires_at` (SC-029: within 15 s), writes one structured log entry (actor `SYSTEM`, origin `job:expire_commands`, run time, counts, no content) only when rows changed, pushes nothing; an overdue command still stored open is not delivered; a lazy check on ack, result and delivery persists `EXPIRED` the same way. Target: tests/integration/commands/test_restart_and_expiry.py. Deps: T050. ~2h
- [X] T378 [US6] (GREEN) Implement and register the `expire_commands` job and the persisted lazy expiry on the write paths. Remove T159's markers and T154's markers for the expiry journeys. Target: src/ogk/modules/commands/application/expiry.py, src/ogk/bootstrap.py. Deps: T163, T165, T159. ~2h

**Note (2026-12-13)**: restart survival, "never delivered when overdue" and the stored lazy expiry on ack and result already held after groups (e) and (f), so T159 has them as unmarked regression functions (C1 rule); the job and the stored lazy expiry on the heartbeat delivery are its red functions. The us6_14 journey (T154) signs the parent in again after its jump to local midnight (the earlier session times out) and passes `json_body` to the simulated agent.

**Gate (g)**: expiry and restart tests green. Evidence: docs/evidence/us6-g-red.txt, docs/evidence/us6-g-gates.txt.

### Group (h): revoke and removal close open commands

- [X] T379 [P] [US6] (RED, marked for T380 and T166) Write the revoke-hook tests (research R-76, clarified 2026-12-13). Red: a parent revoke, a parent removal and a refresh-reuse revocation move the device's open commands to `EXPIRED` with `closed_origin` `DEVICE_REVOKED` / `DEVICE_REMOVED` in the same transaction and they are never delivered; a revoke transaction forced to fail after the step ran (needs the new port) leaves the device `ACTIVE`, its commands open (status and `closed_origin` unchanged) and its socket open and served. Unmarked regression: the `DEVICE_REVOKED` / `DEVICE_REMOVED` audit record format is unchanged; the `4403` close happens only after commit; T086's port tests and every existing US2/US3 revoke and remove test pass **unchanged**. Target: tests/integration/commands/test_revoke_closes_commands.py. Deps: T050. ~2h
- [X] T380 [US6] (GREEN) Add the in-transaction port `DeviceDeactivationStep` (`on_deactivation(uow, device_id, origin)`) to `devices` (a no-op default), call it inside the revoke, remove and refresh-reuse transactions before commit; `DeviceLifecycleListener` and `DeviceConnectionTerminator` unchanged. Remove its T379 markers. Target: src/ogk/modules/devices/application/ports.py, src/ogk/modules/devices/application/manage_devices.py, src/ogk/modules/devices/application/tokens.py, src/ogk/modules/devices/application/context.py. Deps: T379. ~2h
- [X] T166 [US6] (GREEN) Implement the commands adapter for `DeviceDeactivationStep` (the conditional update with `closed_origin`) and bind it in `bootstrap.PORT_BINDINGS`. Remove the remaining T379 markers and T154's marker for the revoke journey. Target: src/ogk/modules/commands/infrastructure/device_deactivation.py, src/ogk/bootstrap.py. Deps: T380, T163. ~1h

**Approved 2026-12-13**: `tests/integration/platform/test_migration_0006.py` (its `world` fixture) and `tests/acceptance/test_q08b_q08c_dataset_release.py` (Q8c) (US4) run today's application on a 0005 database and revoke devices there; their pre-update app now gets a no-op `NoDeactivationStep`, since the step closes commands in 0008's table. The scenarios and assertions are unchanged.

**Gate (h)**: revoke-hook tests green and the existing revoke/remove tests unchanged and green. Evidence: docs/evidence/us6-h-red.txt, docs/evidence/us6-h-gates.txt.

### Group (i): grants in the remaining time

- [X] T381 [P] [US6] (RED, marked for T382) Write the read-model tests (R-74): an `EXECUTED` grant created on the child's current local date adds 900 s to `remaining_today_sec` of that device only; two grants add 1 800 s (no cap); a grant created the previous local day, a `PENDING`, `FAILED`, `EXPIRED` or `SUPERSEDED` grant adds nothing; `null` stays `null` without a quota; the local date follows the child's time zone across midnight and a DST change. Target: tests/integration/devices/test_remaining_with_grants.py. Deps: T050. ~2h
- [X] T382 [US6] (GREEN) Add the `GrantedTimeReader` port to `devices` (used by the read model of `manage_devices.py`), implement its adapter in `commands`, bind it. Remove T381's markers. Target: src/ogk/modules/devices/application/, src/ogk/modules/commands/infrastructure/granted_time_adapter.py, src/ogk/bootstrap.py. Deps: T381, T163. ~2h

**Note (2026-12-13)**: the contract requires both quotas (`PolicyContent`, integers 0 - 1440), so "`null` stays `null` without a quota" cannot be reached through the API; the read model's `quota is None` branch is unchanged (granted time is only added inside the quota branch) and no test function covers it. "Issued, failed or closed grants add nothing" already held before T382 (nothing was added), so it is an unmarked regression function (C1 rule). The local day's bounds come from `manage_devices.local_day` (DST-safe through `zoneinfo`).

**Approved 2026-12-13**: the same two US4 places as in group (h) (`test_migration_0006.py`'s `world` fixture, Q8c) also give the pre-update app a `NoGrantedTime` reader, since the read model sums grants from 0008's table on a 0005 database; approved for any later US6 `devices` port with the same cause. The scenarios and assertions are unchanged.

**Gate (i)**: read-model tests green; the US3 read-model tests pass unchanged. Evidence: docs/evidence/us6-i-red.txt, docs/evidence/us6-i-gates.txt.

### Group (j): retention and purge

- [X] T160 [P] [US6] (RED, marked for T167) Write the retention tests (R-78; the purge test was done in group (b)): `retention_operational` deletes commands whose `completed_at` is older than 90 days in chunks of 1 000, keeps newer ones and every open one, holds a lease, writes one structured log entry (actor `SYSTEM`, origin `job:retention_operational`, run time, counts) and no audit record; a due REVOKED or REMOVED device is purged with its commands through the `DeviceDataEraser`, another device's commands untouched. Target: tests/privacy/test_retention_operational.py, tests/integration/devices/test_purge_commands.py. Deps: T050. ~2h
- [X] T167 [US6] (GREEN) Implement and register `retention_operational` for commands (the US5 `RetainActivity` pattern; the commands `DeviceDataEraser` was done in group (b)). Remove T160's markers and T154's marker for the retention journey. Target: src/ogk/modules/commands/application/retention.py, src/ogk/modules/commands/infrastructure/device_eraser.py, src/ogk/bootstrap.py. Deps: T160, T163. ~2h

**Note (2026-12-13)**: the purge part of T160 was done in group (b) (tests/integration/devices/test_purge_commands.py, `CommandsDeviceEraser`), so group (j) adds tests/privacy/test_retention_operational.py only. The us6_20 journey (T154) signs the parent in again after its 80-day and 11-day jumps (the earlier session times out).

**Gate (j)**: retention and purge tests green. Evidence: docs/evidence/us6-j-red.txt, docs/evidence/us6-j-gates.txt.

### Group (k): simulated agent

- [X] T169 [P] [US6] (RED, marked for T168) Write the simulated-agent command tests: on `command.deliver` it acks, executes and reports; a re-delivered command (WebSocket and heartbeat) re-sends the stored result and is not executed twice; the lock-family `seq` rule (`FAILED SUPERSEDED_ON_DEVICE`); expiry checked with the `server_time` offset (`FAILED EXPIRED_ON_DEVICE`); `command.cancelled` drops a queued command; under an executed LOCK the evaluator allows exempted resources and blocks the rest; after UNLOCK inside a restricted schedule slot it stays restricted; an executed grant extends its quota for the day only; an executed LOCK survives a restart of the simulated agent and loss of connection. Target: tests/sim_agent/test_commands.py. Deps: T165. ~2h
- [X] T168 [US6] (GREEN) Extend the simulated agent with command handling to pass T169 (executed ids and stored results, the `seq` rule, the offset, `lock_command` in its `LockState`, the grant counter). Remove T169's markers and T154's remaining markers (every journey that needs the simulated agent). Target: tests/agent_sim/client.py, tests/agent_sim/state.py. Deps: T169. ~3h

**Note (2026-12-13)**: test code only. The seq rule and the overdue rule are reached with `command.deliver` frames for commands the server does not hold (the server never reorders a device's lock family nor delivers an overdue command); the agent's result for them gets `error NOT_FOUND`, which it accepts. The offset is checked both ways (a slow clock must not run an overdue queued command, a fast one must not expire a fresh command). `AgentSocket` keeps replies that arrive while it waits for another (a nested `command.ack.ok` wait no longer drops the outer `heartbeat.ack`). `command.ack.ok` and `command.result.ok` carry no `in_reply_to` (websocket-protocol §5.3, §5.4), so the agent matches them by type and `command_id`. No US6 red markers remain.

**Gate (k)**: simulated-agent tests green. Evidence: docs/evidence/us6-k-red.txt, docs/evidence/us6-k-gates.txt.

### Group (l): property and latency (lock-in)

- [X] T383 [P] [US6] (lock-in) Write the property test: random interleavings of issue, deliver, ack, result, expiry, supersession and revoke never produce two terminal moves, never `EXECUTED` without a result, never a delivery after a terminal status, and each command executes at most once on the simulated agent (SC-027). Target: tests/property/test_command_lifecycle.py. Deps: T168. ~2h
- [X] T170 [P] [US6] (lock-in) Write the SC-004 latency test (R-79; a perf test, as tests/traceability/performance_gate.yml requires for T170): 20 trials per type with the connected simulated agent (instant execution: server plus transport time), p95 ≤ 5 s per type, values written to docs/evidence/perf/command_latency.json; the real-agent validation stays T255. Target: tests/perf/test_command_latency.py. Deps: T168, T126. ~1h

**Note (2026-12-13)**: both lock-in, passed at once (no red evidence). T383: hypothesis, 40 examples of up to 12 steps on a fresh device per example (issue, the agent's REST heartbeat or a lost response, stray ack and result, the clock with `expire_commands`, revoke); each example signs the parent in again (the shared clock outlives the fixture's session). T170 (dev machine, wall clock): p95 LOCK 0.037 s, UNLOCK 0.033 s, GRANT_EXTRA_TIME 0.032 s (limit 5 s); report docs/evidence/perf/command_latency.json.

**Gate (l)**: lock-in tests green; includes the performance suite once (`-m perf`), with the latency report saved as evidence. Evidence: docs/evidence/us6-l-gates.txt.

### Group (m): documentation, traceability and story done

- [X] T384 [P] [US6] Update PRIVACY.md (the `remote_commands` row: kept 90 days after a terminal status, deleted with a purged device; failure codes only, no agent text; nothing names the parent to the child), README.md (commands and their limits), docs/deployment/vps.md (0008 rehearsal with the second `EnvironmentFile` checking **both audit chains** and the household record count, no nginx change, the US6 smoke, `MemoryCurrent` / `MemoryPeak`). Target: PRIVACY.md, README.md, docs/deployment/vps.md. Deps: T167, T165. ~1.5h
- [X] T385 [US6] Check that no US6 red marker remains (T154's were removed by T164, T165, T166, T167, T168 and T378), refresh the matrix rows FR-056 – FR-062, FR-115 – FR-121, SC-004, SC-027 – SC-029, NFR-009, NFR-012 (and FR-078's command part) with the final test files, mark US6 `done` in tests/traceability/manifest.yml once every milestone-mode gate is green on seeds 1, 2 and 3. Target: tests/acceptance/test_q10_q11_commands.py, specs/001-backend-management-system/tasks.md, tests/traceability/manifest.yml, docs/evidence/us6-m-gates.txt. Deps: T154 – T170, T369 – T384. ~1.5h

**Gate (m)**: US6 `done`; zero red markers for US6. Evidence: docs/evidence/us6-m-gates.txt.

### Group (n): US6 smoke script

- [X] T386 [P] [US6] (RED, marked for T387) Write the offline tests of the smoke script against the in-process app (as for US5): the flow passes; a wrong outcome is a FAIL; the report has no e-mail address, shows the host as `<host>` and prints the p95 per type; host and admin e-mail are required HTTPS arguments. Target: tests/sim_agent/test_vps_smoke_us6.py. Deps: T385. ~1.5h
- [X] T387 [US6] (GREEN) Write `scripts/vps_smoke_us6.py` (US3 pattern with `websockets.sync.client`; password through `getpass`; `@example.test` only; PASS/FAIL without content): three synthetic agents, one per type, round-robin, 20 trials each within 10 per device per minute, p95 per type; supersession offline; revoke with an open command → `EXPIRED`; a late result → `EXPIRED` unchanged; a closing reminder to record `MemoryCurrent` / `MemoryPeak` and the database size. Remove T386's markers. Target: scripts/vps_smoke_us6.py. Deps: T386. ~3h

**Note (2026-12-13)**: the script runs on its own clock and `wait` (real sleeps on the VPS; the offline tests move the virtual clock). The late-result check waits for a real LOCK's 10-minute expiry, so the VPS run takes about 12 minutes. It does not check another household's 404 (one parent; covered by T154's us6_2_7). vps.md's US6 smoke paragraph matches the script.

**Gate (n)**: script and its offline tests green (full gates). Evidence: docs/evidence/us6-n-red.txt, docs/evidence/us6-n-gates.txt.

### Group (o): deployment of the US6 release — **STOP 2 before this group** (the project owner runs every VPS command)

- [X] T388 [US6] Migration 0008 rehearsal **on the VPS** on a copy of the latest backup, as T367 (second `EnvironmentFile`, private folder, the data key never leaves the VPS). Acceptance: **both audit chains** (household and policy) verify with 0 breaks before and after, the household record count unchanged by the rebuild, `COMMAND_ISSUED` accepted; `alembic current` 0008; `remote_commands` present and empty; a second upgrade a no-op; the real database still at 0007; duration, database size and `df -h` before and after. Evidence: section "Migration 0008 rehearsal" in docs/evidence/vps-us6.txt (counts only). Target: docs/evidence/vps-us6.txt. Deps: T161, T384, **STOP 2**. ~1h
- [X] T389 [US6] Update the VPS to the US6 release per docs/deployment/vps.md (backup, install, migrate, switch, restart; no nginx change; rollback = restore the pre-update backup, never `alembic downgrade`): readiness, `ogk audit verify`, `vps_smoke_us6.py`, the earlier smoke scripts, `MemoryCurrent` / `MemoryPeak` below `MemoryHigh`, database size and `df -h`, 0 ERROR lines. Evidence: docs/evidence/vps-us6.txt (no host, no local paths). Deps: T387, T388. ~2h

**Gate (o)**: smoke passed on the VPS; evidence recorded.

---

## Phase 9: User Story 7: Policy change history and audit (Priority: P2)

**Regenerated 2026-12-13** by `/speckit-tasks` from the rewritten and clarified US7 (spec
US7.1 – US7.10, FR-073 – FR-077, FR-122 – FR-125, SC-030 – SC-032), plan.md "User Story 7
Design Update", research R-81 – R-87, data-model.md §3.9 and §5, and Contract Pack v1.6.0.
IDs T171 – T175 are kept with updated content; new tasks are T390 – T407. **No migration**
(R-83); if one appears, STOP. No administrator task (User Story 12), no US8 or US10 task.

- **T176** (`ogk audit verify`) is already delivered: T297 (US2, household chains) and T307 /
  T310 (US3, policy chain); tests/integration/audit/test_audit_verify_cli.py. Marked done by
  reference, no new code.
- **T225, T232** (admin audit retention) go back to User Story 12 (decided 2026-12-13): the
  admin table is one hash chain, so retention needs the admin chain verifier (research R-84).
- **T278** (parent household-audit read route) is **out of v1 scope**: the contract has no such
  parent route (spec US7 group E); kept for a later version, not deleted.

Reused without re-implementation (regression or re-tag only, T390): policy audit writer, chain,
triggers and `ogk audit verify` (US2, US3); the child-view history route and its read model
(T333); the cursor codec and `Limit`; identity boundaries; the `security_events` store, its
triggers and its writers (US1, US2, US6); the revoke/remove transaction (US2, US6); the
retention-job pattern and `JobRunner` (US5, US6, PR #24).

**Rules for every group**: RED before GREEN; every implementation task has a preceding test
task whose functions carry `@pytest.mark.red(story="US7", task="Tnnn")` naming the GREEN task,
and the marker is removed when that task is green. **A red marker goes only on functions that
fail before their GREEN task**; invariants that already hold (for example "the child view
returns only its own child's records") go in **unmarked regression functions in the same file**,
because red markers are strict xfail and an unexpected pass fails the gate. Only US7 is
`in_progress` in tests/traceability/manifest.yml (set by T390); no real sleeps (virtual
clock); synthetic data only (`@example.test`). Every group ends with the **full**
`scripts/check_gates.py`, one commit, and **its own evidence file**
`docs/evidence/us7-<group>-gates.txt` (plus `us7-<group>-red.txt` for the RED run; never
overwritten, no local paths). Seeds 1 – 3 run once at the end of the story (T403).

**Stop point**: **STOP** before the deployment group (h). Also STOP if any task turns out to
need a migration or a contract change beyond v1.6.0.

**Goal**: the parent and the child read the same policy history of the child, source address
included (`SYSTEM` records none); a parent's revoke and removal are security events; security
events are deleted after one year; no job ever deletes a policy audit record; no secret reaches
a security event.

**Independent test**: quickstart Q12 and section 13, with the API only; spec scenarios
US7.1 – US7.10 (T171).

### Group (a): acceptance journeys, regression of reused parts, story in progress

- [X] T390 [US7] (regression, no new code; first task of the story) Set US7 `in_progress` in tests/traceability/manifest.yml (requirements unchanged: FR-073 – FR-077, FR-076a, FR-122 – FR-125, SC-030 – SC-032). Re-tag the reused tests with the US7 requirements they also prove and confirm they pass unchanged: tests/integration/audit/test_audit_verify_cli.py and the trigger tests of policy and household audit (FR-074, US7.6); tests/integration/audit/test_policy_audit.py (atomic record, FR-073, US7.5); the existing security-event writer tests for `LOGIN_FAILED`, `ACCOUNT_LOCKED`, `DEVICE_REFRESH_REUSE`, `LATE_COMMAND_RESULT` (FR-076, FR-124 in part); the child-view isolation tests of T332 (FR-123 in part). Record the mapping in the matrix. Target: tests/traceability/manifest.yml, the re-tagged test files (markers only). Deps: —. ~1h
- [X] T171 [P] [US7] (RED) Write the journey-level acceptance tests for Q12 covering US7.1 – US7.10, each function marked `red(story="US7", task=…)` with the **last** GREEN task it needs: parent history of child policy and overrides incl. a revoked and a removed device, device filter, newest first in pages (US7.1), `SYSTEM` records without actor id and address (US7.2), 404 / 403 / 401 (US7.3; each with a positive control, the owner's request on the same route returning 200, in the same function, H4), parent and child pages identical incl. `source_ip` (US7.4, SC-030), and the parent assertions owed by T098 (Q6: exactly 3 records after a foreign household's 404; M-S: the only entry `POLICY_CREATED` by the parent with `source_ip`; Q7: one `OVERRIDE_CREATED`, one `OVERRIDE_REMOVED`, every entry of the device with `source_ip` and actor `PARENT`) → T174; revoke and removal security events (US7.7) → T395; retention after one year and no policy audit record deleted by any job (US7.9, US7.10) → T175. Unmarked regression functions: the audit record is saved with the change (US7.5) and modification or deletion is refused with `ogk audit verify` clean (US7.6); security events never appear in any child-view response (US7.8). Target: tests/acceptance/test_q12_audit.py. Deps: T390. ~3h

**Gate (a)**: the acceptance tests are collected; marked functions strict-xfail, regression functions pass. Evidence: docs/evidence/us7-a-red.txt, docs/evidence/us7-a-gates.txt.

### Group (b): one history, two readers (FR-122, FR-123, SC-030)

- [X] T172 [P] [US7] (RED, marked for T174) Write the contract tests for `GET /children/{child_id}/policy-history` (Contract Pack v1.6.0 `listPolicyHistory`): 200 bodies valid against `PolicyAuditPage`; every record of the child policy and of every override of the child's devices, newest first; `limit` 1 – 100 and `cursor` pages without gaps or repeats; `device_id` narrows to that device's records, accepted for an ACTIVE, REVOKED or REMOVED device of the child and for a purged device that this child's records name; another child's device, another household's child, a deleted child → 404; an admin session → 403; a child-view token → 401; a bad cursor → 400 (H4: every marked function that expects 404 — or 401, 403, 400 — also makes a positive control on the same route in the same function, the owner's request returning 200, so it fails until the route exists; the error body is not relied on); `source_ip` set on every parent record and null on the 0005 backfill's `SYSTEM` record; no `origin` field in any record; the parent's unfiltered pages and the child view's pages are equal field by field (SC-030). Target: tests/api/audit/test_history_visibility.py. Deps: T390. ~3h
- [X] T391 [P] [US7] (RED, marked for T174; approved test changes) Change the US3 child-view expectations to the v1.6.0 rule: tests/api/policies/test_child_view_policy_minimal.py (docstring line 7 and the assertion at line 140: the request IP on parent records, null only on the `SYSTEM` record) and tests/acceptance/test_q05_q07_policies.py:568 (the same rule). Only these assertions and their docstrings change; mark the changed functions for T174. Target: the two files. Deps: T390. ~0.5h
- [X] T392 [P] [US7] (RED, marked for T393) Write the integration tests for `devices.public.child_has_device(uow, parent_id, child_id, device_id)`: true for a device of that child in each status (ACTIVE, REVOKED, REMOVED); false for another child's device, another household's device and an unknown id. Target: tests/integration/devices/test_child_has_device.py. Deps: T390. ~0.5h
- [X] T393 [US7] (GREEN) Add `child_has_device` to `devices.public` (any status). Remove T392's markers. Target: src/ogk/modules/devices/public.py, src/ogk/modules/devices/infrastructure/directory.py. Deps: T392. ~0.5h
- [X] T400 [P] [US7] (RED, marked for T401; approved test change; moved into group (b) by the analysis, H1) Change the US3 smoke's offline test to the v1.6.0 rule, so gate (b) never sees the old expectation: the check reads "the child's policy history lists the changes, every parent change with a source address and every `SYSTEM` record without one". Target: tests/sim_agent/test_vps_smoke_us3.py. Deps: T390. ~0.5h
- [X] T174 [US7] (GREEN) Replace `ChildPolicyHistory` with `PolicyHistory.page(parent_id, child_id, device_id=None, before_seq, limit)` (R-81): one store query with the optional device filter, `source_ip` decrypted with `POLICY_IP_AAD` (data-model.md, `policy_audit_records.source_ip_enc`; null for `SYSTEM`, R-82); one `to_record(entry, viewer)` mapper used by both routes (the child viewer nulls `actor_user_id` of `ADMIN` actors only; `OVERRIDE_REMOVED` keeps `new_value` null); the parent route module with the child-ownership check (`households.public`) and the device check (`devices.public.child_has_device`, or the device named in this child's records after a purge); register it in `bootstrap.py`; update the child-view route's docstring and drop its `source_ip: None`. Add `source_ip` to `PolicyHistoryEntry` in src/ogk/modules/audit/domain/records.py and rewrite its docstring (line 252, "never the source address (G-4)") to the v1.6.0 rule (U1). Rewrite the G-4 wording (L2): store.py:115 ("The encrypted address is never read here"), policy_history.py:1–14 (module docstring), child_view.py:5 (module docstring) and :60 (the `source_ip: None` comment). Remove T172's and T391's markers and T171's markers for the history journeys. Target: src/ogk/modules/audit/domain/records.py, src/ogk/modules/audit/application/policy_history.py, src/ogk/modules/audit/infrastructure/store.py, src/ogk/modules/audit/presentation/child_view.py, src/ogk/modules/audit/presentation/policy_history.py, src/ogk/modules/audit/public.py, src/ogk/bootstrap.py. Deps: T172, T391, T393. ~4h
- [X] T401 [US7] (GREEN, with T174 in group (b)) Update scripts/vps_smoke_us3.py (lines 20 and 244: the new check), docs/deployment/vps.md:609 (the US3 smoke description) and specs/001-backend-management-system/quickstart.md:212 (US3 VPS section, L1), so neither gate (b) nor the next VPS smoke sees the old expectation. Remove T400's markers. Target: scripts/vps_smoke_us3.py, docs/deployment/vps.md, specs/001-backend-management-system/quickstart.md. Deps: T400, T174. ~0.5h

**Gate (b)**: contract, US3 (incl. the US3 smoke's offline test) and isolation tests green; the authorization matrix lists `listPolicyHistory` (PARENT only). Evidence: docs/evidence/us7-b-red.txt, docs/evidence/us7-b-gates.txt.

### Group (c): security events for a parent's revoke and removal (FR-124)

- [X] T394 [P] [US7] (RED, marked for T395) Write the integration tests: a revoke writes exactly one `DEVICE_REVOKED` and a removal one `DEVICE_REMOVED` security event (data-model.md, `security_events.type`, `security_events.user_id` the parent, `security_events.device_id`, `security_events.source_ip_enc` the request IP, `security_events.reason_code` `PARENT`) in the same transaction as the status change and its household record; a revoke that rolls back writes none. Unmarked regression functions: a refresh-token reuse still writes only its `DEVICE_REFRESH_REUSE` event; revoking or removing writes no policy audit record. Target: tests/integration/devices/test_revoke_security_events.py. Deps: T390. ~1.5h
- [X] T395 [US7] (GREEN) In `change_device`, record the security event through `ctx.audit.record_security_event` for the revoke and the removal (R-83), per data-model.md `security_events.type` (`DEVICE_REVOKED`, `DEVICE_REMOVED`), `security_events.user_id` (the parent), `security_events.device_id`, `security_events.source_ip_enc` (the request IP) and `security_events.reason_code` (`PARENT`); no schema change. Remove T394's markers and T171's marker for US7.7. Target: src/ogk/modules/devices/application/manage_devices.py. Deps: T394. ~1h

**Gate (c)**: integration tests green; existing US2 and US6 revoke and remove tests unchanged. Evidence: docs/evidence/us7-c-red.txt, docs/evidence/us7-c-gates.txt.

### Group (d): security-event retention and the policy-audit guard (FR-125, SC-031)

- [X] T173 [P] [US7] (RED, marked for T175) Write the retention tests (R-84): with rows seeded relative to the real time, `retention_security` deletes security events at 366 days and keeps those at 364 (data-model.md, `security_events.occurred_at`); with the app clock set a day ahead of SQLite's time no chunk aborts on the trigger and nothing inside the trigger's window is deleted; 2 500 old rows are deleted in chunks of 1 000 and a token cancelled after the first chunk stops before the second; one log entry per run with actor `SYSTEM`, origin `job:retention_security`, run time and count, no id, type or address. Unmarked regression function (H3): `admin_audit_records` older than 365 days stay untouched by every registered job (deferred, R-84). Only the functions that need T175 are marked. Target: tests/integration/audit/test_security_retention.py. Deps: T390. ~2h
- [X] T396 [P] [US7] (RED, one function marked for T175) Write the guard test (R-85): build the container, seed aged rows of every kind (activity older than 90 days, terminal commands older than 90 days, a removed device past its 90 days, expired credentials and codes, security events older than a year) together with policy audit records of two households, run every registered job once and assert the policy-audit count unchanged and `ogk audit verify` clean (unmarked regression); assert the registered job names equal `cleanup_auth`, `purge_removed_devices`, `retention_activity`, `expire_commands`, `retention_operational`, `retention_security` (marked for T175); assert that no job module (the module of each registered job) and no `application/` module outside `src/ogk/modules/audit/` names `policy_audit_records` (unmarked; the scope excludes schema pins and migrations by construction, H2). Target: tests/integration/audit/test_no_job_deletes_policy_audit.py. Deps: T390. ~2h
- [X] T175 [US7] (GREEN) Implement `RetainSecurityEvents` (`JOB_NAME = "retention_security"`, every 24 h, chunks of 1 000, token before each chunk, the double cutoff of R-84) and the store method `delete_security_events_before(cutoff, chunk)` on data-model.md `security_events.occurred_at` (both cutoffs); register the job in `bootstrap.py`. Remove T173's markers, T396's marked function and T171's markers for US7.9 and US7.10. Target: src/ogk/modules/audit/application/security_retention.py, src/ogk/modules/audit/infrastructure/store.py, src/ogk/modules/audit/public.py, src/ogk/bootstrap.py. Deps: T173, T396. ~2h
- [X] T176 [US7] `ogk audit verify`: delivered by T297 (US2) and the US3 policy-chain work; tests/integration/audit/test_audit_verify_cli.py. Done by reference, no new code. Target: src/ogk/cli.py (unchanged). Deps: —. ~0h

**Gate (d)**: retention and guard tests green; `ogk maintenance run retention_security` works. Evidence: docs/evidence/us7-d-red.txt, docs/evidence/us7-d-gates.txt.

### Group (e): no secrets in security events (SC-032, lock-in)

- [X] T397 [P] [US7] (lock-in) Write the sentinel test (R-86): drive every security-event writer with sentinel values (a wrong password, an unknown `sentinel-…@example.test` e-mail, a forged refresh token, sentinel session cookie and CSRF token, a reused refresh token, a late command result, a revoke and a removal); read every `security_events` row with `source_ip` decrypted and the captured log records; assert no sentinel appears and the unknown-e-mail failure has `user_id` null and a reason code only. Reuses the pattern of tests/unit/platform/test_log_privacy.py. Passes at once (no red evidence). Target: tests/privacy/test_security_event_sentinels.py. Deps: T395. ~2h

**Gate (e)**: lock-in test green. Evidence: docs/evidence/us7-e-gates.txt.

### Group (f): documentation, approved edits, traceability and story done

- [X] T398 [P] [US7] Apply the approved "IP redacted" edits (plan.md, "Approved changes to existing artifacts"): data-model.md:731 and the §5 "Policy versions and policy audit" row (viewers: parent and child, both with the address); research.md:1150–1152 and the §9 G-4 row (superseded by Contract Pack v1.6.0, spec FR-123); plan.md:120 (interpretation superseded) and plan.md:533 (matrix: "✔ self (with IP)"); README.md (the parent's history route). Target: the listed files. Deps: T174. ~1h
- [X] T399 [P] [US7] Update PRIVACY.md: the two `policy_audit_records` rows (the child view shows the parent's source address; who can see it: the parent and the child; `SYSTEM` records have none); the `security_events` row (`DEVICE_REVOKED` and `DEVICE_REMOVED` written for a parent's revoke and removal; deleted automatically after 1 year by `retention_security`; no read route in v1; never shown to the child); and a new `admin_audit_records` row: purpose "accountability of administrator actions"; who can see it "administrators only; no read route in v1"; retention "365 days; automatic deletion is added with the administration features (User Story 12); no record reaches 365 days before December 2027" — it must not claim that automatic deletion exists. Target: PRIVACY.md. Deps: T175, T395. ~1h
- [X] T402 [P] [US7] Add the two items from the 2026-12-13 maintenance to docs/deployment/vps.md: (1) SSH hardening: `/etc/ssh/sshd_config.d/01-ogk-hardening.conf` with `PermitRootLogin no` (the name sorts before `50-cloud-init.conf`, so its value wins); check with `sudo sshd -T | grep -i permitrootlogin` and from a second session before closing the first; (2) release retention: keep only the current and the previous release in /opt/ogk/releases, delete older ones by explicit name (never a glob), after checking which release `current` points to. Commands only; the project owner runs them. Target: docs/deployment/vps.md. Deps: —. ~0.5h
- [X] T403 [US7] Check that no US7 red marker remains (T171's were removed by T174, T395 and T175), refresh the matrix rows FR-073 – FR-077, FR-076a, FR-122 – FR-125, SC-030 – SC-032 (and FR-078's deferred admin part) with the final test files; run seeds 1, 2 and 3 (the milestone-mode gates) and mark US7 `done` in tests/traceability/manifest.yml once all are green. Target: tests/traceability/manifest.yml, specs/001-backend-management-system/tasks.md, docs/evidence/us7-f-gates.txt. Deps: T171 – T175, T390 – T402. ~1.5h

**Gate (f)**: US7 `done`; zero red markers for US7. Evidence: docs/evidence/us7-f-gates.txt.

### Group (g): US7 smoke script

- [X] T404 [P] [US7] (RED, marked for T405) Write the offline tests of the smoke script against the in-process app (as for US6): the flow passes; a wrong outcome is a FAIL; the report has no e-mail address, shows the host as `<host>` and prints counts only; host and admin e-mail are required HTTPS arguments. Target: tests/sim_agent/test_vps_smoke_us7.py. Deps: T403. ~1.5h
- [X] T405 [US7] (GREEN) Write `scripts/vps_smoke_us7.py` (US6 pattern; password through `getpass`; `@example.test` only; PASS/FAIL without content): a synthetic parent, child, device and override; the parent's and the child's histories are equal with the request address on parent changes; the device filter; another child's device → 404; a revoke; a closing reminder to count `DEVICE_REVOKED` security events on the VPS with a read-only query (numbers only) and to record `MemoryCurrent` / `MemoryPeak` and the database size. Remove T404's markers. Target: scripts/vps_smoke_us7.py. Deps: T404. ~2h

**Gate (g)**: script and its offline tests green (full gates). Evidence: docs/evidence/us7-g-red.txt, docs/evidence/us7-g-gates.txt.

### Group (h): deployment of the US7 release — **STOP before this group** (the project owner runs every VPS command)

- [X] T406 [US7] Update the VPS to the US7 release per docs/deployment/vps.md (backup, install, switch, restart; **no migration**: `alembic current` stays 0008; no nginx change; rollback = restore the pre-update backup, never `alembic downgrade`): readiness, `ogk audit verify` (both chains, 0 breaks), `retention_security` logs its first run, the US2 – US6 smokes (US3 with T401's check), `MemoryCurrent` / `MemoryPeak` below `MemoryHigh`, database size and `df -h`, 0 ERROR lines. Evidence: docs/evidence/vps-us7.txt (no host, no local paths). Deps: T405, **STOP**. ~1.5h
- [X] T407 [US7] Run `scripts/vps_smoke_us7.py` on the VPS and the read-only `DEVICE_REVOKED` count; append to docs/evidence/vps-us7.txt. Then tell the Tray UI and Dashboard teams about Contract Pack v1.6.0 (decided 2026-12-13: after deploy). Deps: T406. ~1h

**Gate (h)**: smokes passed on the VPS; evidence recorded.

### Out of v1 scope (kept, not started)

- [ ] T278 [US7] **Out of v1 scope (2026-12-13).** The parent's read route for household audit records (FR-073a): the contract has no parent route for it (spec US7 group E). Kept for a later version. Target: —. Deps: a contract change. ~3h
- T225, T232: moved back to Phase 14 (User Story 12), see there.

---

## Phase 10: User Story 8: Activity data retention and deletion (Priority: P2)

**Regenerated 2026-12-15** by `/speckit-tasks` from the rewritten and clarified US8 (spec
US8.1 – US8.15, FR-078 – FR-083, FR-079a, FR-126 – FR-132, SC-033 – SC-036; FR-127 as revised by
the plan), plan.md "User Story 8 Design Update", research R-88 – R-97 (R-26 and R-32 revised),
data-model.md §3.1, §3.6, §3.10 and §5, and Contract Pack v1.7.0. IDs T147, T177 – T196, T266,
T267 and T290 are kept with updated content (the old scenario numbers US8.1 – US8.9 are
replaced); new tasks are T408 – T427. No administrator task (User Story 12), no US10 task (child
requests are deleted "if present": no table exists yet).

Decisions of 2026-12-15 (plan approval): rollback to the US7 release only while the journal is
empty; child placeholders `AGE_6_11` / `UTC`; daily usage deleted after 91 UTC days (PRIVACY.md
says 90 days and explains the one-day margin); the R-85 guard's job list gains the four new jobs
(approved test change); vps.md: an off-box copy of a backup always includes the newest journal
copy, and a restore always uses the newest journal available, never an older one.

Reused without re-implementation (regression or re-tag only, T408): `DELETION_PENDING` and its
403 (US2, US3); `children.deleted_at` (US1); the `CHILD_DELETED` identifiers-only guard and the
`"[changed]"` rule (US1, US2); `DISCARDED` `DELETED_RANGE` (US5, declared); the heartbeat field
`deletion_instructions` (US3, always empty until now); the WebSocket registry, outbox, *written*
callback and redelivery after `hello` and each heartbeat (US3, US6); `Idempotency-Key` (US1);
audit with the client IP and the 503 (US1); the retention pattern with a token per chunk and the
bounded shutdown wait (US5 – US7); `JobRunner` and `job_leases`; the device ports
`DeviceDeactivationStep`, `DeviceReferenceChecker`, `DeviceDataEraser` and the device purge
(US5, US6); the 0008 audit-rebuild pattern; the simulated agent's local tombstones.

**Rules for every group**: RED before GREEN; every implementation task has a preceding test
task whose functions carry `@pytest.mark.red(story="US8", task="Tnnn")` naming the GREEN task,
and the marker is removed when that task is green. **A red marker goes only on functions that
fail before their GREEN task**; invariants that already hold (for example "a deleted child's
device gets 403 `DEVICE_DELETION_PENDING` on an event upload", "a re-uploaded event is
`DUPLICATE`") go in **unmarked regression functions in the same file**, because red markers are
strict xfail and an unexpected pass fails the gate. **Every marked function that expects 404
(or 401, 403, 409, 422) also makes a positive control on the same route in the same function**
(the owner's request succeeding), so it fails until the route exists (US7 lesson, H4). Only US8
is `in_progress` in tests/traceability/manifest.yml (set by T408); no real sleeps (virtual
clock); synthetic data only (`@example.test`). Every group ends with the **full**
`scripts/check_gates.py` (foreground), one commit, and **its own evidence file**
`docs/evidence/us8-<group>-gates.txt` (plus `us8-<group>-red.txt` for the RED run; never
overwritten, no local paths). Seeds 1 – 3 run once at the end of the story (T427), one seed per
command.

**Stop points** (wait for the project owner):
- **STOP 1** before migration 0009 is run for the first time anywhere (tests included): after
  T147 has written it and before its first execution. Report the migration summary, the
  household-audit rebuild steps and the downgrade refusal.
- **STOP (trigger)**: if deleting a child's policy is refused by `policy_versions_no_delete`
  (migrations/versions/0005_policies.py:133), stop and report before any change to the trigger
  (T267).
- **STOP 2** before the VPS rehearsal and deployment group (q).
- Also STOP if any task needs a contract change beyond v1.7.0.

**Goal**: usage and privacy records follow their retention; a parent deletes a child's activity
data or the child, server data goes at once, every device is told and confirms (or is closed
`UNCONFIRMABLE` or revoked), deleted data never returns through late sync or a backup restore,
and PRIVACY.md is complete and checked.

**Independent test**: quickstart Q13, Q19 and section 14, with the API and the simulated agent
only; spec scenarios US8.1 – US8.15 (T177).

### Group (a): acceptance journeys, regression of reused parts, story in progress

- [X] T408 [US8] (regression, no new code; first task of the story) Set US8 `in_progress` in tests/traceability/manifest.yml (requirements unchanged: FR-078 – FR-083, FR-079a, FR-126 – FR-132, SC-033 – SC-036). Re-tag the reused tests with the US8 requirements they also prove and confirm they pass unchanged: tests/integration/devices/test_authenticate_device.py (`DEVICE_DELETION_PENDING`, FR-079a in part); tests/privacy/test_retention_activity.py (event part of FR-078); tests/integration/devices/test_purge_safety.py and tests/api/devices/test_device_list_and_purge.py (purge waits on references, FR-131 in part); the `CHILD_DELETED` identifiers-only guard tests in tests/unit/audit (FR-131 in part). Record the mapping in the matrix. Replace the old scenario numbers (US8.1 – US8.9) wherever a test, docstring or document still uses them (search `US8\.`; the Contract Pack already cites US8.10). Target: tests/traceability/manifest.yml, the re-tagged test files (markers only). Deps: —. ~1h
- [X] T177 [P] [US8] (RED) Write the journey-level acceptance tests for Q13 and Q19 covering US8.1 – US8.15, each function marked `red(story="US8", task=…)` with the **last** GREEN task it needs: retention of usage and privacy records (US8.1) → T419; 404 / 403 / 503 and idempotent replay (US8.3, US8.4) → T189; the request's server deletion (US8.2) → T412 (it needs the job); REST delivery, confirmation and `UNCONFIRMABLE` (US8.5, US8.6) → T193; an online (WebSocket) and an offline simulated agent both confirm (US8.5) → T195 (it needs the simulator); late events and usage (US8.7, US8.8) → T191; restore and too-old database (US8.9) → T194; child deletion, deletion-only mode, revocation on confirmation and after 30 days, purge, earlier instructions still confirmable, audit kept without child data (US8.10 – US8.13) → T418; following a child deletion by request id (US8.14) → T267; PRIVACY.md (US8.15) → T196. Every marked 404/403 function has its positive control (rules above). Unmarked regression functions: a deleted-child device's event upload is 403 `DEVICE_DELETION_PENDING` (seeded status); an event older than 90 days is `DISCARDED RETENTION_EXPIRED`. Target: tests/acceptance/test_q13_q19_privacy.py. Deps: T408. ~4h

**Gate (a)**: the acceptance tests are collected; marked functions strict-xfail, regression functions pass. Evidence: docs/evidence/us8-a-red.txt, docs/evidence/us8-a-gates.txt.

### Group (b): migration 0009 — **STOP 1 before the first run of 0009**

- [X] T409 [P] [US8] (RED, marked for T147) Write the migration tests (R-88), as for 0008 (tests/integration/platform/test_migration_0008.py): from 0008 an upgrade creates the tables of data-model.md §3.10 and §3.6 with every column, CHECK, FK, UQ and index stated there — `data_deletion_requests.id`, `data_deletion_requests.parent_id`, `data_deletion_requests.child_id` (no FK), `data_deletion_requests.range_start`, `data_deletion_requests.range_end`, `data_deletion_requests.requested_by_user_id`, `data_deletion_requests.idempotency_key`, `data_deletion_requests.request_hash`, `data_deletion_requests.scope`, `data_deletion_requests.server_status`, `data_deletion_requests.server_completed_at`, `data_deletion_requests.journal_seq`, `data_deletion_requests.created_at`; `device_deletion_instructions.id`, `device_deletion_instructions.deletion_request_id`, `device_deletion_instructions.device_id`, `device_deletion_instructions.status`, `device_deletion_instructions.delivered_at`, `device_deletion_instructions.confirmed_at`, `device_deletion_instructions.closed_at`; `deletion_tombstones.id`, `deletion_tombstones.deletion_request_id` (SET NULL), `deletion_tombstones.child_id` (no FK), `deletion_tombstones.range_start`, `deletion_tombstones.range_end`, `deletion_tombstones.end_local_date`, `deletion_tombstones.end_day_cleared_at`, `deletion_tombstones.created_at`; `deletion_journal_state.id`, `deletion_journal_state.applied_seq` (one row, 0). The CHECKs refuse: an unknown scope or status, a `CHILD` request with a range, `range_start >= range_end`, `COMPLETED` without `server_completed_at`, `CONFIRMED` without `confirmed_at`, a closed status without `closed_at`, a second journal-state row. `household_audit_records` accepts `ACTIVITY_DELETION_REQUESTED` (data-model.md, `household_audit_records.action`) and keeps every row, its order, `prev_hash` and `record_hash`, both triggers and every other CHECK; `ogk audit verify` clean before and after; no table references `household_audit_records`; 0009 sets no PRAGMA; `foreign_key_check` and `integrity_check` clean after upgrade and downgrade; a second upgrade is a no-op; downgrade on an empty copy restores the exact 0008 schema; downgrade refuses while a request, instruction or tombstone row or an `ACTIVITY_DELETION_REQUESTED` record exists. Pin the earlier migration tests' head upgrades if any use `head` (approved, as 0008 did for 0007). Target: tests/integration/platform/test_migration_0009.py. Deps: T408. ~3h
- [X] T410 [P] [US8] (RED, marked for T147) Write the purge-safety test for the new table referencing `devices` (the US5 rule: a new reference needs a bound checker in the same change): a device past its 90 days with an open or closed instruction is not purged while the instruction exists (privacy `DeviceReferenceChecker`, data-model.md `device_deletion_instructions.device_id`); after the test deletes the request row directly (its instructions cascade) the device is purged (retention of requests is T180 / T419, analysis H2). Extend tests/integration/devices/test_purge_safety.py's table inventory with `device_deletion_instructions`. Target: tests/integration/devices/test_purge_safety.py, tests/integration/privacy/test_instruction_blocks_purge.py. Deps: T408. ~1h
- [X] T147 [US8] (GREEN) Write migration `0009_privacy` (R-88) per data-model.md §3.10 and §3.6 with the fields cited in T409, and the ORM models (src/ogk/modules/privacy/infrastructure/models.py); rebuild `household_audit_records` with the 0008 pattern so `HOUSEHOLD_AUDIT_ACTIONS` gains `ACTIVITY_DELETION_REQUESTED` (src/ogk/modules/audit/infrastructure/models.py); insert `deletion_journal_state` (1, 0); the guarded downgrade. Bind the privacy `DeviceReferenceChecker` in `bootstrap.PORT_BINDINGS` through `privacy.public`; extend the schema-at-head pins (tests/integration/platform/test_schema_at_head.py). **STOP 1** after writing the file and before its first run (tests included): report the migration summary, the rebuild steps and the downgrade refusal; continue only after approval. Remove T409's and T410's markers. Target: migrations/versions/0009_privacy.py, src/ogk/modules/privacy/infrastructure/models.py, src/ogk/modules/privacy/infrastructure/reference_checker.py, src/ogk/modules/privacy/public.py, src/ogk/modules/audit/infrastructure/models.py, src/ogk/bootstrap.py. Deps: T409, T410, **STOP 1**. ~4h

**Gate (b)**: migration tests green; head is 0009; the gate's up/down/up and `alembic check` pass. Evidence: docs/evidence/us8-b-red.txt, docs/evidence/us8-b-gates.txt.

### Group (c): privacy domain

- [X] T179 [P] [US8] (RED, marked for T186) Write the domain tests: scope `ACTIVITY` / `CHILD`; request status `IN_PROGRESS → COMPLETED` only; instruction transitions `PENDING → DELIVERED → CONFIRMED`, `PENDING|DELIVERED → UNCONFIRMABLE`, confirmations of a confirmed instruction are no-ops, nothing leaves `CONFIRMED` or `UNCONFIRMABLE`, `closed_at` set exactly on closing (data-model.md `device_deletion_instructions.status`, `device_deletion_instructions.closed_at`); range rules (start before end, end not in the future beyond the clock skew, contract limits; an "all data" request ends now); the usage-date rule (R-90, FR-127): for a tombstone and a child time zone, every child-local date the range covers is discarded, except `end_local_date` while it is still today in that time zone; `end_local_date` computed once from `range_end` and the child's time zone (DST and UTC+14 / UTC−12 cases). Target: tests/unit/privacy/test_privacy_domain.py. Deps: T408. ~2h
- [X] T186 [US8] (GREEN) Implement the privacy domain: `DeletionScope`, `DeletionRequest`, `DeviceDeletionInstruction` with its transitions, `DeletionRange` validation, `Tombstone` and the usage-date rule. Remove T179's markers. Target: src/ogk/modules/privacy/domain/. Deps: T179. ~3h

**Gate (c)**: domain tests green. Evidence: docs/evidence/us8-c-red.txt, docs/evidence/us8-c-gates.txt.

### Group (d): the deletion journal

- [X] T182 [P] [US8] (RED, marked for T187) Write the journal tests (R-93): `<OGK_DATA_DIR>/journal/deletions.jsonl`, directory `0700` and file `0600` where the platform supports modes (skip the mode assertions on Windows); one canonical-JSON line per deletion with exactly `seq`, `scope`, `deletion_request_id`, `parent_id`, `child_id`, `range_start`, `range_end`, `end_local_date`, `created_at` (no name, e-mail, address or content); `seq` strictly increasing across restarts; `append` returns only after `fsync` of the file (and of the directory on creation); a torn last line (crash) is ignored and reported; pruning to 30 days rewrites the file atomically (temporary file, fsync, rename) with the first line `{pruned_through}`; reading reports entries, `pruned_through` and the highest `seq`. Target: tests/integration/privacy/test_deletion_journal.py. Deps: T408. ~2h
- [X] T187 [US8] (GREEN) Implement `DeletionJournal` (append with fsync, read, prune) in the privacy module (not platform: only privacy writes it). Remove T182's markers. Target: src/ogk/modules/privacy/infrastructure/journal.py. Deps: T182, T186. ~2h

**Gate (d)**: journal tests green. Evidence: docs/evidence/us8-d-red.txt, docs/evidence/us8-d-gates.txt.

### Group (e): activity-deletion requests (parent)

- [X] T178 [P] [US8] (RED, marked for T189) Write the contract tests for `requestActivityDeletion`, `listActivityDeletions` and `getActivityDeletion` (Contract Pack v1.7.0): `202` with a body valid against `DeletionRequest` (`server_status` `IN_PROGRESS`, one entry per device: ACTIVE → `PENDING`, REVOKED or REMOVED → `UNCONFIRMABLE`); the same `Idempotency-Key` and body → `200` with `Idempotent-Replayed: true` and nothing new; the same key with another body → 422 `IDEMPOTENCY_KEY_REUSED`; bad ranges → 422; another household's child and an unknown request id → 404 (each with the owner's positive control; a **deleted** child's 404 is tested in T266, because the `deleted_at` filter comes with T267, analysis H1); an admin session → 403; no client address → 503 `CLIENT_ADDRESS_UNAVAILABLE` with no row, no journal line and no audit record; list pages newest first with `limit` and `cursor`. In the same transaction: the request (data-model.md `data_deletion_requests.scope` `ACTIVITY`, `data_deletion_requests.created_at`), its tombstone (`deletion_tombstones.end_local_date`) and the instructions; one `ACTIVITY_DELETION_REQUESTED` household record (actor the parent, the client IP, target the child, `new_value` `{deletion_request_id, range_start, range_end}` only); after commit one journal line and `journal_seq` / `deletion_journal_state.applied_seq` raised before the response. Target: tests/api/privacy/test_activity_deletions.py. Deps: T408. ~3h
- [X] T188 [US8] (GREEN) Implement `RequestActivityDeletion` (R-89: IP first, ownership, range, idempotency, one transaction, then journal append and `journal_seq`, then post instructions and kick `privacy_deletions` through after-commit hooks), `ListDeletions` and `ReadDeletion` (the request readable by its owner even after the child is deleted, US8.14), and the repositories. Record the audit through `audit.public`. Target: src/ogk/modules/privacy/application/, src/ogk/modules/privacy/infrastructure/repositories.py. Deps: T178, T186, T187, T147. ~5h
- [X] T189 [US8] (GREEN) Add the three parent routes (session, CSRF, `PARENT` only) with response models, register them and the authorization-matrix rows in `bootstrap.py`. Remove T178's markers and T177's markers for US8.2 – US8.4. Target: src/ogk/modules/privacy/presentation/parent.py, src/ogk/bootstrap.py. Deps: T188. ~2h

**Gate (e)**: contract tests green; the authorization matrix lists the three operations (PARENT only). Evidence: docs/evidence/us8-e-red.txt, docs/evidence/us8-e-gates.txt.

### Group (f): server-side deletion job

- [X] T411 [P] [US8] (RED, marked for T412) Write the job tests (R-89): `privacy_deletions` deletes the child's events in the range (their sync records kept with `activity_event_id` NULL, so a re-upload is `DUPLICATE`) and usage rows of the covered past local dates, 1 000 rows per transaction with the token checked before each chunk; then sets `server_status` `COMPLETED` and `server_completed_at`; a request created while the job runs is picked up by the kick or the next run; one log entry per run (actor `SYSTEM`, origin `job:privacy_deletions`, counts only); a restart mid-way finishes the work (idempotent). Unmarked regression function: rows of other children and other households are untouched. Target: tests/integration/privacy/test_privacy_deletions_job.py. Deps: T188. ~2h
- [X] T412 [US8] (GREEN) Implement `ExecuteServerDeletions` with eraser ports defined by `privacy` and implemented by `activity` (events) and `devices` (usage) or called through the lower module's `public.py` (R-33 layers: `.importlinter` unchanged); register the job (60 s, lease) in `bootstrap.py`. Remove T411's markers. Target: src/ogk/modules/privacy/application/server_deletion.py, src/ogk/modules/activity/infrastructure/privacy_eraser.py, src/ogk/modules/devices/public.py, src/ogk/bootstrap.py. Deps: T411. ~3h

**Gate (f)**: job tests green; `ogk maintenance run privacy_deletions` works. Evidence: docs/evidence/us8-f-red.txt, docs/evidence/us8-f-gates.txt.

### Group (g): late data and the deletion-day rule

- [X] T181 [P] [US8] (RED) Write the no-restoration tests (R-90, FR-082, FR-127): an event with `ts` inside a tombstone → `DISCARDED` `DELETED_RANGE`, nothing stored (marked for T413); the check runs after the duplicate and retention checks (a re-upload stays `DUPLICATE`, an old one `RETENTION_EXPIRED`; unmarked regression); heartbeat usage and backfill for a covered past date discarded (marked for T191); the deletion day accepted while it is still today in the child's time zone and raised as before (unmarked regression before T191, it already holds); when that day ends `privacy_deletions` deletes its rows and sets `deletion_tombstones.end_day_cleared_at`, and every later report for that date is discarded, backfill included (marked for T191); a time zone ahead of UTC and one behind. Target: tests/privacy/test_no_restoration.py. Deps: T412. ~3h
- [X] T413 [US8] (GREEN) In event ingestion, read the child's tombstones once per batch from `privacy.public` and answer `DISCARDED` `DELETED_RANGE` after the duplicate and retention checks. Remove T181's markers for events. Target: src/ogk/modules/activity/application/ingest.py, src/ogk/modules/privacy/public.py. Deps: T181. ~1.5h
- [X] T191 [US8] (GREEN) Define the consumer-owned usage port in `devices` (`UsageTombstones`), implement it in privacy and bind it in `bootstrap`; call it from `RecordHeartbeatState` so covered dates are discarded except the deletion day while today; add the day-end step to `ExecuteServerDeletions` (tombstones with `end_day_cleared_at` NULL whose `end_local_date` has ended: delete that date's usage, set the column). Remove the remaining T181 markers and T177's markers for US8.7, US8.8. Target: src/ogk/modules/devices/application/ports.py, src/ogk/modules/devices/application/record_heartbeat.py, src/ogk/modules/privacy/infrastructure/usage_tombstones.py, src/ogk/modules/privacy/application/server_deletion.py, src/ogk/bootstrap.py. Deps: T181, T413. ~3h

**Gate (g)**: late-data tests green. Evidence: docs/evidence/us8-g-red.txt, docs/evidence/us8-g-gates.txt.

### Group (h): instruction delivery and confirmation

- [X] T184 [P] [US8] (RED, marked for T193) Write the WebSocket tests (R-91; websocket-protocol §5.5, §6.6): a connected device receives `deletion.instruction` (payload exactly the contract's) right after the request commits; the written callback moves `PENDING → DELIVERED`; an offline device receives it after `hello` and after each heartbeat until settled; `deletion.confirm` → `CONFIRMED` (server time in `confirmed_at`) and `deletion.confirm.ok`; a repeat is a no-op with `ok`; another device's instruction → `NOT_FOUND` (with a positive control on the own instruction in the same function); a confirmed instruction is not sent again. Approved change: `deletion.confirm` leaves `NOT_YET` in src/ogk/modules/device_gateway/presentation/ws.py. Target: tests/ws/test_deletion_instructions.py. Deps: T189. ~2.5h
- [X] T414 [P] [US8] (RED, marked for T193 and T192) Write the REST tests: the heartbeat's `deletion_instructions` lists open instructions until confirmed (the existing empty-list assertions in tests/api/device/test_heartbeat.py:101 and tests/sim_agent/test_policy_integrity.py:177 stay valid when no instruction exists: unchanged); `deviceConfirmDeletion` → 200 and `CONFIRMED`, repeat 200, another device's instruction 404 with a positive control; revoking or removing a device closes its open instructions `UNCONFIRMABLE` in the same transaction (marked for T192); the request reads per-device statuses. Target: tests/api/privacy/test_device_confirmations.py. Deps: T189. ~2h
- [X] T192 [US8] (GREEN) Implement the in-transaction `DeviceDeactivationStep` in privacy (open instructions → `UNCONFIRMABLE`, `closed_at`) and bind it in `bootstrap`. Remove T414's markers for it. Target: src/ogk/modules/privacy/infrastructure/device_deactivation.py, src/ogk/bootstrap.py. Deps: T414. ~1h
- [X] T193 [US8] (GREEN) Implement `ConfirmInstruction` and `OpenInstructions` in privacy and the gateway delivery: post after commit with the written callback, top up after `hello` and each heartbeat, list in the REST heartbeat, handle `deletion.confirm`; add the device route `POST /device/deletion-instructions/{instruction_id}/confirmations`. Remove T184's and the remaining T414 markers and T177's markers for US8.5, US8.6. Target: src/ogk/modules/privacy/application/confirm.py, src/ogk/modules/privacy/presentation/device.py, src/ogk/modules/device_gateway/application/deletions.py, src/ogk/modules/device_gateway/presentation/ws.py, src/ogk/modules/device_gateway/presentation/rest_fallback.py, src/ogk/bootstrap.py. Deps: T184, T192. ~4h

**Gate (h)**: WebSocket and REST tests green; existing US3 and US6 gateway tests unchanged. Evidence: docs/evidence/us8-h-red.txt, docs/evidence/us8-h-gates.txt.

### Group (i): child deletion

- [X] T266 [P] [US8] (RED, marked for T267 unless stated) Write the child-deletion tests (R-92; FR-079a, FR-130, FR-131): `DELETE /children/{child_id}` → `202` `DeletionRequest` (scope `CHILD`); then every route about the child → 404, a repeat included (each 404 function with the owner's positive control on another child); another household 404; admin 403; no client address 503 with nothing changed; one transaction: `children.deleted_at`, the erased profile (data-model.md `children.display_name_enc` = enc(""), `children.age_band` `AGE_6_11`, `children.time_zone` `UTC`), request and tombstone (`deletion_tombstones.end_day_cleared_at` set), ACTIVE devices → `DELETION_PENDING` with a `PENDING` `CHILD` instruction, REVOKED/REMOVED → `UNCONFIRMABLE`, the devices' open commands deleted, one `CHILD_DELETED` record with identifiers only; the gateway delivers no command to a `DELETION_PENDING` device; such a device may open the WebSocket and its REST and WebSocket heartbeats are served (usage ignored), its instruction is delivered and confirmable, it never receives `policy.updated` or `command.deliver`, and any other WebSocket message is refused with the protocol's existing error (R-92), while policy, events, command results and child-view tokens stay 403 `DEVICE_DELETION_PENDING` (unmarked regression for the 403s); a `CHILD` confirmation revokes the device in the same transaction (household `DEVICE_REVOKED` actor `DEVICE` with the request address, no origin, as corrected in R-91; no address → refused, nothing changed; security event `DEVICE_REVOKED` reason `CHILD_DELETED`, other open instructions `UNCONFIRMABLE`, close `4403` after commit); an earlier `ACTIVITY` instruction stays confirmable; `privacy_deletions` deletes all events, all usage (today's included), the remaining commands, the child policy and every device override; policy audit, household records and security events kept, both chains verify with 0 breaks; a scan of every table and the WAL finds none of the child's original display name, a unique time zone and age band (SC-035); the request stays readable by id (US8.14). Every `OwnerScope` children query filters `deleted_at IS NULL`: after the deletion `requestActivityDeletion` and `listActivityDeletions` for that child are 404 (with a positive control on another child; moved from T178, analysis H1). Unmarked regression functions seed `devices.status = 'DELETION_PENDING'` directly (as tests/api/commands/test_issue_and_status.py:130) for the 403s that already hold (L4). Target: tests/acceptance/test_us8_child_deletion.py, tests/integration/privacy/test_child_deletion.py. Deps: T193. ~4h
- [X] T290 [P] [US8] (RED, marked for T267) The child's unused pairing codes are revoked (`enrollment_codes.revoked_at`) in the child-deletion transaction (FR-016a). Target: tests/integration/privacy/test_child_deletion_codes.py. Deps: T193. ~0.5h
- [X] T267 [US8] (GREEN) Implement `DeleteChild` and the route (privacy), `erase_child` and the `deleted_at` filter (households), the `DELETION_PENDING` transition, pairing-code revocation and the heartbeat allowance, which is **new** (analysis M1: today `require_device` and the socket authentication refuse such a device): `allow_deletion_pending` on the REST heartbeat and the WebSocket connection; such a device is served only `hello`, `heartbeat`, `deletion.instruction`, `deletion.confirm` and token refresh, never `policy.updated` or `command.deliver`, and any other message is refused with the protocol's existing error (R-92, analysis M2) (devices, device_gateway), the command and policy eraser ports (commands, policies), the revoke-on-`CHILD`-confirmation path, and the child part of `ExecuteServerDeletions`. **STOP (trigger)**: if the policy deletion is refused by `policy_versions_no_delete`, stop and report before touching the trigger or any migration. Remove T266's and T290's markers and T177's marker for US8.14. Target: src/ogk/modules/privacy/, src/ogk/modules/households/, src/ogk/modules/devices/, src/ogk/modules/commands/infrastructure/privacy_eraser.py, src/ogk/modules/policies/public.py, src/ogk/modules/device_gateway/, src/ogk/bootstrap.py. Deps: T266, T290. ~7h

**Gate (i)**: child-deletion tests green; US2, US3, US6 device and command tests unchanged. Evidence: docs/evidence/us8-i-red.txt, docs/evidence/us8-i-gates.txt.

### Group (j): 30-day revocation and the final purge

- [X] T415 [P] [US8] (RED, marked for T418) Write the job tests (R-92): `revoke_deleted_child_devices` revokes a `DELETION_PENDING` device whose `CHILD` request is older than 30 days (not at 29), household `DEVICE_REVOKED` actor `SYSTEM` origin `job:revoke_deleted_child_devices`, security event reason `CHILD_DELETED`, its open instructions `UNCONFIRMABLE`, close `4403` after commit, one log entry with counts; the agent then gets 403 `DEVICE_REVOKED`; `purge_deleted_children` deletes a deleted child's row only once no device row of the child remains (after `purge_removed_devices`), keeping tombstone and request. Target: tests/integration/privacy/test_child_jobs.py. Deps: T267. ~2h
- [X] T418 [US8] (GREEN) Implement both jobs (hourly, lease) and register them. Remove T415's markers and T177's markers for US8.10 – US8.13. Target: src/ogk/modules/privacy/application/child_jobs.py, src/ogk/modules/households/public.py, src/ogk/bootstrap.py. Deps: T415. ~2.5h Done 2026-12-16: one module per job (child_revocation.py, child_purge.py: the static SYSTEM scan needs a `JOB_NAME` per module); the purge also waits for the `CHILD` request to be `COMPLETED`; tests/conftest.py lets a scheduled job run (`JobRunner.run_once`) write `SYSTEM` records under the T305 guard (decided 2026-12-16; the start-up replay joins with T194), with guard tests in tests/architecture/test_system_actor_not_request_triggered.py.

**Gate (j)**: job tests green. Evidence: docs/evidence/us8-j-red.txt, docs/evidence/us8-j-gates.txt.

### Group (k): journal replay at start, coverage refusal, crash gap

- [X] T183 [P] [US8] (RED, marked for T194) Write the restore tests (R-93; FR-129, SC-033): copy the database file (backup), make an activity deletion and a child deletion, stop, copy the backup back, start: the lifespan completes the replay before serving any request (missing requests, tombstones and instructions re-created, the child erased again, server deletions completed, `applied_seq` raised); and, with the readiness flag unset, a test client gets 503 from `/health/ready` (the flag is a guard; analysis H3); **audit (analysis M3)**: after the restore, exactly one household record per re-applied deletion (`ACTIVITY_DELETION_REQUESTED` or `CHILD_DELETED`, actor `SYSTEM`, origin `startup:replay`, identifiers and range only, no address) and both chains verify; a normal restart (nothing missing) adds **0** records; deleted events and usage absent; a simulated agent's replay of old events and usage → `DUPLICATE` / `DISCARDED`; a second start replays nothing (idempotent); **too-old restore**: prune the journal past the backup's `applied_seq` → the start is refused with a clear message (`StartupRefused`, no data served); **crash gap**: a committed request without `journal_seq` is journaled at start; `ogk privacy journal-status` prints counts only (entries, `pruned_through`, applied sequence, to replay). Approved change: the readiness summary text in src/ogk/platform/health.py mentions the replay (Contract Pack v1.7.0 wording). Target: tests/privacy/test_backup_restore_replay.py, tests/integration/privacy/test_journal_status_cli.py. Deps: T418. ~3h
- [X] T194 [US8] (GREEN) Implement `ReplayJournal` (coverage check, reconciliation of unjournaled requests, replay with one `SYSTEM` household record per deletion actually re-applied and none otherwise (R-93, M3), flag) run in the lifespan after the schema check and before jobs start; readiness checks the flag; the CLI `ogk privacy journal-status` (read-only). Remove T183's markers and T177's marker for US8.9. Target: src/ogk/modules/privacy/application/replay.py, src/ogk/main.py, src/ogk/platform/health.py, src/ogk/cli.py. Deps: T183. ~4h Done 2026-12-16: the lifespan replays only on a database at the migration head (an older one has no journal state and is never ready); `Container.startup_complete` is the readiness flag; the T305 guard lets `ReplayJournal.execute` write `SYSTEM` records and the static scan accepts a module-level `STARTUP_STEP` (the replay only), both decided 2026-12-16.

**Gate (k)**: replay tests green, normal and too-old restore. Evidence: docs/evidence/us8-k-red.txt, docs/evidence/us8-k-gates.txt.

### Group (l): retention of usage and privacy records

- [X] T180 [P] [US8] (RED, marked for T190 and T419) Write the retention tests (R-95; FR-078): `retention_activity` deletes daily usage with `local_date < today_utc − 91 days` and keeps the day after (data-model.md `device_daily_usage.local_date`), chunks and token as for events (marked for T190; approved change: `test_no_audit_record_is_written_and_daily_usage_is_untouched` in tests/privacy/test_retention_activity.py keeps "no audit record" and uses usage younger than the cutoff; it passes at once and stays **unmarked**, L3); `retention_privacy` (24 h) deletes tombstones with `range_end` older than 90 days, never with their request; requests (instructions cascade) 90 days after `COMPLETED` with every instruction closed, not while one is open; prunes journal lines older than 30 days (marked for T419); one log entry per job with counts. Approved change: tests/integration/audit/test_no_job_deletes_policy_audit.py's pinned job list gains `privacy_deletions`, `revoke_deleted_child_devices`, `purge_deleted_children`, `retention_privacy` (marked for T419; the policy-audit count still unchanged). Target: tests/privacy/test_retention_privacy.py, tests/privacy/test_retention_activity.py, tests/integration/audit/test_no_job_deletes_policy_audit.py. Deps: T194. ~2.5h
- [X] T190 [US8] (GREEN) Add the usage deletion to `retention_activity` through `devices.public` (T190, FR-078). Remove its markers. Target: src/ogk/modules/activity/application/retention.py, src/ogk/modules/devices/public.py, src/ogk/modules/devices/infrastructure/usage.py. Deps: T180. ~1.5h
- [X] T419 [US8] (GREEN) Implement the `retention_privacy` job (24 h, lease, R-84 pattern) and register it. Remove the remaining T180 markers and T177's marker for US8.1. Target: src/ogk/modules/privacy/application/retention.py, src/ogk/bootstrap.py. Deps: T180. ~2h Done 2026-12-16: `purge_deleted_children` now treats a `CHILD` request already gone with this job as completed (R-92, R-95); the US8.1 journey advances 92 days (the R-95 margin) and reads the request in the database (the parent session has expired).

**Gate (l)**: retention and guard tests green. Evidence: docs/evidence/us8-l-red.txt, docs/evidence/us8-l-gates.txt.

### Group (m): PRIVACY.md completeness

- [X] T185 [P] [US8] (RED, marked for T196) Write the completeness test (R-96, FR-083, FR-132, SC-036): every `(table, column)` of the SQLAlchemy metadata at head appears in PRIVACY.md with purpose, retention and viewers, and every PRIVACY.md row names a real table and column; no exemptions (technical tables listed as "no personal data"); the notice contains the FR-132 statements: the deletion-day usage rule, the 90-day usage retention with its one-day margin, rule reasons kept in the policy history for the account's life (with the advice to keep them free of personal data), what the deletion journal holds and for how long, the erased child row with placeholders. Mark only the functions that fail when written; a direction that already passes (for example "every PRIVACY.md row names a real column") goes in an unmarked regression function (L2). Target: tests/privacy/test_privacy_md_covers_schema.py. Deps: T419. ~1.5h
- [X] T196 [US8] (GREEN) Complete PRIVACY.md: rows for the four new tables and the journal; daily usage "90 days" with the margin explained (deleted once the day ended more than 90 days ago in every time zone, about one extra day); the deletion-day usage rule; the rule-reason risk; the journal contents (ids, ranges, timestamps; 30 days; outside backups); the erased child row (`AGE_6_11`, `UTC` placeholders, purged after the devices); any column the test finds missing. Remove T185's markers and T177's marker for US8.15. Target: PRIVACY.md. Deps: T185. ~2h

**Gate (m)**: completeness test green. Evidence: docs/evidence/us8-m-red.txt, docs/evidence/us8-m-gates.txt.

### Group (n): simulated agent

- [X] T416 [P] [US8] (RED, marked for T195) Write the simulated-agent tests: an `ACTIVITY` instruction deletes cached events and usage in the range, keeps a local tombstone, keeps today's counter, confirms over WebSocket or REST; a `CHILD` instruction stops enforcement and recording, deletes the policy cache, then confirms; an unknown scope (`"FUTURE"`) is treated as `CHILD` and not rejected; an agent offline past 30 days reconnects, gets `DEVICE_REVOKED` or `4403` and wipes its state. Target: tests/sim_agent/test_deletion_instructions.py. Deps: T418. ~2h
- [X] T195 [US8] (GREEN) Extend the simulated agent (agent-sync §8). Remove T416's markers. Target: tests/agent_sim/client.py, tests/agent_sim/state.py. Deps: T416. ~2h

**Gate (n)**: simulator tests green. Evidence: docs/evidence/us8-n-red.txt, docs/evidence/us8-n-gates.txt.

### Group (o): documentation, traceability and story done

- [X] T417 [P] [US8] Update docs/deployment/vps.md (R-94, decisions of 2026-12-15): **prominently, in both "Updating to a new release" and the rollback procedure**: rollback to the US7 release only while the journal is empty (check `wc -l` of the journal; otherwise roll forward); the backup section: the journal `/var/lib/ogk/journal/deletions.jsonl` is not in the backups, never deleted or replaced, mode `600` owner `ogk`; **any off-box copy of a backup must include the newest journal copy**; **a restore always uses the newest journal available, never an older one**; restore = stop, copy the backup over the database (no `-wal`/`-shm`), migrate if older, start (the replay is automatic; readiness 503 meanwhile, nginx 502); `ogk privacy journal-status` and the new lease rows in the post-update checks; the US8 deploy order keeps the rollback window **before** any smoke that creates a deletion. Commands only; the project owner runs them. Target: docs/deployment/vps.md. Deps: T194. ~1.5h
- [X] T420 [P] [US8] Refresh the documents that still describe the old design: README.md (the backup and restore runbook: no `ogk backup` command; the journal), specs/001-backend-management-system/quickstart.md §8 and §14 only if the implementation differs, and the US8 rows of SECURITY.md if any. Target: README.md, SECURITY.md, specs/001-backend-management-system/quickstart.md. Deps: T194. ~1h
- [X] T427 [US8] Run seeds 1, 2 and 3 of the milestone-mode gates, one per command, and record them in docs/evidence/us8-o-gates.txt. Deps: T420. ~1h
- [X] T421 [US8] Check that no US8 red marker remains, refresh the matrix rows FR-078 – FR-083, FR-079a, FR-126 – FR-132, SC-033 – SC-036 (and SC-008, SC-009) with the final test files, then mark US8 `done` in tests/traceability/manifest.yml once the full gates and seeds 1, 2 and 3 are green (one seed per command, foreground; T427). Target: tests/traceability/manifest.yml, specs/001-backend-management-system/tasks.md, docs/evidence/us8-o-gates.txt. Deps: T147 – T196, T266, T267, T290, T408 – T420, T427. ~1.5h

**Gate (o)**: US8 `done`; zero red markers for US8. Evidence: docs/evidence/us8-o-gates.txt.

### Group (p): US8 smoke script (test first)

- [X] T422 [P] [US8] (RED, marked for T423) Write the offline tests of the smoke script against the in-process app (US6 pattern): the flow passes; a wrong outcome is a FAIL; the report has no e-mail address, shows the host as `<host>` and prints counts only; host and admin e-mail are required HTTPS arguments. Target: tests/sim_agent/test_vps_smoke_us8.py. Deps: T421. ~1.5h
- [X] T423 [US8] (GREEN) Write `scripts/vps_smoke_us8.py` (password through `getpass`; `@example.test` only; PASS/FAIL without content): a synthetic parent, child, two simulated agents (one WebSocket, one REST); events and usage; an activity deletion → both `CONFIRMED` (the offline one after reconnecting), server `COMPLETED`; an `Idempotency-Key` replay → 200; late replay → `DUPLICATE` / `DISCARDED`; a child deletion → 404, `DEVICE_DELETION_PENDING`, confirmation → device revoked; closing reminders: journal line count (+2) and mode, `systemctl restart ogk` then readiness with nothing to replay, the read-only next-day check of the day-end clearing, `MemoryCurrent` / `MemoryPeak` and the database size. Remove T422's markers. Target: scripts/vps_smoke_us8.py. Deps: T422. ~2.5h

**Gate (p)**: script and its offline tests green (full gates). Evidence: docs/evidence/us8-p-red.txt, docs/evidence/us8-p-gates.txt.

### Group (q): rehearsal and deployment — **STOP 2 before this group** (the project owner runs every VPS command)

- [X] T424 [US8] Rehearse 0009 on the VPS on a copy of the latest backup (a private temporary folder, second `EnvironmentFile`, as for 0008): both chains verify and the household record count is unchanged, triggers 2, the privacy tables `[]` → `[0, 0, 0]`, `deletion_journal_state` 0, `integrity_check` ok, `foreign_key_check` 0, the second upgrade a no-op, the duration. Stop on any other result. Evidence: docs/evidence/vps-us8-rehearsal.txt. Deps: T423, **STOP 2**. ~1h
- [X] T425 [US8] Update the VPS to the US8 release (backup, install, migrate, switch, restart): readiness, `ogk audit verify`, `ogk privacy journal-status` (0 entries, nothing to replay), the four new lease rows, the US2 – US7 smokes (none creates a deletion). **The rollback window ends here**: decide rollback to US7 now, before any deletion exists; afterwards roll forward only. Evidence: docs/evidence/vps-us8.txt (no host, no local paths). Deps: T424. ~1.5h
- [X] T426 [US8] Run `scripts/vps_smoke_us8.py`, then the journal checks (line count +2, mode `600 ogk`), `systemctl restart ogk` and readiness with nothing to replay, `MemoryCurrent` / `MemoryPeak` (US7 peak ~168 MiB), database size, 0 ERROR lines; security events counted **by reason** (the US8 smoke adds `DEVICE_REVOKED` with reason `CHILD_DELETED`, so a later US7 count is compared per reason, L5); append to docs/evidence/vps-us8.txt. The next day, a read-only count confirms the day-end clearing. Then tell the Tray UI and Dashboard teams about Contract Pack v1.7.0. Deps: T425. ~1h

**Gate (q)**: smokes passed on the VPS; evidence recorded.

---

## Phase 11: User Story 9: Device connectivity and status (Priority: P3)

**Goal**: online and stale status, last-known values, and per-device remaining time for both the
parent and the child.

**Independent test**: quickstart Q14; spec scenarios US9.1 – US9.3.

**Status (2026-12-17)**: delivered by reference (spec, User Story 9 "Status"); no further work in
v1. The child view's own remaining time (`/child-view/screen-time`) is a known gap, out of v1 scope.

- [X] T197 [P] [US9] Acceptance for US9.1 – US9.3: done by reference. US9.1 and US9.2: tests/api/devices/test_device_status.py:31 (online after a heartbeat, with its time, state, applied revision and usage) and :44 (offline and stale at 180 s, last-known values kept); US9.3 for the parent: tests/api/devices/test_device_connectivity.py:106. US9.3 for the child is out of v1 scope (no `/child-view/screen-time` route). No `test_q14_status.py`. Deps: —. ~0h
- [X] T198 [P] [US9] Status and remaining-time contract tests: done by reference. Connectivity fields and stale after 180 s: tests/api/devices/test_device_status.py:31, :44; remaining time per device: tests/api/devices/test_device_connectivity.py:71, :93 (a new local day without a report), :106; executed grants: tests/integration/devices/test_remaining_with_grants.py:76, :86. **Out of v1 scope**: `/child-view/screen-time`. Deps: —. ~0h
- [X] T199 [US9] Online and stale derivation: done by reference, no new code. Online is a heartbeat in the last 180 s (src/ogk/modules/devices/application/manage_devices.py:40, :76), exposed in `Device.connectivity` (src/ogk/modules/devices/presentation/routers.py:193). No `PresenceProvider` port: the heartbeat suffices for FR-045 – FR-047. Proven by tests/api/devices/test_device_status.py:31, :44. Deps: —. ~0h
- [X] T200 [US9] Remaining-time calculation: done by reference (US3 T318 and US6 T382: quota plus executed grants today minus usage, floored at 0; src/ogk/modules/devices/application/manage_devices.py:73; tests/api/devices/test_device_connectivity.py:71, tests/integration/devices/test_remaining_with_grants.py:76). **Out of v1 scope**: `/child-view/screen-time` (FR-028 for the child; known gap). Deps: —. ~0h

---

## Phase 12: User Story 10: Child requests and parental decisions (Priority: P3)

Regenerated 2026-12-17 from the rewritten spec (US10.1 – US10.13, FR-063 – FR-067, FR-133 –
FR-137, SC-037 – SC-039), Contract Pack v1.8.0 and the plan's "User Story 10 Design Update"
(research R-98 – R-104, data-model §3.8). The earlier draft T201 – T211 is replaced; its ids are
kept where the meaning is the same. Scope: parent and child view only; no administrator task
(User Story 12), no US11 task.

Decisions of 2026-12-17 (plan approval): a child's submission is not audited (R-99); approve and
reject are audited with the client IP (R-100); rollback to the US8 release `eccc8834e789` is
allowed at any time by restoring the pre-update backup (R-104). Approved test and code changes:
docs/deployment/vps.md; PRIVACY.md; the R-85 job list and the SYSTEM-guard allowance gain
`expire_child_requests`; the `retention_operational` log gains the numeric key
`deleted_child_requests`; plus the
standing approvals (older migration tests pinned to their revision, `EXAMPLE_BODIES` for new
routes with a body, test-only setup changes with unchanged assertions, numeric log-count keys).
Every such change is listed at the next stop.

Analysis decisions of 2026-12-17 (all applied): H1 – H4, M1 – M6, L1 – L5. One expiry rule
everywhere: a request is live while `created_at > now − 30 d` (approve, reject, the cap count, the
derived status); the job expires `created_at <= now − 30 d`. `child_requests` has no `version`
column (L4).

Reused without re-implementation (regression or re-tag only, T428): the child-view token and
principal, `self_child`, 401 on other routes and after revocation (US2, US3); `Idempotency-Key`
(US1, R-31); the US6 grant path, `COMMAND_ISSUED` and delivery after commit, the `origin` CHECK
that already allows `CHILD_REQUEST` (0008); `RegistrableDomain.of_host` and the offline suffix
list (US4); the rule-reason character rules (US3); audit with the client IP and its 503 (US1);
`JobRunner`, `CancelToken`, bounded shutdown, the R-85 job list (US5 – US8);
`retention_operational` (US6); the US8 server deletion and its eraser ports; the device purge and
`DeviceReferenceChecker` (US5, US6); the 0009 audit-rebuild pattern; the PRIVACY.md completeness
test (US8); cursor pagination; the simulated agent's `child_view_token()`; the empty
`child_requests` module.

**Rules for every group**: RED before GREEN; every implementation task has a preceding test
task whose functions carry `@pytest.mark.red(story="US10", task="Tnnn")` naming the GREEN task,
and the marker is removed when that task is green. **A red marker goes only on functions that
fail before their GREEN task**; invariants that already hold (for example "a child-view token is
401 on `POST /children/{id}/policy`", "a revoked device's child-view token is 401") go in
**unmarked regression functions in the same file**, because red markers are strict xfail and an
unexpected pass fails the gate. **Every marked function that expects 404 (or 401, 403, 409, 422)
also makes a positive control on the same route in the same function** (the owner's request
succeeding), so it fails until the route exists. Only US10 is `in_progress` in
tests/traceability/manifest.yml (set by T428); no real sleeps (virtual clock); synthetic data
only (`@example.test`). Every group ends with the **full** `scripts/check_gates.py` (foreground),
one commit, and **its own evidence file** `docs/evidence/us10-<group>-gates.txt` (plus
`us10-<group>-red.txt` for the RED run; never overwritten, no local paths, no host). Seeds 1 – 3
run once at the end of the story (T446), one seed per command, foreground.

**Stop points** (wait for the project owner):
- **STOP 1** before migration 0010 is run for the first time anywhere (tests included): after
  T431 has written it and before its first execution. Report the migration summary, the
  `ADD COLUMN` statement, the household-audit rebuild steps and the downgrade refusal.
- **STOP 2** before the VPS rehearsal and deployment group (l).
- Also STOP if any task needs a contract change beyond v1.8.0.

**Goal**: a child asks for more time or reports a blocked website from the child view; the
parent sees pending requests and history per child and approves or rejects with an optional
note; an approved extra-time request creates exactly one 15-minute grant to the originating
device; requests expire after 30 days, are deleted 90 days after they end or at once with the
child, and PRIVACY.md lists every stored column.

**Independent test**: quickstart Q15 and section 15, with the API and the simulated agent only;
spec scenarios US10.1 – US10.13 (T201).

### Group (a): acceptance journeys, regression of reused parts, story in progress

- [X] T428 [US10] (regression, no new code; first task of the story) Set US10 `in_progress` in tests/traceability/manifest.yml (requirements unchanged). Re-tag the reused tests with the US10 requirements they also prove and confirm they pass unchanged: tests/security/test_child_view_tokens.py (FR-008, FR-011: 401 on other routes and after revocation); the US6 grant tests (tests/api/commands/test_issue_and_status.py, tests/integration/commands/test_restart_and_expiry.py, tests/unit/commands/test_command_domain.py: a grant ends at the child's local midnight, FR-065 in part); tests/unit/classification/test_registrable_domain.py (FR-133 in part). Record the mapping in the matrix. Search `US10\.` in tests and docs for old scenario numbers. Target: tests/traceability/manifest.yml, the re-tagged test files (markers only). Deps: —. ~1h
- [X] T201 [P] [US10] (RED) Write the journey-level acceptance tests for Q15 covering US10.1 – US10.13, each function marked with the **last** GREEN task it needs: submit both types, replay and the cap (US10.1 – US10.3) → T207; parent list and get, child list (US10.9, US10.10) → T208; approve with one grant delivered to the originating device, reject with a note the child sees, double resolve 409 (US10.4 – US10.7) → T437; inactive device 409 with the request still `PENDING` (US10.8) → T437; boundaries (US10.11) → T208; expiry after 30 days and approval 409 `REQUEST_EXPIRED` (US10.12) → T211; retention after 90 days and deletion with the child, kept by an activity deletion (US10.13) → T440. Every marked 404/409 function has its positive control. Unmarked regression functions: a child-view token on a parent route is 401; a revoked device's child-view token is 401. Target: tests/acceptance/test_q15_requests.py. Deps: T428. ~3h

**Gate (a)**: the acceptance tests are collected; marked functions strict-xfail, regression functions pass. Evidence: docs/evidence/us10-a-red.txt, docs/evidence/us10-a-gates.txt.

### Group (b): migration 0010, purge reference checker, PRIVACY.md rows — **STOP 1 before the first run of 0010**

- [X] T429 [P] [US10] (RED, marked for T431) Write the migration tests (R-98), as for 0009 (tests/integration/platform/test_migration_0009.py): from 0009 an upgrade creates `child_requests` with every column, CHECK, FK, UQ and index of data-model.md §3.8 — `child_requests.id`, `child_requests.parent_id`, `child_requests.child_id` (composite FK, CASCADE), `child_requests.device_id` (CASCADE), `child_requests.type`, `child_requests.domain`, `child_requests.status`, `child_requests.created_at`, `child_requests.decided_by_user_id` (SET NULL), `child_requests.decided_at`, `child_requests.decision_note`, `child_requests.idempotency_key`, `child_requests.request_hash` (no `version` column, L4) — and the CHECKs refuse: an unknown type or status, a domain on `ADDITIONAL_TIME` or none on `BLOCKED_SITE`, `PENDING` with `decided_at` or a decided status without it, `decided_by_user_id` on `EXPIRED`, an empty or 201-character note, a note on `PENDING`; the partial UQ refuses a second `(device_id, idempotency_key)`. `remote_commands.child_request_id` (data-model.md §3.7) exists, all NULL after upgrade; `uq_remote_commands_child_request_id` refuses a second command for one request; `ck_remote_commands_child_request` refuses a link on a non-`GRANT_EXTRA_TIME` or non-`CHILD_REQUEST` command; deleting the request sets the link NULL; `remote_commands` is **not** rebuilt (its other indexes, FKs and row count unchanged). `household_audit_records` accepts `CHILD_REQUEST_APPROVED` and `CHILD_REQUEST_REJECTED` (data-model.md `household_audit_records.action`) and keeps every row, its order, `prev_hash` and `record_hash`, both triggers and every other CHECK; `ogk audit verify` clean before and after; 0010 sets no PRAGMA; `foreign_key_check` and `integrity_check` clean after upgrade and downgrade; a second upgrade is a no-op; downgrade on an empty copy restores the exact 0009 schema; downgrade refuses while a request row, a non-null link or a record with either new action exists. Pin earlier migration tests' head upgrades if any use `head` (standing approval). Target: tests/integration/platform/test_migration_0010.py. Deps: T428. ~3h
- [X] T430 [P] [US10] (RED, marked for T431) Write the purge-safety test for the new table referencing `devices` (the US5 rule): a device past its 90 days with a request is not purged while the request exists (child_requests `DeviceReferenceChecker`, data-model.md `child_requests.device_id`); after the test deletes the request row directly the device is purged. The existing inventory test (tests/integration/devices/test_purge_safety.py, built from the schema) covers `child_requests` once T431 binds the checker; nothing is added to it. Target: tests/integration/child_requests/test_request_blocks_purge.py. Deps: T428. ~1h
- [X] T431 [US10] (GREEN) Write migration `0010_child_requests` (R-98) per data-model.md §3.8 and §3.7: `child_requests` with `child_requests.id`, `child_requests.parent_id`, `child_requests.child_id`, `child_requests.device_id`, `child_requests.type`, `child_requests.domain`, `child_requests.status`, `child_requests.created_at`, `child_requests.decided_by_user_id`, `child_requests.decided_at`, `child_requests.decision_note`, `child_requests.idempotency_key`, `child_requests.request_hash`, each with the CHECK, FK, UQ and index stated there (no `version`); `remote_commands.child_request_id` by raw `ALTER TABLE remote_commands ADD COLUMN child_request_id … REFERENCES child_requests(id) ON DELETE SET NULL CONSTRAINT ck_remote_commands_child_request CHECK (…)` and the partial unique index (no rebuild; Constitution V justification in the docstring); the household-audit rebuild with the 0009 pattern so `HOUSEHOLD_AUDIT_ACTIONS` gains the two actions (src/ogk/modules/audit/infrastructure/models.py); the guarded downgrade (`DROP INDEX`, `DROP COLUMN`, drop table, 0009 household table). ORM models (src/ogk/modules/child_requests/infrastructure/models.py; `child_request_id` on the commands model) so `alembic check` reports no drift. Bind the child_requests `DeviceReferenceChecker` (`tables = ('child_requests',)`) in `bootstrap.PORT_BINDINGS` through `child_requests.public`; extend the schema-at-head pins (tests/integration/platform/test_schema_at_head.py). **STOP 1** after writing the file and before its first run (tests included). Remove T429's and T430's markers. Target: migrations/versions/0010_child_requests.py, src/ogk/modules/child_requests/infrastructure/models.py, src/ogk/modules/child_requests/infrastructure/reference_checker.py, src/ogk/modules/child_requests/public.py, src/ogk/modules/commands/infrastructure/models.py, src/ogk/modules/audit/infrastructure/models.py, src/ogk/bootstrap.py. Deps: T429, T430, **STOP 1**. ~4h
- [X] T441 [US10] Add the PRIVACY.md rows of research R-103 (every `child_requests` column including `decision_note`, `remote_commands.child_request_id`, the two audit actions without note or domain) in the same commit as T431, so tests/privacy/test_privacy_md_covers_schema.py stays green at the new head. Target: PRIVACY.md. Deps: T431. ~0.5h

**Gate (b)**: migration and purge-safety tests green; head is 0010; the PRIVACY.md test green; the gate's up/down/up and `alembic check` pass. Evidence: docs/evidence/us10-b-red.txt, docs/evidence/us10-b-gates.txt.

### Group (c): child-request domain

- [X] T206 [P] [US10] (RED, marked for T432) Write the domain tests: the type and domain pairing (data-model.md `child_requests.type`, `child_requests.domain`); the statuses and the decision transition from `PENDING` only (`child_requests.status`, `child_requests.decided_at`); the one expiry rule (live while `created_at > now − 30 d`; `30 d − 1 s` pending, `30 d` and `30 d + 1 s` expired, `decided_at = created_at + 30 d`); the note rules (`child_requests.decision_note`: 1 – 200 characters after NFC, BMP only, by `policies.public.reason_issue`); the cap constant 3. Target: tests/unit/child_requests/test_request.py. Deps: T428. ~1h
- [X] T432 [US10] (GREEN) Implement the domain (`ChildRequest`, `RequestType`, `RequestStatus`, `effective_status(now)`, `decide(...)`, `PENDING_CAP = 3`, `EXPIRY = 30 d`) and export `reason_issue` from `policies.public`. Remove T206's markers. Target: src/ogk/modules/child_requests/domain/request.py, src/ogk/modules/policies/public.py. Deps: T206. ~1.5h

**Gate (c)**: Evidence: docs/evidence/us10-c-red.txt, docs/evidence/us10-c-gates.txt.

### Group (d): submitting from the child view

- [X] T202 [P] [US10] (RED, marked for T207) Write the submit contract tests for `POST /child-view/requests` (R-99): 201 with the contract's `ChildRequest`; the device and child taken from the token; `BLOCKED_SITE` `m.example.com`-style hosts stored as the registrable domain; 422 `domain` `INVALID_HOSTNAME` for a URL, an IP literal and a bare public suffix; 422 for `domain` on `ADDITIONAL_TIME`, none on `BLOCKED_SITE`, or any extra field; the fourth live pending request of a type on one device 409 `TOO_MANY_PENDING_REQUESTS` (another type or another device still 201; an overdue pending request does not count); the cap counts live requests only (at `30 d − 1 s` a pending one counts, at `30 d` and `30 d + 1 s` it does not); `Idempotency-Key` replay → 200 with the same request and the header `Idempotent-Replayed: true`, even at the cap; two concurrent submissions with the same key and body → one 201 and one 200 replay, one row (H4); other body → 422 `IDEMPOTENCY_KEY_REUSED`; no household audit record is written. A parent session or device token on the route → 401, marked for T207 with the child view's 201 as its positive control (H3). Target: tests/api/child_requests/test_submit.py. Deps: T432. ~2h
- [X] T207 [US10] (GREEN) Implement `classification.public.registrable_domain(host)` (wrapper around `RegistrableDomain.of_host` with the bundled suffix list), the repository (src/ogk/modules/child_requests/infrastructure/repository.py: insert, live pending count per `(device_id, type)` on the partial index, lookup by key), `SubmitRequest` (one `BEGIN IMMEDIATE` transaction, R-99; on a unique-key conflict of `(device_id, idempotency_key)` it re-reads and answers as a replay, 200 with `Idempotent-Replayed: true`, as US6 does in src/ogk/modules/commands/application/issue.py) and the route with `require_child_view` and `platform/web/idempotency.py`; register the router in `bootstrap`. Add `EXAMPLE_BODIES` for the route (standing approval). Remove T202's markers. Target: src/ogk/modules/classification/public.py, src/ogk/modules/child_requests/application/submit.py, src/ogk/modules/child_requests/infrastructure/repository.py, src/ogk/modules/child_requests/presentation/routers.py, src/ogk/bootstrap.py, tests/security/test_authz_matrix.py. Deps: T202, T431. ~3h

**Gate (d)**: Evidence: docs/evidence/us10-d-red.txt, docs/evidence/us10-d-gates.txt.

### Group (e): reading requests (parent and child) and child-view boundaries

- [X] T434 [P] [US10] (RED, marked for T208) Write the read contract tests (R-102): `GET /children/{child_id}/requests` newest first, `status` filter on the derived status (an overdue pending request is listed as `EXPIRED`), `limit` 1 – 100 (422 outside), opaque `cursor` across pages with no duplicates; `GET /child-requests/{id}`; `GET /child-view/requests` lists the token's child's requests from every device and no other child's; `grant_command` null until a decision. 404 for another household's child or request and for a deleted child (each with the owner's positive control); 403 for an administrator session. Target: tests/api/child_requests/test_reads.py. Deps: T207. ~2h
- [X] T205 [P] [US10] Write the child-view boundary tests (US10.11, FR-008, FR-011): marked for T208 where they need the new routes (the child view sees only its own child's requests; a request id route is not reachable with a child-view token, 401); unmarked regression where they already hold (the child view cannot modify a policy, any parent write is 401, a revoked or removed device's child-view token is 401). Target: tests/security/test_child_view_boundaries.py. Deps: T207. ~1h
- [X] T208 [US10] (GREEN) Implement `ListRequests` and `GetRequest` (derived status, keyset pagination with `platform/web/pagination.py`, `grant_command {command_id, status}` from `commands.public` with the effective command status) and the three read routes. Remove T434's and T205's markers. Target: src/ogk/modules/child_requests/application/reads.py, src/ogk/modules/child_requests/presentation/routers.py, src/ogk/modules/child_requests/presentation/responses.py. Deps: T434, T205. ~2.5h

**Gate (e)**: Evidence: docs/evidence/us10-e-red.txt, docs/evidence/us10-e-gates.txt.

### Group (f): approve and reject with the in-transaction grant

- [X] T435 [P] [US10] (RED, marked for T436) Write the commands-side tests for `commands.public.ChildRequestGrants.issue_in(uow, …)` (R-100): inside the caller's unit of work it creates one `GRANT_EXTRA_TIME` (15 min, expiry at the child's next local midnight) with origin `CHILD_REQUEST` and `child_request_id` (data-model.md `remote_commands.child_request_id`), the `COMMAND_ISSUED` record, and delivers only after commit (no delivery on rollback); a revoked, removed or `DELETION_PENDING` device raises `Conflict` and writes nothing; it is not counted by the US6 per-device limiter; the command response returns the stored `child_request_id` for such a grant (parent-issued commands stay null; no existing assertion changes). Target: tests/integration/commands/test_issue_in.py. Deps: T431. ~1.5h
- [X] T203 [P] [US10] (RED, marked for T437) Write the decision contract tests for `POST /child-requests/{id}/approve` and `/reject` (R-100): 200 with the `ChildRequest`; approval of `ADDITIONAL_TIME` returns `grant_command` and the agent receives exactly one grant; approval of `BLOCKED_SITE` changes no policy (policy revision unchanged); a note is stored and shown to the child, an omitted note is null, an empty, 201-character or non-BMP note → 422; second decision → 409 `REQUEST_ALREADY_RESOLVED`; at `30 d − 1 s` approval succeeds, at `30 d` and `30 d + 1 s` → 409 `REQUEST_EXPIRED` (H2); an `ADDITIONAL_TIME` request from a revoked or removed device → 409 `TARGET_DEVICE_INACTIVE` with the request still `PENDING`, no command and no audit record, and it can then be rejected; a `BLOCKED_SITE` approval from a revoked device → 200 with no command (M2); no client address → 503 and nothing changes; another household's request → 404 and a deleted child's request → 404 (each with the owner's positive control; M1); admin → 403; CSRF required. Audit: one `CHILD_REQUEST_APPROVED` / `CHILD_REQUEST_REJECTED` with the parent, the client IP, target the child and `new_value {request_id, type, command_id}` (no note, no domain), plus `COMMAND_ISSUED` for a grant. Target: tests/api/child_requests/test_decisions.py. Deps: T208. ~2.5h
- [X] T204 [P] [US10] (RED, marked for T437) Write the race tests (FR-065, SC-011, P-2): 5 concurrent approvals → one `APPROVED`, exactly one grant, four 409; approve vs reject → one winner; approve vs the expiry job at `30 d` → one outcome; a failure injected after each write of the approval transaction leaves neither an approved request without its grant nor a grant without approval; the failure comes from a test-only failing double bound through the container (a failing audit recorder or `CommandNotifier`), or a monkeypatched repository write, with assertions unchanged (M5). Target: tests/concurrency/test_approve_race.py. Deps: T208. ~1.5h
- [X] T436 [US10] (GREEN) Factor the US6 write in src/ogk/modules/commands/application/issue.py into an in-transaction step and expose `ChildRequestGrants.issue_in` through `commands.public` (origin `CHILD_REQUEST`, `child_request_id`, no limiter); the response returns the stored `child_request_id` (src/ogk/modules/commands/presentation/routers.py). US6 behaviour unchanged (its tests pass unchanged). Remove T435's markers. Target: src/ogk/modules/commands/application/issue.py, src/ogk/modules/commands/public.py, src/ogk/modules/commands/presentation/routers.py. Deps: T435. ~2h
- [X] T437 [US10] (GREEN) Implement `ApproveRequest` and `RejectRequest` (R-100): client IP first, ownership and live child, note; one transaction with the conditional transition `WHERE status='PENDING' AND created_at > now − 30 d` (H2), re-read for 409 resolved / expired, `issue_in` for `ADDITIONAL_TIME` (`Conflict` → 409 `TARGET_DEVICE_INACTIVE`, whole rollback), the household record through `audit.public`; the two routes with CSRF; `EXAMPLE_BODIES` (standing approval). Remove T203's and T204's markers. Target: src/ogk/modules/child_requests/application/decide.py, src/ogk/modules/child_requests/presentation/routers.py, tests/security/test_authz_matrix.py. Deps: T203, T204, T436. ~3h

**Gate (f)**: Evidence: docs/evidence/us10-f-red.txt, docs/evidence/us10-f-gates.txt.

### Group (g): expiry job

- [X] T210 [P] [US10] (RED, marked for T211) Write the expiry tests (FR-064a, P-2, R-101): `expire_child_requests` sets `EXPIRED` with `decided_at = created_at + 30 d` for requests pending longer than 30 days and leaves younger ones; it is idempotent; it works in chunks of 1 000 and stops between chunks on the cancel token; one log entry with actor `SYSTEM`, origin `job:expire_child_requests` and the count; no audit record; reads before and after the job show the same status; the boundary at `30 d − 1 s` (kept), `30 d` and `30 d + 1 s` (expired). Only these marked tests (H1). Target: tests/integration/child_requests/test_request_expiry.py. Deps: T437. ~1.5h
- [X] T211 [US10] (GREEN) Implement `ExpireRequests` and register the hourly job `expire_child_requests` with `JobRunner` in `bootstrap` (bounded shutdown as the other jobs). In the same commit add `expire_child_requests` to the R-85 job list and the SYSTEM-guard allowance (approved, H1). Remove T210's markers. Target: src/ogk/modules/child_requests/application/expiry.py, src/ogk/bootstrap.py, tests/integration/audit/test_no_job_deletes_policy_audit.py, tests/conftest.py. Deps: T210. ~1.5h

**Gate (g)**: Evidence: docs/evidence/us10-g-red.txt, docs/evidence/us10-g-gates.txt.

### Group (h): retention and child deletion

- [X] T438 [P] [US10] (RED, marked for T209) Write the retention tests (FR-078, FR-136, R-101): `retention_operational` deletes requests whose `decided_at` is more than 90 days ago (approved, rejected and expired), keeps pending and younger ones, in chunks; a deleted request sets its grant's `child_request_id` NULL; the log gains the numeric key `deleted_child_requests` (approved change to the log test). Target: tests/privacy/test_retention_operational.py. Deps: T211. ~1h
- [X] T209 [US10] (GREEN) Add the commands-owned port `OperationalRetentionStep` to `retention_operational` and bind the child_requests adapter in `bootstrap`. Remove T438's markers. Target: src/ogk/modules/commands/application/ports.py, src/ogk/modules/commands/application/retention.py, src/ogk/modules/child_requests/infrastructure/retention.py, src/ogk/bootstrap.py. Deps: T438. ~1.5h
- [X] T439 [P] [US10] (RED, marked for T440) Write the deletion tests (FR-079a, FR-137, R-26, R-101): a child deletion makes every request route 404 at once and `privacy_deletions` deletes the child's requests in chunks (their grants keep a NULL link until their own retention); an activity-data deletion keeps every request; after the requests are gone the device purge proceeds. Target: tests/integration/privacy/test_child_deletion_requests.py. Deps: T211. ~1.5h
- [X] T440 [US10] (GREEN) Add the privacy-owned port `ChildRequestsEraser` (`delete_some(uow, child_id, limit)`), call it from `privacy_deletions` for `CHILD` requests only, and bind the child_requests adapter in `bootstrap`. Remove T439's markers. Target: src/ogk/modules/privacy/application/ports.py, src/ogk/modules/privacy/application/server_deletion.py, src/ogk/modules/child_requests/infrastructure/eraser.py, src/ogk/bootstrap.py. Deps: T439. ~1.5h

**Gate (h)**: Evidence: docs/evidence/us10-h-red.txt, docs/evidence/us10-h-gates.txt.

### Group (i): simulated agent

- [X] T442 [P] [US10] (RED, marked for T443) Write the simulator tests: `submit_request(type, domain=None, key=None)` and `my_requests()` through the child view; the grant of an approved request arrives as an ordinary `command.deliver` and is executed. Target: tests/sim_agent/test_agent_requests.py. Deps: T437. ~1h
- [X] T443 [US10] (GREEN) Add the two calls to the simulated agent. Remove T442's markers. Target: tests/agent_sim/client.py. Deps: T442. ~1h

**Gate (i)**: Evidence: docs/evidence/us10-i-red.txt, docs/evidence/us10-i-gates.txt.

### Group (j): US10 smoke script (test first)

- [X] T448 [P] [US10] (RED, marked for T449) Write the offline tests of the smoke script against the in-process app (US8 pattern): the flow passes; a wrong outcome is a FAIL; the report has no e-mail address, shows the host as `<host>` and prints counts only; host and admin e-mail are required HTTPS arguments; it creates only its own synthetic household, so the US2 – US8 smokes run unchanged before and after it; the offline run reports p95 of the list, submit and approve routes (M4). Target: tests/sim_agent/test_vps_smoke_us10.py. Deps: T443. ~1.5h
- [X] T449 [US10] (GREEN) Write `scripts/vps_smoke_us10.py` (R-104; password through `getpass`; `@example.test` only; PASS/FAIL without content): two agents for one child; `ADDITIONAL_TIME` approved → grant delivered over the WebSocket and executed, request `APPROVED` with the grant's status; key replay → 200; `BLOCKED_SITE` with an `m.` host → registrable domain, rejected with a note the child view shows; second approval → 409 `REQUEST_ALREADY_RESOLVED`; agent 2 revoked → approval 409 `TARGET_DEVICE_INACTIVE`, still `PENDING`, then rejected; the fourth pending request of a type → 409 `TOO_MANY_PENDING_REQUESTS`; devices revoked and removed at the end; p95 of the list, submit and approve routes (as earlier smokes report theirs); closing reminders: `MemoryCurrent` / `MemoryPeak`, database size, the `expire_child_requests` lease row. Remove T448's markers. Target: scripts/vps_smoke_us10.py. Deps: T448. ~2.5h

**Gate (j)**: script and its offline tests green. Evidence: docs/evidence/us10-j-red.txt, docs/evidence/us10-j-gates.txt.

### Group (k): documentation, traceability and story done

- [X] T444 [P] [US10] Update docs/deployment/vps.md (R-104): the 0010 rehearsal block (as 0009) that runs one short script with **the release's Python `sqlite3` module** (not the sqlite3 CLI) on the rehearsal copy only: it **prints `sqlite3.sqlite_version` from that interpreter** (expected around 3.45 on the VPS, 3.53 in development), sets `PRAGMA foreign_keys=ON`, takes a real parent, child and device id from the copy, and inside one transaction that is **rolled back** inserts a request and grants to check the new column, the unique index (a second link refused), the CHECK (a link on a non-grant refused) and SET NULL (deleting the request sets the link NULL); then `foreign_key_check` 0 and `integrity_check` ok (M3); the post-update checks (`expire_child_requests` lease row); and the US10 rollback rule: back to `eccc8834e789` at any time by restoring the pre-update backup and switching `current` (US8 replays the journal); switching back without the restore is not possible. Commands only; the project owner runs them. Target: docs/deployment/vps.md. Deps: T449. ~1h
- [X] T445 [P] [US10] Refresh documents only where the implementation differs from the plan: quickstart.md Q15 and §15, research R-98 – R-104, data-model.md §3.8; README.md feature list if it names requests. Target: specs/001-backend-management-system/quickstart.md, README.md. Deps: T449. ~0.5h
- [X] T446 [US10] Run seeds 1, 2 and 3 of the milestone-mode gates, one per command, foreground, and record them in docs/evidence/us10-k-gates.txt. Deps: T444, T445. ~1h
- [X] T447 [US10] Check that no US10 red marker remains, refresh the matrix rows FR-008, FR-011, FR-063 – FR-067, FR-064a, FR-133 – FR-137, SC-011, SC-037 – SC-039 with the final test files, then mark US10 `done` in tests/traceability/manifest.yml once the full gates and seeds 1 – 3 are green. Target: tests/traceability/manifest.yml, specs/001-backend-management-system/tasks.md, docs/evidence/us10-k-gates.txt. Deps: T201 – T211, T428 – T446. ~1h

**Gate (k)**: US10 `done`; zero red markers for US10. Evidence: docs/evidence/us10-k-gates.txt.

### Group (l): rehearsal and deployment — **STOP 2 before this group** (the project owner runs every VPS command)

- [X] T450 [US10] Rehearse 0010 on the VPS on a copy of the latest backup (a private temporary folder, second `EnvironmentFile`, as for 0009): print `sqlite3.sqlite_version`; both chains verify and the household record count is unchanged, triggers 2; `child_requests` absent → 0 rows; `remote_commands.child_request_id` present and all NULL, `uq_remote_commands_child_request_id` present; the column/index/CHECK/SET NULL script of T444 (the release's Python, `foreign_keys=ON`, real ids from the copy, rolled back); `integrity_check` ok, `foreign_key_check` 0, the second upgrade a no-op, the duration. Stop on any other result. Evidence: docs/evidence/vps-us10-rehearsal.txt. Deps: T447, **STOP 2**. ~1h
- [X] T451 [US10] Update the VPS to the US10 release (backup, install, migrate, switch, restart): readiness, `ogk audit verify`, `ogk privacy journal-status` (unchanged), the `expire_child_requests` lease row, the US2 – US8 smokes. Rollback to `eccc8834e789` by restoring the pre-update backup stays allowed (R-104). Evidence: docs/evidence/vps-us10.txt (no host, no local paths). Deps: T450. ~1.5h
- [ ] T452 [US10] Run `scripts/vps_smoke_us10.py` (record p95 of the list, submit and approve routes), then `MemoryCurrent` / `MemoryPeak` (US8 peak ~168 MiB), database size, 0 ERROR lines, security events counted by reason; append to docs/evidence/vps-us10.txt. The 30-day expiry and 90-day retention are checked by their lease rows only. Then tell the Tray UI and Dashboard teams about Contract Pack v1.8.0. Deps: T451. ~1h
  - pending: team notice for Contract Pack v1.7.0 and v1.8.0

**Gate (l)**: smokes passed on the VPS; evidence recorded.

**Order and parallelism**: (a) → (b) STOP 1 → (c) → (d) → (e) → (f) → (g) → (h) → (i) → (j) → (k) → STOP 2 → (l). Inside a group the RED tasks marked [P] touch different files and run in parallel (T429 ∥ T430; T434 ∥ T205; T435 ∥ T203 ∥ T204; T438 ∥ T439; T444 ∥ T445). (h)'s two halves are independent after (g).

---

## Phase 13: User Story 11: Transparent reports for parents and children (Priority: P3)

**Stop points** (wait for the project owner):
- **STOP 1** immediately after Contract Pack v1.9.0 is published (after group (a.5)), before implementation begins.
- **STOP 2** before any VPS step (before group (g)).
- Also STOP if `scripts/bench_reports.py` reports any p95 > 1 s on the VPS pre-update run.

**Goal**: four activity reports (screen time, top applications, top domains, blocked counts) for
parent and child over a DST-correct local-day range, every day classified DATA / EMPTY /
UNAVAILABLE; a shared code path so parent and child see byte-for-byte identical figures; the
child can also view today's quota and usage per own ACTIVE device; reads write nothing.

**Independent test**: quickstart Q16; spec scenarios US11.1 – US11.8.

### Group (a): story start, acceptance and contract tests

- [x] T453 [US11] (regression, no new code; first task of the story) Set US11 `in_progress` in tests/traceability/manifest.yml (requirements unchanged). Re-tag the reused tests with the US11 requirements they also prove: the household-isolation tests (FR-142 boundary: another household's child 404); tests/security/test_authz_matrix.py (FR-142, 403 for administrator, 404 for unknown child — these gain new EXAMPLE_QUERIES rows in T465); the child-view token tests (FR-072, /child-view/screen-time). Record the mapping in the matrix. Target: tests/traceability/manifest.yml, the re-tagged test files (markers only). Deps: —. ~0.5h
- [x] T212 [P] [US11] (RED) Write the journey-level acceptance tests for Q16 covering US11.1 – US11.8, each function marked with the last GREEN task it needs: US11.1 (daily + weekly screen time, per device + labelled sum) → T217; US11.2 (parent and child JSON byte-for-byte identical, all four report types) → T217; US11.3 (domain counts, metric `DNS_LOOKUP_COUNT`, never as time) → T217; US11.4 (device_id of another child → 404) → T217; US11.5 (a partly-deleted day → status UNAVAILABLE, reason DELETED, contributes 0) → T217; US11.6 (a day > 90 d ago → UNAVAILABLE, reason RETENTION, RETENTION wins over DELETED) → T217; US11.7 (today's quota, grants, used, remaining per ACTIVE device on /child-view/screen-time) → T217; US11.8 (child's time zone changed mid-range; each day uses its recorded zone) → T217. Every marked 404/403/422 function has its positive control. Target: tests/acceptance/test_q16_reports.py. Deps: T453. ~2h
- [x] T213 [P] [US11] (RED, marked for T217) Write the report contract tests for all eight routes — `GET /children/{child_id}/reports/screen-time`, `GET /children/{child_id}/reports/top-applications`, `GET /children/{child_id}/reports/top-domains`, `GET /children/{child_id}/reports/blocked-counts` and their `/child-view/reports/*` twins:
  - 200 with the correct response schema (ReportDayStatus, UnavailableDay, `unavailable_days` top-level field; ScreenTimeReport rows gain `status`, `unavailable_reason`, `days_in_range`; BlockedCountsReport one row per local day);
  - 403 for an administrator session on every parent route (FR-142);
  - 404 for another household's child (FR-142);
  - 404 for a `device_id` not belonging to the requested child (FR-142);
  - 422 for a range that ends before it starts, or exceeds 92 days (FR-069, FR-142);
  - 401 for every child-view report route with a parent session (FR-072);
  - 401 on `/child-view/screen-time` with a parent or device session (FR-072);
  - `start_date` and `end_date` are required query parameters; missing one → 422.

  Target: tests/api/reporting/test_report_contracts.py. Deps: T453. ~2h
- [x] T214 [P] [US11] (RED, marked for T216) Write the golden-dataset integration tests (FR-068 – FR-071, FR-138 – FR-142):
  - daily totals from device_daily_usage, weekly sums (Monday–Sunday, partial weeks, `days_in_range`), per-device and labelled sum (FR-068, G-5);
  - top applications by summed app_stop duration with app_start launch count, metric label `APPLICATION_RUNNING_TIME_SEC`, tie-broken alphabetically (FR-068, FR-140);
  - top domains by count, metric label `DNS_LOOKUP_COUNT`, never as time (FR-071);
  - blocked counts per local day (blocked_app + blocked_domain only, FR-068);
  - every day in range appears once: DATA, EMPTY, or UNAVAILABLE (FR-070);
  - DELETED day (FR-138, US11.5): a day where any second overlaps a confirmed tombstone → status UNAVAILABLE, reason DELETED, contributes 0;
  - RETENTION day (FR-138, US11.6): a day whose start is > 90 days before request time → UNAVAILABLE, reason RETENTION, contributes 0; RETENTION wins over DELETED when both apply;
  - time-zone change edge case (FR-139, US11.8): two events on the same UTC timestamp bucketed differently when the child's stored zone changes between them;
  - `quota_sec` is null for every day that is not today (FR-068, SC-042);
  - reads from the five public adapters only: no direct table access (import-linter boundary).

  Target: tests/integration/reporting/test_golden_reports.py. Deps: T454, T455. ~4h
- [x] T215 [P] [US11] (RED) Write the parent/child equivalence test (FR-072, SC-041, SC-006): for every tested child and date range, `GET /children/{child_id}/reports/X` and `GET /child-view/reports/X` return byte-for-byte identical JSON values; test all four report types and at least two date ranges; 0 discrepancies. Target: tests/api/reporting/test_parent_child_equivalence.py. Deps: T453. ~1h
- [x] T456 [P] [US11] (RED) Write the reads-only test (SC-042): a read of any of the eight report routes and /child-view/screen-time writes 0 audit records, 0 security events, and 0 database rows; `quota_sec` is null in every row not covering the current local day; 0 occurrences of subject values or domain strings in log output for any read (the DEBUG sentinel logs only entry and exit, no subject or domain). Target: tests/security/test_report_no_writes.py. Deps: T453. ~1h

**Gate (a)**: the acceptance and contract tests are collected; RED-marked functions strict-xfail, regression functions pass. Evidence: docs/evidence/us11-a-red.txt, docs/evidence/us11-a-gates.txt.

### Group (a.5): Contract Pack v1.9.0 publication

- [x] T465 [P] [US11] Publish Contract Pack v1.9.0: apply `contracts/proposals/openapi-v1.9.0.patch` to both `specs/001-backend-management-system/contracts/openapi.yaml` and `docs/contract-pack/v1/contracts/openapi.yaml`; add a revision note to `docs/contract-pack/v1/README.md` (version `1.9.0`, date, additive-only summary: new schemas `ReportDayStatus`, `UnavailableReason`, `UnavailableDay`; `status`, `unavailable_reason`, `days_in_range` added to `ScreenTimeReport` rows; `status`, `unavailable_reason` added to `BlockedCountsReport` rows; `unavailable_days` on all four reports; declared 403/422 on parent report routes, 401/404/422 on child-view report routes); add `EXAMPLE_BODIES` as JSON files in `docs/contract-pack/v1/examples/`: `report-screen-time.json`, `report-top-applications.json`, `report-top-domains.json`, `report-blocked-counts.json`, `child-view-screen-time-response.json`; add `EXAMPLE_QUERIES` rows (params=) for all eight report GET routes and `/child-view/screen-time` to `tests/security/test_authz_matrix.py` (standing approval, assertions unchanged); drift test (`scripts/check_gates.py` contract-drift step) and example tests (`tests/contract_pack/test_examples.py`) green. Target: `specs/001-backend-management-system/contracts/openapi.yaml`, `docs/contract-pack/v1/contracts/openapi.yaml`, `docs/contract-pack/v1/README.md`, `docs/contract-pack/v1/examples/`, `tests/security/test_authz_matrix.py`. Deps: T453. ~1.5h

**Gate (a.5)**: both OpenAPI copies updated; drift test and example tests green. Evidence: docs/evidence/us11-a5-gates.txt.

> **STOP 1** — wait for the project owner to review Contract Pack v1.9.0 before implementation begins.

### Group (b): shared kernel and five public port adapters

The reporting module reads only through the `public.py` of five sibling modules; it never imports infrastructure or SQL.

- [x] T454 [P] [US11] Add `TimeZone.day_bounds(date) -> tuple[UtcInstant, UtcInstant]` to src/ogk/shared/domain/value_objects.py: uses `ZoneInfo(self.iana_name)`, converts both midnight boundaries to UTC UtcInstant, returns `(start_utc, end_utc)` inclusive-start exclusive-end (matches `next_local_midnight` semantics). Write unit tests first (Asia/Ho_Chi_Minh day 2026-01-15 starts at 2026-01-14T17:00:00Z; a spring-forward day is 23 h; a fall-back day is 25 h; ranges across a DST transition are disjoint). Target: src/ogk/shared/domain/value_objects.py, tests/unit/shared/test_day_bounds.py. Deps: T465, **STOP 1**. ~2h
- [x] T455 [US11] Implement the five public adapter read functions that `ReportQueryService` calls: `activity.query_top_apps(child_id, start_ts, end_ts, *, device_id=None)` (top-10 app_stop, summed duration_sec desc then app name asc per FR-140, launch count from app_start, using the covering index `ix_activity_events_report`; device-filtered adds `ix_activity_events_device_id_ts`; tombstone JOIN excludes deleted events); `activity.query_top_domains(child_id, start_ts, end_ts, *, device_id=None)` (top-10 dns_lookup by count, tie-broken alphabetically, FR-071); `activity.query_blocked_counts(child_id, start_ts, end_ts, *, device_id=None)` (blocked_app + blocked_domain per UTC-day bucket); `devices.weekly_usage(child_id, start_date, end_date, *, device_id=None)` (all device_daily_usage rows for the child in [start_date, end_date], FR-068); `households.time_zone_for_child(child_id)` (IANA zone from child profile, FR-139; unknown child → NotFound); `privacy.tombstones_for_child(child_id)` (confirmed deletion ranges, FR-138); `policies.screen_time_quota_today(child_id, device_id)` (quota_sec from ACTIVE device effective policy, FR-068; inactive → None). Target: src/ogk/modules/activity/public.py, src/ogk/modules/devices/public.py, src/ogk/modules/households/public.py, src/ogk/modules/privacy/public.py, src/ogk/modules/policies/public.py. Deps: T465, **STOP 1**, T150, T115, T097, T188, T110. ~3h

**Gate (b)**: unit tests for `day_bounds` green; import-linter clean. Evidence: docs/evidence/us11-b-gates.txt.

### Group (c): ReportQueryService and report routes

- [x] T216 [US11] (GREEN) Implement `ReportQueryService` and `DayStatusEvaluator` in src/ogk/modules/reporting/application/: the service calls `households.time_zone_for_child`, `privacy.tombstones_for_child`, then `TimeZone.day_bounds(date)` (T454) for each calendar day in the range to build disjoint valid ts ranges; passes those ranges to the five public adapters (T455); runs `DayStatusEvaluator` (RETENTION > 90 d wins over DELETED, then DATA if any usage or event in range, else EMPTY); collects `unavailable_days`; sets `quota_sec` null for non-today rows; decrypts only the top-N application names and domain strings. The service accepts a `scope: ParentScope | ChildViewScope` parameter (R-109); parent routes pass `ParentScope`, child-view routes pass `ChildViewScope` — both wired in T217. Implement src/ogk/modules/reporting/infrastructure/ adapters wiring the five `public.py` calls through the reporting ports; register in `bootstrap`. To pass T214. Remove T214's markers. Target: src/ogk/modules/reporting/application/report_query_service.py, src/ogk/modules/reporting/application/day_status.py, src/ogk/modules/reporting/infrastructure/, src/ogk/modules/reporting/public.py, src/ogk/bootstrap.py. Deps: T214, T454, T455. ~6h
- [x] T217 [US11] (GREEN) Implement the four parent report routers and four `/child-view/reports/*` routers in src/ogk/modules/reporting/presentation/routers.py: `require_parent` + ownership check (404 for another household, 403 for admin) on parent routes; `require_child_view` on child-view routes; device_id and date range validation (422 on bad range); call `ReportQueryService`; log a DEBUG sentinel on entry and exit (no subject or domain logged); register in `bootstrap`. Implement `GET /child-view/screen-time` in src/ogk/modules/devices/presentation/routers.py (FR-072, closing the US9 gap): `require_child_view`; calls `policies.screen_time_quota_today` for each of the token's child's ACTIVE devices; returns one row per ACTIVE device with `quota_sec`, `grants_sec`, `used_sec`, `remaining_sec`. Remove T212's, T213's, T215's and T456's markers. Target: src/ogk/modules/reporting/presentation/routers.py, src/ogk/modules/devices/presentation/routers.py, src/ogk/bootstrap.py. Deps: T216, T213, T215, T456. ~3h

**Gate (c)**: all route tests green; import-linter clean; contract tests pass against the openapi-v1.9.0.patch schemas. Evidence: docs/evidence/us11-c-red.txt, docs/evidence/us11-c-gates.txt.

### Group (d): performance test (marked perf, run after implementation)

- [x] T218 [P] [US11] [perf] Write the report performance test using the shared harness (T126): with the synthetic database generated by `scripts/bench_reports.py` (100 000 events for the target child among 500 000 total, 90-day range, real FieldCipher + BlindIndexer), all four report types (including at least one device-filtered query and one per-local-day bucketing scenario with UNAVAILABLE exclusion) return a result in p95 < 500 ms on the development machine; the test must PASS, not xfail (SC-040 marks the VPS threshold at < 1 s; the VPS check is done by T462 and T464); record the p95 values and peak RSS in docs/evidence/perf/report_queries.json. Target: tests/perf/test_report_queries.py, docs/evidence/perf/report_queries.json. Deps: T217, T467, T126. ~1h

**Gate (d)**: perf test passes on the dev machine (p95 < 500 ms); evidence recorded in docs/evidence/perf/report_queries.json.

### Group (e): VPS smoke script (test first)

- [x] T457 [P] [US11] (RED, marked for T458) Write the offline tests of the smoke script against the in-process app (US10 pattern): the flow passes; a wrong outcome is a FAIL; the report has no e-mail address, shows the host as `<host>` and prints p95 per report type with no subject or domain data; at most 3 sign-ins and 1 device enrolment; it creates only its own synthetic household; parent and child-view responses are identical (SC-041); 0 audit rows written (SC-042). Target: tests/sim_agent/test_vps_smoke_us11.py. Deps: T217. ~1.5h
- [x] T458 [US11] (GREEN) Write `scripts/vps_smoke_us11.py` (uses `scripts/smoke_devices.py` helpers; at most 3 sign-ins and 1 enrolment; follows the pacing section of vps.md): one parent and one child with one device; seed a minimal activity dataset; call all four parent report routes and all four child-view report routes; assert 200 on each; assert that parent and child responses are byte-for-byte identical (SC-041); assert 0 audit rows written (SC-042); print p95 latency per report type; closing reminders: `MemoryCurrent` / `MemoryPeak`, database size; devices revoked and removed at end; PASS/FAIL without content. Remove T457's markers. Target: scripts/vps_smoke_us11.py. Deps: T457. ~2.5h

**Gate (e)**: script and its offline tests green. Evidence: docs/evidence/us11-e-red.txt, docs/evidence/us11-e-gates.txt.

### Group (e.5): bench gate script

- [x] T466 [P] [US11] (RED) Write the unit tests for `scripts/bench_reports.py` behaviour: refuses any path under `/var/lib/ogk` when checked first via both `os.path.normpath` and `pathlib.Path.resolve` forms (the check comes before any other action); builds a scratch database in a private `mktemp` folder and runs `alembic upgrade head` against it to reach the current schema; deletes the scratch folder on success and on failure (teardown is guarded in a finally block). Target: tests/unit/scripts/test_bench_reports.py. Deps: T453. ~1h
- [x] T467 [US11] (GREEN) Implement `scripts/bench_reports.py`: runs the entire process under `nice -n 19`; refuses any path under `/var/lib/ogk` (normpath + resolve check first, before any other action); builds a 500 000-event synthetic database (100 000 events for the target child, spanning 90 days) in a private `mktemp` folder using `alembic upgrade head` to reach the current schema; seeds the events with realistic type distribution (app_stop, domain_query, blocked_app, blocked_domain), including a RETENTION boundary (days older than 90 days) and a DELETED segment (overlapping a deletion tombstone); times all four report types (whole-child and device-filtered variants) and at least one per-local-day bucketing scenario with UNAVAILABLE exclusion; runs `nice -n 19` for 25 trials per variant; prints p95 per report type and peak RSS; deletes the scratch folder on completion and on any failure; exits non-zero if any p95 > 1 s. Remove T466's markers. Target: scripts/bench_reports.py. Deps: T466. ~2.5h

**Gate (e.5)**: bench script tests pass; implementation exits 0 against a synthetic DB on the dev machine. Evidence: docs/evidence/us11-e5-gates.txt.

### Group (f): documentation, traceability and story done

- [x] T459 [P] [US11] Update docs/deployment/vps.md (plan decision h): add the US11 update block — no migration; run `scripts/bench_reports.py` on the VPS **before** the update pointing at a copy of the live database in a private tmp folder (the script refuses any path under /var/lib/ogk; any p95 > 1 s stops the update); install the new release and restart; run `scripts/vps_smoke_us11.py`; rollback rule: switch `current` back to `ee207c7c6f3a` and restart (no DB restore needed; no migration was run). Commands only; the project owner runs them. Target: docs/deployment/vps.md. Deps: T458, T467. ~1h
- [x] T460 [US11] Run seeds 1, 2 and 3 of the milestone-mode gates with `uv run python scripts/check_gates.py`, one run per seed, foreground, and record the output in docs/evidence/us11-f-gates.txt. Deps: T459. ~1h
- [x] T461 [US11] Check that no US11 red marker remains, refresh the matrix rows FR-068 – FR-072, FR-138 – FR-142, SC-040 – SC-042, NFR-007, G-5, G-7 with the final test files (US11 final tests: `acceptance/test_q16_reports.py`, `api/reporting/test_report_contracts.py`, `api/reporting/test_parent_child_equivalence.py`, `integration/reporting/test_golden_reports.py`, `security/test_report_no_writes.py`, `perf/test_report_queries.py`, `sim_agent/test_vps_smoke_us11.py`), then mark US11 `done` in tests/traceability/manifest.yml once the full gates and seeds 1 – 3 are green. Target: tests/traceability/manifest.yml, specs/001-backend-management-system/tasks.md, docs/evidence/us11-f-gates.txt. Deps: T212 – T218, T453 – T460, T465 – T467. ~1h

**Gate (f)**: US11 `done`; zero red markers for US11. Evidence: docs/evidence/us11-f-gates.txt.

> **STOP 2** — wait for the project owner before any VPS step.

### Group (g): benchmark + update + smoke — **STOP 2 before this group** (the project owner runs every VPS command)

- [ ] T462 [US11] Run `scripts/bench_reports.py` on the VPS against a copy of the live database in a private tmp folder (SSH=ogk; the script refuses /var/lib/ogk; point OGK_DATABASE_PATH at the copy, never at the live file): record the p95 values for all four report types in docs/evidence/vps-us11-bench.txt; if any p95 exceeds 1 s, **abort the update** and investigate. Deps: T461, **STOP 2**. ~1h
- [ ] T463 [US11] Run the plain US11 update runbook on the VPS (SSH=ogk; **no migration**): pre-update readiness (`ogk audit verify`, `ogk privacy journal-status`, smokes US2 – US10 pass); backup the live database; install the new release; restart the service; zero ERROR lines after restart. Rollback: switch `current` to `ee207c7c6f3a` and restart (no DB restore needed; no migration was run). Deps: T462. ~1.5h
- [ ] T464 [US11] Run `scripts/vps_smoke_us11.py` on the VPS (SSH=ogk); print p95 per report type; check `MemoryCurrent` / `MemoryPeak`, database size, 0 ERROR lines. Deps: T463. ~0.5h
- [ ] T468 [US11] Record all VPS update evidence in docs/evidence/vps-us11.txt (no host, no local paths): benchmark p95 values from T462, pre-update readiness output, install log excerpts showing zero ERROR lines, smoke p95s and memory/disk stats from T464; write one sanitised document. Deps: T462, T463, T464. ~0.5h
- [ ] T469 [US11] Tell the Tray UI and Dashboard teams about Contract Pack v1.9.0 and the new report routes; update docs/contract-pack/v1/SIGNOFF.md. Deps: T468. ~0.25h

**Gate (g)**: smokes passed on the VPS; evidence recorded in docs/evidence/vps-us11.txt; teams notified about Contract Pack v1.9.0.

**Order and parallelism**: (a) → (a.5) → STOP 1 → (b) → (c) → (d) → (e) → (e.5) → (f) → STOP 2 → (g). Inside a group the [P] tasks touch different files and run in parallel: in (a) T212 ∥ T213 ∥ T215 ∥ T456 (all test files, different directories); in (a.5) T465 runs alone, then STOP 1; in (b) T454 and T455 start in parallel after STOP 1 (T454 provides the TimeZone helper that T455 uses, so T454 finishes first); in (d) T218 runs after T467 (bench DB available); in (e) T457 first then T458; in (e.5) T466 first then T467; in (g) T462 → T463 → T464 → T468 → T469 (sequential).

---

## Phase 14: User Story 12: System administration (Priority: P3) — deferred (out of v1 scope)

> **Deferred 2026-12-10** (spec Clarifications, scope: parent features only). T225 and T232
> (365-day admin audit retention) moved to User Story 7 the same day and **back here on
> 2026-12-13** (research R-84): the admin table is one hash chain, so its retention comes with
> the admin chain verifier, which must define how a chain with retention-deleted head records
> is verified. No other task in this
> phase is started in v1; the tasks are kept for a later version, not deleted. The manifest
> marks US12 `deferred` (FR-084, FR-087, FR-088, SC-014), which the traceability gate accepts
> without tests. FR-085 (no household access) and FR-086 (health) are already delivered and
> verified across stories.

**Goal**: disable and re-enable (FR-087); purge of a disabled account (FR-088); classification and
exemption administration; admin audit and security-event listings; admin audit retention of 365
days; and no admin access to household data.

**Independent test**: quickstart Q17, Q17a, and Q18; spec scenarios US12.1 – US12.7 and US7.7
(dataset-change history, P-1). Provisioning was delivered in US1.

- [ ] T219 [P] [US12] **Deferred (out of v1 scope).** Write acceptance tests for Q17, Q17a, and Q18, covering US12.1 – US12.7 and **US7.7** (dataset-change history, delivered in this story). In the manifest, the dataset-change part of FR-073 and FR-075 is credited to US12 (C1). Target: tests/acceptance/test_q17_q18_admin.py. Deps: T050. ~3h
- [ ] T220 [P] [US12] **Deferred (out of v1 scope).** Write disable and enable contract tests: sessions are revoked, login is refused, devices are still served, and an admin audit record is written. Target: tests/api/identity/test_disable_enable.py. Deps: T051. ~1h
- [ ] T221 [P] [US12] **Deferred (out of v1 scope).** Write admin endpoint contract tests: classification CRUD and exemption CRUD (both bump the revision and trigger device re-sync), `/admin/audit-records`, and `/admin/security-events`. Target: tests/api/admin/test_admin_endpoints.py. Deps: T051. ~2h
- [ ] T222 [P] [US12] **Deferred (out of v1 scope).** Write purge integration tests (SC-014):
  - 409 `ACCOUNT_NOT_DISABLED` for an active account;
  - schema introspection finds zero household rows;
  - the household's credentials are refused;
  - security events are unlinked;
  - an admin audit record and a journal entry are written;
  - a purge resumes after a crash.

  Target: tests/integration/identity/test_purge.py. Deps: T050. ~3h
- [ ] T223 [P] [US12] **Deferred (out of v1 scope).** Write a test that a purge closes the household's sockets with `4403`. Target: tests/ws/test_purge_closes_sockets.py. Deps: T050. ~1h
- [ ] T224 [P] [US12] **Deferred (out of v1 scope).** Write admin boundary tests (FR-085): no household reads, no commands, reports return 403. Target: tests/security/test_admin_boundaries.py. Deps: T050. ~1h
- [ ] T226 [US12] **Deferred (out of v1 scope).** Implement `DisableParent` and `EnableParent` (FR-087): sessions revoked, devices untouched, an admin audit record, and the routes. Must pass T220. Target: src/ogk/modules/identity/application/account_lifecycle.py. Deps: T220, T070. ~3h
- [ ] T227 [US12] **Deferred (out of v1 scope).** Implement `privacy.PurgeHouseholdData`: the privacy adapter implementing `identity.HouseholdPurger`. It deletes all household data in chunks, deletes policy audit records explicitly while the owner is `PURGING` (before the user row), and unlinks security events. Target: src/ogk/modules/privacy/application/purge.py. Deps: T222, T188. ~3h
- [ ] T228 [US12] **Deferred (out of v1 scope).** Implement `PurgeParent` (FR-088) to pass T219, T222, T223. Target: src/ogk/modules/identity/application/purge_parent.py and src/ogk/modules/devices/infrastructure/household_revoker_adapter.py. Deps: T226, T227, T187. ~4h
  1. Require `DISABLED`, then set `PURGING`.
  2. Revoke the device credentials through the `identity.HouseholdDeviceRevoker` port (devices adapter), and write the admin audit record.
  3. Write the journal line.
  4. Close the sockets with `4403` after commit.
  5. Purge the household data through `HouseholdPurger`.
  6. Delete the user.

  On startup, resume any purge left in `PURGING`.
- [ ] T225 [P] [US12] **Deferred (out of v1 scope; back from US7 on 2026-12-13).** Write the admin audit retention test: `admin_audit_records` older than 365 days are deleted, newer ones kept, and the admin chain verifier accepts the remaining chain by the rule it defines for retention-deleted head records (FR-078, G-2). Target: tests/privacy/test_retention_admin_audit.py. Deps: T050, the admin chain verifier. ~1h
- [ ] T232 [US12] **Deferred (out of v1 scope; back from US7 on 2026-12-13).** Extend `retention_security` to admin audit records older than 365 days, to pass T225. Target: src/ogk/modules/audit/application/security_retention.py. Deps: T225, T175. ~1h
- [ ] T229 [US12] **Deferred (out of v1 scope).** Implement classification admin CRUD calling the `DatasetChangeListener` port, an admin audit record, and the `/admin/domain-classifications*` routes. Must pass T221. Target: src/ogk/modules/classification/application/admin.py. Deps: T221, T137, T045. ~3h
- [ ] T230 [US12] **Deferred (out of v1 scope).** Implement exemption admin CRUD with the exemption-revision bump, an admin audit record, and the `/admin/exempted-resources*` routes. Must pass T221. Target: src/ogk/modules/policies/application/exemptions.py. Deps: T221, T137, T045. ~2h
- [ ] T231 [US12] **Deferred (out of v1 scope).** Implement the admin audit and security-event listing use cases and routes, to pass T221 and T224. Target: src/ogk/modules/audit/presentation/admin.py. Deps: T221, T174. ~2h
- [ ] T233 [US12] **Deferred (out of v1 scope).** (P-1) Write dataset-change audit tests:
  - exactly one `DATASET_CHANGED` record per affected household and none for unaffected households;
  - the record is atomic with the dataset change and the revision bump;
  - it carries the admin actor, the trusted IP, the change details, and the affected revisions;
  - the child view shows it with the IP, as the parent sees it, and the admin anonymized (Contract Pack v1.6.0);
  - the admin audit record is unchanged.

  Target: tests/integration/audit/test_dataset_change_audit.py. Deps: T229, T230. ~2h
- [ ] T234 [US12] **Deferred (out of v1 scope).** (P-1) Implement the `DATASET_CHANGED` household audit, to pass T233:
  - affected-household resolution in the policies `DatasetChangeListener` adapter and the exemption path, writing one record per affected household in the same transaction;
  - the shared audit mapper (from T174) returns `actor_user_id: null` for `ADMIN` actors in the child view (C2); the IP is shown to both readers (Contract Pack v1.6.0).

  The action value is already allowed by the 0001 schema (T044). Target: src/ogk/modules/policies/application/dataset_change_audit.py and src/ogk/modules/audit/application/. Deps: T233, T174. ~4h

---

## Final Phase: Polish, Integration, and Release

- [ ] T235 [P] Write removed-device purge tests (G2): a device is purged only after `removed_at + 90 d` **and** when every `DeviceReferenceChecker` reports no references; otherwise it is retried; referencing data is never deleted early through the cascade. Target: tests/integration/devices/test_removed_device_purge.py. Deps: T050. ~1h Status 2026-12-05: the purge rule, retries and the never-cascade rule are tested in tests/api/devices/test_device_list_and_purge.py (T288) with a fake checker; what remains is a test per real adapter.
- [ ] T236 (privacy's `DeviceReferenceChecker` is delivered by T147, US8, 2026-12-15; child_requests' by T431, US10) Implement the `purge_removed_devices` job and the `DeviceReferenceChecker` adapters in privacy and child_requests (activity and commands delete their rows through a `DeviceDataEraser` instead: T361, T167), to pass T235. Target: src/ogk/modules/devices/application/purge_removed.py. Deps: T235, T431, T190, T167. ~3h Status 2026-12-05: the job and the port exist (src/ogk/modules/devices/application/purge.py, not purge_removed.py; T289); what remains is the four adapters and binding them in `bootstrap.PORT_BINDINGS`.
- [ ] T237 [P] Write key rotation tests (research R-36):
  - `reencrypt` rewrites only mutable encrypted columns and handles key ids;
  - a crash mid-batch resumes cleanly, and a second run is a no-op;
  - append-only rows are untouched;
  - `keys status` reports per-key counts;
  - removing a key that is still referenced is refused.

  Target: tests/integration/platform/test_key_rotation.py. Deps: T050. ~2h
- [ ] T238 Implement `ogk keys reencrypt` and `ogk keys status` to pass T237. Target: src/ogk/platform/security/rotation.py and src/ogk/cli.py. Deps: T237, T048, T074. ~4h
- [ ] T239 Write and pass the authorization-metadata contract lint: every openapi.yaml operation has a structured `x-authorization` (P-3) consistent with its security schemes and its route-family guard; unknown keys or values fail. Target: tests/api/test_authorization_metadata.py. Deps: T055. ~1h
- [ ] T240 Write and pass contract regression tests: every `openapi.yaml` operation is implemented, no route is undocumented, and status codes and response schemas match. Target: tests/api/test_contract_routes.py. Deps: T231, T217, T208, T200, T189. ~2h
- [ ] T241 [P] Write and pass acceptance test Q20 using the `offline_long` simulated-agent profile: several days offline, quota exhausted, LOCK, and a corrupted cache, with exemptions reachable throughout. Target: tests/acceptance/test_q20_offline_exemptions.py and tests/agent_sim/profiles.py. Deps: T168, T139. ~3h
- [ ] T242 [P] Write and pass acceptance test Q21 (NFR-016): replay `Idempotency-Key` across a restart on children, commands, deletions, and child-view requests; reuse a key with a different body; retry a lost refresh. Target: tests/acceptance/test_q21_idempotency.py. Deps: T208, T189, T164, T091. ~2h
- [ ] T243 [P] Write and pass cross-cutting restart recovery with the simulated agent: commands, instructions, and policy revision survive an app restart (NFR-009). Target: tests/sim_agent/test_restart_recovery.py. Deps: T195. ~2h
- [ ] T244 [P] Write and pass a full-protocol `flaky` profile run (NFR-008). Target: tests/sim_agent/test_flaky_profile.py. Deps: T195. ~2h
- [ ] T245 [P] Write and pass the no-egress test: outbound sockets are blocked during the suite (NFR-006). Target: tests/privacy/test_no_egress.py. Deps: T050. ~1h
- [ ] T246 [P] Write and pass end-to-end log redaction across every flow (FR-055, NFR-005). Target: tests/privacy/test_log_redaction.py. Deps: T195. ~2h
- [ ] T247 [P] Write the heartbeat load test with 300 simulated devices, recording latency and `DATABASE_BUSY` counts. Target: tests/perf/test_heartbeat_load.py. Deps: T116, T126. ~2h
- [ ] T248 Verify architecture and quality gates: `lint-imports` is clean, no private cross-module imports, `mypy --strict`, coverage ≥ 80 %, `scripts/check_traceability.py --mode release`. Fix any findings. Target: .importlinter. Deps: T240. ~4h
- [ ] T249 [P] Record an OWASP ASVS Level 1 review covering authentication, sessions, access control, input validation, cryptography, logging, and data protection. Target: docs/security/asvs-l1-review.md. Deps: T248. ~6h
- [ ] T250 [P] Build the frontend compatibility kit: export `openapi.json`, extend the Contract Pack examples (T015) for the Dashboard and Tray UI, add mock-client smoke tests, and write an integration guide. **External validation by those teams stays PENDING.** Target: tests/compat/test_frontend_examples.py and docs/integration/frontend-clients.md. Deps: T240, T017. ~2h
- [ ] T251 [P] Write the architecture and database docs (module map, ER diagram, tables, migrations) and publish copies of the protocol docs. Target: docs/architecture.md, docs/database.md, docs/protocol/. Deps: T240. ~4h
- [ ] T252 Complete the README operations runbook: deploy, TLS, keys, single-instance rule, backup and restore drill, limitations. Target: README.md. Deps: T194, T009. ~2h
- [ ] T253 Complete SECURITY.md: key generation, backup, and rotation, the backup-pin procedure, the admin trust boundary, and the ASVS findings. Target: SECURITY.md. Deps: T249, T011. ~2h
- [ ] T254 Run a backup and restore drill on the Docker deployment and record the results. Target: docs/acceptance/backup-restore-drill.md. Deps: T194, T007. ~2h
- [ ] T255 **External acceptance, PENDING**: real-agent E2E on an authorized Windows test VM. Covers:
  - pinning compatibility;
  - offline exemptions;
  - Q3, Q5, Q10, Q11, Q13, Q15, Q20;
  - 20 trials each for SC-003 (≤ 60 s) and SC-004 (≤ 5 s);
  - deletion sync and protocol compatibility.

  Record the results separately from the backend results. Never use real children's devices. Target: tests/e2e_agent/test_real_agent.py and docs/acceptance/agent-e2e.md. Deps: T241, T254. ~4h preparation + ~6h execution
- [ ] T256 Run the full quickstart validation (Q1 – Q21, all gates, traceability `--mode release`) and complete the release checklist, listing pending external validations explicitly. Target: docs/release-checklist.md. Deps: T248, T252, T253, T254. ~2h
- [ ] T268 Production startup guard for forwarded headers (finding F-1, docs/deployment/client-ip.md; added 2026-12-03). RED first: write tests showing that in production a startup with `FORWARDED_ALLOW_IPS` set logs a warning naming the variable (never its value), and a startup with `FORWARDED_ALLOW_IPS=*` is refused with exit code 78 before serving; an unset variable starts normally. Confirm they fail for the intended reason, then implement the check in the startup checks of the application factory, so it covers `ogk serve` and every other launcher. Staging behavior (the `client_ip_unverified` warning) is unchanged. Target: tests/integration/platform/test_forwarded_allow_ips_guard.py, src/ogk/main.py, src/ogk/platform/instance.py. Deps: T257. ~2h
- [ ] T282 Resolve the migration scripts from the installed package instead of the working directory (found in the VPS deployment, 2026-12-04, docs/deployment/vps.md steps 4 and 7). Today `find_migrations_dir()` tries `PACKAGE_MIGRATIONS` and then `Path.cwd() / "migrations"`, and the wheel does not contain `migrations/`. So readiness reports `unavailable`, and Alembic cannot run, unless the process starts in the release folder; the VPS unit uses `WorkingDirectory=/opt/ogk/current` as a workaround. RED first: write tests showing that, from an installed package with a working directory that has no `migrations/` folder, (a) `/api/v1/health/ready` is 200 for a database at head, (b) migrations can be applied, and (c) `alembic_config()` finds the scripts. Confirm they fail for this reason. Then ship the migrations inside the package and resolve them from it (keep `alembic.ini` working for the source tree), and drop the working-directory workaround from vps.md and `deploy/vps/ogk.service`. Not part of any user story; no behaviour change for clients. Target: tests/integration/platform/test_migrations_location.py, src/ogk/platform/db/migrate.py, pyproject.toml, migrations/, docs/deployment/vps.md, deploy/vps/ogk.service. Deps: —. ~2h

---

## Dependencies & Execution Order

### Phase dependencies

```mermaid
flowchart LR
  P1[Setup] --> P2[Foundational]
  P2 --> SG[Staging safeguards T257] --> US1 --> US2 --> US3
  US3 --> US4 --> US5
  US3 --> US6
  US4 --> US6
  US2 --> US7
  US5 --> US8
  US6 --> US8
  US6 --> US9
  US6 --> US10
  US5 --> US11
  US8 --> US11
  US8 --> US12
  US4 --> US12
  US7 --> US12
  US12 --> F[Final]
  US9 --> F
  US10 --> F
  US11 --> F
```

The ID order is a valid execution order with **two exceptions**. T257 was added after the plan was
approved: it runs after M0 closure and before T066. `T066 → T257` is the only dependency on a higher
ID. T258 – T265 (added 2026-11-30) reopen US1 and run after T077 and before Phase 4; T266, T267
and T290 run in US8 group (i) (regenerated 2026-12-15). The graph was checked on 2026-11-29: no unknown dependency and no cycle. The T055 – T065 RED
tests do not depend on T257.

### Early foundations pulled ahead of their stories (dependency-ordering rule)

| Capability | Introduced in | Needed first by | Full behavior in |
|---|---|---|---|
| Audit persistence and atomic recording | T044, T045 (Foundational) | US1 (security events, provisioning audit), US3 (policy audit) | US7 (queries), US12 (admin) |
| Transaction boundaries, `on_commit` | T036 | All stories | — |
| Device gateway (registry and WebSocket) | T121, T122 (US3, after M-S) | US3 policy push; WebSocket half of FR-022 | US6 commands, US8 deletions |
| Contract Pack v1 (examples, vectors, pins, baseline) | T013 – T017 (Setup, week 1) | Agent, Dashboard, and Tray teams | T103 reproduces the vectors |
| Consumer-owned ports (R-33) | T093 (devices ports) | US2 revocation | Bound by T122, T166, T192, T111, T191, T200, T228; US8: T147 (reference checker), T191 (usage tombstones), T192 (deactivation step), T412 / T267 (privacy eraser ports) |
| Credential revocation | T093 (US2, ports + fake) | US2 | Socket close T122 (after commit); in-transaction `DeviceDeactivationStep` T380/T166 (commands); in-transaction `DeviceDeactivationStep` T192 (privacy instructions → `UNCONFIRMABLE`, US8 2026-12-15) |
| Deletion tombstone validation | T147 (table), T413 (ingestion), T191 (usage) (US8) | US8 ingestion (`DELETED_RANGE`) | US8 (creation, usage rule), US11 (exclusion) |
| Event idempotency | T150 (US5) | US5 | — |
| Event retention job | T359 (US5, events) | US5 | T190 (US8: usage); tombstones and requests in `retention_privacy` T419 |
| Privacy tables (migration 0009) | T147 (US8) | US8 | Needs T161 (US6, migration 0008) first: US8 starts after US6's migration (2026-12-11) |
| Heartbeat usage persistence | T115 (US3) | US3 / FR-028 | T191 tombstone discard (US8) |
| Idempotency keys | T038 (Foundational) | US1 `CreateChild` | US6, US8, US10 |
| Single-instance guard and lock | T042 | App boot | — |

### Critical path

- **Technical dependency chain** (the longest effort-weighted chain of explicit `Deps:`): T001 → T002 → T018 → T030 → T035 → T036 → T041 → T047 → T049 → T257 → T066 → T088 → T107 → T109 → T110 → T148 → T150 → T455 → T214 → T216 → T217 → T240 → T248 → T249 → T253 → T256. That is about **95 h** (updated with US11 regeneration; was 87 h with T150 → T216 → T217). It was 74 h before T257, which builds on the app factory and health endpoints.
- **For one developer, elapsed time is bound by total effort (668 h), not by this chain.** The
  chain matters only for ordering and for the external hand-offs.
- **The migration chain is linear**: T044 (0001) → T066 (0002) → T088 (0003) → T296 (0004) →
  T107 (0005) → T135 (0006) → T146 (0007, activity only since 2026-12-11) → T161 (0008) → T147 (0009, privacy tables, US8). There are no other revisions: the P-1 and P-2 values are in 0001 and 0008, so no table rebuild is needed (M1, M2). T296's 0004 (2026-12-05) moved the later revisions up by one. Cloud health-only staging stays at the approved revision, initially 0001 (T257).
- **Integration-critical hand-offs**: T017 (Contract Pack, week 1) → T117 (M-S) → T127 (WebSocket
  and push measured) → T170 (commands measured) → T255 (real agent, PENDING).

### Parallel opportunities

These run in parallel only for a team. A single developer runs them in any order.

- **Setup**: T003, T004, T005, T006, T009, T010, T011, T012, T013, T014.
- **Foundational**: T018, T019, T020, T021, T022, T023, T024, T025, T026, T027, T028, T029, T031, T032, T033, T034, T040, T042, T043, T046, T052, T053, T054.
- **Each story**: every RED test task marked [P], plus the [P] domain tasks. The same rule applies: different files, no unfinished prerequisite.

### Parallel example: User Story 3

```bash
# Group (c) RED tests in parallel:
Task: "T101 canonical JSON property tests in tests/unit/policies/test_canonical_json.py"
Task: "T102 validator tests in tests/unit/policies/test_validator.py"
Task: "T103 effective-policy tests in tests/unit/policies/test_effective_policy.py"
Task: "T309 default-profile test in tests/unit/policies/test_default_profile.py"
# then GREEN: T108
# Group (e) RED tests in parallel: T099, T104, T106, T312, T332; then GREEN T110 → T111 → T112 → T113 → T333
# Group (h) RED tests in parallel: T118, T119, T120, T320; T121 [P] alongside; then T122 → T123 → T124
```

---

## Implementation Strategy

### MVP first (US1 + US2 + US3)

1. Setup, then Foundational (M0). Close M0, then complete the staging safeguards (T257) before T066.
2. US1 accounts and isolation (M1a).
3. US2 enrollment and identity (M1).
4. US3: first the integrated skeleton **M-S** (REST heartbeat and signed policy), then the WebSocket path and push (M2, **MVP**).

   Stop and validate Q1 – Q7 and demonstrate with the simulated agent.

### Incremental delivery

Each later story adds a vertical slice that can be tested on its own, without breaking the earlier
ones:

US4 rules → US5 events → US6 commands → US7 history → US8 privacy → US9 status → US10 requests →
US11 reports → US12 administration → Final.

After each story, all gates must pass, and the authorization matrix (T055) automatically covers
the new routes.

### Mandatory vs optional

US1 – US11 and every FR, NFR, and SC not marked deferred are **mandatory**. User Story 12
(System administration) is **deferred (out of v1 scope)** since 2026-12-10, with FR-084, FR-087,
FR-088 and SC-014: only PARENT-role features are developed from then on, and the admin features
already delivered by User Story 1 stay. Phase 14 and T291 are kept, marked deferred. Optional enhancements (TOTP 2FA,
category budgets, reward time) have **no tasks** and may start only after T256.

---

## Workload, Capacity, and Milestones (one developer, approved option A)

**Decision (P-4, approved 2026-11-29)**: option A. The full mandatory scope is kept with one backend
developer at 35 h/week, and the full-completion date is extended. No mandatory requirement is
removed or deferred. Figures are developer-hours, not calendar time. [P] does not reduce one
developer's effort.

### Effort

| Item | Hours |
|---|---|
| Pre-analysis total | 625 |
| Removed duplication (U2) | −21 |
| Added remediation (Contract Pack, ports, progressive gates, keys, schema and wiring tests, WebSocket and REST split, removed-device purge) | +47 |
| Approved proposals: P-1 dataset-change audit (+6), P-2 request expiry (+4; no migration, M1), P-3 metadata lint (+1) | +11 |
| Approved addition (2026-11-29): Option A staging safeguards, T257 (estimate) | +6 |
| **Mandatory total** | **668** (of which about 6 h is external real-agent execution in T255) |

| Phase | Tasks | Effort (h) | Cumulative (h) | Cumulative weeks at 35 h | Milestone |
|---|---|---|---|---|---|
| Setup + Contract Pack v1 | T001–T017 | 40 | 40 | 1.1 | C0: Contract Pack v1 (week 1) |
| Foundational | T018–T054 | 106 | 146 | 4.2 | **M0** |
| Staging safeguards (post-M0) | T257 | 6 | 152 | 4.3 | — |
| US1 | T055–T077 | 61 | 213 | 6.1 | **M1a** |
| US2 | T078–T097 | 57 | 270 | 7.7 | **M1** |
| US3 | T098–T127 | 85 | 355 | 10.1 | **M-S** at T117, **M2 (MVP)** at end (regenerated 2026-12-07: T098–T127 and T303–T333, about 152 h; see the note below) |
| US4 | T128–T139 | 29 | 384 | 11.0 | — (regenerated 2026-12-10: T128–T139 and T334–T350 without T337 and T338, 27 tasks, about 76 h; see the note below) |
| US5 | T140–T153 | 36 | 420 | 12.0 | — (regenerated 2026-12-11: T140–T153 without T147 and T351–T368, 31 tasks, about 66 h; see the note below) |
| US6 | T154–T170 | 41 | 461 | 13.2 | **M3** (regenerated 2026-12-13: T154–T170 and T369–T389 with T373 unused, 37 tasks, about 85 h; see the note below) |
| US7 | T171–T176 | 12 | 473 | 13.5 | — (regenerated 2026-12-13: T171 – T175 and T390 – T407, 23 tasks, about 31 h; T176 done by T297; T225 and T232 back to US12; T278 out of v1 scope) |
| US8 | T177–T196 | 48 | 521 | 14.9 | **M4** (regenerated 2026-12-15: T147, T177 – T196, T266, T267, T290 and T408 – T427, 44 tasks, about 103 h) |
| US9 | T197–T200 | 11 | 532 | 15.2 | — |
| US10 | T201–T211 | 21 | 553 | 15.8 | — (regenerated 2026-12-17: T201 – T211 and T428 – T452 with T433 unused, 35 tasks, about 58 h) |
| US11 | T212–T218 | 18 | 571 | 16.3 | — (regenerated 2026-12-20, completed 2026-12-20: T212–T218 rewritten + T453–T469, 24 tasks, about 44 h) |
| US12 | T219–T234 | 36 | 607 | 17.3 | **M5** — deferred 2026-12-10 (out of v1 scope); the 36 h leave the v1 plan |
| Final | T235–T256 | 61 | 668 | 19.1 | **M6** (external items PENDING) |

**Note (2026-12-07)**: the US3 regeneration (61 tasks, about 152 h instead of 85 h) adds the
constitution 1.1.0 audit follow-ups, the backfill, the usage read model, two-path propagation
timing and the VPS deployment group; the cumulative columns above are the original baseline.

**Note (2026-12-20)**: the US11 task set (24 tasks, about 44 h instead of 18 h) rewrites
T212 – T218 for the revised spec and adds T453 – T469: T453 (story start + regression tags),
T465 (Contract Pack v1.9.0 publication + STOP 1), TimeZone.day_bounds (T454), five explicit
public.py read ports (T455), SC-042 reads-only test (T456), VPS bench gate script (T466/T467;
scripts/bench_reports.py blocks the update if any p95 > 1 s), the VPS smoke script (T457/T458;
vps_smoke_us11.py), vps.md runbook (T459), gates + traceability (T460/T461), and the VPS
deployment group (T462 benchmark + T463 update + T464 smoke + T468 evidence + T469 team notice;
STOP 2 before group (g)).

**Note (2026-12-13)**: the US6 regeneration (37 tasks, about 85 h instead of 41 h) adds the
household-audit rebuild in migration 0008, the written-callback and redelivery until
acknowledged, the in-transaction deactivation step for revoke and removal, grants in the device
read model, the expiry job, retention and the purge eraser, the property and latency tests, the
smoke script and the VPS deployment group; `child_requests` moves to User Story 10.

**Note (2026-12-11)**: the US5 regeneration (31 tasks, about 66 h instead of 36 h) adds the
encrypted subject with its blind index, the no-content tests including the crash path, the rate
limits and nginx location, the retention job for events, the device-purge fix (R-68), the perf
test, the smoke script and the VPS deployment groups; T147 (tombstones, 2 h) moves to US8 as
migration 0009 (4 h).

**Note (2026-12-10)**: the US4 regeneration (26 tasks, about 75 h instead of 29 h) adds input
validation for IP literals, the curated dataset with its gate test and owner review, migration
0006 with the dataset-change propagation (migrations only; User Story 12 deferred) and its
frozen-copy pins, category expansion
with the 1 MiB / 1 s limits and the populated-categories vector, the simulated agent's
precedence evaluator, the exemption views, restart delivery and load, and the VPS deployment
group.

### Milestones under option A

| Milestone | Definition | Cumulative effort | Week at 35 h |
|---|---|---|---|
| **Academic delivery** | The interim increment shown at the course deadline: Contract Pack v1 (C0), Foundational (M0), staging safeguards (T257), **US1 complete (M1a)**, and US2 in progress through T089 (devices domain; about 55 % of US2). Adding T257 moved T090 – T091 (devices infrastructure and enrollment use cases) past this point (**accepted by the project owner on 2026-11-29**) | 245 h | **7** |
| M1 | US2 complete (enrollment, tokens, revocation, simulated-agent REST) | 270 h | 7.7 |
| M-S | Integrated skeleton | 329 h | 9.4 |
| M2 (MVP) | US3 complete, including WebSocket push | 355 h | 10.1 |
| **Full backend implementation** | All mandatory tasks except the external execution in T255 | 662 h | **18.9** |
| **Final release readiness** | The above, plus `--mode release` green and the external validations (T017 sign-off, T250 frontend compatibility, T255 real agent) executed | 668 h plus external availability | **19.1 or later** (≈ week 20) |

### Week-by-week (35 h/week)

| Weeks | Work (ID order) |
|---|---|
| 1 | Setup and Contract Pack v1 (T001 – T017) |
| 2 – 4 | Foundational (T018 – T054), reaching M0 at about week 4.2 |
| 5 – 6 | T257, then US1 (T055 – T077), reaching M1a at about week 6.1 |
| 7 | US2 through about T089: **academic delivery** |
| 8 | US2 finished (M1); US3 starts |
| 9 – 10 | US3: M-S at about week 9.4, M2 (MVP) at about week 10.1 |
| 11 – 17 | US4 – US12 (M3 at about week 13.2, M4 at about week 14.9, M5 at about week 17.3) |
| 18 – 20 | Final phase and release readiness (external items PENDING until available) |

### Remaining schedule risks

- SQLite contention under load (T247).
- DST and time-zone bugs (T157, T214).
- External availability for T017, T250, and T255.
- Debugging effort on the WebSocket path (T122, T165).
- Calendar risk: the extended timeline runs past the academic term, so the academic milestone must
  be presented explicitly as an interim increment.

## Integration and Contract-Validation Checkpoints

| Checkpoint | After | Backend validation | External status |
|---|---|---|---|
| C0 Contract Pack v1 | T017 (week 1) | Examples and vectors validated (T013) | Agent, Dashboard, and Tray sign-off: **PENDING** |
| C1 REST contract baseline | T077 | Schema harness T051, authorization matrix T055, US1 contracts | — |
| C2 Agent identity (REST) | T097 | Enroll, rotate, revoke, wipe with the simulated agent | — |
| CS Integrated skeleton M-S | T117 | Login → child → enroll → REST heartbeat → signed policy | First agent-team integration attempt: **PENDING** |
| C3 Policy sync and WebSocket | T127 | Signature, anti-rollback, heartbeat, offline sync; simulated latency recorded | Golden vectors shared with the agent team: **PENDING** |
| C4 Events and commands | T170 | Idempotency, partial batches, command lifecycle, duplicates, restart; simulated latency recorded | — |
| C5 Privacy | T196, T423 | Deletion sync, offline confirmation, journal, restore replay, too-old refusal | — |
| C6 Full contract regression | T240 | Every OpenAPI operation; WebSocket and sync protocol suites | Dashboard and Tray compatibility (T250): **PENDING** |
| C7 Real agent | T255 | — | SC-003, SC-004, pinning, offline exemptions: **PENDING until VM and agent build are available** |

Simulated-agent results never close C7.

---

## Requirement Traceability Matrix

Format: requirement → implementation tasks / verification tasks. For FR-089 – FR-100 and SC-015 – SC-019, "final tests" lists the passing test files tagged with the requirement at the US3 close; for FR-029 – FR-038, FR-101 – FR-110, SC-012 and SC-020 – SC-023, at the US4 close (paths under `tests/`; `perf/` files run with `-m perf`).

### Functional requirements

| FR | Implementation | Verification |
|---|---|---|
| FR-001 | T069, T070 | T056, T057 |
| FR-002 | T067 | T060, T056 |
| FR-003 | T067, T069, T259 | T060, T056, T258 |
| FR-004 | T040, T069, T091, T092 | T063, T079, T083, T271 |
| FR-005 | T069, T261, T262 | T062, T260 |
| FR-006 | T069, T270 | T062, T269 |
| FR-006a | T262, T270 | T269, T062 |
| FR-007 | T039, T070 | T063, T057 |
| FR-008 | T039, T070, T094, T208 | T055, T025, T205, T428; US10 final tests: `acceptance/test_q15_requests.py`, `security/test_authz_matrix.py`, `security/test_child_view_boundaries.py`, `security/test_child_view_tokens.py` |
| FR-009 | T073, T074, T090 | T064, T055 |
| FR-010 | T069, T070, T071, T272; disable and re-enable with US12: T226 | T058, T063, T056, T271, T272; T220 |
| FR-011 | T092, T091, T094, T333, T208 | T085, T205, T332, T428; US10 final tests: `acceptance/test_q15_requests.py`, `security/test_child_view_boundaries.py`, `security/test_child_view_tokens.py` |
| FR-012 | T074, T075 | T059, T056 |
| FR-013 | T072, T074 | T061, T059 |
| FR-014 | T093, T094 | T080, T078, T288, T292 |
| FR-015 | T110, T112 | T099, T098 |
| FR-016 | T089, T091 | T079, T081 |
| FR-016a | T283, T289, T295 | T284, T292 |
| FR-017 | T089 | T081, T078 |
| FR-018 | T091 | T082, T078 |
| FR-019 | T091, T289 | T079, T078, T284, T292 |
| FR-020 | T092, T289 | T083, T084, T286, T292 |
| FR-021 | T093, T289 | T080, T119, T285, T288, T292 |
| FR-021a | T289, T236 | T288, T235 |
| FR-022 | T093, T095, T122, T289 | T083, T086, T119, T286, T292 |
| FR-022a | T283, T289, T307, T308 | T287, T292, T306 |
| FR-023 | T108 | T102, T098 |
| FR-024 | T108 | T102, T309 |
| FR-025 | T108 | T103 |
| FR-026 | T108, T110 | T099, T102 |
| FR-027 | T115, T318, T200 | T105, T316, T198 |
| FR-028 | T115, T200 | T105, T197 |
| FR-029 | T136, T341 | T130, T131, T128; final tests: `acceptance/test_q08_rules_exemptions.py`, `unit/policies/test_app_rules.py`, `unit/policies/test_effective_policy.py`, `unit/policies/test_validator.py` |
| FR-030 | T136 | T130, T131; final tests: `acceptance/test_q08_rules_exemptions.py`, `unit/policies/test_app_rules.py`, `unit/policies/test_validator.py` |
| FR-031 | T138 | T130, T342; final tests: `acceptance/test_q08_rules_exemptions.py`, `api/policies/test_policy_view_exemptions.py`, `unit/policies/test_effective_policy.py`, `unit/policies/test_validator.py` |
| FR-032 | T136, T137 | T130, T131, T128; final tests: `acceptance/test_q08_rules_exemptions.py`, `unit/policies/test_domain_rules.py`, `unit/policies/test_effective_policy.py`, `unit/policies/test_validator.py` |
| FR-033 | T134, T137 | T129, T339; final tests: `acceptance/test_q08b_q08c_dataset_release.py`, `api/classification/test_categories_and_lookup.py`, `unit/classification/test_registrable_domain.py` |
| FR-034 | T113, T137 | T130; final tests: `api/policies/test_publish_and_override.py`, `integration/platform/test_migration_0005_backfill.py`, `unit/policies/test_default_profile.py` |
| FR-035 | T334, T135 | T133, T335; final tests: `acceptance/test_q08b_q08c_dataset_release.py`, `api/classification/test_categories_and_lookup.py`, `integration/classification/test_reader.py`, `integration/platform/test_schema_at_head.py`, `unit/classification/test_dataset_file.py`, `unit/classification/test_registrable_domain.py` |
| FR-036 | T137 | T130, T128; final tests: `acceptance/test_q08_rules_exemptions.py`, `api/policies/test_publish_and_override.py`, `unit/policies/test_default_profile.py`, `unit/policies/test_effective_policy.py` |
| FR-037 | T138 | T130, T342; final tests: `acceptance/test_q08_rules_exemptions.py`, `api/policies/test_policy_view_exemptions.py`, `unit/policies/test_effective_policy.py`, `unit/policies/test_validator.py` |
| FR-038 | T108, T136, T137, T139, T341 | T130, T132, T103, T241; final tests: `acceptance/test_q08_rules_exemptions.py`, `api/policies/test_publish_and_override.py`, `integration/platform/test_migration_0005.py`, `property/test_exemptions_never_blocked.py`, `sim_agent/test_precedence.py`, `unit/classification/test_dataset_file.py`, `unit/policies/test_validator.py` |
| FR-039 | T109, T110 | T103, T322, T098 |
| FR-040 | T108, T109, T314 | T101, T103, T313 |
| FR-041 | T110 | T104, T099 |
| FR-042 | T110, T114 | T103, T322, T098 |
| FR-043 | T116, T123 | T315, T120, T321 |
| FR-044 | T314 | T100, T055 |
| FR-045 | T115, T199 | T198 |
| FR-046 | T199 | T198, T197 |
| FR-047 | T199 | T198 |
| FR-048 | T149, T150 | T142, T143; final tests: `acceptance/test_q09_events.py`, `integration/platform/test_migration_0007.py`, `unit/activity/test_event_validator.py` |
| FR-049 | T149 | T142; final tests: `acceptance/test_q09_events.py`, `unit/activity/test_event_validator.py` |
| FR-050 | T149 | T142, T140; final tests: `acceptance/test_q09_events.py`, `unit/activity/test_event_validator.py`, `unit/activity/test_subject_name_rules.py`, `sim_agent/test_vps_smoke_us5.py` |
| FR-051 | T148, T149, T150 | T142, T353, T351; final tests: `acceptance/test_q09_events.py`, `integration/policies/test_policy_membership.py`, `security/test_authz_matrix.py`, `unit/activity/test_event_validator.py` |
| FR-052 | T150 | T144, T362; final tests: `acceptance/test_q09_events.py`, `integration/activity/test_idempotency.py`, `integration/platform/test_migration_0007.py`, `perf/test_event_batches.py`, `property/test_event_dedup.py`, `sim_agent/test_event_sync.py`, `sim_agent/test_vps_smoke_us5.py` |
| FR-053 | T150, T151 | T145, T141; final tests: `acceptance/test_q09_events.py`, `integration/activity/test_ingestion_rules.py` |
| FR-053a | T150, T151 | T145, T141; final tests: `acceptance/test_q09_events.py`, `api/device/test_event_batches.py`, `integration/activity/test_ingestion_rules.py`, `sim_agent/test_event_sync.py`, `sim_agent/test_vps_smoke_us5.py` |
| FR-054 | T150 | T145, T354; final tests: `acceptance/test_q09_events.py`, `integration/activity/test_ingestion_rules.py`, `integration/platform/test_db_uow.py` |
| FR-055 | T033, T149, T146 | T143, T352, T246; final tests: `acceptance/test_q09_events.py`, `integration/platform/test_migration_0007.py`, `privacy/test_prohibited_fields_and_schema.py`, `unit/activity/test_event_validator.py`, `unit/platform/test_log_privacy.py`, `unit/platform/test_logging_redaction.py` |
| FR-056 | T163, T164 | T155, T154, T369; US6 final tests: `acceptance/test_q10_q11_commands.py`, `api/commands/test_issue_and_status.py`, `integration/commands/test_issue_command.py`, `unit/platform/test_web_primitives.py` |
| FR-057 | T161, T162, T163 | T157, T370, T371; US6 final tests: `acceptance/test_q10_q11_commands.py`, `api/commands/test_issue_and_status.py`, `integration/platform/test_migration_0008.py`, `integration/platform/test_schema_at_head.py` |
| FR-058 | T377, T165 | T158, T376, T375; US6 final tests: `acceptance/test_q10_q11_commands.py`, `ws/test_revocation_closes_socket.py`, `ws/test_ws_handshake.py` |
| FR-059 | T162, T374 | T157, T156; US6 final tests: `acceptance/test_q10_q11_commands.py`, `api/commands/test_issue_and_status.py`, `api/device/test_command_ack_result.py`, `integration/commands/test_issue_command.py`, `integration/device_gateway/test_heartbeat_redelivery.py`, `property/test_command_lifecycle.py`, `sim_agent/test_commands.py`, `unit/commands/test_command_domain.py`, `ws/test_command_delivery.py` |
| FR-060 | T163, T374, T165, T168 | T169, T156, T376, T383; US6 final tests: `acceptance/test_q10_q11_commands.py`, `api/device/test_command_ack_result.py`, `integration/device_gateway/test_heartbeat_redelivery.py`, `property/test_command_lifecycle.py`, `sim_agent/test_commands.py` |
| FR-061 | T163, T165 | T159, T243; US6 final tests: `acceptance/test_q10_q11_commands.py` |
| FR-062 | T162, T378 | T157, T159; US6 final tests: `acceptance/test_q10_q11_commands.py`, `api/commands/test_issue_and_status.py`, `api/device/test_command_ack_result.py`, `integration/commands/test_restart_and_expiry.py`, `integration/device_gateway/test_heartbeat_redelivery.py`, `property/test_command_lifecycle.py`, `unit/commands/test_command_domain.py`, `unit/device_gateway/test_registry_written_callback.py`, `ws/test_command_delivery.py` |
| FR-063 | T207, T208, T470 | T202, T434, T201; US10 final tests: `acceptance/test_q15_requests.py`, `api/child_requests/test_submit.py`, `integration/platform/test_migration_0010.py`, `integration/platform/test_schema_at_head.py`, `sim_agent/test_agent_requests.py`, `sim_agent/test_vps_smoke_us10.py`, `unit/child_requests/test_request.py`; `BLOCKED_APP` (T470): `integration/platform/test_migration_0011.py`, `api/child_requests/test_decisions.py` |
| FR-064 | T431, T432, T207 | T429, T206, T201; US10 final tests: `acceptance/test_q15_requests.py`, `api/child_requests/test_submit.py`, `integration/platform/test_migration_0010.py`, `integration/platform/test_schema_at_head.py`, `unit/child_requests/test_request.py` |
| FR-064a | T211, T437 | T210, T204, T201; US10 final tests: `acceptance/test_q15_requests.py`, `api/child_requests/test_decisions.py`, `integration/child_requests/test_request_expiry.py`, `unit/child_requests/test_request.py` |
| FR-065 | T436, T437 | T435, T204, T203, T201; US10 final tests: `acceptance/test_q15_requests.py`, `api/child_requests/test_decisions.py`, `api/commands/test_issue_and_status.py`, `concurrency/test_approve_race.py`, `integration/commands/test_issue_in.py`, `integration/commands/test_restart_and_expiry.py`, `integration/platform/test_migration_0010.py`, `integration/platform/test_schema_at_head.py`, `sim_agent/test_agent_requests.py`, `sim_agent/test_vps_smoke_us10.py`, `unit/child_requests/test_request.py`, `unit/commands/test_command_domain.py` |
| FR-066 | T437 | T203, T201; US10 final tests: `acceptance/test_q15_requests.py`, `api/child_requests/test_decisions.py`, `api/child_requests/test_reads.py`, `integration/platform/test_migration_0010.py`, `sim_agent/test_vps_smoke_us10.py` |
| FR-067 | T208 | T434, T201; US10 final tests: `acceptance/test_q15_requests.py`, `api/child_requests/test_reads.py`, `sim_agent/test_agent_requests.py`, `sim_agent/test_vps_smoke_us10.py` |
| FR-068 | T216, T217, T455 | T214, T212; US11 final tests: `acceptance/test_q16_reports.py`, `integration/reporting/test_golden_reports.py` |
| FR-069 | T217 | T213; US11 final tests: `api/reporting/test_report_contracts.py` |
| FR-070 | T216 | T214; US11 final tests: `integration/reporting/test_golden_reports.py` |
| FR-071 | T216, T455 | T214; US11 final tests: `integration/reporting/test_golden_reports.py` |
| FR-072 | T217 | T215; T453 re-tag: `security/test_child_view_tokens.py`, `security/test_child_view_boundaries.py`; US11 final tests: `api/reporting/test_parent_child_equivalence.py`, `acceptance/test_q16_reports.py` |
| FR-138 | T216 | T214; US11 final tests: `integration/reporting/test_golden_reports.py`, `acceptance/test_q16_reports.py` |
| FR-139 | T454, T216 | T214 (TZ-change edge case); US11 final tests: `integration/reporting/test_golden_reports.py` |
| FR-140 | T455, T216 | T214; US11 final tests: `integration/reporting/test_golden_reports.py` |
| FR-141 | T217 | T456; US11 final tests: `security/test_report_no_writes.py` |
| FR-142 | T217 | T213, T465; T453 re-tag: `security/test_household_isolation.py`, `security/test_authz_matrix.py`; US11 final tests: `api/reporting/test_report_contracts.py`, `acceptance/test_q16_reports.py` |
| FR-073 | T045, T110, T113 (T234, the administrator part, deferred) | T027, T104, T106 (T233 deferred); US7 final tests: `acceptance/test_q12_audit.py`, `integration/audit/test_policy_audit.py` |
| FR-073a | T261, T264, T272 | T263, T272 |
| FR-074 | T044, T297, T307 | T027, T297, T304, T171, T390; US7 final tests: `acceptance/test_q12_audit.py` (US7.6), `integration/audit/test_audit_verify_cli.py`, `integration/audit/test_no_job_deletes_policy_audit.py` |
| FR-075 | T333, T174, T234 (admin part deferred) | T332, T172, T391, T171, T233 (deferred); US7 final tests: `api/audit/test_history_visibility.py`, `api/policies/test_child_view_policy_minimal.py`, `acceptance/test_q05_q07_policies.py`, `acceptance/test_q12_audit.py` |
| FR-076 | T045, T069, T395 | T062, T171, T394; US7 final tests: `integration/devices/test_revoke_security_events.py`, `security/test_device_tokens.py`, `acceptance/test_q01_q02_accounts.py`, `privacy/test_security_event_sentinels.py` |
| FR-076a | T175 | T173, T396; US7 final tests: `integration/audit/test_no_job_deletes_policy_audit.py`, `acceptance/test_q12_audit.py` (US7.10) |
| FR-122 | T174, T393 | T172, T392, T171; US7 final tests: `api/audit/test_history_visibility.py`, `integration/devices/test_child_has_device.py`, `acceptance/test_q12_audit.py` |
| FR-123 | T174 | T172, T391, T171; US7 final tests: `api/audit/test_history_visibility.py`, `api/policies/test_child_view_policy_minimal.py`, `acceptance/test_q05_q07_policies.py`, `acceptance/test_q12_audit.py` |
| FR-124 | T395 (and the US1, US2, US6 writers) | T394, T171, T397; US7 final tests: `integration/devices/test_revoke_security_events.py`, `security/test_device_tokens.py`, `api/device/test_command_ack_result.py`, `privacy/test_security_event_sentinels.py`, `acceptance/test_q12_audit.py` |
| FR-125 | T175 | T173, T396, T171; US7 final tests: `integration/audit/test_security_retention.py`, `integration/audit/test_no_job_deletes_policy_audit.py`, `acceptance/test_q12_audit.py` |
| FR-077 | T033, T045 | T062, T246, T397; US7 final tests: `privacy/test_security_event_sentinels.py` |
| FR-078 | T167, T190, T209, T232 (admin part, deferred with US12), T236, T359 (US5 events), T361 (US5 purge) | T180, T160, T225, T235, T358, T360; US5 final tests: `acceptance/test_q09_events.py`, `integration/devices/test_purge_usage_and_events.py`, `privacy/test_retention_activity.py`; US6 final tests (commands): `privacy/test_retention_operational.py`, `integration/devices/test_purge_commands.py`, `acceptance/test_q10_q11_commands.py`; US7: security events after 1 year are FR-125 (`integration/audit/test_security_retention.py`); the administrator audit part stays deferred to US12 with the admin chain verifier (R-84), regression `test_administrator_audit_records_stay_untouched_by_every_job`; US8 (2026-12-15): T190 (daily usage), T419 (`retention_privacy`) / T180 (`privacy/test_retention_privacy.py`, `privacy/test_retention_activity.py`) |
| FR-079 | T188, T189 | T178, T177; US8 final tests: `acceptance/test_q13_q19_privacy.py`, `api/privacy/test_activity_deletions.py`, `integration/privacy/test_privacy_deletions_job.py`, `integration/platform/test_migration_0009.py`, `unit/privacy/test_privacy_domain.py` |
| FR-079a | T267, T418 | T266, T415, T177; US8 final tests: `acceptance/test_us8_child_deletion.py`, `integration/privacy/test_child_deletion.py`, `integration/privacy/test_child_deletion_codes.py`, `integration/privacy/test_child_jobs.py`, `integration/devices/test_authenticate_device.py`, `sim_agent/test_deletion_instructions.py` |
| FR-080 | T188, T193, T412 | T178, T184, T411; US8 final tests: `api/privacy/test_activity_deletions.py`, `api/privacy/test_device_confirmations.py`, `ws/test_deletion_instructions.py`, `integration/privacy/test_privacy_deletions_job.py`, `sim_agent/test_deletion_instructions.py` |
| FR-081 | T188, T192, T193 | T184, T414, T416; US8 final tests: `api/privacy/test_device_confirmations.py`, `ws/test_deletion_instructions.py`, `acceptance/test_q13_q19_privacy.py` |
| FR-082 | T147, T150, T413, T191, T194 | T181, T183; US8 final tests: `privacy/test_no_restoration.py`, `unit/privacy/test_privacy_domain.py`, `acceptance/test_q13_q19_privacy.py` |
| FR-083 | T196, T441 | T185; US8 final tests: `privacy/test_privacy_md_covers_schema.py` |
| FR-126 | T188, T147 | T178, T409; US8 final tests: `api/privacy/test_activity_deletions.py`, `integration/platform/test_migration_0009.py` |
| FR-127 | T186, T191 | T179, T181; US8 final tests: `privacy/test_no_restoration.py`, `unit/privacy/test_privacy_domain.py`, `acceptance/test_q13_q19_privacy.py` |
| FR-128 | T188, T192, T193 | T178, T184, T414; US8 final tests: `api/privacy/test_device_confirmations.py`, `ws/test_deletion_instructions.py`, `integration/privacy/test_instruction_blocks_purge.py`, `integration/privacy/test_privacy_deletions_job.py` |
| FR-129 | T187, T194 | T182, T183; US8 final tests: `integration/privacy/test_deletion_journal.py`, `privacy/test_backup_restore_replay.py`, `integration/privacy/test_journal_status_cli.py`, `privacy/test_retention_privacy.py` |
| FR-130 | T267, T418 | T266, T415; US8 final tests: `integration/privacy/test_child_deletion.py`, `acceptance/test_us8_child_deletion.py`, `api/devices/test_device_list_and_purge.py` |
| FR-131 | T267, T418 | T266, T415; US8 final tests: `integration/privacy/test_child_deletion.py`, `acceptance/test_us8_child_deletion.py`, `integration/audit/test_household_audit.py` |
| FR-132 | T196, T441 | T185; US8 final tests: `privacy/test_privacy_md_covers_schema.py` |
| FR-133 | T207 | T202, T201; US10 final tests: `acceptance/test_q15_requests.py`, `api/child_requests/test_submit.py`, `unit/child_requests/test_request.py`, `unit/classification/test_registrable_domain.py` |
| FR-134 | T207 | T202, T201; US10 final tests: `acceptance/test_q15_requests.py`, `api/child_requests/test_decisions.py`, `api/child_requests/test_submit.py`, `integration/platform/test_migration_0010.py`, `unit/child_requests/test_request.py` |
| FR-135 | T431, T437 | T429, T203, T201; US10 final tests: `acceptance/test_q15_requests.py`, `api/child_requests/test_reads.py`, `integration/platform/test_migration_0010.py`, `integration/platform/test_schema_at_head.py` |
| FR-136 | T211 | T210, T201; US10 final tests: `acceptance/test_q15_requests.py`, `integration/child_requests/test_request_expiry.py` |
| FR-137 | T440 | T439, T201; US10 final tests: `acceptance/test_q15_requests.py`, `integration/child_requests/test_request_blocks_purge.py`, `integration/privacy/test_child_deletion_requests.py`, `privacy/test_retention_operational.py` |
| FR-084 (deferred with US12, out of v1; provisioning delivered by T069) | T069, T229, T230 | T058, T221 |
| FR-085 | T039 (T231 deferred) | T055 (T224 deferred) |
| FR-086 | T049 | T046 |
| FR-087 (deferred with US12, out of v1) | T226 | T220, T219 |
| FR-088 (deferred with US12, out of v1) | T227, T228 | T222, T223 |
| FR-089 | T108, T113 | T309, T106, T098, T329; final tests: `acceptance/test_q05_q07_policies.py`, `integration/audit/test_audit_actor_ip.py`, `sim_agent/test_vps_smoke_us3.py`, `unit/policies/test_default_profile.py` |
| FR-090 | T311 | T310, T330; final tests: `acceptance/test_q05_q07_policies.py`, `acceptance/test_q05b_backfill.py`, `integration/platform/test_migration_0005.py`, `integration/platform/test_migration_0005_backfill.py` |
| FR-091 | T110 | T099; final tests: `acceptance/test_q05_q07_policies.py` |
| FR-092 | T110, T112 | T099; final tests: `acceptance/test_q05_q07_policies.py` |
| FR-093 | T115, T116, T318 | T105, T315, T316, T329; final tests: `acceptance/test_q05_q07_policies.py`, `api/device/test_heartbeat.py`, `api/devices/test_device_connectivity.py`, `integration/devices/test_daily_usage.py`, `sim_agent/test_vps_smoke_us3.py`, `ws/test_heartbeat_and_policy_push.py` |
| FR-094 | T115, T116 | T105, T315; final tests: `acceptance/test_q05_q07_policies.py`, `api/device/test_heartbeat.py`, `integration/devices/test_daily_usage.py` |
| FR-095 | T116, T319 | T315, T317; final tests: `acceptance/test_q05_q07_policies.py`, `api/device/test_heartbeat.py`, `sim_agent/test_usage_422_recovery.py` |
| FR-096 | T108, T117 | T103, T125; final tests: `acceptance/test_q05_q07_policies.py`, `sim_agent/test_policy_integrity.py`, `sim_agent/test_policy_sync.py`, `unit/policies/test_effective_policy.py` |
| FR-097 | T109, T110, T323 | T103, T322, T099; final tests: `acceptance/test_q05_q07_policies.py`, `api/policies/test_time_zone_change.py`, `integration/policies/test_policy_infrastructure.py`, `property/test_effective_revision_monotonic.py`, `unit/policies/test_effective_policy.py` |
| FR-098 | T110, T116, T123 | T120, T320, T127, T321, T329; final tests: `acceptance/test_q05_q07_policies.py`, `concurrency/test_publish_vs_revoke.py`, `sim_agent/test_agent_websocket.py`, `sim_agent/test_vps_smoke_us3.py`, `ws/test_heartbeat_and_policy_push.py` |
| FR-099 | T121, T122, T328 | T118, T119, T327, T329; final tests: `acceptance/test_q05_q07_policies.py`, `integration/platform/test_nginx_config.py`, `sim_agent/test_agent_websocket.py`, `sim_agent/test_vps_smoke_us3.py`, `ws/test_revocation_closes_socket.py`, `ws/test_ws_handshake.py` |
| FR-100 | T107, T110, T307, T311 | T312, T099, T305, T310, T327; final tests: `acceptance/test_q05_q07_policies.py`, `architecture/test_refresh_reuse_audit_context.py`, `architecture/test_system_actor_not_request_triggered.py`, `integration/audit/test_audit_origin_and_policy_chain.py`, `integration/audit/test_policy_audit.py`, `integration/platform/test_migration_0005.py`, `integration/platform/test_migration_0005_backfill.py`, `integration/platform/test_nginx_config.py`, `unit/platform/test_request_context.py`, `unit/shared/test_audit_context.py` |
| FR-101 | T136 | T131, T130, T128; final tests: `acceptance/test_q08_rules_exemptions.py`, `unit/policies/test_app_rules.py` |
| FR-102 | T136 | T131, T130, T128; final tests: `acceptance/test_q08_rules_exemptions.py`, `unit/policies/test_domain_rules.py` |
| FR-103 | T334, T135 | T133, T335; final tests: `acceptance/test_q08b_q08c_dataset_release.py`, `unit/classification/test_dataset_file.py` |
| FR-104 | T334, T135 | T133, T335, T336, T348; final tests: `acceptance/test_q08b_q08c_dataset_release.py`, `integration/platform/test_migration_0006.py`, `integration/platform/test_migration_0006_frozen.py`, `unit/classification/test_dataset_file.py` |
| FR-105 | T137 | T339, T128; final tests: `acceptance/test_q08_rules_exemptions.py`, `acceptance/test_q08b_q08c_dataset_release.py`, `api/policies/test_device_policy_categories.py`, `unit/policies/test_effective_policy.py` |
| FR-106 | T137 | T339, T340; final tests: `acceptance/test_q08_rules_exemptions.py`, `api/policies/test_device_policy_categories.py`, `perf/test_policy_compile_time.py`, `unit/policies/test_document_size.py`, `unit/policies/test_effective_policy.py` |
| FR-107 | T135 | T335, T336, T343, T348; final tests: `acceptance/test_q08b_q08c_dataset_release.py`, `integration/platform/test_migration_0006.py`, `integration/platform/test_migration_0006_frozen.py`, `perf/test_restart_herd.py`, `sim_agent/test_dataset_update_restart.py` |
| FR-108 | T341 | T132, T128; final tests: `acceptance/test_q08_rules_exemptions.py`, `property/test_exemptions_never_blocked.py`, `sim_agent/test_precedence.py` |
| FR-109 | T341 | T131, T132; final tests: `acceptance/test_q08_rules_exemptions.py`, `sim_agent/test_precedence.py`, `unit/policies/test_app_rules.py` |
| FR-110 | T138 | T342, T128; final tests: `acceptance/test_q08_rules_exemptions.py`, `api/policies/test_policy_view_exemptions.py` |
| FR-111 | T151, T357 | T143, T351; final tests: `acceptance/test_q09_events.py`, `privacy/test_prohibited_fields_and_schema.py`, `unit/activity/test_event_validator.py` |
| FR-112 | T146, T150 | T145, T352, T351; final tests: `acceptance/test_q09_events.py`, `integration/activity/test_ingestion_rules.py`, `integration/platform/test_migration_0007.py`, `perf/test_event_batches.py`, `unit/platform/test_security_primitives.py` |
| FR-113 | T150 | T354, T351; final tests: `acceptance/test_q09_events.py`, `api/device/test_heartbeat.py`, `integration/activity/test_revoke_race_and_isolation.py` |
| FR-114 | T151, T356 | T141, T355, T366; final tests: `acceptance/test_q09_events.py`, `api/device/test_event_batches.py`, `integration/platform/test_nginx_config.py`, `unit/platform/test_web_primitives.py`, `sim_agent/test_vps_smoke_us5.py` |
| FR-115 | T162, T163, T165 | T157, T371, T158; US6 final tests: `acceptance/test_q10_q11_commands.py`, `api/commands/test_issue_and_status.py`, `integration/commands/test_issue_command.py`, `unit/commands/test_command_domain.py`, `ws/test_command_delivery.py` |
| FR-116 | T168 (simulated agent; enforcement is the agent's) | T169, T154; US6 final tests: `acceptance/test_q10_q11_commands.py`, `sim_agent/test_precedence.py` |
| FR-117 | T382, T168 | T381, T169; US6 final tests: `acceptance/test_q10_q11_commands.py`, `integration/devices/test_remaining_with_grants.py`, `sim_agent/test_commands.py`, `unit/commands/test_command_domain.py` |
| FR-118 | T164, T372 | T155, T371; US6 final tests: `acceptance/test_q10_q11_commands.py`, `api/commands/test_issue_and_status.py`, `sim_agent/test_commands.py`, `unit/platform/test_ratelimit_jobs.py` |
| FR-119 | T380, T166 | T379; US6 final tests: `acceptance/test_q10_q11_commands.py`, `integration/commands/test_revoke_closes_commands.py` |
| FR-120 | T162, T374, T165 | T157, T156, T383; US6 final tests: `acceptance/test_q10_q11_commands.py`, `api/device/test_command_ack_result.py`, `integration/commands/test_restart_and_expiry.py`, `unit/commands/test_command_domain.py` |
| FR-121 | T163, T164, T165 | T155, T371, T158; US6 final tests: `acceptance/test_q10_q11_commands.py`, `api/commands/test_issue_and_status.py`, `integration/audit/test_audit_actor_ip.py`, `integration/commands/test_issue_command.py`, `integration/platform/test_migration_0008.py`, `unit/platform/test_request_context.py`, `ws/test_command_delivery.py` |
### Non-functional requirements

| NFR | Implementation | Verification |
|---|---|---|
| NFR-001 | T043, T047 | T028 |
| NFR-002 | Documented in contracts/agent-sync-protocol.md §2 and T253 | T255 (**PENDING**) |
| NFR-003 | T032, T068, T048, T238 | T019, T065, T029, T237, T271 |
| NFR-004 | T038 | T023, T064 |
| NFR-005 | T033 | T020, T246 |
| NFR-006 | (no egress code) | T245 |
| NFR-007 | T174, T217 | T215, T055 |
| NFR-008 | T096, T152, T168 | T244 |
| NFR-009 | T163, T165, T188 | T159, T243 |
| NFR-010 | T036, T045 | T021, T104, T204 |
| NFR-011 | T116, T123 | T127, T321, T255 (**PENDING**) |
| NFR-012 | T165 | T170, T387, T255 (**PENDING**) |
| NFR-013 | T038, T151 | T023, T141, T247 |
| NFR-014 | T054 | T248, T256 |
| NFR-015 | T012, T251, T252 | T256 |
| NFR-016 | T038, T074, T091, T163, T188, T207 | T084, T242 |

### Success criteria

| SC | Verification |
|---|---|
| SC-001 | T064, T055 |
| SC-002 | (a) T078, T082; (b) external, PENDING with the client applications |
| SC-003 | T127 (simulated), T255 (**PENDING**) |
| SC-004 | T170 (simulated: server plus transport, instant execution), T387 (VPS smoke), T255 (**PENDING**); US6 final tests: `acceptance/test_q10_q11_commands.py`, `perf/test_command_latency.py` |
| SC-005 | T144, T362 (superseded for events by SC-024); final tests: `integration/activity/test_idempotency.py`, `sim_agent/test_event_sync.py` |
| SC-006 | T215 |
| SC-007 | T104, T312, T171 |
| SC-008 | T180; US8 final tests: `privacy/test_retention_activity.py` (tag added in US8), `privacy/test_retention_privacy.py` |
| SC-008a | T173 |
| SC-030 | T174 / T172, T171 (`api/audit/test_history_visibility.py`, `acceptance/test_q12_audit.py`) |
| SC-031 | T175 / T173, T396, T171 (`integration/audit/test_security_retention.py`, `integration/audit/test_no_job_deletes_policy_audit.py`) |
| SC-032 | T395 / T397 (`privacy/test_security_event_sentinels.py`, `acceptance/test_q12_audit.py`) |
| SC-009 | T181, T183; US8 final tests: `privacy/test_no_restoration.py` (tag added in US8), `privacy/test_backup_restore_replay.py` |
| SC-033 | T194, T191, T413 / T183, T181; US8 final tests: `privacy/test_backup_restore_replay.py`, `integration/privacy/test_deletion_journal.py`, `acceptance/test_q13_q19_privacy.py` |
| SC-034 | T193 / T184, T414, T423; US8 final tests: `acceptance/test_q13_q19_privacy.py`, `sim_agent/test_deletion_instructions.py`; the VPS part with T423 |
| SC-035 | T267 / T266; US8 final tests: `integration/privacy/test_child_deletion.py` |
| SC-036 | T196 / T185; US8 final tests: `privacy/test_privacy_md_covers_schema.py` |
| SC-037 | T437 / T203, T204, T201; US10 final tests: `acceptance/test_q15_requests.py`, `concurrency/test_approve_race.py` |
| SC-038 | T437, T208 / T203, T434, T201; US10 final tests: `acceptance/test_q15_requests.py`, `sim_agent/test_vps_smoke_us10.py` |
| SC-039 | T440 / T439, T201; US10 final tests: `acceptance/test_q15_requests.py`, `integration/privacy/test_child_deletion_requests.py`, `privacy/test_retention_operational.py` |
| SC-040 | T218 (dev machine ≤ 500 ms), T462 and T464 (VPS ≤ 1 s); US11 final tests: `perf/test_report_queries.py` |
| SC-041 | T217 / T215; US11 final tests: `api/reporting/test_parent_child_equivalence.py`, `sim_agent/test_vps_smoke_us11.py` |
| SC-042 | T217 / T456; US11 final tests: `security/test_report_no_writes.py` |
| SC-010 | T143; final tests: `acceptance/test_q09_events.py`, `privacy/test_prohibited_fields_and_schema.py`, `security/test_household_isolation.py` |
| SC-011 | T201, T204, T449; US10 final tests: `concurrency/test_approve_race.py`, `sim_agent/test_vps_smoke_us10.py`; the VPS part with T452 |
| SC-012 | T132, T139, T241; final tests: `acceptance/test_q08_rules_exemptions.py`, `property/test_exemptions_never_blocked.py`, `sim_agent/test_precedence.py` |
| SC-013 | T054, T248 |
| SC-014 (deferred with US12, out of v1) | T222 |
| SC-015 | T127 (WebSocket path), T321 (heartbeat-only path); final tests: `acceptance/test_q05_q07_policies.py`, `perf/test_policy_propagation.py`, `perf/test_policy_propagation_heartbeat.py` |
| SC-016 | T313, T100; final tests: `acceptance/test_q05_q07_policies.py` |
| SC-017 | T310, T303, T330 (VPS copy); final tests: `acceptance/test_q05b_backfill.py`, `integration/audit/test_audit_origin_and_policy_chain.py`, `integration/audit/test_audit_verify_cli.py`, `integration/audit/test_policy_audit.py`, `integration/platform/test_migration_0005_backfill.py` |
| SC-018 | T322, T103, T313; final tests: `acceptance/test_q05_q07_policies.py`, `property/test_effective_revision_monotonic.py` |
| SC-019 | T119, T320; final tests: `acceptance/test_q05_q07_policies.py`, `concurrency/test_publish_vs_revoke.py`, `ws/test_revocation_closes_socket.py` |
| SC-020 | T133, T335, T348; final tests: `acceptance/test_q08b_q08c_dataset_release.py`, `integration/platform/test_migration_0006.py`, `integration/platform/test_migration_0006_frozen.py`, `integration/platform/test_schema_at_head.py`, `unit/classification/test_dataset_file.py` |
| SC-021 | T340, T339; final tests: `acceptance/test_q08_rules_exemptions.py`, `perf/test_policy_compile_time.py`, `unit/policies/test_document_size.py` |
| SC-022 | T335, T343, T344, T348; final tests: `acceptance/test_q08b_q08c_dataset_release.py`, `integration/platform/test_migration_0006.py`, `perf/test_restart_herd.py`, `sim_agent/test_dataset_update_restart.py` |
| SC-023 | T132; final tests: `acceptance/test_q08_rules_exemptions.py`, `property/test_exemptions_never_blocked.py`, `sim_agent/test_precedence.py` |
| SC-024 | T150 | T144, T362, T153; final tests: `acceptance/test_q09_events.py`, `integration/activity/test_idempotency.py`, `perf/test_event_batches.py`, `property/test_event_dedup.py`, `sim_agent/test_event_sync.py` |
| SC-025 | T357 | T143, T366; final tests: `acceptance/test_q09_events.py`, `privacy/test_prohibited_fields_and_schema.py`, `sim_agent/test_vps_smoke_us5.py` |
| SC-026 | T150 | T354, T140; final tests: `acceptance/test_q09_events.py`, `integration/activity/test_revoke_race_and_isolation.py` |
| SC-027 | T383, T169, T376; US6 final tests: `acceptance/test_q10_q11_commands.py`, `property/test_command_lifecycle.py` |
| SC-028 | T159, T154; US6 final tests: `acceptance/test_q10_q11_commands.py`, `integration/commands/test_restart_and_expiry.py` |
| SC-029 | T159, T155; US6 final tests: `acceptance/test_q10_q11_commands.py`, `integration/commands/test_restart_and_expiry.py` |
### User stories, accepted decisions, and validation scenarios

| Item | Tasks |
|---|---|
| US1 – US12 | Phases 3 – 14 (acceptance tasks T056, T078, T098, T128, T140, T154, T171, T177, T197, T201, T212, T219) |
| G-1 (disable, enable, purge) | T226 – T228 / T219, T220, T222, T223 |
| G-2 (admin audit 365 d) | T232 / T225 (deferred with US12, 2026-12-13) |
| G-3 (90 d operational retention; independent tombstones) | T167, T190, T209, T359, T361, T147 / T160, T180, T358, T360 |
| G-4 (child-view IP redaction; **superseded** by Contract Pack v1.6.0: the child sees the IP) | T333, T174 / T332, T172, T391 |
| G-5 (heartbeat usage as screen-time source) | T115, T191, T455, T216 / T105, T181, T214 |
| G-7 (no migration for US11; covering index from 0007 sufficient) | (design decision, R-110) / T218, T466, T467, T462 (dev bench test + VPS bench gate) |
| G-6 (409 for an inactive device; request stays pending) | T437 / T203, T201 |
| R-02 single instance | T042 / T022 |
| R-31 durable idempotency (no admin or batch-level keys) | T038, T092 / T023, T058, T084, T141, T242 |
| R-33 acyclic modules and ports (D1, D2) | T003, T093, T122, T110, T111, T113, T134, T137, T166, T191, T192, T200, T227, T228, T236 / T053, T086, T248 |
| R-34 progressive gates (Q1) | T002, T008, T050, T054 / T077, T097, T248, T256 |
| R-35 Contract Pack v1 (I1, G3) | T014, T015, T016, T017 / T013, T103 |
| R-36 key management (G1) | T048, T238 / T029, T237 |
| R-37 JIT and integrated skeleton M-S | T055, T087, T121, T122 (placement) / T098 |
| R-38 / ADR-0021 Option A staging safeguards (STG-4, STG-6) | T257 / T257 (its tests are written first) |
| C1 audit actor and IP | T038, T044, T045, T113 / T023, T027, T106 |
| Constitution 1.1.0 (R-39): origin columns, refresh-reuse as DEVICE, SYSTEM never request-triggered | T107, T307, T308 / T303, T304, T305, T306 |
| US3.23 child-view policy and history (minimal) | T333 / T332, T098 |
| R-47 US3 deployment (nginx WebSocket location, rehearsal, smoke) | T328, T329, T330, T331 / T327 |
| G2 removed-device purge | T236 / T235 |
| P-1 (approved) dataset-change household audit | T234 / T233 |
| P-2 (approved) pending-request expiry | T211, T437 / T210, T204 |
| P-3 (approved, applied to openapi.yaml) structured x-authorization | contract / T055, T239 |
| P-4 (approved option A) schedule | Workload section / — |
| R-32 journal and restore (revised by R-93) | T187, T194, T417 / T182, T183, T254 |
| Q1 – Q21, Q17a | Q1 and Q2 T056; Q3 and Q4 T078; Q5, Q5a – Q5c, Q6 and Q7 T098; Q8 and Q8a – Q8d T128; Q9 T140; Q10 and Q11 T154; Q12 T171; Q13 and Q19 T177; Q14 T197; Q15 T201; Q16 T212; Q17, Q17a, and Q18 T219; Q20 T241; Q21 T242 |

**Coverage check**:

- No FR, NFR, SC, user story, decision, or scenario is unassigned.
- There are no duplicates. Requirements with several tasks are layered on purpose, for example
  FR-078's separate retention jobs.
- Contradictions: the 3-versus-1 developer conflict in plan.md is corrected (K1 resolved by the approved option A), and the data-model §6 migration order is aligned. The proposals P-1 – P-4 were approved, and their tasks are mandatory.

---

## Final Release Checklist

- [ ] Every non-external task is complete under the task-type Definition of Done.
- [ ] Every quality gate in quickstart §4 is green; coverage ≥ 80 %; traceability 100 %.
- [ ] Q1 – Q21 pass, with the simulated agent where applicable.
- [ ] The SC-003 and SC-004 **simulated** measurements are recorded and not presented as real-agent results.
- [ ] PRIVACY.md, SECURITY.md, README, ADRs, the protocol docs, and the database docs are current.
- [ ] Backup and restore drill recorded (T254).
- [ ] ASVS L1 review recorded and findings resolved or accepted (T249).
- [ ] **PENDING external**: T255 real-agent E2E and the T250 frontend compatibility check, listed with status and owner.
- [ ] No real children's devices or unauthorized computers were used.

## Notes

- Every implementation task cites its RED tests. Run those tests first and confirm they fail for
  the intended reason.
- Commit after each task or logical group, and stop at any checkpoint to validate the story on its
  own.
- Tasks that modify shared files (`tests/agent_sim/client.py`, `src/ogk/cli.py`,
  `src/ogk/modules/devices/application/revoke_remove.py`,
  `src/ogk/modules/devices/application/record_heartbeat.py`) are never marked [P] and run in ID
  order.

## Phase 15: Convergence

Added 2026-12-03 by `/speckit-converge` (User Story 1 only; findings F1 – F11). The F3, F4, and F11
decisions are already in spec.md and research.md (commit b8ebad1). US1 is `in_progress` again until
T277.

- [X] T269 [US1] (RED) Write a test proving that a session revoked between the session lookup and the activity write stays revoked: revoke it by logout, by a password change of another session, and by idle expiry, between `ResolveSession`'s read and its `last_used_at` write; the revoked session must stay revoked and the next request must get 401. Confirm it fails because the activity write re-saves the stale session (`revoked_at` reset to NULL). Per FR-006, FR-006a, US1.12, US1.13 (contradicts; finding F1). Target: tests/security/test_sessions.py. Deps: T262. ~2h
- [X] T270 [US1] (GREEN) Replace the activity write with a conditional `UPDATE sessions SET last_used_at = ? WHERE id = ? AND revoked_at IS NULL`, through a dedicated repository method; never re-save the whole session object read earlier. Must pass T269. Per FR-006, FR-006a (contradicts; finding F1). Target: src/ogk/modules/identity/infrastructure/repositories.py, src/ogk/modules/identity/application/auth.py, src/ogk/modules/identity/domain/repositories.py. Deps: T269. ~2h
- [X] T271 [US1] Write tests that pin existing behaviour, and record that they pass at once: successful sign-ins count toward the 20-attempt per-address limit (US1.11); requests with no client IP share one rate-limit bucket (R-09); the raw database file contains no data, index, or signing key material (US1.22, NFR-003); a duplicate provisioning leaves exactly one account (US1.2). Per US1.2, US1.11, US1.22, R-09 (partial; findings F2, F4, F5, F6). Target: tests/api/identity/test_auth_contract.py, tests/integration/identity/test_no_plaintext_pii.py, tests/api/identity/test_admin_provisioning.py. Deps: T262. ~2h
- [X] T272 [US1] Give the spec edge case "Account or child-profile change without a client address" its own error, 503 `CLIENT_ADDRESS_UNAVAILABLE`, instead of the generic 500 `INTERNAL_ERROR` (decision 2026-12-03). RED first: an end-to-end test where a parent password change, profile update, and child create and update with no resolvable client IP get 503 `CLIENT_ADDRESS_UNAVAILABLE`, and the account, the child, and the household audit chain are unchanged; confirm it fails because the response is 500. Then add the error to openapi.yaml, the R-14 text, and Contract Pack v1.1.3, in a separate docs commit. Then map the refusal to the new error. Per FR-073a and the spec edge case (partial; finding F3). Target: tests/integration/audit/test_household_audit.py, specs/001-backend-management-system/contracts/openapi.yaml, docs/contract-pack/v1/, src/ogk/platform/web/errors.py. Deps: T264. ~3h
- [X] T273 [US1] Update the tasks.md Requirement Traceability Matrix: add rows for FR-006a (T262, T270 / T269, T062) and FR-073a (T261, T264 / T263, T272), and add T258 – T262 and T269 – T271 to the FR-003, FR-004, FR-005, and FR-006 rows. Per tasks.md traceability (partial; finding F7). Target: specs/001-backend-management-system/tasks.md. Deps: T271, T272. ~0.5h
- [X] T274 [P] [US1] Update the SECURITY.md threat-table row for parent credential theft: 30-minute idle and 12 h absolute sessions, locked accounts answered like a wrong password, other sessions revoked on password change. Per FR-003, FR-005, FR-006a (partial; finding F8). Target: SECURITY.md. Deps: —. ~0.5h
- [X] T275 [P] [US1] Fix step 5 of docs/deployment/client-ip.md: replace "read it through the application" with a check that is possible today, or mark the check as available once the security-event listing (T231) exists. Per R-09, finding F-1 (partial; finding F9). Target: docs/deployment/client-ip.md. Deps: —. ~0.5h
- [X] T276 [P] [US1] Update the household_audit_records rows of PRIVACY.md: viewers are the parent of that household only (read access planned with User Story 7), never child-view or admin; the stored values are the changed field names with `"[changed]"`, the profile `version`, and `must_change_password`. Per FR-073a (partial; finding F10). Target: PRIVACY.md. Deps: —. ~0.5h
- [X] T277 [US1] Mark US1 `done` again in the manifest once T269 – T276 pass and every milestone-mode gate is green (three seeds, coverage, traceability, ruff, mypy, import contracts, no red markers); save the evidence. Target: tests/traceability/manifest.yml and docs/evidence/. Deps: T269 – T276. ~0.5h

## Phase 16: Convergence

Added 2026-12-03 by `/speckit-converge` (User Story 1 only, HEAD fe28b38; findings G1 – G3, all
LOW). No behaviour changes, so US1 stays `done`.

- [X] T279 [US1] Write a lock-in test that the raw database file and its write-ahead log contain no readable client address (UTF-8 or UTF-16) after a sign-in, a password change, a child create, and an admin provisioning, and record that it passes at once. Per NFR-003 (partial; finding G1). Target: tests/integration/identity/test_no_plaintext_pii.py. Deps: —. ~0.5h
- [X] T280 [P] [US1] Update step 4 of docs/deployment/client-ip.md: every audited change, parent or admin, with no resolvable client IP is refused with `503 CLIENT_ADDRESS_UNAVAILABLE` and nothing changes. Per the spec edge case "Account or child-profile change without a client address", R-14 (partial; finding G2). Target: docs/deployment/client-ip.md. Deps: —. ~0.25h
- [X] T281 [P] [US1] Note on the FR-010 rows of the spec.md traceability table and the tasks.md Requirement Traceability Matrix that disabling and re-enabling parent accounts is delivered by User Story 12 (FR-087; T226, T220). Do not change US12 tasks. Per FR-010 (partial; finding G3). Target: specs/001-backend-management-system/spec.md, specs/001-backend-management-system/tasks.md. Deps: —. ~0.25h

## Phase 17: User Story 2 analysis decisions

Added 2026-12-05 by `/speckit-analyze` (User Story 2 only; decisions in spec.md "Session
2026-12-05", research R-10 and R-14, data-model.md, Contract Pack v1.2.0). Everything here lands
before T097 marks US2 `done`. All schema changes go into the unreleased `0003_devices`; `0002` is
deployed and never edited.

- [X] T283 [US2] Extend migration `0003_devices` (T088), RED first through T052 schema-at-head. Deps: T088. ~4h
  - **Fields** (data-model.md): `enrollment_codes.consent_at`, `enrollment_codes.created_at`; rebuild `household_audit_records` with `household_audit_records.actor_type` (rows written before 0003 become `PARENT`), `household_audit_records.actor_device_id`, a nullable `household_audit_records.actor_user_id` and `household_audit_records.source_ip_enc`, and the extended `household_audit_records.action` and `household_audit_records.target_type` CHECKs.
  - **Constraints**: CHECK `actor_type = 'SYSTEM' OR source_ip_enc IS NOT NULL`; `actor_user_id` set exactly for `PARENT`, `actor_device_id` exactly for `DEVICE`. Re-create the table's immutability and purge triggers dropped by the rebuild.
  - **Tests**: a `PARENT` and a `DEVICE` entry without a source IP are each rejected by the database (IntegrityError from a raw INSERT, bypassing the application); a `SYSTEM` entry without one is accepted. Upgrading a 0002 database holding US1 audit rows keeps `ogk audit verify` green; downgrade tested.
  - Target: migrations/versions/0003_devices.py, tests/integration/platform/test_schema_at_head.py, tests/integration/audit/test_household_audit_actor_check.py.
- [X] T284 [P] [US2] (RED) Write pairing-code and consent tests: a code request for a child of another household gets the same 404 as one for a non-existent child, and no code; a parent holds at most 3 unused, unexpired codes across children, and a 4th request is 409 `ENROLLMENT_CODE_LIMIT_REACHED` with no code; a consent version other than `OGK_CONSENT_TEXT_VERSION` is 422 `VALIDATION_FAILED` with no code; `consent_at` is the request time and is copied to the device, with `enrolled_at` separate (US2.2, US2.3, US2.4, US2.5, US2.26; FR-016a, FR-019). Target: tests/api/devices/test_codes_and_consent.py. Deps: T051. ~2h
- [X] T285 [P] [US2] (RED) Write device lifecycle tests: revoking a non-ACTIVE device is 409 and changes nothing; removal works from ACTIVE and REVOKED; removing a REMOVED device is 404; enrolling a REVOKED or REMOVED computer creates a new device and leaves the old row unchanged; enrolling while the old device is ACTIVE is 409 `DEVICE_ALREADY_ENROLLED` with the remove-first message, and the code stays unused; after removal it succeeds (US2.9, US2.18 – US2.20, US2.25; FR-021). Target: tests/api/devices/test_device_lifecycle_rules.py. Deps: T051. ~2h
- [X] T286 [P] [US2] (RED) Write credential and revocation-list tests: refresh reuse marks the device REVOKED, with a `SYSTEM` household audit record without a source IP; a wrong fingerprint is 401 `REFRESH_INVALID` with a `DEVICE_REFRESH_INVALID` security event, and the current refresh token still works; a revoked or removed device's old access and refresh tokens get 403 `DEVICE_REVOKED` two days later and until they would have expired, then 401 (US2.11, US2.12, US2.27; FR-020, FR-022). Target: tests/security/test_device_revocation_list.py. Deps: T050. ~2h
- [X] T287 [P] [US2] (RED) Write device audit tests: code issued, enrolled, renamed, revoked, and removed each write one household audit record with actor type, source IP, and the changed fields; status changes keep old and new values; device names appear only as `"[changed]"`; the raw database and WAL contain no pairing code, fingerprint, or token; the chain verifies with US1 and device records mixed; with no client IP, code request, rename, revoke, remove, and enrollment are 503 `CLIENT_ADDRESS_UNAVAILABLE` and nothing changes, including the code (US2.21 – US2.23; FR-022a). Includes the household hash versions (R-14, decided 2026-12-05): `hash_version` 1 for the rows from before 0003, 2 for every new entry with the actor fields hashed; a version-2 entry whose actor fields are altered, or relabelled as version 1, breaks verification, and version-1 entries still verify (written with the 0003 amendment: tests/integration/audit/test_household_audit_hash_version.py, tests/integration/platform/test_migration_0003.py). Target: tests/integration/audit/test_device_audit.py. Deps: T050. ~3h
- [X] T288 [P] [US2] (RED) Write device list and purge tests: without a filter the list shows ACTIVE and REVOKED devices, REMOVED only with the filter; `purge_removed_devices` deletes REVOKED and REMOVED rows 90 days after the change once no data refers to them (US2.19; FR-021a). Target: tests/api/devices/test_device_list_and_purge.py. Deps: T051. ~1.5h Status 2026-12-05: done. The purge tests use a fake `DeviceReferenceChecker`; the real adapters are T236.
- [X] T289 [US2] (GREEN) Implement the decisions to pass T283 – T288 and the T083 expiry bullet: the 3-code limit and the `OGK_CONSENT_TEXT_VERSION` setting, the consent copy, lifecycle guards, reuse → REVOKED, the fingerprint-mismatch path, the revocation-list lookup and credential retention, household audit writes for devices, the list default, and the purge rule. This overrides T095's rule for revoked credentials: they are no longer deleted 24 h after revocation but kept until `expires_at + 24 h` (revocation list, FR-022). Target: src/ogk/modules/devices/, src/ogk/modules/audit/, src/ogk/platform/config.py. Deps: T283 – T288, T093. ~6h Done 2026-12-05: the purge job is src/ogk/modules/devices/application/purge.py (registered as `purge_removed_devices`); the `DeviceReferenceChecker` port is declared and bound to no checkers until T236.
- T290 [US8]: moved into Phase 10 group (i) (2026-12-15); see there.
- [ ] T291 [US12] **Deferred (out of v1 scope), with User Story 12.** Revoke the parent's unused pairing codes when the account is disabled, RED first (FR-016a). Target: src/ogk/modules/identity/application/account_lifecycle.py, tests/api/identity/test_disable_enable.py. Deps: T226, T289. ~1h
- [X] T292 [US2] Extend the acceptance journeys to US2.1 – US2.27, and quickstart Q3 and Q4 to expiry, reuse, the revocation list, and re-enrollment after removal. Target: tests/acceptance/test_q03_q04_enrollment_revocation.py, specs/001-backend-management-system/quickstart.md. Deps: T078, T289. ~2h Done 2026-12-05: 13 journeys. Access tokens are checked through the devices service until an agent route accepts them (US3), and the WebSocket close with 4403 (US2.18) is T122. Written after the implementation, so not RED first.
- [X] T293 [P] [US2] Update PRIVACY.md (the consent record and its withdrawal by removal, device rows in household audit, 90-day retention of revoked and removed devices) and SECURITY.md (refresh reuse revokes the device; the revocation list). Target: PRIVACY.md, SECURITY.md. Deps: T289. ~1h
- [X] T294 [US2] Update the tasks.md Requirement Traceability Matrix for FR-016a, FR-019 – FR-022, FR-021a, and FR-022a. Deps: T289. ~0.5h Done 2026-12-05; FR-074 also lists T297.
- [X] T295 [US2] Make `OGK_CONSENT_TEXT_VERSION` a required, validated setting, RED first: a test that startup with the variable missing, or not matching `^v[0-9]+(\.[0-9]+)?$`, is refused with a clear message naming the variable (never its value) and exit status 78, so systemd does not restart it; confirm it fails first. Then add the setting and the check, and document it in `.env.example`, docs/deployment/vps.md step 5 (the settings generator writes it), and the "Updating to a new release" procedure: add the variable to `/etc/ogk/ogk.env` **before** switching `current` to a release that contains US2, or the restart is refused (FR-016a, US2.26). Target: src/ogk/platform/config.py, tests/unit/platform/test_config.py, .env.example, docs/deployment/vps.md. Deps: T289. ~1.5h Done 2026-12-05: the setting and its RED tests (tests/unit/platform/test_config.py, tests/integration/platform/test_serve_refusal.py) came with group (b), commit 6a1ac17; the generator in vps.md step 5 and item 3 of "Updating to a new release" now.
- [X] T296 [US2] After T289, drop the `actor_type` DEFAULT `'PARENT'` on `household_audit_records` in a new migration (0003 keeps it so writers from before 0003 stay valid), RED first: a test that an insert without `actor_type` is rejected, confirmed failing at 0003; every writer then states its actor. The rebuild keeps rows, order, the hash chain, the constraints, and both triggers; downgrade restores the default (FR-022a, R-14). Target: migrations/versions/, src/ogk/modules/audit/infrastructure/models.py, tests/integration/audit/test_household_audit_actor_check.py, tests/integration/platform/test_schema_at_head.py. Deps: T289. ~2h Done 2026-12-05: migrations/versions/0004_audit_actor_required.py (rebuild without the `actor_type` default and, at the user's request, without `hash_version`'s default of 1: every writer states both; RED: a PARENT insert without `hash_version` is rejected); tests/integration/platform/test_migration_0004.py; the later planned revisions moved up by one (0005_policies ... 0008_commands_requests).
- [X] T297 [US2] Add the `ogk audit verify` command, RED first: it checks every household's audit hash chain and prints counts only (households checked, records checked, breaks), never IDs, values, or addresses; exit status 0 when all chains verify, non-zero on any break or read error. Add it to docs/deployment/vps.md's post-update checks in "Updating to a new release" (FR-074, R-14). Target: src/ogk/modules/audit/, src/ogk/cli.py, tests/integration/audit/test_audit_verify_cli.py, docs/deployment/vps.md. Deps: T283. ~2h
- [X] T298 [US2] Deployment rehearsal before the US2 release goes to the VPS, run **on the VPS** so the data key never leaves it (`ogk audit verify` decrypts each entry's source address to recompute its hash): in a private temporary folder owned by `ogk`, mode 700 (`mktemp -d` under /var/tmp; never /opt/ogk or /var/lib/ogk), unpack the merged-main release, copy the latest backup into it (the source file is only read, never changed), and run `alembic upgrade` 0002 → 0003 → 0004 and `ogk audit verify` as `ogk` through `systemd-run` with `EnvironmentFile=/etc/ogk/ogk.env`, overriding only `OGK_DATABASE_PATH` and `OGK_DATA_DIR` to the copy. Check row counts per table before and after and that every household chain verifies (T297); record counts only in docs/evidence/; then delete the whole folder. The running service, /opt/ogk/current and the live database are not touched. Deps: T289, T295, T297. ~1h Done 2026-12-06 on the merged main release a7bfbc1affeb (docs/evidence/t298-rehearsal.txt): every 0002 table kept its row count, 0003 added five empty device tables, 0004 changed no count; 2 households, 3 records, 0 breaks.
- [X] T299 [US2] Add nginx per-address rate limits for `/api/v1/device/tokens/refresh` and `/api/v1/device/enrollments` in deploy/vps/nginx-ogk.conf (a `limit_req_zone` on `$binary_remote_addr`, set above the app's own limits so these only catch floods), answering 429 in the app's error format through the existing `@ogk_proxy_rate_limited` location, like the password-hashing locations. Check with `nginx -t` and a scripted burst; done with the deployment group of the US2 release. Deps: T092, T298. ~1h Done 2026-12-06: enrollment 10 r/m burst 20, refresh 60 r/m burst 120, no `limit_conn`; `nginx -T` showed both locations inherit every upstream setting (TLS verification, timeouts, the `X-Forwarded-For` overwrite) from the server block, as the hashing locations do; a burst over one connection got 429 `RATE_LIMITED` in the app's format at the expected counts (docs/evidence/t299-nginx-limits.txt).

## Phase 18: Convergence

Added 2026-12-06 by `/speckit-converge` (User Story 2 only, HEAD 9af755b; finding F1, MEDIUM,
cross-cutting). Scheduled as a separate change after the US2 deploy and before User Story 3. It
does not affect US2's `done` status.

- [X] T300 Add Pydantic response models (`response_model`) to every router in all modules, matching contracts/openapi.yaml, so no route returns a bare `dict`; the contract tests must still pass, with the response schemas unchanged per Constitution IV (partial). Target: src/ogk/modules/*/presentation/. Deps: T298. ~6h Done 2026-12-06: every JSON route declares a response model named like its openapi.yaml schema (`presentation/responses.py` per module, `platform/web/responses.py` for `HealthStatus`); undeclared fields are dropped and a body missing a required field is 500 `INTERNAL`; openapi.yaml unchanged; `Device.connectivity.latest_effective_revision` is added with User Story 3 and `Child.device_count` has no story yet (open note below) (tests/api/test_response_models.py; docs/evidence/t300-response-models.txt).

**Open note (T300, 2026-12-06)**: `Child.device_count` is in contracts/openapi.yaml but no story produces it and none is assigned. It stays out of the `Child` response model and in the known-exception list (`NOT_YET_PRODUCED` in tests/api/test_response_models.py) until a story takes it.

## Phase 19: Backlog

Added 2026-12-06 during the T300 review. Pre-existing behaviour, not a T300 regression.

- [ ] T301 Catch-all 500 handler sets the `X-Request-ID` header matching `request_id` in the body; the test asserts header == body value. Today an unhandled error is answered outside the request-id middleware, so the body carries `request_id` but the response has no header (docs/evidence/t300-response-models.txt). Target: src/ogk/platform/web/errors.py, tests/unit/platform/test_web_primitives.py. Deps: none. ~2h
- [ ] T302 `ogk-backup.sh` leaves a `-shm` file next to a kept backup (seen on the VPS: `ogk-20261206T093254Z.sqlite3-shm`). The `integrity_check` must not leave `-wal`/`-shm` files; add a test. Target: deploy/vps/ogk-backup.sh, tests/integration/platform/test_backup_script.py. Deps: none. ~2h

## Phase 20: User Story 10 follow-on — incorrectly blocked applications (BLOCKED_APP)

Added 2026-12-20. A third child-request type under FR-063 (US10): an authorized child view
reports an application it believes was blocked by mistake, identified by its executable file
name (lower case, the FR-101 application-name rule; the server never rewrites it). This closes
the gap flagged in the PR #33 review between the shipped `BLOCKED_APP` code and the spec-first
documents. It does not change US10's `done` status: FR-063 is already mapped (manifest line 40).

- [X] T470 [US10] (GREEN; written after the implementation) Support `BLOCKED_APP` child requests end to end: migration `0011_blocked_app_requests` rebuilds `child_requests` to add the nullable `executable` column (`TEXT(128)`, FR-101 rule) and the `BLOCKED_APP` request type, preserving `remote_commands.child_request_id` links across the rebuild (data-model.md §3.8, §6). Submit, decide and the child-view presentation carry the executable; the parent may reject it and no policy changes; idempotency keys the hash on the executable (a reused key with a different executable is `422 IDEMPOTENCY_KEY_REUSED`); retention and child deletion remove a resolved `BLOCKED_APP` row with every other request type. Contract Pack v1.10.0 declares the field and the lower-case rule (`INVALID_EXE_NAME`, never rewritten) in both openapi.yaml copies and the README note. Target (commit 331085e): PRIVACY.md, docs/contract-pack/v1/README.md, docs/contract-pack/v1/contracts/openapi.yaml, migrations/versions/0011_blocked_app_requests.py, specs/001-backend-management-system/contracts/openapi.yaml, src/ogk/modules/child_requests/{application/decide.py, application/submit.py, domain/request.py, domain/values.py, infrastructure/models.py, infrastructure/repository.py, presentation/child_view.py, presentation/responses.py}, tests/api/child_requests/{test_decisions.py, test_submit.py}, tests/integration/platform/{test_migration_0011.py, test_schema_at_head.py}, tests/unit/child_requests/test_request.py. Follow-on (this fix): specs/001-backend-management-system/{data-model.md, spec.md, tasks.md}, docs/contract-pack/v1/README.md, both openapi.yaml copies, tests/api/child_requests/test_submit.py, tests/privacy/test_retention_operational.py, tests/integration/privacy/test_child_deletion_requests.py, scripts/vps_smoke_us10.py, docs/deployment/vps.md. Deps: T440. ~0h (done)
