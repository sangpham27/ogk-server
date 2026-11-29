"""No client address or credential reaches the emitted log stream (NFR-005; Constitution XII).

Every assertion reads what the configured handler actually writes. All data is synthetic:
addresses come from the documentation ranges and secrets are made up.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Iterator
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from ogk.main import create_app
from ogk.platform.config import load_settings
from ogk.platform.logging import configure_logging, sanitize_text
from ogk.platform.security.keys_cli import generate_dev_keys

pytestmark = [pytest.mark.unit, pytest.mark.privacy, pytest.mark.req("NFR-005", "FR-055")]


class Emitted:
    """What reached standard error through the application's logging configuration."""

    def __init__(self, stream: io.StringIO) -> None:
        self.stream = stream

    @property
    def text(self) -> str:
        return self.stream.getvalue()

    @property
    def records(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.text.splitlines()]


@pytest.fixture
def restore_logging() -> Iterator[None]:
    names = ["", *logging.root.manager.loggerDict]
    saved = {}
    for name in names:
        logger = logging.getLogger(name or None)
        saved[name] = (list(logger.handlers), logger.propagate, logger.level, logger.disabled)
    last_resort = logging.lastResort
    yield
    logging.lastResort = last_resort
    for name, (handlers, propagate, level, disabled) in saved.items():
        logger = logging.getLogger(name or None)
        logger.handlers, logger.propagate, logger.disabled = handlers, propagate, disabled
        logger.setLevel(level)


def _only_application_handler() -> None:
    root = logging.getLogger()
    root.handlers = [h for h in root.handlers if type(h).__name__ == "_ApplicationHandler"]


def _configure() -> Emitted:
    stream = io.StringIO()
    with redirect_stderr(stream):
        configure_logging("DEBUG")
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    return Emitted(stream)


@pytest.fixture
def emitted(restore_logging: None) -> Emitted:
    return _configure()


# name -> (text as it might be logged, substrings that must never be emitted)
ADDRESSES = {
    "ipv4": ("203.0.113.7", ["203.0.113.7"]),
    "ipv4-port": ("198.51.100.24:51000", ["198.51.100.24"]),
    "ipv4-lan": ("192.168.1.23:8080", ["192.168.1.23"]),
    "ipv6-compressed": ("2001:db8::1", ["2001:db8"]),
    "ipv6-compressed-port": ("2001:db8::7:51000", ["2001:db8"]),
    "ipv6-expanded": ("2001:0db8:0000:0000:0000:ff00:0042:8329", ["2001:0db8", "ff00:0042"]),
    "ipv6-expanded-port-unbracketed": (
        "2001:db8:aaaa:bbbb:cccc:dddd:eeee:1:0",
        ["2001:db8", "cccc:dddd"],
    ),
    "ipv6-bracket-port": ("[2001:db8::2]:443", ["2001:db8"]),
    "ipv4-mapped": ("::ffff:203.0.113.9", ["203.0.113.9", "::ffff:"]),
    "ipv4-mapped-port": ("[::ffff:198.51.100.9]:0", ["198.51.100.9"]),
    "ipv6-zone": ("fe80::1c2d:3e4f%eth0", ["fe80::1c2d"]),
    "ipv6-zone-url-encoded": ("[fe80::1c2d%25eth0]:80", ["fe80::1c2d"]),
    # Private (unique-local) addresses can be written without a single digit.
    "ipv6-letters-compressed": ("fdab::beef", ["fdab::beef"]),
    "ipv6-letters-full": ("fdab:cdef:abcd:ef:ab:cd:ef:abcd", ["fdab:cdef", "ef:abcd"]),
    "ipv6-letters-bracket-port": ("[fdaa:bbbb::dead]:443", ["fdaa:bbbb", "::dead"]),
    "ipv4-leading-zeros": ("203.000.113.007", ["203.000.113.007", "113.007"]),
}
CONTEXTS = ["{}", "peer {} connected", "client:{} refused", "ip={};", "({}).", 'x "{}" y']


