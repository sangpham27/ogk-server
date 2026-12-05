"""Collaborators shared by the devices use cases (wired in ``ogk.bootstrap``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.audit.public import AuditRecorder
from ogk.modules.devices.domain.repositories import EnrollmentCodeRepository
from ogk.modules.households.public import ChildDirectory
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator


@dataclass(frozen=True)
class DevicesContext:
    uow: UnitOfWorkFactory
    codes: Callable[[UnitOfWork], EnrollmentCodeRepository]
    children: ChildDirectory
    code_hash: Callable[[str], bytes]
    """Keyed hash of a canonical pairing code: HMAC(index_key, code) (data-model.md §3.3)."""
    clock: Clock
    ids: IdGenerator
    audit: AuditRecorder
    consent_text_version: str
    """The version parents must acknowledge (``OGK_CONSENT_TEXT_VERSION``, FR-016a)."""
