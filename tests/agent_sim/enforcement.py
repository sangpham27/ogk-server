"""The simulated agent's enforcement evaluator (task T341; research R-53; Contract Pack v1.4.0,
agent-sync-protocol §5). Test code only: the real agent implements the same rules.

A decision needs only the (verified) document and the agent's lock state:

- ``LockState``: a ``LOCK`` command in force, a restricted schedule slot, an exhausted quota (its
  grace period used up), and the grace period itself, which restricts nothing on its own.
- Each kind of ``precedence`` either matches the request or not; the **first matching kind in
  the document's own order** decides, and its effect is fixed: ``EXEMPTION``, ``ALLOW_RULE``
  and ``DEFAULT_ALLOW`` allow, the others block. The order is never hard-coded here.
- Matching: ``LOCK_COMMAND`` and ``SCHEDULE_OR_QUOTA`` match everything while in force. A rule or
  exemption domain matches the host and, with ``include_subdomains``, its subdomains; category
  lists always cover subdomains. ``CATEGORY_BLOCK`` matches a host listed in a blocked category,
  or a host in no list while ``UNCLASSIFIED`` is blocked. Categories never decide applications.
- An unknown kind in ``precedence`` is refused: an agent must not guess an order.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

ALLOWING = frozenset({"EXEMPTION", "ALLOW_RULE", "DEFAULT_ALLOW"})
KINDS = frozenset(
    {
        "EXEMPTION",
        "LOCK_COMMAND",
        "SCHEDULE_OR_QUOTA",
        "ALLOW_RULE",
        "BLOCK_RULE",
        "CATEGORY_BLOCK",
        "DEFAULT_ALLOW",
    }
)


@dataclass(frozen=True, slots=True)
class LockState:
    lock_command: bool = False
    schedule_restricted: bool = False
    quota_exhausted: bool = False  # the quota and its grace period are used up
    in_grace: bool = False  # warned, still permitted

    @property
    def schedule_or_quota(self) -> bool:
        return self.schedule_restricted or self.quota_exhausted


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    kind: str


def covers(pattern: str, host: str, *, subdomains: bool) -> bool:
    """``pattern`` names ``host``, or one of its parents when subdomains are included."""
    return host == pattern or (subdomains and host.endswith(f".{pattern}"))


def _decide(document: dict[str, Any], matches: Callable[[str], bool]) -> Decision:
    order = document["precedence"]
    unknown = [kind for kind in order if kind not in KINDS]
    if unknown:
        raise ValueError(f"unknown precedence kind(s): {unknown}")
    for kind in order:
        if matches(kind):
            return Decision(kind in ALLOWING, kind)
    raise ValueError("precedence has no kind that matches; DEFAULT_ALLOW is missing")


def _rule_matches(rules: Iterable[dict[str, Any]], action: str, test: Callable[..., bool]) -> bool:
    return any(r["action"] == action and test(r) for r in rules)


def decide_host(document: dict[str, Any], host: str, state: LockState) -> Decision:
    def domain_rule(r: dict[str, Any]) -> bool:
        return covers(r["domain"], host, subdomains=r["include_subdomains"])

    def listed_in(code: str) -> bool:
        return any(
            covers(d, host, subdomains=True) for d in document["categories"][code]["domains"]
        )

    def category_block() -> bool:
        categories = document["categories"]
        listed = [code for code in categories if code != "UNCLASSIFIED" and listed_in(code)]
        if listed:
            return any(categories[code]["action"] == "BLOCK" for code in listed)
        return bool(categories.get("UNCLASSIFIED", {}).get("action") == "BLOCK")

    tests: dict[str, Callable[[], bool]] = {
        "EXEMPTION": lambda: any(
            e["kind"] == "DOMAIN" and covers(e["value"], host, subdomains=e["include_subdomains"])
            for e in document["exemptions"]
        ),
        "LOCK_COMMAND": lambda: state.lock_command,
        "SCHEDULE_OR_QUOTA": lambda: state.schedule_or_quota,
        "ALLOW_RULE": lambda: _rule_matches(document["domains"], "ALLOW", domain_rule),
        "BLOCK_RULE": lambda: _rule_matches(document["domains"], "BLOCK", domain_rule),
        "CATEGORY_BLOCK": category_block,
        "DEFAULT_ALLOW": lambda: True,
    }
    return _decide(document, lambda kind: tests[kind]())


def decide_application(
    document: dict[str, Any], state: LockState, *, exe_name: str, sha256: str | None
) -> Decision:
    def names(item: dict[str, Any], kind_key: str) -> bool:
        kind = item[kind_key]
        return (kind == "EXE_NAME" and item["value"] == exe_name) or (
            kind == "SHA256" and sha256 is not None and item["value"] == sha256
        )

    tests: dict[str, Callable[[], bool]] = {
        "EXEMPTION": lambda: any(names(e, "kind") for e in document["exemptions"]),
        "LOCK_COMMAND": lambda: state.lock_command,
        "SCHEDULE_OR_QUOTA": lambda: state.schedule_or_quota,
        "ALLOW_RULE": lambda: _rule_matches(
            document["applications"], "ALLOW", lambda r: names(r, "match_type")
        ),
        "BLOCK_RULE": lambda: _rule_matches(
            document["applications"], "BLOCK", lambda r: names(r, "match_type")
        ),
        "CATEGORY_BLOCK": lambda: False,  # categories classify websites only
        "DEFAULT_ALLOW": lambda: True,
    }
    return _decide(document, lambda kind: tests[kind]())
