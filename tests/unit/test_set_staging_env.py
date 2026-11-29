"""The staging environment uploader: validates first and never exposes secrets (research R-38)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from scripts.set_staging_env import (
    SECRET_NAMES,
    CliResult,
    StagingEnvError,
    apply,
    child_environment,
    describe,
    main,
    plan,
)

from ogk.platform.config import load_settings
from ogk.platform.security.keys_cli import write_env_file

pytestmark = [pytest.mark.unit, pytest.mark.req("NFR-003", "NFR-005")]

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    target = tmp_path / ".env.staging"
    text = (ROOT / ".env.staging.example").read_text(encoding="utf-8")
    text = text.replace("your-app.fastapicloud.dev", "ogk-staging.example.test")
    target.write_text(text, encoding="utf-8")
    write_env_file(target, environment="staging")
    return target


class FakeCli:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], bytes]] = []

    def __call__(self, arguments: Sequence[str], stdin: bytes) -> CliResult:
        self.calls.append((list(arguments), stdin))
        data = {"app_id": "a", "name": arguments[0], "is_secret": "--secret" in arguments}
        return CliResult(0, json.dumps({"data": data}), "")


def test_every_value_goes_through_stdin_and_secrets_are_flagged(env_file: Path) -> None:
    cli = FakeCli()
    apply(plan(env_file), cli, echo=lambda _line: None)
    assert cli.calls
    for arguments, stdin in cli.calls:
        name = arguments[0]
        assert "--value-stdin" in arguments
        assert "--no-redeploy" in arguments
        assert ("--secret" in arguments) == (name in SECRET_NAMES)
        assert stdin.decode() not in arguments  # values never appear on a command line
        assert not stdin.startswith(b"\xef\xbb\xbf")
        assert b"\n" not in stdin
    names = {arguments[0] for arguments, _ in cli.calls}
    assert names >= SECRET_NAMES
    assert "OGK_TLS_CERT" not in names  # blank values are not uploaded
    assert "OGK_CORS_ORIGINS" not in names


def test_uploaded_values_load_as_the_same_staging_settings(env_file: Path) -> None:
    cli = FakeCli()
    apply(plan(env_file), cli, echo=lambda _line: None)
    uploaded = {arguments[0]: stdin.decode() for arguments, stdin in cli.calls}
    settings = load_settings(uploaded)
    assert settings.env == "staging"
    assert "BEGIN PRIVATE KEY" in settings.policy_signing_key.get_secret_value()


def test_output_never_contains_secret_values(env_file: Path) -> None:
    lines: list[str] = []
    items = plan(env_file)
    apply(items, FakeCli(), echo=lines.append)
    printed = "\n".join(lines) + repr(items)
    for item in items:
        if item.name in SECRET_NAMES:
            assert item.value not in printed


def test_invalid_configuration_uploads_nothing(env_file: Path) -> None:
    env_file.write_text(
        env_file.read_text(encoding="utf-8").replace("ogk-staging.example.test", "*"), "utf-8"
    )
    with pytest.raises(StagingEnvError, match="ALLOWED_HOSTS"):
        plan(env_file)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("OGK_ENV=staging", "OGK_ENV=production", "staging"),
        ("your-never-matches", "x", "your-app"),
    ],
    ids=["not-staging", "template-hostname"],
)
def test_refuses_non_staging_or_unedited_templates(
    env_file: Path, old: str, new: str, message: str
) -> None:
    text = env_file.read_text(encoding="utf-8")
    if message == "your-app":
        text = text.replace("ogk-staging.example.test", "your-app.fastapicloud.dev")
    else:
        text = text.replace(old, new)
    env_file.write_text(text, "utf-8")
    with pytest.raises(StagingEnvError, match=message):
        plan(env_file)


def test_cli_failure_stops_the_upload(env_file: Path) -> None:
    calls: list[str] = []

    def failing(arguments: Sequence[str], stdin: bytes) -> CliResult:
        calls.append(arguments[0])
        return CliResult(1, "", "boom")

    with pytest.raises(StagingEnvError):
        apply(plan(env_file), failing, echo=lambda _line: None)
    assert len(calls) == 1


def test_cli_error_output_is_never_shown(env_file: Path) -> None:
    items = plan(env_file)
    secret = next(i for i in items if i.name == "OGK_INDEX_KEY")

    def leaking(arguments: Sequence[str], stdin: bytes) -> CliResult:
        if arguments[0] != "OGK_INDEX_KEY":
            return FakeCli()(arguments, stdin)
        # A server validation error that echoes the submitted value.
        body = {"error": {"code": "invalid_input", "message": f"bad value {stdin.decode()}"}}
        return CliResult(1, json.dumps(body), f"debug: {stdin.decode()}")

    lines: list[str] = []
    with pytest.raises(StagingEnvError) as error:
        apply(items, leaking, echo=lines.append)
    shown = str(error.value) + "\n".join(lines)
    assert "OGK_INDEX_KEY" in shown
    assert "invalid_input" in shown  # the machine code is safe and useful
    assert secret.value not in shown


def test_unrecognized_error_codes_are_not_echoed(env_file: Path) -> None:
    def odd(arguments: Sequence[str], stdin: bytes) -> CliResult:
        return CliResult(1, json.dumps({"error": {"code": stdin.decode()}}), "")

    items = [i for i in plan(env_file) if i.name == "OGK_INDEX_KEY"]
    with pytest.raises(StagingEnvError) as error:
        apply(items, odd, echo=lambda _line: None)
    assert items[0].value not in str(error.value)


@pytest.mark.parametrize("stdout", ['{"data": {"is_secret": false}}', "not json", "{}"])
def test_secret_must_be_confirmed_as_stored_secret(env_file: Path, stdout: str) -> None:
    items = [i for i in plan(env_file) if i.name == "OGK_INDEX_KEY"]
    with pytest.raises(StagingEnvError, match="OGK_INDEX_KEY"):
        apply(items, lambda _a, _s: CliResult(0, stdout, ""), echo=lambda _line: None)


def test_cli_child_environment_disables_debug_and_local_variable_dumps() -> None:
    env = child_environment({"FASTAPI_CLOUD_DEBUG": "1", "PATH": "x"})
    assert "FASTAPI_CLOUD_DEBUG" not in env
    assert env["TYPER_STANDARD_TRACEBACK"] == "1"
    assert env["PATH"] == "x"


def test_misspelled_setting_names_are_refused(env_file: Path) -> None:
    with env_file.open("a", encoding="utf-8") as handle:
        handle.write("OGK_ALLOWED_HOST=x.example.test\n")
    with pytest.raises(StagingEnvError, match="OGK_ALLOWED_HOST"):
        plan(env_file)


def test_values_are_not_interpolated_from_the_shell(
    env_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STAGE_DIR", "/should/not/appear")
    text = env_file.read_text(encoding="utf-8")
    env_file.write_text(text.replace("/tmp/ogk-staging", "/tmp/${STAGE_DIR}"), "utf-8")  # noqa: S108
    values = {i.name: i.value for i in plan(env_file)}
    assert values["OGK_DATA_DIR"] == "/tmp/${STAGE_DIR}"  # noqa: S108


@pytest.mark.parametrize("other", [".env", ".env.production"])
@pytest.mark.parametrize("shared", ["OGK_DATA_KEYS", "OGK_INDEX_KEY", "OGK_POLICY_SIGNING_KEY"])
def test_secrets_reused_from_another_environment_are_refused(
    env_file: Path, other: str, shared: str
) -> None:
    staging = {i.name: i.value for i in plan(env_file)}
    value = staging[shared]
    if shared == "OGK_DATA_KEYS":  # same key bytes under a different id
        value = json.dumps({"k1": next(iter(json.loads(value).values()))})
    (env_file.parent / other).write_text(f"{shared}='{value}'\n", encoding="utf-8")
    with pytest.raises(StagingEnvError) as error:
        plan(env_file)
    assert other in str(error.value)
    assert staging[shared] not in str(error.value)


def test_dry_run_shows_plain_values_and_redacts_secrets(env_file: Path) -> None:
    items = plan(env_file)
    text = "\n".join(describe(items))
    assert "OGK_ENV = staging" in text
    assert "OGK_ALLOWED_HOSTS = ogk-staging.example.test" in text
    for item in items:
        if item.name in SECRET_NAMES:
            assert f"{item.name} = <secret, redacted>" in text
            assert item.value[:16] not in text


def test_apply_requires_an_explicit_target_app(
    env_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--env-file", str(env_file), "--apply"]) == 1
    assert "--app-id" in capsys.readouterr().err


def test_app_id_is_passed_to_every_call(env_file: Path) -> None:
    cli = FakeCli()
    apply(plan(env_file), cli, echo=lambda _line: None, app_id="app-123")
    assert all(a[a.index("--app-id") + 1] == "app-123" and "--json" in a for a, _ in cli.calls)


def test_template_keeps_api_docs_disabled(env_file: Path) -> None:
    assert {i.name: i.value for i in plan(env_file)}["OGK_EXPOSE_DOCS"] == "false"
