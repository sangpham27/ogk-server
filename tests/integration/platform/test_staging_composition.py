"""Health-only cloud staging fails closed (T257; research R-38; STG-4, STG-6).

Future business revisions and business registrations are simulated in temporary directories and
by patching the composition root. No business migration is added to the repository.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import logging
import os
import shutil
import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from alembic.script import ScriptDirectory
from fastapi import APIRouter, FastAPI, WebSocket
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy.exc import DatabaseError
from starlette.websockets import WebSocketDisconnect

from ogk import bootstrap
from ogk import main as main_module
from ogk.main import create_app
from ogk.platform import health
from ogk.platform.config import Settings, load_settings
from ogk.platform.db import migrate as migrate_module
from ogk.platform.instance import StartupRefused, acquire_instance_lock
from ogk.platform.security.keys_cli import generate_dev_keys
from tests._support.db import downgrade, migrate

pytestmark = [pytest.mark.integration, pytest.mark.req("NFR-001", "FR-086", "FR-008")]

ROOT = Path(__file__).resolve().parents[3]
HOST = "ogk-staging.example.test"
HEALTH = {"/api/v1/health/live", "/api/v1/health/ready"}
TRIGGERS = (
    "policy_audit_records_no_update",
    "policy_audit_records_no_delete",
    "admin_audit_records_no_update",
    "admin_audit_records_retention_only",
    "security_events_pseudonymize_only",
    "security_events_retention_only",
)
BUSINESS_SERVICE_CLASSES = (
    "AuditRecorder",
    "PasswordHasher",
    "TokenGenerator",
    "PolicySigner",
    "FieldCipher",
    "BlindIndexer",
    "CursorCodec",
)


# --- Fixtures and helpers -------------------------------------------------------------------------


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    for name in [n for n in os.environ if n.startswith("OGK_")]:
        monkeypatch.delenv(name)
    for name in ("WEB_CONCURRENCY", "FORWARDED_ALLOW_IPS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # never read a developer's .env
    data = tmp_path / "data"
    values = {
        "OGK_ENV": "staging",
        "OGK_DEPLOYMENT_MODE": "cloud",
        "OGK_TLS_MODE": "managed",
        "OGK_ALLOWED_HOSTS": HOST,
        "OGK_DATA_DIR": str(data),
        **generate_dev_keys(key_prefix="stg-"),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    sys.modules.pop("ogk.asgi", None)
    root = logging.getLogger()
    handlers, level, last_resort = list(root.handlers), root.level, logging.lastResort
    yield data
    sys.modules.pop("ogk.asgi", None)
    root.handlers, root.level, logging.lastResort = handlers, level, last_resort
    logging.getLogger("uvicorn.access").disabled = False


def staging_app() -> FastAPI:
    sys.modules.pop("ogk.asgi", None)
    app: FastAPI = importlib.import_module("ogk.asgi").app
    return app


def serve(app: FastAPI) -> TestClient:
    return TestClient(app, base_url=f"https://{HOST}", client=("203.0.113.7", 40000))


def start(app: FastAPI) -> None:
    with serve(app):
        pass


def ready(app: FastAPI) -> int:
    with serve(app) as client:
        return client.get("/api/v1/health/ready").status_code


def database(data: Path) -> Path:
    return data / "ogk.sqlite3"


def copy_migrations(target: Path) -> Path:
    shutil.copytree(
        ROOT / "migrations", target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
    )
    return target


def add_revision(migrations: Path, revision: str, parent: str) -> None:
    (migrations / "versions" / f"{revision}_future.py").write_text(
        f'''"""Simulated future business revision (test fixture only)."""
import sqlalchemy as sa
from alembic import op

revision = "{revision}"
down_revision = "{parent}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("future_business_{revision}", sa.Column("id", sa.Integer(), primary_key=True))


def downgrade() -> None:
    op.drop_table("future_business_{revision}")
''',
        encoding="utf-8",
    )


# A simulated business revision after the real head (which moves on as stories add revisions).
FUTURE = "9001"


def real_head() -> str:
    head = ScriptDirectory(str(ROOT / "migrations")).get_current_head()
    assert head is not None
    return head


@pytest.fixture
def future_migrations(data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The application sees a future revision after the real head, beyond the approved 0001."""
    migrations = copy_migrations(tmp_path / "future" / "migrations")
    add_revision(migrations, FUTURE, real_head())
    monkeypatch.setattr(migrate_module, "candidate_directories", lambda: [migrations])
    return migrations


