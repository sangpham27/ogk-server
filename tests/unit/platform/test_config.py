"""Settings validation (T018; research R-12, R-13; NFR-001, NFR-003)."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from ogk.platform.config import ConfigError, Settings, load_settings

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-001", "NFR-003")]


def _key() -> str:
    return base64.b64encode(b"k" * 32).decode()


def _signing_pem() -> str:
    pem = Ed25519PrivateKey.generate().private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    )
    return pem.decode()


def valid_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    env = {
        "OGK_ENV": "development",
        "OGK_DATA_DIR": str(tmp_path),
        "OGK_DATA_KEYS": json.dumps({"k1": _key()}),
        "OGK_ACTIVE_DATA_KEY_ID": "k1",
        "OGK_INDEX_KEY": _key(),
        "OGK_POLICY_SIGNING_KEY": _signing_pem(),
        "OGK_POLICY_SIGNING_KEY_ID": "k1",
        "OGK_CONSENT_TEXT_VERSION": "v1",
    }
    env.update(overrides)
    return env


def test_valid_development_settings_load(tmp_path: Path) -> None:
    settings = load_settings(valid_env(tmp_path))
    assert settings.env == "development"
    assert settings.database_file == tmp_path / "ogk.sqlite3"
    assert settings.data_key_bytes() == {"k1": b"k" * 32}
    assert settings.index_key_bytes() == b"k" * 32
    assert settings.workers == 1


@pytest.mark.parametrize("missing", ["OGK_DATA_KEYS", "OGK_INDEX_KEY", "OGK_POLICY_SIGNING_KEY"])
def test_missing_key_is_refused(tmp_path: Path, missing: str) -> None:
    env = valid_env(tmp_path)
    del env[missing]
    with pytest.raises(ConfigError):
        load_settings(env)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OGK_INDEX_KEY", base64.b64encode(b"short").decode()),
        ("OGK_INDEX_KEY", "not base64 !!"),
        ("OGK_DATA_KEYS", json.dumps({"k1": base64.b64encode(b"x" * 16).decode()})),
        ("OGK_DATA_KEYS", "not-json"),
        ("OGK_ACTIVE_DATA_KEY_ID", "missing-id"),
        ("OGK_POLICY_SIGNING_KEY", "-----BEGIN PRIVATE KEY-----\nnope\n-----END PRIVATE KEY-----"),
        ("OGK_ENV", "staging"),
    ],
)
def test_malformed_values_are_refused(tmp_path: Path, name: str, value: str) -> None:
    with pytest.raises(ConfigError):
        load_settings(valid_env(tmp_path, **{name: value}))


def test_config_error_never_contains_secret_values(tmp_path: Path) -> None:
    secret = base64.b64encode(b"s" * 31).decode()  # wrong length -> error
    with pytest.raises(ConfigError) as exc:
        load_settings(valid_env(tmp_path, OGK_INDEX_KEY=secret))
    assert secret not in str(exc.value)


def test_production_without_tls_material_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="TLS"):
        load_settings(valid_env(tmp_path, OGK_ENV="production"))


def test_production_with_missing_tls_files_is_refused(tmp_path: Path) -> None:
    env = valid_env(
        tmp_path,
        OGK_ENV="production",
        OGK_TLS_CERT=str(tmp_path / "missing.crt"),
        OGK_TLS_KEY=str(tmp_path / "missing.key"),
    )
    with pytest.raises(ConfigError, match="TLS"):
        load_settings(env)


def test_comma_separated_lists_and_worker_value(tmp_path: Path) -> None:
    settings = load_settings(
        valid_env(tmp_path, OGK_TRUSTED_PROXIES="10.0.0.1, 10.0.0.2", OGK_WORKERS="2")
    )
    assert settings.trusted_proxies == ["10.0.0.1", "10.0.0.2"]
    # The worker value is stored as given; the single-instance guard refuses it (T042).
    assert settings.workers == 2


def test_settings_repr_hides_secrets(tmp_path: Path) -> None:
    settings: Any = load_settings(valid_env(tmp_path))
    text = repr(settings) + str(settings)
    assert _key() not in text
    assert "BEGIN PRIVATE KEY" not in text
    assert isinstance(settings, Settings)


def test_explicit_mapping_ignores_dotenv_and_process_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Ambient sources must never fill a gap in an explicitly supplied mapping.
    env = valid_env(tmp_path)
    (tmp_path / ".env").write_text(f"OGK_INDEX_KEY={_key()}\nOGK_LOG_LEVEL=DEBUG\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OGK_BIND_PORT", "9999")
    settings = load_settings(env)
    assert (settings.log_level, settings.bind_port) == ("INFO", 8443)
    del env["OGK_INDEX_KEY"]
    with pytest.raises(ConfigError):
        load_settings(env)


@pytest.mark.parametrize("name", ["OGK_TLS_CERT", "OGK_TLS_KEY", "OGK_DATABASE_PATH"])
def test_blank_optional_paths_mean_unset(tmp_path: Path, name: str) -> None:
    # .env.example ships these blank; a blank value must not become the path ".".
    settings = load_settings(valid_env(tmp_path, **{name: ""}))
    assert (settings.tls_cert, settings.tls_key, settings.database_path) == (None, None, None)


# --- OGK_CONSENT_TEXT_VERSION (T295; FR-016a, US2.26) ------------------------------------------
@pytest.mark.req("FR-016a")
@pytest.mark.parametrize("version", ["v1", "v2", "v1.2", "v10.03"])
def test_the_consent_text_version_is_loaded(tmp_path: Path, version: str) -> None:
    settings = load_settings(valid_env(tmp_path, OGK_CONSENT_TEXT_VERSION=version))
    assert settings.consent_text_version == version


@pytest.mark.req("FR-016a")
@pytest.mark.parametrize("environment", ["development", "testing"])
def test_a_missing_consent_text_version_is_refused(tmp_path: Path, environment: str) -> None:
    env = valid_env(tmp_path, OGK_ENV=environment)
    del env["OGK_CONSENT_TEXT_VERSION"]
    with pytest.raises(ConfigError, match="OGK_CONSENT_TEXT_VERSION"):
        load_settings(env)


@pytest.mark.req("FR-016a")
@pytest.mark.parametrize(
    "value",
    ["", "1", "v", "V1", "v1.", "v1.2.3", "v1-MARKER7", " v1", "version1", "v1.x"],
    ids=[
        "blank",
        "no-v",
        "v-only",
        "capital",
        "dot-end",
        "three-parts",
        "suffix",
        "space",
        "word",
        "letter",
    ],
)
def test_a_malformed_consent_text_version_is_named_but_not_repeated(
    tmp_path: Path, value: str
) -> None:
    with pytest.raises(ConfigError, match="OGK_CONSENT_TEXT_VERSION") as exc:
        load_settings(valid_env(tmp_path, OGK_CONSENT_TEXT_VERSION=value))
    assert "MARKER7" not in str(exc.value)  # the value itself is never repeated
