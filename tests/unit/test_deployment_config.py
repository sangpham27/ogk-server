"""Deployment files pin container settings that a developer `.env` must not override (R-02)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-001")]

ROOT = Path(__file__).resolve().parents[2]


def test_compose_pins_container_settings_over_env_file() -> None:
    # `environment` wins over `env_file`. Without these, OGK_BIND_HOST=127.0.0.1 copied from
    # .env.example leaves the published port unreachable while the health check still passes.
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    environment = compose["services"]["ogk"]["environment"]
    assert environment["OGK_BIND_HOST"] == "0.0.0.0"  # noqa: S104 - inside the container
    assert str(environment["OGK_BIND_PORT"]) == "8443"
    assert environment["OGK_ENV"] == "production"
    assert environment["OGK_DATA_DIR"] == "/data"
    assert str(environment["OGK_WORKERS"]) == "1"
    # A developer or staging env file must not switch the container to managed TLS.
    assert environment["OGK_DEPLOYMENT_MODE"] == "self_hosted"
    assert environment["OGK_TLS_MODE"] == "direct"
    assert list(compose["services"]) == ["ogk"]
