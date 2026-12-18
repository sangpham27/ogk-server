"""Collaborators of the child-request use cases (wired in ``ogk.bootstrap``).

Mutable on purpose: tests replace a collaborator on the one instance the services use.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Protocol

from ogk.modules.audit.public import AuditRecorder
from ogk.modules.child_requests.application.repositories import RequestRepository
from ogk.modules.commands.public import ChildRequestGrants
from ogk.modules.households.public import ChildDirectory
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator


class GrantStatuses(Protocol):
    """``commands.public.RequestGrantStatuses``: each request's grant and its effective status."""

    def statuses(
        self, uow: UnitOfWork, request_ids: Collection[uuid.UUID], now: dt.datetime
    ) -> dict[uuid.UUID, tuple[uuid.UUID, str]]: ...


@dataclass
class ChildRequestsContext:
    uow: UnitOfWorkFactory
    clock: Clock
    ids: IdGenerator
    requests: Callable[[UnitOfWork], RequestRepository]
    registrable_domain: Callable[[str], str]
    children: ChildDirectory
    grants: GrantStatuses
    audit: AuditRecorder
    grant_issuer: ChildRequestGrants
