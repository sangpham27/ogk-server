"""Bearer principal resolvers for the device and child-view route families (T094; R-10, R-11).

Each resolver accepts only its own token kind. A refused device token raises the use case's
error, so the agent learns why: 401 TOKEN_EXPIRED, 403 DEVICE_REVOKED or DEVICE_DELETION_PENDING,
otherwise 401 UNAUTHENTICATED. A refused child-view token is always 401 UNAUTHENTICATED.
"""

from __future__ import annotations

from ogk.modules.devices.application.services import DevicesServices
from ogk.platform.web.auth_guards import ChildViewPrincipal, DevicePrincipal


class DeviceBearerResolver:
    def __init__(self, services: DevicesServices) -> None:
        self._services = services

    def resolve(
        self, credential: str, *, allow_deletion_pending: bool = False
    ) -> DevicePrincipal | None:
        found = self._services.authenticate.execute(
            credential, allow_deletion_pending=allow_deletion_pending
        )
        return DevicePrincipal(
            device_id=found.device_id,
            child_id=found.child_id,
            parent_id=found.parent_id,
            deletion_pending=found.deletion_pending,
        )


class ChildViewBearerResolver:
    def __init__(self, services: DevicesServices) -> None:
        self._services = services

    def resolve(self, credential: str) -> ChildViewPrincipal | None:
        found = self._services.authenticate_child_view.execute(credential)
        return ChildViewPrincipal(
            child_id=found.child_id, device_id=found.device_id, parent_id=found.parent_id
        )
