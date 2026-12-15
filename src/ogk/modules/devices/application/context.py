"""Collaborators shared by the devices use cases (wired in ``ogk.bootstrap``)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ogk.modules.audit.public import AuditRecorder
from ogk.modules.devices.application.ports import (
    DeviceConnectionTerminator,
    DeviceDataEraser,
    DeviceDeactivationStep,
    DeviceLifecycleListener,
    DeviceReferenceChecker,
    GrantedTimeReader,
    NoDeactivationStep,
    NoGrantedTime,
    NoUsageTombstones,
    UsageTombstones,
)
from ogk.modules.devices.domain.repositories import (
    CredentialRepository,
    DeviceRepository,
    DeviceUsageRepository,
    EnrollmentCodeRepository,
)
from ogk.modules.households.public import ChildDirectory
from ogk.modules.policies.public import DevicePolicyFacts
from ogk.platform.clock import Clock
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.ids import IdGenerator


@dataclass(frozen=True)
class DevicesContext:
    uow: UnitOfWorkFactory
    codes: Callable[[UnitOfWork], EnrollmentCodeRepository]
    devices: Callable[[UnitOfWork], DeviceRepository]
    credentials: Callable[[UnitOfWork], CredentialRepository]
    usage: Callable[[UnitOfWork], DeviceUsageRepository]
    """``device_status`` and ``device_daily_usage``, written by heartbeats (T115)."""
    children: ChildDirectory
    code_hash: Callable[[str], bytes]
    """Keyed hash of a canonical pairing code: HMAC(index_key, code) (data-model.md §3.3)."""
    fingerprint_hash: Callable[[str], bytes]
    """Keyed hash of a device fingerprint: HMAC(index_key, fingerprint) (R-10)."""
    new_token: Callable[[], str]
    token_hash: Callable[[str], bytes]
    """SHA-256 of an opaque token; only this is stored (R-10)."""
    clock: Clock
    ids: IdGenerator
    audit: AuditRecorder
    consent_text_version: str
    """The version parents must acknowledge (``OGK_CONSENT_TEXT_VERSION``, FR-016a)."""
    terminator: DeviceConnectionTerminator
    """Closes a revoked or removed device's WebSocket after commit (adapter: US3, T122)."""
    lifecycle: DeviceLifecycleListener
    """Lets commands and privacy end a deactivated device's open work (T166, T192)."""
    reference_checkers: tuple[DeviceReferenceChecker, ...]
    """Other modules' rows about a device; the purge waits until none remain (T236)."""
    data_erasers: tuple[DeviceDataEraser, ...]
    """Other modules' rows the purge deletes with a due device (activity, T361, R-68)."""
    policy_facts: DevicePolicyFacts
    """A device's effective revision and governing quotas, for the read model (T318)."""
    deactivation: DeviceDeactivationStep = field(default_factory=NoDeactivationStep)
    """Runs inside a revoke, removal or reuse revocation, before commit (US6, T380, R-76)."""
    granted_time: GrantedTimeReader = field(default_factory=NoGrantedTime)
    """Executed extra-time grants of the child's local day, for the read model (T382, R-74)."""
    usage_tombstones: UsageTombstones = field(default_factory=NoUsageTombstones)
    """Local dates a privacy deletion covers; heartbeats discard them (US8, T191, R-90)."""
