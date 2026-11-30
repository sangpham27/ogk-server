"""Generate Contract Pack v1 example payloads (research R-35).

Values are illustrative and test-only.

Usage:  uv run python scripts/contract_pack/make_examples.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from scripts.contract_pack.make_vectors import build_vectors, sample_document

OUT = Path(__file__).resolve().parents[2] / "docs" / "contract-pack" / "v1" / "examples"

DEVICE = sample_document()["device_id"]
CHILD = sample_document()["child_id"]
POLICY = sample_document()["source"]["policy_id"]
CMD = "3c9e6a10-7b2d-4f5e-9a1c-2d3e4f5a6b7c"
INSTR = "5d6e7f80-9a1b-4c2d-8e3f-4a5b6c7d8e9f"
DELREQ = "7e8f9a0b-1c2d-4e3f-9a4b-5c6d7e8f9a0b"
T0 = "2026-11-29T08:15:00.000Z"


def ws(msg_type: str, msg_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": msg_type, "id": msg_id, "ts": T0, "payload": payload}


def examples() -> dict[str, tuple[str, dict[str, str], Any]]:
    vec = next(v for v in build_vectors()["vectors"] if v["name"] == "policy-basic")
    tokens = {
        "access_token": "EXAMPLE-ONLY-access-token-not-a-real-secret",
        "access_expires_at": "2026-11-29T08:30:00.000Z",
        "refresh_token": "EXAMPLE-ONLY-refresh-token-not-a-real-secret",
        "refresh_expires_at": "2027-02-27T08:15:00.000Z",
        "server_time": T0,
    }
    return {
        "enrollment-request": (
            "POST /api/v1/device/enrollments (unauthenticated; IP rate limited)",
            {"openapi": "EnrollmentRequest"},
            {
                "pairing_code": "7KQ4-M2XD",
                "device_fingerprint": "sha256:9f2c1e5b7a3d4c6e8f0a1b2c3d4e5f60",
                "device_name": "Study laptop",
                "agent_version": "1.0.0",
                "os_version": "Windows 11 23H2",
            },
        ),
        "enrollment-response": (
            "201 Created",
            {"openapi": "EnrollmentResult"},
            {
                **tokens,
                "device_id": DEVICE,
                "child_id": CHILD,
                "policy_signing_public_key": build_vectors()["public_key_b64"],
                "signing_key_id": "test-k1",
                "heartbeat_interval_sec": 60,
            },
        ),
        "refresh-request": (
            "POST /api/v1/device/tokens/refresh with header Idempotency-Key",
            {"openapi": "RefreshRequest"},
            {
                "device_id": DEVICE,
                "refresh_token": "EXAMPLE-ONLY-refresh-token-not-a-real-secret",
                "device_fingerprint": "sha256:9f2c1e5b7a3d4c6e8f0a1b2c3d4e5f60",
            },
        ),
        "refresh-response": (
            "200 OK: rotated pair; the old refresh token is now used",
            {"openapi": "TokenPair"},
            {
                **tokens,
                "access_token": "EXAMPLE-ONLY-access-token-2",
                "refresh_token": "EXAMPLE-ONLY-refresh-token-2",
            },
        ),
        "refresh-grace-retry-response": (
            "200 OK: the same old token and the same Idempotency-Key within 60 s while the "
            "successor is unused. A fresh pair is issued (not byte-identical); the unused "
            "successor is revoked (agent-sync §4).",
            {"openapi": "TokenPair"},
            {
                **tokens,
                "access_token": "EXAMPLE-ONLY-access-token-3",
                "refresh_token": "EXAMPLE-ONLY-refresh-token-3",
            },
        ),
        "heartbeat-rest-request": (
            "POST /api/v1/device/heartbeats (REST fallback)",
            {"openapi": "Heartbeat"},
            {
                "applied_effective_revision": 42,
                "state": "ACTIVE",
                "agent_version": "1.0.0",
                "usage": {"local_date": "2026-11-29", "used_sec": 3720},
                "usage_backfill": [{"local_date": "2026-11-28", "used_sec": 5400}],
            },
        ),
        "heartbeat-rest-response": (
            "200 OK",
            {"openapi": "HeartbeatResult"},
            {
                "server_time": T0,
                "sync_required": True,
                "latest_effective_revision": 43,
                "commands": [
                    {
                        "command_id": CMD,
                        "seq": 17,
                        "type": "GRANT_EXTRA_TIME",
                        "grant_minutes": 15,
                        "created_at": "2026-11-29T08:10:00.000Z",
                        "expires_at": "2026-11-29T17:00:00.000Z",
                    }
                ],
                "deletion_instructions": [],
                "next_heartbeat_sec": 60,
            },
        ),
        "ws-heartbeat": (
            "agent -> server",
            {"ws": "heartbeat"},
            ws(
                "heartbeat",
                "8d5e2c1e-2b0e-4b8e-9a51-0f8f5b1d2a77",
                {
                    "applied_effective_revision": 42,
                    "state": "ACTIVE",
                    "agent_version": "1.0.0",
                    "usage": {"local_date": "2026-11-29", "used_sec": 3720},
                },
            ),
        ),
        "ws-heartbeat-ack": (
            "server -> agent",
            {"ws": "heartbeat.ack"},
            ws(
                "heartbeat.ack",
                "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d",
                {
                    "in_reply_to": "8d5e2c1e-2b0e-4b8e-9a51-0f8f5b1d2a77",
                    "server_time": T0,
                    "sync_required": True,
                    "latest_effective_revision": 43,
                    "online_threshold_sec": 180,
                },
            ),
        ),
        "ws-policy-updated": (
            "server -> agent, after a publish commits",
            {"ws": "policy.updated"},
            ws(
                "policy.updated", "2b3c4d5e-6f7a-4b8c-9d0e-1f2a3b4c5d6e", {"effective_revision": 43}
            ),
        ),
        "signed-policy-envelope": (
            "GET /api/v1/device/policy -> 200 (document = vector policy-basic)",
            {"openapi": "SignedPolicy"},
            {
                "document": vec["canonical_b64"],
                "signature": vec["signature_b64"],
                "signing_key_id": "test-k1",
                "effective_revision": 43,
            },
        ),
        "ws-command-deliver": (
            "server -> agent",
            {"ws": "command.deliver"},
            ws(
                "command.deliver",
                "3c4d5e6f-7a8b-4c9d-8e0f-1a2b3c4d5e6f",
                {
                    "command_id": CMD,
                    "seq": 17,
                    "type": "LOCK",
                    "grant_minutes": None,
                    "created_at": "2026-11-29T08:14:59.900Z",
                    "expires_at": "2026-11-29T08:24:59.900Z",
                    "server_time": T0,
                },
            ),
        ),
        "ws-command-ack": (
            "agent -> server, after durably queueing the command",
            {"ws": "command.ack"},
            ws(
                "command.ack",
                "4d5e6f7a-8b9c-4d0e-9f1a-2b3c4d5e6f7a",
                {"command_id": CMD, "seq": 17},
            ),
        ),
        "ws-command-result": (
            "agent -> server",
            {"ws": "command.result"},
            ws(
                "command.result",
                "5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b",
                {
                    "command_id": CMD,
                    "outcome": "EXECUTED",
                    "executed_at": "2026-11-29T08:15:02.120Z",
                    "failure_code": None,
                },
            ),
        ),
        "rest-command-result": (
            "POST /api/v1/device/commands/{command_id}/results (REST fallback)",
            {"openapi": "CommandResult"},
            {
                "outcome": "FAILED",
                "executed_at": "2026-11-29T08:25:01.000Z",
                "failure_code": "EXPIRED_ON_DEVICE",
            },
        ),
        "event-batch-request": (
            "POST /api/v1/device/event-batches: the second event is invalid on purpose",
            {"openapi": "EventBatch"},
            {
                "batch_id": "6f7a8b9c-0d1e-4f2a-9b3c-4d5e6f7a8b9c",
                "events": [
                    {
                        "event_id": "7a8b9c0d-1e2f-4a3b-8c4d-5e6f7a8b9c0d",
                        "event": {
                            "ts": "2026-11-29T07:00:00.000Z",
                            "device_id": DEVICE,
                            "child_id": CHILD,
                            "type": "app_stop",
                            "subject": "notepad.exe",
                            "duration_sec": 900,
                            "policy_id": POLICY,
                        },
                    },
                    {
                        "event_id": "8b9c0d1e-2f3a-4b4c-9d5e-6f7a8b9c0d1e",
                        "event": {
                            "ts": "2026-11-29T07:01:00.000Z",
                            "device_id": DEVICE,
                            "child_id": CHILD,
                            "type": "domain_query",
                            "subject": "https://videos.example/watch?v=1",
                            "duration_sec": 0,
                            "policy_id": POLICY,
                        },
                    },
                ],
            },
        ),
        "event-batch-response": (
            "200 OK after commit: per-event outcomes; rejected content is never echoed",
            {"openapi": "EventBatchResult"},
            {
                "batch_id": "6f7a8b9c-0d1e-4f2a-9b3c-4d5e6f7a8b9c",
                "summary": {"accepted": 1, "duplicate": 0, "discarded": 0, "rejected": 1},
                "results": [
                    {
                        "event_id": "7a8b9c0d-1e2f-4a3b-8c4d-5e6f7a8b9c0d",
                        "outcome": "ACCEPTED",
                        "reason": None,
                    },
                    {
                        "event_id": "8b9c0d1e-2f3a-4b4c-9d5e-6f7a8b9c0d1e",
                        "outcome": "REJECTED",
                        "reason": "INVALID_SUBJECT",
                    },
                ],
            },
        ),
        "ws-deletion-instruction": (
            "server -> agent",
            {"ws": "deletion.instruction"},
            ws(
                "deletion.instruction",
                "9c0d1e2f-3a4b-4c5d-8e6f-7a8b9c0d1e2f",
                {
                    "instruction_id": INSTR,
                    "deletion_request_id": DELREQ,
                    "child_id": CHILD,
                    "scope": "ACTIVITY",
                    "range_start": None,
                    "range_end": "2026-11-29T08:00:00.000Z",
                },
            ),
        ),
        "ws-deletion-confirm": (
            "agent -> server, only after local deletion",
            {"ws": "deletion.confirm"},
            ws(
                "deletion.confirm",
                "0d1e2f3a-4b5c-4d6e-9f7a-8b9c0d1e2f3a",
                {"instruction_id": INSTR, "deleted_at": "2026-11-29T08:16:00.000Z"},
            ),
        ),
        "child-view-token-response": (
            "POST /api/v1/device/child-view-tokens -> 201 (given to the Tray UI over local IPC)",
            {"openapi": "ChildViewToken"},
            {"token": "EXAMPLE-ONLY-child-view-token", "expires_at": "2026-11-29T08:30:00.000Z"},
        ),
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (description, validate, payload) in examples().items():
        doc = {"description": description, "validate": validate, "payload": payload}
        (OUT / f"{name}.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(f"wrote {len(examples())} examples to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
