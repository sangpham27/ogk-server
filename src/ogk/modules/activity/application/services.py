"""The activity use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.activity.application.context import ActivityContext
from ogk.modules.activity.application.ingest import IngestEventBatch


@dataclass
class ActivityServices:
    ctx: ActivityContext
    ingest: IngestEventBatch = field(init=False)

    def __post_init__(self) -> None:
        self.ingest = IngestEventBatch(self.ctx)
