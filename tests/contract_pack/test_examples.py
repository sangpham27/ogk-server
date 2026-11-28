"""Contract Pack v1 validation (tasks T013; research R-35).

Every example payload validates against the frozen OpenAPI component schemas or the WebSocket
message schemas, every golden vector behaves as its ``expect`` field states, and the frozen
contract copies match the authoritative contracts.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
from scripts.contract_pack.make_vectors import CanonicalJsonError, build_vectors, canonical_json

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "docs" / "contract-pack" / "v1"
CONTRACTS = ROOT / "specs" / "001-backend-management-system" / "contracts"
FROZEN = ("openapi.yaml", "websocket-protocol.md", "agent-sync-protocol.md")

pytestmark = pytest.mark.req("NFR-015")


def _openapi() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(
        (PACK / "contracts" / "openapi.yaml").read_text(encoding="utf-8")
    )
    return data


def _ws_schema() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (PACK / "schemas" / "ws-messages.schema.json").read_text(encoding="utf-8")
    )
    return data


def _validator(schema_ref: str) -> Draft202012Validator:
    registry: Registry = Registry().with_resources(
        [
            ("urn:ogk:openapi", DRAFT202012.create_resource(_openapi())),
            ("urn:ogk:ws", Resource.from_contents(_ws_schema(), default_specification=DRAFT202012)),
        ]
    )
    return Draft202012Validator(
        {"$ref": schema_ref}, registry=registry, format_checker=FormatChecker()
    )


def _examples() -> list[Path]:
    return sorted((PACK / "examples").glob("*.json"))


@pytest.mark.parametrize("name", FROZEN)
def test_frozen_contracts_match_authoritative_copies(name: str) -> None:
    frozen = (PACK / "contracts" / name).read_text(encoding="utf-8")
    current = (CONTRACTS / name).read_text(encoding="utf-8")
    assert frozen == current, f"{name} changed: publish a new Contract Pack version deliberately"


def test_pack_has_examples_for_every_required_exchange() -> None:
    required = {
        "enrollment-request",
        "enrollment-response",
        "refresh-request",
        "refresh-response",
        "refresh-grace-retry-response",
        "heartbeat-rest-request",
        "heartbeat-rest-response",
        "ws-heartbeat",
        "ws-heartbeat-ack",
        "ws-policy-updated",
        "signed-policy-envelope",
        "ws-command-deliver",
        "ws-command-ack",
        "ws-command-result",
        "rest-command-result",
        "event-batch-request",
        "event-batch-response",
        "ws-deletion-instruction",
        "ws-deletion-confirm",
        "child-view-token-response",
    }
    assert required <= {p.stem for p in _examples()}


@pytest.mark.parametrize("path", _examples(), ids=lambda p: p.stem)
def test_example_validates_against_its_schema(path: Path) -> None:
    example = json.loads(path.read_text(encoding="utf-8"))
    target = example["validate"]
    if "openapi" in target:
        ref = "urn:ogk:openapi#/components/schemas/" + target["openapi"]
    else:
        ref = "urn:ogk:ws#/$defs/" + target["ws"]
    errors = sorted(_validator(ref).iter_errors(example["payload"]), key=str)
    assert not errors, [e.message for e in errors]


def test_exemption_baseline_validates_and_is_neutral() -> None:
    baseline = json.loads((PACK / "exemption-baseline.json").read_text(encoding="utf-8"))
    validator = _validator("urn:ogk:openapi#/components/schemas/ExemptedResourceCreate")
    assert baseline["resources"], "baseline must not be empty"
    for item in baseline["resources"]:
        assert not list(validator.iter_errors(item))
        assert item["purpose"] in {"EDUCATION", "EMERGENCY"}
    assert {i["purpose"] for i in baseline["resources"]} == {"EDUCATION", "EMERGENCY"}


def _vectors() -> dict[str, Any]:
    return json.loads((PACK / "vectors" / "policy-vectors.json").read_text(encoding="utf-8"))


def test_committed_vectors_are_reproducible() -> None:
    assert _vectors() == json.loads(json.dumps(build_vectors(), ensure_ascii=False))


@pytest.mark.parametrize(
    "vector", _vectors()["vectors"] if (PACK / "vectors").exists() else [], ids=lambda v: v["name"]
)
def test_vector_behaves_as_expected(vector: dict[str, Any]) -> None:
    pack = _vectors()
    public_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(pack["public_key_b64"]))
    data = base64.b64decode(vector["canonical_b64"])
    signature = base64.b64decode(vector["signature_b64"])
    if vector["expect"] == "reject-signature":
        with pytest.raises(InvalidSignature):
            public_key.verify(signature, data)
        return
    public_key.verify(signature, data)
    assert canonical_json(json.loads(data.decode("utf-8"))) == data, "bytes must be canonical"
    if vector["expect"] == "reject-device":
        assert vector["document"]["device_id"] != pack["agent_device_id"]
    else:
        assert vector["document"]["device_id"] == pack["agent_device_id"]


def test_canonical_json_rejects_floats_and_non_nfc() -> None:

    with pytest.raises(CanonicalJsonError):
        canonical_json({"a": 1.5})
    with pytest.raises(CanonicalJsonError):
        canonical_json({"a": "é"})  # decomposed é is not NFC
    assert canonical_json({"b": 1, "a": [True, None]}) == b'{"a":[true,null],"b":1}'


def test_tls_pins_are_published_for_current_and_backup_keys() -> None:
    pins = json.loads((PACK / "tls" / "pins.json").read_text(encoding="utf-8"))
    assert pins["test_only"] is True
    assert {p["role"] for p in pins["pins"]} == {"current", "backup"}
    assert all(len(base64.b64decode(p["spki_sha256_b64"])) == 32 for p in pins["pins"])
