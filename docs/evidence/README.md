# Test evidence

Captured test runs that show the test-first cycle for individual tasks (tasks.md). Commands were
run from the repository root with Python 3.12 and `-W error`.

| File | Task | Phase | Command | Result |
|---|---|---|---|---|
| `t258-red-targeted.txt` | T258 | RED | `pytest -p no:randomly -q -rf tests/api/identity/test_auth_contract.py tests/security/test_sessions.py tests/acceptance/test_q01_q02_accounts.py tests/unit/identity/test_password_and_lockout.py` | 5 failed (423 instead of 401; no hash check on the locked path), 64 passed |
| `t258-red-full-suite.txt` | T258 | RED | `pytest -q -W error tests` (the five tests marked `red(story="US1")`) | 876 passed, 5 xfailed |
| `t259-green-targeted.txt` | T259 | GREEN | same targeted command as the RED run | 69 passed |
| `t259-green-full-suite.txt` | T259 | GREEN | `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk` (no red markers left) | 881 passed, coverage 94 % |
| `t260-red-targeted.txt` | T260 | RED | `pytest -p no:randomly -q -rxX --runxfail tests/security/test_sessions.py tests/unit/identity/test_password_and_lockout.py` (red markers disabled) | 11 failed (idle session still accepted; no `last_used_at` column; idle-timeout domain API missing), 41 passed |
| `t260-red-full-suite.txt` | T260 | RED | `pytest -q -W error tests --randomly-seed=1` (the eleven tests marked `red(story="US1")`) | 881 passed, 11 xfailed |
| `t261-red-targeted.txt` | T261 | RED | `pytest -p no:randomly -q -rf tests/integration/platform/test_schema_at_head.py` | 3 failed (no `sessions.last_used_at`, no `children.deleted_at`, no `household_audit_records`), 6 passed |
| `t261-green-targeted.txt` | T261 | GREEN | same targeted command | 9 passed |
| `t261-green-full-suite.txt` | T261 | GREEN | `pytest -q -W error tests --randomly-seed=1` (T260's eleven tests still marked red) | 882 passed, 11 xfailed. Also run: `alembic upgrade head`, `downgrade base`, `upgrade head`, `alembic check` (no drift); an existing 0001 session gets `last_used_at = created_at` |
| `t262-red-targeted.txt` | T262 | RED | `pytest -p no:randomly -q -rf --runxfail tests/security/test_sessions.py tests/unit/identity/test_password_and_lockout.py` (red markers disabled) | 12 failed (T260's eleven, plus the 12 h test now expecting `SESSION_EXPIRED`, Contract Pack v1.1.2), 40 passed |
| `t262-green-targeted.txt` | T262 | GREEN | same files plus `tests/unit/platform/test_auth_guards.py` | 59 passed |
| `t262-green-full-suite.txt` | T262 | GREEN | `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk` (no red markers left; also seeds 4242 and 90210) | 893 passed, coverage 94 % |
| `t263-red-targeted.txt` | T263 | RED | `pytest -p no:randomly -q -rf --runxfail tests/integration/audit/test_household_audit.py` (red markers disabled) | 14 failed (no `record_household_change`, no `verify_household_audit_chain`, no household records written, admin values without `"[changed]"` markers), 3 passed (append-only triggers from T261; a wrong current password writes nothing) |
| `t263-red-full-suite.txt` | T263 | RED | `pytest -q -W error tests --randomly-seed=1` (the fourteen tests marked `red(story="US1")`) | 896 passed, 14 xfailed; traceability (milestone) OK |
| `t264-green-targeted.txt` | T264 | GREEN | `pytest -p no:randomly -q -rf tests/integration/audit/test_household_audit.py` (no red markers) | 17 passed |
| `t264-green-full-suite.txt` | T264 | GREEN | `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk` (also seeds 4242 and 90210) | 910 passed, coverage 94 %; traceability (milestone) OK |
| `t265-green-targeted.txt` | T265 | GREEN | `pytest -p no:randomly -q -W error tests/acceptance/test_q01_q02_accounts.py tests/integration/platform/test_client_ip_proxy.py` (renumbered US1 tags; client IP behind a proxy) | 9 passed. Note: the run also includes the 6 client-IP tests in `tests/integration/platform/test_client_ip_proxy.py`, which were committed separately in 9cdc344; 3 of the 9 are the T265 acceptance tests |
| `t265-green-full-suite.txt` | T265 | GREEN | `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk` with US1 `done` in the manifest | 916 passed, coverage 94 % |
| `t265-traceability-milestone.txt` | T265 | GREEN | `python scripts/check_traceability.py --mode milestone --report <report of the run above>` | OK; US1 is `done` and no longer listed |
| `t265-gates.txt` | T265 | GREEN | seeds 4242 and 90210, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, red-marker count | 916 passed twice; all clean; 15 contracts kept; 0 red markers |
| `t269-red-targeted.txt` | T269 | RED | `pytest -p no:randomly -q -rf --tb=short --runxfail tests/security/test_sessions.py -k activity_write` (red marker disabled) | 3 failed (logout, password change, idle expiry): the revocation is visible inside the hook, then the activity write resets `revoked_at` to NULL while moving `last_used_at` (finding F1) |
| `t269-red-full-suite.txt` | T269 | RED | `pytest -q -W error tests --randomly-seed=1`, then `check_traceability.py --mode milestone` | 916 passed, 3 xfailed; traceability (milestone) OK |
| `t270-green-targeted.txt` | T270 | GREEN | `pytest -p no:randomly -q -rf --tb=short tests/security/test_sessions.py -k activity_write` (no red marker) | 3 passed: a revocation after the lookup stays in force |
| `t270-green-full-suite.txt` | T270 | GREEN | `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk` | 919 passed, coverage 94 % |
| `t270-gates.txt` | T270 | GREEN | traceability (milestone), seeds 4242 and 90210, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, red-marker count | OK; 919 passed twice; all clean; 15 contracts kept; 0 red markers |
| `t271-pinned-targeted.txt` | T271 | lock-in | `pytest -p no:randomly -q -rf --tb=short` on the four T271 tests | 4 passed at once: successful sign-ins count toward the address limit (US1.11, F2); no-IP requests share one bucket (R-09); no key material in the database (US1.22, F5); a refused duplicate leaves one account (US1.2, F6) |
| `t271-full-suite.txt` | T271 | lock-in | `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk` | 923 passed, coverage 94 % |
| `t271-gates.txt` | T271 | lock-in | traceability (milestone), seeds 4242 and 90210, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, red-marker count | OK; 923 passed twice; all clean; 15 contracts kept; 0 red markers |
| `f4-reset-clears-lock.txt` | T271 follow-up (F4) | lock-in | the new test, `pytest -q -W error tests --randomly-seed=1`, traceability (milestone), `ruff check`, `ruff format --check`, `mypy` | 1 passed at once: an admin reset ends a lock without the 15-minute wait; 924 passed; OK; all clean |
| `t272-red-targeted.txt` | T272 | RED | `pytest -p no:randomly -q -vv --runxfail --tb=short --show-capture=no -o truncation_limit_lines=0 -o truncation_limit_chars=0 tests/integration/audit/test_household_audit.py -k own_error` | 1 failed as expected: all six changes without a client address return `500 INTERNAL`, not `503 CLIENT_ADDRESS_UNAVAILABLE` |
| `t272-red-full-suite.txt` | T272 | RED | `pytest -q -W error tests --randomly-seed=1`, traceability (milestone), `ruff check`, `ruff format --check`, `mypy` | 924 passed, 1 xfailed; OK; all clean |
| `t272-green-targeted.txt` | T272 | GREEN | `pytest -p no:randomly -q -rf --tb=short tests/integration/audit/test_household_audit.py -k client_address` (no red marker) | 2 passed: the six changes get `503 CLIENT_ADDRESS_UNAVAILABLE` and nothing changes; an admin's own password change is not refused |
| `t272-green-full-suite.txt` | T272 | GREEN | `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk` | 926 passed, coverage 94 % |
| `t272-gates.txt` | T272 | GREEN | traceability (milestone), seeds 4242 and 90210, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, red-marker count | OK; 926 passed twice; all clean; 15 contracts kept; 0 red markers |
| `t277-full-suite.txt` | T277 | US1 done | `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk`, with US1 `done` in the manifest | 926 passed, coverage 94 % |
| `t277-gates.txt` | T277 | US1 done | traceability (milestone, exit 0), seeds 4242 and 90210, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, red-marker count, unticked US1 tasks | OK; 926 passed twice; all clean; 15 contracts kept; 0 red markers; only T277 itself was open |
| `t279-pinned.txt` | T279 | lock-in | the new test, `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk`, traceability (milestone), seeds 4242 and 90210, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, red-marker count | 1 passed at once: the client address is recorded (encrypted) but never readable in the database file; 927 passed on three seeds, coverage 94 %; OK; all clean; 0 red markers |
