# Test evidence

Captured test runs that show the test-first cycle for individual tasks (tasks.md). Commands were
run from the repository root with Python 3.12 and `-W error`.

| File | Task | Phase | Command | Result |
|---|---|---|---|---|
| `t258-red-targeted.txt` | T258 | RED | `pytest -p no:randomly -q -rf tests/api/identity/test_auth_contract.py tests/security/test_sessions.py tests/acceptance/test_q01_q02_accounts.py tests/unit/identity/test_password_and_lockout.py` | 5 failed (423 instead of 401; no hash check on the locked path), 64 passed |
| `t258-red-full-suite.txt` | T258 | RED | `pytest -q -W error tests` (the five tests marked `red(story="US1")`) | 876 passed, 5 xfailed |
| `t259-green-targeted.txt` | T259 | GREEN | same targeted command as the RED run | 69 passed |
| `t259-green-full-suite.txt` | T259 | GREEN | `pytest -q -W error tests --randomly-seed=1 --cov=src/ogk` (no red markers left) | 881 passed, coverage 94 % |
