"""Account helpers for US1 tests (tasks T055 - T065).

Sessions are obtained in two ways:

- over HTTP (``login_http``), when the test is about the login endpoint itself;
- through the ``Login`` use case with a documentation-range source address (``sign_in``), so tests
  that need many sessions never trip the per-address login limit.

The client's cookie jar is always cleared after an HTTP login: tests send the session explicitly,
so a stale cookie can never authenticate a request by accident.
"""

from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

ADMIN_EMAIL = "admin@example.com"
PASSWORD = "Correct-Horse-9-Battery"
NEW_PASSWORD = "Another-Long-Passphrase-7"
API = "/api/v1"

_addresses = itertools.count(1)


def documentation_ip() -> str:
    """A fresh address from 198.51.100.0/24 (RFC 5737) per call."""
    n = next(_addresses)
    return f"198.51.{100 + n // 250}.{n % 250 + 1}"


@dataclass(frozen=True)
class Session:
    user_id: uuid.UUID
    token: str
    csrf_token: str

    def headers(self, *, csrf: bool = True) -> dict[str, str]:
        headers = {"Cookie": f"ogk_session={self.token}"}
        if csrf:
            headers["X-CSRF-Token"] = self.csrf_token
        return headers


@dataclass(frozen=True)
class Account:
    user_id: uuid.UUID
    email: str
    password: str


def identity(app: FastAPI) -> Any:
    business = app.state.container.business
    assert business is not None, "business services are not composed"
    return business.identity


def bootstrap_admin(app: FastAPI, email: str = ADMIN_EMAIL) -> Account:
    user_id = identity(app).bootstrap_admin.execute(
        email=email, display_name="Operator", password=PASSWORD
    )
    return Account(user_id, email, PASSWORD)


def sign_in(app: FastAPI, email: str, password: str) -> Session:
    result = identity(app).login.execute(
        email=email, password=password, source_ip=documentation_ip()
    )
    return Session(result.user_id, result.session_token, result.csrf_token)


def login_http(client: TestClient, email: str, password: str) -> Any:
    response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    client.cookies.clear()
    return response


def session_from(response: Any) -> Session:
    assert response.status_code == 200, response.text
    token = response.cookies.get("ogk_session") or _cookie_value(response)
    body = response.json()
    return Session(uuid.UUID(body["user_id"]), token, body["csrf_token"])


def _cookie_value(response: Any) -> str:
    header = response.headers.get("set-cookie", "")
    name, _, rest = header.partition("=")
    assert name.strip() == "ogk_session", header
    return rest.partition(";")[0]


def provision_parent(
    client: TestClient, admin: Session, email: str, display_name: str = "Parent"
) -> tuple[uuid.UUID, str]:
    response = client.post(
        f"{API}/admin/parents",
        json={"email": email, "display_name": display_name},
        headers=admin.headers(),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return uuid.UUID(body["id"]), body["temporary_password"]


def change_password(client: TestClient, session: Session, current: str, new: str) -> Any:
    return client.post(
        f"{API}/auth/password",
        json={"current_password": current, "new_password": new},
        headers=session.headers(),
    )


def active_parent(
    app: FastAPI, client: TestClient, admin: Session, email: str, display_name: str = "Parent"
) -> Account:
    """Provision a parent and replace the temporary password, as a parent would."""
    _, temporary = provision_parent(client, admin, email, display_name)
    first = sign_in(app, email, temporary)
    assert change_password(client, first, temporary, PASSWORD).status_code == 204
    return Account(first.user_id, email, PASSWORD)


def create_child(
    client: TestClient,
    session: Session,
    *,
    display_name: str = "Kid",
    age_band: str = "AGE_6_11",
    time_zone: str = "Europe/Berlin",
    key: str | None = None,
) -> Any:
    headers = session.headers()
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(
        f"{API}/children",
        json={"display_name": display_name, "age_band": age_band, "time_zone": time_zone},
        headers=headers,
    )
