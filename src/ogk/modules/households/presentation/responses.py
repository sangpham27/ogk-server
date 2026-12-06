"""Households response bodies, named like their contracts/openapi.yaml schemas (task T300).

``Child.device_count`` is in the contract but no story produces it yet (an open note under T300
in tasks.md). It is added with the story that counts a child's devices, so the answer never
carries a ``null`` the contract does not allow.
"""

from __future__ import annotations

import uuid

from ogk.modules.households.domain.child import AgeBand
from ogk.platform.web.responses import ResponseBody, Timestamp


class Child(ResponseBody):
    id: uuid.UUID
    display_name: str
    age_band: AgeBand
    time_zone: str
    version: int
    created_at: Timestamp


class ChildPage(ResponseBody):
    items: list[Child]
    next_cursor: str | None
