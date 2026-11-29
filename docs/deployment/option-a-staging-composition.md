# Option A: environment-aware composition for health-only staging

- **Status:** **Architecture approved** by the project owner on 2026-11-29. **Not implemented.**
  Tracked as **T257** in `tasks.md`: after M0 closure, finished and reviewed before T066.
- **Date:** 2026-11-29
- **Related:** [ADR-0021](../adr/0021-fastapi-cloud-staging.md),
  [FastAPI Cloud staging](fastapi-cloud.md)

## Goal

Local development, testing, and production compose the full application. Cloud staging composes
**health only**: no business routes, services, principal resolvers, or jobs, and **no Phase 3
database migrations**. One application factory.

## The gap today

The current gate inspects **routes only**. In a scratch copy with a placeholder migration `0002`
and a placeholder job, and no new route, the staging build started, **applied the migration,
created the table, and started the job**; `ready` returned 200.

Phase 3 reaches that state before it adds a route: T066 (migration `0002_households`) precedes
T070 (routers). So T066 now depends on T257.

**Until T257 is implemented and reviewed, deploy only M0-based builds to cloud staging.** This rule
is procedural; no code enforces it.

## Mandatory protections (approved)

Cloud health-only staging must:

1. Register only the approved health routes, and keep the request-level health-only allowlist.
2. Exclude all business services, authentication handlers, and background jobs.
3. Fail closed on unexpected routes, services, jobs, or database revisions.
4. Use an explicitly approved database revision, initially `0001`.
5. Never migrate to the latest business schema automatically.
6. Initialize an **empty** database only to the approved revision.
7. Reject an existing database at any other revision.
8. Never downgrade a database automatically.
9. Keep readiness consistent with the approved revision.

Local development and production keep their schema-at-head requirement (testing does too). The
regression tests are written **before** the implementation.

## Design

### Exposure profile

A read-only property on `Settings`, derived from the validated environment:
`staging` → `HEALTH_ONLY`; every other environment → `FULL`. There is deliberately **no
environment variable** that selects or widens it.

### Step 1. Pin the staging schema (needed first)

A constant `STAGING_APPROVED_REVISION = "0001"` sits beside the staging allowlist. Raising it is a
reviewed change that needs a new approval. Before migrating, staging reads the database's current
revision:

| Database state | Action |
|---|---|
| empty (no application tables and no revision) | migrate to the approved revision, never `head` |
| at the approved revision | start; change nothing |
| any other revision: older, newer, or unknown | refuse startup; **no upgrade and no downgrade** |
| application tables without a revision | refuse startup |

Staging readiness and the startup check expect the approved revision. Other environments still
require `head`. Raising the approved revision makes an existing staging database unacceptable: use
a new `OGK_DATA_DIR`, which is consistent with disposable storage (STG-3).

Later revision files are still part of the upload; they are not applied. Business models exist in
code without tables on staging, which is acceptable only because nothing on staging uses them.

### Step 2. Compose by profile, in the existing factory

- `create_app` always mounts `health.router`. For `FULL` only, it calls one composition function,
  `register_business_routes(api, container)`. Each later story adds its routers there and nowhere
  else.
- `bootstrap` splits job registration into `register_platform_jobs` (all profiles) and
  `register_business_jobs` (`FULL` only). The same split applies to principal resolvers and
  business services. M0 registers no jobs.
- Business modules do not read the profile. Only the composition root does, so Clean Architecture
  and module boundaries are unaffected. The 15 import contracts must still pass.
- `PORT_BINDINGS` and its wiring test keep covering the `FULL` profile.

### Step 3. Fail closed

For `HEALTH_ONLY`, startup is refused when any of these is true, checked **before** jobs start:

| Check | Allowed on staging |
|---|---|
| Effective routes, using `iter_route_contexts` (existing check) | health, plus docs only if enabled |
| `container.jobs.names` | an explicit allowlist, empty today |
| Registered principal resolvers (authentication handlers) | none |
| Constructed business services | none |
| Database revision | the approved revision |

