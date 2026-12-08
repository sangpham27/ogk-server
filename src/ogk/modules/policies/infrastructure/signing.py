"""Policy signing and the signed-document cache (tasks T109; R-16, R-42).

- ``PolicyDocumentSigner``: Ed25519 over the canonical document bytes with
  ``OGK_POLICY_SIGNING_KEY`` (PEM, validated at startup by ``platform/config.py``) and
  ``signing_key_id`` = ``OGK_POLICY_SIGNING_KEY_ID``.
- ``SignedPolicyCache``: a device's document is compiled and signed at most once per effective
  revision. The cached bytes are served while ``compiled_revision = effective_revision`` and the
  stored key id is the current one; otherwise the document is compiled, signed and cached under
  the revision guard, so ``issued_at`` is stable for a revision. The ETag is the strong tag
  ``"rev-<effective_revision>"``.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from ogk.modules.policies.domain.records import DevicePolicyState
from ogk.modules.policies.infrastructure.device_policy_state import (
    SqlDevicePolicyStateRepository,
)
from ogk.platform.config import Settings
from ogk.platform.security.signing import PolicySigner


class PolicyDocumentSigner:
    def __init__(self, private_key_pem: str, key_id: str) -> None:
        self._signer = PolicySigner(private_key_pem, key_id)

    @classmethod
    def from_settings(cls, settings: Settings) -> PolicyDocumentSigner:
        return cls(settings.policy_signing_key.get_secret_value(), settings.policy_signing_key_id)

    @property
    def key_id(self) -> str:
        return self._signer.key_id

    def sign(self, document: bytes) -> bytes:
        return self._signer.sign(document)

    def public_key_raw(self) -> bytes:
        return self._signer.public_key_raw()


@dataclass(frozen=True, slots=True)
class SignedPolicy:
    device_id: uuid.UUID
    effective_revision: int
    document: bytes  # canonical JSON
    signature: bytes  # Ed25519, 64 bytes
    signing_key_id: str

    @property
    def etag(self) -> str:
        return f'"rev-{self.effective_revision}"'


class SignedPolicyCache:
    def __init__(
        self, states: SqlDevicePolicyStateRepository, signer: PolicyDocumentSigner
    ) -> None:
        self._states = states
        self._signer = signer

    def signed(
        self,
        device_id: uuid.UUID,
        compile_document: Callable[[DevicePolicyState], bytes],
        *,
        now: dt.datetime,
    ) -> SignedPolicy:
        """The device's signed document at its current revision. The state must exist (the
        caller ensures it, lazily); ``compile_document`` builds the canonical bytes for it."""
        state = self._states.get(device_id)
        if state is None:
            raise LookupError("the device has no policy state yet")
        revision = state.effective_revision
        if (
            state.compiled_revision == revision
            and state.signing_key_id == self._signer.key_id
            and state.compiled_document is not None
            and state.signature is not None
        ):
            return SignedPolicy(
                device_id, revision, state.compiled_document, state.signature, self._signer.key_id
            )
        document = compile_document(state)
        signature = self._signer.sign(document)
        self._states.cache(device_id, revision, document, signature, self._signer.key_id, now=now)
        return SignedPolicy(device_id, revision, document, signature, self._signer.key_id)
