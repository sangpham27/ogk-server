# OpenGuard Kids — Backend

Secure, privacy-preserving management backend for the OpenGuard Kids parental-control system. It
connects administrator-provisioned parents, their children (through a restricted, device-based
child view), and enrolled Windows agents.

- **Specification and plan**: [`specs/001-backend-management-system/`](specs/001-backend-management-system/)
- **Constitution**: [`.specify/memory/constitution.md`](.specify/memory/constitution.md)
- **Privacy**: [PRIVACY.md](PRIVACY.md) · **Security**: [SECURITY.md](SECURITY.md) ·
  **Architecture decisions**: [docs/adr/](docs/adr/)
- **Contract Pack for external teams**: [docs/contract-pack/v1/](docs/contract-pack/v1/)

## Architecture in one paragraph

A modular monolith with Clean Architecture: 12 business modules under `src/ogk/modules/`, each
exposing only a `public.py`. Modules form an acyclic layer order that import-linter enforces
(`.importlinter`). The stack is FastAPI with synchronous SQLAlchemy 2.x on SQLite (WAL), run as
**one Uvicorn process with one worker**. That process holds an in-memory WebSocket registry and
in-process maintenance jobs. Policies are signed with Ed25519.

## Local development

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                    # runtime + dev dependencies from uv.lock
cp .env.example .env
uv run ogk keys generate --env-file .env   # development keys only; refuses OGK_ENV=production
uv run alembic upgrade head
uv run ogk admin create --email admin@example.test
uv run ogk serve --reload                  # HTTP on 127.0.0.1 only in development
uv run ogk audit verify                    # household and policy audit chains; two lines of counts
```

## Testing and quality gates

```bash
uv run python scripts/check_gates.py            # CI's quality gates, in CI's order
uv run python scripts/check_gates.py --quick    # without the test suite and traceability
```

The script runs ruff with `--no-cache`, mypy, `lint-imports`, a red-marker check, the tests
(`-m "not perf and not e2e_agent"`, random order, writing the traceability report) and the
milestone traceability check, and stops at the first failure. The performance tests run
separately: `uv run pytest -m perf tests/perf` (JSON reports in `build/perf/`). Run ruff by hand with `--no-cache`
too: a stale `.ruff_cache` can report "All checks passed!" for an import-order error that CI's
fresh run catches. CI also runs the migrations up/down/up and a dependency audit.

- **Test-first workflow**: tests are written first and tagged `@pytest.mark.red(story="USn")`. CI runs
  them as strict expected failures: an unexpected pass fails the build. A finished story has no
  `red` tests.
- **Traceability**: each test declares the requirements it verifies with `@pytest.mark.req("FR-001")`.
- **Coverage**: ≥ 80 % applies to implemented packages and to all of `src/ogk` at release.

## Environments and entrypoints

| `OGK_ENV` | Entrypoint | Transport | Use |
|---|---|---|---|
| `development` | `ogk serve`, or `ogk.asgi:app` (`fastapi dev`) | loopback plaintext, or TLS | local work |
| `testing` | tests only | n/a | automated tests |
| `staging` | `ogk.asgi:app` on FastAPI Cloud | TLS ends at the platform | integration and demos, **synthetic data only** |
| `production` | **`ogk serve` only** (Docker `ENTRYPOINT`) | TLS 1.2+ in the application, pinned | real deployment |

`ogk.asgi:app` accepts only an explicit `development` or `staging`. Staging also needs
`OGK_DEPLOYMENT_MODE=cloud`, `OGK_TLS_MODE=managed`, `OGK_ALLOWED_HOSTS`, and `stg-` labelled
keys; those settings are rejected everywhere else. Copy `.env.staging.example` for staging and
`.env.example` for development.

**FastAPI Cloud staging** serves **only the health endpoints** and is not production. Variables,
secrets, deployment, verification, rollback, and the approved staging-only exceptions are in
[docs/deployment/fastapi-cloud.md](docs/deployment/fastapi-cloud.md).

## Dependencies and their purpose

| Package | Purpose |
|---|---|
| fastapi, uvicorn[standard] | HTTP and WebSocket API server |
| anyio | Hands post-commit callbacks from worker threads to the event loop (research R-06) |
| pydantic, pydantic-settings | Request and response schemas; configuration validated at startup |
| sqlalchemy, alembic | Persistence (SQLite WAL) and schema migrations |
| argon2-cffi | Argon2id password hashing |
| cryptography | AES-256-GCM field encryption, Ed25519 policy signing, HMAC |
| tldextract | Registrable-domain validation from the bundled public-suffix list (no network) |
| tzdata | IANA time zones on every platform |
| dev: pytest, pytest-cov, pytest-randomly, hypothesis, httpx | Tests, coverage, order independence, property tests, HTTP client |
| dev: ruff, mypy, import-linter | Lint and format, static typing, architecture contracts |
| dev: jsonschema, pyyaml, types-pyyaml | Contract tests validating payloads against openapi.yaml |

## Operations

- **Single instance only.** Startup refuses `OGK_WORKERS` or `WEB_CONCURRENCY` other than 1, and
  refuses to run if another process holds `<OGK_DATA_DIR>/ogk.instance.lock` (exit code 78). The
  in-memory WebSocket registry and the background jobs are not designed for several workers or
  replicas.
- **SQLite has a single writer.** Writes use short `BEGIN IMMEDIATE` transactions with bounded
  retries. A busy database returns 503 `DATABASE_BUSY`.
- **TLS ≥ 1.2 is mandatory** for any network-facing deployment. Agents pin the server's public key
  (SPKI).
- **The classification dataset is data, reviewed before release.** Website categories come from
  `data/classification/v<n>/domains.json` (registrable domains and their category only) with its
  `PROVENANCE.md` (sources, curator, review, licence CC0-1.0). A release changes the dataset
  only through a migration (0006 loads v1); the project team reviews every entry of
  `AGE_INAPPROPRIATE` and the other categories before release, and a gate test checks the
  format, the counts and the provenance. Devices receive it at their next heartbeat after the
  restart (`sync_required`).
- **Activity events arrive in batches.** Agents upload to `POST /api/v1/device/event-batches`:
  at most 500 events and 512 KiB per batch, 30 batches per device per 10 minutes (nginx adds 60
  requests per minute per address, burst 120). Each event is checked on its own and answered
  `ACCEPTED`, `DUPLICATE`, `DISCARDED` or `REJECTED` with a reason; only the seven permitted
  fields are stored, the subject encrypted. `retention_activity` deletes events older than 90
  days every hour, and the purge of a revoked or removed device deletes its usage and events
  with it ([PRIVACY.md](PRIVACY.md)).
- **Remote commands are few and short-lived.** A parent can send `LOCK`, `UNLOCK` or
  `GRANT_EXTRA_TIME` (15 minutes) to one of their ACTIVE devices (`POST /api/v1/devices/{id}/commands`):
  at most 10 per device per minute (429 with `Retry-After`), an `Idempotency-Key` makes a retry
  create one command, and each issue is audited with the parent's address (503 without one). A
  newer lock or unlock supersedes the open ones; grants add up with no daily cap and extend the
  day's quota only, never a restricted schedule slot; `UNLOCK` lifts only the command lock. The
  agent gets the command over the WebSocket at once, or in its next heartbeat, and executes it at
  most once. Locks and unlocks expire after 10 minutes, grants at the child's next local
  midnight (`expire_commands`, every 10 s); revoking or removing the device closes its open
  commands. `retention_operational` deletes finished commands after 90 days
  ([PRIVACY.md](PRIVACY.md)).
- **Policy history and security events.** A parent reads a child's policy history, including the
  overrides of the child's devices (revoked, removed and purged ones too), at
  `GET /api/v1/children/{child_id}/policy-history` (optional `device_id`, newest first, cursor
  pages); the child view reads the same records at `GET /api/v1/child-view/policy-history`. Both
  show the source address of a parent's change; `SYSTEM` records have none. No job deletes a
  policy audit record. Security events (sign-in failures, lockouts, a parent's revoke and
  removal, refresh-token reuse, late command results) have no read route in v1;
  `retention_security` deletes them after a year ([PRIVACY.md](PRIVACY.md)).
- **Deleting data (User Story 8).** A parent deletes a child's activity data (all, or a time
  range) at `POST /api/v1/children/{child_id}/activity-deletions`, or the whole child at
  `DELETE /api/v1/children/{child_id}` (both `202`). The server's copy goes at once
  (`privacy_deletions`); each of the child's computers is told over the WebSocket or in its
  heartbeat and confirms. A deleted child's computer is revoked when it confirms, or after 30
  days (`revoke_deleted_child_devices`). Data sent again later for a deleted range is discarded.
  `retention_activity` also deletes daily usage after 90 days, and `retention_privacy` the
  deletion records ([PRIVACY.md](PRIVACY.md)).
- **Child requests (User Story 10).** From the Tray UI, through a child-view token, a child asks
  for more time or reports a blocked website (`POST /api/v1/child-view/requests`, at most 3
  pending requests of a type per computer; a website is stored as its registrable domain) and
  sees the outcome (`GET /api/v1/child-view/requests`). The parent lists a child's requests,
  approves or rejects one with an optional note; approving more time issues one 15-minute
  `GRANT_EXTRA_TIME` command to the requesting computer in the same transaction, approving a
  website report changes no policy. A request not decided within 30 days expires
  (`expire_child_requests`); resolved requests are deleted after 90 days
  (`retention_operational`) and with a deleted child ([PRIVACY.md](PRIVACY.md)).
- **Backups are point-in-time copies of the database file** (`deploy/vps/ogk-backup.sh`, 7 days
  kept; there is no `ogk backup` command). Every deletion is also written to a journal outside
  the database (`<OGK_DATA_DIR>/journal/deletions.jsonl`, not in the backups, never deleted or
  replaced), and every start re-applies it before the server reports ready, so a restored backup
  never serves deleted data again. To restore: stop, copy the backup over the database file
  (without `-wal`/`-shm`), migrate if it is older, start; `ogk privacy journal-status` shows the
  journal's state (counts only). Runbook: [docs/deployment/vps.md](docs/deployment/vps.md),
  step 10.

The full runbook is added as operational tasks complete (tasks.md T252).
