"""Set FastAPI Cloud **staging** environment variables from a local ``.env.staging`` file.

Why a script: Windows PowerShell 5.1 prefixes piped text with a byte-order mark, which corrupts
secrets. Here every value reaches the CLI through stdin as exact bytes, never as a command-line
argument.

Safety rules:

- The whole file is validated with the application's settings rules before anything is sent.
- Secrets that also appear in a neighbouring ``.env`` or ``.env.production`` are refused. Those
  files are compared in memory; nothing from them is printed or sent.
- Secret values are never printed. CLI output is captured and discarded, because a server error
  can echo a submitted value; only the variable name and a known error code are reported.
- Sending needs ``--apply`` and an explicit ``--app-id``.

Usage (from the repository root):
    python -m scripts.set_staging_env                              # dry run
    python -m scripts.set_staging_env --apply --app-id <APP-ID>    # set them (no redeploy)
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

from ogk.platform.config import ConfigError, Settings, load_settings

SECRET_NAMES = frozenset({"OGK_DATA_KEYS", "OGK_INDEX_KEY", "OGK_POLICY_SIGNING_KEY"})
KNOWN_NAMES = frozenset(f"OGK_{name.upper()}" for name in Settings.model_fields)
OTHER_ENV_FILES = (".env", ".env.production")
TEMPLATE_HOST = "your-app."
# fastapi-cloud-cli's error codes. Anything else is not echoed.
CLI_ERROR_CODES = frozenset(
    {
        "already_linked",
        "api_error",
        "cancelled",
        "dependency_missing",
        "invalid_token",
        "invalid_input",
        "missing_required_input",
        "network_error",
        "not_found",
        "not_linked",
        "not_logged_in",
        "permission_denied",
        "timeout",
    }
)


class StagingEnvError(Exception):
    """Messages name settings only, never their values."""


@dataclass(frozen=True)
class Variable:
    name: str
    value: str = field(repr=False)


@dataclass(frozen=True)
class CliResult:
    returncode: int
    stdout: str = field(repr=False)
    stderr: str = field(repr=False)


Runner = Callable[[Sequence[str], bytes], CliResult]


def _read(env_file: Path) -> dict[str, str]:
    # No interpolation: `${...}` must never pull values from this shell into the upload.
    parsed = dotenv_values(env_file, interpolate=False)
    return {name: value for name, value in parsed.items() if name.startswith("OGK_") and value}


def _key_bytes(encoded: object) -> bytes | None:
    try:
        return base64.b64decode(str(encoded).strip(), validate=True) or None
    except (binascii.Error, ValueError):
        return None  # a placeholder or malformed value cannot be a reused key


def _secret_material(values: Mapping[str, str]) -> set[bytes]:
    """Comparable key material, independent of key ids, quoting, and PEM line endings."""
    found: set[bytes] = set()
    try:
        data_keys = json.loads(values.get("OGK_DATA_KEYS", "{}"))
    except json.JSONDecodeError:
        data_keys = {}
    if isinstance(data_keys, dict):
        found.update(k for k in map(_key_bytes, data_keys.values()) if k)
    if index_key := _key_bytes(values.get("OGK_INDEX_KEY", "")):
        found.add(index_key)
    pem = values.get("OGK_POLICY_SIGNING_KEY", "").replace("\\n", "\n")
    body = "".join(line.strip() for line in pem.splitlines() if "-----" not in line)
    if signing_key := _key_bytes(body):
        found.add(signing_key)
    return found


def _refuse_reused_secrets(values: Mapping[str, str], directory: Path) -> None:
    staging = _secret_material(values)
    for name in OTHER_ENV_FILES:
        other = directory / name
        if other.is_file() and staging & _secret_material(_read(other)):
            raise StagingEnvError(
                f"a staging secret is also used in {name}; generate new staging-only keys"
            )


def plan(env_file: Path) -> list[Variable]:
    """The variables to set, after validating them as a complete staging configuration."""
    if not env_file.is_file():
        raise StagingEnvError(f"{env_file.name} not found")
    values = _read(env_file)
    if unknown := sorted(set(values) - KNOWN_NAMES):
        raise StagingEnvError(f"unknown settings (check the spelling): {', '.join(unknown)}")
    if values.get("OGK_ENV") != "staging":
        raise StagingEnvError("OGK_ENV must be 'staging': this script sets staging only")
    if TEMPLATE_HOST in values.get("OGK_ALLOWED_HOSTS", ""):
        raise StagingEnvError("replace the your-app placeholder in OGK_ALLOWED_HOSTS")
    try:
        load_settings(values)
    except ConfigError as exc:
        names = str(exc).replace("allowed_hosts", "OGK_ALLOWED_HOSTS")
        raise StagingEnvError(names) from None
    _refuse_reused_secrets(values, env_file.parent)
    # One line per value, so no shell or secret store can alter line endings.
    return [
        Variable(n, v.strip().replace("\r\n", "\n").replace("\n", "\\n")) for n, v in values.items()
    ]


def describe(variables: Sequence[Variable]) -> list[str]:
    """Reviewable lines: non-secret values in full, secrets redacted."""
    return [
        f"{v.name} = {'<secret, redacted>' if v.name in SECRET_NAMES else v.value}"
        for v in variables
    ]


def _response(result: CliResult) -> dict[str, object]:
    try:
        body = json.loads(result.stdout)
    except json.JSONDecodeError:
        return {}
    return body if isinstance(body, dict) else {}


def _error_code(result: CliResult) -> str:
    error = _response(result).get("error")
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) and code in CLI_ERROR_CODES else "unrecognized"


def apply(
    variables: Sequence[Variable],
    run: Runner,
    *,
    echo: Callable[[str], None],
    app_id: str | None = None,
) -> None:
    for variable in variables:
        secret = variable.name in SECRET_NAMES
        arguments = [variable.name, "--value-stdin", "--no-redeploy", "--json"]
        if app_id:
            arguments += ["--app-id", app_id]
        if secret:
            arguments.append("--secret")
        result = run(arguments, variable.value.encode("utf-8"))
        if result.returncode != 0:
            raise StagingEnvError(
                f"the CLI failed to set {variable.name} (code: {_error_code(result)}); "
                "nothing further was sent"
            )
        data = _response(result).get("data")
        if not isinstance(data, dict) or data.get("name") != variable.name:
            raise StagingEnvError(f"could not confirm that {variable.name} was set; stopping")
        if secret and data.get("is_secret") is not True:
            raise StagingEnvError(
                f"{variable.name} already existed as a plain variable and was NOT stored as a "
                "secret. Delete it, generate new keys, and run this again"
            )
        echo(f"set {variable.name}{' (secret)' if secret else ''}")


def child_environment(base: Mapping[str, str]) -> dict[str, str]:
    """The CLI must not log API payloads or print local variables in tracebacks."""
    env = {k: v for k, v in base.items() if k != "FASTAPI_CLOUD_DEBUG"}
    env["TYPER_STANDARD_TRACEBACK"] = "1"
    env["PYTHONUTF8"] = "1"
    return env


def _fastapi_cli(arguments: Sequence[str], stdin: bytes) -> CliResult:
    executable = shutil.which("fastapi", path=str(Path(sys.executable).parent))
    if executable is None:
        raise StagingEnvError("the fastapi CLI is not installed in this environment")
    command = [executable, "cloud", "env", "set", *arguments]
    try:
        done = subprocess.run(  # noqa: S603 - fixed program; arguments carry no values
            command,
            input=stdin,
            capture_output=True,
            env=child_environment(os.environ),
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise StagingEnvError(f"timed out while setting {arguments[0]}") from None
    return CliResult(
        done.returncode, done.stdout.decode(errors="replace"), done.stderr.decode(errors="replace")
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env.staging")
    parser.add_argument("--apply", action="store_true", help="send the values to FastAPI Cloud")
    parser.add_argument("--app-id", help="the staging app to configure (required with --apply)")
    args = parser.parse_args(argv)
    try:
        if args.apply and not args.app_id:
            raise StagingEnvError("--apply needs --app-id, so the target app is always explicit")
        variables = plan(Path(args.env_file))
        if not args.apply:
            print("\n".join(describe(variables)))
            print("dry run: nothing was sent.")
            return 0
        apply(variables, _fastapi_cli, echo=print, app_id=args.app_id)
    except StagingEnvError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("done. Variables take effect on the next deployment.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
