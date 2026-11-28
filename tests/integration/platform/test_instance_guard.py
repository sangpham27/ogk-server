"""Single-instance guard and restore marker (T022; research R-02, R-32)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from ogk.platform.instance import (
    EXIT_CONFIG,
    RESTORE_MARKER,
    StartupRefused,
    acquire_instance_lock,
    check_restore_marker,
    check_worker_count,
    enforce_single_instance,
)

pytestmark = [pytest.mark.integration, pytest.mark.req("NFR-009")]


@pytest.mark.parametrize("env", ["production", "development"])
@pytest.mark.parametrize("variable", ["WEB_CONCURRENCY", "OGK_WORKERS"])
def test_more_than_one_worker_is_refused(env: str, variable: str) -> None:
    with pytest.raises(StartupRefused) as exc:
        check_worker_count({variable: "2"}, env)
    assert exc.value.exit_code == EXIT_CONFIG == 78


def test_one_worker_is_accepted_and_testing_is_exempt() -> None:
    check_worker_count({"WEB_CONCURRENCY": "1", "OGK_WORKERS": "1"}, "production")
    check_worker_count({"WEB_CONCURRENCY": "4"}, "testing")


def test_invalid_worker_value_is_refused() -> None:
    with pytest.raises(StartupRefused):
        check_worker_count({"OGK_WORKERS": "many"}, "production")


def test_second_instance_cannot_acquire_the_lock(tmp_path: Path) -> None:
    with acquire_instance_lock(tmp_path):
        probe = (
            "import sys; from pathlib import Path\n"
            "from ogk.platform.instance import acquire_instance_lock, StartupRefused\n"
            "try:\n"
            f"    acquire_instance_lock(Path(r'{tmp_path}')).__enter__()\n"
            "except StartupRefused as e:\n"
            "    sys.exit(e.exit_code)\n"
            "sys.exit(0)\n"
        )
        result = subprocess.run(  # noqa: S603 - runs a fixed test probe in a child Python process
            [sys.executable, "-c", probe], check=False, timeout=60
        )
        assert result.returncode == 78


def test_lock_is_released_after_shutdown(tmp_path: Path) -> None:
    with acquire_instance_lock(tmp_path):
        pass
    with acquire_instance_lock(tmp_path):
        pass


def test_restore_marker_refuses_startup(tmp_path: Path) -> None:
    check_restore_marker(tmp_path)
    (tmp_path / RESTORE_MARKER).write_text("pending", encoding="utf-8")
    with pytest.raises(StartupRefused, match="restore"):
        check_restore_marker(tmp_path)


def test_enforce_single_instance_skips_lock_in_testing(tmp_path: Path) -> None:
    assert enforce_single_instance(tmp_path, "testing", {}) is None
    lock = enforce_single_instance(tmp_path, "development", {})
    assert lock is not None
    lock.release()
