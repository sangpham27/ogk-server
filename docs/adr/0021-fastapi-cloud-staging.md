# ADR-0021: FastAPI Cloud staging environment

- **Status**: **Accepted, for staging only**, with the conditions below
- **Date**: 2026-11-29 (approved by the project owner)
- **Decision record**: [research.md § R-38](../../specs/001-backend-management-system/research.md)
- **Profile, operations, and exception conditions**:
  [docs/deployment/fastapi-cloud.md](../deployment/fastapi-cloud.md#approved-exceptions)

## Decision

FastAPI Cloud hosts a staging environment with managed TLS and disposable SQLite storage. Only the
M0 health endpoints are deployed. Exceptions STG-1 – STG-7 are approved for staging only.

## Reassessment is required before

- deploying any stateful business feature (STG-4);
- deploying authentication: trusted proxy handling must be verified, or an alternative explicitly
  approved and implemented (STG-6);
- building a staging agent: the approved hostname must be recorded (STG-1).

## Not changed

Production architecture (ADR-0002, ADR-0006, and the pinning design in R-13), the constitution,
the spec requirements, and the agent contracts. This decision does not make any part of the system
production ready.

## Later decisions (project owner, 2026-11-29)

- The deployment is **conditionally accepted** as health-only staging, subject to the open items.
  This is not production readiness.
- **STG-1** applies only to `ogk-server-527cb4e6.fastapicloud.dev`, in a dedicated staging agent
  build. Certificate-chain and hostname validation stay on. Production pinning is unchanged.
- **Option A** is the preferred way to keep staging health-only once business features exist,
  subject to a separate implementation review (architecture approval below):
  [plan](../deployment/option-a-staging-composition.md). Not implemented.
- **Known limit of the current enforcement:** the gate covers routes only, not migrations or jobs.
  Until Option A is implemented, only builds without Phase 3 changes may be deployed.
- Authentication, IP-based rate limiting, and business audit operations stay unavailable on cloud
  staging until the client-IP trust boundary is verified.
- **Option A's architecture is approved** (2026-11-29), with mandatory protections including an
  approved staging database revision (initially `0001`) and no automatic upgrade past it or
  downgrade. Tracked as **T257**; not implemented.
- **STG-4:** shipping inactive Phase 3 code and unapplied migrations is conditionally acceptable
  only after T257's tests prove staging cannot execute business migrations, initialize business
  services, or start business jobs. Until T257 is implemented and reviewed, only M0-based builds
  are deployed. Stateful business features are not authorized.
- **STG-6** remains blocking.
- **M0 Foundation is closed — health-only staging** (2026-11-29), with synthetic data only
  ([closure record](../acceptance/m0-closure.md)). This supersedes the conditional acceptance
  above. It does not authorize production use, cloud authentication, business endpoints, or real
  child data. The conditions in this decision still apply, T257 is not implemented, and several
  findings remain unresolved.
- **T257 accepted** (2026-11-29) on local gates and review; **not deployed or verified on cloud
  staging**. Enforcement changes from "refuse a build with business routes" to "never compose
  business features on staging", with the schema pinned to revision `0001` and its structure
  ([details](../deployment/option-a-staging-composition.md#as-implemented)). The route gate stays.
  This enables no business feature, and every deployment still needs explicit approval.