@pytest.mark.parametrize("context", CONTEXTS)
@pytest.mark.parametrize("name", ADDRESSES)
def test_addresses_in_any_message_are_removed(emitted: Emitted, name: str, context: str) -> None:
    address, forbidden = ADDRESSES[name]
    logging.getLogger("thirdparty.lib").warning(context.format(address))
    for fragment in forbidden:
        assert fragment not in emitted.text
    assert "[ip]" in emitted.records[-1]["msg"]


def test_several_addresses_in_one_message_are_all_removed(emitted: Emitted) -> None:
    logging.getLogger("thirdparty.lib").info(
        "via 203.0.113.7, 198.51.100.24:443 and 2001:db8::5 then [2001:db8::6]:80"
    )
    for fragment in ("203.0.113", "198.51.100", "2001:db8"):
        assert fragment not in emitted.text
    assert emitted.records[-1]["msg"].count("[ip]") == 4


def test_an_interface_suffix_does_not_swallow_the_next_address(emitted: Emitted) -> None:
    logging.getLogger("thirdparty.lib").warning(
        "route fe80::1c2d%eth0-2001:db8:aaaa:bbbb:cccc:dddd:eeee:42 down"
    )
    for fragment in ("fe80::1c2d", "2001", "db8:aaaa", "cccc:dddd"):
        assert fragment not in emitted.text
    assert emitted.records[-1]["msg"].count("[ip]") == 2


@pytest.mark.parametrize("suffix", [":", "::", ": refused", ":80:"])
@pytest.mark.parametrize(
    "address",
    [
        "2001:db8:9:8:7::",
        "2001:db8::",
        "2001:db8:aaaa:bbbb:cccc:dddd:eeee:1",
        "2001:db8::7",
        "203.0.113.7",
    ],
)
def test_colons_that_follow_an_address_do_not_hide_it(
    emitted: Emitted, address: str, suffix: str
) -> None:
    logging.getLogger("thirdparty.lib").warning(f"peer={address}{suffix}")
    assert "2001:db8" not in emitted.text
    assert "203.0.113" not in emitted.text
    assert emitted.records[-1]["msg"].startswith("peer=[ip]")


# --- Uvicorn and the websockets library, which share the `uvicorn.error` logger ----------------

CLOUD_FORMAT = "2001:db8:aaaa:bbbb:cccc:dddd:eeee:1:0"  # what uvicorn builds from a forwarded IPv6


@pytest.mark.parametrize("client", [CLOUD_FORMAT, "203.0.113.7:0", "[2001:db8::2]:5", "odd-value"])
@pytest.mark.parametrize(
    ("template", "extra", "expected"),
    [
        ('%s - "WebSocket %s" 403', (), '[client] - "WebSocket /api/v1/device/ws" 403'),
        (
            '%s - "WebSocket %s" [accepted]',
            (),
            '[client] - "WebSocket /api/v1/device/ws" [accepted]',
        ),
        ('%s - "WebSocket %s" %d', (401,), '[client] - "WebSocket /api/v1/device/ws" 401'),
    ],
    ids=["refused", "accepted", "status"],
)
def test_websocket_messages_keep_diagnostics_but_never_the_client(
    emitted: Emitted, client: str, template: str, extra: tuple[int, ...], expected: str
) -> None:
    logging.getLogger("uvicorn.error").info(
        template, client, "/api/v1/device/ws?ticket=SYNTH-TICKET-1", *extra
    )
    assert emitted.records[-1]["msg"] == expected
    assert client not in emitted.text
    assert "SYNTH-TICKET-1" not in emitted.text


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("authorization", "Bearer SYNTHETIC-BEARER-9f2c"),
        ("cookie", "ogk_session=SYNTHETIC-COOKIE-77ab"),
        ("x-forwarded-for", CLOUD_FORMAT),
        ("sec-websocket-protocol", "SYNTHETIC-SUBPROTOCOL-SECRET-1"),
    ],
)
def test_websocket_debug_header_dumps_are_never_rendered(
    emitted: Emitted, name: str, value: str
) -> None:
    logging.getLogger("uvicorn.error").debug("< %s: %s", name, value)
    assert value not in emitted.text
    assert emitted.records[-1]["msg"] == "< %s: %s"


