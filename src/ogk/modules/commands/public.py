"""Public interface of the ``commands`` module.

Other modules may import only this module (research R-05, R-33). ``delivery_payload`` is what an
agent receives for a command (``command.deliver`` and the REST heartbeat's ``commands`` list,
without ``server_time``, which the gateway adds): no parent, user or household field (FR-121).
``ChildRequestGrants.issue_in`` writes an approved request's grant in the caller's transaction
and ``RequestGrantStatuses`` answers a child request's grant and its effective status (US10).
"""

from __future__ import annotations

from typing import Any

from ogk.modules.commands.application.delivery import DeviceCommandQueue
from ogk.modules.commands.application.grants import ChildRequestGrants
from ogk.modules.commands.application.ports import (
    CommandNotifier,
    NoCommandNotifier,
    OperationalRetentionStep,
)
from ogk.modules.commands.domain.command import Command
from ogk.modules.commands.infrastructure.device_deactivation import CloseOpenCommands
from ogk.modules.commands.infrastructure.device_eraser import CommandsDeviceEraser
from ogk.modules.commands.infrastructure.granted_time_adapter import CommandGrantedTime
from ogk.modules.commands.infrastructure.privacy_eraser import CommandsPrivacyEraser
from ogk.modules.commands.infrastructure.request_grants import RequestGrantStatuses
from ogk.platform.web.timestamps import api_timestamp

__all__ = [
    "ChildRequestGrants",
    "CloseOpenCommands",
    "Command",
    "CommandGrantedTime",
    "CommandNotifier",
    "CommandsDeviceEraser",
    "CommandsPrivacyEraser",
    "DeviceCommandQueue",
    "NoCommandNotifier",
    "OperationalRetentionStep",
    "RequestGrantStatuses",
    "delivery_payload",
]


def delivery_payload(command: Command) -> dict[str, Any]:
    return {
        "command_id": str(command.id),
        "seq": command.seq,
        "type": command.type,
        "grant_minutes": command.grant_minutes,
        "created_at": api_timestamp(command.created_at),
        "expires_at": api_timestamp(command.expires_at),
    }
