"""Audit foundation (T027; research R-14, C1; FR-073, FR-074, FR-076, FR-077)."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from ogk.modules.audit.public import AuditRecorder, verify_policy_audit_chain
from ogk.platform.clock import FakeClock
from ogk.platform.db.engine import create_db_engine
from ogk.platform.db.types import to_db_ts
from ogk.platform.db.uow import UnitOfWorkFactory
from ogk.platform.ids import SequentialIdGenerator
from ogk.platform.security.cipher import FieldCipher
from ogk.shared.domain.audit_context import AuditContext
from tests._support.db import migrate

pytestmark = [pytest.mark.integration, pytest.mark.req("FR-073", "FR-074", "FR-076", "FR-077")]

NOW = dt.datetime(2026, 11, 29, 8, 0, tzinfo=dt.UTC)


@pytest.fixture
def env(tmp_path: Path) -> Iterator[tuple[UnitOfWorkFactory, AuditRecorder, uuid.UUID]]:
    db = tmp_path / "audit.sqlite3"
    migrate(db)
    factory = UnitOfWorkFactory(create_db_engine(db))
    recorder = AuditRecorder(
        FieldCipher({"k1": b"a" * 32}, "k1"), FakeClock(NOW), SequentialIdGenerator()
    )
    parent = uuid.uuid4()
    with factory.write() as uow:
        uow.session.execute(
            text(
                "INSERT INTO users (id, role, email_index, email_enc, display_name_enc, "
                "password_hash, must_change_password, status, failed_login_count, "
                "password_changed_at, version, created_at, updated_at) "
                "VALUES (:id, 'PARENT', :ix, x'00', x'00', 'h', 0, 'ACTIVE', 0, "
                ":ts, 1, :ts, :ts)"
            ),
            {"id": str(parent), "ix": uuid.uuid4().bytes * 2, "ts": "2026-11-29T08:00:00.000000Z"},
        )
    yield factory, recorder, parent
    factory.engine.dispose()


def _ctx(parent: uuid.UUID) -> AuditContext:
    return AuditContext(actor_user_id=parent, actor_role="PARENT", source_ip="198.51.100.7")


def _record(recorder: AuditRecorder, uow: object, parent: uuid.UUID, version: int) -> uuid.UUID:
    return recorder.record_policy_change(
        uow,
        _ctx(parent),
        parent_id=parent,
        child_id=uuid.uuid4(),
        policy_id=uuid.uuid4(),
        device_id=None,
        action="POLICY_PUBLISHED",
        policy_version=version,
        previous_value={"v": version - 1},
        new_value={"v": version},
    )


def test_policy_change_is_recorded_in_the_callers_transaction(env) -> None:  # type: ignore[no-untyped-def]
    factory, recorder, parent = env
    with pytest.raises(RuntimeError), factory.write() as uow:  # noqa: PT012 - rollback of the whole unit
        _record(recorder, uow, parent, 1)
        raise RuntimeError("business write failed")
    with factory.read() as uow:
        assert uow.session.execute(text("SELECT count(*) FROM policy_audit_records")).scalar() == 0
    with factory.write() as uow:
        _record(recorder, uow, parent, 1)
    with factory.read() as uow:
        assert uow.session.execute(text("SELECT count(*) FROM policy_audit_records")).scalar() == 1


def test_hash_chain_links_records_and_detects_tampering(env) -> None:  # type: ignore[no-untyped-def]
    factory, recorder, parent = env
    for v in (1, 2, 3):
        with factory.write() as uow:
            _record(recorder, uow, parent, v)
    with factory.read() as uow:
        assert verify_policy_audit_chain(uow, recorder, parent) is True
        seqs = (
            uow.session.execute(text("SELECT seq FROM policy_audit_records ORDER BY seq"))
            .scalars()
            .all()
        )
    assert seqs == [1, 2, 3]
    # Tamper with stored content behind the triggers (simulating direct file manipulation).
    with factory.engine.begin() as conn:
        conn.exec_driver_sql("DROP TRIGGER policy_audit_records_no_update")
        conn.exec_driver_sql(
            "UPDATE policy_audit_records SET new_value = '{\"v\":99}' WHERE seq = 2"
        )
    with factory.read() as uow:
        assert verify_policy_audit_chain(uow, recorder, parent) is False


def test_hash_covers_plaintext_not_ciphertext(env) -> None:  # type: ignore[no-untyped-def]
    factory, recorder, parent = env
    with factory.write() as uow:
        _record(recorder, uow, parent, 1)
    rotated = AuditRecorder(
        FieldCipher({"k1": b"a" * 32, "k2": b"b" * 32}, "k2"),
        FakeClock(NOW),
        SequentialIdGenerator(),
    )
    with factory.read() as uow:
        assert verify_policy_audit_chain(uow, rotated, parent) is True


def test_non_system_actor_requires_source_ip() -> None:
    with pytest.raises(ValueError, match="source IP"):
        AuditContext(actor_user_id=uuid.uuid4(), actor_role="PARENT", source_ip=None)
    AuditContext.system("job:test", NOW)  # SYSTEM carries its origin instead (R-39, T304)


def test_database_check_rejects_parent_record_without_ip(env) -> None:  # type: ignore[no-untyped-def]
    factory, _, parent = env
    with pytest.raises(DBAPIError, match="CHECK"), factory.write() as uow:
        uow.session.execute(
            text(
                "INSERT INTO policy_audit_records (id, parent_id, seq, child_id, policy_id, "
                "action, actor_role, occurred_at, prev_hash, record_hash, hash_version, "
                "created_at) "
                "VALUES (:id, :p, 1, :c, :pol, "
                "'POLICY_CREATED', 'PARENT', :ts, x'00', x'00', 1, :ts)"
            ),
            {
                "id": str(uuid.uuid4()),
                "p": str(parent),
                "c": str(uuid.uuid4()),
                "pol": str(uuid.uuid4()),
                "ts": "2026-11-29T08:00:00.000000Z",
            },
        )


def test_audit_tables_reject_update_and_delete(env) -> None:  # type: ignore[no-untyped-def]
    factory, recorder, parent = env
    with factory.write() as uow:
        _record(recorder, uow, parent, 1)
        recorder.record_admin_action(
            uow,
            _ctx(parent),
            action="PARENT_PROVISIONED",
            target_type="user",
            target_id=str(parent),
            previous_value=None,
            new_value={"status": "ACTIVE"},
        )
        recorder.record_security_event(
            uow,
            event_type="LOGIN_SUCCEEDED",
            user_id=parent,
            device_id=None,
            source_ip="198.51.100.7",
            reason_code=None,
        )
    for sql in (
        "UPDATE policy_audit_records SET action = 'POLICY_CREATED'",
        "DELETE FROM policy_audit_records",
        "UPDATE admin_audit_records SET action = 'PARENT_DISABLED'",
        "DELETE FROM admin_audit_records",
        "UPDATE security_events SET reason_code = 'x'",
        "DELETE FROM security_events",
    ):
        with pytest.raises(DBAPIError, match=r"append-only|retention"), factory.write() as uow:
            uow.session.execute(text(sql))


def test_security_event_may_only_be_pseudonymized(env) -> None:  # type: ignore[no-untyped-def]
    factory, recorder, parent = env
    with factory.write() as uow:
        recorder.record_security_event(
            uow,
            event_type="LOGIN_FAILED",
            user_id=parent,
            device_id=None,
            source_ip="198.51.100.7",
            reason_code="BAD_PASSWORD",
        )
    with factory.write() as uow:
        uow.session.execute(text("UPDATE security_events SET user_id = NULL"))
    with factory.read() as uow:
        assert uow.session.execute(text("SELECT user_id FROM security_events")).scalar() is None


def test_policy_audit_delete_allowed_only_while_owner_is_purging(env) -> None:  # type: ignore[no-untyped-def]
    factory, recorder, parent = env
    with factory.write() as uow:
        _record(recorder, uow, parent, 1)
        uow.session.execute(
            text("UPDATE users SET status = 'PURGING' WHERE id = :id"), {"id": str(parent)}
        )
    with factory.write() as uow:
        uow.session.execute(text("DELETE FROM policy_audit_records"))
    with factory.read() as uow:
        assert uow.session.execute(text("SELECT count(*) FROM policy_audit_records")).scalar() == 0


def test_secrets_are_not_stored_in_plaintext(env) -> None:  # type: ignore[no-untyped-def]
    factory, recorder, parent = env
    with factory.write() as uow:
        _record(recorder, uow, parent, 1)
    raw = Path(str(factory.engine.url.database)).read_bytes()
    assert b"198.51.100.7" not in raw  # source IP is encrypted at rest


def test_rows_older_than_the_retention_window_can_be_deleted(env) -> None:  # type: ignore[no-untyped-def]
    # The triggers compare with the database clock, so use real timestamps on both sides.
    factory, _, parent = env
    now = dt.datetime.now(dt.UTC)
    cipher = FieldCipher({"k1": b"a" * 32}, "k1")
    for age_days in (366, 364):
        recorder = AuditRecorder(
            cipher, FakeClock(now - dt.timedelta(days=age_days)), SequentialIdGenerator(age_days)
        )
        with factory.write() as uow:
            recorder.record_admin_action(
                uow,
                _ctx(parent),
                action="PARENT_DISABLED",
                target_type="user",
                target_id=str(age_days),
                previous_value=None,
                new_value=None,
            )
            recorder.record_security_event(
                uow,
                event_type="LOGOUT",
                user_id=None,
                device_id=None,
                source_ip=None,
                reason_code=str(age_days),
            )
    cutoff = to_db_ts(now - dt.timedelta(days=365))
    for table in ("admin_audit_records", "security_events"):
        with factory.write() as uow:
            uow.session.execute(
                text(f"DELETE FROM {table} WHERE occurred_at < :c"),  # noqa: S608 - fixed names
                {"c": cutoff},
            )
        with factory.read() as uow:
            assert uow.session.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 1  # noqa: S608
