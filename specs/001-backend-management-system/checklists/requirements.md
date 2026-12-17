# Specification Quality Checklist: OpenGuard Kids Backend Management System

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-11-28
**Feature**: [spec.md](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs)
- [x] Focused on user value and business needs
- [x] Written for non-technical stakeholders
- [x] All mandatory sections completed

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable
- [x] Success criteria are technology-agnostic (no implementation details)
- [x] All acceptance scenarios are defined
- [x] Edge cases are identified
- [x] Scope is clearly bounded
- [x] Dependencies and assumptions identified

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

## Notes

- Iteration 1: 3 [NEEDS CLARIFICATION] markers remain (FR-010 parent provisioning, FR-011
  child-view authentication, FR-027 quota scope across devices).
- Iteration 2 (2026-11-28): Resolved — Q1: administrator-provisioned parent accounts; Q2: child view
  via enrolled device identity; Q3: per-device quotas. Related FRs, entities, edge cases, Story 12,
  and assumptions updated. All items pass.
- Iteration 3 (2026-11-29, plan review): Accepted G-1 … G-6.
  - Added FR-087 and FR-088 (account disable, enable, and purge), NFR-016 (persisted retry
    safety), and SC-014.
  - Amended FR-038 (offline exemptions), FR-066 (inactive device → conflict), FR-068
    (screen-time source), FR-075 (IP redaction), FR-078 (retention periods), FR-080 and FR-082
    (usage deletion, backup restore).
  - Added 18 acceptance scenarios and a Requirement-to-Acceptance Traceability table. A script
    confirmed that all 90 FRs are mapped to scenarios and to tests in plan.md. (Since the
    post-analysis remediation, the authoritative requirement → test mapping is in tasks.md.)
  - Added the Device Daily Usage entity.
  - 16/16 items pass; no regressions.
- TLS 1.2, SHA-256 executable hashes, and certificate pinning are kept as stated business/security
  requirements from the input and the constitution, not as technology choices.
- The other 11 items from the input's "Clarifications Required" list are recorded as explicit,
  provisional defaults in the Assumptions section, to be confirmed with `/speckit-clarify`.
- Items marked incomplete require spec updates before `/speckit-clarify` or `/speckit-plan`
- Iteration 4 (2026-11-29, post-analysis remediation):
  - FR-073 clarified: the request-triggered actor and IP are recorded, never invented (C1).
  - New acceptance scenario US3.10 (old numbering; now US3.1).
  - SC-002 split into a backend part and an external hands-on-time part (L2).
  - No requirement was removed or weakened.
  - Proposals P-1 (dataset-change audit), P-2 (pending-request expiry), and P-3 (structured
    authorization) are recorded as pending approval and are not yet part of the spec.
  - 16/16 items pass; no regressions.
- Iteration 5 (2026-11-29, decisions applied):
  - P-4 option A: full scope is kept and the completion date extended. The schedule is not
    defined in the spec.
  - P-1: FR-073 and FR-075 extended; new scenario US7.7.
  - P-2: new FR-064a, FR-078 updated, new scenario US10.8.
  - P-3: contract-level change only.
  - 16/16 items pass; no regressions.
- Iteration 6 (2026-12-07, User Story 3 rewritten):
  - US3 replaced by 23 scenarios in groups A–H, with edge cases, scope notes and out-of-scope items.
  - New FR-089 – FR-100. FR-023, FR-024, FR-026, FR-038, FR-039, FR-040, FR-041 and FR-044
    extended. New SC-015 – SC-019. New entities Device Override and Effective Device Policy.
  - US2.18 (close 4403) and the US2 out-of-scope item on policy delivery are marked as completed
    by US3, not removed.
  - 4 [NEEDS CLARIFICATION] markers are open, kept as written by the author: offline mode and N
    (US3.20), child-view access to policy and history (US3.23), filter scope, and category
    budgets. This is above the limit of 3, by the author's choice.
  - Status codes, `VERSION_CONFLICT`, Ed25519 and close code 4403 are kept as contract-level
    terms, as earlier stories already use them.
  - 15/16 items pass. The open item is the clarification markers.
