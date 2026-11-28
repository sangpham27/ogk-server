"""Single-instance enforcement and restore safety (research R-02, R-32; ADR-0002, ADR-0016).

The WebSocket registry and the background jobs live in one process. Startup is refused (exit code
78, ``EX_CONFIG``) when:

- the worker count is not 1 (``WEB_CONCURRENCY`` or ``OGK_WORKERS``);
- another process already holds ``<data dir>/ogk.instance.lock``. This catches
  ``uvicorn --workers N``, a second container on the same volume, and a second ``ogk serve``;
- a backup restore is pending (``restore-pending`` marker).

The lock is released on shutdown; the operating system releases it if the process crashes.
``OGK_ENV=testing`` skips the worker check and the lock so tests can create app instances in
sequence.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import IO

EXIT_CONFIG = 78
LOCK_NAME = "ogk.instance.lock"
RESTORE_MARKER = "restore-pending"
WORKER_VARIABLES = ("WEB_CONCURRENCY", "OGK_WORKERS")


class StartupRefused(Exception):
    def __init__(self, message: str, exit_code: int = EXIT_CONFIG) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def check_worker_count(environ: Mapping[str, str], env: str) -> None:
    if env == "testing":
        return
    for variable in WORKER_VARIABLES:
        raw = environ.get(variable)
        if raw is None or raw == "":
            continue
        try:
            value = int(raw)
        except ValueError:
            raise StartupRefused(f"{variable} must be the integer 1") from None
        if value != 1:
            raise StartupRefused(
                f"{variable}={value} is not supported: exactly one worker is required (ADR-0002)"
            )


def check_restore_marker(data_dir: Path) -> None:
    if (data_dir / RESTORE_MARKER).exists():
        raise StartupRefused("a backup restore is pending; finish `ogk backup restore` first")


class FileLock:
    """Exclusive, non-blocking OS file lock.

    Uses ``fcntl.flock`` on POSIX and ``msvcrt.locking`` on Windows.
    """

    def __init__(self, path: Path, purpose: str = "instance") -> None:
        self.path = path
        self._purpose = purpose
        self._handle: IO[bytes] | None = None

    def acquire(self) -> FileLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")  # noqa: SIM115 - held open for the process lifetime
        try:
            if sys.platform == "win32":
                import msvcrt  # noqa: PLC0415 - platform-specific

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl  # noqa: PLC0415 - platform-specific

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise StartupRefused(
                f"another {self._purpose} already holds {self.path.name}; only one may run"
            ) from None
        self._handle = handle
        return self

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt  # noqa: PLC0415 - platform-specific

                self._handle.seek(0)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl  # noqa: PLC0415 - platform-specific

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> FileLock:
        return self.acquire()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()


def acquire_instance_lock(data_dir: Path) -> FileLock:
    return FileLock(data_dir / LOCK_NAME, purpose="ogk process")


def enforce_single_instance(
    data_dir: Path, env: str, environ: Mapping[str, str] | None = None
) -> FileLock | None:
    environ = os.environ if environ is None else environ
    check_worker_count(environ, env)
    check_restore_marker(data_dir)
    if env == "testing":
        return None
    return acquire_instance_lock(data_dir).acquire()
