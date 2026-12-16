"""The devices use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.devices.application.authenticate import AuthenticateDevice
from ogk.modules.devices.application.child_deletion import RevokeDeletedChildDevice
from ogk.modules.devices.application.child_view import (
    AuthenticateChildView,
    ChildViewQueries,
    IssueChildViewToken,
)
from ogk.modules.devices.application.cleanup import CleanupDeviceAuth
from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.application.enroll_device import (
    ENROLLMENT_LIMIT,
    ENROLLMENT_WINDOW_SECONDS,
    EnrollDevice,
)
from ogk.modules.devices.application.issue_code import IssueEnrollmentCode
from ogk.modules.devices.application.manage_devices import (
    DeviceQueries,
    RemoveDevice,
    RenameDevice,
    RevokeDevice,
)
from ogk.modules.devices.application.purge import PurgeRemovedDevices
from ogk.modules.devices.application.record_heartbeat import RecordHeartbeatState
from ogk.modules.devices.application.tokens import (
    REFRESH_LIMIT,
    REFRESH_WINDOW_SECONDS,
    RefreshDeviceTokens,
)
from ogk.platform.ratelimit import SlidingWindowRateLimiter


@dataclass
class DevicesServices:
    ctx: DevicesContext
    issue_code: IssueEnrollmentCode = field(init=False)
    enroll: EnrollDevice = field(init=False)
    authenticate: AuthenticateDevice = field(init=False)
    refresh: RefreshDeviceTokens = field(init=False)
    queries: DeviceQueries = field(init=False)
    rename: RenameDevice = field(init=False)
    revoke: RevokeDevice = field(init=False)
    remove: RemoveDevice = field(init=False)
    cleanup: CleanupDeviceAuth = field(init=False)
    issue_child_view: IssueChildViewToken = field(init=False)
    authenticate_child_view: AuthenticateChildView = field(init=False)
    child_view: ChildViewQueries = field(init=False)
    purge: PurgeRemovedDevices = field(init=False)
    record_heartbeat: RecordHeartbeatState = field(init=False)
    revoke_deleted_child_device: RevokeDeletedChildDevice = field(init=False)

    def __post_init__(self) -> None:
        self.issue_code = IssueEnrollmentCode(self.ctx)
        limiter = SlidingWindowRateLimiter(
            self.ctx.clock, limit=ENROLLMENT_LIMIT, window_seconds=ENROLLMENT_WINDOW_SECONDS
        )
        self.enroll = EnrollDevice(self.ctx, limiter)
        self.authenticate = AuthenticateDevice(self.ctx)
        self.queries = DeviceQueries(self.ctx)
        self.record_heartbeat = RecordHeartbeatState(self.ctx)
        self.revoke_deleted_child_device = RevokeDeletedChildDevice(self.ctx)
        self.rename = RenameDevice(self.ctx)
        self.revoke = RevokeDevice(self.ctx)
        self.remove = RemoveDevice(self.ctx)
        self.cleanup = CleanupDeviceAuth(self.ctx)
        self.issue_child_view = IssueChildViewToken(self.ctx)
        self.authenticate_child_view = AuthenticateChildView(self.ctx)
        self.child_view = ChildViewQueries(self.ctx)
        self.purge = PurgeRemovedDevices(self.ctx)
        self.refresh = RefreshDeviceTokens(
            self.ctx,
            SlidingWindowRateLimiter(
                self.ctx.clock, limit=REFRESH_LIMIT, window_seconds=REFRESH_WINDOW_SECONDS
            ),
        )
