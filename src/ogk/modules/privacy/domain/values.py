"""The vocabulary of deletion requests and instructions (data-model.md §3.10; Contract Pack
v1.7.0 ``DeletionRequest`` and ``DeletionInstruction``)."""

from __future__ import annotations

SCOPES = ("ACTIVITY", "CHILD")
SERVER_STATUSES = ("IN_PROGRESS", "COMPLETED")
INSTRUCTION_STATUSES = ("PENDING", "DELIVERED", "CONFIRMED", "UNCONFIRMABLE")
OPEN_INSTRUCTION_STATUSES = ("PENDING", "DELIVERED")
CLOSED_INSTRUCTION_STATUSES = ("CONFIRMED", "UNCONFIRMABLE")
