"""0005 policies: policy, classification and exemption tables; audit origin columns (T107).

Schema part of User Story 3 (data-model.md §3.4, §3.5, §3.9; research R-39 - R-41):

- the six website categories (seeded), the classification dataset (empty until User Story 4), the
  exempted resources (seeded from the Contract Pack baseline, revision 1) and the two system
  revision counters;
- policies, their immutable versions with rule and category rows, and the per-device policy state
  (created lazily by the policies module, so devices enrolled earlier need no backfill);
- ``policy_audit_records`` is rebuilt with ``origin``, ``origin_run_at`` and ``hash_version`` and
  the actor, address and origin CHECKs of constitution 1.1.0. It has had no writer before User
  Story 3, so the upgrade **aborts** if it holds any row rather than guess values for them;
- ``household_audit_records`` is rebuilt with ``origin`` and ``origin_run_at`` and hash version 3.
  Every row, its order and the hash chain are kept; the new CHECKs apply to version-3 rows only,
  so legacy rows (versions 1 and 2, including SYSTEM rows without an origin) stay valid.

Every trigger of both audit tables is re-created.

The last step is the default-policy backfill (US3.2, FR-090; R-40, R-41; T311): every live child
without a child policy gets version 1 of a frozen copy of the default profile and one
``POLICY_CREATED`` record in ``policy_audit_records``: actor ``SYSTEM``, no address, origin
``migration:0005_policies`` and ``origin_run_at`` = the start of this upgrade, chained per
household with a frozen copy of the R-40 hash formula (version 1). It needs neither the data key
(there is no address to encrypt) nor the signing key (no document is compiled), creates no
``device_policy_state`` row (that is lazy), leaves the household chain untouched, and is
idempotent (``WHERE NOT EXISTS`` per child).

The definitions are copied here rather than imported, so this revision stays a fixed snapshot;
the exemption seed is a frozen copy of docs/contract-pack/v1/exemption-baseline.json (revision 1).
The downgrade (local throwaway databases only; the VPS rolls back by restoring the backup)
restores the exact 0004 tables and refuses while an entry exists that 0004 cannot hold. The
backfill's own records are the exception: they go with the tables, and a re-upgrade writes them
again.

Raw SQL justification (Constitution V): SQLite triggers cannot be expressed through SQLAlchemy
constructs, a rebuilt table loses its triggers, and the precondition checks read row counts.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-07 12:00:00.000000
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

import ogk.platform.db.types

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Uuid = ogk.platform.db.types.UuidText
Ts = ogk.platform.db.types.UtcDateTime

HOUSEHOLD = "household_audit_records"
POLICY_AUDIT = "policy_audit_records"

# ----------------------------------------------------------------------------- reference data
CATEGORIES = (
    ("EDUCATION", "Education"),
    ("ENTERTAINMENT", "Entertainment"),
    ("SOCIAL_NETWORKING", "Social networking"),
    ("GAMING", "Gaming"),
    ("AGE_INAPPROPRIATE", "Age-inappropriate"),
    ("UNCLASSIFIED", "Unclassified"),
)
EXEMPTION_REVISION = 1
# (kind, value, include_subdomains, purpose, label): exemption-baseline.json revision 1.
EXEMPTIONS = (
    ("DOMAIN", "emergency.example", True, "EMERGENCY", "Emergency services (placeholder)"),
    ("DOMAIN", "helpline.example", True, "EMERGENCY", "Child helpline (placeholder)"),
    ("DOMAIN", "education.example", True, "EDUCATION", "School learning portal (placeholder)"),
    ("DOMAIN", "library.example", True, "EDUCATION", "Digital library (placeholder)"),
)
# Stable ids, so the seed is the same on every installation.
EXEMPTION_NAMESPACE = uuid.UUID("6f0c3a52-3c1e-5b7a-9d84-0e5c1a2b7f05")

NEW_TABLES = (  # creation order; dropped in reverse
    "domain_categories",
    "domain_classifications",
    "exempted_resources",
    "system_revisions",
    "policies",
    "policy_versions",
    "policy_app_rules",
    "policy_domain_rules",
    "policy_category_settings",
    "device_policy_state",
)

# ----------------------------------------------------------------------------- default policy
# A frozen copy of the domain default profile (ogk.modules.policies.domain.default_profile; R-41).
# A test pins both to the decided values; the domain may change later, this copy may not.
BACKFILL_ORIGIN = "migration:0005_policies"
DEFAULT_DAY_SLOTS = "000000000000111111111111111111111111111111110000"  # 22:00-06:00 restricted
DEFAULT_CONTENT: dict[str, Any] = {
    "weekday_quota_min": 120,
    "weekend_quota_min": 180,
    "schedule_slots": DEFAULT_DAY_SLOTS * 7,
    "safesearch_enabled": True,
    "categories": {
        "EDUCATION": "ALLOW",
        "ENTERTAINMENT": "ALLOW",
        "SOCIAL_NETWORKING": "ALLOW",
        "GAMING": "ALLOW",
        "AGE_INAPPROPRIATE": "BLOCK",
        "UNCLASSIFIED": "ALLOW",
    },
    "applications": [],
    "domains": [],
}
ISO_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"  # ogk.platform.db.types.UtcDateTime
POLICY_HASH_V1 = 1
GENESIS_HASH = bytes(32)

# ----------------------------------------------------------------------------- triggers
# A version is never changed, and never deleted while its policy exists, except by the account
# purge. It goes only together with its policy: through the cascade when a child or a device is
# purged (by then the policy row is already gone, so the check passes).
POLICY_VERSION_TRIGGERS = (
    """CREATE TRIGGER policy_versions_no_update BEFORE UPDATE ON policy_versions
    BEGIN SELECT RAISE(ABORT, 'policy_versions is immutable'); END""",
    """CREATE TRIGGER policy_versions_no_delete BEFORE DELETE ON policy_versions
    WHEN EXISTS (SELECT 1 FROM policies WHERE id = OLD.policy_id)
     AND NOT EXISTS (SELECT 1 FROM policies p JOIN users u ON u.id = p.parent_id
                     WHERE p.id = OLD.policy_id AND u.status = 'PURGING')
    BEGIN SELECT RAISE(ABORT, 'policy_versions is immutable (it goes only with its policy)'); END""",
)
POLICY_VERSION_TRIGGER_NAMES = ("policy_versions_no_update", "policy_versions_no_delete")

# Copied verbatim from 0001, so a downgrade restores the exact objects.
POLICY_AUDIT_TRIGGERS = (
    """CREATE TRIGGER policy_audit_records_no_update BEFORE UPDATE ON policy_audit_records
    BEGIN SELECT RAISE(ABORT, 'policy_audit_records is append-only'); END""",
    """CREATE TRIGGER policy_audit_records_no_delete BEFORE DELETE ON policy_audit_records
    WHEN NOT EXISTS (SELECT 1 FROM users WHERE id = OLD.parent_id AND status = 'PURGING')
    BEGIN SELECT RAISE(ABORT, 'policy_audit_records is append-only (delete only while purging)'); END""",
)
POLICY_AUDIT_TRIGGER_NAMES = ("policy_audit_records_no_update", "policy_audit_records_no_delete")
POLICY_AUDIT_INDEX = ("ix_policy_audit_records_child_id_occurred_at", ["child_id", "occurred_at"])

# Copied verbatim from 0004.
HOUSEHOLD_TRIGGERS = (
    """CREATE TRIGGER household_audit_records_no_update BEFORE UPDATE ON household_audit_records
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only'); END""",
    """CREATE TRIGGER household_audit_records_no_delete BEFORE DELETE ON household_audit_records
    WHEN NOT EXISTS (SELECT 1 FROM users WHERE id = OLD.parent_id AND status = 'PURGING')
    BEGIN SELECT RAISE(ABORT, 'household_audit_records is append-only (delete only while purging)'); END""",
)
HOUSEHOLD_TRIGGER_NAMES = ("household_audit_records_no_update", "household_audit_records_no_delete")
HOUSEHOLD_INDEX = ("ix_household_audit_records_parent_id_occurred_at", ["parent_id", "occurred_at"])

