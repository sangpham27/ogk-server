# M0 Foundation closure

> **M0 status: CLOSED — HEALTH-ONLY STAGING.** Approved by the project owner on 2026-11-29.
>
> The closure covers health-only FastAPI Cloud staging with **synthetic data**. It does **not**
> authorize production use, cloud authentication, business endpoints, or real child data.

All times are UTC. This record summarises evidence; it contains no raw logs, client addresses, or
credentials.

## 1. Accepted scope

Setup and Foundational work (T001 – T054): project structure and quality gates, Contract Pack v1,
configuration and key management, SQLite and migration `0001` (identity and audit foundation),
the single-instance guard, the atomic append-only audit foundation, structured logging, the health
endpoints, and the health-only managed-TLS staging profile.

**Not in scope:** any user story, authentication, business endpoints, device communication, and
background jobs.

## 2. Task status and checkpoint

| Item | Value |
|---|---|
| Implementation tasks in the plan | 257 |
| Completed | 54 (T001 – T054) |
| Open | 203 |
| T257 (staging safeguards) | **not implemented** |
| Phase 3 (US1) | **not started** |

Checked at `d0320fe`: T001 – T054 are ticked and no other task is. The target paths named by these
tasks exist. This is **implementation** completion, not external acceptance.

**T017** is complete as a task because it *records* the external review status. The
[Contract Pack sign-off](../contract-pack/v1/SIGNOFF.md) itself is **PENDING** for the Windows
agent, Dashboard, and Tray UI teams, and for the project owner's exemption baseline.

### M0 checkpoint (`Checkpoint (M0)` in `tasks.md`)

| Criterion | Evidence | Met |
|---|---|---|
| The application boots | `test_asgi_entrypoint.py` lifespan test; cloud startup of the accepted deployment | Yes |
| The guard refuses more than one worker | `test_instance_guard.py`; extra-worker entrypoint test. Per machine only | Yes |
| The audit foundation is atomic | `test_atomic_audit.py` | Yes |
| `ogk keys generate` works | `test_keys_cli.py`; staging key template test | Yes |
| Milestone-mode gates are green | GitHub Actions run 46248136732 | Yes |
| `red` tests only for the active story | no test is marked `red` | Yes |

The criterion tests above were rerun together on the accepted source during closure: 31 passed.

## 3. Source and CI

| Item | Value |
|---|---|
| Accepted source commit | `d0320fe501008241c5d146c4bc4a0482d009d045` |
| How it reached `main` | PR #2 (merge `bf9d0d5`, M0 and staging), PR #3 (merge `d0320fe`, privacy fix and NFR-005) |
| GitHub Actions run | 46248136732 on `main`, success |
| Interpreters | Python 3.11.18 and 3.12.16 |
| Tests | 593 passed on each |
| Coverage | 92.23 % (this measures implemented packages only) |
| Architecture contracts | 15 kept, 0 broken |
| Requirement IDs | 122, in milestone-mode traceability |
| Other steps | Ruff, Mypy, migrations up/down/up and drift check, dependency audit, Docker image build |
| **Not verified** | `nightly` and `release-gate` jobs were skipped; no scheduled or tag run has happened |

## 4. Deployment and provenance

| Item | Value |
|---|---|
| Deployment | `28cad086-ca17-4243-bf9d-27e1ee18d173`, success, 100 % traffic |
| Previous deployment | `97520471-8df8-4065-bdf7-7c257dc62568`, expired |
| Deploy command | 09:46:48 to 09:47:04, run once, from a clean detached worktree |
| Verified local archive | 126 runtime files, 252,045 bytes, SHA-256 `141a2da3956c0ece086bfae021b22f6047aa26b0081b88e883baedd7a77513ca` |
| Runtime change from the previous deployment | `src/ogk/platform/logging.py` only; migration `0001` only |
| Readiness | 487 probes, no failure observed; one client and path, 2 s interval |
| Configuration | unchanged: 0 – 1 replicas, 15 variables (3 secret), `OGK_LOG_LEVEL=INFO`, GitHub integration disconnected |

**Provenance is indirect.** The platform stores no source commit. The link to `d0320fe` rests on
the clean worktree, the local archive that matched the commit byte for byte, the matching upload
size, and behaviour that only the new code has. The upload bytes were not captured.

**Lifecycle.** The new instance applied `0001` to an empty database and started at 09:47:03. One
shutdown followed at 09:47:46. Log entries carry no instance id, so attributing it to the old
instance is an **inference**; if correct, two instances existed for about 43 s. Data did not carry
over. Zero-downtime deployment is not claimed.

