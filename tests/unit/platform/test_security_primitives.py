"""Security primitives (T019; research R-08 - R-12, R-16; NFR-003)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from scripts.contract_pack.make_vectors import TEST_SEED

from ogk.platform.security.cipher import CipherError, FieldCipher
from ogk.platform.security.hmac_index import BlindIndexer
from ogk.platform.security.passwords import PasswordHasher
from ogk.platform.security.signing import PolicySigner, verify_signature
from ogk.platform.security.tokens import TokenGenerator, constant_time_equals

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-003")]

VECTORS = Path(__file__).resolve().parents[3] / "docs/contract-pack/v1/vectors/policy-vectors.json"


@pytest.mark.req("FR-112")  # reused by US5 (T351)
def test_aes_gcm_roundtrip_and_aad_binding() -> None:
    cipher = FieldCipher({"k1": b"a" * 32}, active_key_id="k1")
    blob = cipher.encrypt("parent@example.test", aad="users.email_enc")
    assert b"parent@example.test" not in blob
    assert cipher.decrypt_str(blob, aad="users.email_enc") == "parent@example.test"
    with pytest.raises(CipherError):  # ciphertext moved to another column
        cipher.decrypt(blob, aad="children.display_name_enc")


def test_aes_gcm_nonce_is_random() -> None:
    cipher = FieldCipher({"k1": b"a" * 32}, active_key_id="k1")
    assert cipher.encrypt("x", aad="t.c") != cipher.encrypt("x", aad="t.c")


def test_tampering_is_detected() -> None:
    cipher = FieldCipher({"k1": b"a" * 32}, active_key_id="k1")
    blob = bytearray(cipher.encrypt("secret", aad="t.c"))
    blob[-1] ^= 0x01
    with pytest.raises(CipherError):
        cipher.decrypt(bytes(blob), aad="t.c")


def test_key_rotation_keeps_old_keys_readable() -> None:
    old = FieldCipher({"k1": b"a" * 32}, active_key_id="k1")
    blob = old.encrypt("v", aad="t.c")
    rotated = FieldCipher({"k1": b"a" * 32, "k2": b"b" * 32}, active_key_id="k2")
    assert rotated.key_id_of(blob) == "k1"
    assert rotated.decrypt_str(blob, aad="t.c") == "v"
    assert rotated.key_id_of(rotated.encrypt("v", aad="t.c")) == "k2"
    with pytest.raises(CipherError):  # key removed while still referenced
        FieldCipher({"k2": b"b" * 32}, active_key_id="k2").decrypt(blob, aad="t.c")


def test_cipher_rejects_invalid_keys() -> None:
    with pytest.raises(CipherError):
        FieldCipher({"k1": b"short"}, active_key_id="k1")
    with pytest.raises(CipherError):
        FieldCipher({"k1": b"a" * 32}, active_key_id="nope")


@pytest.mark.req("FR-112")  # reused by US5 (T351)
def test_blind_index_is_deterministic_and_normalizes_email() -> None:
    indexer = BlindIndexer(b"i" * 32)
    assert indexer.email_index(" Parent@Example.TEST ") == indexer.email_index(
        "parent@example.test"
    )
    assert indexer.index("a") != indexer.index("b")
    assert len(indexer.index("a")) == 32
    assert BlindIndexer(b"j" * 32).index("a") != indexer.index("a")


def test_tokens_are_256_bit_and_hashed() -> None:
    gen = TokenGenerator()
    token = gen.new_token()
    assert len(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))) == 32
    assert gen.new_token() != token
    assert gen.hash_token(token) == gen.hash_token(token)
    assert len(gen.hash_token(token)) == 32
    assert constant_time_equals(b"abc", b"abc")
    assert not constant_time_equals(b"abc", b"abd")


def test_ed25519_reproduces_contract_pack_golden_vector() -> None:
    pem = Ed25519PrivateKey.from_private_bytes(TEST_SEED).private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    )
    signer = PolicySigner(pem.decode(), key_id="test-k1")
    pack = json.loads(VECTORS.read_text(encoding="utf-8"))
    vector = next(v for v in pack["vectors"] if v["name"] == "policy-basic")
    data = base64.b64decode(vector["canonical_b64"])
    assert base64.b64encode(signer.sign(data)).decode() == vector["signature_b64"]
    assert base64.b64encode(signer.public_key_raw()).decode() == pack["public_key_b64"]
    assert verify_signature(signer.public_key_raw(), signer.sign(data), data)
    assert not verify_signature(signer.public_key_raw(), signer.sign(data), data + b" ")


def test_argon2id_parameters_and_rehash() -> None:
    hasher = PasswordHasher()
    digest = hasher.hash("correct horse battery")
    assert digest.startswith("$argon2id$")
    assert "m=65536,t=3,p=2" in digest
    assert hasher.verify(digest, "correct horse battery")
    assert not hasher.verify(digest, "wrong password!!")
    assert not hasher.verify("not-a-hash", "whatever")
    assert not hasher.needs_rehash(digest)
    weak = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash("pw-weak-params")
    assert hasher.needs_rehash(weak)


def test_dummy_verify_runs_without_a_hash() -> None:
    # Unknown accounts still pay the hashing cost (timing parity, research R-09).
    assert PasswordHasher().dummy_verify("anything") is False