def sql(path: Path, *statements: str) -> None:
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        for statement in statements:
            connection.execute(statement)


def contents(path: Path) -> tuple[list[Any], dict[str, list[Any]]]:
    """Schema and every row, read without modifying the file."""
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
        schema = sorted(
            connection.execute("SELECT type, name, coalesce(sql, '') FROM sqlite_master")
        )
        rows = {
            name: sorted(map(repr, connection.execute(f'SELECT * FROM "{name}"')))  # noqa: S608
            for kind, name, _ in schema
            if kind == "table"
        }
    return schema, rows


def tables(path: Path) -> set[str]:
    return {name for kind, name, _ in contents(path)[0] if kind == "table"}


def revisions(path: Path) -> list[str]:
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
        return sorted(r[0] for r in connection.execute("SELECT version_num FROM alembic_version"))


def approved_database(data: Path) -> Path:
    data.mkdir(parents=True, exist_ok=True)
    path = database(data)
    migrate(path, "0001")
    sql(path, "INSERT INTO job_leases VALUES ('keep', 'me', '2026-11-29T00:00:00.000000Z')")
    return path


def rewrite_schema(path: Path, name: str, old: str, new: str) -> None:
    """Change a stored definition in place: the revision still says 0001."""
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        before = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = ?", (name,)
        ).fetchone()[0]
        assert old in before, (name, old, before)
        connection.execute("PRAGMA writable_schema=ON")
        connection.execute(
            "UPDATE sqlite_master SET sql = ? WHERE name = ?", (before.replace(old, new), name)
        )
        connection.execute("PRAGMA writable_schema=RESET")


# --- Schema isolation: accepted states ------------------------------------------------------------


def test_a_new_database_is_initialized_to_the_approved_revision_only(
    data_dir: Path, future_migrations: Path
) -> None:
    assert ready(staging_app()) == 200
    assert revisions(database(data_dir)) == ["0001"]
    assert {f"future_business_{FUTURE}", "children"}.isdisjoint(tables(database(data_dir)))


@pytest.mark.parametrize("kind", ["zero-byte-file", "empty-sqlite-file", "downgraded-to-base"])
def test_a_genuinely_empty_database_is_initialized_to_the_approved_revision(
    data_dir: Path, future_migrations: Path, kind: str
) -> None:
    data_dir.mkdir(parents=True)
    path = database(data_dir)
    if kind == "zero-byte-file":
        path.touch()
    elif kind == "empty-sqlite-file":
        sql(path, "CREATE TABLE t (x)", "DROP TABLE t")
    else:
        migrate(path, "0001")
        downgrade(path)
    assert ready(staging_app()) == 200
    assert revisions(path) == ["0001"]
    assert {f"future_business_{FUTURE}", "children"}.isdisjoint(tables(path))


def test_an_approved_database_is_used_unchanged(data_dir: Path, future_migrations: Path) -> None:
    path = approved_database(data_dir)
    before = contents(path)
    assert ready(staging_app()) == 200
    assert ready(staging_app()) == 200  # a restart changes nothing either
    assert contents(path) == before


def test_branched_future_revisions_do_not_affect_staging(
    data_dir: Path, future_migrations: Path
) -> None:
    add_revision(future_migrations, "0002b", "0001")  # two heads
    assert ready(staging_app()) == 200
    assert revisions(database(data_dir)) == ["0001"]


