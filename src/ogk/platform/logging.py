"""Structured JSON logging with redaction (Constitution XII; research R-15).

Only whitelisted context fields are emitted, so request bodies, query strings, and arbitrary
objects never reach a log line. Any field whose name looks sensitive is replaced by ``REDACTED``,
including nested keys. Exception messages are dropped; only the exception type is logged.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from typing import Any

REDACTED = "[REDACTED]"
SENSITIVE_PARTS = (
    "password",
    "token",
    "cookie",
    "authorization",
    "csrf",
    "subject",
    "key",
    "fingerprint",
    "secret",
    "session",
)
ALLOWED_FIELDS = (
    "request_id",
    "operation",
    "method",
    "path",
    "status",
    "duration_ms",
    "error_code",
    "principal_kind",
    "job",
    "count",
    "details",
    "event",
    *SENSITIVE_PARTS,
)
_STD_ATTRS = set(vars(logging.LogRecord("x", 0, "", 0, "", None, None))) | {"message", "asctime"}


QUERY_STRING = re.compile(r"\?[^\s\"']*")
# Only these loggers have their arguments interpolated: the server's lifecycle logger, and
# Alembic's migration logger, whose arguments are dialect and revision names. Arguments from
# other libraries could carry request data, so their message template is logged unformatted.
FORMATTED_LOGGERS = frozenset(
    {
        "uvicorn.error",
        "alembic.runtime.migration",
    }
)


def _message(record: logging.LogRecord) -> str:
    if not record.args or record.name in FORMATTED_LOGGERS:
        text = record.getMessage()
        return QUERY_STRING.sub("", text) if record.name in FORMATTED_LOGGERS else text
    return str(record.msg)


def _is_sensitive(name: str) -> bool:
    lowered = name.lower()
    return any(part in lowered for part in SENSITIVE_PARTS)


def _scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (REDACTED if _is_sensitive(str(k)) else _scrub(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_scrub(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(type(value).__name__)


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for name in list(vars(record)):
            if name in _STD_ATTRS:
                continue
            value = getattr(record, name)
            setattr(record, name, REDACTED if _is_sensitive(name) else _scrub(value))
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "ts": dt.datetime.fromtimestamp(record.created, dt.UTC).strftime(
                "%Y-%m-%dT%H:%M:%S.%fZ"
            ),
            "level": record.levelname,
            "logger": record.name,
            "msg": _message(record),
        }
        for name, value in vars(record).items():
            if name in _STD_ATTRS:
                continue
            if name in ALLOWED_FIELDS or _is_sensitive(name):
                line[name] = REDACTED if _is_sensitive(name) else _scrub(value)
        if record.exc_info and record.exc_info[0] is not None:
            line["exc_type"] = record.exc_info[0].__name__
        return json.dumps(line, ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Route all logging (including uvicorn's) through the JSON formatter with redaction."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactionFilter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    # The application's own middleware logs requests (path only, never query strings).
    logging.getLogger("uvicorn.access").disabled = True