def test_unknown_server_templates_are_not_rendered(emitted: Emitted) -> None:
    logging.getLogger("uvicorn.error").error("new message for %s: %s", "203.0.113.7", "SYNTH-1")
    assert emitted.records[-1]["msg"] == "new message for %s: %s"
    assert "SYNTH-1" not in emitted.text


@pytest.mark.parametrize(
    ("template", "args", "expected"),
    [
        ("Started server process [%d]", (41,), "Started server process [41]"),
        ("Finished server process [%d]", (41,), "Finished server process [41]"),
        (
            "Uvicorn running on %s://%s:%d (Press CTRL+C to quit)",
            ("http", "0.0.0.0", 8080),  # noqa: S104 - a bind address in a log message
            "Uvicorn running on http://0.0.0.0:8080 (Press CTRL+C to quit)",
        ),
        ("connection rejected (%d %s)", (403, "Forbidden"), "connection rejected (403 Forbidden)"),
    ],
)
def test_known_server_lifecycle_messages_stay_readable(
    emitted: Emitted, template: str, args: tuple[object, ...], expected: str
) -> None:
    logging.getLogger("uvicorn.error").info(template, *args)
    assert emitted.records[-1]["msg"] == expected


def test_deferred_arguments_of_other_loggers_are_never_rendered(emitted: Emitted) -> None:
    logging.getLogger("thirdparty.lib").warning("%s sent %s", "203.0.113.7", "SYNTH-PAYLOAD-1")
    assert emitted.records[-1]["msg"] == "%s sent %s"
    assert "SYNTH-PAYLOAD-1" not in emitted.text


@pytest.mark.parametrize(
    ("logger", "template", "args"),
    [
        ("alembic.runtime.migration", "Running %s %s", ("only 203.0.113.7",)),
        ("uvicorn.error", "Started server process [%d]", ("203.0.113.7",)),
        ("uvicorn.error", '%s - "WebSocket %s" 403', ("203.0.113.7:0",)),
    ],
    ids=["too-few", "wrong-type", "missing-argument"],
)
def test_a_formatting_error_cannot_bypass_redaction(
    emitted: Emitted, logger: str, template: str, args: tuple[object, ...]
) -> None:
    # Python's default error handler prints the raw message and arguments to standard error.
    _only_application_handler()
    errors = io.StringIO()
    with redirect_stderr(errors):
        logging.getLogger(logger).warning(template, *args)
    assert "203.0.113.7" not in emitted.text + errors.getvalue()
    assert "Logging error" not in errors.getvalue()
    assert emitted.records[-1]["logger"] == logger


def test_an_unprintable_message_object_cannot_bypass_redaction(emitted: Emitted) -> None:
    class Broken:
        def __str__(self) -> str:
            raise RuntimeError("203.0.113.7 password=SYNTH-PASS-1")

    _only_application_handler()
    errors = io.StringIO()
    with redirect_stderr(errors):
        logging.getLogger("thirdparty.lib").warning(Broken())
    assert "SYNTH-PASS-1" not in emitted.text + errors.getvalue()
    assert "203.0.113.7" not in emitted.text + errors.getvalue()
    assert emitted.records[-1]["level"] == "WARNING"


# --- Structured fields, exceptions, and credentials ------------------------------------------


def test_structured_fields_are_sanitized_including_nested_keys_and_values(emitted: Emitted) -> None:
    logging.getLogger("ogk.test").info(
        "structured",
        extra={
            "path": "/api/v1/x/203.0.113.7",
            "operation": "from 2001:db8::9",
            "details": {
                "hops": ["198.51.100.24", {"via": "[2001:db8::2]:443"}],
                "203.0.113.50": "address as a key",
                "note": "Authorization: Bearer SYNTH-NESTED-1234",
            },
        },
    )
    for fragment in ("203.0.113", "198.51.100", "2001:db8", "SYNTH-NESTED-1234"):
        assert fragment not in emitted.text
    assert emitted.records[-1]["path"] == "/api/v1/x/[ip]"


