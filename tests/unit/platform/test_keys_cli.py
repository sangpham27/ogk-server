"""`ogk keys generate` (T029; research R-36; NFR-003)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ogk.platform.config import load_settings
from ogk.platform.security.keys_cli import KeysCliError, generate_dev_keys, write_env_file

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-003")]


def test_generated_keys_pass_settings_validation(tmp_path: Path) -> None:
    values = generate_dev_keys()
    assert set(values) == {
        "OGK_DATA_KEYS",
        "OGK_ACTIVE_DATA_KEY_ID",
        "OGK_INDEX_KEY",
        "OGK_POLICY_SIGNING_KEY",
        "OGK_POLICY_SIGNING_KEY_ID",
    }
    settings = load_settings(
        {
            "OGK_ENV": "development",
            "OGK_DATA_DIR": str(tmp_path),
            "OGK_CONSENT_TEXT_VERSION": "v1",  # a setting, not key material
            **values,
        }
    )
    assert settings.active_data_key_id in settings.data_key_bytes()
    assert generate_dev_keys()["OGK_INDEX_KEY"] != values["OGK_INDEX_KEY"]


def test_writes_into_env_file_and_keeps_other_lines(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("OGK_ENV=development\nOGK_DATA_DIR=./data\n", encoding="utf-8")
    write_env_file(env, environment="development")
    text = env.read_text(encoding="utf-8")
    assert "OGK_ENV=development" in text
    assert "OGK_INDEX_KEY=" in text
    loaded = {line.split("=", 1)[0] for line in text.splitlines() if "=" in line}
    assert "OGK_POLICY_SIGNING_KEY" in loaded


def test_never_overwrites_without_force(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    write_env_file(env, environment="development")
    before = env.read_text(encoding="utf-8")
    with pytest.raises(KeysCliError, match="--force"):
        write_env_file(env, environment="development")
    assert env.read_text(encoding="utf-8") == before
    write_env_file(env, environment="development", force=True)
    assert env.read_text(encoding="utf-8") != before


def test_refuses_production(tmp_path: Path) -> None:
    with pytest.raises(KeysCliError, match="production"):
        write_env_file(tmp_path / ".env", environment="production")


def test_works_on_a_fresh_copy_of_env_example(tmp_path: Path) -> None:
    # README setup: copy .env.example, then generate. Placeholders are not "existing keys".
    env = tmp_path / ".env"
    shutil.copyfile(Path(__file__).resolve().parents[3] / ".env.example", env)
    write_env_file(env, environment="development")
    assert "<" not in env.read_text(encoding="utf-8").split("OGK_DATA_KEYS=", 1)[1]


@pytest.mark.parametrize("secret", ["OGK_DATA_KEYS", "OGK_INDEX_KEY", "OGK_POLICY_SIGNING_KEY"])
def test_any_real_secret_blocks_overwrite(tmp_path: Path, secret: str) -> None:
    env = tmp_path / ".env"
    env.write_text(f'{secret}="real-value"\n', encoding="utf-8")
    with pytest.raises(KeysCliError, match="--force"):
        write_env_file(env, environment="development")
