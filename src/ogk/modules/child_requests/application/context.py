"""Collaborators of the child-request use cases (wired in ``ogk.bootstrap``).

Mutable on purpose: tests replace a collaborator on the one instance the services use.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.child_requests.application.repositories import RequestRepository
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator


@dataclass
class ChildRequestsContext:
    uow: UnitOfWorkFactory
    clock: Clock
    ids: IdGenerator
    requests: Callable[[UnitOfWork], RequestRepository]
    registrable_domain: Callable[[str], str]
