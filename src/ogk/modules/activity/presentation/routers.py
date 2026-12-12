"""``POST /device/event-batches`` (tasks T151, T357; US5.1 - US5.10; FR-053a, FR-111, FR-114;
research R-59 steps 1 - 4 and 8, R-60; Contract Pack v1.4.1, agent-sync-protocol §7).

In this order, the first failing check deciding:

1. a device access token (401; a revoked device 403 ``DEVICE_REVOKED``);
2. at most 30 batches per device per 10 minutes (429 ``RATE_LIMITED`` with ``Retry-After``);
3. at most 512 KiB, by ``Content-Length`` and by the bytes read (413 ``BATCH_TOO_LARGE``; above
   the 1 MiB request limit the body-limit middleware answers 413 ``PAYLOAD_TOO_LARGE`` first);
4. the envelope: JSON, an object with ``batch_id`` and ``events`` only, at most 500 events (413),
   each ``{event_id, event}`` with a UUID and an object, no ``event_id`` twice (422
   ``MALFORMED_BATCH``).

The body is parsed here rather than by a request model, so no library message that could quote
the input reaches a response or a log; errors carry a code and a fixed message only. The events
themselves are validated one by one by ``IngestEventBatch``; the response lists every
``event_id`` in request order with its outcome, and a reason only for DISCARDED and REJECTED.

An unexpected error while handling a batch is re-raised as ``UnexpectedIngestFailure``, which
keeps only the original exception's type and drops its message and chain (``from None``), so
the global handler's log line and traceback carry no event content (R-60, FR-111).
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool

from ogk.modules.activity.application.ingest import BatchResult, Uploader
from ogk.modules.activity.application.services import ActivityServices
from ogk.platform.db.uow import DatabaseBusy
from ogk.platform.web.auth_guards import DevicePrincipal, require_device
from ogk.platform.web.errors import ApiError
from ogk.platform.web.responses import ResponseBody
from ogk.shared.domain.errors import DomainError

DeviceBearer = Annotated[DevicePrincipal, Depends(require_device)]

MAX_EVENTS = 500
MAX_BYTES = 512 * 1024
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_BATCH_KEYS = frozenset({"batch_id", "events"})
_ENTRY_KEYS = frozenset({"event_id", "event"})

Outcome = Literal["ACCEPTED", "DUPLICATE", "DISCARDED", "REJECTED"]


class EventOutcome(ResponseBody):
    event_id: uuid.UUID
    outcome: Outcome
    reason: str | None = None


class BatchSummary(ResponseBody):
    accepted: int
    duplicate: int
    discarded: int
    rejected: int


class EventBatchResult(ResponseBody):
    batch_id: uuid.UUID
    summary: BatchSummary
    results: list[EventOutcome]


class UnexpectedIngestFailure(Exception):
    """An unexpected error during ingestion, reduced to the original exception's type."""


def too_large() -> ApiError:
    return ApiError(413, "BATCH_TOO_LARGE", "The batch exceeds 500 events or 512 KiB. Split it.")


def malformed() -> ApiError:
    return ApiError(422, "MALFORMED_BATCH", "The batch could not be read.")


def _uuid(value: Any) -> uuid.UUID | None:
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        return None
    return uuid.UUID(value)


def parse_batch(body: bytes) -> tuple[uuid.UUID, list[tuple[uuid.UUID, dict[str, Any]]]]:
    """The batch id and its ``(event_id, event)`` entries, or 413 / 422 without detail."""
    try:
        document = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise malformed() from None
    if not isinstance(document, dict) or set(document) != _BATCH_KEYS:
        raise malformed()
    events = document["events"]
    if isinstance(events, list) and len(events) > MAX_EVENTS:
        raise too_large()
    batch_id = _uuid(document["batch_id"])
    if batch_id is None or not isinstance(events, list) or not events:
        raise malformed()
    entries: list[tuple[uuid.UUID, dict[str, Any]]] = []
    seen: set[uuid.UUID] = set()
    for entry in events:
        if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
            raise malformed()
        event_id = _uuid(entry["event_id"])
        if event_id is None or event_id in seen or not isinstance(entry["event"], dict):
            raise malformed()
        seen.add(event_id)
        entries.append((event_id, entry["event"]))
    return batch_id, entries


def _declared_too_large(request: Request) -> bool:
    declared = request.headers.get("content-length", "")
    return declared.isdigit() and int(declared) > MAX_BYTES


def to_response(result: BatchResult) -> EventBatchResult:
    return EventBatchResult(
        batch_id=result.batch_id,
        summary=BatchSummary(
            accepted=result.accepted,
            duplicate=result.duplicate,
            discarded=result.discarded,
            rejected=result.rejected,
        ),
        results=[
            EventOutcome(
                event_id=r.event_id,
                outcome=r.outcome.value,
                reason=None if r.reason is None else r.reason.value,
            )
            for r in result.results
        ],
    )


def build_event_router(services: ActivityServices) -> APIRouter:
    router = APIRouter(tags=["device"])

    @router.post("/device/event-batches", response_model_exclude_none=True)
    async def device_upload_events(request: Request, principal: DeviceBearer) -> EventBatchResult:
        services.admit(principal.device_id)
        if _declared_too_large(request):
            raise too_large()
        body = await request.body()
        if len(body) > MAX_BYTES:
            raise too_large()
        batch_id, entries = parse_batch(body)
        uploader = Uploader(
            device_id=principal.device_id,
            child_id=principal.child_id,
            parent_id=principal.parent_id,
        )
        try:
            result = await run_in_threadpool(services.ingest.execute, uploader, batch_id, entries)
        except (DomainError, DatabaseBusy):
            raise
        except Exception as exc:  # noqa: BLE001 - re-raised without content, never swallowed
            raise UnexpectedIngestFailure(type(exc).__name__) from None
        return to_response(result)

    return router