def test_exception_messages_and_tracebacks_do_not_leak(emitted: Emitted) -> None:
    try:
        raise ValueError("client 203.0.113.7 used token=SYNTH-EXC-9911")
    except ValueError:
        logging.getLogger("ogk.test").exception("failed for 2001:db8::3")
        logging.getLogger("uvicorn.error").error("Exception in ASGI application\n", exc_info=True)
    for fragment in ("203.0.113", "2001:db8", "SYNTH-EXC-9911", "Traceback"):
        assert fragment not in emitted.text
    assert [r["exc_type"] for r in emitted.records] == ["ValueError", "ValueError"]


def test_a_preformatted_traceback_string_is_sanitized(emitted: Emitted) -> None:
    # uvicorn logs lifespan failures as one already-formatted string.
    logging.getLogger("uvicorn.error").error(
        'Traceback (most recent call last):\n  File "x.py", line 3\n'
        "OSError: cannot reach 203.0.113.7:5432 password=SYNTH-TB-4455"
    )
    assert "203.0.113.7" not in emitted.text
    assert "SYNTH-TB-4455" not in emitted.text
    assert "Traceback" in emitted.records[-1]["msg"]
    assert len(emitted.text.splitlines()) == 1


CREDENTIALS = {
    "bearer-header": "Authorization: Bearer SYNTHETIC-BEARER-9f2c",
    "basic-header": "authorization=Basic U1lOVEg6UEFTUzE=",
    "proxy-header": "Proxy-Authorization: Basic U1lOVEhFVElD",
    "bare-bearer": "sent Bearer eyJTWU5USA.eyJTWU5USA.c2lnbmF0dXJl to peer",
    "cookie": "Cookie: ogk_session=SYNTHETIC-COOKIE-77ab; theme=dark",
    "set-cookie": "Set-Cookie: ogk_session=SYNTHETIC-COOKIE-77ab; HttpOnly",
    "csrf": "X-CSRF-Token: SYNTHETIC-CSRF-31",
    "password": "login password=SYNTHETIC-PASS-1 failed",
    "refresh-json": 'body {"refresh_token": "SYNTHETIC-REFRESH-2"}',
    "access-token": "access_token=SYNTHETIC-ACCESS-3&x=1",
    "api-key": "api_key: SYNTHETIC-APIKEY-4",
    "client-secret": "client_secret='SYNTHETIC-CLIENT-5'",
    "session-id": "session_id=SYNTHETIC-SESSION-6",
    "pairing": "pairing_code=SYNTHPAIR7",
    "pem": "-----BEGIN PRIVATE KEY-----\nU1lOVEhFVElDLUtFWS1CT0RZ\n-----END PRIVATE KEY-----",
}
SECRET_FRAGMENTS = ("SYNTH", "U1lOVEg", "eyJTWU5USA", "c2lnbmF0dXJl")


@pytest.mark.parametrize("name", CREDENTIALS)
def test_credentials_in_preformatted_text_are_redacted(emitted: Emitted, name: str) -> None:
    logging.getLogger("thirdparty.lib").warning(CREDENTIALS[name])
    for fragment in SECRET_FRAGMENTS:
        assert fragment not in emitted.text, fragment
    assert "[REDACTED]" in emitted.records[-1]["msg"]


# --- Propagation and alternate handlers --------------------------------------------------------


