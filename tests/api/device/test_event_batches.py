"""``POST /device/event-batches`` against the contract (tasks T141, T151; FR-053a, FR-114;
research R-59 steps 1 - 4 and 8; Contract Pack v1.4.1).

- 200 bodies validate against ``EventBatchResult``: results in request order by ``event_id``, a
  reason only for DISCARDED and REJECTED, and the summary counts;
- more than 500 events, or a body over 512 KiB (by ``Content-Length`` or by the bytes read),
  is 413 ``BATCH_TOO_LARGE``; over the 1 MiB request limit, 413 ``PAYLOAD_TOO_LARGE``;
- not JSON, not an object, an unknown key, no ``batch_id``, empty ``events``, an entry without
  an ``event_id`` or ``event``, or a repeated ``event_id`` is 422 ``MALFORMED_BATCH`` with no
  details;
- the 31st batch from one device within 10 minutes is 429 ``RATE_LIMITED`` with
  ``Retry-After``; another device is not affected;
- 401 without or with an expired token, 403 for a revoked device; no batch-level
  ``Idempotency-Key``; 503 ``DATABASE_BUSY`` is retryable.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ogk.platform.clock import FakeClock
from ogk.platform.db.uow import DatabaseBusy
from tests._support.accounts import API
from tests.acceptance.test_q05_q07_policies import Agent, apply, enroll_agent, fingerprint
from tests.api.conftest import schema_errors
from tests.api.devices.conftest import Household, revoke
from tests.integration.activity.conftest import stamp

pytestmark = [pytest.mark.api, pytest.mark.req("FR-053a", "FR-114")]

EVENTS = f"{API}/device/event-batches"
KIB = 1024


class Uploader:
    def __init__(self, client: TestClient, household: Household) -> None:
        self.client = client
        self.agent: Agent = enroll_agent(client, household, fingerprint())
        self.document = apply(client, self.agent)

    def event(self, clock: FakeClock, **changes: Any) -> dict[str, Any]:
        body = {
            "ts": stamp(clock.now()),
            "device_id": self.agent.device_id,
            "child_id": self.document["child_id"],
            "type": "app_start",
            "subject": "minecraft.exe",
            "duration_sec": 0,
            "policy_id": self.document["source"]["policy_id"],
        }
        body.update(changes)
        return body

    def batch(self, clock: FakeClock, count: int = 1, **changes: Any) -> dict[str, Any]:
        events = [
            {"event_id": str(uuid.uuid4()), "event": self.event(clock, **changes)}
            for _ in range(count)
        ]
        return {"batch_id": str(uuid.uuid4()), "events": events}

    def post(self, body: Any, **headers: str) -> Any:
        return self.client.post(EVENTS, json=body, headers=self.agent.headers(**headers))

    def post_raw(self, content: bytes, **headers: str) -> Any:
        all_headers = {**self.agent.headers(**headers), "Content-Type": "application/json"}
        return self.client.post(EVENTS, content=content, headers=all_headers)


@pytest.fixture
def uploader(bclient: TestClient, home: Household) -> Uploader:
    return Uploader(bclient, home)


def code(response: Any) -> str:
    value: str = response.json()["error"]["code"]
    return value


def test_a_mixed_batch_answers_per_event_in_request_order(
    uploader: Uploader, fake_clock: FakeClock
) -> None:
    body = uploader.batch(fake_clock, 2)
    body["events"].append(
        {"event_id": str(uuid.uuid4()), "event": uploader.event(fake_clock, subject="x")}
    )
    body["events"].append(
        {
            "event_id": str(uuid.uuid4()),
            "event": uploader.event(fake_clock, ts="2026-01-01T00:00:00Z"),
        }
    )
    first = uploader.post({"batch_id": body["batch_id"], "events": body["events"][:1]})
    assert first.status_code == 200
    response = uploader.post(body)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert schema_errors(payload, "EventBatchResult") == []
    assert payload["batch_id"] == body["batch_id"]
    assert [r["event_id"] for r in payload["results"]] == [e["event_id"] for e in body["events"]]
    assert payload["results"] == [
        {"event_id": body["events"][0]["event_id"], "outcome": "DUPLICATE"},
        {"event_id": body["events"][1]["event_id"], "outcome": "ACCEPTED"},
        {
            "event_id": body["events"][2]["event_id"],
            "outcome": "REJECTED",
            "reason": "INVALID_SUBJECT",
        },
        {
            "event_id": body["events"][3]["event_id"],
            "outcome": "DISCARDED",
            "reason": "RETENTION_EXPIRED",
        },
    ]
    assert payload["summary"] == {"accepted": 1, "duplicate": 1, "discarded": 1, "rejected": 1}


def test_500_events_are_accepted_and_501_are_too_many(
    uploader: Uploader, fake_clock: FakeClock
) -> None:
    assert uploader.post(uploader.batch(fake_clock, 500)).status_code == 200
    refused = uploader.post(uploader.batch(fake_clock, 501))
    assert refused.status_code == 413
    assert code(refused) == "BATCH_TOO_LARGE"


def test_a_body_over_512_kib_is_too_large(uploader: Uploader, fake_clock: FakeClock) -> None:
    body = uploader.batch(fake_clock, 1)
    padded = json.dumps(body).encode()[:-1] + b" " * (512 * KIB) + b"}"
    refused = uploader.post_raw(padded)
    assert refused.status_code == 413
    assert code(refused) == "BATCH_TOO_LARGE"
    exactly = json.dumps(body).encode()
    exactly = exactly[:-1] + b" " * (512 * KIB - len(exactly)) + b"}"
    assert len(exactly) == 512 * KIB
    assert uploader.post_raw(exactly).status_code == 200


def test_a_declared_length_over_512_kib_is_refused_before_reading(
    uploader: Uploader, fake_clock: FakeClock
) -> None:
    body = json.dumps(uploader.batch(fake_clock, 1)).encode()
    padded = body[:-1] + b" " * (600 * KIB) + b"}"
    refused = uploader.post_raw(padded, **{"Content-Length": str(len(padded))})
    assert refused.status_code == 413
    assert code(refused) == "BATCH_TOO_LARGE"


def test_a_body_over_the_1_mib_request_limit_is_payload_too_large(uploader: Uploader) -> None:
    refused = uploader.post_raw(b"{" + b" " * (1024 * KIB + 1) + b"}")
    assert refused.status_code == 413
    assert code(refused) == "PAYLOAD_TOO_LARGE"


SENTINEL = "zq-sentinel-envelope"


@pytest.mark.parametrize(
    "content",
    [
        b"not json " + SENTINEL.encode(),
        b'{"batch_id": "' + SENTINEL.encode() + b'", "events": [',
        b"[]",
        b'"' + SENTINEL.encode() + b'"',
        b"\xff\xfe" + SENTINEL.encode(),
    ],
)
def test_an_unparseable_body_is_malformed_and_never_echoed(
    uploader: Uploader, content: bytes
) -> None:
    refused = uploader.post_raw(content)
    assert refused.status_code == 422
    assert code(refused) == "MALFORMED_BATCH"
    assert "details" not in refused.json()["error"]
    assert SENTINEL not in refused.text


def _malformed(uploader: Uploader, clock: FakeClock) -> list[Any]:
    good = uploader.batch(clock, 2)
    entry = good["events"][0]
    return [
        {"events": good["events"]},
        {"batch_id": SENTINEL, "events": good["events"]},
        {"batch_id": good["batch_id"]},
        {"batch_id": good["batch_id"], "events": []},
        {"batch_id": good["batch_id"], "events": "x"},
        {**good, SENTINEL: 1},
        {"batch_id": good["batch_id"], "events": [{"event": entry["event"]}]},
        {"batch_id": good["batch_id"], "events": [{"event_id": entry["event_id"]}]},
        {"batch_id": good["batch_id"], "events": [{"event_id": SENTINEL, "event": entry["event"]}]},
        {"batch_id": good["batch_id"], "events": [{**entry, "extra": SENTINEL}]},
        {"batch_id": good["batch_id"], "events": [{**entry, "event": SENTINEL}]},
        {"batch_id": good["batch_id"], "events": [entry, entry]},
        {
            "batch_id": good["batch_id"],
            "events": [entry, {**good["events"][1], "event_id": entry["event_id"].upper()}],
        },
        {"batch_id": good["batch_id"], "events": [SENTINEL]},
    ]


@pytest.mark.parametrize("case", range(14))
def test_a_malformed_envelope_is_refused_whole_and_stores_nothing(
    uploader: Uploader, fake_clock: FakeClock, db: Any, case: int
) -> None:
    body = _malformed(uploader, fake_clock)[case]
    refused = uploader.post(body)
    assert refused.status_code == 422, refused.text
    assert code(refused) == "MALFORMED_BATCH"
    assert "details" not in refused.json()["error"]
    assert SENTINEL not in refused.text
    assert db.execute("SELECT count(*) FROM event_sync_records").fetchone()[0] == 0


def test_the_31st_batch_in_10_minutes_is_rate_limited_per_device(
    bclient: TestClient, home: Household, fake_clock: FakeClock
) -> None:
    first, second = Uploader(bclient, home), Uploader(bclient, home)
    for _ in range(30):
        assert first.post(first.batch(fake_clock)).status_code == 200
        fake_clock.advance(seconds=5)
    limited = first.post(first.batch(fake_clock))
    assert limited.status_code == 429
    assert code(limited) == "RATE_LIMITED"
    assert 1 <= int(limited.headers["Retry-After"]) <= 600
    assert schema_errors(limited.json(), "ErrorResponse") == []
    assert second.post(second.batch(fake_clock)).status_code == 200
    fake_clock.advance(seconds=int(limited.headers["Retry-After"]))
    assert first.post(first.batch(fake_clock)).status_code == 200


def test_authentication_is_required(
    bclient: TestClient, uploader: Uploader, fake_clock: FakeClock
) -> None:
    body = uploader.batch(fake_clock)
    assert bclient.post(EVENTS, json=body).status_code == 401
    bogus = bclient.post(EVENTS, json=body, headers={"Authorization": "Bearer nope"})
    assert bogus.status_code == 401
    fake_clock.advance(minutes=16)  # past the access token's lifetime
    assert uploader.post(body).status_code == 401


def test_a_revoked_device_is_refused(
    bclient: TestClient, home: Household, uploader: Uploader, fake_clock: FakeClock
) -> None:
    assert revoke(bclient, home, uploader.agent.device_id).status_code == 200
    refused = uploader.post(uploader.batch(fake_clock))
    assert refused.status_code == 403
    assert code(refused) == "DEVICE_REVOKED"


def test_an_idempotency_key_is_neither_needed_nor_used(
    uploader: Uploader, fake_clock: FakeClock
) -> None:
    key = str(uuid.uuid4())
    first = uploader.post(uploader.batch(fake_clock), **{"Idempotency-Key": key})
    second = uploader.post(uploader.batch(fake_clock), **{"Idempotency-Key": key})
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["summary"]["accepted"] == 1  # a different batch, not a replay


def test_a_busy_database_is_503_and_retryable(
    business_app: Any, uploader: Uploader, fake_clock: FakeClock, monkeypatch: Any
) -> None:
    service = business_app.state.container.business.activity.ingest

    def busy(*_args: Any, **_kwargs: Any) -> Any:
        raise DatabaseBusy()

    monkeypatch.setattr(service, "execute", busy)
    response = uploader.post(uploader.batch(fake_clock))
    assert response.status_code == 503
    assert code(response) == "DATABASE_BUSY"
