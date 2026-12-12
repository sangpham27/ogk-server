"""The activity use cases, assembled once by the composition root."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from ogk.modules.activity.application.context import ActivityContext
from ogk.modules.activity.application.ingest import IngestEventBatch
from ogk.modules.activity.application.retention import RetainActivity
from ogk.platform.ratelimit import SlidingWindowRateLimiter
from ogk.shared.domain.errors import RateLimited

# Contract Pack v1.4.1: 30 batches per device per 10 minutes (research R-61).
UPLOAD_LIMIT = 30
UPLOAD_WINDOW_SECONDS = 600


@dataclass
class ActivityServices:
    ctx: ActivityContext
    ingest: IngestEventBatch = field(init=False)
    retention: RetainActivity = field(init=False)
    uploads: SlidingWindowRateLimiter = field(init=False)

    def __post_init__(self) -> None:
        self.ingest = IngestEventBatch(self.ctx)
        self.retention = RetainActivity(self.ctx)
        self.uploads = SlidingWindowRateLimiter(
            self.ctx.clock, limit=UPLOAD_LIMIT, window_seconds=UPLOAD_WINDOW_SECONDS
        )

    def admit(self, device_id: uuid.UUID) -> None:
        """Count one batch for the device; 429 ``RATE_LIMITED`` past the limit."""
        decision = self.uploads.hit(str(device_id))
        if not decision.allowed:
            raise RateLimited(decision.retry_after_seconds)
