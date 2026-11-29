"""JSON logging and redaction (T020; research R-15; FR-055, NFR-005)."""

from __future__ import annotations

import io
import json
import logging

import pytest

from ogk.platform.logging import REDACTED, JsonFormatter, RedactionFilter

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-005", "FR-055")]

SENSITIVE = {
    "password": "hunter2-secret",
    "access_token": "tok-abc",
    "refresh_token": "ref-xyz",
    "cookie": "ogk_session=zzz",
    "authorization": "Bearer qqq",
    "csrf": "csrf-123",
    "subject": "secret-site.example",
    "signing_key": "-----BEGIN",
    "device_fingerprint": "fp-777",
}


def _logger() -> tuple[logging.Logger, io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactionFilter())
    logger = logging.getLogger(f"ogk.test.{id(stream)}")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    return logger, stream


def test_output_is_json_with_standard_fields() -> None:
    logger, stream = _logger()
    logger.info(
        "request done",
        extra={"request_id": "r-1", "operation": "GET /x", "status": 200, "duration_ms": 3.2},
    )
    line = json.loads(stream.getvalue())
    assert line["msg"] == "request done"
    assert line["level"] == "INFO"
    assert line["request_id"] == "r-1"
    assert line["status"] == 200
    assert "ts" in line


@pytest.mark.parametrize(("key", "value"), list(SENSITIVE.items()))
def test_sensitive_extras_are_redacted(key: str, value: str) -> None:
    logger, stream = _logger()
    logger.info("event", extra={key: value})
    out = stream.getvalue()
    assert value not in out
    assert json.loads(out)[key] == REDACTED


def test_nested_sensitive_values_are_redacted() -> None:
    logger, stream = _logger()
    logger.info("event", extra={"details": {"token": "nested-tok", "count": 2}})
    out = stream.getvalue()
    assert "nested-tok" not in out
    assert json.loads(out)["details"]["count"] == 2


def test_unknown_extras_are_not_emitted_unless_whitelisted() -> None:
    # Arbitrary objects (such as request bodies) never reach the log line.
    logger, stream = _logger()
    logger.info("event", extra={"body": {"events": ["window title"]}, "query_string": "q=x"})
    out = stream.getvalue()
    assert "window title" not in out
    assert "q=x" not in out


def test_exception_text_is_not_logged_as_free_text_with_secrets() -> None:
    logger, stream = _logger()
    try:
        raise ValueError("token=abc123")
    except ValueError:
        logger.exception("failure")
    line = json.loads(stream.getvalue())
    assert line["exc_type"] == "ValueError"
    assert "abc123" not in stream.getvalue()


def _format(name: str, msg: str, *args: object) -> str:
    record = logging.LogRecord(name, logging.INFO, "", 0, msg, args, None)
    return str(json.loads(JsonFormatter().format(record))["msg"])


def test_server_messages_are_formatted_without_query_strings() -> None:
    url = _format("uvicorn.error", "Uvicorn running on %s://%s:%d", "https", "127.0.0.1", 8443)
    assert url == "Uvicorn running on https://127.0.0.1:8443"
    ws = _format("uvicorn.error", '%s - "WebSocket %s" [accepted]', "1.2.3.4", "/ws?token=abc123")
    assert "abc123" not in ws
    assert "/ws" in ws


def test_other_loggers_never_interpolate_arguments() -> None:
    assert _format("thirdparty", "value is %s", "window title") == "value is %s"


def test_alembic_migration_messages_are_formatted_but_other_arguments_are_not() -> None:
    def rendered(logger: str, message: str, *args: object) -> str:
        record = logging.LogRecord(logger, logging.INFO, "", 0, message, args, None)
        return str(json.loads(JsonFormatter().format(record))["msg"])

    assert rendered("alembic.runtime.migration", "Running %s", "upgrade  -> 0001") == (
        "Running upgrade  -> 0001"
    )
    for logger in ("alembic.other", "alembic.runtime.migration.child", "sqlalchemy.engine"):
        assert rendered(logger, "value %s", "request-data") == "value %s", logger
