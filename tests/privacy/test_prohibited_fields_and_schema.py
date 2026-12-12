"""Activity content never reaches logs, responses or the database file (tasks T143, T357;
FR-055, FR-111, SC-010, SC-025; research R-60).

Sentinel strings ride in prohibited keys and values, invalid subjects, a malformed body and an
oversized body. Every log record, at every level (DEBUG included), is formatted twice: by the
application's JSON formatter and by a plain formatter with the full traceback, the worst case of
a handler someone adds later. The database file is searched byte by byte after a WAL
checkpoint. An accepted subject is stored, but only encrypted, so it is not found either.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.platform.logging import JsonFormatter
from tests.api.device.test_event_batches import Uploader
from tests.api.devices.conftest import Household

pytestmark = [
    pytest.mark.privacy,
    pytest.mark.req("FR-055", "FR-111", "SC-010", "SC-025"),
]

SENTINELS = {
    "key": "zqprohibitedkey",
    "value": "zq-prohibited-value",
    "title": "zq-window-title",
    "url": "zq-url-path",
    "subject": "zq-invalid-subject",
    "accepted": "zqacceptedsubject",
    "malformed": "zq-malformed-body",
    "oversized": "zq-oversized-body",
    "crash": "zq-crash-content",
}
KIB = 1024


class Capture(logging.Handler):
    """Every record, rendered by the app's JSON formatter and by a plain one with tracebacks."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []
        self._json = JsonFormatter()
        self._plain = logging.Formatter("%(levelname)s %(name)s %(message)s %(args)s")

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self._json.format(record))
        self.lines.append(self._plain.format(record))
        self.lines.append(repr(vars(record)))


@pytest.fixture
def logs() -> Iterator[Capture]:
    capture = Capture()
    root = logging.getLogger()
    level = root.level
    root.addHandler(capture)
    root.setLevel(logging.DEBUG)
    try:
        yield capture
    finally:
        root.removeHandler(capture)
        root.setLevel(level)


@pytest.fixture
def uploader(bclient: TestClient, home: Household) -> Uploader:
    return Uploader(bclient, home)


def database_bytes(db: sqlite3.Connection, path: Path) -> bytes:
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    files = [path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-journal")]
    return b"".join(f.read_bytes() for f in files if f.exists())


def found(sentinel: str, *texts: str | bytes) -> bool:
    for text in texts:
        haystack = text if isinstance(text, bytes) else text.encode("utf-8", "replace")
        if sentinel.encode() in haystack:
            return True
    return False


def upload_everything(uploader: Uploader, clock: FakeClock) -> list[Any]:
    s = SENTINELS
    events = [
        {**uploader.event(clock), s["key"]: "x"},
        {**uploader.event(clock), "note": s["value"]},
        {**uploader.event(clock), "window_title": s["title"]},
        {**uploader.event(clock), "url": f"https://example.org/{s['url']}"},
        uploader.event(clock, subject=f"C:\\Users\\{s['subject']}.exe"),
        uploader.event(clock, type="domain_query", subject=f"{s['subject']}.example.org/path"),
        uploader.event(clock, subject=f"{s['accepted']}.exe"),
        uploader.event(clock, type="unknown", subject=s["subject"]),
        uploader.event(clock, duration_sec=s["value"]),
        uploader.event(clock, ts=s["value"]),
        uploader.event(clock, policy_id=s["value"]),
    ]
    body = {"batch_id": str(uuid.uuid4()), "events": []}
    body["events"] = [{"event_id": str(uuid.uuid4()), "event": e} for e in events]
    responses = [uploader.post(body)]
    malformed = b'{"batch_id": "' + s["malformed"].encode() + b'", "events": ['
    responses.append(uploader.post_raw(malformed))
    responses.append(uploader.post({"batch_id": s["malformed"], "events": body["events"]}))
    oversized = json.dumps(body).encode()[:-1]
    oversized += b', "pad": "' + s["oversized"].encode() * (40 * KIB) + b'"}'
    responses.append(uploader.post_raw(oversized))
    return responses


def test_no_sentinel_reaches_a_log_a_response_or_the_database_file(
    uploader: Uploader,
    fake_clock: FakeClock,
    db: sqlite3.Connection,
    migrated_db: Path,
    logs: Capture,
) -> None:
    responses = upload_everything(uploader, fake_clock)
    assert [r.status_code for r in responses] == [200, 422, 422, 413]
    outcomes = [r["outcome"] for r in responses[0].json()["results"]]
    assert outcomes == ["REJECTED"] * 6 + ["ACCEPTED"] + ["REJECTED"] * 4
    assert logs.lines, "the capture saw the requests"
    stored = database_bytes(db, migrated_db)
    texts = [r.text for r in responses] + [str(dict(r.headers)) for r in responses]
    for name, sentinel in SENTINELS.items():
        assert not found(sentinel, *logs.lines), f"{name} in a log"
        assert not found(sentinel, *texts), f"{name} in a response"
        assert not found(sentinel, stored), f"{name} in the database file"


def test_activity_events_hold_only_the_seven_fields(db: sqlite3.Connection) -> None:
    columns = [row[1] for row in db.execute("PRAGMA table_info(activity_events)")]
    assert columns == [
        "id",
        "ts",
        "device_id",
        "child_id",
        "type",
        "subject_enc",
        "subject_index",
        "duration_sec",
        "policy_id",
    ]
    sync = [row[1] for row in db.execute("PRAGMA table_info(event_sync_records)")]
    assert sync == [
        "device_id",
        "event_id",
        "outcome",
        "event_ts",
        "activity_event_id",
        "received_at",
    ]


@pytest.fixture
def crashing_client(business_app: Any) -> Iterator[TestClient]:
    with TestClient(
        business_app, base_url="https://testserver", raise_server_exceptions=False
    ) as client:
        yield client


def test_an_unexpected_error_in_validation_leaves_no_content_in_the_logs(
    business_app: Any,
    crashing_client: TestClient,
    home: Household,
    *,
    fake_clock: FakeClock,
    logs: Capture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uploader = Uploader(crashing_client, home)
    validator = business_app.state.container.business.activity.ctx.validator

    def explode(raw: dict[str, Any], *_args: Any) -> Any:
        try:
            raise KeyError(raw["subject"])
        except KeyError as inner:
            message = f"cannot validate {raw['subject']!r}"
            raise ValueError(message) from inner

    monkeypatch.setattr(validator, "check", explode)
    response = uploader.post(uploader.batch(fake_clock, subject=f"{SENTINELS['crash']}.exe"))
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL"
    assert not found(SENTINELS["crash"], response.text)
    errors = [line for line in logs.lines if "unhandled error" in line]
    assert errors, "the global handler logged the failure"
    assert not found(SENTINELS["crash"], *logs.lines)
    assert any("ValueError" in line for line in errors)  # the exception type is kept