## 5. Privacy incident

**Summary.** Application logs on staging recorded a client address. At the last complete count
(2026-11-29 09:44), 9 retrievable lines held one distinct address: 5 WebSocket messages written
by the application and 4 plain server access lines from an earlier deployment. Staging allows
synthetic data only. No credential leakage was observed in the cloud logs inspected; it was
reproduced only locally, with synthetic values at server debug level.

**Root cause.**

1. The process trusts forwarded headers from any address, so uvicorn replaces the client address
   with the forwarded one (finding F-1; the source of that setting is unconfirmed).
2. Uvicorn logs each refused WebSocket with that address on `uvicorn.error`.
3. The application's JSON formatter filled in every `uvicorn.error` argument.
4. The websockets library shares that logger, so at debug level the same path wrote request
   headers.

**Remediation** (PR #3). Arguments are rendered only for allowlisted server templates, never a
client address. Every emitted string has client IP addresses and recognised credential forms
removed. Fallback output paths use the same protection. NFR-005 was strengthened to prohibit
public, private-network, and link-local client addresses in operational logs
([research R-15](../../specs/001-backend-management-system/research.md)).

**RED / GREEN regression evidence (local).**

| Run | Result |
|---|---|
| Final new tests against the `bf9d0d5` logging module, with a no-op stand-in for a function that did not exist | 181 failed, 42 passed |
| Final new tests against the first version of the fix | 44 failed, 179 passed |
| Final | 593 passed (370 existing, 223 new), also on GitHub Actions |

The first version of the fix still leaked some address and credential forms. The final review
found them, and each was reproduced by a failing test before it was fixed. No existing test was
changed or removed. A local container of the old code leaked all five synthetic addresses to the
same probe that the fixed image passed (positive control).

## 6. Cloud acceptance

| Criterion | Result |
|---|---|
| Health, HTTP-to-HTTPS redirect, HSTS | PASS |
| Docs and OpenAPI, authentication, all 73 non-health contract operations blocked | PASS |
| WebSockets refused | PASS |
| No unexpected route | PASS for the paths tested; not an exhaustive scan |
| 20 synthetic privacy cases, one `[client]` record each | PASS for the observed logging paths |
| 24 refused WebSocket requests, 24 `[client]` records | PASS |
| App logs (653 lines) and build logs (68 lines): no client address of any non-loopback kind, no synthetic value, no secret pattern | PASS within the scanner's patterns |
| Delayed rescan, request ids, startup and migration messages, no logging failure notices, no debug records | PASS |
| Synthetic client address reached the application as the client address | **INCONCLUSIVE** |
| Provider-managed and edge logs | **INCONCLUSIVE** (not inspected) |

**What these results do not show.** Logs hide the client address, so the cloud test cannot tell
which address the platform's edge passed on. Address-family handling rests on local, CI, and
container tests. For header credentials there is no cloud positive control: the old code did not
write headers at `INFO` either. This is **not** comprehensive secret detection, and **not** proof
that NFR-005 holds in every case.

**Log retrieval (observed, CLI 0.28.1).** `fastapi cloud logs` returns at most 1,000 lines. A
48-hour window was refused with `Cannot fetch logs older than 1 day` and the hint
`Log retention depends on your plan.` These are limits on **retrieval**. They do not establish the
account's plan, how long logs are stored, or that any line was deleted. During acceptance, newer
lines pushed older affected lines outside the 1,000-line result; their absence there says nothing
about deletion. Nothing was deleted and the provider was not contacted.

## 7. Unresolved findings

None of these is passed.

| ID | Finding | State | Owner (proposed) | Needed by |
|---|---|---|---|---|
| U-1 | Synthetic client-address propagation through the cloud proxy | INCONCLUSIVE | Backend developer; provider facts via project owner | Before cloud authentication |
| U-2 | Provider-managed and edge log privacy | INCONCLUSIVE | Project owner | Before cloud authentication or real data (LOG-6) |
| U-3 | Historical log deletion and retention | Unknown | Project owner | Before real data |
| U-4 | Trusted client IP (F-1, STG-6) | Unverified; blocks authentication, IP rate limiting, business audit on cloud | Project owner and backend developer | Before cloud authentication |
| U-5 | Database persistence | Not established; data did not carry over in two redeployments | Backend developer | Before stateful features on any host |
| U-6 | Platform-wide single instance | Not enforced or established | Backend developer; platform guarantee via project owner | Before business features on cloud |
| U-7 | Deployment instance overlap (about 43 s, inferred, twice) | Possible | Same as U-6 | Same as U-6 |
| U-8 | Cold-start behaviour | INCONCLUSIVE. One uncontrolled observation was consistent with a wake from zero (a health request took 7.06 s) | Backend developer | Before availability or latency claims |
| U-9 | WebSocket infrastructure support | Unverified (staging refuses WebSockets) | Backend developer | Before US3 relies on it |
| U-10 | Root cause of the initial HTTP 503 | Unconfirmed | Project owner | Open |
| U-11 | External Contract Pack sign-off | PENDING | Agent, Dashboard, and Tray teams; project owner | Before final release readiness |
| U-12 | `nightly` and `release-gate` verification | Not run. A release tag is expected to fail today | Backend developer | Nightly: first scheduled run. Release gate: release |

### Logging follow-ups

LOG-1 to LOG-7 in [SECURITY.md](../../SECURITY.md#open-logging-follow-ups) have milestones
approved as **planning decisions**. None is implemented, and no task was added to the plan.
Proposed owner for all: backend developer; LOG-6 also needs the project owner.

## 8. Staging-only restrictions

- Synthetic data only. No real user or children's data (STG-3, STG-7).
- Health endpoints only. No authentication, business endpoints, or WebSockets (STG-4, STG-6).
- **Deploy only M0-based builds** until T257 is implemented and reviewed. This rule is
  procedural; no code enforces it for migrations or jobs.
- Disposable database. Maximum 1 replica, which does not prevent overlap during a deployment.
- Keep the server log level at `INFO`.
- STG-1: no certificate pinning, only in a dedicated staging agent build for the approved
  hostname. Production pinning is unchanged.
- Every deployment needs the project owner's explicit approval.
- The [approved exceptions](../deployment/fastapi-cloud.md#approved-exceptions) apply to staging
  only.

## 9. External dependencies

| Dependency | Status |
|---|---|
| Contract Pack sign-off (agent, Dashboard, Tray UI) and exemption baseline | PENDING |
| Frontend compatibility validation (T250) | PENDING |
| Real-agent end-to-end acceptance on an authorized test VM (T255) | PENDING |
| Platform facts: forwarded-header handling, log retention and deletion, instances, WebSockets, persistence | Not obtained; contacting the provider needs approval |

## 10. Next milestone entry criteria

**To start T257** (the post-M0 gate):

- M0 closed: met.
- Dependencies T044, T047, T049, T054 complete: met.
- This closure record committed, and T257 implementation explicitly approved: **not yet**.

**Before T066**, the first task that adds a Phase 3 migration:

- T257 implemented, all quality gates passed, and **reviewed**.
- LOG-4 addressed (its approved milestone is T257).

**Toward M1a (US1):** Phase 3 needs its own approval. Deploying any business feature to cloud
staging needs new approvals after reassessing STG-4 and STG-6. LOG-5 is due at M1a, and LOG-1
applies to each new flow from M1a.

## 11. Evidence

Evidence is kept **outside the repository**, in `ogk-evidence/` on the maintainer's machine, and
is not committed. It has no off-machine copy recorded here. The SHA-256 values identify the files.

| Reference | SHA-256 |
|---|---|
| `m0-privacy-2026-11-29/redeploy/SHA256SUMS.txt` (23 files, all verify; includes the final acceptance report) | `d8840277354bb38b3f25216ddda92ae77309fbcfa2ee9e19cab3f120c12af7dd` |
| `m0-privacy-2026-11-29/redeploy/ACCEPTANCE-REPORT.md` | `4dd95f42c432f4b75c7258bef2448763d0db9ca5b1b60a4c4a684a408a08fdcf` |
| `m0-privacy-2026-11-29/REVIEW-REPORT.md` (fix review; written before PR #3, so it predates the NFR-005 amendment) | `9742f1276f33ed53388cdf8907eba833442ead85503412d9801c45a26dbe43d8` |
| `m0-privacy-2026-11-29/redeploy-prep/REDEPLOY-PROCEDURE.md` | `c15acba8e283b2ae063491fae41afd25fc54c6e46af8f1420013e55646858f90` |
| `m0-deploy-2026-11-29/SHA256SUMS.txt` (15 files, earlier deployment; Windows line endings, so strip them before `sha256sum -c`; all then verify) | `a05bbb0989480658a27e1a84e02f4d47d4a70305510f60c3a5065e0ac040ae45` |
| `m0-deploy-2026-11-29/DEPLOYMENT-REPORT.md` (not in that list) | `7b69518dfa9a9f048a3aa108f0e21e7c5e2c51852dfb408264cb823145f5f6de` |
