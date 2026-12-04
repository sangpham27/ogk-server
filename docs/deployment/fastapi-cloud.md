# FastAPI Cloud staging

FastAPI Cloud hosts **staging only**: integration testing and demonstrations with **synthetic
data**. It is **not production**, and nothing here makes the system production ready. Production
remains `ogk serve` with direct TLS and certificate pinning.

> **Status (2026-11-29): M0 Foundation is closed for health-only staging with synthetic data**
> ([closure record](../acceptance/m0-closure.md)). The accepted deployment is `28cad086`, from
> commit `d0320fe`. This is **not** production readiness, and it does not authorize cloud
> authentication, business endpoints, or real child data. Several findings stay
> [unresolved](#open-verification-items). Exceptions STG-1 – STG-7 are approved with conditions
> ([below](#approved-exceptions)). Every deployment needs the project owner's explicit approval.

Evidence is labelled **Reported** (from the project owner's deployment, not independently
verified), **Observed** (a generic platform hostname, measured 2026-11-29), **Documented**
(FastAPI Cloud's public docs), **Simulated** (a local run of the exact upload set), or **Not
documented**. Not documented does not mean unsupported. What the real deployment has and has not
shown is in the [acceptance record](#cloud-acceptance-record).

## Cloud acceptance record

### Accepted deployment (M0 closure)

Observed by the reviewer on 2026-11-29 (UTC). Details, provenance, and limits are in the
[closure record](../acceptance/m0-closure.md).

| Item | Result |
|---|---|
| Deployment | `28cad086-ca17-4243-bf9d-27e1ee18d173`, 100 % traffic |
| Source | `d0320fe` (GitHub Actions run 46248136732). The platform stores no commit; the link is indirect |
| Readiness during deployment and checks | 487 probes, no failure observed (one client and path) |
| Health, HSTS, redirect; docs, authentication, and 73 non-health operations 404; WebSockets 403 | Pass |
| 20 synthetic privacy cases; 24 refused WebSockets with 24 `[client]` records | Pass for the observed logging paths |
| App and build logs after the deployment started: no client address, synthetic value, or secret pattern | Pass within the scanner's patterns |
| Synthetic client address reached the application through the proxy | **Inconclusive** |
| Platform and edge logs | **Inconclusive** (not inspected) |

### Historical record: first deployment (superseded)

Reviewed 2026-11-29, before the later deployments. Source: the project owner's report. **Reported**
results were not re-run by the reviewer.

- Base URL: `https://ogk-server-527cb4e6.fastapicloud.dev`
- Profile: `staging`, `cloud`, `managed`, `ogk.asgi:app`, disposable SQLite, health only
- **Deployed revision: not traceable to a commit.** At review time `HEAD` and `origin/main` did
  not contain this work.
- Acceptance (project owner, 2026-11-29): **conditional**, health only.
- The project owner separately approved this exact hostname for STG-1.

| Check | Reported result | Verdict |
|---|---|---|
| Application startup | successful | Pass |
| Alembic migration at startup | successful | Pass |
| `GET /api/v1/health/live` | 200 | Pass |
| `GET /api/v1/health/ready` | 200 | Pass |
| `GET /`, `/docs`, `/api/v1/docs`, `/openapi.json`, `/api/v1/openapi.json` | 404 | Pass |
| `POST /api/v1/auth/login` | 404 | Pass (see note 1) |
| HTTP to HTTPS | 301 | Pass |
| HSTS | `max-age=86400` | Pass |
| Client `X-Forwarded-Proto: http` over HTTPS | 200 | Recorded (see note 2) |
| Three cryptographic keys stored as secrets | yes | Pass |
| Sensitive data in the supplied logs | none observed | Pass for the supplied logs only |

1. No login route or documentation route exists in this configuration, so these 404s confirm what
   is exposed. They do not exercise the health-only gate; local tests do.
2. The value the application evaluated was not `http`, so the platform did not pass the client's
   value through as the effective one. This says nothing about `X-Forwarded-For` or client IPs.

**Application processing times (Reported):** liveness 1.32, 0.50, 0.49 ms; readiness 1.84,
1.95 ms. These are not end-to-end latency and not a load test. They accept no performance target.

### Open verification items

Answered for the accepted deployment (`28cad086`):

- [x] Maximum replicas is 1, minimum 0 (read from the platform API). This does not establish a
      single running instance
- [x] `transport_observed`: header names `cf-connecting-ip`, `forwarded`, `x-forwarded-for`,
      `x-forwarded-proto`; peer class `public`; scheme `https`
- [x] The build log held no match for the scanner's secret patterns
- [x] Client addresses in application logs: found and fixed (F-6); none in the logs checked after
      the accepted deployment started
- [x] App variables reviewed: 15, three secret; `FORWARDED_ALLOW_IPS` is not among them
- [x] Controlled redeployment performed
- [x] Deployed revision linked to a commit **indirectly** (clean worktree, byte-exact local
      archive, matching upload size, behaviour). The upload bytes were not captured

Still unresolved. None of these is passed:

- [ ] Whether a client-supplied forwarded address reaches the application through the proxy
- [ ] Privacy of platform-managed and edge logs
- [ ] How long logs are stored, and whether earlier affected lines are deleted
- [ ] Source of `FORWARDED_ALLOW_IPS`, and the edge's `X-Forwarded-For` behaviour (F-1); no
      trusted client IP
- [ ] Database persistence: not established. In both controlled redeployments the new instance
      applied `0001` to an empty database, so data did not carry over
- [ ] Platform-wide single instance
- [ ] Deployment overlap: in both controlled redeployments the new `startup` preceded a
      `shutdown` by about 43 s. Attributing that shutdown to the old instance is an inference
- [ ] Cold start after idle: inconclusive. One uncontrolled observation was consistent with a
      wake from zero
- [ ] Root cause of the initial 503
- [ ] WebSocket compatibility (staging refuses WebSockets)

### M0 checkpoint

The criteria are the `Checkpoint (M0)` line in `tasks.md`.

| Criterion | Evidence | Met |
|---|---|---|
| The application boots | Automated tests, Docker, and cloud startup | Yes |
| The guard refuses more than one worker | Automated tests, per machine only | Yes |
| The audit foundation is atomic | Automated tests | Yes |
| `ogk keys generate` works | Automated tests | Yes |
| Milestone-mode gates are green | GitHub Actions run 46248136732: `quality` on Python 3.11.18 and 3.12.16, and `docker` | Yes |

**M0 is closed — health-only staging** (project owner, 2026-11-29). The `nightly` and
`release-gate` jobs were skipped in that run and are not verified.

### Findings

**F-1. The server is configured to trust every proxy (STG-6, high for any future authentication).**
`client_ip_unverified` is logged only when the application process has `FORWARDED_ALLOW_IPS`
equal to `*`. With that setting, uvicorn 0.55.0 takes the **first** `X-Forwarded-For` entry as the
client address before the application runs, so the empty `OGK_TRUSTED_PROXIES` does not protect
it. In a local demonstration with a caller-chosen first entry, the application recorded the
caller's value. Whether the platform's edge appends or overwrites that header is **unverified**.
`ogk serve` enables proxy headers only for listed proxies. No staging endpoint uses client
addresses.

*Source investigation (locked versions):*

| Candidate | Result |
|---|---|
| This repository (code, migrations, Dockerfile, Compose, template) | only reads it |
| uvicorn 0.55.0 | only reads it (default `127.0.0.1,::1`); loads a `.env` only if given `--env-file` |
| FastAPI CLI 0.0.34, FastAPI Cloud CLI 0.28.1, other installed packages | no reference |
| A clean local `fastapi run` process | variable absent; no warning in four simulated starts |
| Uploaded files | no `.env` is uploaded |
| App variables (Reported) | not in the list previously supplied |
| FastAPI Cloud documentation and a web search | nothing found |

**Inference, not proof:** something in the platform's runtime environment or launch setup sets it.
The platform's actual start command, image, and package versions have not been seen. A
`--forwarded-allow-ips` command-line option would not create the variable, and could override it.
To settle it, ask FastAPI Cloud: (1) do you set `FORWARDED_ALLOW_IPS` or pass proxy options,
(2) does your edge overwrite or append `X-Forwarded-For`, (3) can the app be reached without
passing the edge. Until verified, **authentication, IP-based rate limiting, and business audit
operations stay unavailable on cloud staging.**

**F-2. CI would not pass, and one leg tested the wrong Python. Fixed and verified on GitHub
(run 46248136732: each leg ran its own interpreter, and the audit passed).**

- The 3.11 leg ran 3.12, because `uv run` follows `.python-version`. The job now sets `UV_PYTHON`
  and has a step that prints and checks the running interpreter.
- The audit failed because the export included the project. It now uses `--no-emit-project`,
  keeps hashes and `--strict`, and writes a **file**. The earlier `<(uv export ...)` form was
  tested: when the export failed, the audit reported no vulnerabilities and **passed**.

**F-3. Alembic JSON logs showed `%s`. Fixed.** Only `uvicorn.error` and
`alembic.runtime.migration` have arguments filled in; other loggers, including other `alembic.*`
loggers, do not. Redaction is unchanged by this fix. It has been deployed since `bf9d0d5`; the
accepted deployment's migration messages are formatted.

**F-4. Initial 503, cause unconfirmed.** Application responses carry `x-request-id`; a readiness
failure from the application also has the body `{"status":"unavailable"}` and logs
`health_not_ready`. A 503 with none of these probably came from the platform. The original
response was not supplied, so this is not concluded.

**F-5. The scheduled nightly CI job would have failed. Fixed in code; not verified on GitHub (no
scheduled or tag run has happened, and the push and pull request runs skip both jobs).** It ran
`pytest -m perf` with no performance test, so pytest exited 5. The job now runs
`scripts/check_performance.py`: `NOT_APPLICABLE` until a milestone requires a test
(`tests/traceability/performance_gate.yml`: story `done` or task ticked); after that, a missing
test fails. Tests that exist must execute and pass: skips, expected failures, unmarked tests under
`tests/perf`, and pytest errors fail. The nightly job runs only on the schedule, from the default
branch. The release job runs the same script with `--mode release`: every listed requirement must
be delivered, its task ticked, and its tests passing. A release tag would **fail today**.

**F-6. Client addresses reached application logs (privacy). Fixed, deployed in `28cad086`, and
verified for the observed logging paths.** Uvicorn logs each refused WebSocket with the client
address, which here comes from the forwarded header (F-1; the logged `:0` port shows it). The
application's formatter filled that argument in. The same behaviour would have written
`Authorization` and `Cookie` headers if the server ran at debug level. The fix is described in
research R-15, and its remaining gaps are LOG-1 to LOG-7 in [SECURITY.md](../../SECURITY.md). It
does not change what the platform or its edge records.

*Confirmed historical exposure (sanitised record):*

- At the last complete count (2026-11-29 09:44 UTC), **9 retrievable application log lines** held a
  client address: **one distinct address**. Five are WebSocket messages written by the application
  (07:25 – 07:47 UTC). Four are plain server access lines from an earlier deployment (2026-11-28
  15:48 UTC).
- **No credential leakage was observed** in the cloud logs inspected: no debug record, header dump,
  or authorization or cookie line. Credential leakage was reproduced **only locally**, with
  synthetic values at server debug level.
- **Retention and deletion are unknown.** The account's plan is not confirmed, and no retention
  period is concluded from the [retrieval limits](#log-retrieval-limits). No deletion control was
  found. Nothing was deleted and the provider was not contacted.

## Staging profile

| Concern | Local development | **Staging** | Production |
|---|---|---|---|
| Entrypoint | `ogk.asgi:app` | `ogk.asgi:app` | `ogk serve` |
| TLS | none, loopback only | platform edge | the application, TLS 1.2+, pinned |
| Requests accepted | direct loopback | `OGK_ALLOWED_HOSTS` only (health: any host) | all, over TLS |
| Routes served | all | **health only** (plus docs if enabled) | all |
| Migrations | run by hand | automatic at startup | container entrypoint |
| API docs | on | **off** by default | off unless enabled |
| Data | developer test data | **synthetic only, disposable** | persistent |

Managed TLS and cloud mode are rejected in every environment except staging. Constitution XV names
Development, Testing, and Production; `staging` is an additional profile recorded here and in
ADR-0021. The constitution has not been changed.

## Deployment scope: health only

Staging serves `GET /api/v1/health/live` and `GET /api/v1/health/ready`. This is enforced in
`ogk.asgi`, for staging only:

1. **Per request:** any other HTTP path returns `404`, and every WebSocket is refused, however and
   whenever the route was registered.
2. **At startup:** if the application defines any other route, startup is refused.

So **no business route can be served on staging** (STG-4, STG-6).

**The route gate alone does not cover migrations or jobs.** On M0 builds, a scratch copy with a
new migration and a new job but no new route started, applied the migration, and ran the job.
[Option A](option-a-staging-composition.md#as-implemented) (task T257) closes that gap.
**Accepted locally; not deployed or verified on cloud staging.** Every deployment needs the project owner's explicit approval. The deployed build (`28cad086`, M0) does not contain it:

- staging constructs no business or authentication service and registers no business route, login
  handler, or job, and startup is refused otherwise;
- the database must be at revision `0001` **with that revision's structure**. Only an empty
  database is initialized. Any other state refuses startup with a message naming what differs;
  nothing is upgraded, downgraded, repaired, or deleted. To recover, use a new, empty
  `OGK_DATA_DIR` (staging data is disposable, STG-3).

The M0-only deployment rule ended with T257's acceptance. STG-4's condition for shipping inactive
Phase 3 code is met by **local** tests only. Recommended order: deploy and verify a T257 build
before any build that contains Phase 3 code. Stateful business features stay unauthorized, and
STG-6 still blocks authentication. `ogk serve` and local development keep their migration rules.

## Configuration

Template: `.env.staging.example`. Copy it to `.env.staging` (ignored by git, never uploaded).

| Variable | Value | Secret | Note |
|---|---|---|---|
| `OGK_ENV` | `staging` | no | |
| `OGK_DEPLOYMENT_MODE` | `cloud` | no | |
| `OGK_TLS_MODE` | `managed` | no | |
| `OGK_ALLOWED_HOSTS` | your app's exact hostname | no | no scheme, port, or wildcard |
| `OGK_DATA_DIR` | `/tmp/ogk-staging` | no | writability **Not documented**; failure stops startup |
| `OGK_WORKERS` | `1` | no | validated; does not control platform processes |
| `OGK_LOG_LEVEL` | `INFO` | no | |
| `OGK_EXPOSE_DOCS` | `false` | no | keep off for the first deployment |
| `OGK_BIND_HOST` | `0.0.0.0` | no | **no effect** on FastAPI Cloud |
| `OGK_BIND_PORT` | `8080` | no | **no effect** on FastAPI Cloud |
| `OGK_DATA_KEYS` | generated | **yes** | |
| `OGK_ACTIVE_DATA_KEY_ID` | `stg-k1` | no | |
| `OGK_INDEX_KEY` | generated | **yes** | |
| `OGK_POLICY_SIGNING_KEY` | generated (one line, literal `\n`) | **yes** | |
| `OGK_POLICY_SIGNING_KEY_ID` | `stg-k1` | no | |

Must be **absent** on the app: `OGK_TLS_CERT`, `OGK_TLS_KEY`, `WEB_CONCURRENCY`,
`FORWARDED_ALLOW_IPS`, `OGK_DATABASE_PATH`, `OGK_WS_AUTH_FRAME`. Leave `OGK_TRUSTED_PROXIES` and
`OGK_CORS_ORIGINS` unset.

**Enabling docs later** (`OGK_EXPOSE_DOCS=true`) makes the API description public, and the docs
page loads scripts from a third-party CDN.

## Secrets

- Generate **new** keys for staging with `ogk keys generate`. Never copy them from another
  environment.
- `scripts/set_staging_env.py` sends them. It validates the file first, sends values through
  stdin, requires an explicit app id, confirms the three keys are stored as secrets, and never
  prints a secret. It also **discards the CLI's own output**: when the API rejects a value, the CLI
  prints the value back (confirmed offline against CLI 0.28.1).
- It refuses key material that also appears in a `.env` or `.env.production` beside the file. It
  **cannot** check secrets kept elsewhere, such as on a production host.
- `stg-` key ids are a labelling guard. They do not prove that keys differ.
- Do not pipe secrets in Windows PowerShell 5.1: it adds a byte-order mark that corrupts them.
- Do not set `FASTAPI_CLOUD_DEBUG`. Do not run `ogk keys generate --force` on a file in use.
- Secrets cannot be read back from the platform (**Documented**). A variable that already exists
  keeps its secret flag, so delete a plain one before setting it as a secret.

## Pre-deployment checklist

- [ ] The diff has been reviewed and committed ([commit plan](#commit-plan)); `git status` shows
      nothing you do not intend to deploy. `fastapi deploy` uploads the **working directory**.
- [ ] Tests, Ruff, Mypy, and import contracts pass.
- [ ] The upload listing shows only `.python-version`, `README.md`, `alembic.ini`, `migrations/`,
      `pyproject.toml`, `uv.lock`, and `src/`.
- [ ] The linked app is the **staging** app (check its id and hostname in the dashboard).
- [ ] Maximum replicas is **1** (dashboard → Autoscaling; **Documented**: Hobby allows 1–3).
- [ ] The app has no leftover variables, especially production secrets or the "must be absent"
      names above.
- [ ] `.env.staging` is new, its keys were generated for staging, and the dry run succeeds.
- [ ] `OGK_EXPOSE_DOCS=false`.

## Deploy

Run from the repository root in PowerShell.

**1. Preflight (local only).**

```powershell
.\.venv312\Scripts\ruff.exe check .
.\.venv312\Scripts\mypy.exe
.\.venv312\Scripts\lint-imports.exe
.\.venv312\Scripts\python.exe -m pytest tests -q
.\.venv312\Scripts\python.exe -I -c "from pathlib import Path; from fastapi_cloud_cli.commands.deploy.archive import _rignore_walk; r=Path('.').resolve(); print(*sorted(p.relative_to(r).as_posix() for p in _rignore_walk(r) if not p.is_dir()), sep='\n')"
git status --short
```

**2. Select the app.**

```powershell
.\.venv312\Scripts\fastapi.exe login
.\.venv312\Scripts\fastapi.exe cloud whoami
$APP = (Get-Content .fastapicloud\cloud.json | ConvertFrom-Json).app_id
$APP    # confirm in the dashboard that this is the STAGING app
.\.venv312\Scripts\fastapi.exe cloud env list --app-id $APP
```

If there is no `.fastapicloud\cloud.json`, set `$APP` to the id shown in the dashboard. Delete
each leftover variable with:

```powershell
.\.venv312\Scripts\fastapi.exe cloud env delete NAME --app-id $APP --no-redeploy --yes
```

**3. Create the secrets.**

```powershell
if (Test-Path .env.staging) { throw ".env.staging already exists: review it first" }
Copy-Item .env.staging.example .env.staging
notepad .env.staging      # set only OGK_ALLOWED_HOSTS to your staging hostname; save and close
.\.venv312\Scripts\ogk.exe keys generate --env-file .env.staging
.\.venv312\Scripts\python.exe -m scripts.set_staging_env
```

Check the dry run: values as in the table, and each secret shown as redacted. Then send:

```powershell
.\.venv312\Scripts\python.exe -m scripts.set_staging_env --apply --app-id $APP
.\.venv312\Scripts\fastapi.exe cloud env list --app-id $APP
```

If it stops part-way, fix the cause and run it again. Keep `.env.staging` private.

**4. Deploy.**

```powershell
.\.venv312\Scripts\fastapi.exe deploy --app-id $APP
```

The accepted deployment was not made from the working directory. It used a **clean, detached
worktree** of the merged commit with LF line endings, after building the upload archive locally and
comparing it with the commit file by file. Prefer this: pass the worktree path before `--app-id`.

**Database migration:** no manual step. Startup migrates under the instance lock, and fails if it
cannot.

## Post-deployment verification

```powershell
$H = "YOUR-STAGING-HOSTNAME"
function Get-Status($path) { curl.exe -sS -o NUL -w "%{http_code}" "https://$H$path" }

# 1. Health: both print {"status":"ok"}
curl.exe -sS "https://$H/api/v1/health/live"
curl.exe -sS "https://$H/api/v1/health/ready"

# 2. HSTS: expect "strict-transport-security: max-age=86400" (the edge may change it: record it)
curl.exe -sS -D - -o NUL "https://$H/api/v1/health/live"

# 3. Nothing else is served: every line must print 404
foreach ($p in "/", "/docs", "/api/v1/docs", "/api/v1/openapi.json", "/openapi.json") { "$p $(Get-Status $p)" }
curl.exe -sS -o NUL -w "%{http_code}" -X POST "https://$H/api/v1/auth/login"

# 4. Plain HTTP: expect 301 to https
curl.exe -sS -o NUL -w "%{http_code} %{redirect_url}" "http://$H/api/v1/health/live"

# 5. Evidence only: 200 means the edge replaced the header; 403 means it passed yours through
curl.exe -sS -o NUL -w "%{http_code}" -H "X-Forwarded-Proto: http" "https://$H/api/v1/health/live"

# 6. Logs
.\.venv312\Scripts\fastapi.exe cloud logs --app-id $APP --no-follow --since 30m --tail 500
.\.venv312\Scripts\fastapi.exe cloud logs --app-id $APP --no-follow --since 30m --tail 500 |
  Select-String -SimpleMatch "PRIVATE KEY", "OGK_INDEX_KEY", "OGK_DATA_KEYS"   # expect no output
.\.venv312\Scripts\fastapi.exe cloud deployments list --app-id $APP --limit 5
```

### Log retrieval limits

Observed 2026-11-29 with CLI 0.28.1:

- `fastapi cloud logs` returns **at most 1,000 lines** (`--tail` maximum).
- A 48-hour window was refused: `Cannot fetch logs older than 1 day`, with the hint
  `Log retention depends on your plan.`

These are limits on **retrieval** only. They do not show the account's plan, how long logs are
stored, or that any line was deleted. Under frequent probing, 1,000 lines cover far less than a
day: fetch soon after the events, use a narrow `--since`, and check that the oldest line returned
is older than the window you are checking. A line that is no longer returned has not been shown to
be deleted.

Record results in the [acceptance record](#cloud-acceptance-record). Check 5 does not verify
client IPs, so STG-6 stays blocked whatever it returns.

If normal requests return `403`, the platform is reporting them as plaintext. Stop and report it;
do not remove the check. If they return `400`, `OGK_ALLOWED_HOSTS` does not match the hostname.

## Controlled redeployment and cold-start verification

Run only after approval. Do **not** regenerate or re-upload secrets, and do not change variables.

**Before, in this order. Stop if any step fails.**

1. **Maximum replicas:** dashboard → Autoscaling shows **1**. Record it. If it does not, fix that
   first and do not deploy.
2. The [commits](#commit-plan) are pushed and the GitHub Actions run of that revision **passed**.
3. The revision contains T257 (or is M0-based). A build with Phase 3 code needs a separate approval.
4. `git status --short` shows no change under `src/`, `migrations/`, `pyproject.toml`, or
   `uv.lock`. Record `git rev-parse HEAD`.
5. The preflight passes. Save the current `deployments list`.
6. **Keep the existing secrets and variables.** Do not run `ogk keys generate` or
   `set_staging_env`.

**How to read persistence.** At startup Alembic logs `Running upgrade ...` (`Running %s` in a
build without the F-3 fix) **only when it applies a migration**. For one new instance running the
same schema revision:

| New instance's startup logs | Meaning |
|---|---|
| a `Running` line | its database was empty or behind: data did not carry over |
| `Context impl` and `startup`, no `Running` line | its database was already at head: the file was still there **that time** |
| no startup lines | no new instance was observed: inconclusive |

One observation never guarantees persistence. STG-3 stays in force.

### A. Redeployment

Window 1, start the probe (10 minutes). Failed responses are saved in full:

```powershell
$URL = "https://ogk-server-527cb4e6.fastapicloud.dev/api/v1/health/ready"
$LOG = Join-Path $env:TEMP "ogk-probe.csv"
Set-Content $LOG "utc,status,seconds,request_id" -Encoding utf8
$END = (Get-Date).AddMinutes(10)
while ((Get-Date) -lt $END) {
    $out = @(curl.exe -s -i --max-time 60 -w "`nRESULT %{http_code} %{time_total}" $URL)
    $r = ($out | Select-String "^RESULT ").Line -split " "
    $id = $out | Select-String "^x-request-id: (\S+)" | ForEach-Object { $_.Matches[0].Groups[1].Value }
    $line = "{0},{1},{2},{3}" -f (Get-Date).ToUniversalTime().ToString("o"), $r[1], $r[2], $id
    $line
    Add-Content $LOG $line -Encoding utf8
    if ($r[1] -ne "200") { Add-Content "$LOG.failures.txt" (@($line) + $out) -Encoding utf8 }
    Start-Sleep -Seconds 2
}
```

Window 2, from the committed tree, once the probe shows 200:

```powershell
$APP = (Get-Content .fastapicloud\cloud.json | ConvertFrom-Json).app_id
(Get-Date).ToUniversalTime().ToString("o")
.\.venv312\Scripts\fastapi.exe deploy --app-id $APP
```

After the probe ends:

```powershell
.\.venv312\Scripts\fastapi.exe cloud logs --app-id $APP --no-follow --since 30m --tail 1000
.\.venv312\Scripts\fastapi.exe cloud deployments list --app-id $APP --limit 5
```

- **Pass:** the deployment succeeds, `ready` returns 200 afterwards, the new instance logs
  `startup` with no errors, and logs contain no secrets.
- **Record, not pass or fail:** count and time span of non-200 results; whether each had an
  `x-request-id`; the order of the new `startup` and old `shutdown` lines (a new startup first
  indicates overlap); the persistence reading above.
- The check suite in [post-deployment verification](#post-deployment-verification) still passes.
- **Privacy:** send no WebSocket request until the new instance is known to serve all traffic.
  Then send synthetic requests; each must be refused and have its `[client]` log record. A missing
  record is inconclusive, not a pass. Report counts only, and rescan after a delay.

### B. Cold start

1. Stop the probe and every monitor. Close browser tabs for the app.
2. Wait 30 minutes. The idle timeout is **Not documented**; any request restarts the wait.
3. Send one request and note the time:

   ```powershell
   (Get-Date).ToUniversalTime().ToString("o")
   curl.exe -sS -i --max-time 90 -w "`nconnect=%{time_connect} tls=%{time_appconnect} first_byte=%{time_starttransfer} total=%{time_total}`n" "https://ogk-server-527cb4e6.fastapicloud.dev/api/v1/health/ready"
   ```

4. Fetch the logs. A cold start is **confirmed only if** a new `startup` line appears at or after
   that time. Otherwise it is inconclusive: wait longer and repeat.
5. Record status, timings, `x-request-id`, and the persistence reading. One sample is not a
   latency measurement.

### C. Record

| Item | Value |
|---|---|
| Date, deployed commit, CI run link | |
| Maximum replicas (before and after) | |
| Probe: total requests, non-200 count, first and last failure (UTC) | |
| `x-request-id` of failed responses, or "absent" | |
| New `startup` and old `shutdown` times, and their order | |
| `Context impl` seen / `Running upgrade` seen | |
| Cold start confirmed, inconclusive, or not run; timings | |
| `transport_observed` details | |
| Secrets or client IPs found in application or build logs | |

These checks cannot establish durable storage, trusted client IPs, WebSocket compatibility, or
platform-wide single-instance enforcement.

Before sharing results, remove client IP addresses and anything that looks like a secret.

## Rollback

Platform rollback is **not available** (**Documented** as coming soon).

- **A failed deployment** leaves the last successful one live (**Documented**).
- **First deployment:** there is no earlier good version. To withdraw it, disable or delete the app
  in the dashboard. If secrets may have been exposed, delete them and generate new ones.
- **Later deployments:** deploy the last good commit from a separate checkout:

  ```powershell
  git worktree add ..\ogk-rollback GOOD-COMMIT
  .\.venv312\Scripts\fastapi.exe deploy ..\ogk-rollback --app-id $APP
  git worktree remove ..\ogk-rollback
  ```

  Only roll back to a commit that contains the health-only gate. Older builds have no staging mode
  or no scope enforcement.
- Do not downgrade the database. If startup reports a schema mismatch, set `OGK_DATA_DIR` to a new
  directory.
- Variable changes are not versioned. To restore them, rerun the script with the earlier
  `.env.staging`.

## Commit plan

History. M0 was merged to `main` by pull request #2 (merge `bf9d0d5`), and the privacy fix by pull
request #3 (merge `d0320fe`).

| Hash | Commit |
|---|---|
| `c07ad95` | `test(contract-pack): regenerate TLS fixtures` |
| `1a4e905` | `feat(platform): complete M0 foundations and add health-only managed-TLS staging` |
| `74429a2` | `docs: record FastAPI Cloud staging profile and approved exceptions` |
| `4289fc7` | `ci: run the matrix interpreter and audit dependencies without the project` |
| `9fb5133` | `fix(logging): format Alembic migration messages` |
| `ffb7c99` | `ci: make nightly performance gate milestone-aware` |
| `95abd1c` | `docs: track Option A staging safeguards (T257) and record approvals` |
| `c0aa7c1` | `fix(ci): enforce milestone and release performance requirements` |
| `dbfecdb` | `docs(spec): strengthen NFR-005 operational logging privacy` |
| `b551eaa` | `fix(logging): prevent client address and credential exposure` |

Commit `c07ad95` on its own fails Ruff and Mypy, as the previous `HEAD` did; the next commit fixes
both. The `.agents/skills` deletions and the root file `ruff.exe check .` are not part of this work.

### Pull request #1: on hold

**Decision (project owner, 2026-11-29):** do not merge, close, modify, or delete pull request #1
or its branch, and do not cherry-pick from it. On 2026-11-29 it was verified as an **open draft** at
`bf85a99`. The analysis below was made before pull requests #2 and #3 merged and has not been
repeated.

- Branch `copilot/fix-quality-job-failure` at `bf85a99`: four commits on top of `b795474`, changing
  24 files. It targets lint, type, and dependency audit failures of the `quality` job.
- A trial merge with `ffb7c99`, made without changing the repository, **conflicts in 16 files**:
  `.github/workflows/ci.yml`, `pyproject.toml`, `scripts/check_traceability.py`,
  `tests/conftest.py`; under `src/ogk/`: `modules/audit/infrastructure/store.py` and, in
  `platform/`, `db/types.py`, `db/uow.py`, `health.py`, `instance.py`, `jobs.py`,
  `security/cipher.py`, `security/keys_cli.py`, `web/middleware.py`; and, under
  `tests/integration/`: `audit/test_atomic_audit.py`, `platform/test_db_uow.py`,
  `platform/test_instance_guard.py`. Of its other eight files, six are also changed by this branch
  without conflict, and two only by pull request #1.
- **Audit weakness:** its audit step is
  `uvx pip-audit --strict --requirement <(uv export --frozen --no-dev --no-hashes --no-emit-project)`.
  With process substitution, a failed export is not detected: in a test of that form, the export
  failed, pip-audit reported no known vulnerabilities, and the step **passed**. This branch's
  workflow writes the export to a file instead.
- Its workflow change does not set `UV_PYTHON`, so its 3.11 job would still run Python 3.12.

If pull request #1 were merged, it could bring back the weaker audit while conflicts are resolved.

## Transport

**Observed** on a generic `*.fastapicloud.dev` hostname (edge behaviour, not a platform promise):

- TLS 1.0 and 1.1 are refused; TLS 1.2 and 1.3 are accepted.
- Plain HTTP receives `301` to HTTPS from Cloudflare.
- The certificate is a **shared wildcard** (`*.fastapicloud.dev`) from Google Trust Services with
  a validity of about 90 days.

**Not documented, therefore unverified (STG-2):** a minimum TLS version guarantee, where TLS ends,
whether the hop from there to the application is encrypted or isolated, who can read traffic on
that path, which proxy headers are sent, and the proxy addresses.

The application cannot verify the client's TLS connection. It uses headers only to refuse: a
request reported as `X-Forwarded-Proto: http` is rejected, forwarded host headers are ignored, and
HSTS (one day, this host only) is added. CORS accepts only exact `https` origins.

**Client IP addresses are unverified (STG-6).** No served endpoint uses them. The deployment
logs `client_ip_unverified`, so it has `FORWARDED_ALLOW_IPS=*`; see finding F-1. A command-line
flag set by the platform cannot be detected.

**WebSockets** are refused by staging, and platform support is **Not documented**. Before US3
relies on it, verify upgrade, `Authorization` passthrough, close codes `4401`, `4403`, and `4409`,
idle timeout, and redeploy behaviour, under a new approval.

## Database, instances, and lifecycle

SQLite stays. **The database is disposable (STG-3)**: no persistent storage is documented. Assume
any deploy, restart, or scale-to-zero erases all data.

- Migrations run at startup under the instance lock and a migration lock. If they fail or the
  scripts are missing, startup fails; `/health/ready` checks the schema head. **Simulated** with
  editable and non-editable installs.
- If a disk survives with a newer schema than the code, startup is refused. A restore-pending
  marker also blocks startup.
- **The instance lock is a local file, not distributed enforcement.** Separate disks mean separate
  locks and separate databases. A maximum of 1 replica does not prevent overlap during a deploy
  (**Documented**: gradual rollout).
- **Scale to zero** is on by default and Hobby cannot disable it (**Documented**). Jobs do not run
  while stopped.

**Integration tests:** only health tests are possible now. Production availability, retention,
5-second command, and 60-second propagation requirements are **not** satisfied or measured here.

## Production blockers

Staging acceptance removes none of these.

- M0 is closed for **health-only staging only**. The `nightly` and `release-gate` CI jobs are not
  verified.
- Parent accounts, authentication, and child profiles (US1) are built and tested **locally
  only**; they are not deployed, and STG-6 keeps authentication off cloud staging. Every other
  business feature is unbuilt (179 of 257 tasks open). Separately, the final release checklist
  has 9 open items, and release-mode traceability has not passed.
- **Certificate pinning** is unresolved for any managed platform. FastAPI Cloud cannot meet it;
  production must run where the application terminates TLS (R-13).
- **Client IP trust** (F-1) is unresolved on this platform.
- Durable storage, backup and restore, deletion replay, and platform-wide single instance are
  unverified on any production host, and no production host has been verified.
- WebSocket behaviour, command latency, policy propagation, and load targets are unmeasured.
- External validations (Contract Pack sign-off, frontend compatibility, real agent) are pending.

## Approved exceptions

Approved by the project owner on 2026-11-29, **for staging only**. The constitution, spec
requirements, and agent contracts are unchanged.

| ID | Exception | Conflicts with | Approval condition |
|---|---|---|---|
| STG-1 | No certificate pinning | R-13; agent-sync-protocol §2; NFR-002 | Only in a **dedicated staging agent build** for the **explicitly approved staging hostname**; standard certificate and hostname validation stay enabled |
| STG-2 | TLS ends at the platform | Constitution IX; NFR-001 | The unverified internal transport limits are documented ([Transport](#transport)) |
| STG-3 | Disposable SQLite | Constitution V, XI, XII; FR-061, FR-076a, FR-082 | No real user or children's data |
| STG-4 | Overlapping instances | R-02; Constitution XIV | **M0 health testing only.** Reassess before deploying stateful business features. Shipping inactive Phase 3 code and unapplied migrations is acceptable **only after** T257's tests prove staging cannot run business migrations, services, or jobs |
| STG-5 | Scale to zero | Constitution VII, XI, XIV | No claim that production availability or retention requirements are met |
| STG-6 | Unverified client IPs | Constitution VI, XII | **M0 health endpoints only.** Authentication deployment is blocked until trusted proxy handling is verified or an explicitly approved alternative is implemented |
| STG-7 | Third parties carry the traffic (platform, Cloudflare) | Constitution VII | **Synthetic data only, mandatory** |

The [health-only gate](#deployment-scope-health-only) enforces the route part of STG-4 and STG-6;
migrations and jobs rely on the interim rule. STG-1, STG-3, and STG-7 rely on people following the
rules; the software cannot tell synthetic data from real data.

**Approved staging hostname for STG-1** (project owner, 2026-11-29), exact match only, with no
wildcard, subdomain, or sibling host:

```text
ogk-server-527cb4e6.fastapicloud.dev
```

The staging agent build keeps normal certificate-chain and hostname validation. A different
hostname, for example after recreating the app, needs a new approval. Production pinning
requirements are unchanged. No agent can use staging yet, because no agent endpoint is served.

## For the Windows Agent developer

1. Pinning cannot work against FastAPI Cloud (shared wildcard certificate, short validity). Skip
   it **only** in a dedicated staging build, **only** for the exact hostname
   `ogk-server-527cb4e6.fastapicloud.dev`.
2. Keep standard certificate-chain and hostname validation enabled, with TLS 1.2 or higher.
3. Production builds must be unable to enable this (build-time separation, not a runtime setting),
   and must still fail closed on a pin mismatch.
4. Use only a test VM with synthetic data, never a real child's computer.
5. Staging data can vanish: expect to re-enroll.

Contract Pack v1 is unchanged. Recording STG-1 in the agent protocol needs a new pack version and
has not been done.

## Other notes

- `fastapi[standard]` puts the FastAPI Cloud CLI and `sentry-sdk` in the runtime. The application
  does not initialise Sentry, and the `fastapi` command does not either (CLI 0.28.1).
- A refused WebSocket is logged with `[client]` in place of the address (F-6).
- Startup refusals under an external server exit with uvicorn's status, not 78.

## Sources

[How it works](https://fastapicloud.com/docs/builds-and-deployments/how-it-works/) ·
[Deployments](https://fastapicloud.com/docs/builds-and-deployments/deployments/) ·
[Database migrations](https://fastapicloud.com/docs/builds-and-deployments/database-migrations/) ·
[Environment variables](https://fastapicloud.com/docs/builds-and-deployments/environment-variables/) ·
[Autoscaling](https://fastapicloud.com/docs/advanced-features/autoscaling/) ·
[Custom domains](https://fastapicloud.com/docs/advanced-features/custom-domains/) ·
[Upload filter](https://fastapicloud.com/docs/builds-and-deployments/fastapicloudignore/)
