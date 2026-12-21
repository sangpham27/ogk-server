# Quickstart & Validation Guide

**Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contracts**: [contracts/](./contracts/)

This guide shows how to run the backend locally and prove each user story end to end. It covers
validation only; implementation details live in `tasks.md` and the source code.

## 1. Prerequisites

- Python 3.11+ (CI uses 3.12) and [uv](https://docs.astral.sh/uv/) ≥ 0.4
- Docker 24+ (optional, for the production-like run)
- `mkcert` (optional, for local TLS)
- No real children's devices. Use **only** the simulated agent (`tests/agent_sim`) or a test VM
  with the real agent (Constitution XIII).

## 2. Setup

```bash
uv sync --frozen                       # installs runtime + dev deps from uv.lock
cp .env.example .env                   # then generate dev keys:
uv run ogk keys generate --env-file .env   # writes OGK_DATA_KEYS, OGK_INDEX_KEY, OGK_POLICY_SIGNING_KEY (dev only)
uv run alembic upgrade head            # creates ./data/ogk.sqlite3 (WAL) with seed classifications/exemptions
uv run ogk admin create --email admin@example.test   # prompts for password (≥10 chars)
```

Required configuration is listed and validated at startup. See `.env.example`:

- `OGK_ENV`;
- `OGK_DATABASE_PATH`;
- `OGK_DATA_KEYS` and `OGK_ACTIVE_DATA_KEY_ID`;
- `OGK_INDEX_KEY`;
- `OGK_POLICY_SIGNING_KEY`;
- `OGK_TLS_CERT` and `OGK_TLS_KEY` (production);
- `OGK_TRUSTED_PROXIES`;
- `OGK_CORS_ORIGINS`.

**Behind a reverse proxy:** set `OGK_TRUSTED_PROXIES` to the proxy's own address, as the server
sees it. `X-Forwarded-For` is honored only from those addresses; from anyone else it is ignored and
the peer address is recorded in security and audit records. Start the server with `ogk serve`, and
don't add `--proxy-headers`, `--forwarded-allow-ips` or `FORWARDED_ALLOW_IPS`. See
`docs/deployment/client-ip.md`.

## 2a. Contract Pack v1 (for external teams)

`docs/contract-pack/v1/` holds the frozen contracts, example payloads, the Ed25519 golden vectors
(test-only key), test TLS pins, and the exemption baseline (research R-35). Validate it with
`uv run pytest tests/contract_pack`. External sign-off is tracked in
`docs/contract-pack/v1/SIGNOFF.md`.

Key rotation (R-36): `uv run ogk keys status`, then `uv run ogk keys reencrypt`. Retired keys stay
decrypt-only while any append-only audit or security row still references them.

## 3. Run

```bash
# development (HTTP on loopback only — refused when OGK_ENV=production)
uv run ogk serve --reload

# production-like, TLS ≥1.2, single worker (required — research R-02)
docker compose up --build              # mounts ./data → /data, ./certs → /certs; runs migrations then uvicorn --workers 1

# negative check: multi-worker configurations are refused (exit code 78, nothing served)
OGK_ENV=production WEB_CONCURRENCY=2 uv run ogk serve      # → refused: worker count must be 1
# a second instance on the same data directory is refused (instance lock held)
```

- OpenAPI UI: `https://localhost:8443/api/v1/docs` (disabled when `OGK_ENV=production` unless
  `OGK_EXPOSE_DOCS=true`)
- Health: `GET /api/v1/health/live` and `GET /api/v1/health/ready`

## 4. Quality Gates (same as CI)

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy src
uv run lint-imports                    # Clean Architecture + module-boundary contracts
uv run pytest -m "not perf and not e2e_agent"     # `red` tests run as strict expected failures (R-34)
uv run python scripts/check_traceability.py --mode milestone   # progressive; --mode release at release
uv run pytest -m perf tests/perf       # SC-015 propagation, 300-socket memory; JSON reports in build/perf
uv run python scripts/check_performance.py                     # nightly; --mode release at release
uv run alembic upgrade head && uv run alembic downgrade base && uv run alembic upgrade head
uvx pip-audit                          # dependency vulnerabilities
```

Coverage ≥ 80 % applies to the packages the manifest marks implemented, and to all of `src/ogk`
at release (R-34).

Useful markers:

- `unit`, `integration`, `api`, `ws`, `security`, `privacy`;
- `red(story="USn")` for RED-phase tests of the active story. A `done` story has none;
- `concurrency` (thread races on a file DB);
- `sim_agent` (simulated agent, backend only);
- `perf` (latency targets);
- `e2e_agent` (real Windows agent in a VM, run manually).

## 5. Validation Scenarios

Each scenario maps to a spec user story and has an automated test with the same id under
`tests/acceptance/`. Run all of them with `uv run pytest tests/acceptance -m "not e2e_agent"`.
The manual steps below use `httpie`-style pseudo-requests against the REST contract
([openapi.yaml](./contracts/openapi.yaml)).

| # | Story | Steps | Expected |
|---|---|---|---|
| Q1 | US1 Accounts & isolation | Admin `POST /admin/parents` ×2 → each parent logs in with temp password → `POST /auth/password` → `POST /children` | 403 `PASSWORD_CHANGE_REQUIRED` before change; children visible only to owner; cross-parent `GET /children/{id}` → **404** |
| Q2 | US1 Lockout | 5× wrong password → correct password; then an unknown e-mail | 6th attempt → **401** `INVALID_CREDENTIALS`, identical to the unknown e-mail (no `Retry-After`); succeeds after 15 min; the counter is then reset (4 new failures do not lock); security events recorded (`LOGIN_FAILED`, one `ACCOUNT_LOCKED`). Evidence: `tests/acceptance/test_q01_q02_accounts.py`, `docs/evidence/t265-*.txt` |
| Q3 | US2 Enrollment | Parent `POST /children/{id}/enrollment-codes` (consent acknowledged) → sim agent `POST /device/enrollments` | 201 with tokens + signing key; second use of code → 400 `PAIRING_CODE_INVALID`; code after 10 min (clock advanced) → 400; access token refused after 15 min, refresh rotates it; a reused refresh token → 401 `REFRESH_REUSED` and the device is `REVOKED`; a refresh token past 90 days → 401 |
| Q4 | US2 Revocation | Sim agent connected on WS → parent `POST /devices/{id}/revoke`, then `DELETE /devices/{id}` | WS closed `4403` immediately (User Story 3); any `/device/**` call → 403 `DEVICE_REVOKED`, also days later for as long as the old credential would have been valid (revocation list); after removal the same computer enrolls again with a new code as a new device |
| Q5 | US3 Policy publish & propagation | Parent `POST /children/{id}/policy/versions` (expected_version = current); repeat with a sim agent that has **no** WebSocket (heartbeat only, virtual clock) | 201, version +1, `policy.updated` (only `effective_revision`) received by the sim agent, signature verifies with the enrollment key. **Acceptance target**: WebSocket path applied within 60 s in each of 20 trials (record the measured values; design estimate ≈ 8 s). Heartbeat path: `sync_required` on the **first** heartbeat after publish, then the fetch; the new version is held then (R-44, SC-015) |
| Q5a | US3 Signed delivery | Sim agent `GET /device/policy`, then again with `If-None-Match: "rev-<n>"`; flip each byte of the document in turn | 200 with `ETag: "rev-<n>"`, then **304**; every one-byte change fails verification and the agent keeps its last valid policy (SC-016); a revoked device → 403 `DEVICE_REVOKED` |
| Q5b | US3 Default policy & backfill | Create a child; separately, upgrade a database copy at 0004 that holds children to head (twice) | The new child has policy v1 at once, audited with the parent and request IP. After the upgrade every live child has exactly one v1, audited as `SYSTEM` with origin `migration:0005_policies`; the second upgrade adds nothing; `ogk audit verify` reports 0 breaks on both chains (SC-017) |
| Q5c | US3 Usage | Sim agent heartbeats with `usage` and `usage_backfill` (today − 7 … today + 1); then one entry dated today − 8, and separately one with 86 401 s | Device view shows `used_today_sec` and `remaining_today_sec` per device; the today − 8 entry is dropped silently (200, the other entries stored); the 86 401 s heartbeat → **422** and nothing from it is stored; the sim agent drops the entries named in `details[].field`, retries at once, and a publish made meanwhile still reaches it |
| Q6 | US3 Conflict & invalid | Two publishes with same `expected_version`; schedule of 335 chars; a publish through a path with no resolvable client IP | Second → **409** `VERSION_CONFLICT` with `details[0].context.current_version`; invalid → 422 with `field` and `issue`, previous version still served; no client IP → **503** `CLIENT_ADDRESS_UNAVAILABLE`, nothing stored |
| Q7 | US3 Anti-rollback & revoke race | Create device override (v1..v3) → remove override; publish and revoke the same device concurrently (both orders) | `effective_revision` strictly increases on each change; agent rejects any lower revision; after the revoke commits no `policy.updated` reaches the device, the socket closes `4403` (SC-018, SC-019) |
| Q8 | US4 Rules & exemptions | Publish block rule equal to an exempted domain; block parent domain covering an exempted subdomain | 422 `EXEMPTION_CONFLICT`; 201 with warning `EXEMPTION_PRESERVED`; compiled doc lists exemption first |
| Q8a | US4 Validation (regression of US3) | Publish rules with `Game.exe`, a 63-character hash, `Example.com`, `example.com.`, `https://example.com/x`, `1.2.3.44`, and the same domain allowed and blocked | 422 `VALIDATION_FAILED` with `INVALID_EXE_NAME`, `INVALID_SHA256`, `INVALID_HOSTNAME` (×4) and `DUPLICATE`; nothing stored; the server never rewrites a value (R-55) |
| Q8b | US4 Dataset & expansion | Upgrade a database at 0005 (children, ACTIVE / REVOKED / REMOVED devices) to head, twice; fetch the policy of an ACTIVE device; block `GAMING` and fetch again | ≥ 200 classified domains, ≥ 20 in each of the five classified categories (`UNCLASSIFIED` none), `classification_revision` 1; ACTIVE devices with a state row raised by exactly one, others unchanged; one `SYSTEM` `DATASET_CHANGED` record per affected child policy; second upgrade changes nothing; every category lists its domains, sorted; `ogk audit verify` 0 breaks (SC-020, SC-022) |
| Q8c | US4 Delivery after restart | Sim agents (one WebSocket, one heartbeat-only, virtual clock) hold a document; stop the app, upgrade to 0006, start it | WebSocket agent: `hello.latest_effective_revision` is higher, its reconnect heartbeat gets `sync_required` and it fetches; heartbeat agent: `sync_required` on its first heartbeat; both hold the new revision within one heartbeat interval (60 s ± 5 s) of their first successful contact after the restart, plus the fetch, starting from the maximum backoff (R-51, Contract Pack v1.4.0) |
| Q8d | US4 Precedence & size | Sim agent evaluates `vn.example-game.com` with `GAMING` blocked and an allow rule; `ads.example.com` with `example.com` allowed (subdomains) and `ads.example.com` blocked; the allowed `vn.example-game.com` at bedtime and under `LOCK`; an exempted resource at bedtime; build the maximum document | The first two allowed; the allowed host blocked at bedtime and under `LOCK` (time limits are absolute, Contract Pack v1.4.0); the exempted resource allowed; exempted resources allowed under every rule, lock and quota (SC-023); maximum document ≤ 1 MiB, compiled ≤ 1 s p95, 0 recompiles for one revision (SC-021) |
| Q9 | US5 Events | Sim agent uploads batch (valid + `window_title` extra field + full URL subject) twice | 1st: ACCEPTED / REJECTED `PROHIBITED_FIELD` / REJECTED `INVALID_SUBJECT`; 2nd: DUPLICATE; DB + logs contain no rejected content |
| Q10 | US6 Commands | Connected sim agent; parent issues LOCK, UNLOCK and GRANT_EXTRA_TIME, 20 trials each | **Acceptance target** (SC-004, revised 2026-12-13): p95 from issue to EXECUTED ≤ 5 s per type (values in `docs/evidence/perf/command_latency.json`); status never EXECUTED before the agent's result; a duplicate delivery executes once |
| Q11 | US6 Offline & restart | Agent offline → LOCK issued → restart server → agent reconnects within 10 min; a second LOCK reconnects after 11 min; LOCK then UNLOCK while offline | First: still PENDING after the restart, delivered on reconnect (SC-028); second: EXPIRED, never delivered (SC-029); the LOCK SUPERSEDED, only the UNLOCK delivered; a GRANT issued at 23:00 local expires at 00:00 local |
| Q12 | US7 Audit | Publish 3 versions → `GET /children/{id}/policy-history`; child-view history; try SQL UPDATE on audit row | 3 complete records (actor, ts, IP, prev, new); the child's initial policy record names the creating parent with the request IP (C1); child sees the same records, order and content, including the IP (Contract Pack v1.6.0; `SYSTEM` records without one); trigger aborts UPDATE; `ogk audit verify` passes |
| Q13 | US8 Retention & deletion | Seed events and usage at 89/91 days → `ogk maintenance run retention_activity`; activity deletion with one online (WebSocket) and one offline (REST heartbeat) sim agent; replay old events and usage backfill; delete a child with a device | 91-day events and usage gone; `202`, both devices `CONFIRMED` (the offline one after it reconnects), server `COMPLETED`; replay → `DUPLICATE` / `DISCARDED DELETED_RANGE`, past-day usage discarded, today's kept only while today; child 404, its device 403 `DEVICE_DELETION_PENDING`, `CHILD` instruction confirmed → device `REVOKED`; audit chains 0 breaks; no child name, age band or time zone left (SC-033 – SC-035) |
| Q14 | US9 Status | Heartbeats then stop for 181 s | online → offline, `stale: true`, last-known values retained |
| Q15 | US10 Requests | Child-view `POST /child-view/requests {ADDITIONAL_TIME}` → parent approves twice concurrently; a `BLOCKED_SITE` report with `m.` host rejected with a note; a request from a revoked device approved; a fourth pending request of one type; a second request left pending 30 days (clock advanced) | Exactly one APPROVED + one GRANT_EXTRA_TIME (15 min, origin `CHILD_REQUEST`) to the originating device; second → 409 `REQUEST_ALREADY_RESOLVED`; the report stored as its registrable domain, the child sees the rejection and the note; revoked device → 409 `TARGET_DEVICE_INACTIVE`, still `PENDING`; fourth → 409 `TOO_MANY_PENDING_REQUESTS`; the stale request shows `EXPIRED` and approval → 409 `REQUEST_EXPIRED` |
| Q16 | US11 Reports | Seed known `app_stop` (3 apps, known durations), `domain_query` (5 domains, known counts), `blocked_app` and `blocked_domain` events for a child on 2 devices over 7 days + `device_daily_usage` rows for the same days; mark one day as a completed US8 deletion tombstone (DELETED); call all four parent report routes then all four child-view report routes with the same `from`/`to`; call `/child-view/screen-time` as the child | (a) Parent and child-view JSON responses are byte-for-byte identical per report; (b) `ScreenTimeReport.rows[].status` = DATA for 6 days, UNAVAILABLE for the tombstone day; `unavailable_days` lists the DELETED day; (c) `TopApplicationsReport.metric` = `APPLICATION_RUNNING_TIME_SEC`; top-3 apps in correct duration order; `unavailable_days` lists the same DELETED day; (d) `TopDomainsReport.metric` = `DNS_LOOKUP_COUNT`; domains in correct count order; (e) `BlockedCountsReport` has one row per day; the DELETED day's row has `status: UNAVAILABLE`; (f) `/child-view/screen-time` returns `quota_sec` for each ACTIVE device for today, null for all past days; (g) no new `household_audit_records` rows; no new `security_events` rows |
| Q17a | US7/US12 Dataset change history — **deferred (out of v1 scope)** | Admin reclassifies a domain blocked by one household's category rule | Exactly one `DATASET_CHANGED` record in that household's history (admin + IP for parent and child; admin id null for the child); none for an unaffected household |
| Q17 | US12 Admin boundaries (FR-085, delivered; stays in v1) | Admin tries `GET /children`, `POST /devices/{id}/commands`, reports | 403 `ROLE_NOT_PERMITTED` on every household route |
| Q18 | US12 Disable & purge — **deferred (out of v1 scope)** | Admin disables parent → parent login; sim agent heartbeat; admin purges active account; admin purges disabled account | Login refused, device still served; purge of active → 409 `ACCOUNT_NOT_DISABLED`; purge of disabled → 202, WS `4403`, zero household rows remain (SC-014), security events unlinked |
| Q19 | US8 No restoration | Upload events + usage → copy the database file (backup) → deletion request → stop → copy the backup back → start → sim agent replays old events and usage backfill; then prune the journal past the backup and start again | The service never reports ready until the journal is re-applied (no connection is accepted, or readiness answers 503); one `SYSTEM` household record per re-applied deletion, none on a normal restart; deleted events and usage absent; replays → `DUPLICATE` / `DISCARDED`; the too-old database refuses to start with a clear error (FR-129, SC-033) |
| Q20 | US4/US6 Offline exemptions | Sim agent `offline_long` profile: quota exhausted + LOCK + 7 days offline + corrupted cache | Exempted resources reachable in every state; baseline exemptions used when cache invalid |
| Q21 | NFR-016 Idempotency | Repeat `POST /devices/{id}/commands`, `/children`, `/activity-deletions`, `/child-view/requests` with same `Idempotency-Key` across a server restart; reuse key with different body; lose a refresh response and retry within 60 s | One effect each, replay → 200 `Idempotent-Replayed: true`; different body → 422 `IDEMPOTENCY_KEY_REUSED`; refresh retry → fresh pair, no family revocation |

## 6. Simulated Agent

```bash
uv run python -m tests.agent_sim enroll --code XXXX-XXXX --server https://localhost:8443
uv run python -m tests.agent_sim run --profile steady      # WS + heartbeats + events every 5 min
uv run python -m tests.agent_sim run --profile flaky       # random disconnects, duplicate uploads, clock skew ±2 min
uv run python -m tests.agent_sim run --profile offline_long  # days offline, quota/LOCK, corrupted cache → exemptions must hold
```

The simulator verifies policy signatures with the key returned at enrollment, enforces
anti-rollback, dedupes commands, honors deletion instructions, and prints latency measurements
for Q5 and Q10.

## 7. Real-Agent Acceptance (week 7, manual)

1. Test VM (Windows 10/11) with the agent build that contains the pinned SPKI of the test server
   certificate.
2. Run Q3, Q5, Q10, Q11, Q13, Q15, and Q20 with the real agent, 20 trials each for Q5 and Q10
   (SC-003, SC-004). Until this step passes, the 60 s and 5 s figures are acceptance targets, not
   achieved results.
3. Record the results in `docs/acceptance/agent-e2e.md`. These are the only tests that validate
   the end-to-end performance targets (Constitution XIV).

## 8. Backup & Restore Drill

Backups are copies of the database file (`deploy/vps/ogk-backup.sh`, online SQLite backup, 7 days
kept). The deletion journal `<OGK_DATA_DIR>/journal/deletions.jsonl` is **not** part of a backup
and must never be deleted or replaced (research R-32, R-93).

To restore, stop the service, put the backup in place of the database file (remove any `-wal` and
`-shm` files), run `alembic upgrade head` if the backup is older than the release, and start. At
every start, before it accepts connections, the service re-applies the deletion journal: missing
requests, tombstones and instructions are re-created, child erasures re-applied, server deletions
completed; the service never reports ready until then (no connection is accepted, or readiness
answers 503). A database older than the journal covers (its applied
sequence below the journal's `pruned_through`) refuses to start; restore a newer backup.

```bash
uv run ogk privacy journal-status   # entries, pruned_through, applied sequence, to replay (counts only)
```

Validated by Q19 (normal and too-old restore).

## 9. User Story 3 on the VPS: migration rehearsal and smoke test

Design: research R-47. Run these before and after the US3 release update (`docs/deployment/vps.md`
"Updating to a new release"). Each step needs explicit approval, as for US2.

1. **Rehearsal on a copy** (on the VPS; the data key never leaves it):
   1. Copy the latest nightly backup into a scratch directory owned by `ogk`.
   2. Run the new release's `alembic upgrade head` against the copy, with the database URL
      overridden for that run only.
   3. Check the copy (**acceptance**):
      - `ogk audit verify` was run on the copy before step 2 too. After the upgrade: the
        household chain's household and record counts are unchanged, the policy chain holds
        exactly the backfill records, and breaks are 0 on both chains;
      - children without a child policy = 0;
      - `SYSTEM` backfill records = live children;
      - the count of legacy `SYSTEM` household rows is reported;
      - the upgrade duration is recorded.
   4. Run the upgrade again (it must be a no-op), then delete the copy.
   5. **Evidence**: before and after counts, backfill count, no-op result and duration go to
      `docs/evidence/vps-us3.txt`, section "Migration 0005 rehearsal" (counts only).
2. **nginx**: the WebSocket location uses the shared header include (the `X-Forwarded-For`
   overwrite is kept). `nginx -t` passes, and `nginx -T` shows the include in the server block
   and the WebSocket location. Ports: 443 only for the WebSocket; 8443 stays closed in ufw and in
   the DigitalOcean Cloud Firewall `ogk-vps-fw` (`docs/deployment/vps.md`).
3. **Update**: as for US2. Take a backup first, then install, migrate, switch and restart.
   Rollback = restore the pre-update backup. `alembic downgrade` is never run.
4. **Smoke test**: `scripts/vps_smoke_us3.py --base https://<host> --admin-email <admin>`, with
   `@example.test` data only, over **one HTTP connection plus one WebSocket**:
   - a new child has v1;
   - enroll, then open the WebSocket (header token);
   - publish, then `policy.updated`, then fetch, then verify;
   - `304` on `If-None-Match`;
   - heartbeat usage shows up in the device view;
   - override set and removed, with the revision rising;
   - the child view shows the policy and its history, every parent change with its source
     address and every `SYSTEM` record without one (Contract Pack v1.6.0, User Story 7);
   - revoke, then close `4403` and `403`;
   - wipe.

   Evidence: `docs/evidence/vps-us3.txt` (no host, no local paths).

## 10. User Story 4 on the VPS: migration 0006 rehearsal and smoke test

Design: research R-56. Each step needs explicit approval, as for US3.

1. **Rehearsal on a copy**: as section 9 step 1, with the database URL overridden through a
   second `EnvironmentFile` (the T330 method, `docs/deployment/vps.md`). **Acceptance**:
   - `ogk audit verify` before and after: 0 breaks on both chains;
   - `domain_classifications` = the v1 count, `system_revisions.classification` = 1;
   - raised devices = ACTIVE devices with a state row; `DATASET_CHANGED` records = children
     with a raised device (one per affected child policy); REVOKED and REMOVED devices unchanged;
   - a second upgrade is a no-op; duration and database size before and after recorded.

   Evidence: counts only in `docs/evidence/vps-us4.txt`, section "Migration 0006 rehearsal".
2. **Before the update**: record `MemoryCurrent` of `ogk.service` and the database size.
3. **Update**: as for US3 (backup, install, migrate, switch, restart). `alembic downgrade` is
   never run.
4. **After the update**: `scripts/vps_smoke_us4.py --base https://<host> --admin-email <admin>`
   (revised 2026-12-10, owner: one run; the checks are listed in docs/deployment/vps.md, "User
   Story 4 smoke test"); record `MemoryCurrent` and the database size again.

   Evidence: `docs/evidence/vps-us4.txt` (no host, no local paths).

## 11. User Story 5: event upload (local checks, then the VPS)

Design: research R-58 – R-66; contract `POST /device/event-batches` (Contract Pack v1.4.1,
agent-sync-protocol §7).

**Local validation** (offline, synthetic data only):

1. `pytest -m "not perf" tests -k events` and the full gates. Expected: valid events
   `ACCEPTED`, a replay `DUPLICATE`, mixed batches answered per `event_id`, 501 events or more
   than 512 KiB → 413 `BATCH_TOO_LARGE`, a repeated `event_id` → 422 `MALFORMED_BATCH`, the 31st
   batch in 10 minutes from one device → 429 with `Retry-After`, a batch after the revoke → 403
   with nothing stored.
2. The no-content tests: sentinel strings sent in prohibited fields, invalid subjects and a
   malformed body appear in no log line, no response and nowhere in the database file.
3. `pytest -m perf tests/perf` → the event-batch report (p95 ≤ 0.5 s for 500 events, RSS
   growth ≤ 32 MiB, bytes per event).
4. The simulated agent: a lost response, then the same events resent → `DUPLICATE`, the queue
   empty.

**On the VPS** (each step needs explicit approval; the project owner runs every command):

1. **Rehearsal of migration 0007 on a copy** (second `EnvironmentFile`, docs/deployment/vps.md).
   **Acceptance**: both chains unchanged with 0 breaks; `alembic current` 0007;
   `activity_events` and `event_sync_records` present and empty; a second upgrade is a no-op;
   the real database still at 0006; database size and `df -h /var/lib/ogk` before and after
   recorded.
2. **Update**: as for US4 (backup, install, nginx site with the events location and
   `nginx -t`, migrate, switch, restart). `alembic downgrade` is never run.
3. **Smoke**: `scripts/vps_smoke_us5.py --base https://<host> --admin-email <admin>`; then
   the service log holds 0 lines with the smoke's sentinel; record `MemoryCurrent`, the
   database size and `df -h /var/lib/ogk` (the 24 GB droplet disk holds about 40 devices with their backups, vps.md
   "Disk budget").

   Evidence: `docs/evidence/vps-us5.txt` (counts only; no host, no local paths).

## 12. User Story 6: remote commands (local checks, then the VPS)

Design: research R-69 – R-80; contract `POST /devices/{device_id}/commands`,
`GET /devices/{device_id}/commands`, `GET /commands/{command_id}`, the two device routes and
websocket-protocol §5.3, §5.4, §6.4, §6.5 (Contract Pack v1.5.0).

**Local validation** (offline, synthetic data only):

1. `pytest tests -k commands` and the full gates. Expected: 201 `PENDING` for an ACTIVE device;
   404 for another household's device; 409 for a REVOKED or REMOVED one; the 11th command to a
   device within a minute → 429 with `Retry-After`; no client IP → 503
   `CLIENT_ADDRESS_UNAVAILABLE`, nothing created; an `Idempotency-Key` replay → 200
   `Idempotent-Replayed: true`, one command; an admin session → 403.
2. Lifecycle with the simulated agent: `command.deliver` → `DELIVERED` once the frame is
   written, `command.ack` → `ACKNOWLEDGED`, `command.result` → `EXECUTED`; repeated acks and
   results change nothing; a `FAILED` result with free text is refused; a result after expiry →
   `EXPIRED` unchanged and one `LATE_COMMAND_RESULT` security event.
3. Supersession, expiry and revoke with the virtual clock: LOCK then UNLOCK → the LOCK
   `SUPERSEDED` (`command.cancelled` to a connected agent); 10 min without execution →
   `EXPIRED` within 15 s; revoking the device → its open commands `EXPIRED` with origin
   `DEVICE_REVOKED`, nothing delivered.
4. Effect: under an executed LOCK the evaluator allows the exempted resources and blocks the
   rest; an UNLOCK during a restricted schedule slot leaves the device restricted; an executed
   GRANT raises `remaining_today_sec` by 900 for that local day only.
5. Q10 latency (20 trials per type) → `docs/evidence/perf/command_latency.json`. SC-004 is
   measured here (and in the VPS smoke) as **server plus network time with a simulated agent
   that executes instantly**; the real agent's execution time is validated externally.
6. Redelivery: a command marked `DELIVERED` through a heartbeat whose response is lost is
   listed again in the next heartbeat and executed once.

**On the VPS** (each step needs explicit approval; the project owner runs every command):

1. **Rehearsal of migration 0008 on a copy** (second `EnvironmentFile`, docs/deployment/vps.md).
   **Acceptance**: both audit chains verify with 0 breaks before and after, the household
   record count unchanged (the table is rebuilt for `COMMAND_ISSUED`); `alembic current` 0008;
   `remote_commands` present and empty; a second upgrade is a no-op; the real database still at
   0007.
2. **Update**: as for US5 (backup, install, migrate, switch, restart); no nginx change.
   `alembic downgrade` is never run.
3. **Smoke**: `scripts/vps_smoke_us6.py --base https://<host> --admin-email <admin>`: three
   synthetic agents, one per type, 20 trials each (about 2 minutes, within 10 per device per
   minute); p95 per type ≤ 5 s; revoke with an open command → `EXPIRED`; record
   `MemoryCurrent` and `MemoryPeak` and the database size.

   Evidence: `docs/evidence/vps-us6.txt` (counts only; no host, no local paths).

## 13. User Story 7: policy history and security events (local checks, then the VPS)

Design: research R-81 – R-87; contract `GET /children/{child_id}/policy-history`
(`listPolicyHistory`) and `GET /child-view/policy-history` (Contract Pack v1.6.0).

**Local validation** (offline, synthetic data only):

1. `pytest tests -k "policy_history or security"` and the full gates. Expected: the parent gets
   every record of the child policy and of every override (also of revoked and removed
   devices), newest first, in pages of `limit`; `device_id` narrows to that device's records;
   another household's child or a device of another child → 404; an admin session → 403; a
   child-view token → 401; a bad cursor → 400.
2. Same history: for the same child, the parent's unfiltered pages and the child view's pages
   are identical field by field, including `source_ip` on parent changes; `SYSTEM` records
   (0005 backfill, 0006 dataset release) have actor role `SYSTEM`, no actor id and no address
   (SC-030).
3. Security events: a revoke and a removal each write one event (`DEVICE_REVOKED`,
   `DEVICE_REMOVED`) in the same transaction; a rolled-back revoke writes none; the sentinel
   run finds no password, token, cookie or unknown e-mail (SC-032).
4. Retention: `ogk maintenance run retention_security` with events at 364 and 366 days → only
   the 366-day one is deleted, one log entry with origin `job:retention_security`; running
   every registered job leaves the policy-audit count and both chains unchanged (SC-031).

**On the VPS** (each step needs explicit approval; the project owner runs every command):

1. **Update**: no migration (`alembic current` stays 0008); as for US6 (backup, install,
   switch, restart). Both chains verify with 0 breaks; `retention_security` logs its first run.
2. **Smokes**: US2 – US6 (the US3 smoke expects addresses on parent changes) and
   `scripts/vps_smoke_us7.py --base https://<host> --admin-email <admin>`: the same history for
   parent and child, the device filter, 404 for another household, a revoke counted as one
   `DEVICE_REVOKED` security event (numbers only). Record `MemoryCurrent`, `MemoryPeak` and the
   database size.

   Evidence: `docs/evidence/vps-us7.txt` (counts only; no host, no local paths).

## 14. User Story 8: retention and deletion (local checks, then the VPS)

Design: research R-88 – R-97; data-model §3.10; Contract Pack v1.7.0.

**Locally** (fake clock, simulated agents; no real waits):

1. Q13 and Q19 above.
2. Migration 0009: upgrade, a second upgrade is a no-op, downgrade on an empty copy, refusal with
   data; both audit chains and the household record count unchanged; `foreign_key_check` and
   `integrity_check` clean.
3. Requests: `202`; another household's child 404; admin 403; no client address 503 and nothing
   deleted; bad ranges 422; the same `Idempotency-Key` → `200` with the same request;
   `ACTIVITY_DELETION_REQUESTED` holds identifiers and the range only.
4. Day end: with the fake clock past the child's midnight, `privacy_deletions` deletes the
   deletion day's usage and later reports for it are discarded.
5. Child deletion: 30 days later `revoke_deleted_child_devices` revokes an unconfirmed device
   (`SYSTEM`, origin); `purge_deleted_children` removes the row only after the device purge.
6. Privacy notice: `tests/privacy/test_privacy_md_covers_schema.py` passes (SC-036).

**On the VPS** (each step needs explicit approval; the project owner runs every command):

1. **Rehearsal** of 0009 on a copy of the latest backup (second `EnvironmentFile`, as for 0008):
   both chains and the household record count unchanged, triggers 2, the three privacy tables
   `[]` → `[0, 0, 0]`, `deletion_journal_state` 0, integrity ok, foreign keys 0, the second
   upgrade a no-op, duration. Stop on any other result.
2. **Update** (backup, install, migrate, switch, restart): readiness, `ogk audit verify`,
   `ogk privacy journal-status` (0 entries, nothing to replay), the new jobs' lease rows.
   Rollback to the US7 release only while the journal is empty; afterwards roll forward.
3. **Smokes**: US2 – US7 and `scripts/vps_smoke_us8.py --base https://<host> --admin-email
   <admin>`: online and offline confirmation, idempotency, late replay, child deletion with
   deletion-only mode and revocation on confirmation. Then the journal's line count (+2) and mode
   (`600 ogk`), `systemctl restart ogk` → ready again with nothing to replay. Record
   `MemoryCurrent`, `MemoryPeak` and the database size. The 30-day revocation and the 90-day
   retentions are checked by their lease rows only; the day-end clearing by a read-only count the
   next day.

   Evidence: `docs/evidence/vps-us8.txt` (counts only; no host, no local paths).

## 15. User Story 10: child requests and decisions (local checks, then the VPS)

Design: research R-98 – R-104; data-model §3.8; Contract Pack v1.8.0.

**Locally** (fake clock, simulated agents; no real waits):

1. Q15 above.
2. Migration 0010: upgrade, a second upgrade is a no-op, downgrade on an empty copy, refusal with
   data; both audit chains and the household record count unchanged; `child_request_id` all NULL;
   the unique index and the CHECK refuse a second grant for a request and a link on a non-grant;
   `foreign_key_check` and `integrity_check` clean.
3. Submitting: `201`; same `Idempotency-Key` → `200`; other body → 422; a fourth pending request of
   a type on one device → 409; an IP literal, a bare public suffix, a URL or an extra field → 422;
   the child view on any parent route → 401.
4. Deciding: no client address → 503 and nothing changes; another household → 404; admin → 403;
   a note of 201 characters or outside the Basic Multilingual Plane → 422; approve and expiry at the
   same instant → one outcome; a deleted child's request → 404, and `privacy_deletions` deletes it;
   an activity deletion keeps it.
5. Jobs: `expire_child_requests` persists `EXPIRED` (origin logged, no audit record);
   `retention_operational` deletes requests resolved more than 90 days ago and logs
   `deleted_child_requests`; the device purge waits for the device's requests.
6. Privacy notice: `tests/privacy/test_privacy_md_covers_schema.py` passes with the new rows.

**On the VPS** (each step needs explicit approval; the project owner runs every command):

1. **Rehearsal** of 0010 on a copy of the latest backup (second `EnvironmentFile`, as for 0009):
   both chains and the household record count unchanged, triggers 2, `child_requests` absent → 0
   rows, `remote_commands.child_request_id` present and all NULL, the unique index present,
   integrity ok, foreign keys 0, the second upgrade a no-op, duration; then
   `scripts/rehearse_0010.py` with the release's Python on the copy: it prints that
   interpreter's `sqlite_version` and checks the column, the unique index, the CHECK and SET NULL
   in a transaction it rolls back (docs/deployment/vps.md). Stop on any other result.
2. **Update** (backup, install, migrate, switch, restart): readiness, `ogk audit verify`,
   `ogk privacy journal-status` (unchanged), the `expire_child_requests` and `retention_operational`
   lease rows. **Rollback** to
   the US8 release (`eccc8834e789`) is allowed at any time by restoring the pre-update backup and
   switching `current` back: the US8 release replays the deletion journal at start (R-104).
3. **Smokes**: US2 – US8 and `scripts/vps_smoke_us10.py --base https://<host> --admin-email
   <admin>`: both request types, approve and reject with a note, the grant delivered over the
   WebSocket, a replay, a second approval 409, an inactive device 409 with the request still
   pending, the pending cap 409, and the p95 of the list, submit and approve routes. Record
   `MemoryCurrent`, `MemoryPeak` and the database size. The 30-day expiry and the 90-day
   retention are checked by their lease rows only.

   Evidence: `docs/evidence/vps-us10.txt` (counts only; no host, no local paths).
