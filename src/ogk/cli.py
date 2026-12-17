"""`ogk` command-line interface (tasks T047, T048)."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from ogk.platform.config import ConfigError, load_settings
from ogk.platform.instance import (
    EXIT_CONFIG,
    StartupRefused,
    check_worker_count,
    enforce_single_instance,
)
from ogk.platform.logging import configure_logging
from ogk.platform.security.keys_cli import KeysCliError, write_env_file
from ogk.platform.transport import is_loopback


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn  # noqa: PLC0415 - only needed for this command

    from ogk.platform.security.tls import TlsConfigError, build_server_ssl_context  # noqa: PLC0415

    if args.workers != 1:
        raise StartupRefused(
            f"--workers {args.workers} is not supported: exactly one worker (ADR-0002)"
        )
    settings = load_settings()
    check_worker_count(os.environ, settings.env)
    has_tls = settings.tls_cert is not None and settings.tls_key is not None
    if not has_tls and not (settings.env == "development" and is_loopback(settings.bind_host)):
        raise StartupRefused("TLS is required unless running in development on a loopback address")
    if args.reload:
        if has_tls or settings.env != "development":
            raise StartupRefused("--reload is only available in development without TLS")
        uvicorn.run(
            "ogk.main:create_app_from_env",
            factory=True,
            host=settings.bind_host,
            port=settings.bind_port,
            reload=True,
            workers=1,
            access_log=False,
        )
        return 0
    from ogk.main import create_app  # noqa: PLC0415 - import after settings validation

    configure_logging(settings.log_level)  # before uvicorn logs anything
    # Take the lock before uvicorn starts: a refusal raised inside the lifespan would exit with
    # uvicorn's own status instead of 78.
    lock = enforce_single_instance(settings.data_dir, settings.env)
    try:
        config = uvicorn.Config(
            create_app(settings, instance_lock=lock),
            host=settings.bind_host,
            port=settings.bind_port,
            workers=1,
            access_log=False,
            log_config=None,  # keep the JSON handlers installed above
            timeout_graceful_shutdown=10,
            # Device WebSocket (websocket-protocol.md §2): ping every 30 s, close without a pong
            # within 20 s, frames of at most 64 KiB.
            ws_ping_interval=30.0,
            ws_ping_timeout=20.0,
            ws_max_size=64 * 1024,
            proxy_headers=bool(settings.trusted_proxies),
            forwarded_allow_ips=",".join(settings.trusted_proxies) or None,
        )
        config.load()
        if settings.tls_cert is not None and settings.tls_key is not None:
            try:
                config.ssl = build_server_ssl_context(settings.tls_cert, settings.tls_key)
            except TlsConfigError as exc:
                raise StartupRefused(str(exc)) from None
        uvicorn.Server(config).run()
    finally:
        if lock is not None:
            lock.release()  # release() is idempotent; the lifespan may already have released it
    return 0


def cmd_keys_generate(args: argparse.Namespace) -> int:
    environment = os.environ.get("OGK_ENV", "development")
    env_file = Path(args.env_file)
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == "OGK_ENV":
                environment = value.strip().strip('"')
    write_env_file(env_file, environment=environment, force=args.force)
    print(f"wrote development keys to {env_file}")
    return 0


def cmd_maintenance_run(args: argparse.Namespace) -> int:
    from ogk.bootstrap import build_container  # noqa: PLC0415

    container = build_container(load_settings())
    if args.job not in container.jobs.names:
        print(
            f"unknown job {args.job!r}; known jobs: {', '.join(container.jobs.names) or '(none)'}",
            file=sys.stderr,
        )
        return 2
    ran = container.jobs.run_once(args.job)
    print("completed" if ran else "skipped: another run holds the lease")
    return 0


def cmd_audit_verify(args: argparse.Namespace) -> int:  # noqa: ARG001 - no options
    """Verify every household's household and policy audit chains (FR-074, R-14, R-40; T297,
    T307).

    Prints counts only, one line per kind of chain, never an id, a value, or an address. Exit
    status: 0 when every chain verifies, 1 on a break in either kind, 2 when the records cannot be
    read.
    """
    from ogk.bootstrap import build_container  # noqa: PLC0415

    container = build_container(load_settings())
    try:
        business = container.business
        if business is None:
            print("audit verify needs the full exposure profile", file=sys.stderr)
            return EXIT_CONFIG
        try:
            audit = business.audit
            reports = container.uow.run(
                lambda uow: {
                    "household": audit.verify_household_chains(uow),
                    "policy": audit.verify_policy_chains(uow),
                },
                write=False,
            )
        except Exception:  # noqa: BLE001 - any read or decryption failure; no detail is printed
            print("audit verify failed: the audit records could not be read", file=sys.stderr)
            return 2
    finally:
        container.engine.dispose()
    for kind, report in reports.items():
        print(
            f"{kind} audit: households checked: {report.households},"
            f" records checked: {report.records}, breaks: {report.breaks}"
        )
    return 0 if all(r.breaks == 0 for r in reports.values()) else 1


def cmd_privacy_journal_status(args: argparse.Namespace) -> int:  # noqa: ARG001 - no options
    """Read-only state of the deletion journal (R-93, R-94; T194): its entries and
    ``pruned_through``, the database's applied sequence and the entries a start would replay.
    Counts only. Exit status 0, 2 when the journal or the database cannot be read."""
    from ogk.bootstrap import build_container  # noqa: PLC0415

    container = build_container(load_settings())
    try:
        if container.business is None:
            print("journal-status needs the full exposure profile", file=sys.stderr)
            return EXIT_CONFIG
        try:
            status = container.business.privacy.replay.status()
        except Exception:  # noqa: BLE001 - any read failure; no detail is printed
            print("journal-status failed: the journal or the database could not be read",
                  file=sys.stderr)  # fmt: skip
            return 2
    finally:
        container.engine.dispose()
    print(f"journal entries: {status.entries}")
    print(f"pruned through: {status.pruned_through}")
    print(f"database applied sequence: {status.applied_seq}")
    print(f"entries to replay: {status.to_replay}")
    return 0


def cmd_admin_create(
    args: argparse.Namespace, prompt: Callable[[str], str] = getpass.getpass
) -> int:
    """Create an administrator account (data-model.md §3.1; tasks T071).

    The password is read from the terminal without echo and never accepted as an argument, so it
    cannot leak into shell history or process listings.
    """
    from ogk.bootstrap import build_container  # noqa: PLC0415
    from ogk.shared.domain.errors import DomainError  # noqa: PLC0415

    container = build_container(load_settings())
    try:
        if container.business is None:
            print("administrators cannot be created in this environment", file=sys.stderr)
            return EXIT_CONFIG
        password = prompt("Password (at least 10 characters): ")
        if prompt("Repeat the password: ") != password:
            print("the passwords do not match", file=sys.stderr)
            return 2
        try:
            container.business.identity.bootstrap_admin.execute(
                email=args.email, display_name=args.display_name, password=password
            )
        except DomainError as exc:
            issues = ", ".join(str(d.get("issue")) for d in exc.details) or exc.code
            print(f"administrator not created: {issues}", file=sys.stderr)
            return 2
    finally:
        container.engine.dispose()
    print("administrator created")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ogk", description="OpenGuard Kids backend")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the API server (single worker)")
    serve.add_argument("--workers", type=int, default=1)
    serve.add_argument("--reload", action="store_true")
    serve.set_defaults(func=cmd_serve)

    keys = sub.add_parser("keys", help="key management").add_subparsers(
        dest="keys_command", required=True
    )
    gen = keys.add_parser("generate", help="write development keys into an env file")
    gen.add_argument("--env-file", default=".env")
    gen.add_argument("--force", action="store_true")
    gen.set_defaults(func=cmd_keys_generate)

    admin = sub.add_parser("admin", help="administrator accounts").add_subparsers(
        dest="admin_command", required=True
    )
    create = admin.add_parser("create", help="create an administrator (prompts for a password)")
    create.add_argument("--email", required=True)
    create.add_argument("--display-name", required=True)
    create.set_defaults(func=cmd_admin_create)

    audit = sub.add_parser("audit", help="audit records").add_subparsers(
        dest="audit_command", required=True
    )
    audit_verify = audit.add_parser("verify", help="verify every household's audit hash chains")
    audit_verify.set_defaults(func=cmd_audit_verify)

    privacy = sub.add_parser("privacy", help="privacy deletions").add_subparsers(
        dest="privacy_command", required=True
    )
    journal_status = privacy.add_parser(
        "journal-status", help="the deletion journal's state, counts only (read-only)"
    )
    journal_status.set_defaults(func=cmd_privacy_journal_status)

    maint = sub.add_parser("maintenance", help="background jobs").add_subparsers(
        dest="m", required=True
    )
    run = maint.add_parser("run", help="run one background job now")
    run.add_argument("job")
    run.set_defaults(func=cmd_maintenance_run)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except StartupRefused as exc:
        print(f"startup refused: {exc}", file=sys.stderr)
        return exc.exit_code
    except (ConfigError, KeysCliError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_CONFIG


if __name__ == "__main__":
    raise SystemExit(main())
