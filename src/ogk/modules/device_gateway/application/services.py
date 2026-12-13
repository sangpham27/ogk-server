"""The device gateway use cases and its connection registry, assembled once by the composition
root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.device_gateway.application.commands import OpenCommands
from ogk.modules.device_gateway.application.context import GatewayContext
from ogk.modules.device_gateway.application.heartbeat import ProcessHeartbeat
from ogk.modules.device_gateway.application.sessions import (
    AuthenticateSocket,
    LatestRevision,
    RefreshSocket,
)
from ogk.modules.device_gateway.registry import ConnectionRegistry


@dataclass
class GatewayServices:
    ctx: GatewayContext
    registry: ConnectionRegistry
    heartbeat: ProcessHeartbeat = field(init=False)
    authenticate_socket: AuthenticateSocket = field(init=False)
    latest_revision: LatestRevision = field(init=False)
    refresh_socket: RefreshSocket = field(init=False)
    open_commands: OpenCommands = field(init=False)

    def __post_init__(self) -> None:
        self.heartbeat = ProcessHeartbeat(self.ctx)
        self.authenticate_socket = AuthenticateSocket(self.ctx)
        self.latest_revision = LatestRevision(self.ctx)
        self.refresh_socket = RefreshSocket(self.ctx)
        self.open_commands = OpenCommands(self.ctx)
