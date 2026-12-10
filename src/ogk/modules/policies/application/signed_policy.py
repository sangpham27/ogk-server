"""``GetSignedDevicePolicy``: the calling device's signed effective policy (tasks T314; US3.10,
US3.12; FR-044; R-42; agent-sync-protocol §5).

The device comes from its access token only, so no request field can name another device or
child. Order (R-42): the route authenticates (401 first, then 403 ``DEVICE_REVOKED``); here the
device must still be ACTIVE inside the unit of work, so a revocation that commits in between is
also 403. Then:

1. **Fast path** (read-only unit of work): the stored revision answers ``If-None-Match``
   (``"rev-<n>"``, ``*`` or a weak copy: 304), or the cached document is served when it was
   compiled for the current revision with the current key.
2. **Compile** (write unit of work, only when the fast path cannot answer): the state row is
   created at revision 1 if missing (lazy, R-18). A document cached under another signing key id
   raises the revision by one first (a key rotation, R-42), so the ETag changes whenever the
   bytes do. The governing version, the exemption set, the classification revision with the
   dataset's domains per category (read in the same transaction, R-52; T137) and the child's
   time zone are compiled (``EffectivePolicyCompiler``), signed, and cached under the
   revision guard, so ``issued_at`` is stable for a revision.

Fetching writes no audit record.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.device_facts import signed_elsewhere
from ogk.modules.policies.application.ports import ACTIVE, DeviceScope
from ogk.modules.policies.application.queries import governing
from ogk.modules.policies.domain.effective import (
    EffectivePolicyCompiler,
    EffectivePolicyInputs,
    PolicySource,
)
from ogk.modules.policies.domain.records import DevicePolicyState
from ogk.platform.db.uow import UnitOfWork
from ogk.shared.domain.errors import NotFound, PermissionDenied
from ogk.shared.domain.value_objects import ParentScope

DELETION_PENDING = "DELETION_PENDING"


def etag_for(revision: int) -> str:
    """The strong tag ``"rev-<n>"`` (contract example ``"rev-43"``)."""
    return f'"rev-{revision}"'


def none_match(header: str | None, etag: str) -> bool:
    """``If-None-Match`` names the current tag: ``*``, the tag itself, or its weak form."""
    if header is None:
        return False
    for candidate in header.split(","):
        tag = candidate.strip()
        if tag == "*" or tag.removeprefix("W/") == etag:
            return True
    return False


@dataclass(frozen=True, slots=True)
class PolicyFetcher:
    """The authenticated device."""

    device_id: uuid.UUID
    child_id: uuid.UUID
    parent_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class SignedDocument:
    effective_revision: int
    document: bytes  # canonical JSON
    signature: bytes  # Ed25519, 64 bytes
    signing_key_id: str

    @property
    def etag(self) -> str:
        return etag_for(self.effective_revision)


@dataclass(frozen=True, slots=True)
class NotModified:
    etag: str


class GetSignedDevicePolicy:
    def __init__(self, ctx: PoliciesContext) -> None:
        self._ctx = ctx
        self._compiler = EffectivePolicyCompiler()

    def execute(
        self, fetcher: PolicyFetcher, *, if_none_match: str | None = None
    ) -> SignedDocument | NotModified:
        def cached(uow: UnitOfWork) -> SignedDocument | NotModified | None:
            self._active(uow, fetcher)
            state = self._ctx.states(uow).get(fetcher.device_id)
            if state is None or self._signed_elsewhere(state):
                return None
            return self._answer(state, if_none_match)

        found = self._ctx.uow.run(cached, write=False)
        if found is not None:
            return found

        def compile_and_sign(uow: UnitOfWork) -> SignedDocument | NotModified:
            self._active(uow, fetcher)
            return self._compile(uow, fetcher, if_none_match)

        return self._ctx.uow.run(compile_and_sign)

    # ------------------------------------------------------------------ steps
    def _active(self, uow: UnitOfWork, fetcher: PolicyFetcher) -> DeviceScope:
        device = self._ctx.devices.device(uow, fetcher.parent_id, fetcher.device_id)
        if device is None or device.child_id != fetcher.child_id:
            raise NotFound()
        if device.status == DELETION_PENDING:
            raise PermissionDenied(
                code="DEVICE_DELETION_PENDING", message="The child of this device is being deleted."
            )
        if device.status != ACTIVE:
            raise PermissionDenied(
                code="DEVICE_REVOKED",
                message="This device was revoked. Enroll it again with a new pairing code.",
            )
        return device

    def _signed_elsewhere(self, state: DevicePolicyState) -> bool:
        return signed_elsewhere(state, self._ctx.signer.key_id)

    def _answer(
        self, state: DevicePolicyState, if_none_match: str | None
    ) -> SignedDocument | NotModified | None:
        etag = etag_for(state.effective_revision)
        if none_match(if_none_match, etag):
            return NotModified(etag)
        if (
            state.compiled_revision == state.effective_revision
            and state.signing_key_id == self._ctx.signer.key_id
            and state.compiled_document is not None
            and state.signature is not None
        ):
            return SignedDocument(
                state.effective_revision,
                state.compiled_document,
                state.signature,
                state.signing_key_id,
            )
        return None

    def _compile(
        self, uow: UnitOfWork, fetcher: PolicyFetcher, if_none_match: str | None
    ) -> SignedDocument | NotModified:
        ctx = self._ctx
        policy, _ = governing(ctx, uow, fetcher.child_id, fetcher.device_id)
        source = PolicySource(policy.id, policy.scope, policy.current_version)
        revisions = ctx.system_revisions(uow)
        exemptions = ctx.exemptions(uow).current()
        inputs = {
            "classification_revision": revisions.classification,
            "exemption_revision": revisions.exemptions,
        }
        now = ctx.clock.now()
        states = ctx.states(uow)
        state = states.ensure(fetcher.device_id, source, now=now, **inputs)
        if self._signed_elsewhere(state):
            states.bump([fetcher.device_id], source, now=now, **inputs)
            state = states.ensure(fetcher.device_id, source, now=now, **inputs)
        answer = self._answer(state, if_none_match)
        if answer is not None:
            return answer

        version = ctx.policies(uow).version(policy.id, policy.current_version)
        zone = ctx.children.time_zone_of(uow, ParentScope(fetcher.parent_id), fetcher.child_id)
        if version is None or zone is None:
            raise NotFound()
        # The dataset in force, read in this transaction with the revision above (R-52).
        dataset = ctx.classification(uow)
        if dataset.revision != revisions.classification:  # pragma: no cover - one transaction
            raise RuntimeError("the classification snapshot and revision disagree")
        document = self._compiler.canonical(
            EffectivePolicyInputs(
                device_id=fetcher.device_id,
                child_id=fetcher.child_id,
                effective_revision=state.effective_revision,
                source=source,
                classification_revision=revisions.classification,
                exemptions=exemptions,
                issued_at=now,
                time_zone=zone.name,
                content=version.content,
                category_domains=dataset.domains,
            )
        )
        signer = ctx.signer
        signature = signer.sign(document)
        states.cache(
            fetcher.device_id,
            state.effective_revision,
            document,
            signature,
            signer.key_id,
            now=now,
        )
        return SignedDocument(state.effective_revision, document, signature, signer.key_id)
