"""0007 activity events: the event table and its idempotency records (T146).

Schema part of User Story 5 (data-model.md §3.6; research R-58):

- ``activity_events`` holds the seven permitted fields only, plus a surrogate key. ``subject`` is
  stored as ``subject_enc`` (AES-GCM with the field key, AAD ``activity_events.subject``) and
  ``subject_index`` (HMAC-SHA256 with the index key), both NULL exactly when the subject is empty.
  ``duration_sec`` is non-zero only for ``app_stop`` (Contract Pack v1.4.1).
- ``event_sync_records`` holds the contract's dedup key ``(device_id, event_id)`` for ACCEPTED and
  DISCARDED events, separate from the event; REJECTED events are not recorded.

DDL only: no data is read or written, so no key is needed. The privacy tables formerly planned
here are created by 0009 (Story 8, T147). The downgrade (local throwaway databases only; the VPS
rolls back by restoring the backup) drops both tables with their rows.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-12 09:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import ogk.platform.db.types

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Uuid = ogk.platform.db.types.UuidText
Ts = ogk.platform.db.types.UtcDateTime

EVENT_TYPES = (
    "app_start",
    "app_stop",
    "domain_query",
    "blocked_app",
    "blocked_domain",
    "quota_warning",
    "locked",
    "unlock_request",
    "override_granted",
)


def upgrade() -> None:
    types = ", ".join(f"'{t}'" for t in EVENT_TYPES)
    op.create_table(
        "activity_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ts", Ts(length=27), nullable=False),
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("child_id", Uuid(length=36), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("subject_enc", sa.LargeBinary(), nullable=True),
        sa.Column("subject_index", sa.LargeBinary(length=32), nullable=True),
        sa.Column("duration_sec", sa.Integer(), nullable=False),
        sa.Column("policy_id", Uuid(length=36), nullable=False),
        sa.CheckConstraint(f"type IN ({types})", name=op.f("ck_activity_events_type")),
        sa.CheckConstraint(
            "duration_sec BETWEEN 0 AND 86400", name=op.f("ck_activity_events_duration_sec")
        ),
        sa.CheckConstraint(
            "duration_sec = 0 OR type = 'app_stop'",
            name=op.f("ck_activity_events_duration_only_app_stop"),
        ),
        sa.CheckConstraint(
            "(subject_enc IS NULL) = (subject_index IS NULL)",
            name=op.f("ck_activity_events_subject_pair"),
        ),
        sa.CheckConstraint(
            "subject_index IS NULL OR length(subject_index) = 32",
            name=op.f("ck_activity_events_subject_index_length"),
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_activity_events_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["child_id"],
            ["children.id"],
            name=op.f("fk_activity_events_child_id_children"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["policies.id"],
            name=op.f("fk_activity_events_policy_id_policies"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_events")),
    )
    op.create_index("ix_activity_events_child_id_ts", "activity_events", ["child_id", "ts"])
    op.create_index("ix_activity_events_device_id_ts", "activity_events", ["device_id", "ts"])
    op.create_index(
        "ix_activity_events_report",
        "activity_events",
        ["child_id", "type", "ts", "subject_index", "duration_sec"],
    )
    op.create_index("ix_activity_events_ts", "activity_events", ["ts"])

    op.create_table(
        "event_sync_records",
        sa.Column("device_id", Uuid(length=36), nullable=False),
        sa.Column("event_id", Uuid(length=36), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("event_ts", Ts(length=27), nullable=False),
        sa.Column("activity_event_id", sa.Integer(), nullable=True),
        sa.Column("received_at", Ts(length=27), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('ACCEPTED', 'DISCARDED')", name=op.f("ck_event_sync_records_outcome")
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_event_sync_records_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["activity_event_id"],
            ["activity_events.id"],
            name=op.f("fk_event_sync_records_activity_event_id_activity_events"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("device_id", "event_id", name=op.f("pk_event_sync_records")),
    )
    op.create_index("ix_event_sync_records_event_ts", "event_sync_records", ["event_ts"])


def downgrade() -> None:
    op.drop_index("ix_event_sync_records_event_ts", table_name="event_sync_records")
    op.drop_table("event_sync_records")
    for name in (
        "ix_activity_events_ts",
        "ix_activity_events_report",
        "ix_activity_events_device_id_ts",
        "ix_activity_events_child_id_ts",
    ):
        op.drop_index(name, table_name="activity_events")
    op.drop_table("activity_events")
