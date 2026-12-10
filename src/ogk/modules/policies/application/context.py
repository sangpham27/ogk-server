"""Collaborators shared by the policies use cases (wired in ``ogk.bootstrap``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.audit.public import AuditRecorder
from ogk.modules.classification.public import ClassificationSnapshot, SystemRevisions
from ogk.modules.households.public import ChildDirectory
from ogk.modules.policies.application.ports import DeviceScopeReader, PolicyChangeNotifier
from ogk.modules.policies.domain.repositories import (
    DevicePolicyStateRepository,
    ExemptionRepository,
    PolicyRepository,
)
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator
from ogk.platform.security.signing import PolicySigner


@dataclass(frozen=True)
class PoliciesContext:
    uow: UnitOfWorkFactory
    policies: Callable[[UnitOfWork], PolicyRepository]
    states: Callable[[UnitOfWork], DevicePolicyStateRepository]
    exemptions: Callable[[UnitOfWork], ExemptionRepository]
    system_revisions: Callable[[UnitOfWork], SystemRevisions]
    classification: Callable[[UnitOfWork], ClassificationSnapshot]  # the dataset in force (R-52)
    children: ChildDirectory
    devices: DeviceScopeReader
    notifier: PolicyChangeNotifier
    clock: Clock
    ids: IdGenerator
    audit: AuditRecorder
    signer: PolicySigner  # built once from the settings; enrollment shares its public key
