"""The devices use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.devices.application.authenticate import AuthenticateDevice
from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.application.enroll_device import (
    ENROLLMENT_LIMIT,
    ENROLLMENT_WINDOW_SECONDS,
    EnrollDevice,
)
from ogk.modules.devices.application.issue_code import IssueEnrollmentCode
from ogk.platform.ratelimit import SlidingWindowRateLimiter


@dataclass
class DevicesServices:
    ctx: DevicesContext
    issue_code: IssueEnrollmentCode = field(init=False)
    enroll: EnrollDevice = field(init=False)
    authenticate: AuthenticateDevice = field(init=False)

    def __post_init__(self) -> None:
        self.issue_code = IssueEnrollmentCode(self.ctx)
        limiter = SlidingWindowRateLimiter(
            self.ctx.clock, limit=ENROLLMENT_LIMIT, window_seconds=ENROLLMENT_WINDOW_SECONDS
        )
        self.enroll = EnrollDevice(self.ctx, limiter)
        self.authenticate = AuthenticateDevice(self.ctx)
