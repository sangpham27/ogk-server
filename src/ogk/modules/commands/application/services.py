"""The commands use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.commands.application.context import CommandsContext
from ogk.modules.commands.application.delivery import DeviceCommandQueue, MarkDelivered
from ogk.modules.commands.application.device_events import AcknowledgeCommand, ReportCommandResult
from ogk.modules.commands.application.expiry import ExpireCommands
from ogk.modules.commands.application.grants import ChildRequestGrants
from ogk.modules.commands.application.issue import IssueCommand
from ogk.modules.commands.application.read import GetCommand, ListCommands
from ogk.modules.commands.application.retention import RetainCommands
from ogk.platform.ratelimit import SlidingWindowRateLimiter

# Contract Pack v1.5.0: 10 commands per device per minute (research R-77). Memory only: one
# worker (R-02); a restart clears the window.
ISSUE_LIMIT = 10
ISSUE_WINDOW_SECONDS = 60


@dataclass
class CommandsServices:
    ctx: CommandsContext
    issue: IssueCommand = field(init=False)
    list_commands: ListCommands = field(init=False)
    get_command: GetCommand = field(init=False)
    acknowledge: AcknowledgeCommand = field(init=False)
    report_result: ReportCommandResult = field(init=False)
    mark_delivered: MarkDelivered = field(init=False)
    queue: DeviceCommandQueue = field(init=False)
    expiry: ExpireCommands = field(init=False)
    retention: RetainCommands = field(init=False)
    issues: SlidingWindowRateLimiter = field(init=False)
    child_request_grants: ChildRequestGrants = field(init=False)

    def __post_init__(self) -> None:
        self.issues = SlidingWindowRateLimiter(
            self.ctx.clock, limit=ISSUE_LIMIT, window_seconds=ISSUE_WINDOW_SECONDS
        )
        self.issue = IssueCommand(self.ctx, self.issues)
        self.list_commands = ListCommands(self.ctx)
        self.get_command = GetCommand(self.ctx)
        self.acknowledge = AcknowledgeCommand(self.ctx)
        self.report_result = ReportCommandResult(self.ctx)
        self.mark_delivered = MarkDelivered(self.ctx)
        self.queue = DeviceCommandQueue(self.ctx.clock, self.ctx.commands)
        self.expiry = ExpireCommands(self.ctx)
        self.retention = RetainCommands(self.ctx)
        self.child_request_grants = ChildRequestGrants(self.ctx)
