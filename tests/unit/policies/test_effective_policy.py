"""The effective policy of a device (tasks T103; US3.3, US3.8, US3.9, US3.20; FR-025, FR-039,
FR-042, FR-096, FR-097; R-17, R-18, R-42).

- The effective revision of a device rises by exactly one on every change of an input (child
  publish, override set, republished or removed, dataset, exemptions, time zone), so it rises
  strictly even when the governing version falls (override v7 back to child v3).
- The device override governs while it is active; otherwise the child policy (FR-042).
- The compiled document has the contract's shape (agent-sync-protocol §5): ``device_id``,
  ``warning_thresholds_min`` [10, 5, 1], ``grace_period_sec`` 60, ``exemptions[]``, the
  precedence order, and no offline mode.
- The backend serializer and signer reproduce every Contract Pack golden vector byte for byte.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from hypothesis import given, settings
from hypothesis import strategies as st
from scripts.contract_pack.make_vectors import TEST_SEED

from ogk.modules.policies.domain.canonical import canonical_json
from ogk.modules.policies.domain.content import PolicyContent
from ogk.modules.policies.domain.effective import (
    PRECEDENCE,
    DevicePolicyRevision,
    EffectivePolicyCompiler,
    EffectivePolicyInputs,
    PolicySource,
    governing_source,
)
from ogk.modules.policies.domain.exemptions import ExemptedResource, ExemptionSet
from ogk.modules.policies.domain.validator import PolicyValidator
from ogk.platform.security.signing import PolicySigner, verify_signature

pytestmark = [
    pytest.mark.unit,
    pytest.mark.req("FR-025", "FR-039", "FR-040", "FR-042", "FR-096", "FR-097"),
]

PACK = json.loads(
    (
        Path(__file__).resolve().parents[3] / "docs/contract-pack/v1/vectors/policy-vectors.json"
    ).read_text(encoding="utf-8")
)
VECTORS = {v["name"]: v for v in PACK["vectors"]}
CHILD = PolicySource(uuid.UUID("11111111-1111-4111-8111-111111111111"), "CHILD", 3)


# ----------------------------------------------------------------------------- revision
def test_the_override_governs_while_it_is_active() -> None:
    override = PolicySource(uuid.UUID("22222222-2222-4222-8222-222222222222"), "DEVICE", 7)
    assert governing_source(CHILD, override) == override
    assert governing_source(CHILD, None) == CHILD


def test_a_device_starts_at_revision_1_with_its_child_policy() -> None:
    assert DevicePolicyRevision.initial(CHILD) == DevicePolicyRevision(1, CHILD)


def test_switching_back_to_a_lower_version_still_raises_the_revision() -> None:
    override = PolicySource(uuid.UUID("22222222-2222-4222-8222-222222222222"), "DEVICE", 7)
    state = DevicePolicyRevision(42, override)
    back = state.bump(CHILD)  # the override is removed: child v3 governs again
    assert (back.effective_revision, back.source) == (43, CHILD)


EVENTS = st.sampled_from(
    [
        "publish_child",
        "set_override",
        "publish_override",
        "remove_override",
        "dataset",
        "exemptions",
        "time_zone",
    ]
)


@settings(max_examples=200)
@given(st.lists(EVENTS, min_size=1, max_size=40))
def test_the_revision_rises_strictly_across_every_sequence(events: list[str]) -> None:
    child = CHILD
    override: PolicySource | None = None
    state = DevicePolicyRevision.initial(child)
    seen = [state.effective_revision]
    for event in events:
        if event == "publish_child":
            child = PolicySource(child.policy_id, "CHILD", child.version + 1)
        elif event == "set_override" and override is None:
            override = PolicySource(uuid.uuid4(), "DEVICE", 1)
        elif event == "publish_override" and override is not None:
            override = PolicySource(override.policy_id, "DEVICE", override.version + 1)
        elif event == "remove_override":
            override = None
        state = state.bump(governing_source(child, override))
        seen.append(state.effective_revision)
        assert state.source == (override or child)
    assert seen == list(range(1, len(events) + 2))


def test_a_revision_is_a_positive_integer() -> None:
    with pytest.raises(ValueError, match="revision"):
        DevicePolicyRevision(0, CHILD)


# ----------------------------------------------------------------------------- document
def basic_inputs(**overrides: Any) -> EffectivePolicyInputs:
    """The inputs the Contract Pack's ``policy-basic`` document was written from."""
    document = VECTORS["policy-basic"]["document"]
    raw = {
        "weekday_quota_min": 120,
        "weekend_quota_min": 180,
        "schedule_slots": document["screen_time"]["schedule_slots"],
        "safesearch_enabled": True,
        "categories": {code: c["action"] for code, c in document["categories"].items()},
        "applications": document["applications"],
        "domains": document["domains"],
    }
    content = PolicyValidator().validate(raw, ExemptionSet(revision=0, items=())).content
    values: dict[str, Any] = {
        "device_id": uuid.UUID(document["device_id"]),
        "child_id": uuid.UUID(document["child_id"]),
        "effective_revision": 43,
        "source": PolicySource(uuid.UUID(document["source"]["policy_id"]), "DEVICE", 7),
        "classification_revision": 12,
        "exemptions": ExemptionSet(
            revision=3,
            items=tuple(
                ExemptedResource(e["kind"], e["value"], e["include_subdomains"], e["purpose"], "x")
                for e in document["exemptions"]
            ),
        ),
        "issued_at": dt.datetime(2026, 11, 29, 8, 15, tzinfo=dt.UTC),
        "time_zone": "Asia/Ho_Chi_Minh",
        "content": content,
        "category_domains": {
            code: tuple(c["domains"]) for code, c in document["categories"].items()
        },
    }
    values.update(overrides)
    return EffectivePolicyInputs(**values)


