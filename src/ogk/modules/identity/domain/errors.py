"""Identity errors. They carry machine codes only, never submitted values."""

from __future__ import annotations

from ogk.shared.domain.errors import Conflict, Unauthenticated


class InvalidCredentials(Unauthenticated):
    """Unknown e-mail, wrong password, expired temporary password, an inactive or a locked account.

    All of them look the same to the caller (R-09). There is deliberately no separate "locked"
    error: it would reveal that the account exists (FR-003).
    """

    code = "INVALID_CREDENTIALS"
    message = "The e-mail address or password is incorrect."


class SessionExpired(Unauthenticated):
    """The session ended (30 minutes idle or 12 h after sign-in). Returned once, then revoked."""

    code = "SESSION_EXPIRED"
    message = "The session has expired. Sign in again."


class EmailAlreadyExists(Conflict):
    def __init__(self) -> None:
        super().__init__(
            code="EMAIL_ALREADY_EXISTS", message="An account with this e-mail already exists."
        )
