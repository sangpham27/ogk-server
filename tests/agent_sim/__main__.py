"""Command line for the simulated agent (tasks T087).

    python -m tests.agent_sim --base-url https://localhost:8443 --state agent.json enroll CODE
    python -m tests.agent_sim --base-url https://localhost:8443 --state agent.json refresh
    python -m tests.agent_sim --state agent.json status

Synthetic data only: point it at a local or staging server, never at a real child's account.
``status`` prints the device id and counts, never a token.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx

from tests.agent_sim.client import (
    AgentError,
    AgentRevoked,
    Computer,
    HttpTransport,
    SimulatedAgent,
)
from tests.agent_sim.state import StateStore

ClientFactory = Callable[[str, bool], httpx.Client]


def _default_client(base_url: str, verify: bool) -> httpx.Client:
    return httpx.Client(base_url=base_url, verify=verify, timeout=10.0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tests.agent_sim")
    parser.add_argument("--base-url", default="https://localhost:8443")
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--fingerprint", default="fp-simulated-agent-0001")
    parser.add_argument("--insecure", action="store_true", help="skip TLS verification (lab)")
    sub = parser.add_subparsers(dest="command", required=True)
    enroll = sub.add_parser("enroll")
    enroll.add_argument("code")
    sub.add_parser("refresh")
    sub.add_parser("status")
    return parser


def main(argv: Sequence[str] | None = None, client_factory: ClientFactory = _default_client) -> int:
    args = build_parser().parse_args(argv)
    store = StateStore(args.state)
    if args.command == "status":
        state = store.load()
        print(
            f"device: {state.device_id or 'not enrolled'}, removed by parent:"
            f" {state.removed_by_parent}, queued events: {len(state.event_queue)},"
            f" applied revision: {state.applied_revision}"
        )
        return 0
    with client_factory(args.base_url, not args.insecure) as client:
        agent = SimulatedAgent(HttpTransport(client), store, Computer(args.fingerprint))
        try:
            if args.command == "enroll":
                print(f"enrolled as device {agent.enroll(args.code)}")
            else:
                agent.refresh()
                print("tokens refreshed")
        except AgentRevoked:
            print("device removed by parent: local state wiped", file=sys.stderr)
            return 3
        except AgentError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