@pytest.mark.req("FR-029", "FR-031", "FR-032", "FR-036", "FR-037")
def test_the_document_has_the_contract_shape() -> None:
    """US4.1 and US4.3 regression (delivered by US3): application and domain rules reach the
    document with their reason and `include_subdomains`, with SafeSearch."""
    document = EffectivePolicyCompiler().compile(basic_inputs())
    expected = dict(VECTORS["policy-basic"]["document"])
    # The compiler orders exemptions by (kind, value); the hand-written vector lists them in
    # another order. Arrays are ordered by the producer (R-17); the signed bytes are what count.
    expected["exemptions"] = sorted(expected["exemptions"], key=lambda e: (e["kind"], e["value"]))
    assert document == expected


def test_thresholds_grace_precedence_and_no_offline_mode() -> None:
    document = EffectivePolicyCompiler().compile(basic_inputs())
    screen_time = document["screen_time"]
    assert screen_time["warning_thresholds_min"] == [10, 5, 1]
    assert screen_time["grace_period_sec"] == 60
    assert (
        document["precedence"]
        == list(PRECEDENCE)
        == [
            "EXEMPTION",
            "LOCK_COMMAND",
            "SCHEDULE_OR_QUOTA",
            "ALLOW_RULE",
            "BLOCK_RULE",
            "CATEGORY_BLOCK",
            "DEFAULT_ALLOW",
        ]
    )
    assert document["device_id"] == "6f1c2a8e-4d3b-4c5a-9e7f-1a2b3c4d5e6f"
    assert not any("offline" in key for key in json.dumps(document).split('"'))


def test_categories_carry_empty_domain_lists_until_the_dataset_exists() -> None:
    document = EffectivePolicyCompiler().compile(basic_inputs(category_domains={}))
    assert all(c["domains"] == [] for c in document["categories"].values())
    assert document["categories"]["AGE_INAPPROPRIATE"]["action"] == "BLOCK"


def test_the_exemption_set_is_always_carried() -> None:
    empty = EffectivePolicyCompiler().compile(
        basic_inputs(exemptions=ExemptionSet(revision=0, items=()))
    )
    assert (empty["exemptions"], empty["exemption_revision"]) == ([], 0)


def test_compiling_twice_gives_the_same_bytes() -> None:
    compiler = EffectivePolicyCompiler()
    assert compiler.canonical(basic_inputs()) == compiler.canonical(basic_inputs())
    assert compiler.canonical(basic_inputs()) == canonical_json(compiler.compile(basic_inputs()))


def test_issued_at_is_utc_with_milliseconds() -> None:
    issued = dt.datetime(2026, 11, 29, 15, 15, 0, 123456, tzinfo=dt.timezone(dt.timedelta(hours=7)))
    document = EffectivePolicyCompiler().compile(basic_inputs(issued_at=issued))
    assert document["issued_at"] == "2026-11-29T08:15:00.123Z"


def test_the_content_is_a_policy_content() -> None:
    with pytest.raises(TypeError):
        basic_inputs(content={"weekday_quota_min": 1})
    assert isinstance(basic_inputs().content, PolicyContent)


# ----------------------------------------------------------------------------- golden vectors
def test_pack_metadata() -> None:
    assert PACK["schema"] == "ogk.contract-pack.vectors/1"
    assert set(VECTORS) == {
        "policy-basic",
        "policy-unicode-reason",
        "policy-revision-42",
        "policy-tampered",
        "policy-wrong-device",
        "policy-populated-categories",  # Contract Pack v1.3.10, additive
    }


