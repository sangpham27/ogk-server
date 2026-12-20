"""Report HTTP routes (tasks T217; US11, Contract Pack v1.9.0).

Four parent routes (a PARENT session; an administrator is 403, a child-view or device token 401;
another household's child or a device not the child's is 404; a bad range is 422) and their four
``/child-view/reports/*`` twins (a child-view token only, scoped to its own child). Both call the
one ``ReportQueryService`` with the same arguments, so the bodies are byte-for-byte identical
(SC-041). A DEBUG sentinel marks entry and exit; it never logs a subject or a domain (FR-141).
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query

from ogk.modules.reporting.application.report_query_service import ReportQueryService
from ogk.modules.reporting.presentation.models import (
    BlockedCountsReport,
    ScreenTimeReport,
    TopApplicationsReport,
    TopDomainsReport,
)
from ogk.modules.reporting.presentation.responses import (
    blocked_counts_view,
    screen_time_view,
    top_applications_view,
    top_domains_view,
)
from ogk.platform.db.uow import UnitOfWork, UnitOfWorkFactory
from ogk.platform.web.auth_guards import (
    ChildViewPrincipal,
    SessionPrincipal,
    require_child_view,
    require_session,
)
from ogk.shared.domain.value_objects import ChildViewScope, OwnerScope, ParentScope

logger = logging.getLogger("ogk.reporting")

ParentSession = Annotated[SessionPrincipal, Depends(require_session("PARENT"))]
ChildViewBearer = Annotated[ChildViewPrincipal, Depends(require_child_view)]
# Query parameters are optional at the HTTP layer so the service can decide ownership (404) before
# validating them (422): a missing or malformed range on another household's child is still 404
# (NFR-004). The service enforces that the range (and screen-time's period) is present and valid.
Period = Annotated[Literal["daily", "weekly"] | None, Query()]
FromDate = Annotated[dt.date | None, Query(alias="from")]
ToDate = Annotated[dt.date | None, Query(alias="to")]
DeviceFilter = Annotated[uuid.UUID | None, Query(alias="device_id")]


def _sentinel(name: str, child_id: uuid.UUID, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Run a read with an entry/exit DEBUG sentinel (no subject or domain ever logged, FR-141)."""
    logger.debug("report.%s enter child=%s", name, child_id)
    body = fn()
    logger.debug("report.%s exit child=%s", name, child_id)
    return body


def build_report_router(service: ReportQueryService, uow: UnitOfWorkFactory) -> APIRouter:
    """The four parent report routes."""
    router = APIRouter(tags=["reports"])

    def run(fn: Callable[[UnitOfWork], dict[str, Any]]) -> dict[str, Any]:
        return uow.run(fn, write=False)

    @router.get("/children/{child_id}/reports/screen-time", response_model=ScreenTimeReport)
    def report_screen_time(  # noqa: PLR0917 - path, principal and query parameters
        child_id: uuid.UUID,
        principal: ParentSession,
        period: Period = None,
        from_: FromDate = None,
        to: ToDate = None,
        device_id: DeviceFilter = None,
    ) -> dict[str, Any]:
        scope: OwnerScope = ParentScope(principal.user_id)
        return _sentinel(
            "screen_time",
            child_id,
            lambda: run(
                lambda u: screen_time_view(
                    service.screen_time(
                        u, scope, child_id, period=period, first=from_, last=to, device_id=device_id
                    )
                )
            ),
        )

    @router.get(
        "/children/{child_id}/reports/top-applications", response_model=TopApplicationsReport
    )
    def report_top_apps(
        child_id: uuid.UUID,
        principal: ParentSession,
        from_: FromDate = None,
        to: ToDate = None,
        device_id: DeviceFilter = None,
    ) -> dict[str, Any]:
        scope: OwnerScope = ParentScope(principal.user_id)
        return _sentinel(
            "top_applications",
            child_id,
            lambda: run(
                lambda u: top_applications_view(
                    service.top_applications(
                        u, scope, child_id, first=from_, last=to, device_id=device_id
                    )
                )
            ),
        )

    @router.get("/children/{child_id}/reports/top-domains", response_model=TopDomainsReport)
    def report_top_domains(
        child_id: uuid.UUID,
        principal: ParentSession,
        from_: FromDate = None,
        to: ToDate = None,
        device_id: DeviceFilter = None,
    ) -> dict[str, Any]:
        scope: OwnerScope = ParentScope(principal.user_id)
        return _sentinel(
            "top_domains",
            child_id,
            lambda: run(
                lambda u: top_domains_view(
                    service.top_domains(
                        u, scope, child_id, first=from_, last=to, device_id=device_id
                    )
                )
            ),
        )

    @router.get("/children/{child_id}/reports/blocked-counts", response_model=BlockedCountsReport)
    def report_blocked_counts(
        child_id: uuid.UUID,
        principal: ParentSession,
        from_: FromDate = None,
        to: ToDate = None,
        device_id: DeviceFilter = None,
    ) -> dict[str, Any]:
        scope: OwnerScope = ParentScope(principal.user_id)
        return _sentinel(
            "blocked_counts",
            child_id,
            lambda: run(
                lambda u: blocked_counts_view(
                    service.blocked_counts(
                        u, scope, child_id, first=from_, last=to, device_id=device_id
                    )
                )
            ),
        )

    return router


