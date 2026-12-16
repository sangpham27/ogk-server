"""The privacy use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.privacy.application.child_purge import PurgeDeletedChildren
from ogk.modules.privacy.application.child_revocation import RevokeDeletedChildDevices
from ogk.modules.privacy.application.confirm import ConfirmInstruction, DeviceInstructions
from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.application.delete_child import DeleteChild
from ogk.modules.privacy.application.read import ListDeletions, ReadDeletion
from ogk.modules.privacy.application.replay import ReplayJournal
from ogk.modules.privacy.application.request import RequestActivityDeletion
from ogk.modules.privacy.application.retention import RetainPrivacyRecords
from ogk.modules.privacy.application.server_deletion import ExecuteServerDeletions


@dataclass
class PrivacyServices:
    ctx: PrivacyContext
    request_activity_deletion: RequestActivityDeletion = field(init=False)
    list_deletions: ListDeletions = field(init=False)
    read_deletion: ReadDeletion = field(init=False)
    server_deletion: ExecuteServerDeletions = field(init=False)
    instructions: DeviceInstructions = field(init=False)
    confirm_instruction: ConfirmInstruction = field(init=False)
    delete_child: DeleteChild = field(init=False)
    replay: ReplayJournal = field(init=False)
    revoke_deleted_child_devices: RevokeDeletedChildDevices = field(init=False)
    purge_deleted_children: PurgeDeletedChildren = field(init=False)
    retention: RetainPrivacyRecords = field(init=False)

    def __post_init__(self) -> None:
        self.request_activity_deletion = RequestActivityDeletion(self.ctx)
        self.list_deletions = ListDeletions(self.ctx)
        self.read_deletion = ReadDeletion(self.ctx)
        self.server_deletion = ExecuteServerDeletions(self.ctx)
        self.replay = ReplayJournal(self.ctx, self.server_deletion.run)
        self.instructions = DeviceInstructions(self.ctx)
        self.confirm_instruction = ConfirmInstruction(self.ctx)
        self.delete_child = DeleteChild(self.ctx)
        self.revoke_deleted_child_devices = RevokeDeletedChildDevices(self.ctx)
        self.purge_deleted_children = PurgeDeletedChildren(self.ctx)
        self.retention = RetainPrivacyRecords(self.ctx)
