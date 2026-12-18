"""The child-request use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.child_requests.application.context import ChildRequestsContext
from ogk.modules.child_requests.application.decide import DecideRequest
from ogk.modules.child_requests.application.expiry import ExpireRequests
from ogk.modules.child_requests.application.reads import GetRequest, ListRequests
from ogk.modules.child_requests.application.submit import SubmitRequest
from ogk.modules.child_requests.domain.request import RequestStatus


@dataclass
class ChildRequestsServices:
    ctx: ChildRequestsContext
    submit: SubmitRequest = field(init=False)
    list_requests: ListRequests = field(init=False)
    get_request: GetRequest = field(init=False)
    approve: DecideRequest = field(init=False)
    reject: DecideRequest = field(init=False)
    expiry: ExpireRequests = field(init=False)

    def __post_init__(self) -> None:
        self.submit = SubmitRequest(self.ctx)
        self.list_requests = ListRequests(self.ctx)
        self.get_request = GetRequest(self.ctx)
        self.approve = DecideRequest(self.ctx, RequestStatus.APPROVED)
        self.reject = DecideRequest(self.ctx, RequestStatus.REJECTED)
        self.expiry = ExpireRequests(self.ctx)
