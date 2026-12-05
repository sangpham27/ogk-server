"""Client-address census of recorded security events (docs/deployment/vps.md, step 11).

Run on the server as the service user, with the service's settings, after smoke part3:

    sudo systemd-run --quiet --wait --pipe --collect --uid=ogk --gid=ogk \\
      -p EnvironmentFile=/etc/ogk/ogk.env -p WorkingDirectory=/opt/ogk/current -p PrivateTmp=yes \\
      /opt/ogk/current/venv/bin/python /opt/ogk/current/scripts/vps_ip_census.py \\
      --since 2026-12-05T00:39:31Z

It decrypts the source address of every security event since ``--since`` in memory, and prints
only counts and categories: how many distinct addresses, and for each one (labelled A, B, ...)
its IP version, whether it is global, private or loopback, the time range and the event types.
It never prints an address.

Exit status 1 if any recorded address lies in a forged test range (default 192.0.2.0/24, the
RFC 5737 range smoke part3 puts in X-Forwarded-For): that would mean a client-supplied header
reached the app's address resolution (finding F-1). Exit status 0 otherwise.

The database is opened read-only; the running service is not affected.
"""

from __future__ import annotations

import argparse
import collections
import ipaddress
import sqlite3
import sys
from datetime import UTC, datetime

from ogk.modules.audit.infrastructure.store import SECURITY_IP_AAD
from ogk.platform.config import load_settings
from ogk.platform.security.cipher import FieldCipher

DEFAULT_FORGED = "192.0.2.0/24"
NO_ADDRESS = "(no address)"


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00").replace(" ", "T", 1))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def category(address: str, forged: list[ipaddress.IPv4Network | ipaddress.IPv6Network]) -> str:
    if address == NO_ADDRESS:
        return "no address recorded"
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return "not an IP address"
    if any(ip in net for net in forged if net.version == ip.version):
        return f"IPv{ip.version}, FORGED test range"
    kind = (
        "loopback"
        if ip.is_loopback
        else "private"
        if ip.is_private
        else "global"
        if ip.is_global
        else "other"
    )
    return f"IPv{ip.version}, {kind}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--since", required=True, help="UTC time, e.g. 2026-12-05T00:39:31Z")
    parser.add_argument(
        "--forged",
        action="append",
        default=None,
        help=f"forged test range to flag (repeatable; default {DEFAULT_FORGED})",
    )
    args = parser.parse_args(argv)
    since = parse_time(args.since)
    forged = [ipaddress.ip_network(n) for n in (args.forged or [DEFAULT_FORGED])]

    settings = load_settings()
    cipher = FieldCipher(settings.data_key_bytes(), settings.active_data_key_id)
    db = sqlite3.connect(f"file:{settings.database_file}?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT occurred_at, type, source_ip_enc FROM security_events ORDER BY occurred_at"
        ).fetchall()
    finally:
        db.close()

    labels: dict[str, str] = {}
    events: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    span: dict[str, list[datetime]] = {}
    for occurred_at, kind, blob in rows:
        at = parse_time(str(occurred_at))
        if at < since:
            continue
        address = cipher.decrypt_str(blob, aad=SECURITY_IP_AAD) if blob else NO_ADDRESS
        label = labels.setdefault(address, chr(ord("A") + len(labels)))
        events[label][str(kind)] += 1
        span.setdefault(label, [at, at])[1] = at

    total = sum(sum(c.values()) for c in events.values())
    print(f"security events since {since:%Y-%m-%dT%H:%M:%SZ}: {total}")
    print(f"distinct client addresses: {len(labels)}")
    forged_labels = []
    for address, label in labels.items():
        cat = category(address, forged)
        if "FORGED" in cat:
            forged_labels.append(label)
        first, last = span[label]
        kinds = ", ".join(f"{k} {n}" for k, n in sorted(events[label].items()))
        print(f"  {label}: {cat}; {first:%H:%M:%S} .. {last:%H:%M:%S}; {kinds}")
    nets = ", ".join(str(n) for n in forged)
    if forged_labels:
        print(f"FAIL: {len(forged_labels)} address(es) in a forged test range ({nets})")
        return 1
    print(f"PASS: no recorded address is in a forged test range ({nets})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
