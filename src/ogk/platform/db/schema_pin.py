"""The structure of the approved staging revision, and how a database is compared with it (T257).

A revision number alone proves little: a database can report ``0001`` and still lack a trigger,
and revision ``0001`` itself could be edited. So every table, index, view, and trigger is
compared with a pinned fingerprint.

Definitions are compared as SQL **tokens**, so whitespace, comments, ASCII letter case, and
optional identifier quotes do not matter. Everything else does, because it can change behaviour:
string literals exactly, non-ASCII letter case (SQLite folds ASCII only), the order of columns
(positional ``INSERT`` and ``SELECT *``), of constraints, and of columns in keys and indexes,
types, ``NOT NULL``, defaults, collations, ``CHECK`` and ``UNIQUE`` constraints, foreign keys and
their actions, and trigger conditions and bodies. A difference in constraint order is therefore
refused even where it would be harmless: the comparison fails closed.

Changing the fingerprint is a reviewed change that needs the same approval as changing the
approved revision.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping

# (object type, name) -> digest of its normalised definition.
Fingerprint = Mapping[tuple[str, str], str]

_TOKEN = re.compile(
    r"""(?P<skip>\s+|--[^\n]*|/\*.*?\*/)
    |(?P<string>'(?:[^']|'')*')
    |(?P<quoted>"(?:[^"]|"")*"|`[^`]*`|\[[^\]]*\])
    |(?P<word>\w+)
    |(?P<symbol><>|!=|<=|>=|==|\|\||<<|>>|.)""",
    re.DOTALL | re.VERBOSE,
)
_PLAIN_NAME = re.compile(r"[A-Za-z_]\w*")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _tokens(sql: str) -> list[str]:
    tokens: list[str] = []
    for match in _TOKEN.finditer(sql):
        kind, part = match.lastgroup, match.group(0)
        if kind == "skip":
            continue
        if kind == "string":
            tokens.append(part)
            continue
        if kind == "quoted" and _PLAIN_NAME.fullmatch(part[1:-1]):
            part = part[1:-1]
        tokens.append(part.translate(_ASCII_LOWER))
    return tokens


def definition_digest(kind: str, sql: str) -> str:
    return hashlib.sha256(json.dumps([kind, _tokens(sql)]).encode("utf-8")).hexdigest()


def fingerprint(objects: Iterable[tuple[str, str, str | None]]) -> dict[tuple[str, str], str]:
    """From ``(type, name, sql)`` rows of ``sqlite_master``.

    SQLite's own objects are left out. Automatic indexes carry no SQL; the table constraints
    that create them are part of the table definition.
    """
    return {
        (kind, name): definition_digest(kind, sql or "")
        for kind, name, sql in objects
        if not name.startswith("sqlite_")
    }


def differences(actual: Fingerprint, approved: Fingerprint) -> list[str]:
    """What differs. Only names from the approved structure are repeated."""
    found = [f"missing {kind} {name}" for kind, name in sorted(approved.keys() - actual.keys())]
    found += [
        f"changed {kind} {name}"
        for kind, name in sorted(approved.keys() & actual.keys())
        if actual[kind, name] != approved[kind, name]
    ]
    unexpected = len(actual.keys() - approved.keys())
    if unexpected:
        found.append(f"{unexpected} unexpected object(s)")
    return found


# Revision 0001 on an empty database (migrations/versions/0001_identity_audit.py).
APPROVED_SCHEMA: Fingerprint = {
    ("index", "ix_admin_audit_records_occurred_at"): (
        "78c4d4ff87f94f41a59340d0ec2b41627410f22700bcae5b1bcaf86f9c4019e6"
    ),
    ("index", "ix_policy_audit_records_child_id_occurred_at"): (
        "d3f0088c059460c2f38c87a0772583e40b9d6dcd485e990469b6f6e53bb79545"
    ),
    ("index", "ix_security_events_occurred_at"): (
        "b44cb8acfa9074443be79754af3146637c1bbe192ffe829d24743db015be8aac"
    ),
    ("index", "ix_sessions_user_id_revoked_at"): (
        "2b4edbb71f2ecaeb103e65a1976e1d83a2612ef411694330bae80e4c52ac305a"
    ),
    ("table", "admin_audit_records"): (
        "672b987ea7c6cc4679e0e263c65566d28301d8e13defdaca796d8d2c2a72e185"
    ),
    ("table", "alembic_version"): (
        "f7eff0264b15271609d061da746bc971cfcde22f150a33eab135e60429226a85"
    ),
    ("table", "job_leases"): ("8e36b4505a72fac45add79e6fadb1dc098040da9cbf244dde2dd5702761020e8"),
    ("table", "policy_audit_records"): (
        "eaf73a6542f9dd0641bf6746f6590d6bce180bb3e469b2aa32cb0b000f596b9c"
    ),
    ("table", "security_events"): (
        "8a7a0b11874f1f39d28a70f852a20b0693e19eb10beaedda1bf66cf9b2699a65"
    ),
    ("table", "sessions"): ("32dbb4268a37a5d9fdbcb03e42562091ce6c884c1533429dffb310da1a654769"),
    ("table", "users"): ("a0d2347309fad40c122a51e802c3b8c39934027466cf09f7e4fa6b3d0cd38fbc"),
    ("trigger", "admin_audit_records_no_update"): (
        "f69c47c345cfac248a2329f65397e04bf569c3c974d3c3dfa2682d6245d09156"
    ),
    ("trigger", "admin_audit_records_retention_only"): (
        "ff127fbadc586baa46e58b374e038b3467f6a9e059537acf41559744b40f77a7"
    ),
    ("trigger", "policy_audit_records_no_delete"): (
        "24fb6409efda4ab2a3b1908660870099cbd572bf1613ab7dea1d2e707f977666"
    ),
    ("trigger", "policy_audit_records_no_update"): (
        "5308fd8c380b642f8c7ab06070b6c58e7273c293d7ca070220ab1c9da887f181"
    ),
    ("trigger", "security_events_pseudonymize_only"): (
        "187544d25e0bc5c38848f0bb6e9a403808409b2b15a7f12362ff43943ad2e63e"
    ),
    ("trigger", "security_events_retention_only"): (
        "a4803169b2a915e48e902e0b44f960d0a76244ef0a91f0520cf8a1366ea9ec85"
    ),
}
