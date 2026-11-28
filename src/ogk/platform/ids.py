"""Identifier generator port (research R-27)."""

from __future__ import annotations

import itertools
import threading
import uuid
from typing import Protocol


class IdGenerator(Protocol):
    def new_id(self) -> uuid.UUID: ...


class Uuid4Generator:
    def new_id(self) -> uuid.UUID:
        return uuid.uuid4()


class SequentialIdGenerator:
    """Deterministic, valid UUIDv4-shaped ids for tests."""

    def __init__(self, start: int = 1) -> None:
        self._counter = itertools.count(start)
        self._lock = threading.Lock()

    def new_id(self) -> uuid.UUID:
        with self._lock:
            n = next(self._counter)
        return uuid.UUID(f"00000000-0000-4000-8000-{n:012x}")
