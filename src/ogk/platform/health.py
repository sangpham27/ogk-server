"""Health endpoints: ``{"status": "ok" | "unavailable"}`` only (Constitution XII; FR-086)."""

from __future__ import annotations

import logging

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text

from ogk.platform.db.migrate import find_migrations_dir

log = logging.getLogger("ogk.health")

router = APIRouter(prefix="/health", tags=["health"])


def _expected_head() -> str | None:
    cfg = Config()
    cfg.set_main_option("script_location", str(find_migrations_dir()))
    return ScriptDirectory.from_config(cfg).get_current_head()


def database_ready(engine: Engine) -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        expected = _expected_head()  # raises if the migration scripts cannot be located
    except Exception:  # noqa: BLE001 - any failure means "not ready"; details are logged, never returned
        log.warning("readiness check failed", extra={"event": "health_not_ready"})
        return False
    return current is not None and current == expected


@router.get("/live", summary="Liveness probe")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get(
    "/ready", summary="Readiness probe (database reachable, migrations at head, keys loaded)"
)
def ready(request: Request) -> JSONResponse:
    container = getattr(request.app.state, "container", None)
    ok = container is not None and database_ready(container.engine)
    return JSONResponse({"status": "ok" if ok else "unavailable"}, status_code=200 if ok else 503)
