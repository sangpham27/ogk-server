"""Read-only report aggregates over ``activity_events`` (tasks T455; US11, FR-068, FR-071, FR-140).

Aggregation runs in SQL on the blind index ``subject_index`` (HMAC-SHA256; every event for the
same subject shares one index), so the database groups and ranks without plaintext. Only the top
rows are decrypted: one ciphertext per surviving group (any row's ``subject_enc`` decrypts to the
same subject, so ``max`` picks one arbitrarily). Nothing is written and nothing is logged here.

Each window is a half-open ``[start, end)`` UTC range. The reporting service excludes UNAVAILABLE
days (DELETED or RETENTION) by passing only the DST-correct bounds of the available local days
(``TimeZone.day_bounds``); it never asks activity about a deleted or expired day, so a deleted
day's not-yet-purged events contribute nothing without activity reaching into privacy's tables
(the module boundary holds, research R-05/R-33).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.sql.elements import ColumnElement

from ogk.modules.activity.infrastructure.models import ActivityEventRow
from ogk.modules.activity.infrastructure.repositories import SUBJECT_AAD
from ogk.platform.db.uow import UnitOfWork
from ogk.platform.security.cipher import CipherError, FieldCipher
from ogk.shared.domain.value_objects import UtcInstant

TOP_N = 10

Window = tuple[UtcInstant, UtcInstant]


@dataclass(frozen=True, slots=True)
class AppRow:
    application: str
    running_time_sec: int
    launches: int


@dataclass(frozen=True, slots=True)
class DomainRow:
    domain: str
    lookups: int


@dataclass(frozen=True, slots=True)
class BlockedCounts:
    blocked_app_events: int
    blocked_domain_events: int


def _within(windows: Sequence[Window]) -> ColumnElement[bool]:
    """True when an event's ``ts`` falls in any of the half-open windows."""
    return or_(
        *(
            (ActivityEventRow.ts >= start.value) & (ActivityEventRow.ts < end.value)
            for start, end in windows
        )
    )


class ActivityReportReader:
    """The report aggregates ``reporting`` reads through ``activity.public`` (never a table)."""

    def __init__(self, cipher: FieldCipher) -> None:
        self._cipher = cipher

    def _scope(self, child_id: uuid.UUID, device_id: uuid.UUID | None) -> list[ColumnElement[bool]]:
        where: list[ColumnElement[bool]] = [ActivityEventRow.child_id == child_id]
        if device_id is not None:
            where.append(ActivityEventRow.device_id == device_id)
        return where

    def _subject(self, blob: bytes | None) -> str:
        # subject_index non-null implies subject_enc non-null (the ``subject_pair`` constraint),
        # and every grouped row is filtered on a non-null index, so this never fires in practice.
        if blob is None:  # pragma: no cover - defensive
            raise CipherError("grouped subject row has no ciphertext")
        return self._cipher.decrypt_str(blob, aad=SUBJECT_AAD)

    def query_top_apps(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        windows: Sequence[Window],
        *,
        device_id: uuid.UUID | None = None,
    ) -> list[AppRow]:
        """Top 10 applications by summed ``app_stop`` duration over the available windows, ties
        broken by application name (FR-140). Launches come from ``app_start`` for each subject."""
        if not windows:
            return []
        scope = self._scope(child_id, device_id)
        within = _within(windows)
        totals = (
            select(
                ActivityEventRow.subject_index,
                func.sum(ActivityEventRow.duration_sec).label("total"),
                func.max(ActivityEventRow.subject_enc).label("sample"),
            )
            .where(*scope, within, ActivityEventRow.type == "app_stop")
            .where(ActivityEventRow.subject_index.is_not(None))
            .group_by(ActivityEventRow.subject_index)
            .order_by(
                func.sum(ActivityEventRow.duration_sec).desc(), ActivityEventRow.subject_index
            )
            .limit(TOP_N)
        )
        rows = uow.session.execute(totals).all()
        if not rows:
            return []
        indexes = [index for index, _total, _sample in rows]
        launches = dict(
            uow.session.execute(
                select(ActivityEventRow.subject_index, func.count())
                .where(*scope, within, ActivityEventRow.type == "app_start")
                .where(ActivityEventRow.subject_index.in_(indexes))
                .group_by(ActivityEventRow.subject_index)
            ).all()
        )
        apps = [
            AppRow(
                application=self._subject(sample),
                running_time_sec=int(total),
                launches=int(launches.get(index, 0)),
            )
            for index, total, sample in rows
        ]
        apps.sort(key=lambda a: (-a.running_time_sec, a.application))
        return apps

    def query_top_domains(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        windows: Sequence[Window],
        *,
        device_id: uuid.UUID | None = None,
    ) -> list[DomainRow]:
        """Top 10 domains by ``dns_lookup`` count over the available windows, ties broken
        alphabetically (FR-071)."""
        if not windows:
            return []
        scope = self._scope(child_id, device_id)
        counts = (
            select(
                ActivityEventRow.subject_index,
                func.count().label("lookups"),
                func.max(ActivityEventRow.subject_enc).label("sample"),
            )
            .where(*scope, _within(windows), ActivityEventRow.type == "domain_query")
            .where(ActivityEventRow.subject_index.is_not(None))
            .group_by(ActivityEventRow.subject_index)
            .order_by(func.count().desc(), ActivityEventRow.subject_index)
            .limit(TOP_N)
        )
        rows = uow.session.execute(counts).all()
        domains = [
            DomainRow(domain=self._subject(sample), lookups=int(lookups))
            for _index, lookups, sample in rows
        ]
        domains.sort(key=lambda d: (-d.lookups, d.domain))
        return domains

    def query_blocked_counts(
        self,
        uow: UnitOfWork,
        child_id: uuid.UUID,
        window: Window,
        *,
        device_id: uuid.UUID | None = None,
    ) -> BlockedCounts:
        """``blocked_app`` and ``blocked_domain`` counts within one available local day's window."""
        rows = dict(
            uow.session.execute(
                select(ActivityEventRow.type, func.count())
                .where(
                    *self._scope(child_id, device_id),
                    _within([window]),
                    ActivityEventRow.type.in_(("blocked_app", "blocked_domain")),
                )
                .group_by(ActivityEventRow.type)
            ).all()
        )
        return BlockedCounts(
            blocked_app_events=int(rows.get("blocked_app", 0)),
            blocked_domain_events=int(rows.get("blocked_domain", 0)),
        )
