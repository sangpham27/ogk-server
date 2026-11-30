"""The households use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.households.application.children import GetChild, ListChildren, UpdateChild
from ogk.modules.households.application.context import HouseholdsContext
from ogk.modules.households.application.create_child import CreateChild


@dataclass
class HouseholdsServices:
    ctx: HouseholdsContext
    create_child: CreateChild = field(init=False)
    get_child: GetChild = field(init=False)
    list_children: ListChildren = field(init=False)
    update_child: UpdateChild = field(init=False)

    def __post_init__(self) -> None:
        self.create_child = CreateChild(self.ctx)
        self.get_child = GetChild(self.ctx)
        self.list_children = ListChildren(self.ctx)
        self.update_child = UpdateChild(self.ctx)
