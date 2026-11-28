"""Application settings, validated once at startup (Constitution XV; research R-12, R-13)."""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

Environment = Literal["development", "testing", "production"]
KEY_BYTES = 32  # AES-256 and HMAC-SHA256 key length


class ConfigError(Exception):
    """Invalid configuration. Messages name the setting but never include its value."""


def _b64_key(value: str, name: str) -> bytes:
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f"{name} must be base64") from None
    if len(raw) != KEY_BYTES:
        raise ValueError(f"{name} must decode to {KEY_BYTES} bytes")
    return raw


def _split_csv(value: object) -> object:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


class Settings(BaseSettings):
    """All ``OGK_*`` settings. Secrets are ``SecretStr`` and never appear in ``repr``."""

    model_config = SettingsConfigDict(
        env_prefix="OGK_", env_file=".env", env_file_encoding="utf-8", extra="ignore", frozen=True
    )

    env: Environment = "development"
    data_dir: Path = Path("./data")
    database_path: Path | None = None
    bind_host: str = "127.0.0.1"
    bind_port: int = Field(default=8443, ge=1, le=65535)
    tls_cert: Path | None = None
    tls_key: Path | None = None
    trusted_proxies: Annotated[list[str], NoDecode] = Field(default_factory=list)
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    expose_docs: bool = False
    workers: int = 1
    ws_auth_frame: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    data_keys: SecretStr
    active_data_key_id: str
    index_key: SecretStr
    policy_signing_key: SecretStr
    policy_signing_key_id: str = "k1"

    @field_validator("trusted_proxies", "cors_origins", mode="before")
    @classmethod
    def _csv(cls, value: object) -> object:
        return _split_csv(value)

    @field_validator("index_key")
    @classmethod
    def _check_index_key(cls, value: SecretStr) -> SecretStr:
        _b64_key(value.get_secret_value(), "OGK_INDEX_KEY")
        return value

    @field_validator("policy_signing_key")
    @classmethod
    def _check_signing_key(cls, value: SecretStr) -> SecretStr:
        try:
            key = load_pem_private_key(value.get_secret_value().encode(), password=None)
        except (ValueError, TypeError):
            raise ValueError("OGK_POLICY_SIGNING_KEY must be a PEM Ed25519 private key") from None
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("OGK_POLICY_SIGNING_KEY must be an Ed25519 key")
        return value

    @model_validator(mode="after")
    def _check_cross_field(self) -> Settings:
        keys = self.data_key_bytes()
        if self.active_data_key_id not in keys:
            raise ValueError("OGK_ACTIVE_DATA_KEY_ID must name a key in OGK_DATA_KEYS")
        if self.env == "production":
            if self.tls_cert is None or self.tls_key is None:
                raise ValueError("production requires TLS material (OGK_TLS_CERT and OGK_TLS_KEY)")
            if not self.tls_cert.is_file() or not self.tls_key.is_file():
                raise ValueError("production TLS files (OGK_TLS_CERT / OGK_TLS_KEY) do not exist")
        return self

    @property
    def database_file(self) -> Path:
        return self.database_path or self.data_dir / "ogk.sqlite3"

    def data_key_bytes(self) -> dict[str, bytes]:
        try:
            parsed = json.loads(self.data_keys.get_secret_value())
        except json.JSONDecodeError:
            raise ValueError("OGK_DATA_KEYS must be a JSON object") from None
        if not isinstance(parsed, dict) or not parsed:
            raise ValueError("OGK_DATA_KEYS must be a non-empty JSON object")
        return {str(k): _b64_key(str(v), f"OGK_DATA_KEYS[{k}]") for k, v in parsed.items()}

    def index_key_bytes(self) -> bytes:
        return _b64_key(self.index_key.get_secret_value(), "OGK_INDEX_KEY")


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Load and validate settings from ``environ`` (or the process environment).

    Raises ``ConfigError`` with the names of the failing settings only.
    """
    try:
        if environ is None:
            return Settings()  # type: ignore[call-arg]  # values come from the environment
        values = {k[len("OGK_") :].lower(): v for k, v in environ.items() if k.startswith("OGK_")}
        return Settings.model_validate(values)
    except ValidationError as exc:
        problems = []
        for err in exc.errors(include_input=False, include_url=False):
            loc = ".".join(str(p) for p in err["loc"]) or "settings"
            problems.append(f"{loc}: {err['msg']}")
        raise ConfigError("invalid configuration: " + "; ".join(problems)) from None
