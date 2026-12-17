"""Fail any audit write with actor ``SYSTEM`` while installed (tasks T305; constitution XII, R-39).

``SYSTEM`` means no request triggered the change: a migration or a scheduled job. Inside the API,
security, acceptance and simulated-agent suites every write is triggered by a request, so the
root conftest installs this guard for them: an insert of a household or policy audit row with
actor ``SYSTEM`` raises ``SystemActorWrite`` inside the flush, which fails the request and the
test. Raw SQL a test runs to set up a database is not an ORM insert and is not checked.

Changes no request triggered are let through (US8, decided 2026-12-16): with ``allow_jobs`` a
scheduled job run (``JobRunner.run_once``) may write ``SYSTEM`` records while it runs, on its own
thread only, so a request served meanwhile stays guarded. ``allow_during(owner, name)`` adds
another such entry point (the start-up journal replay, ``ReplayJournal.execute``, T194).
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import TracebackType
from typing import Any

from sqlalchemy import event

from ogk.modules.audit.infrastructure.models import HouseholdAuditRow, PolicyAuditRow
from ogk.platform.jobs import JobRunner

GUARDED = ((HouseholdAuditRow, "actor_type"), (PolicyAuditRow, "actor_role"))


class SystemActorWrite(AssertionError):
    """A request-triggered change was about to be audited as ``SYSTEM``."""


class SystemActorGuard:
    def __init__(self, *, allow_jobs: bool = False) -> None:
        self.refused: list[str] = []
        self._listeners = [(row, self._checker(column)) for row, column in GUARDED]
        self._allowed = threading.local()
        self._patches: list[tuple[Any, str, Any]] = []
        if allow_jobs:
            self.allow_during(JobRunner, "run_once")

    @contextmanager
    def not_request_triggered(self) -> Iterator[None]:
        """Within this block, on this thread, ``SYSTEM`` records are allowed."""
        self._allowed.depth = getattr(self._allowed, "depth", 0) + 1
        try:
            yield
        finally:
            self._allowed.depth -= 1

    def allow_during(self, owner: Any, name: str) -> None:
        """While installed, every call of ``owner.name`` runs inside ``not_request_triggered``."""
        self._patches.append((owner, name, getattr(owner, name)))

    def _wrap(self, original: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(original)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with self.not_request_triggered():
                return original(*args, **kwargs)

        return wrapper

    def _checker(self, column: str) -> Any:
        def check(_mapper: Any, _connection: Any, target: Any) -> None:
            if getattr(target, column) == "SYSTEM" and not getattr(self._allowed, "depth", 0):
                where = f"{target.__tablename__}: {target.action}"
                self.refused.append(where)
                raise SystemActorWrite(
                    f"a request-triggered change was audited as SYSTEM ({where})"
                )

        return check

    def __enter__(self) -> SystemActorGuard:
        for row, listener in self._listeners:
            event.listen(row, "before_insert", listener)
        for owner, name, original in self._patches:
            setattr(owner, name, self._wrap(original))
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        for row, listener in self._listeners:
            event.remove(row, "before_insert", listener)
        for owner, name, original in reversed(self._patches):
            setattr(owner, name, original)