def test_handlers_installed_by_libraries_cannot_bypass_the_formatter(
    restore_logging: None,
) -> None:
    side = io.StringIO()
    library = logging.getLogger(f"noisy.{uuid.uuid4().hex}")
    library.addHandler(logging.StreamHandler(side))
    library.propagate = False
    library.setLevel(logging.DEBUG)
    nested = logging.getLogger(f"{library.name}.child")
    nested.addHandler(logging.StreamHandler(side))

    emitted = _configure()
    library.warning("peer 203.0.113.7 password=SYNTH-SIDE-1")
    nested.warning("peer 2001:db8::4")

    assert side.getvalue() == ""
    assert "203.0.113.7" not in emitted.text
    assert "SYNTH-SIDE-1" not in emitted.text
    assert [r["logger"] for r in emitted.records] == [library.name, nested.name]


def test_loggers_created_afterwards_go_through_the_same_handler(emitted: Emitted) -> None:
    logging.getLogger(f"late.{uuid.uuid4().hex}").warning("from 203.0.113.7")
    assert emitted.records[-1]["msg"] == "from [ip]"


def test_the_server_access_log_stays_disabled(emitted: Emitted) -> None:
    logging.getLogger("uvicorn.access").info('%s - "%s %s" %d', "203.0.113.7:0", "GET", "/", 200)
    assert emitted.text == ""


def test_application_code_installs_no_log_handlers_of_its_own() -> None:
    # The cleanup skips the `ogk` namespace, so nothing there may add a handler.
    source = Path(__file__).resolve().parents[3] / "src" / "ogk"
    installers = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if re.search(
            r"addHandler\(|\.handlers\s*=|basicConfig\(|dictConfig\(", path.read_text("utf-8")
        )
    }
    assert installers == {"platform/logging.py"}


# --- Gaps found in the final security review ---------------------------------------------------


@pytest.mark.parametrize(
    ("message", "forbidden"),
    [
        ("retrying...203.0.113.7 now", "203.0.113.7"),
        ("peer.203.0.113.7", "203.0.113.7"),
        ("v1.2001:db8:aaaa:bbbb:cccc:dddd:eeee:1 end", "2001"),
        ("addr_fdab::beef", "fdab::beef"),
        ("v1.2001:db8:aaaa:bbbb:cccc:dddd:eeee:1:51000 end", "2001"),
    ],
    ids=[
        "ellipsis-ipv4",
        "dotted-label-ipv4",
        "dotted-label-ipv6",
        "underscore-letters-ipv6",
        "dotted-label-ipv6-port",
    ],
)
def test_adjacent_punctuation_and_labels_do_not_hide_an_address(
    emitted: Emitted, message: str, forbidden: str
) -> None:
    logging.getLogger("thirdparty.lib").warning(message)
    assert forbidden not in emitted.text
    assert "[ip]" in emitted.records[-1]["msg"]


@pytest.mark.parametrize(
    "dump",
    [
        "headers=[(b'authorization', b'Token SYNTHVALUE1')]",
        "headers=[(b'cookie', b'sid=SYNTHVALUE2'), (b'accept', b'*/*')]",
        "[('x-csrf-token', 'SYNTHVALUE3')]",
        'raw=[("Set-Cookie", "sid=SYNTHVALUE4; Path=/")]',
        "[(b'proxy-authorization', b'SYNTHVALUE5 with \\' quote SYNTHVALUE6')]",
        "[(b'x-api-key', b'SYNTHVALUE7 unterminated",
    ],
    ids=["authorization", "cookie", "csrf", "set-cookie", "escaped-quote", "unterminated"],
)
def test_header_lists_printed_by_debug_logging_are_redacted(emitted: Emitted, dump: str) -> None:
    logging.getLogger("some.http.library").debug(dump)
    assert "SYNTHVALUE" not in emitted.text
    assert "[REDACTED]" in emitted.records[-1]["msg"]


def test_redacting_a_header_pair_keeps_the_other_headers(emitted: Emitted) -> None:
    logging.getLogger("some.http.library").debug(
        "[(b'cookie', b'sid=SYNTHVALUE2'), (b'accept', b'*/*')]"
    )
    assert "(b'accept', b'*/*')" in emitted.records[-1]["msg"]


