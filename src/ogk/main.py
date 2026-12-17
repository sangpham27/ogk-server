"""Application factory and lifespan (research R-02, R-07; tasks T047)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ogk import bootstrap
from ogk.bootstrap import Container, build_container
from ogk.platform import health
from ogk.platform.config import Settings, load_settings
from ogk.platform.db.engine import verify_foreign_keys_enabled
from ogk.platform.db.migrate import (
    IncompatibleStagingDatabase,
    MigrationsNotFound,
    prepare_staging_database,
    required_revision,
)
from ogk.platform.instance import FileLock, StartupRefused, enforce_single_instance
from ogk.platform.logging import configure_logging
from ogk.platform.web.errors import install_error_handlers
from ogk.platform.web.middleware import install_middleware

API_PREFIX = "/api/v1"
log = logging.getLogger("ogk.app")


def _prepare_staging(settings: Settings) -> None:
    try:
        prepare_staging_database(settings.database_file)
    except MigrationsNotFound as exc:
        raise StartupRefused(f"database migration impossible: {exc}") from exc
    except IncompatibleStagingDatabase as exc:
        raise StartupRefused(str(exc)) from None


def create_app(
    settings: Settings | None = None,
    container: Container | None = None,
    *,
    instance_lock: FileLock | None = None,
    require_current_schema: bool = False,
    start_jobs: bool = True,
) -> FastAPI:
    """Build the application.

    ``instance_lock`` is a lock the caller already holds (``ogk serve`` takes it before starting
    uvicorn so a refusal keeps exit code 78). Otherwise the lifespan takes it, which still stops
    a direct ``uvicorn --workers N``.

    ``start_jobs=False`` registers the background jobs but does not run them: test applications
    drive a fake clock, and a job's own first run would race it. Job tests call the job directly.

    ``require_current_schema`` refuses startup unless the database is at the migration head (on
    health-only staging: at the approved revision), for entrypoints that do not run migrations
    first.

    Health-only staging composes the health routes alone, and startup is refused if anything
    else has been composed (T257).
    """
    settings = settings or load_settings()
    container = container or build_container(settings)
    # Reachable environments expose documentation only when asked to.
    docs_enabled = settings.expose_docs or settings.env in ("development", "testing")

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        if settings.env != "testing":
            configure_logging(settings.log_level)
        lock = instance_lock or enforce_single_instance(settings.data_dir, settings.env)
        try:
            # Before the database is touched.
            bootstrap.verify_composition(settings, container, application)
            required = required_revision(settings)
            if required is not None:
                # The platform has no pre-start step, so health-only staging prepares its
                # database here, under the instance lock. A failure stops startup.
                await anyio.to_thread.run_sync(_prepare_staging, settings)
            verify_foreign_keys_enabled(container.engine)
            if require_current_schema and not health.database_ready(container.engine, required):
                raise StartupRefused(
                    "database schema is not at the migration head; run `alembic upgrade head`"
                    if required is None
                    else "database schema is not at the approved staging revision"
                )
            # The deletion journal replay (R-93): before jobs, the gateway or any request. Only on
            # a database at the migration head: an older one has no journal state (and is never
            # ready; `ogk serve` refuses it above).
            if health.database_ready(container.engine, required):
                await anyio.to_thread.run_sync(bootstrap.run_startup_replay, container)
            # Again, immediately before any background job can start.
            bootstrap.verify_composition(settings, container, application)
            if start_jobs:
                container.jobs.start()
            if container.business is not None:
                container.business.gateway.registry.start()
            container.startup_complete = True
            log.info("startup", extra={"event": "startup"})
            yield
        finally:
            container.startup_complete = False
            gateway = getattr(container.business, "gateway", None)
            if gateway is not None:
                # Stop accepting upgrades, close every device socket with 1001, wait <= 5 s.
                # (A refused staging composition may hold a stand-in without a gateway.)
                await gateway.registry.shutdown()
            await container.jobs.stop()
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
    if settings.exposure_profile == "full":
        bootstrap.register_business_routes(api, container)
    app.include_router(api)
    return app


def create_app_from_env() -> FastAPI:
    """Factory used by ``uvicorn --factory`` (development reload)."""
    return create_app()
