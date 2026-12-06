"""Run CI's quality gates locally, in CI's order, with ruff's cache disabled.

    uv run python scripts/check_gates.py           # every gate (about 3 minutes)
    uv run python scripts/check_gates.py --quick   # lint, types, import contracts, red markers

Ruff runs with ``--no-cache``: a stale ``.ruff_cache`` once hid an import-order error that CI's
fresh run reported (PR #11). A test file had been linted before the modules it imports existed;
ruff sorted those imports as third-party and reused the cached result after the modules appeared.

The test run writes the traceability report the last gate reads. CI's migration up/down/up and
dependency audit stay in CI. The first failing gate stops the run with its exit status.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
RED_MARKER = re.compile(r"^\s*(@pytest\.mark\.red\(|pytestmark\b.*\bmark\.red\()")
REPORT = ".traceability.json"

Runner = Callable[[Sequence[str], dict[str, str] | None], int]

GATES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ruff check", (PY, "-m", "ruff", "check", "--no-cache", ".")),
    ("ruff format", (PY, "-m", "ruff", "format", "--check", "--no-cache", ".")),
    ("mypy", (PY, "-m", "mypy")),
    # ``python -m importlinter.cli`` has no entry point and exits 0 without checking anything, so
    # this calls the function behind CI's ``lint-imports`` console script.
    (
        "import contracts",
        (PY, "-c", "from importlinter.cli import lint_imports_command; lint_imports_command()"),
    ),
    ("red markers", ()),  # checked in-process, see red_markers()
    ("tests", (PY, "-m", "pytest", "-q", "-W", "error", "-m", "not perf and not e2e_agent")),
    ("traceability", (PY, "scripts/check_traceability.py", "--mode", "milestone")),
)
SLOW = {"tests", "traceability"}


def red_markers(root: Path = ROOT) -> list[str]:
    """``file:line`` of every ``@pytest.mark.red(...)`` left in the tests."""
    found = []
    for path in sorted((root / "tests").rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if RED_MARKER.match(line):
                found.append(f"{path.relative_to(root).as_posix()}:{number}")
    return found


def _run(argv: Sequence[str], env: dict[str, str] | None) -> int:
    return subprocess.run(argv, cwd=ROOT, env=env, check=False).returncode  # noqa: S603


def main(argv: Sequence[str] | None = None, runner: Runner = _run) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true", help="skip the tests and traceability")
    args = parser.parse_args(argv)
    for name, command in GATES:
        if args.quick and name in SLOW:
            continue
        print(f"== {name}", flush=True)
        if name == "red markers":
            left = red_markers()
            for where in left:
                print(f"  red marker left: {where}")
            status = 1 if left else 0
        else:
            env = {**os.environ, "OGK_TRACEABILITY_REPORT": REPORT} if name == "tests" else None
            status = runner(command, env)
        if status != 0:
            print(f"FAILED: {name} (exit {status})", flush=True)
            return status
    print("all gates passed" + (" (quick: tests and traceability skipped)" if args.quick else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
