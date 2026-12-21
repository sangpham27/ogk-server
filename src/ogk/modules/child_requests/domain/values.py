"""The vocabulary of child requests (data-model.md §3.8; Contract Pack v1.10.0 ``ChildRequest``)."""

from __future__ import annotations

REQUEST_TYPES = ("ADDITIONAL_TIME", "BLOCKED_SITE", "BLOCKED_APP")
REQUEST_STATUSES = ("PENDING", "APPROVED", "REJECTED", "EXPIRED")
PARENT_DECISIONS = ("APPROVED", "REJECTED")  # the statuses a parent sets; EXPIRED is the job's
NOTE_MAX_LENGTH = 200
EXECUTABLE_MAX_LENGTH = 128  # the FR-101 application-name rule (Contract Pack v1.10.0)
