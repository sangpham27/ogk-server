"""`ogk keys generate`: development key material (research R-36). Refuses production."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

KEY_NAMES = (
    "OGK_DATA_KEYS",
    "OGK_ACTIVE_DATA_KEY_ID",
    "OGK_INDEX_KEY",
    "OGK_POLICY_SIGNING_KEY",
    "OGK_POLICY_SIGNING_KEY_ID",
)
# Key ids are labels, not secrets: only real secret material blocks an overwrite.
SECRET_NAMES = ("OGK_DATA_KEYS", "OGK_INDEX_KEY", "OGK_POLICY_SIGNING_KEY")
PLACEHOLDER_MARK = "<"  # .env.example placeholders such as "<base64-32-bytes>"


class KeysCliError(Exception):
    pass


def generate_dev_keys(key_prefix: str = "") -> dict[str, str]:
    """Fresh keys. ``key_prefix`` labels the key ids (``stg-`` for staging)."""
    key_id = f"{key_prefix}k1"
    pem = Ed25519PrivateKey.generate().private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    )
    return {
        "OGK_DATA_KEYS": json.dumps({key_id: base64.b64encode(os.urandom(32)).decode()}),
        "OGK_ACTIVE_DATA_KEY_ID": key_id,
        "OGK_INDEX_KEY": base64.b64encode(os.urandom(32)).decode(),
        "OGK_POLICY_SIGNING_KEY": pem.decode(),
        "OGK_POLICY_SIGNING_KEY_ID": key_id,
    }


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def write_env_file(path: Path, *, environment: str, force: bool = False) -> None:
    """Write fresh keys into ``path``, keeping other lines; ``force`` is needed to overwrite."""
    if environment == "production":
        raise KeysCliError("refusing to generate keys for production; supply them via secrets")
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    existing = {}
    for line in lines:
        name, sep, value = line.partition("=")
        if sep and name.strip() in KEY_NAMES:
            existing[name.strip()] = value.strip()
    real = [n for n, v in existing.items() if n in SECRET_NAMES and v and PLACEHOLDER_MARK not in v]
    if real and not force:
        raise KeysCliError(
            f"{path.name} already contains keys ({', '.join(real)}); use --force to replace"
        )
    kept = [ln for ln in lines if ln.partition("=")[0].strip() not in KEY_NAMES]
    values = generate_dev_keys("stg-" if environment == "staging" else "")
    kept += [f"{name}={_quote(values[name])}" for name in KEY_NAMES]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
