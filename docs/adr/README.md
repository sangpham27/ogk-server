# Architecture Decision Records

Each ADR is a short record. The full context, rationale, alternatives, and trade-offs live in
the referenced research.md section, which is the single source of truth (finding U2).

| ADR | Decision | Source |
|---|---|---|
| [ADR-0001](0001-synchronous-sqlalchemy-fastapi-thread-pool.md) | Synchronous SQLAlchemy + FastAPI thread pool | research.md § R-01 |
| [ADR-0002](0002-single-process-deployment-in-memory-connection-registry.md) | Single-process deployment, in-memory connection registry | research.md § R-02 |
| [ADR-0003](0003-module-consolidation-14-requested-capabilities-12-modules.md) | Module consolidation: 14 requested capabilities → 12 modules | research.md § R-04 |
| [ADR-0004](0004-module-boundaries-and-the-public-interface-rule.md) | Module boundaries and the public-interface rule | research.md § R-05 |
| [ADR-0005](0005-transactions-across-modules-and-post-commit-notifications.md) | Transactions across modules and post-commit notifications | research.md § R-06 |
| [ADR-0006](0006-device-credentials.md) | Device credentials | research.md § R-10 |
| [ADR-0007](0007-child-view-authorization-without-exposing-device-credentials.md) | Child-view authorization without exposing device credentials | research.md § R-11 |
| [ADR-0008](0008-policy-integrity-ed25519-signatures-not-hmac.md) | Policy integrity: Ed25519 signatures, not HMAC | research.md § R-16 |
| [ADR-0009](0009-policy-versions-effective-policy-and-anti-rollback-revision.md) | Policy versions, effective policy, and anti-rollback revision | research.md § R-18 |
| [ADR-0010](0010-policy-propagation-within-60-seconds.md) | Policy propagation within 60 seconds | research.md § R-20 |
| [ADR-0011](0011-command-lifecycle-ordering-and-supersession.md) | Command lifecycle, ordering, and supersession | research.md § R-22 |
| [ADR-0012](0012-event-idempotency-and-separate-sync-metadata.md) | Event idempotency and separate sync metadata | research.md § R-23 |
| [ADR-0013](0013-screen-time-measurement-source-and-report-semantics.md) | Screen-time measurement source and report semantics | research.md § R-25 |
| [ADR-0014](0014-deletion-without-restoration.md) | Deletion without restoration | research.md § R-26 |
| [ADR-0015](0015-api-idempotency-every-guarantee-is-persisted.md) | API idempotency: every guarantee is persisted | research.md § R-31 |
| [ADR-0016](0016-no-restoration-of-deleted-data-from-backups.md) | No restoration of deleted data from backups | research.md § R-32 |
| [ADR-0017](0017-acyclic-module-dependency-graph-and-consumer-owned-ports-fix.md) | Acyclic module dependency graph and consumer-owned ports (fixes D1, D2) | research.md § R-33 |
| [ADR-0018](0018-progressive-quality-gates-fixes-q1.md) | Progressive quality gates (fixes Q1) | research.md § R-34 |
| [ADR-0019](0019-contract-pack-v1-in-week-1-fixes-i1-g3.md) | Contract Pack v1 in week 1 (fixes I1, G3) | research.md § R-35 |
| [ADR-0020](0020-key-management-cli-fixes-g1.md) | Key management CLI (fixes G1) | research.md § R-36 |
| [ADR-0021](0021-fastapi-cloud-staging.md) | FastAPI Cloud staging environment (Accepted, staging only) | research.md § R-38 |