# ----------------------------------------------------------------------------- household audit
HOUSEHOLD_ACTIONS = (
    "action IN ('PASSWORD_CHANGED','PROFILE_UPDATED','CHILD_CREATED','CHILD_UPDATED',"
    "'CHILD_DELETED','ENROLLMENT_CODE_ISSUED','DEVICE_ENROLLED','DEVICE_RENAMED',"
    "'DEVICE_REVOKED','DEVICE_REMOVED')"
)
HOUSEHOLD_ACTOR_IDENTITY = (
    "(actor_type = 'PARENT' AND actor_user_id IS NOT NULL AND actor_device_id IS NULL)"
    " OR (actor_type = 'DEVICE' AND actor_device_id IS NOT NULL AND actor_user_id IS NULL)"
    " OR (actor_type = 'SYSTEM' AND actor_user_id IS NULL AND actor_device_id IS NULL)"
)
# The refresh-reuse revocation (constitution 1.1.0, R-39): a DEVICE entry, never refused for
# lack of an address.
REFRESH_REUSE = (
    "actor_type = 'DEVICE' AND action = 'DEVICE_REVOKED' AND coalesce(origin, '') = 'refresh-reuse'"
)
# Version 3 only: SYSTEM names its migration or job and has no address; the reuse revocation
# names 'refresh-reuse'; every other entry has no origin. Versions 1 and 2 have none.
HOUSEHOLD_ORIGIN = (
    "(hash_version <> 3 AND origin IS NULL) OR (hash_version = 3 AND ("
    "(actor_type = 'SYSTEM' AND origin IS NOT NULL AND origin <> 'refresh-reuse'"
    " AND source_ip_enc IS NULL)"
    " OR (actor_type <> 'SYSTEM' AND origin IS NULL)"
    f" OR ({REFRESH_REUSE})))"
)
HOUSEHOLD_SOURCE_IP = (
    f"source_ip_enc IS NOT NULL OR actor_type = 'SYSTEM' OR (hash_version = 3 AND {REFRESH_REUSE})"
)
ORIGIN_RUN_AT = "(origin IS NULL) = (origin_run_at IS NULL)"
HOUSEHOLD_COLUMNS = (
    "id, parent_id, seq, action, target_type, target_id, actor_type, actor_user_id,"
    " actor_device_id, occurred_at, source_ip_enc, previous_value, new_value, prev_hash,"
    " record_hash, hash_version"
)

