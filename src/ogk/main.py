"""Application factory and lifespan (research R-02, R-07; tasks T047)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ogk.bootstrap import Container, build_container
from ogk.platform import health
from ogk.platform.config import Settings, load_settings
from ogk.platform.db.engine import verify_foreign_keys_enabled
from ogk.platform.db.migrate import MigrationsNotFound, upgrade_to_head
from ogk.platform.instance import FileLock, StartupRefused, enforce_single_instance
from ogk.platform.logging import configure_logging
from ogk.platform.web.errors import install_error_handlers
from ogk.platform.web.middleware import install_middleware

API_PREFIX = "/api/v1"
log = logging.getLogger("ogk.app")


def _migrate(settings: Settings) -> None:
    try:
        upgrade_to_head(settings.database_file)
    except MigrationsNotFound as exc:
        raise StartupRefused(f"database migration impossible: {exc}") from exc


def create_app(
    settings: Settings | None = None,
    container: Container | None = None,
    *,
    instance_lock: FileLock | None = None,
    require_current_schema: bool = False,
) -> FastAPI:
    """Build the application.

    ``instance_lock`` is a lock the caller already holds (``ogk serve`` takes it before starting
    uvicorn so a refusal keeps exit code 78). Otherwise the lifespan takes it, which still stops
    a direct ``uvicorn --workers N``.

    ``require_current_schema`` refuses startup unless the database is at the migration head, for
    entrypoints that do not run migrations first.
    """
    settings = settings or load_settings()
    container = container or build_container(settings)
    # Reachable environments expose documentation only when asked to.
    docs_enabled = settings.expose_docs or settings.env in ("development", "testing")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if settings.env != "testing":
            configure_logging(settings.log_level)
        lock = instance_lock or enforce_single_instance(settings.data_dir, settings.env)
        try:
            if settings.uses_managed_tls:
                # The platform has no pre-start step, so staging migrates here, under the
                # instance lock. A failure stops startup.
                await anyio.to_thread.run_sync(_migrate, settings)
            verify_foreign_keys_enabled(container.engine)
            if require_current_schema and not health.database_ready(container.engine):
                raise StartupRefused(
                    "database schema is not at the migration head; run `alembic upgrade head`"
                )
            container.jobs.start()
            log.info("startup", extra={"event": "startup"})
            yield
        finally:
            await container.jobs.stop()
            # The WebSocket registry (device_gateway) closes sockets with 1001 here once it exists.
            container.engine.dispose()
            if lock is not None:
                lock.release()
            log.info("shutdown", extra={"event": "shutdown"})

    app = FastAPI(
        title="OpenGuard Kids Backend API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json" if docs_enabled else None,
    )
    app.state.container = container
    app.state.principal_resolvers = container.principal_resolvers
    install_error_handlers(app)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "X-CSRF-Token", "Idempotency-Key"],
        )
    install_middleware(app, trusted_proxies=settings.trusted_proxies)

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(health.router)
    app.include_router(api)
    return app


def create_app_from_env() -> FastAPI:
    """Factory used by ``uvicorn --factory`` (development reload)."""
    return create_app()
