"""The VPS nginx site keeps the client-address overwrite everywhere (tasks T327, T328; R-47;
docs/deployment/client-ip.md, vps.md step 8).

nginx inherits ``proxy_set_header`` only while a block sets none of its own: a ``location`` that
sets any header (the WebSocket location must set ``Upgrade`` and ``Connection``) silently drops
every inherited one, including the ``X-Forwarded-For`` overwrite. So:

- the forwarding headers live in one shared file, ``deploy/vps/ogk-proxy-headers.conf``, which
  overwrites ``X-Forwarded-For`` with ``$remote_addr`` and clears ``Forwarded``, ``X-Real-IP``
  and the other client-supplied address headers;
- the HTTPS server block and every ``location`` that sets any ``proxy_set_header`` include it,
  and no block sets ``X-Forwarded-For`` (or the cleared headers) itself;
- the WebSocket location ``= /api/v1/device/ws`` exists with ``proxy_http_version 1.1``, the
  ``Upgrade`` and ``Connection`` headers, 120 s read and send timeouts and a ``limit_req`` zone
  declared by ``limit_req_zone``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-099", "FR-100")]

ROOT = Path(__file__).resolve().parents[3]
SITE = ROOT / "deploy" / "vps" / "nginx-ogk.conf"
HEADERS = ROOT / "deploy" / "vps" / "ogk-proxy-headers.conf"
INCLUDE = "/etc/nginx/ogk-proxy-headers.conf"
WS = "/api/v1/device/ws"
CLEARED = (
    "Forwarded",
    "X-Real-IP",
    "X-Forwarded-Host",
    "X-Forwarded-Port",
    "True-Client-IP",
    "CF-Connecting-IP",
)
ADDRESS_HEADERS = {"x-forwarded-for", *(h.lower() for h in CLEARED)}

# Quoted strings (the site has no escaped quotes), braces, semicolons, or bare words.
TOKEN = re.compile(r"\"[^\"]*\"|'[^']*'|[{};]|[^\s{};]+")


@dataclass
class Block:
    name: str
    args: list[str]
    directives: list[list[str]] = field(default_factory=list)
    children: list[Block] = field(default_factory=list)

    def values(self, name: str) -> list[list[str]]:
        return [d[1:] for d in self.directives if d[0] == name]

    def headers(self) -> dict[str, str]:
        return {args[0].lower(): args[1] for args in self.values("proxy_set_header")}

    def walk(self) -> list[Block]:
        out = [self]
        for child in self.children:
            out.extend(child.walk())
        return out


def parse(text: str) -> Block:
    text = "\n".join(
        line.split("#", 1)[0] if not line.lstrip().startswith("return") else line
        for line in text.splitlines()
    )
    root = Block("main", [])
    stack, words = [root], []
    for token in TOKEN.findall(text):
        if token == "{":
            child = Block(words[0], words[1:])
            stack[-1].children.append(child)
            stack.append(child)
            words = []
        elif token == "}":
            stack.pop()
        elif token == ";":
            stack[-1].directives.append(words)
            words = []
        else:
            words.append(token.strip("\"'") if token[0] in "\"'" else token)
    assert len(stack) == 1, "unbalanced braces"
    return root


@pytest.fixture(scope="module")
def site() -> Block:
    return parse(SITE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def https(site: Block) -> Block:
    servers = [
        b
        for b in site.walk()
        if b.name == "server"
        and ["443", "ssl", "http2"] in b.values("listen")
        and b.values("server_name") == [["<host>"]]
    ]
    assert len(servers) == 1
    return servers[0]


def includes_shared(block: Block) -> bool:
    return [INCLUDE] in block.values("include")


def test_the_shared_file_overwrites_the_address_and_clears_the_rest() -> None:
    shared = Block("shared", [], directives=parse(HEADERS.read_text(encoding="utf-8")).directives)
    headers = shared.headers()
    assert headers["x-forwarded-for"] == "$remote_addr"
    for name in CLEARED:
        assert headers[name.lower()] == "", name
    assert headers["x-forwarded-proto"] == "https"
    assert headers["host"] == "$host"
    assert "connection" not in headers  # each block sets its own Connection
    assert {d[0] for d in shared.directives} == {"proxy_set_header"}


def test_the_https_server_includes_the_shared_file(https: Block) -> None:
    assert includes_shared(https)
    assert https.headers().get("connection") == ""  # upstream keep-alive


def test_every_location_that_sets_a_header_includes_the_shared_file(https: Block) -> None:
    setting = [b for b in https.walk()[1:] if b.name == "location" and b.values("proxy_set_header")]
    assert setting, "at least the WebSocket location sets headers"
    for location in setting:
        assert includes_shared(location), location.args


def test_no_block_sets_an_address_header_outside_the_shared_file(site: Block) -> None:
    for block in site.walk():
        assert not ADDRESS_HEADERS & set(block.headers()), (block.name, block.args)


def test_the_websocket_location(site: Block, https: Block) -> None:
    matches = [b for b in https.children if b.name == "location" and b.args == ["=", WS]]
    assert len(matches) == 1
    ws = matches[0]
    assert ws.values("proxy_http_version") == [["1.1"]]
    headers = ws.headers()
    assert headers["upgrade"] == "$http_upgrade"
    assert headers["connection"] == "$connection_upgrade"
    assert ws.values("proxy_read_timeout") == [["120s"]]
    assert ws.values("proxy_send_timeout") == [["120s"]]
    assert ws.values("proxy_pass") == [["https://ogk_app"]]
    limits = ws.values("limit_req")
    assert len(limits) == 1
    zone = limits[0][0].removeprefix("zone=")
    declared = [d for d in site.values("limit_req_zone") if f"zone={zone}:" in " ".join(d)]
    assert len(declared) == 1, zone
    upgrade_maps = [
        b
        for b in site.children
        if b.name == "map" and b.args == ["$http_upgrade", "$connection_upgrade"]
    ]
    assert len(upgrade_maps) == 1
    assert upgrade_maps[0].values("default") == [["upgrade"]]
    assert upgrade_maps[0].values("") == [["close"]]


# ----------------------------------------------------------------------------- User Story 5
EVENTS = "/api/v1/device/event-batches"


def _location(https: Block, args: list[str]) -> Block:
    matches = [b for b in https.children if b.name == "location" and b.args == args]
    assert len(matches) == 1, args
    return matches[0]


@pytest.mark.req("FR-114")
def test_the_event_upload_location_has_its_flood_guard(site: Block, https: Block) -> None:
    """60 requests per minute per address, burst 120 (Contract Pack v1.4.1, R-61); the location
    sets no header, so it inherits the server's shared include and its X-Forwarded-For
    overwrite."""
    events = _location(https, ["=", EVENTS])
    assert events.values("limit_req") == [["zone=ogk_events_rate", "burst=120", "nodelay"]]
    assert events.values("proxy_pass") == [["https://ogk_app"]]
    assert events.values("proxy_set_header") == []
    assert events.values("include") == []
    assert includes_shared(https)
    assert ["$binary_remote_addr", "zone=ogk_events_rate:1m", "rate=60r/m"] in site.values(
        "limit_req_zone"
    )
    assert https.values("client_max_body_size") == [["1m"]]


@pytest.mark.req("FR-114")
def test_a_body_over_the_proxy_limit_is_answered_in_the_contract_format(https: Block) -> None:
    """Above ``client_max_body_size`` the proxy answers 413 PAYLOAD_TOO_LARGE in the
    ErrorResponse format, like the app's own body limit, never nginx's HTML page."""
    assert ["413", "@ogk_proxy_too_large"] in https.values("error_page")
    handler = _location(https, ["@ogk_proxy_too_large"])
    assert handler.values("default_type") == [["application/json"]]
    added = {args[0]: args[1:] for args in handler.values("add_header")}
    assert added["Strict-Transport-Security"] == ["max-age=86400", "always"]
    assert added["Cache-Control"] == ["no-store", "always"]
    assert added["X-Request-ID"] == ["$request_id", "always"]
    ((status, body),) = handler.values("return")
    assert status == "413"
    assert '"code":"PAYLOAD_TOO_LARGE"' in body
    assert '"request_id":"$request_id"' in body
