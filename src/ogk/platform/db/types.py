"""Column types: UTC instants as sortable ISO text, UUIDs as text, local dates (research R-27)."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import Dialect, String
from sqlalchemy.types import TypeDecorator

ISO_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


class UtcDateTime(TypeDecorator[dt.datetime]):
    """Timezone-aware UTC datetime stored as ``YYYY-MM-DDTHH:MM:SS.ffffffZ``.

    The value is lexically sortable.
    """

    impl = String(27)
    cache_ok = True

    def process_bind_param(self, value: dt.datetime | None, _dialect: Dialect) -> str | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetimes are not allowed; use UTC-aware values")
        return value.astimezone(dt.UTC).strftime(ISO_FORMAT)

    def process_result_value(self, value: Any, _dialect: Dialect) -> dt.datetime | None:
        if value is None:
            return None
        return dt.datetime.strptime(str(value), ISO_FORMAT).replace(tzinfo=dt.UTC)


class UuidText(TypeDecorator[uuid.UUID]):
    impl = String(36)
    cache_ok = True

    def process_bind_param(
        self, value: uuid.UUID | str | None, _dialect: Dialect
    ) -> str | None:
        if value is None:
            return None
        return str(uuid.UUID(str(value)))

    def process_result_value(self, value: Any, _dialect: Dialect) -> uuid.UUID | None:
        return None if value is None else uuid.UUID(str(value))


class LocalDateText(TypeDecorator[dt.date]):
    impl = String(10)
    cache_ok = True

    def process_bind_param(self, value: dt.date | None, _dialect: Dialect) -> str | None:
        return None if value is None else value.isoformat()

    def process_result_value(self, value: Any, _dialect: Dialect) -> dt.date | None:
        return None if value is None else dt.date.fromisoformat(str(value))


def to_db_ts(value: dt.datetime) -> str:
    """Format an aware datetime exactly as ``UtcDateTime`` stores it (for raw-SQL comparisons)."""
    return value.astimezone(dt.UTC).strftime(ISO_FORMAT)
