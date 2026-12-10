"""Fail any audit write with actor ``SYSTEM`` while installed (tasks T305; constitution XII, R-39).

``SYSTEM`` means no request triggered the change: a migration or a scheduled job. Inside the API,
security, acceptance and simulated-agent suites every write is triggered by a request, so the
root conftest installs this guard for them: an insert of a household or policy audit row with
actor ``SYSTEM`` raises ``SystemActorWrite`` inside the flush, which fails the request and the
test. Raw SQL a test runs to set up a database is not an ORM insert and is not checked.
"""

from __future__ import annotations

from types import TracebackType
from typing import Any

from sqlalchemy import event

from ogk.modules.audit.infrastructure.models import HouseholdAuditRow, PolicyAuditRow

GUARDED = ((HouseholdAuditRow, "actor_type"), (PolicyAuditRow, "actor_role"))


class SystemActorWrite(AssertionError):
    """A request-triggered change was about to be audited as ``SYSTEM``."""


class SystemActorGuard:
    def __init__(self) -> None:
        self.refused: list[str] = []
        self._listeners = [(row, self._checker(column)) for row, column in GUARDED]

    def _checker(self, column: str) -> Any:
        def check(_mapper: Any, _connection: Any, target: Any) -> None:
            if getattr(target, column) == "SYSTEM":
                where = f"{target.__tablename__}: {target.action}"
                self.refused.append(where)
                raise SystemActorWrite(
                    f"a request-triggered change was audited as SYSTEM ({where})"
                )

        return check

    def __enter__(self) -> SystemActorGuard:
        for row, listener in self._listeners:
            event.listen(row, "before_insert", listener)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        for row, listener in self._listeners:
            event.remove(row, "before_insert", listener)
