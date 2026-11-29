"""Output produced while startup is refused never repeats configuration values (T257; LOG-4).

Covers everything printed before logging is configured, on the CLI and ASGI paths. Every value
used here is synthetic.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ogk.platform.config import ConfigError, load_settings
from ogk.platform.security.keys_cli import generate_dev_keys

pytestmark = [pytest.mark.integration, pytest.mark.privacy, pytest.mark.req("NFR-005")]

MARK = "SYNTH257"
# What an operator might paste into the wrong place: it looks like key material.
PASTED = f"{MARK}" + base64.b64encode(b"s" * 32).decode()
SHORT = base64.b64encode(f"{MARK}-short".encode()).decode()
GOOD = base64.b64encode(b"k" * 32).decode()


def staging(**override: str) -> dict[str, str]:
    keys = generate_dev_keys(key_prefix="stg-")
    values = {
        "OGK_ENV": "staging",
        "OGK_DEPLOYMENT_MODE": "cloud",
        "OGK_TLS_MODE": "managed",
        "OGK_ALLOWED_HOSTS": "ogk-staging.example.test",
        **keys,
    }
    return values | override


# (settings, text the diagnostic must contain)
BAD_DATA_KEYS = {
    "name-pasted-bad-base64": (json.dumps({PASTED: f"{MARK}!!"}), "entry 1 must be base64"),
    "name-pasted-wrong-length": (json.dumps({PASTED: SHORT}), "entry 1 must decode to 32 bytes"),
    "second-entry": (json.dumps({"stg-k1": GOOD, PASTED: "!"}), "entry 2 must be base64"),
    "name-and-value-swapped": (json.dumps({GOOD: PASTED}), "entry 1 must"),
    "value-not-a-string": (json.dumps({PASTED: {MARK: MARK}}), "entry 1 must"),
    "not-json": (f"{{{PASTED}", "OGK_DATA_KEYS must be a JSON object"),
    "a-list": (json.dumps([PASTED]), "OGK_DATA_KEYS must be a non-empty JSON object"),
}


@pytest.mark.parametrize(("raw", "diagnostic"), BAD_DATA_KEYS.values(), ids=BAD_DATA_KEYS.keys())
def test_invalid_data_keys_are_diagnosed_without_their_contents(raw: str, diagnostic: str) -> None:
    with pytest.raises(ConfigError) as refused:
        load_settings(staging(OGK_DATA_KEYS=raw))
    message = str(refused.value)
    assert diagnostic in message
    assert MARK not in message
    assert GOOD not in message
    assert PASTED not in message


OTHER_BAD_SETTINGS = [
    ("OGK_INDEX_KEY", f"{MARK}!!"),
    ("OGK_POLICY_SIGNING_KEY", f"-----BEGIN PRIVATE KEY-----\n{MARK}\n-----END PRIVATE KEY-----"),
    ("OGK_ACTIVE_DATA_KEY_ID", MARK),
    ("OGK_POLICY_SIGNING_KEY_ID", MARK),
    ("OGK_ENV", MARK),
    ("OGK_LOG_LEVEL", MARK),
    ("OGK_BIND_PORT", MARK),
    ("OGK_WORKERS", MARK),
    ("OGK_EXPOSE_DOCS", MARK),
    ("OGK_DEPLOYMENT_MODE", MARK),
    ("OGK_TLS_MODE", MARK),
    ("OGK_ALLOWED_HOSTS", f"{MARK}:443"),
    ("OGK_TRUSTED_PROXIES", f"{MARK},203.0.113.7"),
    ("OGK_CORS_ORIGINS", f"http://{MARK}.example.test"),
    ("OGK_TLS_CERT", f"/etc/{MARK}.pem"),
]


@pytest.mark.parametrize(
    ("name", "value"), OTHER_BAD_SETTINGS, ids=[n for n, _ in OTHER_BAD_SETTINGS]
)
def test_no_refused_setting_is_repeated(name: str, value: str) -> None:
    with pytest.raises(ConfigError) as refused:
        load_settings(staging(**{name: value}))
    message = str(refused.value).lower()
    assert MARK.lower() not in message
    assert "203.0.113.7" not in message
    assert message.startswith("invalid configuration: ")


# --- Real processes: everything they print, from the first byte -------------------------------


def run(command: list[str], tmp_path: Path, environment: dict[str, str]) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("OGK_")}
    env.pop("WEB_CONCURRENCY", None)
    env |= environment | {"OGK_DATA_DIR": str(tmp_path / "data"), "PYTHONUTF8": "1"}
    done = subprocess.run(  # noqa: S603 - fixed command; the cwd holds no developer .env
        [sys.executable, *command],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    return done.returncode, done.stdout + done.stderr


CLI = ["-m", "ogk.cli"]
ASGI = ["-m", "uvicorn", "ogk.asgi:app", "--host", "127.0.0.1", "--port", "0"]
PATHS = {
    "cli-serve": [*CLI, "serve"],
    "cli-maintenance": [*CLI, "maintenance", "run", "retention"],
    "asgi": ASGI,
}


@pytest.mark.parametrize("command", PATHS.values(), ids=PATHS.keys())
@pytest.mark.parametrize("case", ["name-pasted-bad-base64", "name-pasted-wrong-length", "not-json"])
def test_startup_refusal_output_names_the_problem_but_no_value(
    tmp_path: Path, command: list[str], case: str
) -> None:
    raw, diagnostic = BAD_DATA_KEYS[case]
    code, output = run(command, tmp_path, staging(OGK_DATA_KEYS=raw))
    assert code != 0
    assert diagnostic in output
    for forbidden in (MARK, PASTED, SHORT):
        assert forbidden not in output
    assert "input_value" not in output


@pytest.mark.parametrize("command", [PATHS["cli-serve"], ASGI], ids=["cli-serve", "asgi"])
def test_other_secrets_are_absent_from_early_startup_output(
    tmp_path: Path, command: list[str]
) -> None:
    values = staging(OGK_INDEX_KEY=f"{MARK}!!", OGK_POLICY_SIGNING_KEY=f"{MARK}-not-a-key")
    values["FORWARDED_ALLOW_IPS"] = "*"
    code, output = run(command, tmp_path, values)
    assert code != 0
    assert "OGK_INDEX_KEY" in output
    assert MARK not in output
    for name in ("OGK_DATA_KEYS", "OGK_INDEX_KEY", "OGK_POLICY_SIGNING_KEY"):
        for line in values[name].splitlines():
            if len(line) > 12 and "PRIVATE KEY" not in line:
                assert line not in output


def test_an_undecodable_env_file_is_not_printed(tmp_path: Path) -> None:
    # An error raised while settings are read is not a validation error.
    (tmp_path / ".env").write_bytes(f"OGK_INDEX_KEY={MARK}".encode() + b"\xff\xfe\n")
    code, output = run(PATHS["cli-serve"], tmp_path, {})
    assert code != 0
    assert MARK not in output


def test_an_incompatible_staging_database_is_diagnosed_without_its_contents(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "ogk.sqlite3").write_bytes(f"{MARK} not a database ".encode() * 50)
    probe = (
        "from fastapi.testclient import TestClient\n"
        "from ogk.asgi import app\n"
        "with TestClient(app, base_url='https://ogk-staging.example.test'):\n    pass\n"
    )
    code, output = run(["-c", probe], tmp_path, staging())
    assert code != 0
    assert MARK not in output