def test_staging_never_asks_for_the_migration_head(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden() -> str:
        raise AssertionError("health-only staging must not depend on the migration head")

    monkeypatch.setattr(health, "_expected_head", forbidden)
    assert ready(staging_app()) == 200


# --- Schema isolation: refused states, left untouched ---------------------------------------------


def later_revision(path: Path, future: Path) -> None:
    migrate_module.command.upgrade(_config(path, future), "0002")


def _config(path: Path, migrations: Path) -> Any:
    cfg = migrate_module.alembic_config(path)
    cfg.set_main_option("script_location", str(migrations))
    return cfg


INCOMPATIBLE: dict[str, Callable[[Path], None]] = {
    "unknown-revision": lambda p: sql(p, "UPDATE alembic_version SET version_num = 'abc123'"),
    "later-revision-number-only": lambda p: sql(p, "UPDATE alembic_version SET version_num='0002'"),
    "multiple-rows-approved-first": lambda p: sql(p, "INSERT INTO alembic_version VALUES ('0002')"),
    "no-revision-row": lambda p: sql(p, "DELETE FROM alembic_version"),
    "no-version-table": lambda p: sql(p, "DROP TABLE alembic_version"),
    "missing-table": lambda p: sql(p, "DROP TABLE sessions"),
    "missing-column": lambda p: sql(p, "ALTER TABLE users DROP COLUMN version"),
    "extra-column": lambda p: sql(p, "ALTER TABLE sessions ADD COLUMN extra TEXT"),
    "extra-table": lambda p: sql(p, "CREATE TABLE children (id TEXT PRIMARY KEY)"),
    "extra-view": lambda p: sql(p, "CREATE VIEW leaked AS SELECT * FROM users"),
    "extra-trigger": lambda p: sql(
        p,
        "CREATE TRIGGER sneaky AFTER INSERT ON sessions BEGIN DELETE FROM security_events; END",
    ),
    "missing-index": lambda p: sql(p, "DROP INDEX ix_sessions_user_id_revoked_at"),
    "changed-index": lambda p: sql(
        p,
        "DROP INDEX ix_sessions_user_id_revoked_at",
        "CREATE UNIQUE INDEX ix_sessions_user_id_revoked_at ON sessions (user_id)",
    ),
    "weakened-check-constraint": lambda p: rewrite_schema(
        p, "users", "'PARENT','ADMIN'", "'PARENT','ADMIN','ROOT'"
    ),
    "changed-foreign-key-action": lambda p: rewrite_schema(
        p, "sessions", "ON DELETE CASCADE", "ON DELETE SET NULL"
    ),
    "dropped-not-null": lambda p: rewrite_schema(
        p, "sessions", "token_hash BLOB NOT NULL", "token_hash BLOB"
    ),
    "weakened-trigger": lambda p: sql(
        p,
        "DROP TRIGGER policy_audit_records_no_update",
        "CREATE TRIGGER policy_audit_records_no_update BEFORE UPDATE ON policy_audit_records "
        "WHEN 0 BEGIN SELECT RAISE(ABORT, 'policy_audit_records is append-only'); END",
    ),
    "changed-string-in-trigger": lambda p: rewrite_schema(
        p, "policy_audit_records_no_delete", "'PURGING'", "'ACTIVE'"
    ),
}


def assert_refused_and_untouched(path: Path) -> None:
    before_bytes = hashlib.sha256(path.read_bytes()).hexdigest()
    before = contents(path)
    with pytest.raises(StartupRefused, match="staging database"):
        start(staging_app())
    assert contents(path) == before
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before_bytes
    with acquire_instance_lock(path.parent):
        pass  # the lock is released after a refusal


@pytest.mark.parametrize("change", INCOMPATIBLE.values(), ids=INCOMPATIBLE.keys())
def test_an_incompatible_database_is_refused_and_left_untouched(
    data_dir: Path, change: Callable[[Path], None]
) -> None:
    path = approved_database(data_dir)
    change(path)
    assert_refused_and_untouched(path)


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_each_missing_security_trigger_is_detected(data_dir: Path, trigger: str) -> None:
    path = approved_database(data_dir)
    sql(path, f"DROP TRIGGER {trigger}")
    assert_refused_and_untouched(path)


def test_a_database_migrated_to_a_later_revision_is_refused_and_not_downgraded(
    data_dir: Path, future_migrations: Path
) -> None:
    path = approved_database(data_dir)
    later_revision(path, future_migrations)
    assert_refused_and_untouched(path)
    assert revisions(path) == ["0002"]


def test_a_nonempty_database_without_migration_metadata_is_refused(data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    path = database(data_dir)
    sql(path, "CREATE TABLE legacy (v TEXT)", "INSERT INTO legacy VALUES ('keep')")
    # Rollback-journal mode: a refusal must not even switch the file to WAL.
    assert_refused_and_untouched(path)


def test_changes_still_in_the_write_ahead_log_are_seen(data_dir: Path) -> None:
    path = approved_database(data_dir)
    with closing(sqlite3.connect(path, isolation_level=None)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("UPDATE alembic_version SET version_num = '0002'")
        with pytest.raises(StartupRefused, match="staging database"):
            start(staging_app())


@pytest.mark.parametrize("missing", ["trigger", "index"])
def test_an_edited_0001_that_still_reports_0001_is_refused(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    migrations = copy_migrations(tmp_path / "edited" / "migrations")
    script = next((migrations / "versions").glob("0001_*.py"))
    text = script.read_text("utf-8")
    old, new = {
        "trigger": ("    for ddl in TRIGGERS:\n", "    for ddl in TRIGGERS[:-1]:\n"),
        "index": (
            'batch_op.create_index("ix_security_events_occurred_at", ["occurred_at"], '
            "unique=False)",
            "pass",
        ),
    }[missing]
    assert text.count(old) == 1, old
    script.write_text(text.replace(old, new), "utf-8")
    monkeypatch.setattr(migrate_module, "candidate_directories", lambda: [migrations])
    with pytest.raises(StartupRefused, match="staging database"):
        start(staging_app())


def test_an_unreadable_database_is_refused_and_left_untouched(data_dir: Path) -> None:
    data_dir.mkdir(parents=True)
    database(data_dir).write_bytes(b"this is not a database" * 100)
    with pytest.raises(DatabaseError, match="not a database"):
        start(staging_app())
    assert database(data_dir).read_bytes() == b"this is not a database" * 100


def test_formatting_differences_do_not_make_a_schema_incompatible(data_dir: Path) -> None:
    path = approved_database(data_dir)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
        original = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'job_leases'"
        ).fetchone()[0]
    reformatted = " ".join(original.split()).replace("job_leases", '"job_leases"', 1)
    reformatted = reformatted.replace("NOT NULL", "not   null").replace(", ", " ,\n\n  ")
    rewrite_schema(path, "job_leases", original, f"{reformatted} -- reviewed")
    assert ready(staging_app()) == 200


def test_the_pinned_structure_matches_what_revision_0001_creates(tmp_path: Path) -> None:
    from ogk.platform.db import schema_pin  # noqa: PLC0415 - introduced by T257

    path = tmp_path / "fresh.sqlite3"
    migrate(path, "0001")
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
    actual = schema_pin.fingerprint(rows)
    assert actual == schema_pin.APPROVED_SCHEMA
    assert {name for kind, name in actual if kind == "trigger"} == set(TRIGGERS)
    assert {name for kind, name in actual if kind == "table"} == {
        "admin_audit_records",
        "alembic_version",
        "job_leases",
        "policy_audit_records",
        "security_events",
        "sessions",
        "users",
    }


# --- Readiness ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    ["UPDATE alembic_version SET version_num = '0002'", "INSERT INTO alembic_version VALUES ('x')"],
    ids=["revision-changed", "second-row"],
)
def test_staging_readiness_follows_the_pinned_revision(data_dir: Path, change: str) -> None:
    with serve(staging_app()) as client:
        assert client.get("/api/v1/health/ready").status_code == 200
        sql(database(data_dir), change)
        response = client.get("/api/v1/health/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "unavailable"}


# --- Composition isolation ------------------------------------------------------------------------


def paths_of(app: FastAPI) -> set[str]:
    return {str(getattr(route, "path", "")) for route in iter_route_contexts(app.routes)}


class _Resolver:
    def resolve(self, credential: str, *, activity: bool = True) -> None:
        return None


@pytest.fixture
def business(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Simulate a later story: a router, a WebSocket, a login handler, and a job."""
    seen: dict[str, Any] = {"job_runs": 0, "registrations": []}

    def routes(api: APIRouter, container: Any) -> None:
        seen["registrations"].append("routes")
        router = APIRouter()

        @router.post("/auth/login")
        def login() -> None:
            return None

        @router.websocket("/device/ws")
        async def socket(websocket: WebSocket) -> None:
            await websocket.accept()

        api.include_router(router)

    def jobs(container: Any) -> None:
        seen["registrations"].append("jobs")

        def run(_token: Any) -> None:
            seen["job_runs"] += 1

        container.jobs.register("retention", 3600, run)

    def resolvers(container: Any) -> None:
        seen["registrations"].append("resolvers")
        container.principal_resolvers.session = _Resolver()

    monkeypatch.setattr(bootstrap, "register_business_routes", routes, raising=False)
    monkeypatch.setattr(bootstrap, "register_business_jobs", jobs, raising=False)
    monkeypatch.setattr(bootstrap, "register_business_resolvers", resolvers, raising=False)
    return seen


def other_settings(env: str, tmp_path: Path) -> Settings:
    values = {
        "OGK_ENV": env,
        "OGK_DATA_DIR": str(tmp_path / env),
        "OGK_CONSENT_TEXT_VERSION": "v1",
        **generate_dev_keys(),
    }
    if env == "production":
        for name in ("cert.pem", "key.pem"):
            (tmp_path / name).write_text("placeholder", "utf-8")
        values |= {
            "OGK_TLS_CERT": str(tmp_path / "cert.pem"),
            "OGK_TLS_KEY": str(tmp_path / "key.pem"),
        }
    return load_settings(values)


def test_staging_composes_health_only_even_when_business_features_exist(
    data_dir: Path, business: dict[str, Any]
) -> None:
    app = staging_app()
    with serve(app) as client:
        assert client.post("/api/v1/auth/login").status_code == 404
        with (
            pytest.raises(WebSocketDisconnect) as refused,
            client.websocket_connect("/api/v1/device/ws"),
        ):
            pass
        assert refused.value.code == 1008
        container = app.state.container
        assert container.jobs.names == []
        assert container.business is None
        resolvers = app.state.principal_resolvers
        assert (resolvers.session, resolvers.device, resolvers.child_view) == (None, None, None)
    assert paths_of(app) == HEALTH
    assert business == {"job_runs": 0, "registrations": []}


@pytest.mark.parametrize("env", ["development", "testing", "production"])
def test_other_environments_keep_full_composition(
    data_dir: Path, business: dict[str, Any], tmp_path: Path, env: str
) -> None:
    app = create_app(other_settings(env, tmp_path))
    assert {"/api/v1/auth/login", "/api/v1/device/ws"} <= paths_of(app)
    container = app.state.container
    assert container.jobs.names == ["retention"]
    assert container.principal_resolvers.session is not None
    assert type(container.business.audit).__name__ == "AuditRecorder"
    assert sorted(business["registrations"]) == ["jobs", "resolvers", "routes"]


@pytest.fixture
def constructed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Names of the business and authentication services constructed by the composition root."""
    calls: list[str] = []
    for name in BUSINESS_SERVICE_CLASSES:
        cls = getattr(bootstrap, name)

        def make(real: type, label: str) -> Callable[..., Any]:
            def build(*args: Any, **kwargs: Any) -> Any:
                calls.append(label)
                return real(*args, **kwargs)

            return build

        monkeypatch.setattr(bootstrap, name, make(cls, name))
    return calls


def test_staging_initializes_no_business_or_authentication_service(
    data_dir: Path, constructed: list[str]
) -> None:
    assert ready(staging_app()) == 200
    assert constructed == []


def test_full_composition_still_builds_every_service(
    data_dir: Path, constructed: list[str], tmp_path: Path
) -> None:
    create_app(other_settings("testing", tmp_path))
    assert set(constructed) == set(BUSINESS_SERVICE_CLASSES)


# --- Fail closed ----------------------------------------------------------------------------------


def unapproved_job(container: Any, ran: list[str]) -> None:
    container.jobs.register("unapproved", 0.01, lambda _token: ran.append("ran"))


def unapproved_resolver(container: Any, ran: list[str]) -> None:
    container.principal_resolvers.session = _Resolver()


def unapproved_service(container: Any, ran: list[str]) -> None:
    container.business = object()


VIOLATIONS = {"job": unapproved_job, "resolver": unapproved_resolver, "service": unapproved_service}


@pytest.mark.parametrize("violate", VIOLATIONS.values(), ids=VIOLATIONS.keys())
def test_invalid_composition_is_refused_before_the_database_is_touched(
    data_dir: Path, violate: Callable[[Any, list[str]], None]
) -> None:
    settings = load_settings()
    container = bootstrap.build_container(settings)
    ran: list[str] = []
    violate(container, ran)
    app = create_app(settings, container, require_current_schema=True)
    with pytest.raises(StartupRefused, match="health-only"):
        start(app)
    assert not database(data_dir).exists()
    assert ran == []


@pytest.mark.parametrize("violate", VIOLATIONS.values(), ids=VIOLATIONS.keys())
def test_a_late_registration_is_refused_before_background_jobs_start(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, violate: Callable[[Any, list[str]], None]
) -> None:
    settings = load_settings()
    container = bootstrap.build_container(settings)
    ran: list[str] = []
    started: list[str] = []
    real_check = main_module.verify_foreign_keys_enabled

    def register_during_startup(engine: Any) -> None:
        real_check(engine)  # after the first guard, before the jobs start
        violate(container, ran)

    monkeypatch.setattr(main_module, "verify_foreign_keys_enabled", register_during_startup)
    monkeypatch.setattr(container.jobs, "start", lambda: started.append("jobs"))
    app = create_app(settings, container, require_current_schema=True)
    with pytest.raises(StartupRefused, match="health-only"):
        start(app)
    assert started == []
    assert ran == []


def test_a_full_container_cannot_be_used_for_staging(data_dir: Path, tmp_path: Path) -> None:
    full = bootstrap.build_container(other_settings("testing", tmp_path))
    with pytest.raises(StartupRefused, match="health-only"):
        start(create_app(load_settings(), full, require_current_schema=True))
    assert not database(data_dir).exists()


def test_an_unapproved_platform_job_refuses_startup(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[str] = []
    monkeypatch.setattr(
        bootstrap,
        "register_platform_jobs",
        lambda container: unapproved_job(container, ran),
        raising=False,
    )
    with pytest.raises(StartupRefused, match="health-only"):
        start(staging_app())
    asyncio.run(asyncio.sleep(0.05))
    assert ran == []
    assert not database(data_dir).exists()


@pytest.mark.parametrize(
    "extra",
    [
        {"OGK_EXPOSURE_PROFILE": "full"},
        {"OGK_STAGING_APPROVED_REVISION": "0002", "OGK_SCHEMA_REVISION": "head"},
    ],
    ids=["profile", "revision"],
)
def test_no_environment_variable_widens_the_profile_or_the_pin(
    data_dir: Path, future_migrations: Path, monkeypatch: pytest.MonkeyPatch, extra: dict[str, str]
) -> None:
    for name, value in extra.items():
        monkeypatch.setenv(name, value)
    settings = load_settings()
    assert settings.exposure_profile == "health_only"
    assert migrate_module.required_revision(settings) == "0001"
    assert ready(staging_app()) == 200
    assert revisions(database(data_dir)) == ["0001"]


# --- Environment isolation ------------------------------------------------------------------------


@pytest.mark.parametrize("env", ["development", "testing", "production"])
def test_other_environments_still_require_the_migration_head(
    data_dir: Path, future_migrations: Path, tmp_path: Path, env: str
) -> None:
    settings = other_settings(env, tmp_path)
    settings.database_file.parent.mkdir(parents=True, exist_ok=True)
    migrate(settings.database_file, "0001")
    app = create_app(settings, require_current_schema=True)
    with pytest.raises(StartupRefused, match="migration head"), TestClient(app):
        pass
    migrate_module.command.upgrade(_config(settings.database_file, future_migrations), "head")
    with TestClient(
        create_app(settings, require_current_schema=True), base_url="https://testserver"
    ) as client:
        assert client.get("/api/v1/health/ready").status_code == 200
    assert revisions(settings.database_file) == [FUTURE]


@pytest.mark.parametrize("env", ["development", "testing", "production"])
def test_other_environments_are_never_migrated_or_pinned_by_the_application(
    data_dir: Path, future_migrations: Path, tmp_path: Path, env: str
) -> None:
    settings = other_settings(env, tmp_path)
    settings.database_file.parent.mkdir(parents=True, exist_ok=True)
    sql(settings.database_file, "CREATE TABLE developer_data (v TEXT)")
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        assert client.get("/api/v1/health/ready").status_code == 503
    assert tables(settings.database_file) == {"developer_data"}


# --- Defensive paths ------------------------------------------------------------------------------


@pytest.mark.filterwarnings("ignore:Revision 0001 referenced:UserWarning")
def test_a_missing_approved_migration_refuses_startup(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    migrations = copy_migrations(tmp_path / "without-0001" / "migrations")
    next((migrations / "versions").glob("0001_*.py")).unlink()
    monkeypatch.setattr(migrate_module, "candidate_directories", lambda: [migrations])
    with pytest.raises(StartupRefused, match="approved migration 0001 cannot be applied"):
        start(staging_app())


def test_an_initialization_that_creates_nothing_refuses_startup(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(migrate_module.command, "upgrade", lambda *_args: None)
    with pytest.raises(StartupRefused, match="created nothing"):
        start(staging_app())


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("CREATE VIRTUAL TABLE notes USING fts5", "CREATE VIRTUAL TABLE notes USING rtree"),
        ("CREATE TABLE broken (a TEXT, b TEXT", "CREATE TABLE broken (b TEXT, a TEXT"),
    ],
    ids=["no-column-list", "unbalanced"],
)
def test_definitions_without_a_column_list_are_still_compared(before: str, after: str) -> None:
    from ogk.platform.db import schema_pin  # noqa: PLC0415

    assert schema_pin.definition_digest("table", before) != schema_pin.definition_digest(
        "table", after
    )


# --- Final review: routes registered before startup -----------------------------------------------


def _http_route(app: FastAPI) -> None:
    @app.post("/api/v1/auth/login")
    def login() -> None:
        return None


def _hidden_route(app: FastAPI) -> None:
    @app.post("/api/v1/auth/login", include_in_schema=False)
    def login() -> None:
        return None


def _websocket_route(app: FastAPI) -> None:
    @app.websocket("/api/v1/device/ws")
    async def socket(websocket: WebSocket) -> None:
        await websocket.accept()


def _mounted_app(app: FastAPI) -> None:
    inner = FastAPI()

    @inner.get("/inner")
    def inner_route() -> None:
        return None

    app.mount("/api/v1/business", inner)


LATE_ROUTES = {
    "http": _http_route,
    "hidden": _hidden_route,
    "websocket": _websocket_route,
    "mounted-app": _mounted_app,
}


@pytest.mark.parametrize("add", LATE_ROUTES.values(), ids=LATE_ROUTES.keys())
def test_a_route_added_after_construction_refuses_startup(
    data_dir: Path, add: Callable[[FastAPI], None]
) -> None:
    app = staging_app()
    add(app)
    with pytest.raises(StartupRefused, match="health-only"):
        start(app)
    assert not database(data_dir).exists()  # refused before the database is touched


def test_a_route_added_during_startup_refuses_before_jobs_start(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = load_settings()
    container = bootstrap.build_container(settings)
    app = create_app(settings, container, require_current_schema=True)
    started: list[str] = []
    real_check = main_module.verify_foreign_keys_enabled

    def add_route_during_startup(engine: Any) -> None:
        real_check(engine)
        _http_route(app)

    monkeypatch.setattr(main_module, "verify_foreign_keys_enabled", add_route_during_startup)
    monkeypatch.setattr(container.jobs, "start", lambda: started.append("jobs"))
    with pytest.raises(StartupRefused, match="health-only"):
        start(app)
    assert started == []


def test_documentation_routes_are_allowed_only_when_enabled(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OGK_EXPOSE_DOCS", "true")
    assert ready(staging_app()) == 200


# --- Final review: schema comparison --------------------------------------------------------------


def _digest(sql_text: str, kind: str = "table") -> str:
    from ogk.platform.db import schema_pin  # noqa: PLC0415

    return schema_pin.definition_digest(kind, sql_text)


DIFFERENT = {
    "column-order": ("CREATE TABLE t (a TEXT, b INT)", "CREATE TABLE t (b INT, a TEXT)"),
    "composite-fk-order": (
        "CREATE TABLE t (a, b, FOREIGN KEY (a, b) REFERENCES p (x, y))",
        "CREATE TABLE t (a, b, FOREIGN KEY (b, a) REFERENCES p (x, y))",
    ),
    "composite-fk-target-order": (
        "CREATE TABLE t (a, b, FOREIGN KEY (a, b) REFERENCES p (x, y))",
        "CREATE TABLE t (a, b, FOREIGN KEY (a, b) REFERENCES p (y, x))",
    ),
    "composite-unique-order": (
        "CREATE TABLE t (a, b, UNIQUE (a, b))",
        "CREATE TABLE t (a, b, UNIQUE (b, a))",
    ),
    "check-constraint": (
        "CREATE TABLE t (r TEXT CHECK (r IN ('A','B')))",
        "CREATE TABLE t (r TEXT CHECK (r IN ('A','B','C')))",
    ),
    "string-literal-case": (
        "CREATE TABLE t (r TEXT CHECK (r = 'PARENT'))",
        "CREATE TABLE t (r TEXT CHECK (r = 'parent'))",
    ),
    "string-literal-spacing": (
        "CREATE TABLE t (r TEXT DEFAULT 'a b')",
        "CREATE TABLE t (r TEXT DEFAULT 'a  b')",
    ),
    "quoted-name-with-space": ('CREATE TABLE t ("a b" TEXT)', 'CREATE TABLE t ("a  b" TEXT)'),
    "non-ascii-letter-case": ("CREATE TABLE t (Über TEXT)", "CREATE TABLE t (über TEXT)"),
    "non-ascii-case-folding": (
        "CREATE TABLE t (password_hash TEXT)",
        "CREATE TABLE t (paßword_hash TEXT)",
    ),
    "not-null": ("CREATE TABLE t (a TEXT NOT NULL)", "CREATE TABLE t (a TEXT)"),
    "without-rowid": (
        "CREATE TABLE t (a TEXT PRIMARY KEY)",
        "CREATE TABLE t (a TEXT PRIMARY KEY) WITHOUT ROWID",
    ),
}


@pytest.mark.parametrize(("before", "after"), DIFFERENT.values(), ids=DIFFERENT.keys())
def test_semantic_differences_change_the_fingerprint(before: str, after: str) -> None:
    assert _digest(before) != _digest(after)


INDEXES_AND_TRIGGERS = {
    "composite-index-order": (
        "CREATE INDEX i ON t (a, b)",
        "CREATE INDEX i ON t (b, a)",
        "index",
    ),
    "index-sort-direction": ("CREATE INDEX i ON t (a)", "CREATE INDEX i ON t (a DESC)", "index"),
    "partial-index": ("CREATE INDEX i ON t (a)", "CREATE INDEX i ON t (a) WHERE a > 0", "index"),
    "trigger-condition": (
        "CREATE TRIGGER g BEFORE DELETE ON t WHEN OLD.a = 1 BEGIN SELECT RAISE(ABORT, 'x'); END",
        "CREATE TRIGGER g BEFORE DELETE ON t WHEN OLD.a = 2 BEGIN SELECT RAISE(ABORT, 'x'); END",
        "trigger",
    ),
    "trigger-message": (
        "CREATE TRIGGER g BEFORE DELETE ON t BEGIN SELECT RAISE(ABORT, 'x'); END",
        "CREATE TRIGGER g BEFORE DELETE ON t BEGIN SELECT RAISE(IGNORE); END",
        "trigger",
    ),
}


@pytest.mark.parametrize(
    ("before", "after", "kind"), INDEXES_AND_TRIGGERS.values(), ids=INDEXES_AND_TRIGGERS.keys()
)
def test_index_and_trigger_differences_change_the_fingerprint(
    before: str, after: str, kind: str
) -> None:
    assert _digest(before, kind) != _digest(after, kind)


SAME = {
    "whitespace-and-comments": (
        "CREATE TABLE t (a TEXT NOT NULL, b INT)",
        "CREATE  TABLE t(\n\ta   TEXT NOT NULL, -- note\n b INT /* x */)",
    ),
    "ascii-keyword-and-name-case": ("CREATE TABLE t (a TEXT)", "create table T (A text)"),
    "optional-quotes": ("CREATE TABLE t (a TEXT)", 'CREATE TABLE "t" ([a] TEXT)'),
}


@pytest.mark.parametrize(("before", "after"), SAME.values(), ids=SAME.keys())
def test_formatting_alone_does_not_change_the_fingerprint(before: str, after: str) -> None:
    assert _digest(before) == _digest(after)


def test_reordered_columns_in_a_stored_table_are_refused(data_dir: Path) -> None:
    path = approved_database(data_dir)
    rewrite_schema(
        path,
        "job_leases",
        "name VARCHAR(64) NOT NULL, \n\towner VARCHAR(128) NOT NULL,",
        "owner VARCHAR(128) NOT NULL, \n\tname VARCHAR(64) NOT NULL,",
    )
    assert_refused_and_untouched(path)


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE INDEX ix_extra ON users (status)",
        "CREATE UNIQUE INDEX ix_extra ON sessions (csrf_token_hash)",
        "CREATE VIEW v AS SELECT 1",
        "CREATE TRIGGER t_extra AFTER DELETE ON job_leases BEGIN SELECT 1; END",
        "CREATE TABLE extra (a)",
    ],
    ids=["index", "unique-index", "view", "trigger", "table"],
)
def test_each_kind_of_unexpected_object_is_refused(data_dir: Path, statement: str) -> None:
    path = approved_database(data_dir)
    sql(path, statement)
    assert_refused_and_untouched(path)


# --- Final review: business features only through the composition root ---------------------------

COMPOSITION_ROOT = {"src/ogk/bootstrap.py", "src/ogk/main.py"}
REGISTRATION = (
    "include_router(",
    "add_api_route(",
    "add_api_websocket_route(",
    "add_websocket_route(",
    ".mount(",
    "jobs.register(",
    "principal_resolvers =",
    "principal_resolvers.",
)


def test_only_the_composition_root_registers_routes_jobs_and_login_handlers() -> None:
    offenders = []
    for path in sorted((ROOT / "src/ogk").rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if relative in COMPOSITION_ROOT:
            continue
        for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if any(marker in code for marker in REGISTRATION):
                offenders.append(f"{relative}:{number}")
    # auth_guards reads the registered resolvers; it does not register any.
    assert [o for o in offenders if not o.startswith("src/ogk/platform/web/auth_guards.py")] == []
