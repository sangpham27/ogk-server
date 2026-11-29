"""ASGI entrypoint for external ASGI servers: ``ogk.asgi:app``.

This module reuses ``create_app``; it is not a second application. ``ogk serve`` remains the only
production entrypoint.

An external server owns the listening socket, so this process cannot verify or enforce TLS
(Constitution IX; research R-13, R-38). ``OGK_ENV`` must be set explicitly, and selects:

- ``development``: direct loopback requests only. The database must already be migrated.
- ``staging``: FastAPI Cloud, with TLS terminated by the platform. Needs
  ``OGK_DEPLOYMENT_MODE=cloud``, ``OGK_TLS_MODE=managed``, ``OGK_ALLOWED_HOSTS``, and ``stg-``
  keys. Composes health only (T257): no business service, login handler, or job. At startup it
  initializes an empty database to the approved revision and refuses any other state. Serves
  the health endpoints only (plus API docs if enabled); any other route refuses startup.
  Synthetic data only.
- anything else, including ``production`` and an unset value: refused.

Startup requires the schema to be at the migration head in development, and at the approved
revision in staging. Settings and secrets are validated at import time. The instance lock,
worker-count check, restore marker, foreign-key check, logging, and background jobs run in the
shared lifespan.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.routing import iter_route_contexts

from ogk.main import create_app
from ogk.platform.config import load_settings
from ogk.platform.instance import StartupRefused
from ogk.platform.transport import (
    STAGING_DOCS_PATHS,
    STAGING_HEALTH_PATHS,
    ApprovedRoutesMiddleware,
    LoopbackOnlyMiddleware,
    ManagedEdgeMiddleware,
)


def _require_approved_scope(application: FastAPI, approved: frozenset[str]) -> None:
    """Fail loudly if a build with other routes is deployed to staging (STG-4, STG-6)."""
    found = {getattr(route, "path", None) for route in iter_route_contexts(application.routes)}
    extra = sorted(str(path) for path in found - approved)
    if extra:
        raise StartupRefused(
            "staging is approved for health endpoints only, but the application defines: "
            f"{', '.join(extra)}. Deploying them needs a new approval (STG-4, STG-6)."
        )


def _build() -> FastAPI:
    settings = load_settings()
    explicit = "env" in settings.model_fields_set
    if not explicit or settings.env not in ("development", "staging"):
        raise StartupRefused(
            "ogk.asgi:app serves only an explicit OGK_ENV=development (local) or "
            "OGK_ENV=staging (managed TLS). An external ASGI server cannot be verified to "
            "enforce TLS 1.2+; run production with `ogk serve`."
        )
    application = create_app(settings, require_current_schema=True)
    # Middleware added last runs first, so the transport policy sees every request.
    if settings.uses_managed_tls:
        approved = STAGING_HEALTH_PATHS
        if settings.expose_docs:
            approved = approved | STAGING_DOCS_PATHS
        _require_approved_scope(application, approved)
        application.add_middleware(ApprovedRoutesMiddleware, paths=approved)
        application.add_middleware(ManagedEdgeMiddleware, allowed_hosts=settings.allowed_hosts)
    else:
        application.add_middleware(LoopbackOnlyMiddleware)
    return application


app = _build()
