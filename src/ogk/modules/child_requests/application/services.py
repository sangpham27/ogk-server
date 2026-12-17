"""The child-request use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.child_requests.application.context import ChildRequestsContext
from ogk.modules.child_requests.application.submit import SubmitRequest


@dataclass
class ChildRequestsServices:
    ctx: ChildRequestsContext
    submit: SubmitRequest = field(init=False)

    def __post_init__(self) -> None:
        self.submit = SubmitRequest(self.ctx)