def build_child_view_report_router(
    service: ReportQueryService, uow: UnitOfWorkFactory
) -> APIRouter:
    """The four child-view report twins, scoped to the token's own child."""
    router = APIRouter(tags=["child-view", "reports"])

    def run(fn: Callable[[UnitOfWork], dict[str, Any]]) -> dict[str, Any]:
        return uow.run(fn, write=False)

    def scope_of(principal: ChildViewPrincipal) -> tuple[OwnerScope, uuid.UUID]:
        return ChildViewScope(principal.child_id, principal.device_id), principal.child_id

    @router.get("/child-view/reports/screen-time", response_model=ScreenTimeReport)
    def child_view_screen_time(
        principal: ChildViewBearer,
        period: Period = None,
        from_: FromDate = None,
        to: ToDate = None,
        device_id: DeviceFilter = None,
    ) -> dict[str, Any]:
        scope, child_id = scope_of(principal)
        return _sentinel(
            "screen_time",
            child_id,
            lambda: run(
                lambda u: screen_time_view(
                    service.screen_time(
                        u, scope, child_id, period=period, first=from_, last=to, device_id=device_id
                    )
                )
            ),
        )

    @router.get("/child-view/reports/top-applications", response_model=TopApplicationsReport)
    def child_view_top_apps(
        principal: ChildViewBearer,
        from_: FromDate = None,
        to: ToDate = None,
        device_id: DeviceFilter = None,
    ) -> dict[str, Any]:
        scope, child_id = scope_of(principal)
        return _sentinel(
            "top_applications",
            child_id,
            lambda: run(
                lambda u: top_applications_view(
                    service.top_applications(
                        u, scope, child_id, first=from_, last=to, device_id=device_id
                    )
                )
            ),
        )

    @router.get("/child-view/reports/top-domains", response_model=TopDomainsReport)
    def child_view_top_domains(
        principal: ChildViewBearer,
        from_: FromDate = None,
        to: ToDate = None,
        device_id: DeviceFilter = None,
    ) -> dict[str, Any]:
        scope, child_id = scope_of(principal)
        return _sentinel(
            "top_domains",
            child_id,
            lambda: run(
                lambda u: top_domains_view(
                    service.top_domains(
                        u, scope, child_id, first=from_, last=to, device_id=device_id
                    )
                )
            ),
        )

    @router.get("/child-view/reports/blocked-counts", response_model=BlockedCountsReport)
    def child_view_blocked_counts(
        principal: ChildViewBearer,
        from_: FromDate = None,
        to: ToDate = None,
        device_id: DeviceFilter = None,
    ) -> dict[str, Any]:
        scope, child_id = scope_of(principal)
        return _sentinel(
            "blocked_counts",
            child_id,
            lambda: run(
                lambda u: blocked_counts_view(
                    service.blocked_counts(
                        u, scope, child_id, first=from_, last=to, device_id=device_id
                    )
                )
            ),
        )

    return router
