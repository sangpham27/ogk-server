"""Structured JSON logging with redaction (Constitution XII; research R-15).

Only whitelisted context fields are emitted, so request bodies, query strings, and arbitrary
objects never reach a log line. Any field whose name looks sensitive is replaced by ``REDACTED``,
including nested keys. Exception messages are dropped; only the exception type is logged.

Two further rules keep client addresses and credentials out of the stream (NFR-005):

1. Message arguments are filled in only for known templates; a client-address argument is never
   rendered.
2. As a last step, every emitted string has IP addresses (public, private, and link-local) and
   recognised credential forms removed. Loopback and unspecified addresses stay, because they name
   no client.

Rule 2 recognises forms, not meaning: it cannot identify an unlabelled secret. A handler that a
library adds after startup writes outside this module.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import ipaddress
import json
import logging
import re
import sys
from typing import Any

REDACTED = "[REDACTED]"
SENSITIVE_PARTS = (
    "password",
    "token",
    "cookie",
    "authorization",
    "csrf",
    "subject",
    "key",
    "fingerprint",
    "secret",
    "session",
)
ALLOWED_FIELDS = (
    "request_id",
    "operation",
    "method",
    "path",
    "status",
    "duration_ms",
    "error_code",
    "principal_kind",
    "job",
    "count",
    "details",
    "event",
    *SENSITIVE_PARTS,
)
_STD_ATTRS = set(vars(logging.LogRecord("x", 0, "", 0, "", None, None))) | {"message", "asctime"}


QUERY_STRING = re.compile(r"\?[^\s\"']*")
# Only these loggers may have arguments interpolated. Arguments from other libraries could carry
# request data, so their message template is logged unformatted.
FORMATTED_LOGGERS = frozenset(
    {
        "uvicorn.error",
        "alembic.runtime.migration",
    }
)
CLIENT_PLACEHOLDER = "[client]"
# `uvicorn.error` is shared with the websockets library, whose debug messages carry request
# headers. So only these templates are rendered; the value lists argument positions that hold the
# client address, which is never rendered. A template changed by an upgrade stays unformatted.
SERVER_TEMPLATES: dict[str, tuple[int, ...]] = {
    "Started server process [%d]": (),
    "Finished server process [%d]": (),
    "Uvicorn running on %s://%s:%d": (),
    "Uvicorn running on %s://%s:%d (Press CTRL+C to quit)": (),
    "Uvicorn running on %s://[%s]:%d (Press CTRL+C to quit)": (),
    "connection rejected (%d %s)": (),
    '%s - "WebSocket %s" [accepted]': (0,),
    '%s - "WebSocket %s" 403': (0,),
    '%s - "WebSocket %s" %d': (0,),
}
UNRENDERABLE = "[unrenderable log record]"
UNWRITABLE = "a log record could not be written"

IP_PLACEHOLDER = "[ip]"
MIN_IPV6_COLONS = 2
# The application's own loggers. Only this module installs handlers in them.
APPLICATION_NAMESPACE = "ogk"
_ADDRESS_TOKEN = re.compile(r"[0-9A-Fa-f.:]+(?:%[0-9A-Za-z_]+)?")
# Not part of a longer dotted number (such as a five-part version). Dots from prose are allowed.
_IPV4 = re.compile(r"(?<!\d)(?<!\d\.)(?:\d{1,3}\.){3}\d{1,3}(?!\d|\.\d)")
MAX_OCTET = 255
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)
_CREDENTIAL_HEADER = re.compile(
    r"(?i)\b((?:proxy-)?authorization|set-cookie|cookie|x-csrf-token|x-api-key)"
    r"([\"']?\s*[:=]\s*)[^\r\n]+"
)
# `(b'cookie', b'value')`: how libraries print header lists at debug level. The value ends at
# its own closing quote, or at the end of the line if there is none.
_CREDENTIAL_PAIR = re.compile(
    r"(?i)([\"'](?:(?:proxy-)?authorization|set-cookie|cookie|x-csrf-token|x-api-key)[\"']"
    r"\s*,\s*b?([\"']))(?:(?!\2)[^\\\r\n]|\\.)*(\2|(?=[\r\n])|$)"
)
# A scheme followed by something that is not an ordinary word.
_AUTH_SCHEME = re.compile(
    r"\b((?i:bearer|basic))(\s+)(?![A-Za-z][a-z]*(?:[.,;:!?)\"']|\s|$))[A-Za-z0-9._~+/=-]{8,}"
)
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|pwd|client_secret|secret|api[_-]?key|private[_-]?key"
    r"|(?:access|refresh|id|csrf|device)[_-]?token|token|ogk_session|session[_-]?id"
    r"|pairing[_-]?code|ticket)([\"']?\s*[:=]\s*[\"']?)(?!\[REDACTED\])[^\s\"',;&}\]]+"
)


def _is_client_address(text: str) -> bool:
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    return not (address.is_loopback or address.is_unspecified)


def _address_candidates(token: str) -> list[str]:
    """Substrings of token that may be the address, most complete first.

    Colons and a port may follow the address as punctuation, and a hex-looking label may precede
    it. Only those are trimmed, never part of an address.
    """
    text = token.strip(".")
    stem = text.rstrip(":")
    ends = [text]
    if len(text) - len(stem) >= len("::"):
        ends.append(f"{stem}::")  # an address ending in `::`, followed by more colons
    ends.append(stem)
    head, _, port = stem.rpartition(":")
    if port.isdigit():  # an unbracketed `address:port`
        ends += [f"{head}:", head] if head.endswith(":") else [head]
    for end in list(ends):
        first_label = end.partition(":")[0]
        # A dotted label in front, such as `v1.`. An IPv4 address is not a label: cutting it would
        # leave most of it in the output.
        if "." in first_label and not _IPV4.search(first_label):
            ends.append(end[first_label.rindex(".") + 1 :])
    candidates = list(ends)
    for end in ends:
        rest = end[1:] if end.startswith(":") and not end.startswith("::") else end
        candidates.append(rest)
        for _ in range(2):  # a label in front, such as `fd:`
            rest = rest.partition(":")[2]
            candidates.append(rest)
    return candidates


def _is_part_of_a_name(text: str, start: int, candidate: str) -> bool:
    """Whether a digit-less candidate is really a piece of an identifier, such as `Foo::add`.

    Addresses can consist of letters only (`fdab::beef`), so digits cannot decide this. Letters
    or digits touching the candidate can. An underscore does not count: when in doubt, redact.
    """
    if any(c.isdigit() for c in candidate.partition("%")[0]):
        return False
    end = start + len(candidate)
    before = text[start - 1] if start else ""
    after = text[end] if end < len(text) else ""
    starts_inside = before.isalnum()
    ends_inside = after.isalnum() and candidate[-1] != "."
    return starts_inside or ends_inside


def _ipv6_in(match: re.Match[str]) -> str | None:
    """The IPv6 address inside a run of hex digits, dots, and colons, if any."""
    token = match.group(0)
    for candidate in _address_candidates(token):
        if candidate.count(":") < MIN_IPV6_COLONS:
            continue
        try:
            ipaddress.IPv6Address(candidate)
        except ValueError:
            continue
        if not _is_part_of_a_name(match.string, match.start() + token.find(candidate), candidate):
            return candidate
    return None


def _hide_ipv6(match: re.Match[str]) -> str:
    token = match.group(0)
    if token.count(":") < MIN_IPV6_COLONS:
        return token
    address = _ipv6_in(match)
    if address is None or not _is_client_address(address):
        return token
    return token.replace(address, IP_PLACEHOLDER, 1)


def _hide_ipv4(match: re.Match[str]) -> str:
    octets = [int(part) for part in match.group(0).split(".")]
    if max(octets) > MAX_OCTET:
        return match.group(0)
    # Normalised first: leading zeros would otherwise make the address unrecognisable.
    return IP_PLACEHOLDER if _is_client_address(".".join(map(str, octets))) else match.group(0)


def sanitize_text(text: str) -> str:
    """Remove recognised credential forms and client IP addresses."""
    text = _PRIVATE_KEY.sub(REDACTED, text)
    text = _CREDENTIAL_PAIR.sub(rf"\1{REDACTED}\3", text)
    text = _CREDENTIAL_HEADER.sub(rf"\1\2{REDACTED}", text)
    text = _AUTH_SCHEME.sub(rf"\1\2{REDACTED}", text)
    text = _SECRET_ASSIGNMENT.sub(rf"\1\2{REDACTED}", text)
    text = _ADDRESS_TOKEN.sub(_hide_ipv6, text)  # first: it may embed an IPv4 address
    return _IPV4.sub(_hide_ipv4, text)


def _sanitize(value: Any) -> Any:
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, dict):
        return {sanitize_text(str(k)): _sanitize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize(v) for v in value]
    return value


def _message(record: logging.LogRecord) -> str:
    template = str(record.msg)
    if record.name not in FORMATTED_LOGGERS:
        return template if record.args else record.getMessage()
    try:
        if not record.args:
            text = record.getMessage()
        elif record.name == "uvicorn.error":
            hidden = SERVER_TEMPLATES.get(template)
            if hidden is None or not isinstance(record.args, tuple):
                return template
            args = tuple(
                CLIENT_PLACEHOLDER if i in hidden else a for i, a in enumerate(record.args)
            )
            text = template % args
        else:
            text = record.getMessage()
    except (TypeError, ValueError):
        return template  # never let a bad template reach logging's raw error printer
    return QUERY_STRING.sub("", text)


def _is_sensitive(name: str) -> bool:
    lowered = name.lower()
    return any(part in lowered for part in SENSITIVE_PARTS)


def _scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (REDACTED if _is_sensitive(str(k)) else _scrub(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_scrub(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(type(value).__name__)


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for name in list(vars(record)):
            if name in _STD_ATTRS:
                continue
            value = getattr(record, name)
            setattr(record, name, REDACTED if _is_sensitive(name) else _scrub(value))
        return True


def _timestamp(record: logging.LogRecord) -> str:
    return dt.datetime.fromtimestamp(record.created, dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        try:
            return self._render(record)
        except Exception:  # noqa: BLE001 - the default handler would print raw values to stderr
            fallback = {
                "ts": _timestamp(record),
                "level": record.levelname,
                "logger": sanitize_text(record.name),
                "msg": UNRENDERABLE,
            }
            return json.dumps(fallback)

    def _render(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "logger": record.name,
            "msg": _message(record),
        }
        for name, value in vars(record).items():
            if name in _STD_ATTRS:
                continue
            if name in ALLOWED_FIELDS or _is_sensitive(name):
                line[name] = REDACTED if _is_sensitive(name) else _scrub(value)
        if record.exc_info and record.exc_info[0] is not None:
            line["exc_type"] = record.exc_info[0].__name__
        # The last step before output: nothing is added to the line after sanitising it.
        emitted = {"ts": _timestamp(record), "level": record.levelname, **_sanitize(line)}
        return json.dumps(emitted, ensure_ascii=False, default=str)


class _ApplicationHandler(logging.StreamHandler):  # type: ignore[type-arg]
    def handleError(self, record: logging.LogRecord) -> None:  # noqa: N802 - stdlib name
        # The default prints the unformatted message and its arguments. Report the failure only.
        notice = {
            "ts": _timestamp(record),
            "level": "ERROR",
            "logger": "ogk.logging",
            "msg": UNWRITABLE,
        }
        # If this fails too there is nowhere left to report; never fall back to the raw record.
        with contextlib.suppress(OSError, ValueError):
            sys.stderr.write(json.dumps(notice) + self.terminator)


def _application_handler(level: int = logging.NOTSET) -> _ApplicationHandler:
    handler = _ApplicationHandler()
    handler.setLevel(level)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactionFilter())
    return handler


def configure_logging(level: str = "INFO") -> None:
    """Route all logging (including uvicorn's) through the JSON formatter with redaction."""
    handler = _application_handler()
    # Python prints records of a logger that reaches no handler through `lastResort`, which
    # would write them raw. It keeps its usual warning threshold.
    logging.lastResort = _application_handler(logging.WARNING)
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # A handler that a library put on its own logger would write without this formatter, so those
    # loggers are routed to root.
    for name, logger in list(logging.root.manager.loggerDict.items()):
        if name.split(".")[0] == APPLICATION_NAMESPACE:
            continue
        if isinstance(logger, logging.Logger) and logger.handlers:
            logger.handlers = []
            logger.propagate = True
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers = []
        logging.getLogger(name).propagate = True
    # The application's own middleware logs requests (path only, never query strings).
    logging.getLogger("uvicorn.access").disabled = True
