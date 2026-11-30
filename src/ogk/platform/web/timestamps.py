"""API timestamp format: RFC 3339 UTC with milliseconds, e.g. ``2026-11-29T08:15:00.000Z``.

This is the format of the ``Timestamp`` schema example in contracts/openapi.yaml.
"""

from __future__ import annotations

import datetime as dt


def api_timestamp(value: dt.datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("naive datetimes are not allowed; use UTC-aware values")
    utc = value.astimezone(dt.UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def optional_timestamp(value: dt.datetime | None) -> str | None:
    return None if value is None else api_timestamp(value)
