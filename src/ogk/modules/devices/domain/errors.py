"""Devices errors. They carry machine codes and safe messages only, never codes or tokens."""

from __future__ import annotations

from ogk.shared.domain.errors import Conflict


class DeviceAlreadyEnrolled(Conflict):
    def __init__(self) -> None:
        super().__init__(
            code="DEVICE_ALREADY_ENROLLED",
            message=(
                "This computer is already enrolled as an active device. Remove the old device in"
                " the parent app first, then enroll again with a new pairing code."
            ),
        )


class VersionConflict(Conflict):
    def __init__(self, current_version: int) -> None:
        super().__init__(
            code="VERSION_CONFLICT",
            message="The device was changed by another request. Reload and retry.",
            context={"current_version": current_version},
        )