- Iteration 7 (2026-12-07, author review: the contract and earlier decisions win):
  - US3.4 uses `field`/`issue`.
  - Identical republish is an ordinary publish (new version, 201); that edge case is deleted and
    FR-091 rewritten.
  - US3.6: child view on a publish route gets 401.
  - US3.17: usage and quotas are per device, with a labelled sum.
  - US3.18/19: backfill of at most 7 entries, local dates today − 7 … today + 1.
  - US3.2/21: audited per data-model.md (no hash_version); open item for the plan.
  - US3.23 resolved by FR-011/FR-075 (marker removed).
  - US3.3 names the warning thresholds and grace period (FR-025).
  - Contract Pack v1.3.1 declares 503 on the three policy write routes.
  - FR-089 – FR-100 and SC-015 – SC-019 are in the traceability manifest as pending.
  - 3 markers remain: offline mode and N, filter scope, category budgets. 15/16 items pass.
- Iteration 8 (2026-12-10, User Story 4 rewrite, author's text kept as written):
  - US4 replaced: 17 scenarios in groups A – H; US4.1 – US4.5 are regression of Story 3, mapped to
    FR-026, FR-030, FR-034, FR-036, FR-038 and US3.1 – US3.4, US3.7 (no new FRs).
  - Added FR-101 – FR-110 (normalisation, dataset, provenance and idempotent load, category
    expansion, size limit and compile-once, dataset update as a system change, precedence,
    application rule mode, `PolicyView.exemptions`) and SC-020 – SC-023; Key Entities use the
    data-model names; manifest lists them under US4 as pending.
  - Compile time 1 s stays in SC-021 only.
- Iteration 9 (2026-12-10, Clarifications — Session 2026-12-10 (US4), author decisions in place of
  `/speckit-clarify`):
  - Markers resolved: 20 per category; precedence is the contract's array (no specificity or
    hash-over-name tie-break); ALLOW and BLOCK application rules side by side.
  - Server validates and never normalises (US4.6 – US4.8, FR-101, FR-102); allow + block on one
    domain is `DUPLICATE`; issue codes `INVALID_EXE_NAME`, `INVALID_SHA256`, `INVALID_HOSTNAME`
    (kept as deployed since User Story 3; not renamed).
  - `GAMING` in US4.15; one category per domain (edge case dropped); exemptions use `label` and
    `purpose`; dataset editing delivered by User Story 12; FR-107 origin internal only.
  - Contract Pack v1.3.9 (documentation only): issue codes, 1 MiB document, category subdomains,
    precedence examples. 0 markers; 16/16 items pass.
- Iteration 10 (2026-12-10, plan approval): FR-107 and SC-022 record one `DATASET_CHANGED` per
  affected child policy (not per household). Contract Pack v1.3.10: `UNCLASSIFIED` meaning and
  Dashboard warning, IP-literal rule, `hello` SHOULD-fetch, populated-categories vector. 16/16
  items pass.
- Iteration 11 (2026-12-13, US6 rewrite):
  - The 3 [NEEDS CLARIFICATION] markers of the author's US6 draft were resolved in
    "Clarifications — Session 2026-12-13 (US6)": UNLOCK lifts only the command lock;
    `GRANT_EXTRA_TIME` extends the daily quota only; a newer LOCK or UNLOCK supersedes older
    open ones (the contract's wider rule).
  - The contract's names and values replace the draft's fallbacks (`GRANT_EXTRA_TIME`,
    `SUPERSEDED`, failure codes, delivery over WebSocket and heartbeat). Contract Pack v1.5.0
    (additive, parent routes only) adds 429 (10 commands per device per minute) and 503 to
    `issueCommand`; the draft's daily grant cap was dropped.
  - Added FR-115 to FR-121 and SC-027 to SC-029; US6 has 20 scenarios. The traceability rows and
    the manifest (US6 stays pending) were updated.
  - SC-004 was deliberately relaxed from "every command within 5 s" to "p95 ≤ 5 s over 20 trials
    per type" (author's decision, 2026-12-13).
  - 16/16 items pass; no [NEEDS CLARIFICATION] markers remain.
- Iteration 12 (2026-12-13, US7 rewrite):
  - The author's draft offered two options for the child view (with or without the source
    address). The author decided: the child sees it, as the parent does (brief F4 + NT5).
    Recorded in "Clarifications — Session 2026-12-13 (US7)"; the 2026-11-29 answer, US3.23 and
    FR-075 were rewritten. Contract Pack v1.6.0 (child view only: the descriptions of
    `childViewPolicyHistory` and `PolicyAuditRecord.source_ip`; no schema change) applies it.
  - The contract's route shape is used for the parent's history (`listPolicyHistory`, per child
    with a device filter); its record has no origin field, so US7.2 says the origin is stored
    but not returned. The parent's household-audit read route is out of scope (not in the
    contract).
  - Done vs new corrected against the code: the security event store and most event types
    already exist (US1, US2, US6). New: the parent route, the child's source address, a
    security event for a parent's device revocation, and the 1-year retention job.
  - Added FR-122 to FR-125 and SC-030 to SC-032; US7 has 10 scenarios; the traceability rows
    and the manifest (US7 stays pending) were updated.
  - 16/16 items pass; no [NEEDS CLARIFICATION] markers remain.
