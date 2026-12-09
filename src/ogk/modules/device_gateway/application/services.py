"""The device gateway use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.device_gateway.application.context import GatewayContext
from ogk.modules.device_gateway.application.heartbeat import ProcessHeartbeat


@dataclass
class GatewayServices:
    ctx: GatewayContext
    heartbeat: ProcessHeartbeat = field(init=False)

    def __post_init__(self) -> None:
        self.heartbeat = ProcessHeartbeat(self.ctx)
