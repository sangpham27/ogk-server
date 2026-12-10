<!--
Sync Impact Report
==================
Version change: 1.0.0 → 1.1.0 (2026-12-07)
Bump rationale: MINOR. Materially expanded guidance in XII (Auditability): how a change that no
request triggered is audited. Nothing is removed or weakened: every request-triggered change still
records its source IP, and system changes must now record their origin.

Amendment approved by the project team on 2026-12-07 (User Story 3 planning; research R-39).

Modified principles:
  - XII. Auditability and Observability: new rule "Changes no request triggered" (SYSTEM actor,
    no source IP, origin required; SYSTEM never for request-triggered changes, enforced by a test),
    with one named exception: the automatic revocation after refresh-token reuse records the
    device as actor and its source IP when one is resolvable.

Added sections: none. Removed sections: none.

Templates requiring updates:
  - .specify/templates/*: ✅ no change needed (no principle names or counts changed).
Dependent artifacts re-checked (Governance, amendment procedure):
  - specs/001-backend-management-system/plan.md, research.md (R-14, R-39), data-model.md:
    ✅ updated 2026-12-07.
  - specs/001-backend-management-system/spec.md: ✅ updated 2026-12-07 (FR-022a, US2.21, the
    2026-12-05 clarification, FR-090, FR-100).
  - specs/001-backend-management-system/tasks.md: ⚠ pending (/speckit-tasks): refresh-reuse
    actor change, audit origin columns, the SYSTEM-only-without-request test.

Follow-up TODOs: RATIFICATION_DATE is still pending formal team ratification of the whole
document (unchanged by this amendment).

Previous report (1.0.0) follows.
==================
Version change: (unversioned template) → 1.0.0
Bump rationale: Initial adoption. Every template placeholder replaced with concrete,
project-specific governance for the OpenGuard Kids Backend.

Modified principles (template placeholder → new title):
  - [PRINCIPLE_1_NAME] → I. Clean Architecture (NON-NEGOTIABLE)
  - [PRINCIPLE_2_NAME] → II. Modular Monolith Architecture
  - [PRINCIPLE_3_NAME] → III. Code Quality and Engineering Standards
  - [PRINCIPLE_4_NAME] → IV. API-First Design
  - [PRINCIPLE_5_NAME] → V. Database Integrity and Persistence

Added principles:
  - VI. Authentication and Authorization (NON-NEGOTIABLE)
  - VII. Privacy by Design (NON-NEGOTIABLE)
  - VIII. Policy Integrity and Consistency
  - IX. Device Communication and Enrollment
  - X. Idempotency and Event Processing
  - XI. Remote Command Reliability
  - XII. Auditability and Observability
  - XIII. Test-First Development
  - XIV. Performance and Reliability
  - XV. Configuration and Dependency Management
  - XVI. Documentation and Traceability

Added sections:
  - Mission (new top-level section preceding Core Principles)
  - Technology Stack ([SECTION_2_NAME])
  - Development Workflow ([SECTION_3_NAME]), including Definition of Done subsection
  - Governance (filled: amendment procedure, versioning policy, compliance review)

Removed sections: none

Wording normalizations (non-semantic):
  - "Recommended command states" → SHOULD, with the lifecycle definition itself kept as MUST.
  - "Recommended minimum overall code coverage is 80%" → SHOULD, with rationale.
  - "Only authorized parents ... MUST be able to issue commands" → "Commands MUST be issuable
    only by authorized parents or explicitly permitted administrators" (same meaning).
  - Short rationale lines added to each principle.

Templates reviewed (not modified by this command; they read the constitution at runtime):
  - .specify/templates/plan-template.md          ✅ no change required (Constitution Check reads this file)
  - .specify/templates/spec-template.md          ✅ no change required
  - .specify/templates/tasks-template.md         ✅ no change required

Follow-up TODOs:
  - TODO(RATIFICATION_DATE): Constitution status is "Proposed — Pending Team Ratification".
    Set the ratification date once the project team formally ratifies it.
-->

# OpenGuard Kids Backend Constitution

## Mission

The OpenGuard Kids Backend provides a secure, reliable, maintainable, and privacy-preserving
platform for managing children's computer usage.

The backend MUST prioritize child safety, transparency, data privacy, security, and correctness
over implementation convenience.

The system MUST NOT facilitate covert surveillance.

## Core Principles

### I. Clean Architecture (NON-NEGOTIABLE)

The backend MUST follow Clean Architecture with explicit separation of responsibilities across
four layers:

- **Domain Layer:** Business entities, value objects, domain rules, domain exceptions, and
  repository interfaces.
- **Application Layer:** Use cases, application services, DTOs, and transaction orchestration.
- **Infrastructure Layer:** Database implementations, repositories, security providers, external
  adapters, and persistence models.
- **Presentation Layer:** FastAPI routers, request validation, response serialization,
  authentication dependencies, and exception handlers.

Dependency rules:

- Dependencies MUST point inward.
- The Domain Layer MUST NOT depend on FastAPI, SQLAlchemy, or infrastructure implementations.
- The Application Layer MUST depend on abstractions rather than concrete infrastructure
  implementations.
- Infrastructure MUST implement interfaces defined by inner layers.
- Controllers MUST NOT contain business logic.
- Controllers MUST NOT directly access the database.
- SQLAlchemy models MUST NOT be exposed as API responses.
- Circular dependencies are prohibited.
- Dependency Injection MUST be used at architectural boundaries.

**Rationale:** Safety- and privacy-critical rules must be testable in isolation and must not be
coupled to frameworks or storage details that change over time.

### II. Modular Monolith Architecture

The backend MUST be implemented as a modular monolith.

The following business modules MUST have explicit boundaries:

- Authentication and Authorization.
- Parent Management.
- Child Management.
- Device Management.
- Device Enrollment.
- Policy Management.
- Screen-Time Management.
- Application and Domain Classification.
- Activity Event Management.
- Remote Command Management.
- Child Request Management.
- Reporting.
- Audit Logging.
- Privacy and Data Retention.

Each module MUST have clearly defined responsibilities and public interfaces.

Modules MUST NOT directly access another module's private repository or persistence
implementation.

Cross-module communication MUST occur through application interfaces or explicitly defined
contracts.

Microservices, message brokers, and distributed infrastructure MUST NOT be introduced without a
documented architectural justification (ADR).

**Rationale:** Explicit module boundaries give the maintainability benefits of service separation
without the operational cost and failure modes of a distributed system.

### III. Code Quality and Engineering Standards

All production code MUST follow SOLID, Clean Code, Separation of Concerns, DRY, KISS, and YAGNI.

Python coding standards:

- Python 3.11 or higher.
- PEP 8 naming conventions.
- Explicit type hints for public functions and methods.
- Meaningful class, method, and variable names.
- Explicit return types.
- Small, focused functions.
- Consistent exception handling.
- No unused imports or dead code.
- No wildcard imports.
- No unexplained magic numbers.
- No mutable global business state.
- No bare `except` statements.
- No hardcoded credentials or secrets.

Ruff MUST be used for linting and formatting.

Static type checking MUST be performed using mypy or an equivalent tool.

Comments MUST explain intent and non-obvious decisions rather than repeat implementation details.

**Rationale:** Consistent, statically checked code reduces defects in security-sensitive paths and
keeps the codebase reviewable by humans and AI agents alike.

### IV. API-First Design

All backend capabilities MUST be exposed through well-defined API contracts.

REST API standards:

- APIs MUST use the `/api/v1` prefix.
- Resource names MUST use plural nouns where appropriate.
- HTTP methods MUST follow their standard semantics.
- HTTP status codes MUST accurately represent operation outcomes.
- Request and response schemas MUST be explicitly defined using Pydantic.
- API responses MUST NOT expose internal persistence models.
- Collection endpoints MUST support pagination where appropriate.
- Filtering and sorting parameters MUST be validated.
- API documentation MUST be generated through OpenAPI.
- Breaking API changes MUST require a new API version or an explicitly approved migration
  strategy.

Error responses MUST follow a consistent structure containing:

- Machine-readable error code.
- Human-readable message.
- Request or correlation identifier.
- Validation details when applicable.

Internal stack traces, SQL statements, credentials, and implementation details MUST NOT be exposed
to clients.

WebSocket contracts MUST define authentication, message types, command identifiers,
acknowledgements, and reconnection behavior.

**Rationale:** The parent UI, child-view UI, and device agents evolve independently; stable,
explicit contracts prevent silent breakage and information leakage.

### V. Database Integrity and Persistence

SQLite with WAL mode and SQLAlchemy MUST be used as the primary persistence technology.

Database principles:

- Database schemas MUST be managed through Alembic migrations.
- Primary keys and foreign keys MUST be explicitly defined.
- Foreign key enforcement MUST be enabled.
- Appropriate unique constraints MUST protect business invariants.
- Frequently queried fields MUST be indexed where justified.
- Database operations MUST use parameterized queries.
- Raw SQL MUST require a documented justification.
- Database sessions MUST have explicit lifecycles.
- Write operations MUST use appropriate transaction boundaries.
- Failed transactions MUST be rolled back.
- Repository implementations MUST remain inside the Infrastructure Layer.
- Production database schemas MUST NOT be modified manually.

Application use cases MUST define transaction boundaries.

Operations that modify multiple related records MUST preserve atomicity.

Database design MUST account for SQLite's single-writer concurrency limitations.

Write transactions MUST remain short and MUST NOT include external network calls.

**Rationale:** Policy, command, and audit data must never be partially written; SQLite's
single-writer model makes short, explicit transactions a correctness requirement.

### VI. Authentication and Authorization (NON-NEGOTIABLE)

Authentication and authorization MUST be enforced at the backend.

Parent authentication:

- Passwords MUST be hashed using Argon2id or scrypt.
- Passwords MUST contain at least 10 characters.
- Accounts MUST be temporarily locked for 15 minutes after five failed authentication attempts.
- Authentication endpoints MUST implement IP-based rate limiting.
- Session cookies MUST use HttpOnly, Secure, and SameSite=Lax.
- Parent sessions MUST expire after a maximum of 12 hours.
- Logout MUST invalidate the server-side session.
- State-changing cookie-authenticated requests MUST implement CSRF protection.

Device authentication:

- Device access tokens MUST expire after 15 minutes.
- Refresh tokens MUST be securely managed.
- Device credentials MUST be bound to the corresponding device identity.
- Removed devices MUST have their credentials revoked.
- Revoked credentials MUST NOT authorize new requests.

Authorization:

- Supported roles MUST include `parent`, `child-view`, and `admin`.
- Access MUST be denied by default.
- Resource ownership MUST be validated at the data-access layer.
- Parents MUST NOT access children or devices belonging to another parent.
- Child-view identities MUST NOT modify parental policies.
- Administrative permissions MUST follow least privilege.
- WebSocket connections MUST enforce authentication and resource-level authorization.

Authorization MUST NOT rely on frontend visibility or client-side validation.

**Rationale:** The system controls children's devices; any authentication or authorization gap
lets an attacker or another household take control of a child's computer or data.

### VII. Privacy by Design (NON-NEGOTIABLE)

The backend MUST collect only data necessary for explicitly defined business purposes.

Activity event records MUST be restricted to:

- `ts`
- `device_id`
- `child_id`
- `type`
- `subject`
- `duration_sec`
- `policy_id`

The backend MUST NOT collect, persist, or expose:

- Keystrokes.
- Screenshots.
- Screen recordings.
- Full browsing URLs.
- Window titles.
- Private messages.
- Email contents.
- Document contents.

The `subject` field MUST contain only an application name or an allowed second-level domain
representation.

Activity event schemas MUST reject prohibited or unexpected surveillance fields.

Activity data MUST NOT be transmitted to third-party services.

Sensitive stored fields MUST be encrypted using AES-GCM where required.

Encryption keys MUST be managed outside source code.

Activity data MUST be automatically deleted after 90 days.

Data deletion MUST cover server-side records and the corresponding agent-side cached data.

Offline devices MUST receive pending deletion instructions when they reconnect.

Deleted activity data MUST NOT be restored through delayed event synchronization.

Children MUST have access to the same activity information available to their parents.

Every collected data field MUST be documented in `PRIVACY.md`.

**Rationale:** Parental controls must not become a surveillance tool; data minimization,
transparency to the child, and enforced retention are core to the product's legitimacy.

### VIII. Policy Integrity and Consistency

Policies MUST be deterministic, versioned, and verifiable.

The backend MUST support:

- Daily screen-time quotas.
- Weekday and weekend quotas.
- Weekly schedules using 7 × 48 time slots.
- Application allowlists and blocklists.
- Executable identification using SHA-256.
- Domain and subdomain filtering.
- Age-appropriate domain classifications.
- SafeSearch configuration.
- Permanently exempted resources.

Every published policy MUST include a version identifier.

Policy versions MUST increase monotonically within their defined scope.

Published policy payloads MUST be protected using HMAC or digital signatures.

Policy serialization MUST be deterministic for integrity verification.

Concurrent policy updates MUST NOT silently overwrite existing changes.

Policy updates and their corresponding audit records MUST be persisted atomically.

Emergency resources and permanently exempted resources MUST NOT be overridden by ordinary blocking
policies.

The backend MUST NOT publish invalid or internally inconsistent policies.

**Rationale:** Agents enforce exactly what the server publishes; tampered, stale, or inconsistent
policies would either harm the child (blocking emergency resources) or silently fail to protect.

### IX. Device Communication and Enrollment

All agent-server communication MUST use TLS 1.2 or higher.

Device enrollment MUST require:

- An eight-character pairing code.
- A maximum pairing-code lifetime of 10 minutes.
- Secure generation of pairing codes.
- Single-use enrollment codes.
- Device identity registration.
- Parent authorization.
- Recorded enrollment consent.
- Device credential issuance.

Enrollment codes MUST be protected against brute-force attacks.

The backend MUST support agent heartbeats every 60 seconds.

Heartbeat processing MUST:

- Validate device identity.
- Update device connectivity status.
- Receive reported screen-time usage.
- Compare policy versions.
- Return pending authorized commands.
- Indicate whether policy synchronization is required.

The backend MUST support offline agents without corrupting server-side state.

The agent-server protocol MUST document certificate pinning requirements.

**Rationale:** Enrollment is the trust root for every device; a weak pairing flow or unprotected
channel compromises all downstream policy enforcement.

### X. Idempotency and Event Processing

Event ingestion MUST be reliable and idempotent.

The backend MUST support batch event ingestion.

Each event or ingestion batch MUST have a stable idempotency mechanism.

Idempotency metadata MUST be managed separately from the permitted activity-event payload when
necessary.

Repeated submissions MUST NOT result in duplicate activity records or duplicated screen-time
calculations.

The backend MUST validate:

- Device identity.
- Child-device association.
- Event type.
- Event timestamp.
- Event subject.
- Event duration.
- Policy reference.

Event processing MUST tolerate retries, network interruptions, and out-of-order delivery.

Invalid events MUST be rejected without exposing sensitive data.

The backend MUST define explicit rules for partial batch failures.

Delayed events MUST NOT bypass retention or data deletion requirements.

**Rationale:** Agents run on unreliable home networks; without idempotency, retries would inflate
screen-time totals and unfairly restrict the child.

### XI. Remote Command Reliability

Emergency commands MUST be delivered through authenticated WebSocket connections.

Supported commands MUST include:

- Lock device.
- Unlock device.
- Grant additional screen time.

Every command MUST have:

- Unique command identifier.
- Target device identifier.
- Command type.
- Creation timestamp.
- Authorized issuer.
- Execution status.
- Expiration policy.

Command lifecycle MUST be explicitly defined. The lifecycle SHOULD use the following states,
and any deviation MUST be documented in the agent-server protocol:

- `PENDING`
- `DELIVERED`
- `ACKNOWLEDGED`
- `EXECUTED`
- `FAILED`
- `EXPIRED`

Command delivery MUST NOT be treated as successful execution without agent confirmation.

Duplicate command delivery MUST NOT cause duplicate execution.

Expired commands MUST NOT be executed.

The backend MUST preserve pending command state across server restarts.

Commands MUST be issuable only by authorized parents or explicitly permitted administrators.

Emergency commands MUST target an end-to-end execution latency below five seconds under normal
connected operating conditions.

**Rationale:** Parents rely on remote commands in time-sensitive situations; they must know
whether a command actually took effect, and stale or replayed commands must never act.

### XII. Auditability and Observability

Every policy modification MUST produce an audit record containing:

- Actor identifier.
- Timestamp.
- Source IP address.
- Previous value.
- New value.

**Changes no request triggered.** A change that no user or device request triggered (a data
migration, a scheduled retention or purge job) MUST record the actor type `SYSTEM`, no source IP
address, and its origin instead: the migration revision identifier or the job name, plus the run
timestamp. Any change that a user or device request triggered MUST record that request's source IP
address; `SYSTEM` MUST NOT be used for request-triggered changes, and an automated test MUST
enforce this. One named exception: the automatic revocation of a device after refresh-token reuse
records the device as actor, its source IP when one is resolvable, and the origin
`refresh-reuse`; it MUST NOT be refused for lack of an address, because revocation protects the
child.

Audit records MUST be protected against unauthorized modification.

Children MUST be able to review policy change history through an authorized child-view interface.

The backend MUST use structured logging.

Operational logs SHOULD include the following fields, omitting only those not applicable to the
operation:

- Request identifier.
- Operation name.
- HTTP status.
- Execution duration.
- Error code when applicable.

Logs MUST NOT contain:

- Passwords.
- Access tokens.
- Refresh tokens.
- Session cookies.
- Encryption keys.
- Prohibited surveillance data.

Activity events, security events, audit records, and operational logs MUST have distinct purposes
and access controls.

The backend MUST provide health-check endpoints.

Health-check responses MUST NOT expose credentials, database contents, or sensitive
infrastructure details.

**Rationale:** Tamper-resistant audit trails make parental decisions transparent to the child,
while disciplined logging aids operations without becoming a leak of secrets or private data.

### XIII. Test-First Development

Critical business rules and security-sensitive functionality MUST be covered by automated tests.

Pytest MUST be the primary testing framework.

The testing strategy MUST include:

- Domain unit tests.
- Application use-case tests.
- Repository integration tests.
- API contract tests.
- Authentication and authorization tests.
- WebSocket communication tests.
- Event idempotency tests.
- Policy integrity tests.
- Data retention and deletion tests.
- Offline synchronization tests.

Tests MUST be deterministic and isolated.

Tests MUST NOT depend on execution order.

Integration tests MUST use isolated test databases.

External dependencies MUST be mocked or replaced with controlled test implementations where
appropriate.

Critical security and business-rule tests MUST be written before or alongside implementation.

Overall code coverage SHOULD be at least 80%; falling below this target requires a stated
justification in review.

Coverage alone MUST NOT be considered proof of correctness.

Testing on real children or unauthorized devices is prohibited.

**Rationale:** Regressions in authorization, privacy, or policy enforcement directly affect
children; tests written up front encode these rules before code can drift from them.

### XIV. Performance and Reliability

The backend MUST satisfy the following acceptance targets:

| Requirement | Target |
|---|---|
| Policy propagation | Within 60 seconds |
| Emergency command execution | Below 5 seconds |
| Agent heartbeat interval | 60 seconds |
| Activity data retention | 90 days |
| Device access token lifetime | 15 minutes |
| Pairing code lifetime | 10 minutes |
| Parent session lifetime | Maximum 12 hours |

These end-to-end targets MUST be validated with the corresponding agent implementation.

Blocking database or network operations MUST NOT block the asynchronous event loop.

Collection endpoints MUST enforce bounded page sizes.

Event ingestion MUST enforce bounded batch sizes and request limits.

Retries MUST use bounded retry policies.

Background tasks MUST be safe against duplicate execution.

The backend MUST NOT acknowledge successful persistence before the corresponding transaction has
committed.

Performance optimization MUST be based on measurable evidence rather than speculation.

**Rationale:** Measurable targets turn "responsive" and "reliable" into verifiable acceptance
criteria; bounded resources protect a single-node deployment from overload.

### XV. Configuration and Dependency Management

Application configuration MUST be separated from source code.

Environment-specific configuration MUST support Development, Testing, and Production.

Configuration MUST be validated during application startup.

Secrets MUST be supplied through environment variables or approved secret-management mechanisms.

A `.env.example` file MUST document required configuration without exposing real credentials.

Dependencies MUST be declared in `pyproject.toml` and resolved reproducibly through a lock file.

New dependencies MUST have a documented purpose.

Dependencies with known critical security vulnerabilities MUST NOT be introduced without explicit
review.

**Rationale:** Fail-fast configuration and reproducible dependencies prevent environment drift and
keep secrets and vulnerable packages out of the supply chain.

### XVI. Documentation and Traceability

The backend MUST maintain:

- `README.md`
- `PRIVACY.md`
- `SECURITY.md`
- OpenAPI documentation.
- Database schema documentation.
- Agent-server protocol documentation.
- Architecture Decision Records.
- Local development instructions.
- Testing instructions.

Every mandatory requirement MUST be traceable to its corresponding specification, implementation,
and acceptance test.

Architectural decisions with significant trade-offs MUST be recorded as ADRs.

Unresolved decisions MUST NOT be silently implemented by an AI Coding Agent; they MUST be surfaced
for explicit team decision.

**Rationale:** Traceability proves that every safety and privacy commitment is actually
implemented and tested, and prevents undocumented decisions from accumulating.

## Technology Stack

| Component | Technology |
|---|---|
| Language | Python 3.11+ |
| API Framework | FastAPI |
| ASGI Server | Uvicorn |
| Database | SQLite with WAL |
| ORM | SQLAlchemy 2.x |
| Schema Validation | Pydantic 2.x |
| Database Migration | Alembic |
| Password Hashing | Argon2id or scrypt |
| Encryption | AES-GCM |
| Communication | HTTPS, REST, WebSocket |
| Testing | Pytest |
| Linting and Formatting | Ruff |
| Static Type Checking | mypy |
| Dependency Management | pyproject.toml and lock file |
| Architecture | Clean Architecture, Modular Monolith |

Replacing any component in this table is an architectural change and MUST be recorded as an ADR
and approved through the amendment procedure in Governance.

## Development Workflow

Every feature MUST follow this lifecycle:

1. Define the business requirement.
2. Identify affected modules and architectural boundaries.
3. Define acceptance criteria.
4. Review constitution compliance.
5. Define domain rules and use cases.
6. Define API and persistence contracts.
7. Write automated tests.
8. Implement the feature.
9. Perform code and security reviews.
10. Execute acceptance tests.
11. Update technical documentation.

Mandatory project requirements MUST take priority over optional features.

### Definition of Done

A backend feature is complete only when:

- Business requirements are satisfied.
- Acceptance criteria pass.
- Automated tests pass.
- Linting and type checking pass.
- Authentication and authorization are verified.
- Database migrations are included when necessary.
- Transaction integrity is verified.
- Error handling is implemented.
- Privacy requirements are satisfied.
- No hardcoded secrets exist.
- API documentation is updated.
- Architecture boundaries are respected.
- Constitution compliance is confirmed.

## Governance

This constitution governs all backend specifications, implementation plans, tasks, source code,
and AI-generated changes. It supersedes conflicting practices, conventions, or guidance documents.

**Deviations.** Any deviation from this constitution MUST include:

- Explicit justification.
- Impact assessment.
- Documented alternatives.
- Project team approval.
- Updated tests and documentation.

**Amendment procedure.** Amendments MUST be proposed as a change to this file with a Sync Impact
Report, reviewed by the project team, and approved before taking effect. Dependent specs, plans,
and tasks MUST be re-checked against the amended principles.

**Versioning policy.** Amendments MUST follow Semantic Versioning:

- MAJOR: Backward-incompatible removal or redefinition of a principle or governance rule.
- MINOR: A new principle or section, or materially expanded guidance.
- PATCH: Clarifications, wording, and typo fixes with no semantic change.

**Compliance review.** Every implementation plan MUST pass a Constitution Check before design and
again after design. Every code review MUST verify compliance with the principles affected by the
change, and violations MUST be resolved or recorded as approved deviations before merge.

**Non-weakening clause.** Child safety, transparency, privacy, and prohibited surveillance
restrictions MUST NOT be weakened by any amendment or deviation.

### Recorded deviations

Approved deviations are listed here with the date of approval. A deviation is not an amendment:
the principles and this constitution's version are unchanged.

- **D-1 (approved 2026-12-10): `ogk.policy/1` keeps its schema value across a behaviour change
  (Principle IV, breaking changes; agent-sync-protocol §11).**
  - *Change*: Contract Pack v1.4.0 reorders the signed `precedence` array to `EXEMPTION` >
    `LOCK_COMMAND` > `SCHEDULE_OR_QUOTA` > `ALLOW_RULE` > `BLOCK_RULE` > `CATEGORY_BLOCK` >
    `DEFAULT_ALLOW` (time limits are absolute; spec FR-108, clarifications of 2026-12-10). An
    agent that hard-coded the old order would enforce differently, so this is a behaviour change.
  - *Justification*: no production agent has consumed `ogk.policy/1`; only synthetic smoke
    devices have, and all of them are revoked. The order has always been carried in the signed
    document, so an agent that reads it (as the contract requires) needs no schema switch.
  - *Impact*: the published golden vectors and the signed-envelope example were regenerated once
    and re-pinned (tests/contract_pack/test_examples.py); the server signs the new array from
    its next release. Child safety is strengthened, not weakened: allow rules no longer pass a
    lock, bedtime or an exhausted quota.
  - *Alternatives*: `ogk.policy/2` with a migration window serving both schemas (rejected: no
    consumer to migrate, and two schemas to sign, test and serve for nothing); keeping the old
    order (rejected: it let an allowed site through at bedtime).
  - *Approval*: project owner, 2026-12-10. *Documentation*: Contract Pack README v1.4.0 with a
    note for the agent team; spec, research R-19 and R-53, and tasks T132 and T341. The next
    breaking change to the signed document after any production agent exists MUST use a new
    `schema` value.

**Status**: Proposed — Pending Team Ratification

**Version**: 1.1.0 | **Ratified**: TODO(RATIFICATION_DATE): pending formal team ratification | **Last Amended**: 2026-12-07
