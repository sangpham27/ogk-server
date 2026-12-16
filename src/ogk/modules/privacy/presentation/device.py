"""The device's deletion confirmation over REST (task T193; FR-080, FR-128; research R-91;
Contract Pack v1.7.0 ``deviceConfirmDeletion``, ``DeletionConfirmation``).

``POST /device/deletion-instructions/{instruction_id}/confirmations`` with ``{deleted_at}`` (an
aware timestamp; unknown fields 422). ``200 {instruction_id, status}``; another device's or an
unknown instruction is 404. The agent's ``deleted_at`` is validated, never stored.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import AwareDatetime, BaseModel, ConfigDict

from ogk.modules.privacy.application.services import PrivacyServices
from ogk.platform.web.auth_guards import DevicePrincipal, require_device_or_deletion_pending
from ogk.platform.web.request_context import RequestContext, get_request_context
from ogk.platform.web.responses import ResponseBody

# A deleted child's device confirms its instruction too (deletion-only mode, FR-079a).
DeviceBearer = Annotated[DevicePrincipal, Depends(require_device_or_deletion_pending)]
Context = Annotated[RequestContext, Depends(get_request_context)]


class DeletionConfirmationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deleted_at: AwareDatetime


class DeletionConfirmation(ResponseBody):
    instruction_id: uuid.UUID
    status: Literal["CONFIRMED", "UNCONFIRMABLE"]


def build_device_privacy_router(services: PrivacyServices) -> APIRouter:
    router = APIRouter(tags=["device"])

    @router.post("/device/deletion-instructions/{instruction_id}/confirmations")
    def device_confirm_deletion(
        instruction_id: uuid.UUID,
        body: DeletionConfirmationCreate,  # noqa: ARG001 - validated, not stored (R-91)
        principal: DeviceBearer,
        context: Context,
    ) -> DeletionConfirmation:
        done = services.confirm_instruction.execute(
            principal.device_id, instruction_id, source_ip=context.client_ip
        )
        return DeletionConfirmation.model_validate(
            {"instruction_id": done.instruction_id, "status": done.status}
        )

    return router
