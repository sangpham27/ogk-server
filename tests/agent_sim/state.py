"""The simulated agent's local state (tasks T087; agent-sync-protocol.md §1, §7, §9).

One JSON file, written atomically (a temporary file, then a rename), so a crash never leaves half
a state behind. It holds what the real agent keeps on the computer:

- the identity and credentials: device id, child id, access and refresh tokens, the pinned
  policy-signing key, and the fingerprint the device was enrolled with;
- the applied policy revision (anti-rollback), the policy cache and its ETag (``If-None-Match``);
- the event queue: every event gets its ``event_id`` once, when queued, and keeps it across
  restarts and retries, so the server can deduplicate (§7);
- the ids of executed commands (a re-delivered command is not executed twice), the stored
  result of every completed command (re-sent on a re-delivery), the queued commands, the
  ``LOCK`` command in force, the highest lock-family ``seq`` executed, the seconds granted per
  local date, and the offset to the server's clock (US6, T168);
- local tombstones: time ranges of deleted activity that must never be uploaded again (§8), the
  deletion instructions already carried out (a repeat is only confirmed again), and whether the
  agent still enforces and records (a ``CHILD`` instruction stops both, US8);
- usage history and request drafts.

``wipe()`` implements §9 for a revoked or removed device: everything above is erased; only the
fact that the device was removed by the parent is kept, for the tray message.

Test-only code: the file holds tokens in clear text.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class AgentState:
    device_id: str | None = None
    child_id: str | None = None
    fingerprint: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    signing_key_id: str | None = None
    signing_public_key: str | None = None
    applied_revision: int = 0
    policy_cache: dict[str, Any] | None = None
    policy_etag: str | None = None
    event_queue: list[dict[str, Any]] = field(default_factory=list)
    executed_command_ids: list[str] = field(default_factory=list)
    tombstones: list[dict[str, str]] = field(default_factory=list)
    usage_history: list[dict[str, Any]] = field(default_factory=list)
    request_drafts: list[dict[str, Any]] = field(default_factory=list)
    removed_by_parent: bool = False
    command_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    command_queue: list[dict[str, Any]] = field(default_factory=list)
    lock_command: bool = False
    highest_lock_seq: int = 0
    granted_sec: dict[str, int] = field(default_factory=dict)  # local date -> seconds
    clock_offset_sec: float = 0.0  # server_time - local time (agent-sync §10)
    deleted_instruction_ids: list[str] = field(default_factory=list)  # §8, carried out
    enforcing: bool = True  # False after a CHILD instruction (§8 step 4)
    recording: bool = True

    @property
    def enrolled(self) -> bool:
        return self.device_id is not None and self.refresh_token is not None

    # ------------------------------------------------------------------ events and commands
    def queue_event(self, event: dict[str, Any]) -> str:
        """Queue an event; its ``event_id`` is fixed now and never changes."""
        queued = {**event, "event_id": event.get("event_id") or str(uuid.uuid4())}
        self.event_queue.append(queued)
        return str(queued["event_id"])

    def acknowledge_events(self, event_ids: set[str]) -> None:
        self.event_queue = [e for e in self.event_queue if e["event_id"] not in event_ids]

    def should_execute(self, command_id: str) -> bool:
        """True once per command id; a re-delivered command is acknowledged, not re-run."""
        if command_id in self.executed_command_ids:
            return False
        self.executed_command_ids.append(command_id)
        return True

    def add_tombstone(self, range_start: str | None, range_end: str) -> None:
        """Drop queued events in the range now, and remember the range for later uploads.
        No ``range_start``: from the beginning. The range includes ``range_end`` (§8)."""
        self.tombstones.append({"range_start": range_start or "", "range_end": range_end})
        self.event_queue = [e for e in self.event_queue if not self.is_tombstoned(e)]

    def is_tombstoned(self, event: dict[str, Any]) -> bool:
        value = event.get("ts") or event.get("occurred_at")
        if not value:
            return False
        at = _instant(str(value))
        return any(
            (not t["range_start"] or _instant(t["range_start"]) <= at)
            and at <= _instant(t["range_end"])
            for t in self.tombstones
        )

    # ------------------------------------------------------------------ revocation (§9)
    def wipe(self) -> None:
        """Erase credentials and every local cache; keep only the 'removed by parent' flag."""
        fresh = AgentState(removed_by_parent=True)
        self.__dict__.update(fresh.__dict__)


def _instant(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> AgentState:
        if not self.path.exists():
            return AgentState()
        return AgentState(**json.loads(self.path.read_text(encoding="utf-8")))

    def save(self, state: AgentState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps(asdict(state), sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.path)
