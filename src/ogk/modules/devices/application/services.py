"""The devices use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.application.issue_code import IssueEnrollmentCode


@dataclass
class DevicesServices:
    ctx: DevicesContext
    issue_code: IssueEnrollmentCode = field(init=False)

    def __post_init__(self) -> None:
        self.issue_code = IssueEnrollmentCode(self.ctx)
