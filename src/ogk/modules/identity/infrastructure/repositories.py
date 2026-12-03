"""SQL repositories for users and sessions (data-model.md §3.1; R-12).

``users.email_enc`` and ``users.display_name_enc`` are AES-GCM encrypted; lookups by e-mail go
through the keyed ``users.email_index`` blind index, so no readable address is ever stored.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.orm import Session as OrmSession

from ogk.modules.identity.domain.model import AccountStatus, EmailAddress, Role, Session, User
from ogk.modules.identity.infrastructure.models import SessionRow, UserRow
from ogk.platform.security.cipher import FieldCipher
from ogk.platform.security.hmac_index import BlindIndexer

EMAIL_AAD = "users.email"
DISPLAY_NAME_AAD = "users.display_name"


class SqlUserRepository:
    def __init__(self, session: OrmSession, cipher: FieldCipher, indexer: BlindIndexer) -> None:
        self._db = session
        self._cipher = cipher
        self._indexer = indexer

    def _to_domain(self, row: UserRow) -> User:
        return User(
            id=row.id,
            role=Role(row.role),
            email=EmailAddress(self._cipher.decrypt_str(row.email_enc, aad=EMAIL_AAD)),
            display_name=self._cipher.decrypt_str(row.display_name_enc, aad=DISPLAY_NAME_AAD),
            password_hash=row.password_hash,
            must_change_password=row.must_change_password,
            temp_password_expires_at=row.temp_password_expires_at,
            status=AccountStatus(row.status),
            failed_login_count=row.failed_login_count,
            locked_until=row.locked_until,
            password_changed_at=row.password_changed_at,
            created_by_user_id=row.created_by_user_id,
            version=row.version,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _write(self, row: UserRow, user: User) -> None:
        row.role = user.role.value
        row.email_index = self._indexer.email_index(user.email.value)
        row.email_enc = self._cipher.encrypt(user.email.value, aad=EMAIL_AAD)
        row.display_name_enc = self._cipher.encrypt(user.display_name, aad=DISPLAY_NAME_AAD)
        row.password_hash = user.password_hash
        row.must_change_password = user.must_change_password
        row.temp_password_expires_at = user.temp_password_expires_at
        row.status = user.status.value
        row.failed_login_count = user.failed_login_count
        row.locked_until = user.locked_until
        row.password_changed_at = user.password_changed_at
        row.created_by_user_id = user.created_by_user_id
        row.version = user.version
        row.created_at = user.created_at
        row.updated_at = user.updated_at

    def get(self, user_id: uuid.UUID) -> User | None:
        row = self._db.get(UserRow, user_id)
        return None if row is None else self._to_domain(row)

    def by_email(self, email: EmailAddress) -> User | None:
        row = self._db.scalar(
            select(UserRow).where(UserRow.email_index == self._indexer.email_index(email.value))
        )
        return None if row is None else self._to_domain(row)

    def email_taken(self, email: EmailAddress) -> bool:
        index = self._indexer.email_index(email.value)
        return self._db.scalar(select(UserRow.id).where(UserRow.email_index == index)) is not None

    def add(self, user: User) -> None:
        row = UserRow(id=user.id)
        self._write(row, user)
        self._db.add(row)
        self._db.flush()

    def save(self, user: User) -> None:
        row = self._db.get(UserRow, user.id)
        if row is None:
            raise LookupError("user does not exist")
        self._write(row, user)
        self._db.flush()

    def page(
        self, role: Role, after: tuple[dt.datetime, uuid.UUID] | None, limit: int
    ) -> list[User]:
        query = select(UserRow).where(UserRow.role == role.value)
        if after is not None:
            created, last_id = after
            query = query.where(
                or_(
                    UserRow.created_at > created,
                    and_(UserRow.created_at == created, UserRow.id > last_id),
                )
            )
        rows = self._db.scalars(query.order_by(UserRow.created_at, UserRow.id).limit(limit))
        return [self._to_domain(row) for row in rows]


class SqlSessionRepository:
    def __init__(self, session: OrmSession) -> None:
        self._db = session

    @staticmethod
    def _to_domain(row: SessionRow) -> Session:
        return Session(
            id=row.id,
            user_id=row.user_id,
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
            password_change_only=row.password_change_only,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
        )

    def add(self, session: Session, token_hash: bytes, csrf_token_hash: bytes) -> None:
        self._db.add(
            SessionRow(
                id=session.id,
                user_id=session.user_id,
                token_hash=token_hash,
                csrf_token_hash=csrf_token_hash,
                expires_at=session.expires_at,
                revoked_at=session.revoked_at,
                password_change_only=session.password_change_only,
                created_at=session.created_at,
                last_used_at=session.last_used_at,
            )
        )
        self._db.flush()

    def by_token_hash(self, token_hash: bytes) -> tuple[Session, bytes] | None:
        row = self._db.scalar(select(SessionRow).where(SessionRow.token_hash == token_hash))
        return None if row is None else (self._to_domain(row), row.csrf_token_hash)

    def get(self, session_id: uuid.UUID) -> Session | None:
        row = self._db.get(SessionRow, session_id)
        return None if row is None else self._to_domain(row)

    def save(self, session: Session) -> None:
        self._db.execute(
            update(SessionRow)
            .where(SessionRow.id == session.id)
            .values(
                revoked_at=session.revoked_at,
                password_change_only=session.password_change_only,
                last_used_at=session.last_used_at,
            )
        )

    def touch(self, session_id: uuid.UUID, last_used_at: dt.datetime) -> bool:
        result = self._db.execute(
            update(SessionRow)
            .where(SessionRow.id == session_id, SessionRow.revoked_at.is_(None))
            .values(last_used_at=last_used_at)
        )
        return int(result.rowcount) == 1  # type: ignore[attr-defined]

    def set_csrf_hash(self, session_id: uuid.UUID, csrf_token_hash: bytes) -> None:
        self._db.execute(
            update(SessionRow)
            .where(SessionRow.id == session_id)
            .values(csrf_token_hash=csrf_token_hash)
        )

    def revoke_all(
        self, user_id: uuid.UUID, now: dt.datetime, *, except_id: uuid.UUID | None = None
    ) -> int:
        query = update(SessionRow).where(
            SessionRow.user_id == user_id, SessionRow.revoked_at.is_(None)
        )
        if except_id is not None:
            query = query.where(SessionRow.id != except_id)
        result = self._db.execute(query.values(revoked_at=now))
        return int(result.rowcount)  # type: ignore[attr-defined]

    def delete_finished_before(self, cutoff: dt.datetime, limit: int) -> int:
        ids = select(SessionRow.id).where(
            or_(SessionRow.expires_at <= cutoff, SessionRow.revoked_at <= cutoff)
        )
        chunk = list(self._db.scalars(ids.limit(limit)))
        if not chunk:
            return 0
        self._db.execute(delete(SessionRow).where(SessionRow.id.in_(chunk)))
        return len(chunk)
