"""Generate Contract Pack v1 TEST-ONLY TLS material and SPKI pins (research R-13, R-35).

Creates a test CA plus "current" and "backup" server keys and certificates for
``ogk.example.test``, ``localhost`` and ``127.0.0.1``, and computes base64 SHA-256 pins of each
leaf's SubjectPublicKeyInfo. Private keys here are fixtures for local and agent testing only and
must never be used for a real deployment. Production pins are delivered separately.

Usage:  uv run python scripts/contract_pack/make_tls.py
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import ipaddress
import json
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

OUT = Path(__file__).resolve().parents[2] / "docs" / "contract-pack" / "v1" / "tls"
HOSTS = ("ogk.example.test", "localhost")
VALID_DAYS = 825


def _name(cn: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "OpenGuard Kids TEST-ONLY"),
            x509.NameAttribute(NameOID.COMMON_NAME, cn),
        ]
    )


def _pem_key(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def _key_usage(*, ca: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=not ca,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=ca,
        crl_sign=ca,
        encipher_only=False,
        decipher_only=False,
    )


def spki_pin(cert: x509.Certificate) -> str:
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (
        x509.CertificateBuilder()
        .subject_name(_name("OGK TEST-ONLY CA"))
        .issuer_name(_name("OGK TEST-ONLY CA"))
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=VALID_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_key_usage(ca=True), critical=True)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    (OUT / "test-ca.crt").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    pins = []
    for role in ("current", "backup"):
        key = ec.generate_private_key(ec.SECP256R1())
        san = x509.SubjectAlternativeName(
            [*(x509.DNSName(h) for h in HOSTS), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
        )
        cert = (
            x509.CertificateBuilder()
            .subject_name(_name(HOSTS[0]))
            .issuer_name(ca.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now)
            .not_valid_after(now + dt.timedelta(days=VALID_DAYS))
            .add_extension(san, critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(_key_usage(ca=False), critical=True)
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                critical=False,
            )
            .sign(ca_key, hashes.SHA256())
        )
        (OUT / f"server-{role}.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        (OUT / f"server-{role}.key").write_bytes(_pem_key(key))
        pins.append(
            {
                "role": role,
                "certificate": f"server-{role}.crt",
                "spki_sha256_b64": spki_pin(cert),
                "not_after": cert.not_valid_after_utc.isoformat(),
            }
        )
    doc = {
        "test_only": True,
        "warning": (
            "TEST-ONLY TLS fixtures. Never deploy these keys. "
            "Production pins are delivered separately."
        ),
        "hosts": [*HOSTS, "127.0.0.1"],
        "algorithm": "SHA-256 of DER SubjectPublicKeyInfo, base64",
        "rotation": (
            "Agents ship both pins; the server switches to the backup key only after "
            "agents carry it (agent-sync-protocol.md §2)."
        ),
        "pins": pins,
    }
    (OUT / "pins.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"wrote TLS fixtures to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
