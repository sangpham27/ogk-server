"""No readable personal data in the database file (tasks T065; NFR-003; R-12)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from ogk.platform.config import Settings
from tests._support.accounts import (
    API,
    active_parent,
    bootstrap_admin,
    create_child,
    sign_in,
)

pytestmark = [pytest.mark.integration, pytest.mark.privacy, pytest.mark.req("NFR-003")]

EMAIL = "robin.example-parent@example.com"
PARENT_NAME = "Robin Quillfeather"
CHILD_NAME = "Zephyrine"


def database_bytes(settings: Settings, app: Any) -> bytes:
    with app.state.container.engine.connect() as conn:
        conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    files = [settings.database_file, Path(f"{settings.database_file}-wal")]
    return b"".join(p.read_bytes() for p in files if p.exists())


def test_emails_and_display_names_are_never_stored_readably(
    settings: Settings, business_app: Any, bclient: TestClient
) -> None:
    admin_account = bootstrap_admin(business_app, email="operator.admin@example.com")
    admin = sign_in(business_app, admin_account.email, admin_account.password)
    parent = active_parent(business_app, bclient, admin, EMAIL, display_name=PARENT_NAME)
    session = sign_in(business_app, parent.email, parent.password)
    assert create_child(bclient, session, display_name=CHILD_NAME).status_code == 201
    renamed = bclient.patch(
        f"{API}/parents/me", json={"display_name": PARENT_NAME + " Jr"}, headers=session.headers()
    )
    assert renamed.status_code == 200
    raw = database_bytes(settings, business_app)
    for value in (EMAIL, "operator.admin@example.com", PARENT_NAME, CHILD_NAME):
        for encoded in (value.encode("utf-8"), value.encode("utf-16-le")):
            assert encoded not in raw, value
            assert encoded.lower() not in raw.lower(), value


def test_email_lookups_use_a_keyed_blind_index(business_app: Any, bclient: TestClient) -> None:
    bootstrap_admin(business_app)
    with business_app.state.container.engine.connect() as conn:
        index = conn.execute(text("SELECT email_index FROM users")).scalar_one()
    assert len(index) == 32
    import hashlib  # noqa: PLC0415

    assert index != hashlib.sha256(b"admin@example.com").digest()
