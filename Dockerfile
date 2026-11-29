# syntax=docker/dockerfile:1
# OpenGuard Kids backend: single process, single worker (research R-02), TLS >= 1.2 (R-13).

FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev

FROM python:3.12-slim AS runtime
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OGK_ENV=production \
    OGK_DATA_DIR=/data \
    OGK_BIND_HOST=0.0.0.0 \
    OGK_BIND_PORT=8443 \
    OGK_WORKERS=1
RUN groupadd --system --gid 10001 ogk && useradd --system --uid 10001 --gid ogk --no-create-home ogk
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app/src ./src
COPY alembic.ini ./
COPY migrations ./migrations
RUN mkdir -p /data && chown ogk:ogk /data
USER ogk
VOLUME ["/data"]
EXPOSE 8443
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import ssl,urllib.request;c=ssl.create_default_context();c.check_hostname=False;c.verify_mode=ssl.CERT_NONE;urllib.request.urlopen('https://127.0.0.1:8443/api/v1/health/live',context=c,timeout=4)"]
# Migrations run first (Alembic migration lock prevents concurrent runs), then exactly one worker.
ENTRYPOINT ["sh", "-c", "alembic upgrade head && exec ogk serve --workers 1"]
