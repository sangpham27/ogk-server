"""No readable personal data in the database file (tasks T065; NFR-003; R-12)."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
)
from fastapi.testclient import TestClient
from sqlalchemy import text

from ogk.platform.config import Settings
from tests._support.accounts import (
    API,
    NEW_PASSWORD,
    PASSWORD,
    active_parent,
    bootstrap_admin,
    change_password,
    create_child,
    login_http,
    provision_parent,
    session_from,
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


def _key_material(settings: Settings) -> dict[str, bytes]:
    """Every secret the server holds, raw and in the encodings it is configured with."""
    signing_pem = settings.policy_signing_key.get_secret_value()
    signing = load_pem_private_key(signing_pem.encode(), password=None)
    seed = signing.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    material = {"index key": settings.index_key_bytes(), "signing seed": seed}
    for key_id, key in settings.data_key_bytes().items():
        material[f"data key {key_id}"] = key
    encoded = {f"{name} (base64)": base64.b64encode(raw) for name, raw in material.items()}
    pem_body = "".join(line for line in signing_pem.splitlines() if "-----" not in line)
    return {**material, **encoded, "signing key (PEM body)": pem_body.encode()}


@pytest.mark.req("NFR-003")
def test_us1_22_no_key_material_is_stored_in_the_database(
    settings: Settings, business_app: Any, bclient: TestClient
) -> None:
    """US1.22: the encryption, index, and signing keys are not in the database (T271, F5)."""
    admin_account = bootstrap_admin(business_app, email="operator.admin@example.com")
    admin = sign_in(business_app, admin_account.email, admin_account.password)
    parent = active_parent(business_app, bclient, admin, EMAIL, display_name=PARENT_NAME)
    session = sign_in(business_app, parent.email, parent.password)
    assert create_child(bclient, session, display_name=CHILD_NAME).status_code == 201
    raw = database_bytes(settings, business_app)
    material = _key_material(settings)
    assert len(material) >= 6
    for name, value in material.items():
        assert len(value) >= 32, name
        assert value not in raw, name


CLIENT_ADDRESS = "203.0.113.77"  # RFC 5737 documentation range


@pytest.mark.req("NFR-003")
def test_client_addresses_are_never_stored_readably(
    settings: Settings, business_app: Any, bclient: TestClient
) -> None:
    """NFR-003: source addresses are encrypted at rest, never readable (T279, finding G1).

    Every request comes from one known address, so each security event and audit record written
    on the way holds it: sign-ins, provisioning, a password change, a child create.
    """
    client = TestClient(business_app, base_url="https://testserver", client=(CLIENT_ADDRESS, 40000))
    admin_account = bootstrap_admin(business_app)
    admin = session_from(login_http(client, admin_account.email, admin_account.password))
    _, temporary = provision_parent(client, admin, EMAIL, PARENT_NAME)
    first = session_from(login_http(client, EMAIL, temporary))
    assert change_password(client, first, temporary, PASSWORD).status_code == 204
    assert change_password(client, first, PASSWORD, NEW_PASSWORD).status_code == 204
    assert create_child(client, first, display_name=CHILD_NAME).status_code == 201
    assert login_http(client, EMAIL, "Not-The-Password-1").status_code == 401

    with business_app.state.container.engine.connect() as conn:
        written = conn.execute(
            text(
                "SELECT (SELECT COUNT(*) FROM security_events WHERE source_ip_enc IS NOT NULL),"
                " (SELECT COUNT(*) FROM admin_audit_records),"
                " (SELECT COUNT(*) FROM household_audit_records)"
            )
        ).one()
    assert all(count >= 1 for count in written), written
    with business_app.state.container.engine.connect() as conn:
        stored = conn.execute(
            text("SELECT source_ip_enc FROM household_audit_records LIMIT 1")
        ).scalar_one()
    cipher = business_app.state.container.business.cipher
    aad = "household_audit_records.source_ip_enc"
    assert cipher.decrypt_str(stored, aad=aad) == CLIENT_ADDRESS  # this address was recorded
    raw = database_bytes(settings, business_app)
    for encoded in (CLIENT_ADDRESS.encode("utf-8"), CLIENT_ADDRESS.encode("utf-16-le")):
        assert encoded not in raw
