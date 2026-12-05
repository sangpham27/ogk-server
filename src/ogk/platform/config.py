"""Application settings, validated once at startup (Constitution XV; research R-12, R-13)."""

from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Literal

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_pem_private_key,
)
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

Environment = Literal["development", "testing", "staging", "production"]
# What a process may compose: everything, or the health endpoints and nothing else (T257).
ExposureProfile = Literal["health_only", "full"]
DeploymentMode = Literal["local", "self_hosted", "cloud"]
TlsMode = Literal["direct", "managed"]
KEY_BYTES = 32  # AES-256 and HMAC-SHA256 key length
# Key ids label the environment a secret belongs to, so secrets cannot be copied across by
# accident. This is a naming guard: it cannot prove that two keys differ.
STAGING_KEY_PREFIX = "stg-"
NON_PRODUCTION_KEY_PREFIXES = (STAGING_KEY_PREFIX, "test-")
# Public half of the Contract Pack signing key. Its private seed is public, so anyone can forge
# signatures with it: it must never sign policies in a reachable environment.
CONTRACT_PACK_TEST_PUBLIC_KEY_B64 = "MYHAOrzhtxIdtoXrgZIhKBHojt9s8dfrefLQuAETfzM="
HOSTNAME_PATTERN = re.compile(r"(?!-)[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*")
# The consent text a parent acknowledges before a pairing code is issued (FR-016a, US2.26).
CONSENT_TEXT_VERSION_PATTERN = re.compile(r"v[0-9]+(\.[0-9]+)?")
ORIGIN_PATTERN = re.compile(r"https?://([A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(:\d{1,5})?")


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
    deployment_mode: DeploymentMode | None = None
    tls_mode: TlsMode | None = None
    data_dir: Path = Path("./data")
    database_path: Path | None = None
    bind_host: str = "127.0.0.1"
    bind_port: int = Field(default=8443, ge=1, le=65535)
    tls_cert: Path | None = None
    tls_key: Path | None = None
    trusted_proxies: Annotated[list[str], NoDecode] = Field(default_factory=list)
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)
    expose_docs: bool = False
    workers: int = 1
    ws_auth_frame: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    data_keys: SecretStr
    active_data_key_id: str
    index_key: SecretStr
    policy_signing_key: SecretStr
    policy_signing_key_id: str = "k1"
    # Required wherever pairing codes can be issued (every profile but health-only staging).
    consent_text_version: str | None = None

    @field_validator(
        "database_path", "tls_cert", "tls_key", "deployment_mode", "tls_mode", mode="before"
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("trusted_proxies", "cors_origins", "allowed_hosts", mode="before")
    @classmethod
    def _csv(cls, value: object) -> object:
        return _split_csv(value)

    @field_validator("trusted_proxies")
    @classmethod
    def _check_proxies(cls, value: list[str]) -> list[str]:
        for entry in value:
            try:
                ipaddress.ip_address(entry)
            except ValueError:
                raise ValueError(
                    "OGK_TRUSTED_PROXIES entries must be single IP addresses (no wildcard or range)"
                ) from None
        return value

    @field_validator("cors_origins")
    @classmethod
    def _check_origins(cls, value: list[str]) -> list[str]:
        # Credentialed requests are allowed, so every origin must be named exactly.
        if not all(ORIGIN_PATTERN.fullmatch(origin) for origin in value):
            raise ValueError(
                "OGK_CORS_ORIGINS entries must be exact origins; wildcards are refused"
            )
        return value

    @field_validator("allowed_hosts")
    @classmethod
    def _check_hosts(cls, value: list[str]) -> list[str]:
        if not all(HOSTNAME_PATTERN.fullmatch(host) for host in value):
            raise ValueError("OGK_ALLOWED_HOSTS entries must be exact hostnames, without a port")
        return [host.lower() for host in value]

    @field_validator("policy_signing_key", mode="before")
    @classmethod
    def _one_line_pem(cls, value: object) -> object:
        # Some secret stores accept one line only: allow a PEM written with literal "\n".
        if isinstance(value, str) and "\n" not in value and "\\n" in value:
            return value.replace("\\n", "\n")
        return value

    @field_validator("consent_text_version")
    @classmethod
    def _check_consent_text_version(cls, value: str | None) -> str | None:
        if value is not None and not CONSENT_TEXT_VERSION_PATTERN.fullmatch(value):
            raise ValueError("OGK_CONSENT_TEXT_VERSION must look like v1 or v1.2")
        return value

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
        if self.env == "staging":
            self._check_staging()
        else:
            self._check_not_managed()
        if self.env in ("staging", "production"):
            self._check_reachable_environment()
        if self.env == "production":
            if self.tls_cert is None or self.tls_key is None:
                raise ValueError("production requires TLS material (OGK_TLS_CERT and OGK_TLS_KEY)")
            if not self.tls_cert.is_file() or not self.tls_key.is_file():
                raise ValueError("production TLS files (OGK_TLS_CERT / OGK_TLS_KEY) do not exist")
        if self.exposure_profile == "full" and self.consent_text_version is None:
            raise ValueError(
                "OGK_CONSENT_TEXT_VERSION is required: the consent text version parents acknowledge"
            )
        return self

    def _all_key_ids(self) -> list[str]:
        return [*self.data_key_bytes(), self.policy_signing_key_id]

    def _check_staging(self) -> None:
        """Staging runs only as a managed-cloud deployment, with everything stated explicitly."""
        if self.deployment_mode != "cloud" or self.tls_mode != "managed":
            raise ValueError("staging requires OGK_DEPLOYMENT_MODE=cloud and OGK_TLS_MODE=managed")
        if not self.allowed_hosts:
            raise ValueError("staging requires OGK_ALLOWED_HOSTS (the public hostname)")
        if self.workers != 1:
            raise ValueError("staging requires OGK_WORKERS=1")
        if self.tls_cert is not None or self.tls_key is not None:
            raise ValueError(
                "staging uses managed TLS: OGK_TLS_CERT/OGK_TLS_KEY would be unused, so unset them"
            )
        if not all(key_id.startswith(STAGING_KEY_PREFIX) for key_id in self._all_key_ids()):
            raise ValueError(
                f"staging key ids must all start with '{STAGING_KEY_PREFIX}' (separate secrets)"
            )

    def _check_not_managed(self) -> None:
        if self.tls_mode == "managed":
            raise ValueError("OGK_TLS_MODE=managed is allowed only when OGK_ENV=staging")
        if self.deployment_mode == "cloud":
            raise ValueError("OGK_DEPLOYMENT_MODE=cloud is allowed only when OGK_ENV=staging")
        if self.env != "production":
            return
        if self.deployment_mode == "local":
            raise ValueError("production cannot use OGK_DEPLOYMENT_MODE=local")
        if any(k.startswith(NON_PRODUCTION_KEY_PREFIXES) for k in self._all_key_ids()):
            raise ValueError("production refuses key ids labelled for staging or test")

    def _check_reachable_environment(self) -> None:
        if any(not origin.startswith("https://") for origin in self.cors_origins):
            raise ValueError(f"{self.env} CORS origins must use https")
        pem = self.policy_signing_key.get_secret_value().encode()
        public = load_pem_private_key(pem, password=None).public_key()
        assert isinstance(public, Ed25519PublicKey)
        raw = public.public_bytes(Encoding.Raw, PublicFormat.Raw)
        if base64.b64encode(raw).decode() == CONTRACT_PACK_TEST_PUBLIC_KEY_B64:
            raise ValueError("the public Contract Pack test signing key is refused here")

    @property
    def exposure_profile(self) -> ExposureProfile:
        """Derived from the validated environment only: no setting selects or widens it."""
        return "health_only" if self.env == "staging" else "full"

    @property
    def uses_managed_tls(self) -> bool:
        """TLS terminates at the platform edge. True only for validated staging settings."""
        return self.env == "staging" and self.tls_mode == "managed"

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
        # Errors name an entry by its position: key material pasted as the name must not be
        # printed by a refused startup.
        return {
            str(name): _b64_key(str(value), f"OGK_DATA_KEYS entry {position}")
            for position, (name, value) in enumerate(parsed.items(), start=1)
        }

    def index_key_bytes(self) -> bytes:
        return _b64_key(self.index_key.get_secret_value(), "OGK_INDEX_KEY")


class _ExplicitSettings(Settings):
    """Settings built only from the given values: no process environment, no ``.env`` file."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],  # noqa: ARG003 - pydantic hook
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,  # noqa: ARG003 - pydantic hook
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003 - pydantic hook
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003 - pydantic hook
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Load and validate settings from ``environ`` (or the process environment).

    Raises ``ConfigError`` with the names of the failing settings only.
    """
    try:
        if environ is None:
            return Settings()  # type: ignore[call-arg]  # values come from the environment
        values = {k[len("OGK_") :].lower(): v for k, v in environ.items() if k.startswith("OGK_")}
        return _ExplicitSettings.model_validate(values)
    except ValidationError as exc:
        problems = []
        for err in exc.errors(include_input=False, include_url=False):
            loc = ".".join(str(p) for p in err["loc"]) or "settings"
            problems.append(f"{loc}: {err['msg']}")
        raise ConfigError("invalid configuration: " + "; ".join(problems)) from None