@pytest.mark.parametrize("when", ["before-startup", "after-startup"])
@pytest.mark.parametrize("child", [False, True], ids=["logger", "child"])
def test_a_logger_with_no_handler_cannot_use_pythons_last_resort_printer(
    restore_logging: None, when: str, child: bool
) -> None:
    library = logging.getLogger(f"orphan.{uuid.uuid4().hex}")
    if when == "before-startup":
        library.propagate = False
    emitted = _configure()
    library.propagate = False
    target = logging.getLogger(f"{library.name}.child") if child else library
    errors = io.StringIO()
    with redirect_stderr(errors):
        target.warning("peer %s password=SYNTH-ORPHAN-1", "203.0.113.7")
        target.warning("peer 203.0.113.7 password=SYNTH-ORPHAN-2")
    output = emitted.text + errors.getvalue()
    assert "203.0.113.7" not in output
    assert "SYNTH-ORPHAN" not in output
    assert [r["logger"] for r in emitted.records] == [target.name, target.name]


class _FailsOnce(io.StringIO):
    failed = False

    def write(self, text: str) -> int:
        if not self.failed:
            self.failed = True
            raise BlockingIOError("pipe full")
        return super().write(text)


def test_a_failed_write_never_prints_the_raw_record(restore_logging: None) -> None:
    # logging's default error handler prints the unformatted message and its arguments.
    stream = _FailsOnce()
    with redirect_stderr(stream):
        configure_logging("DEBUG")
        _only_application_handler()
        logging.getLogger("uvicorn.error").info(
            '%s - "WebSocket %s" 403', "203.0.113.7:0", "/ws?token=SYNTH-WRITE-1"
        )
    assert "203.0.113.7" not in stream.getvalue()
    assert "SYNTH-WRITE-1" not in stream.getvalue()
    assert "Logging error" not in stream.getvalue()
    assert json.loads(stream.getvalue())["msg"] == "a log record could not be written"


def test_mapping_style_arguments_are_never_rendered(emitted: Emitted) -> None:
    _only_application_handler()
    logging.getLogger("uvicorn.error").info(
        "%(who)s did %(what)s", {"who": "203.0.113.7", "what": "SYNTH-MAP-1"}
    )
    logging.getLogger("uvicorn.error").info('%s - "WebSocket %s" 403', {"a": "SYNTH-MAP-2"})  # noqa: PLE1206 - deliberately wrong arguments
    logging.getLogger("vendor.deferred").error("value %r", "SYNTH-MAP-3")
    assert "SYNTH-MAP" not in emitted.text
    assert "203.0.113.7" not in emitted.text


@pytest.mark.parametrize(
    "hostile",
    [
        "-----BEGIN " * 9000,
        "-----BEGIN " + "A " * 50000,
        ("cookie" + " " * 5000) * 20,
        "bearer " + "a" * 100000,
        'token="' * 14000,
        "ab:" * 35000,
        "1." * 50000,
        "('cookie', '" * 8000,
        ":" * 100000 + "80",
    ],
    ids=[
        "pem-openers",
        "pem-uppercase",
        "keyword-spaces",
        "long-word",
        "assignments",
        "hex-colons",
        "dotted-digits",
        "header-pairs",
        "colon-run",
    ],
)
def test_long_hostile_input_is_processed_quickly(hostile: str) -> None:
    started = time.perf_counter()
    sanitize_text(hostile)
    assert time.perf_counter() - started < 2.0  # linear work takes milliseconds


