"""Health endpoints: ``{"status": "ok" | "unavailable"}`` only (Constitution XII; FR-086)."""

from __future__ import annotations

import logging

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text

from ogk.platform.db.migrate import find_migrations_dir, required_revision
from ogk.platform.web.responses import HealthStatus

log = logging.getLogger("ogk.health")

router = APIRouter(prefix="/health", tags=["health"])


def _expected_head() -> str | None:
    cfg = Config()
    cfg.set_main_option("script_location", str(find_migrations_dir()))
    return ScriptDirectory.from_config(cfg).get_current_head()


def database_ready(engine: Engine, required: str | None = None) -> bool:
    """Reachable, and at the migration head, or at exactly the ``required`` pinned revision."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            recorded = list(conn.execute(text("SELECT version_num FROM alembic_version")).scalars())
        if required is not None:
            return recorded == [required]  # one row, and never the head (health-only staging)
        expected = _expected_head()  # raises if the migration scripts cannot be located
    except Exception:  # noqa: BLE001 - any failure means "not ready"; details are logged, never returned
        log.warning("readiness check failed", extra={"event": "health_not_ready"})
        return False
    return bool(recorded) and recorded[0] == expected


@router.get("/live", summary="Liveness probe")
def live() -> HealthStatus:
    return HealthStatus(status="ok")


@router.get(
    "/ready",
    summary=(
        "Readiness probe (DB reachable, migrations at head, keys loaded,"
        " deletion journal re-applied)"
    ),
    response_model=HealthStatus,
    responses={503: {"model": HealthStatus, "description": "Not ready"}},
)
def ready(request: Request) -> JSONResponse:
    container = getattr(request.app.state, "container", None)
    # The start-up steps (the deletion journal replay, R-93) must be done too: a guard, since
    # the lifespan accepts no connection before them anyway (analysis H3).
    ok = (
        container is not None
        and getattr(container, "startup_complete", False)
        and database_ready(container.engine, required_revision(container.settings))
    )
    return JSONResponse({"status": "ok" if ok else "unavailable"}, status_code=200 if ok else 503)
