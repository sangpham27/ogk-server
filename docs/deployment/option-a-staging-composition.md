# Option A: environment-aware composition for health-only staging

- **Status:** **Proposed implementation plan, for review before T070.** Option A is approved as the
  preferred architecture, subject to this review. Nothing here is implemented.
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
T070 (routers). So this plan, or at least step 1, must land **before T066 reaches any build that is
deployed**, which is earlier than T070.

**Interim rule until then:** deploy to cloud staging only builds that contain **no Phase 3
change**, meaning the M0 commits and their fixes. This rule is procedural; no code enforces it.

## Design

### Exposure profile

A read-only property on `Settings`, derived from the validated environment:
`staging` → `HEALTH_ONLY`; every other environment → `FULL`. There is deliberately **no
environment variable** that selects or widens it.

### Step 1. Pin the staging schema (needed first)

- A constant `STAGING_APPROVED_REVISION = "0001"` beside the staging allowlist.
- Staging migrates to **that revision**, not to `head`. Other environments are unchanged.
- Staging readiness and the startup check expect the approved revision.
- A database at any other revision, including a newer one, refuses startup.
- Raising the constant is a reviewed change that needs a new approval.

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
| Registered principal resolvers | none |
| Database revision | the approved revision |

`ApprovedRoutesMiddleware` stays unchanged as defence in depth: it returns 404 for every other
path and refuses all WebSockets. `ManagedEdgeMiddleware` stays unchanged.

### Limits of these checks

They cannot detect work started outside the job runner, import-time side effects, or code inside a
health endpoint. Review remains necessary for `main.py`, `bootstrap.py`, `asgi.py`, and
`platform/health.py`.

## Tests, written first

1. With a later revision present, staging applies only the approved revision and `ready` is 200.
2. Development and production still require `head`.
3. A staging database at another revision refuses startup.
4. With business routers, jobs, and resolvers registered for `FULL`: staging has exactly the
   health routes, no jobs, and no resolvers; development, testing, and production have all of them.
5. Forcing an unapproved job or resolver into the staging profile refuses startup.
6. No environment variable changes the profile.
7. Authentication paths return 404 and WebSockets close with 1008 on staging.
8. The existing staging tests still pass once US1 routers exist. Today, one placeholder route
   makes 20 of them fail.
9. A guard test fails when the migration head moves past the approved revision **without** the pin
   behaving as in test 1.

## Sequence and tracking

Steps 1 – 3 form one change, made after M0 closes and before T066. `tasks.md` has no task for it.
Adding one changes the baseline of 256 tasks, so that edit is **not made** and needs approval.
Also needed after approval: an amendment to research R-38 and ADR-0021, because enforcement changes
from "refuse a build with business routes" to "never compose business features on staging".

Rollback: revert the change. Staging deployments then return to the interim rule.

## STG-4 reassessment (overlapping instances)

| Question | Assessment under this plan |
|---|---|
| Does staging hold business state or run jobs? | No: pinned schema, no business jobs |
| What can overlapping instances do? | Serve health; each migrates its own disk to the pinned revision under a per-disk lock |
| Is single-instance enforcement established? | No, and this plan does not provide it |

**Recommendation:** keep STG-4 exactly as approved (M0 health testing only). Reassess again before
any business feature is composed on staging; that needs a platform guarantee or distributed
coordination, plus durable storage.

**Decision for the reviewer:** does shipping Phase 3 code and unapplied migration files in the
upload count as "deploying stateful business features"? This plan assumes it does **not**, because
nothing is composed, scheduled, or migrated.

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

## Open decisions

1. Pin the staging schema (recommended), or refuse to start when `head` moves? Refusing is simpler
   but stops staging from following `main`.
2. The STG-4 question above.
3. Add a task to `tasks.md`?