def test_the_dependencies_in_use_add_no_log_handlers_after_startup(
    restore_logging: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A handler added after startup would bypass the formatter, and nothing prevents one. This
    # guard shows that the current dependencies add none while the application serves requests.
    for name in [n for n in os.environ if n.startswith("OGK_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    keys = generate_dev_keys(key_prefix="stg-")
    settings = load_settings(
        {
            **keys,
            "OGK_ENV": "staging",
            "OGK_DEPLOYMENT_MODE": "cloud",
            "OGK_TLS_MODE": "managed",
            "OGK_ALLOWED_HOSTS": "ogk-guard.example.test",
            "OGK_DATA_DIR": str(tmp_path / "data"),
        }
    )

    def with_handlers() -> set[str]:
        return {
            name
            for name, logger in logging.root.manager.loggerDict.items()
            if isinstance(logger, logging.Logger)
            and any(not isinstance(h, logging.NullHandler) for h in logger.handlers)
        }

    with redirect_stderr(io.StringIO()):
        app = create_app(settings, require_current_schema=True)
        with TestClient(app, base_url="https://ogk-guard.example.test") as client:
            before = with_handlers()
            assert client.get("/api/v1/health/ready").status_code == 200
            assert client.get("/api/v1/nothing").status_code == 404
            assert with_handlers() - before == set()
    assert not {n for n in before if n.split(".")[0] in {"uvicorn", "alembic", "sqlalchemy"}}


@pytest.mark.parametrize(
    "message",
    [
        "authentication failed: account locked for 15 minutes",
        "refresh token reuse detected for device 4f0cde50-230b-4ecb-854c-fe4773b317a2",
        "signature verification failed: unknown key id stg-k1",
        "certificate fingerprint SHA256 " + ":".join(["AB", "CD", "EF", "01"] * 8),
        "tls handshake failed at 2026-11-29T14:14:31+07:00",
        "CSRF verification failed; session revoked; password change required",
    ],
)
def test_security_diagnostics_are_not_suppressed(emitted: Emitted, message: str) -> None:
    logging.getLogger("ogk.security").warning(message)
    assert emitted.records[-1]["msg"] == message


def test_every_contract_path_is_logged_unchanged() -> None:
    contract = Path(__file__).resolve().parents[3] / "specs/001-backend-management-system"
    paths = yaml.safe_load((contract / "contracts/openapi.yaml").read_text("utf-8"))["paths"]
    assert len(paths) > 40
    assert [p for p in paths if sanitize_text(p) != p] == []


# --- Legitimate diagnostics stay intact ----------------------------------------------------------

INTACT = [
    "2026-11-29T07:22:24.717620Z job finished",
    "started at 07:22:24 and ran 00:00:01.5",
    "uvicorn 0.55.0 on Python 3.12.16, SQLite 3.45.1",
    "request 4f0cde50-230b-4ecb-854c-fe4773b317a2 completed",
    "listening on 0.0.0.0:8080",
    "bound to 127.0.0.1:8443 and [::1]:8443 and ::",
    "Running upgrade  -> 0001, identity and audit (data-model.md §3.1, §3.9)",
    "ratio 3:2:1, adapter aa:bb:cc:dd:ee:ff",
    "Class::method and std::vector and Foo::add",
    "Basic configuration loaded. Bearer authentication enabled.",
    "the token expired; password policy requires 10 characters",
    "error_code=NOT_FOUND status=404 key id stg-k1",
    "GET /api/v1/health/ready took 1.55 ms",
    "module::cafe and Deref::deref and std::bad_alloc",
    "five-part version 1.2.3.4.5 and out of range 999.12.13.14",
]


@pytest.mark.parametrize("message", INTACT)
def test_legitimate_diagnostics_are_unchanged(emitted: Emitted, message: str) -> None:
    logging.getLogger("thirdparty.lib").info(message)
    assert emitted.records[-1]["msg"] == message


def test_request_correlation_and_structured_values_are_unchanged(emitted: Emitted) -> None:
    request_id = str(uuid.uuid4())
    details = {"proxy_headers": ["x-forwarded-for"], "peer": "public", "scheme": "https"}
    logging.getLogger("ogk.request").info(
        "request",
        extra={
            "request_id": request_id,
            "method": "GET",
            "path": "/api/v1/health/ready",
            "status": 200,
            "duration_ms": 1.55,
            "details": details,
        },
    )
    record = emitted.records[-1]
    assert record["request_id"] == request_id
    assert (record["method"], record["status"], record["duration_ms"]) == ("GET", 200, 1.55)
    assert record["path"] == "/api/v1/health/ready"
    assert record["details"] == details
    assert record["ts"].endswith("Z")
