"""Policies infrastructure (tasks T109, T114; data-model.md §3.4; R-18, R-41, R-42, R-46).

- Versions are copy-on-write: a publish is the conditional ``current_version`` bump plus a new
  immutable version with its rule and category rows; a stale ``expected_version`` changes
  nothing. A stored version reads back as the same ``PolicyContent``; ``content_hash`` is the
  SHA-256 of its canonical JSON.
- ``device_policy_state`` is created lazily with ``effective_revision = 1``; every bump is
  ``effective_revision + 1`` for exactly the devices named (the caller passes the ACTIVE ones,
  R-46) and clears the cached document; a cache write is guarded by the revision it was compiled
  for.
- The exemption repository returns the seeded set at the ``exemptions`` system revision.
- The signer adapter signs with ``OGK_POLICY_SIGNING_KEY`` / ``OGK_POLICY_SIGNING_KEY_ID``; the
  signed-document cache compiles at most once per revision (and again when the key id changes),
  and its ETag is ``"rev-<n>"``.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from collections.abc import Callable
from typing import Any, TypeVar

import pytest

from ogk.modules.households.domain.child import Child
from ogk.modules.households.infrastructure.repositories import SqlChildRepository
from ogk.modules.policies.domain.canonical import canonical_json
from ogk.modules.policies.domain.content import PolicyContent
from ogk.modules.policies.domain.default_profile import DEFAULT_PROFILE
from ogk.modules.policies.domain.effective import PolicySource
from ogk.modules.policies.domain.exemptions import ExemptionSet
from ogk.modules.policies.domain.validator import PolicyValidator
from ogk.modules.policies.infrastructure.device_policy_state import (
    DevicePolicyState,
    SqlDevicePolicyStateRepository,
)
from ogk.modules.policies.infrastructure.exemptions import SqlExemptionRepository
from ogk.modules.policies.infrastructure.repositories import SqlPolicyRepository
from ogk.modules.policies.infrastructure.signing import PolicyDocumentSigner, SignedPolicyCache
from ogk.platform.config import Settings
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.security.signing import verify_signature
from tests.api.devices.conftest import Household, enroll_new

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-039", "FR-040", "FR-041", "FR-097")]

T = TypeVar("T")
NOW = dt.datetime(2026, 12, 8, 9, 0, tzinfo=dt.UTC)
BASE_REVISIONS = {"classification_revision": 0, "exemption_revision": 1}


def run(app: Any, fn: Callable[[UnitOfWork], T]) -> T:
    result: T = app.state.container.uow.run(fn)
    return result


def content_with_rules() -> PolicyContent:
    raw = DEFAULT_PROFILE.to_dict()
    raw["weekday_quota_min"] = 90
    raw["applications"] = [
        {"action": "BLOCK", "match_type": "EXE_NAME", "value": "game.exe", "reason": "Không"},
        {"action": "ALLOW", "match_type": "SHA256", "value": "ab" * 32, "reason": "School"},
    ]
    raw["domains"] = [
        {"action": "BLOCK", "domain": "videos.example", "include_subdomains": True, "reason": "V"}
    ]
    return PolicyValidator().validate(raw, ExemptionSet(revision=0, items=())).content


def bare_child(app: Any, home: Household) -> uuid.UUID:
    """A child of the household stored without ``CreateChild``, so it has no policy yet (every
    child created through the API gets its default policy since T113)."""
    container = app.state.container
    child = Child.create(
        child_id=uuid.uuid4(),
        parent_id=home.session.user_id,
        display_name="Repository kid",
        age_band="AGE_6_11",
        time_zone="Europe/Berlin",
        now=NOW,
    )
    run(
        app,
        lambda uow: SqlChildRepository(uow.session, container.business.cipher).add(
            child, idempotency_key=None, request_hash=None
        ),
    )
    return child.id


def new_child_policy(app: Any, home: Household, content: PolicyContent = DEFAULT_PROFILE) -> Any:
    policy_id = uuid.uuid4()
    child_id = bare_child(app, home)
    run(
        app,
        lambda uow: SqlPolicyRepository(uow.session).create(
            policy_id=policy_id,
            parent_id=home.session.user_id,
            child_id=child_id,
            scope="CHILD",
            device_id=None,
            version_id=uuid.uuid4(),
            content=content,
            created_by=home.session.user_id,
            now=NOW,
        ),
    )
    return policy_id


# ----------------------------------------------------------------------------- versions
def test_a_new_policy_is_version_1_and_reads_back_as_its_content(
    business_app: Any, home: Household
) -> None:
    content = content_with_rules()
    policy_id = new_child_policy(business_app, home, content)

    def read(uow: UnitOfWork) -> Any:
        repo = SqlPolicyRepository(uow.session)
        return (
            repo.get(policy_id),
            repo.version(policy_id, 1),
            repo.active_child_policy(repo.get(policy_id).child_id),
        )

    policy, version, active = read_with(business_app, read)
    assert (policy.scope, policy.current_version, policy.retired_at) == ("CHILD", 1, None)
    assert active == policy
    assert version.content == content
    assert version.content_hash == hashlib.sha256(canonical_json(content.to_dict())).digest()
    assert (version.version, version.created_by, version.created_at) == (
        1,
        home.session.user_id,
        NOW,
    )


def read_with(app: Any, fn: Callable[[UnitOfWork], T]) -> T:
    result: T = app.state.container.uow.run(fn, write=False)
    return result


def test_a_publish_is_a_conditional_bump_and_a_new_version(
    business_app: Any, home: Household
) -> None:
    policy_id = new_child_policy(business_app, home)
    edited = content_with_rules()

    def publish(expected: int) -> int | None:
        return run(
            business_app,
            lambda uow: SqlPolicyRepository(uow.session).publish(
                policy_id=policy_id,
                expected_version=expected,
                version_id=uuid.uuid4(),
                content=edited,
                created_by=home.session.user_id,
                now=NOW + dt.timedelta(minutes=1),
            ),
        )

    assert publish(1) == 2
    assert publish(1) is None  # stale: nothing changes
    versions = read_with(
        business_app, lambda uow: SqlPolicyRepository(uow.session).versions(policy_id)
    )
    assert [(v.version, v.content) for v in versions] == [(1, DEFAULT_PROFILE), (2, edited)]
    assert (
        read_with(
            business_app, lambda uow: SqlPolicyRepository(uow.session).current_version(policy_id)
        )
        == 2
    )


def test_identical_content_is_still_a_new_version(business_app: Any, home: Household) -> None:
    policy_id = new_child_policy(business_app, home)
    version = run(
        business_app,
        lambda uow: SqlPolicyRepository(uow.session).publish(
            policy_id=policy_id,
            expected_version=1,
            version_id=uuid.uuid4(),
            content=DEFAULT_PROFILE,
            created_by=home.session.user_id,
            now=NOW,
        ),
    )
    assert version == 2  # FR-091


def test_an_override_is_active_until_retired(
    business_app: Any, bclient: Any, home: Household
) -> None:
    device_id = uuid.UUID(enroll_new(bclient, home).device_id)
    override_id = uuid.uuid4()

    def create(uow: UnitOfWork) -> None:
        SqlPolicyRepository(uow.session).create(
            policy_id=override_id,
            parent_id=home.session.user_id,
            child_id=uuid.UUID(home.child_id),
            scope="DEVICE",
            device_id=device_id,
            version_id=uuid.uuid4(),
            content=DEFAULT_PROFILE,
            created_by=home.session.user_id,
            now=NOW,
        )

    run(business_app, create)
    active = read_with(
        business_app, lambda uow: SqlPolicyRepository(uow.session).active_override(device_id)
    )
    assert active is not None
    assert active.id == override_id
    assert run(business_app, lambda uow: SqlPolicyRepository(uow.session).retire(override_id, NOW))
    assert not run(
        business_app, lambda uow: SqlPolicyRepository(uow.session).retire(override_id, NOW)
    )
    assert (
        read_with(
            business_app, lambda uow: SqlPolicyRepository(uow.session).active_override(device_id)
        )
        is None
    )


# ----------------------------------------------------------------------------- device state
@pytest.fixture
def device_and_policy(business_app: Any, bclient: Any, home: Household) -> tuple[uuid.UUID, Any]:
    device_id = uuid.UUID(enroll_new(bclient, home).device_id)
    return device_id, PolicySource(new_child_policy(business_app, home), "CHILD", 1)


def test_the_state_is_created_lazily_at_revision_1(
    business_app: Any, device_and_policy: tuple[uuid.UUID, PolicySource]
) -> None:
    device_id, source = device_and_policy

    def ensure(uow: UnitOfWork) -> DevicePolicyState:
        return SqlDevicePolicyStateRepository(uow.session).ensure(
            device_id, source, now=NOW, **BASE_REVISIONS
        )

    assert (
        read_with(
            business_app, lambda uow: SqlDevicePolicyStateRepository(uow.session).get(device_id)
        )
        is None
    )
    first = run(business_app, ensure)
    again = run(business_app, ensure)  # never a second row, never a bump
    assert first == again
    assert (first.effective_revision, first.source, first.compiled_revision) == (1, source, None)


def test_every_bump_is_plus_one_and_clears_the_cache(
    business_app: Any, device_and_policy: tuple[uuid.UUID, PolicySource]
) -> None:
    device_id, source = device_and_policy
    v2 = PolicySource(source.policy_id, "CHILD", 2)

    def bump(uow: UnitOfWork) -> None:
        SqlDevicePolicyStateRepository(uow.session).bump([device_id], v2, now=NOW, **BASE_REVISIONS)

    run(business_app, bump)  # no row yet: the bump creates it at revision 1
    state = read_with(
        business_app, lambda uow: SqlDevicePolicyStateRepository(uow.session).get(device_id)
    )
    assert state is not None
    assert (state.effective_revision, state.source) == (1, v2)
    assert run(
        business_app,
        lambda uow: SqlDevicePolicyStateRepository(uow.session).cache(
            device_id, 1, b"{}", b"s" * 64, "k1", now=NOW
        ),
    )
    run(business_app, bump)
    run(business_app, bump)
    state = read_with(
        business_app, lambda uow: SqlDevicePolicyStateRepository(uow.session).get(device_id)
    )
    assert state is not None
    assert (state.effective_revision, state.compiled_revision, state.compiled_document) == (
        3,
        None,
        None,
    )


def test_a_bump_touches_only_the_devices_named(
    business_app: Any, bclient: Any, home: Household
) -> None:
    source = PolicySource(new_child_policy(business_app, home), "CHILD", 1)
    named, other = (
        uuid.UUID(enroll_new(bclient, home, fingerprint=f).device_id) for f in ("a" * 32, "b" * 32)
    )

    def setup(uow: UnitOfWork) -> None:
        repo = SqlDevicePolicyStateRepository(uow.session)
        for device in (named, other):
            repo.ensure(device, source, now=NOW, **BASE_REVISIONS)
        repo.bump([named], source, now=NOW, **BASE_REVISIONS)

    run(business_app, setup)

    def revisions(uow: UnitOfWork) -> list[int]:
        repo = SqlDevicePolicyStateRepository(uow.session)
        return [repo.get(d).effective_revision for d in (named, other)]  # type: ignore[union-attr]

    assert read_with(business_app, revisions) == [2, 1]


def test_a_cache_write_for_an_older_revision_is_refused(
    business_app: Any, device_and_policy: tuple[uuid.UUID, PolicySource]
) -> None:
    device_id, source = device_and_policy

    def race(uow: UnitOfWork) -> bool:
        repo = SqlDevicePolicyStateRepository(uow.session)
        repo.ensure(device_id, source, now=NOW, **BASE_REVISIONS)
        repo.bump([device_id], source, now=NOW, **BASE_REVISIONS)  # a concurrent publish
        return repo.cache(device_id, 1, b"{}", b"s" * 64, "k1", now=NOW)

    assert run(business_app, race) is False
    state = read_with(
        business_app, lambda uow: SqlDevicePolicyStateRepository(uow.session).get(device_id)
    )
    assert state is not None
    assert state.compiled_revision is None


# ----------------------------------------------------------------------------- exemptions
def test_the_exemption_repository_returns_the_seeded_set(business_app: Any) -> None:
    exemptions = read_with(business_app, lambda uow: SqlExemptionRepository(uow.session).current())
    assert exemptions.revision == 1
    assert [(e.kind, e.value, e.purpose) for e in exemptions.items] == [
        ("DOMAIN", "education.example", "EDUCATION"),
        ("DOMAIN", "emergency.example", "EMERGENCY"),
        ("DOMAIN", "helpline.example", "EMERGENCY"),
        ("DOMAIN", "library.example", "EDUCATION"),
    ]


# ----------------------------------------------------------------------------- signing
def test_the_signer_uses_the_configured_key_and_id(settings: Settings) -> None:
    signer = PolicyDocumentSigner.from_settings(settings)
    assert signer.key_id == settings.policy_signing_key_id
    signature = signer.sign(b"document")
    assert verify_signature(signer.public_key_raw(), signature, b"document")


def test_a_document_is_compiled_once_per_revision(
    business_app: Any, settings: Settings, device_and_policy: tuple[uuid.UUID, PolicySource]
) -> None:
    device_id, source = device_and_policy
    signer = PolicyDocumentSigner.from_settings(settings)
    compiled: list[int] = []

    def compile_for(state: DevicePolicyState) -> bytes:
        compiled.append(state.effective_revision)
        return canonical_json({"effective_revision": state.effective_revision})

    def fetch(uow: UnitOfWork) -> Any:
        repo = SqlDevicePolicyStateRepository(uow.session)
        repo.ensure(device_id, source, now=NOW, **BASE_REVISIONS)
        return SignedPolicyCache(repo, signer).signed(device_id, compile_for, now=NOW)

    first = run(business_app, fetch)
    second = run(business_app, fetch)
    assert compiled == [1]
    assert first == second
    assert first.etag == '"rev-1"'
    assert verify_signature(signer.public_key_raw(), first.signature, first.document)

    run(
        business_app,
        lambda uow: SqlDevicePolicyStateRepository(uow.session).bump(
            [device_id], source, now=NOW, **BASE_REVISIONS
        ),
    )
    third = run(business_app, fetch)
    assert compiled == [1, 2]
    assert third.etag == '"rev-2"'


def test_a_new_signing_key_id_recompiles(
    business_app: Any, settings: Settings, device_and_policy: tuple[uuid.UUID, PolicySource]
) -> None:
    device_id, source = device_and_policy
    compiled: list[str] = []
    old = PolicyDocumentSigner.from_settings(settings)
    new = PolicyDocumentSigner(settings.policy_signing_key.get_secret_value(), "k2")

    def fetch(signer: PolicyDocumentSigner) -> Callable[[UnitOfWork], Any]:
        def go(uow: UnitOfWork) -> Any:
            repo = SqlDevicePolicyStateRepository(uow.session)
            repo.ensure(device_id, source, now=NOW, **BASE_REVISIONS)
            return SignedPolicyCache(repo, signer).signed(
                device_id, lambda _: compiled.append(signer.key_id) or b"{}", now=NOW
            )

        return go

    assert run(business_app, fetch(old)).signing_key_id == settings.policy_signing_key_id
    assert run(business_app, fetch(new)).signing_key_id == "k2"
    assert compiled == [settings.policy_signing_key_id, "k2"]
