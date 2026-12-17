"""The vocabulary of child requests (data-model.md §3.8; Contract Pack v1.8.0 ``ChildRequest``)."""

from __future__ import annotations

REQUEST_TYPES = ("ADDITIONAL_TIME", "BLOCKED_SITE")
REQUEST_STATUSES = ("PENDING", "APPROVED", "REJECTED", "EXPIRED")
PARENT_DECISIONS = ("APPROVED", "REJECTED")  # the statuses a parent sets; EXPIRED is the job's
NOTE_MAX_LENGTH = 200