def signer() -> PolicySigner:
    pem = Ed25519PrivateKey.from_private_bytes(TEST_SEED).private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    )
    return PolicySigner(pem.decode(), key_id=PACK["signing_key_id"])


@pytest.mark.parametrize("name", sorted(VECTORS))
def test_the_serializer_reproduces_every_vector(name: str) -> None:
    vector = VECTORS[name]
    data = canonical_json(vector["document"])
    assert data == base64.b64decode(vector["canonical_b64"])
    assert hashlib.sha256(data).hexdigest() == vector["sha256_hex"]


@pytest.mark.parametrize(
    "name", ["policy-basic", "policy-unicode-reason", "policy-revision-42", "policy-wrong-device"]
)
def test_the_signer_reproduces_every_signed_vector(name: str) -> None:
    vector = VECTORS[name]
    data = canonical_json(vector["document"])
    key = signer()
    assert base64.b64encode(key.sign(data)).decode() == vector["signature_b64"]
    assert base64.b64encode(key.public_key_raw()).decode() == PACK["public_key_b64"]


def test_the_tampered_vector_fails_verification() -> None:
    vector = VECTORS["policy-tampered"]
    data = canonical_json(vector["document"])
    public = base64.b64decode(PACK["public_key_b64"])
    assert not verify_signature(public, base64.b64decode(vector["signature_b64"]), data)
    assert base64.b64encode(signer().sign(data)).decode() != vector["signature_b64"]


def test_the_compiled_basic_document_signs_like_the_vector() -> None:
    """The compiler's own bytes, with the vector's exemption order, give the vector signature."""
    document = EffectivePolicyCompiler().compile(basic_inputs())
    document["exemptions"] = VECTORS["policy-basic"]["document"]["exemptions"]
    data = canonical_json(document)
    assert data == base64.b64decode(VECTORS["policy-basic"]["canonical_b64"])
    assert (
        base64.b64encode(signer().sign(data)).decode() == VECTORS["policy-basic"]["signature_b64"]
    )


# ----------------------------------------------------------------------------- categories (US4)
def populated_inputs() -> EffectivePolicyInputs:
    """The inputs of the Contract Pack v1.3.10 vector ``policy-populated-categories``."""
    document = VECTORS["policy-populated-categories"]["document"]
    raw = {
        "weekday_quota_min": document["screen_time"]["weekday_quota_min"],
        "weekend_quota_min": document["screen_time"]["weekend_quota_min"],
        "schedule_slots": document["screen_time"]["schedule_slots"],
        "safesearch_enabled": document["safesearch_enabled"],
        "categories": {code: c["action"] for code, c in document["categories"].items()},
        "applications": document["applications"],
        "domains": document["domains"],
    }
    content = PolicyValidator().validate(raw, ExemptionSet(revision=0, items=())).content
    return basic_inputs(
        effective_revision=document["effective_revision"],
        classification_revision=document["classification_revision"],
        content=content,
        # Shuffled on purpose: the compiler sorts by code point; UNCLASSIFIED has no entry.
        category_domains={
            code: tuple(reversed(c["domains"]))
            for code, c in document["categories"].items()
            if code != "UNCLASSIFIED"
        },
    )


@pytest.mark.req("FR-105", "FR-106")
def test_the_compiler_reproduces_the_populated_categories_vector() -> None:
    """US4.12 (T339): allowed and blocked categories alike list their domains, sorted; the
    compiled bytes, SHA-256 and signature equal the vector's."""
    vector = VECTORS["policy-populated-categories"]
    document = EffectivePolicyCompiler().compile(populated_inputs())
    document["exemptions"] = vector["document"]["exemptions"]  # the vector's hand-written order
    data = canonical_json(document)
    assert data == base64.b64decode(vector["canonical_b64"])
    assert hashlib.sha256(data).hexdigest() == vector["sha256_hex"]
    assert base64.b64encode(signer().sign(data)).decode() == vector["signature_b64"]


@pytest.mark.req("FR-105")
def test_unclassified_never_lists_a_domain() -> None:
    """Absence means unclassified (R-52): domains offered for UNCLASSIFIED are a caller error."""
    with pytest.raises(ValueError, match="UNCLASSIFIED"):
        basic_inputs(category_domains={"UNCLASSIFIED": ("example.com",)})
    document = EffectivePolicyCompiler().compile(populated_inputs())
    assert document["categories"]["UNCLASSIFIED"] == {"action": "BLOCK", "domains": []}


@pytest.mark.req("FR-105")
def test_category_domains_are_sorted_by_code_point() -> None:
    domains = ("b.example", "a-b.example", "a.example", "0.example", "z.example")
    document = EffectivePolicyCompiler().compile(basic_inputs(category_domains={"GAMING": domains}))
    assert document["categories"]["GAMING"]["domains"] == sorted(domains)
