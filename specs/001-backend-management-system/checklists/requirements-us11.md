# Specification Quality Checklist: US11 – Usage Reports

**Purpose**: Validate specification completeness and quality before proceeding to planning
**Created**: 2026-12-20
**Feature**: [spec.md — User Story 11 section](../spec.md)

## Content Quality

- [x] No implementation details (languages, frameworks, APIs)
- [x] Focused on user value and business needs
- [x] Written for non-technical stakeholders
- [x] All mandatory sections completed

## Requirement Completeness

- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Requirements are testable and unambiguous
- [x] Success criteria are measurable (SC-040: p95 < 1 s; SC-041: byte-for-byte identical; SC-042: 0 writes/audit/log leaks)
- [x] Success criteria are technology-agnostic
- [x] All acceptance scenarios are defined (US11.1–US11.8)
- [x] Edge cases are identified (DELETED day, RETENTION day, partial week, time-zone change)
- [x] Scope is clearly bounded (Out of Scope: request history, quota history, admin access, audit writes)
- [x] Dependencies and assumptions identified (FR-028 heartbeat usage, US8 tombstones, US9 gap closure)

## Requirement Coverage

| Requirement | Scenario(s) | Notes |
|---|---|---|
| FR-068 | US11.1, US11.7 | Four reports + quota today; no request history |
| FR-069 | US11.4 | Range ≤ 92 d, no pagination |
| FR-070 | US11.1, US11.5, US11.6 | Deduplication + UNAVAILABLE exclusion |
| FR-071 | US11.3 | DNS_LOOKUP_COUNT, stable tie order |
| FR-072 | US11.2, US11.7 | One code path; child-view/screen-time gap closed |
| FR-138 | US11.5, US11.6 | DELETED/RETENTION rules, RETENTION wins |
| FR-139 | US11.8 | DST-correct bucketing, time-zone-change edge case |
| FR-140 | US11.1 | app_stop durations + app_start launch counts |
| FR-141 | SC-042 | No audit, no log leakage of subjects/domains |
| FR-142 | US11.4 | 404/403/422 access rules |
| SC-040 | perf test | p95 < 1 s on 1 vCPU/512 MiB, 500 k events |
| SC-041 | byte test | Parent == child-view, all four reports |
| SC-042 | audit/log test | 0 writes, 0 log leaks, quota_sec null past today |

## Feature Readiness

- [x] All functional requirements have clear acceptance criteria
- [x] User scenarios cover primary flows and critical edge cases
- [x] Feature meets measurable outcomes defined in Success Criteria
- [x] No implementation details leak into specification

## Notes

- US9 stays `pending` in the manifest (FR-028 child gap); US11 delivery closes it;
  tests/traceability/manifest.yml will be updated when US11 is marked `done`.
- The `checklists/requirements.md` master checklist is not superseded by this file.