`ApprovedRoutesMiddleware` stays unchanged as defence in depth: it returns 404 for every other
path and refuses all WebSockets. `ManagedEdgeMiddleware` stays unchanged.

### Limits of these checks

They cannot detect work started outside the job runner, import-time side effects, or code inside a
health endpoint. Review remains necessary for `main.py`, `bootstrap.py`, `asgi.py`, and
`platform/health.py`.

## Tests, written first

1. With a later revision present, an empty staging database is initialized to the approved revision
   only, and `ready` is 200.
2. A staging database at an older, newer, or unknown revision, or with tables but no revision,
   refuses startup, and its schema is unchanged afterwards.
3. Staging readiness reports 503 if the revision is not the approved one.
4. Development, testing, and production still require `head`.
5. With business routers, services, resolvers, and jobs registered for `FULL`: staging has exactly
   the health routes, constructs no business service, and starts no job; the other environments
   have all of them.
6. Forcing an unapproved route, service, resolver, or job into the staging profile refuses startup
   **before** any job starts.
7. No environment variable changes the profile or the approved revision.
8. Authentication paths return 404 and WebSockets close with 1008 on staging.
9. The existing staging tests still pass once US1 routers exist. Today, one placeholder route makes
   20 of them fail.

Tests 1, 2, 5, and 6 provide the **STG-4 condition**: automated proof that staging cannot execute
business migrations, initialize business services, or start business jobs.

## Sequence and tracking

Tracked as **T257** (estimate 6 h): one change after M0 closure and before T066. `tasks.md` now has
257 tasks. T257 depends on T044, T047, T049, and T054; T066 depends on T257. With the
implementation, research R-38 and ADR-0021 are amended, because enforcement changes from "refuse a
build with business routes" to "never compose business features on staging".

Rollback: revert the change. Staging then returns to M0-based builds only.

## STG-4 reassessment (overlapping instances)

**Decision (project owner, 2026-11-29):** shipping inactive Phase 3 source code and unapplied
migration files is **conditionally acceptable**, only after automated tests demonstrate that
staging cannot execute business migrations, initialize business services, or start business jobs.
This does **not** authorize deploying stateful business features. Until T257 is implemented and
reviewed, deploy only M0-based builds.

| Question | Assessment once T257 holds |
|---|---|
| Does staging hold business state or run jobs? | No: pinned schema, no business jobs |
| What can overlapping instances do? | Serve health; each initializes only its own empty disk, to the pinned revision, under a per-disk lock |
| Is single-instance enforcement established? | **No**, and T257 does not provide it |

Reassess again before any business feature is composed on staging. That needs a platform guarantee
or distributed coordination, plus durable storage.

## STG-6 reassessment (client IPs)

Option A keeps authentication, IP rate limiting, and business audit operations unreachable on
staging. It does **not** make client addresses trustworthy. STG-6 stays blocking: the deployment
trusts every proxy ([finding F-1](fastapi-cloud.md#findings)), and uvicorn rewrites the client
address before the application runs, so application code cannot recover the true peer.

Unblocking needs **one** of these, then tests and a new approval:

1. **Verified trust boundary:** the platform states or demonstrates which addresses connect to the
   application, whether its edge **overwrites or appends** `X-Forwarded-For`, and whether the
   application can be reached around the edge. The server is then configured to trust only that.
2. **Approved alternative:** no security decision uses the client IP on staging; rate limiting uses
   another control, and audit records mark the source address as unverified.

**Untested hardening idea:** setting the app variable `FORWARDED_ALLOW_IPS=127.0.0.1` might
override the injected value, so uvicorn would ignore forwarded addresses from other peers.
Whether app variables take precedence is unknown, rate limits would then likely see only proxy
addresses, and it needs a redeployment. Do not apply it without approval.
