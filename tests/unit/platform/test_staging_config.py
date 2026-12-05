"""Staging configuration and production isolation (Constitution VI, IX, XV; research R-12, R-13)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from scripts.contract_pack.make_vectors import TEST_SEED, public_key_b64

from ogk.platform.config import CONTRACT_PACK_TEST_PUBLIC_KEY_B64, ConfigError, load_settings
from ogk.platform.security.keys_cli import generate_dev_keys, write_env_file

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-001", "NFR-003")]

ROOT = Path(__file__).resolve().parents[3]
TLS = ROOT / "docs/contract-pack/v1/tls"
HOST = "ogk-staging.example.test"


def staging_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "OGK_ENV": "staging",
        "OGK_DEPLOYMENT_MODE": "cloud",
        "OGK_TLS_MODE": "managed",
        "OGK_ALLOWED_HOSTS": HOST,
        "OGK_BIND_HOST": "0.0.0.0",  # noqa: S104 - the suggested staging value
        "OGK_BIND_PORT": "8080",
        "OGK_WORKERS": "1",
        "OGK_LOG_LEVEL": "INFO",
        "OGK_EXPOSE_DOCS": "true",
        "OGK_DATA_DIR": str(tmp_path / "data"),
        **generate_dev_keys(key_prefix="stg-"),
    }
    env.update(overrides)
    return env


def self_hosted_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "OGK_ENV": "production",
        "OGK_DATA_DIR": str(tmp_path / "data"),
        "OGK_TLS_CERT": str(TLS / "server-current.crt"),
        "OGK_TLS_KEY": str(TLS / "server-current.key"),
        "OGK_CONSENT_TEXT_VERSION": "v1",
        **generate_dev_keys(),
    }
    env.update(overrides)
    return env


def test_suggested_staging_configuration_loads(tmp_path: Path) -> None:
    settings = load_settings(staging_env(tmp_path))
    assert (settings.env, settings.deployment_mode, settings.tls_mode) == (
        "staging",
        "cloud",
        "managed",
    )
    assert settings.allowed_hosts == [HOST]
    assert settings.uses_managed_tls


@pytest.mark.parametrize(
    "missing", ["OGK_DEPLOYMENT_MODE", "OGK_TLS_MODE", "OGK_ALLOWED_HOSTS", "OGK_DATA_KEYS"]
)
def test_staging_requires_explicit_settings(tmp_path: Path, missing: str) -> None:
    env = staging_env(tmp_path)
    del env[missing]
    with pytest.raises(ConfigError):
        load_settings(env)


@pytest.mark.parametrize(
    "overrides",
    [
        {"OGK_DEPLOYMENT_MODE": "self_hosted"},
        {"OGK_TLS_MODE": "direct"},
        {"OGK_WORKERS": "2"},
        {"OGK_TLS_CERT": str(TLS / "server-current.crt")},  # would be silently unused
        {"OGK_ALLOWED_HOSTS": "*"},
        {"OGK_ALLOWED_HOSTS": "*.fastapicloud.dev"},
        {"OGK_ALLOWED_HOSTS": "https://app.example.test"},
        {"OGK_ALLOWED_HOSTS": "app.example.test:443"},
        {"OGK_CORS_ORIGINS": "*"},
        {"OGK_CORS_ORIGINS": "http://dashboard.example.test"},
        {"OGK_TRUSTED_PROXIES": "*"},
        {"OGK_TRUSTED_PROXIES": "10.0.0.0/8"},
    ],
    ids=lambda o: "-".join(f"{k[4:]}={v[-24:]}" for k, v in o.items()),
)
def test_staging_rejects_unsafe_settings(tmp_path: Path, overrides: dict[str, str]) -> None:
    with pytest.raises(ConfigError):
        load_settings(staging_env(tmp_path, **overrides))


def test_staging_requires_staging_labelled_keys(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="stg-"):
        load_settings(staging_env(tmp_path, **generate_dev_keys()))
    mixed = staging_env(tmp_path)
    data_keys = json.loads(mixed["OGK_DATA_KEYS"])
    data_keys["k1"] = base64.b64encode(b"p" * 32).decode()
    mixed["OGK_DATA_KEYS"] = json.dumps(data_keys)
    with pytest.raises(ConfigError, match="stg-"):
        load_settings(mixed)


@pytest.mark.parametrize("prefix", ["stg-", "test-"])
def test_production_refuses_staging_or_test_labelled_keys(tmp_path: Path, prefix: str) -> None:
    with pytest.raises(ConfigError, match="production"):
        load_settings(self_hosted_env(tmp_path, **generate_dev_keys(key_prefix=prefix)))


@pytest.mark.parametrize("builder", [staging_env, self_hosted_env], ids=["staging", "production"])
def test_public_contract_pack_signing_key_is_refused(tmp_path: Path, builder) -> None:  # type: ignore[no-untyped-def]
    pem = Ed25519PrivateKey.from_private_bytes(TEST_SEED).private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    )
    with pytest.raises(ConfigError, match="Contract Pack"):
        load_settings(builder(tmp_path, OGK_POLICY_SIGNING_KEY=pem.decode()))
    assert public_key_b64() == CONTRACT_PACK_TEST_PUBLIC_KEY_B64


@pytest.mark.parametrize(
    "overrides",
    [
        {"OGK_TLS_MODE": "managed"},
        {"OGK_DEPLOYMENT_MODE": "cloud"},
        {"OGK_DEPLOYMENT_MODE": "local"},
        {"OGK_CORS_ORIGINS": "*"},
        {"OGK_CORS_ORIGINS": "http://dashboard.example.test"},
        {"OGK_TRUSTED_PROXIES": "*"},
    ],
)
def test_production_cannot_adopt_staging_relaxations(
    tmp_path: Path, overrides: dict[str, str]
) -> None:
    load_settings(self_hosted_env(tmp_path))  # the unmodified configuration is valid
    with pytest.raises(ConfigError):
        load_settings(self_hosted_env(tmp_path, **overrides))


def test_production_still_requires_direct_tls_material(tmp_path: Path) -> None:
    env = self_hosted_env(tmp_path, OGK_DEPLOYMENT_MODE="self_hosted", OGK_TLS_MODE="direct")
    assert not load_settings(env).uses_managed_tls
    del env["OGK_TLS_CERT"]
    with pytest.raises(ConfigError, match="TLS"):
        load_settings(env)


@pytest.mark.parametrize("environment", ["development", "testing"])
def test_local_environments_cannot_use_managed_tls(tmp_path: Path, environment: str) -> None:
    base = {
        "OGK_ENV": environment,
        "OGK_DATA_DIR": str(tmp_path),
        "OGK_CONSENT_TEXT_VERSION": "v1",
        **generate_dev_keys(),
    }
    load_settings(base)
    for extra in ({"OGK_TLS_MODE": "managed"}, {"OGK_DEPLOYMENT_MODE": "cloud"}):
        with pytest.raises(ConfigError):
            load_settings({**base, **extra})


def test_signing_key_may_be_supplied_on_one_line(tmp_path: Path) -> None:
    env = staging_env(tmp_path)
    env["OGK_POLICY_SIGNING_KEY"] = env["OGK_POLICY_SIGNING_KEY"].strip().replace("\n", "\\n")
    assert "\n" not in env["OGK_POLICY_SIGNING_KEY"]
    assert "\n" in load_settings(env).policy_signing_key.get_secret_value()


def test_staging_errors_never_echo_secret_values(tmp_path: Path) -> None:
    env = staging_env(tmp_path, OGK_ALLOWED_HOSTS="*")
    with pytest.raises(ConfigError) as error:
        load_settings(env)
    for name in ("OGK_DATA_KEYS", "OGK_INDEX_KEY", "OGK_POLICY_SIGNING_KEY"):
        assert env[name][:20] not in str(error.value)
    for name in ("OGK_INDEX_KEY", "OGK_POLICY_SIGNING_KEY"):
        assert env[name] not in repr(load_settings(staging_env(tmp_path)))


def test_keys_generate_labels_staging_keys_from_the_template(tmp_path: Path) -> None:
    target = tmp_path / ".env.staging"
    target.write_text((ROOT / ".env.staging.example").read_text(encoding="utf-8"), "utf-8")
    write_env_file(target, environment="staging")
    text = target.read_text(encoding="utf-8")
    assert 'OGK_ACTIVE_DATA_KEY_ID="stg-k1"' in text
    assert 'OGK_POLICY_SIGNING_KEY_ID="stg-k1"' in text


@pytest.mark.req("FR-016a")
def test_health_only_staging_needs_no_consent_text_version(tmp_path: Path) -> None:
    """Staging composes no business service, so it never issues a pairing code (T295, T257)."""
    env = staging_env(tmp_path)
    env.pop("OGK_CONSENT_TEXT_VERSION", None)
    settings = load_settings(env)
    assert settings.exposure_profile == "health_only"
    assert settings.consent_text_version is None