# ----------------------------------------------------------------------------- policy audit
POLICY_AUDIT_ACTIONS = (
    "action IN ('POLICY_CREATED','POLICY_PUBLISHED','OVERRIDE_CREATED','OVERRIDE_REMOVED',"
    "'DATASET_CHANGED')"
)


# ----------------------------------------------------------------------------- helpers
def _count(sql: str) -> int:
    return int(op.get_bind().exec_driver_sql(sql).scalar_one())


def _household_columns(*, origin: bool) -> list[sa.Column[object]]:
    columns: list[sa.Column[object]] = [
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", Uuid(length=36), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("actor_user_id", Uuid(length=36), nullable=True),
        sa.Column("actor_device_id", Uuid(length=36), nullable=True),
        sa.Column("occurred_at", Ts(length=27), nullable=False),
        sa.Column("source_ip_enc", sa.LargeBinary(), nullable=True),
    ]
    if origin:
        columns += [
            sa.Column("origin", sa.String(length=64), nullable=True),
            sa.Column("origin_run_at", Ts(length=27), nullable=True),
        ]
    return [
        *columns,
        sa.Column("previous_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("prev_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("record_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("hash_version", sa.Integer(), nullable=False),
    ]


def _create_household(name: str, *, version_3: bool) -> None:
    """The 0005 definition, or (``version_3=False``) the exact 0004 definition.

    SQLAlchemy renders constraints in the order they are created, so the shared ones come first.
    """
    common = [
        sa.CheckConstraint(HOUSEHOLD_ACTIONS, name=op.f("ck_household_audit_records_action")),
        sa.CheckConstraint(
            "target_type IN ('PARENT_ACCOUNT','CHILD','DEVICE','ENROLLMENT_CODE')",
            name=op.f("ck_household_audit_records_target_type"),
        ),
        sa.CheckConstraint(
            "actor_type IN ('PARENT','DEVICE','SYSTEM')",
            name=op.f("ck_household_audit_records_actor_type"),
        ),
        sa.CheckConstraint(
            HOUSEHOLD_ACTOR_IDENTITY, name=op.f("ck_household_audit_records_actor_identity")
        ),
    ]
    if version_3:
        checks = [
            sa.CheckConstraint(
                HOUSEHOLD_SOURCE_IP, name=op.f("ck_household_audit_records_actor_has_source_ip")
            ),
            sa.CheckConstraint(
                "hash_version IN (1, 2, 3)", name=op.f("ck_household_audit_records_hash_version")
            ),
            sa.CheckConstraint(
                "hash_version IN (2, 3) OR actor_type = 'PARENT'",
                name=op.f("ck_household_audit_records_hash_version_1_is_parent"),
            ),
            sa.CheckConstraint(HOUSEHOLD_ORIGIN, name=op.f("ck_household_audit_records_origin")),
            sa.CheckConstraint(
                ORIGIN_RUN_AT, name=op.f("ck_household_audit_records_origin_run_at")
            ),
        ]
    else:
        checks = [
            sa.CheckConstraint(
                "actor_type = 'SYSTEM' OR source_ip_enc IS NOT NULL",
                name=op.f("ck_household_audit_records_actor_has_source_ip"),
            ),
            sa.CheckConstraint(
                "hash_version IN (1, 2)", name=op.f("ck_household_audit_records_hash_version")
            ),
            sa.CheckConstraint(
                "hash_version = 2 OR actor_type = 'PARENT'",
                name=op.f("ck_household_audit_records_hash_version_1_is_parent"),
            ),
        ]
    op.create_table(
        name,
        *_household_columns(origin=version_3),
        *common,
        *checks,
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["users.id"],
            name=op.f("fk_household_audit_records_parent_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_household_audit_records")),
        sa.UniqueConstraint(
            "parent_id", "seq", name=op.f("uq_household_audit_records_parent_id_seq")
        ),
    )


def _rebuild_household(*, version_3: bool) -> None:
    """Recreate the table, copying every row in its original order (as 0004 did)."""
    old = f"_{HOUSEHOLD}_before_0005_change"
    for name in HOUSEHOLD_TRIGGER_NAMES:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index(HOUSEHOLD_INDEX[0], table_name=HOUSEHOLD)
    op.rename_table(HOUSEHOLD, old)
    _create_household(HOUSEHOLD, version_3=version_3)
    op.execute(
        f"INSERT INTO {HOUSEHOLD} ({HOUSEHOLD_COLUMNS})"  # noqa: S608 - fixed names
        f" SELECT {HOUSEHOLD_COLUMNS} FROM {old} ORDER BY rowid"
    )
    copied = _count(f"SELECT count(*) FROM {HOUSEHOLD}")  # noqa: S608 - fixed names
    original = _count(f"SELECT count(*) FROM {old}")  # noqa: S608 - fixed names
    if copied != original:  # pragma: no cover - defensive; the transaction is rolled back
        raise RuntimeError(f"0005: copied {copied} of {original} rows of {HOUSEHOLD}")
    op.drop_table(old)
    op.create_index(HOUSEHOLD_INDEX[0], HOUSEHOLD, HOUSEHOLD_INDEX[1])
    for ddl in HOUSEHOLD_TRIGGERS:
        op.execute(ddl)


def _create_policy_audit(*, version_1: bool) -> None:
    """The 0005 definition (hash formula 1), or (``version_1=False``) the exact 0001 one."""
    columns: list[sa.Column[object]] = [
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("policy_id", Uuid(length=36), nullable=False),
        sa.Column("device_id", Uuid(length=36), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=True),
        sa.Column("actor_user_id", Uuid(length=36), nullable=True),
        sa.Column("actor_role", sa.String(length=16), nullable=False),
        sa.Column("occurred_at", Ts(length=27), nullable=False),
        sa.Column("source_ip_enc", sa.LargeBinary(), nullable=True),
    ]
    if version_1:
        columns += [
            sa.Column("origin", sa.String(length=64), nullable=True),
            sa.Column("origin_run_at", Ts(length=27), nullable=True),
        ]
    columns += [
        sa.Column("previous_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=True),
        sa.Column("prev_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("record_hash", sa.LargeBinary(length=32), nullable=False),
    ]
    if version_1:
        columns.append(sa.Column("hash_version", sa.Integer(), nullable=False))
    columns.append(sa.Column("created_at", Ts(length=27), nullable=False))
    action = sa.CheckConstraint(
        POLICY_AUDIT_ACTIONS
        if version_1
        # 0001 wrote the list on one line; kept so the downgrade restores the same text.
        else "action IN ('POLICY_CREATED','POLICY_PUBLISHED','OVERRIDE_CREATED','OVERRIDE_REMOVED','DATASET_CHANGED')",
        name=op.f("ck_policy_audit_records_action"),
    )  # created first: SQLAlchemy renders constraints in creation order
    if version_1:
        checks = [
            sa.CheckConstraint(
                "(actor_role = 'SYSTEM') = (source_ip_enc IS NULL)",
                name=op.f("ck_policy_audit_records_actor_has_source_ip"),
            ),
            sa.CheckConstraint(
                "actor_role IN ('PARENT','ADMIN','SYSTEM')",
                name=op.f("ck_policy_audit_records_actor_role"),
            ),
            sa.CheckConstraint(
                "(actor_role = 'SYSTEM') = (origin IS NOT NULL)",
                name=op.f("ck_policy_audit_records_origin"),
            ),
            sa.CheckConstraint(ORIGIN_RUN_AT, name=op.f("ck_policy_audit_records_origin_run_at")),
            sa.CheckConstraint(
                "hash_version IN (1)", name=op.f("ck_policy_audit_records_hash_version")
            ),
        ]
    else:
        checks = [
            sa.CheckConstraint(
                "actor_role = 'SYSTEM' OR source_ip_enc IS NOT NULL",
                name=op.f("ck_policy_audit_records_actor_has_source_ip"),
            ),
            sa.CheckConstraint(
                "actor_role IN ('PARENT','ADMIN','SYSTEM')",
                name=op.f("ck_policy_audit_records_actor_role"),
            ),
        ]
    op.create_table(
        POLICY_AUDIT,
        *columns,
        action,
        *checks,
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["users.id"],
            name=op.f("fk_policy_audit_records_parent_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_policy_audit_records")),
        sa.UniqueConstraint("parent_id", "seq", name=op.f("uq_policy_audit_records_parent_id_seq")),
    )


def _replace_policy_audit(*, version_1: bool) -> None:
    """Drop and recreate the (empty) table with its index and triggers."""
    for name in POLICY_AUDIT_TRIGGER_NAMES:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index(POLICY_AUDIT_INDEX[0], table_name=POLICY_AUDIT)
    op.drop_table(POLICY_AUDIT)
    _create_policy_audit(version_1=version_1)
    op.create_index(POLICY_AUDIT_INDEX[0], POLICY_AUDIT, POLICY_AUDIT_INDEX[1])
    for ddl in POLICY_AUDIT_TRIGGERS:
        op.execute(ddl)


# ----------------------------------------------------------------------------- new tables
def _create_classification_tables() -> None:
    op.create_table(
        "domain_categories",
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "code IN ('EDUCATION','ENTERTAINMENT','SOCIAL_NETWORKING','GAMING',"
            "'AGE_INAPPROPRIATE','UNCLASSIFIED')",
            name=op.f("ck_domain_categories_code"),
        ),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_domain_categories")),
    )
    op.create_table(
        "domain_classifications",
        sa.Column("domain", sa.String(length=253), nullable=False),
        sa.Column("category_code", sa.String(length=32), nullable=False),
        sa.Column("updated_by_user_id", Uuid(length=36), nullable=True),
        sa.Column("updated_at", Ts(length=27), nullable=False),
        # Absence means unclassified, so the dataset never stores UNCLASSIFIED.
        sa.CheckConstraint(
            "category_code <> 'UNCLASSIFIED'", name=op.f("ck_domain_classifications_classified")
        ),
        sa.ForeignKeyConstraint(
            ["category_code"],
            ["domain_categories.code"],
            name=op.f("fk_domain_classifications_category_code_domain_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name=op.f("fk_domain_classifications_updated_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("domain", name=op.f("pk_domain_classifications")),
    )
    op.create_index(
        "ix_domain_classifications_category_code", "domain_classifications", ["category_code"]
    )
    op.create_table(
        "exempted_resources",
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("value", sa.String(length=253), nullable=False),
        sa.Column("include_subdomains", sa.Boolean(), nullable=False),
        sa.Column("purpose", sa.String(length=16), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("created_by_user_id", Uuid(length=36), nullable=True),
        sa.CheckConstraint(
            "kind IN ('EXE_NAME','SHA256','DOMAIN')", name=op.f("ck_exempted_resources_kind")
        ),
        sa.CheckConstraint(
            "purpose IN ('EDUCATION','EMERGENCY')", name=op.f("ck_exempted_resources_purpose")
        ),
        sa.CheckConstraint(
            "include_subdomains = 0 OR kind = 'DOMAIN'",
            name=op.f("ck_exempted_resources_subdomains_only_for_domains"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_exempted_resources_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exempted_resources")),
        sa.UniqueConstraint("kind", "value", name=op.f("uq_exempted_resources_kind_value")),
    )
    op.create_table(
        "system_revisions",
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "name IN ('classification','exemptions')", name=op.f("ck_system_revisions_name")
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_system_revisions")),
    )


def _create_policy_tables() -> None:
    op.create_table(
        "policies",
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("parent_id", Uuid(length=36), nullable=False),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("scope", sa.String(length=8), nullable=False),
        sa.Column("device_id", Uuid(length=36), nullable=True),
        sa.Column("current_version", sa.Integer(), nullable=False),
        sa.Column("retired_at", Ts(length=27), nullable=True),
        sa.Column("updated_at", Ts(length=27), nullable=False),
        sa.CheckConstraint("scope IN ('CHILD','DEVICE')", name=op.f("ck_policies_scope")),
        sa.CheckConstraint(
            "(scope = 'CHILD' AND device_id IS NULL) OR (scope = 'DEVICE' AND device_id IS NOT NULL)",
            name=op.f("ck_policies_scope_device"),
        ),
        sa.CheckConstraint("current_version >= 1", name=op.f("ck_policies_current_version")),
        sa.ForeignKeyConstraint(
            ["child_id", "parent_id"],
            ["children.id", "children.parent_id"],
            name=op.f("fk_policies_child_id_children"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_policies_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_policies")),
    )
    op.create_index(
        "uq_policies_child_id_active",
        "policies",
        ["child_id"],
        unique=True,
        sqlite_where=sa.text("scope = 'CHILD' AND retired_at IS NULL"),
    )
    op.create_index(
        "uq_policies_device_id_active",
        "policies",
        ["device_id"],
        unique=True,
        sqlite_where=sa.text("scope = 'DEVICE' AND retired_at IS NULL"),
    )
    op.create_index("ix_policies_parent_id", "policies", ["parent_id"])

    op.create_table(
        "policy_versions",
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("policy_id", Uuid(length=36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("weekday_quota_min", sa.Integer(), nullable=False),
        sa.Column("weekend_quota_min", sa.Integer(), nullable=False),
        sa.Column("schedule_slots", sa.String(length=336), nullable=False),
        sa.Column("safesearch_enabled", sa.Boolean(), nullable=False),
        sa.Column("content_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("created_by_user_id", Uuid(length=36), nullable=True),
        sa.Column("created_at", Ts(length=27), nullable=False),
        sa.CheckConstraint(
            "weekday_quota_min BETWEEN 0 AND 1440",
            name=op.f("ck_policy_versions_weekday_quota_min"),
        ),
        sa.CheckConstraint(
            "weekend_quota_min BETWEEN 0 AND 1440",
            name=op.f("ck_policy_versions_weekend_quota_min"),
        ),
        sa.CheckConstraint(
            "length(schedule_slots) = 336 AND schedule_slots NOT GLOB '*[^01]*'",
            name=op.f("ck_policy_versions_schedule_slots"),
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["policies.id"],
            name=op.f("fk_policy_versions_policy_id_policies"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_policy_versions_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_policy_versions")),
        sa.UniqueConstraint(
            "policy_id", "version", name=op.f("uq_policy_versions_policy_id_version")
        ),
    )
    op.create_table(
        "policy_app_rules",
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("policy_version_id", Uuid(length=36), nullable=False),
        sa.Column("action", sa.String(length=8), nullable=False),
        sa.Column("match_type", sa.String(length=8), nullable=False),
        sa.Column("value", sa.String(length=128), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=False),
        sa.CheckConstraint("action IN ('ALLOW','BLOCK')", name=op.f("ck_policy_app_rules_action")),
        sa.CheckConstraint(
            "match_type IN ('EXE_NAME','SHA256')", name=op.f("ck_policy_app_rules_match_type")
        ),
        sa.CheckConstraint(
            "(match_type = 'EXE_NAME' AND length(value) BETWEEN 5 AND 128"
            " AND value = lower(value) AND value LIKE '%.exe')"
            " OR (match_type = 'SHA256' AND length(value) = 64"
            " AND value NOT GLOB '*[^0-9a-f]*')",
            name=op.f("ck_policy_app_rules_value"),
        ),
        sa.CheckConstraint(
            "length(reason) BETWEEN 1 AND 200", name=op.f("ck_policy_app_rules_reason")
        ),
        sa.ForeignKeyConstraint(
            ["policy_version_id"],
            ["policy_versions.id"],
            name=op.f("fk_policy_app_rules_policy_version_id_policy_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_policy_app_rules")),
        sa.UniqueConstraint(
            "policy_version_id",
            "match_type",
            "value",
            name=op.f("uq_policy_app_rules_policy_version_id_match_type_value"),
        ),
    )
    op.create_table(
        "policy_domain_rules",
        sa.Column("id", Uuid(length=36), nullable=False),
        sa.Column("policy_version_id", Uuid(length=36), nullable=False),
        sa.Column("action", sa.String(length=8), nullable=False),
        sa.Column("domain", sa.String(length=253), nullable=False),
        sa.Column("include_subdomains", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=False),
        sa.CheckConstraint(
            "action IN ('ALLOW','BLOCK')", name=op.f("ck_policy_domain_rules_action")
        ),
        sa.CheckConstraint(
            "length(domain) BETWEEN 1 AND 253 AND domain = lower(domain)",
            name=op.f("ck_policy_domain_rules_domain"),
        ),
        sa.CheckConstraint(
            "length(reason) BETWEEN 1 AND 200", name=op.f("ck_policy_domain_rules_reason")
        ),
        sa.ForeignKeyConstraint(
            ["policy_version_id"],
            ["policy_versions.id"],
            name=op.f("fk_policy_domain_rules_policy_version_id_policy_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_policy_domain_rules")),
        sa.UniqueConstraint(
            "policy_version_id",
            "domain",
            name=op.f("uq_policy_domain_rules_policy_version_id_domain"),
        ),
    )
    op.create_table(
        "policy_category_settings",
        sa.Column("policy_version_id", Uuid(length=36), nullable=False),
        sa.Column("category_code", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=8), nullable=False),
        sa.CheckConstraint(
            "action IN ('ALLOW','BLOCK')", name=op.f("ck_policy_category_settings_action")
        ),
        sa.ForeignKeyConstraint(
            ["policy_version_id"],
            ["policy_versions.id"],
            name=op.f("fk_policy_category_settings_policy_version_id_policy_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["category_code"],
            ["domain_categories.code"],
            name=op.f("fk_policy_category_settings_category_code_domain_categories"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "policy_version_id", "category_code", name=op.f("pk_policy_category_settings")
        ),
    )
    op.create_table(
        "device_policy_state",
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("policy_id", Uuid(length=36), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("effective_revision", sa.Integer(), nullable=False),
        sa.Column("classification_revision", sa.Integer(), nullable=False),
        sa.Column("exemption_revision", sa.Integer(), nullable=False),
        sa.Column("compiled_revision", sa.Integer(), nullable=True),
        sa.Column("compiled_document", sa.LargeBinary(), nullable=True),
        sa.Column("signature", sa.LargeBinary(length=64), nullable=True),
        sa.Column("signing_key_id", sa.String(length=32), nullable=True),
        sa.Column("updated_at", Ts(length=27), nullable=False),
        sa.CheckConstraint(
            "effective_revision >= 1", name=op.f("ck_device_policy_state_effective_revision")
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_device_policy_state_device_id_devices"),
            ondelete="CASCADE",
        ),
        # NO ACTION, checked at the end of the statement: a governing policy cannot be deleted
        # on its own, but a child purge may delete it together with the device states.
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["policies.id"],
            name=op.f("fk_device_policy_state_policy_id_policies"),
        ),
        sa.PrimaryKeyConstraint("device_id", name=op.f("pk_device_policy_state")),
    )
    op.create_index("ix_device_policy_state_policy_id", "device_policy_state", ["policy_id"])
    for ddl in POLICY_VERSION_TRIGGERS:
        op.execute(ddl)


def _seed() -> None:
    categories = sa.table("domain_categories", sa.column("code"), sa.column("label"))
    op.bulk_insert(categories, [{"code": c, "label": label} for c, label in CATEGORIES])
    exemptions = sa.table(
        "exempted_resources",
        sa.column("id", Uuid(length=36)),
        sa.column("kind"),
        sa.column("value"),
        sa.column("include_subdomains", sa.Boolean()),
        sa.column("purpose"),
        sa.column("label"),
    )
    op.bulk_insert(
        exemptions,
        [
            {
                "id": uuid.uuid5(EXEMPTION_NAMESPACE, f"{kind}:{value}"),
                "kind": kind,
                "value": value,
                "include_subdomains": subdomains,
                "purpose": purpose,
                "label": label,
            }
            for kind, value, subdomains, purpose, label in EXEMPTIONS
        ],
    )
    revisions = sa.table("system_revisions", sa.column("name"), sa.column("revision"))
    op.bulk_insert(
        revisions,
        [
            {"name": "classification", "revision": 0},
            {"name": "exemptions", "revision": EXEMPTION_REVISION},
        ],
    )


# ----------------------------------------------------------------------------- backfill
def _canonical(value: Any) -> bytes:
    """A frozen copy of canonical JSON (R-17) for the values written here: ASCII strings,
    integers, booleans, null, lists and objects. Keys sorted, no whitespace, UTF-8."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _policy_record_hash(prev_hash: bytes, fields: dict[str, Any]) -> bytes:
    """A frozen copy of the R-40 policy chain formula, hash version 1:
    SHA-256(prev_hash || canonical_json(every column but the hashes))."""
    return hashlib.sha256(prev_hash + _canonical(fields)).digest()


def backfill_default_policies(bind: sa.Connection, run_at: dt.datetime) -> int:
    """Give every live child without a child policy the default v1 and its SYSTEM record;
    returns how many children were backfilled. Idempotent: a second run creates nothing."""
    at = run_at.astimezone(dt.UTC).strftime(ISO_FORMAT)
    new_value = _canonical(DEFAULT_CONTENT).decode("utf-8")
    content_hash = hashlib.sha256(new_value.encode("utf-8")).digest()
    no_child_policy = (
        "NOT EXISTS (SELECT 1 FROM policies p WHERE p.child_id = {child} AND p.scope = 'CHILD'"
        " AND p.retired_at IS NULL)"
    )
    children = bind.exec_driver_sql(
        "SELECT c.parent_id, c.id FROM children c WHERE c.deleted_at IS NULL AND "  # noqa: S608
        + no_child_policy.format(child="c.id")
        + " ORDER BY c.parent_id, c.created_at, c.id"
    ).fetchall()
    created = 0
    for parent_id, child_id in children:
        policy_id, version_id, record_id = (str(uuid.uuid4()) for _ in range(3))
        inserted = bind.exec_driver_sql(
            "INSERT INTO policies (id, parent_id, child_id, scope, device_id, current_version,"
            " retired_at, updated_at) SELECT ?, ?, ?, 'CHILD', NULL, 1, NULL, ? WHERE "
            + no_child_policy.format(child="?"),
            (policy_id, parent_id, child_id, at, child_id),
        ).rowcount
        if inserted != 1:  # pragma: no cover - a concurrent writer; the upgrade holds the lock
            continue
        bind.exec_driver_sql(
            "INSERT INTO policy_versions (id, policy_id, version, weekday_quota_min,"
            " weekend_quota_min, schedule_slots, safesearch_enabled, content_hash,"
            " created_by_user_id, created_at) VALUES (?, ?, 1, ?, ?, ?, ?, ?, NULL, ?)",
            (
                version_id,
                policy_id,
                DEFAULT_CONTENT["weekday_quota_min"],
                DEFAULT_CONTENT["weekend_quota_min"],
                DEFAULT_CONTENT["schedule_slots"],
                int(DEFAULT_CONTENT["safesearch_enabled"]),
                content_hash,
                at,
            ),
        )
        for code, action in DEFAULT_CONTENT["categories"].items():
            bind.exec_driver_sql(
                "INSERT INTO policy_category_settings (policy_version_id, category_code, action)"
                " VALUES (?, ?, ?)",
                (version_id, code, action),
            )
        last = bind.exec_driver_sql(
            f"SELECT seq, record_hash FROM {POLICY_AUDIT} WHERE parent_id = ?"  # noqa: S608
            " ORDER BY seq DESC LIMIT 1",
            (parent_id,),
        ).first()
        seq, prev_hash = (1, GENESIS_HASH) if last is None else (last[0] + 1, bytes(last[1]))
        fields: dict[str, Any] = {
            "id": record_id,
            "parent_id": parent_id,
            "seq": seq,
            "child_id": child_id,
            "policy_id": policy_id,
            "device_id": None,
            "action": "POLICY_CREATED",
            "policy_version": 1,
            "actor_user_id": None,
            "actor_role": "SYSTEM",
            "occurred_at": at,
            "source_ip": None,
            "previous_value": None,
            "new_value": new_value,
            "origin": BACKFILL_ORIGIN,
            "origin_run_at": at,
            "hash_version": POLICY_HASH_V1,
            "created_at": at,
        }
        bind.exec_driver_sql(
            f"INSERT INTO {POLICY_AUDIT} (id, parent_id, seq, child_id, policy_id, device_id,"  # noqa: S608
            " action, policy_version, actor_user_id, actor_role, occurred_at, source_ip_enc,"
            " origin, origin_run_at, previous_value, new_value, prev_hash, record_hash,"
            " hash_version, created_at)"
            " VALUES (?, ?, ?, ?, ?, NULL, 'POLICY_CREATED', 1, NULL, 'SYSTEM', ?, NULL, ?, ?,"
            " NULL, ?, ?, ?, ?, ?)",
            (
                record_id,
                parent_id,
                seq,
                child_id,
                policy_id,
                at,
                BACKFILL_ORIGIN,
                at,
                new_value,
                prev_hash,
                _policy_record_hash(prev_hash, fields),
                POLICY_HASH_V1,
                at,
            ),
        )
        created += 1
    return created


# ----------------------------------------------------------------------------- revision
def upgrade() -> None:
    run_at = dt.datetime.now(dt.UTC)  # origin_run_at of every backfill record
    rows = _count(f"SELECT count(*) FROM {POLICY_AUDIT}")  # noqa: S608 - fixed name
    if rows:
        raise RuntimeError(
            f"0005: {POLICY_AUDIT} holds {rows} row(s) but had no writer before User Story 3;"
            " refusing to rebuild it. Restore the pre-update backup and investigate."
        )
    _create_classification_tables()
    _create_policy_tables()
    _seed()
    _replace_policy_audit(version_1=True)
    _rebuild_household(version_3=True)
    backfill_default_policies(op.get_bind(), run_at)


def downgrade() -> None:
    """Local throwaway databases only. Refuses while 0004 cannot hold an existing audit entry;
    the backfill's own records go with the tables (a re-upgrade writes them again)."""
    policy_rows = _count(
        f"SELECT count(*) FROM {POLICY_AUDIT}"  # noqa: S608 - fixed names
        f" WHERE coalesce(origin, '') <> '{BACKFILL_ORIGIN}'"
    )
    v3_rows = _count(f"SELECT count(*) FROM {HOUSEHOLD} WHERE hash_version = 3")  # noqa: S608
    if policy_rows or v3_rows:
        raise RuntimeError(
            f"0005 downgrade refused: {POLICY_AUDIT} holds {policy_rows} row(s) and {HOUSEHOLD}"
            f" holds {v3_rows} hash version 3 row(s), which 0004 cannot hold."
        )
    _rebuild_household(version_3=False)
    _replace_policy_audit(version_1=False)
    for name in POLICY_VERSION_TRIGGER_NAMES:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    for table in reversed(NEW_TABLES):
        op.drop_table(table)
