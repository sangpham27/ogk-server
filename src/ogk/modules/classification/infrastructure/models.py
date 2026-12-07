"""ORM models for website categories and the classification dataset (data-model.md §3.5; 0005).

The six categories are reference data seeded by migration 0005. The dataset is empty until User
Story 4 seeds it; a domain without a row is unclassified. ``system_revisions`` counts dataset and
exemption changes; each change also bumps the affected devices' effective revision.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ogk.platform.db.base import Base
from ogk.platform.db.types import UtcDateTime, UuidText

CATEGORY_CODES = (
    "EDUCATION",
    "ENTERTAINMENT",
    "SOCIAL_NETWORKING",
    "GAMING",
    "AGE_INAPPROPRIATE",
    "UNCLASSIFIED",
)
SYSTEM_REVISION_NAMES = ("classification", "exemptions")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


class DomainCategoryRow(Base):
    __tablename__ = "domain_categories"
    __table_args__ = (CheckConstraint(_in("code", CATEGORY_CODES), name="code"),)

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    label: Mapped[str] = mapped_column(String(64))


class DomainClassificationRow(Base):
    __tablename__ = "domain_classifications"
    __table_args__ = (
        # Absence means unclassified, so the dataset never stores UNCLASSIFIED.
        CheckConstraint("category_code <> 'UNCLASSIFIED'", name="classified"),
        Index("ix_domain_classifications_category_code", "category_code"),
    )

    domain: Mapped[str] = mapped_column(String(253), primary_key=True)
    category_code: Mapped[str] = mapped_column(
        String(32), ForeignKey("domain_categories.code", ondelete="RESTRICT")
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UuidText(), ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[dt.datetime] = mapped_column(UtcDateTime())


class SystemRevisionRow(Base):
    __tablename__ = "system_revisions"
    __table_args__ = (CheckConstraint(_in("name", SYSTEM_REVISION_NAMES), name="name"),)

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer())