- Iteration 13 (2026-12-14, US8 rewrite):
  - The author's draft was checked against Contract Pack v1.6.0, the code, research R-26/R-32 and
    data-model.md first. One contract gap: `requestActivityDeletion` declared no 503, and the
    household audit had no action for the request. The author chose to audit it
    (`ACTIVITY_DELETION_REQUESTED`, client IP, identifiers and range only): Contract Pack v1.7.0
    (parent routes only) declares the 503. Wording fixes in the same version: the heartbeat
    example in agent-sync-protocol §6 and the `/health/ready` description. A household-level list
    of deletion requests is deferred (Assumptions).
  - The contract's values replace the draft's where they differ: ranges as well as "all"
    (tombstones act as the per-child watermark); idempotency by `Idempotency-Key`; a child
    deletion covers earlier activity deletions; revoked or removed devices are `UNCONFIRMABLE`.
  - The author kept the restore design: the deletion journal is re-applied at every start before
    readiness (503 until then), and it must cover the oldest restorable backup or the start
    refuses an older database. R-32 changes at plan time.
  - Checked in the code: audit records hold no child-profile values (`"[changed]"` markers,
    `CHILD_DELETED` identifiers only; policy content has no profile field). Daily usage has no
    90-day retention yet although PRIVACY.md promises it: in scope (FR-078). No test compares
    PRIVACY.md with the schema: added as FR-132.
  - Done vs new corrected against the code (purge waits for commands; daily-usage retention is
    new; `DELETION_PENDING`, `children.deleted_at`, `CHILD_DELETED` and `DELETED_RANGE` already
    exist).
  - Added FR-126 to FR-132 and SC-033 to SC-036; US8 has 15 scenarios; the traceability rows, the
    key entities (Deletion Request, Deletion Instruction, Deletion Watermark, Deletion Journal),
    the assumptions and the manifest (US8 stays pending) were updated.
  - 16/16 items pass; no [NEEDS CLARIFICATION] markers remain.
- Iteration 14 (2026-12-17, US10 rewrite):
  - The author's draft was checked against Contract Pack v1.7.0, the code, research P-2, TA-08,
    R-26 and R-31, data-model §3.8 and PRIVACY.md first. The contract has no message field from
    the child, so the draft's stop condition did not apply.
  - The contract's values replace the draft's where they differ: at most 3 pending requests per
    type per device (TA-08), not one pending extra-time request per device; no rate limit and no
    429 (the author's choice: the pending cap and the `Idempotency-Key` bound abuse).
  - Contract Pack v1.8.0 (child view and parent API only; the agent protocol is unchanged): the
    reported host is normalised to its registrable domain; approve and reject declare 503
    `CLIENT_ADDRESS_UNAVAILABLE` and 422 for the parent's note, which follows the character rules
    of policy rule reasons; the pending-cap wording says "per device".
  - The parent's optional note is kept and shown to the child; PRIVACY.md will list it with the
    `child_requests` columns (enforced by the privacy-notice check, FR-132).
  - Done vs new corrected against the code: the `child_requests` module is empty layers only;
    `remote_commands.child_request_id` is in the contract but not yet in the database; no
    household audit action exists for a decision (migration 0010 rebuilds the table, as 0008
    and 0009 did); `retention_operational` exists and is extended. The child view is no longer
    strictly read-only: submitting a request is its only write.
  - US10.8 no longer mentions deletion-only devices: a deleted child's requests are deleted with
    the child (US10.13), so they cannot be approved.
  - FR-063, FR-065, FR-066 and FR-067 extended; added FR-133 to FR-137 and SC-037 to SC-039; US10
    has 13 scenarios in groups A – D; the traceability rows (including FR-008, FR-009 and FR-011,
    renumbered) and the manifest (US10 stays pending) were updated.
  - 16/16 items pass; no [NEEDS CLARIFICATION] markers remain.
