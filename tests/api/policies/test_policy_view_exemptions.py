"""Exemptions and reasons in the policy views (task T342; US4.17; FR-031, FR-037, FR-110;
research R-54).

- Every parent policy view (the child policy, its versions page, one version, the device view,
  a publish result) and ``GET /child-view/policy`` carry ``exemptions[]`` with ``id``, ``kind``,
  ``value``, ``include_subdomains``, ``purpose`` and ``label``, sorted by ``(kind, value)``,
  read from ``exempted_resources``; the child's list equals the parent's.
- The child view shows each rule's reason and each category's action as the parent's view does
  (the contract has no separate category reason: a blocked category is named by its code).
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support.accounts import API
from tests.api.devices.conftest import Household
from tests.api.policies.conftest import (
    child_policy,
    child_view_headers,
    content,
    device_policy,
    enrolled,
    publish,
    version,
    versions,
)

pytestmark = [pytest.mark.api, pytest.mark.req("FR-110", "FR-031", "FR-037")]

KEYS = ("id", "kind", "value", "include_subdomains", "purpose", "label")


def stored(db: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT id, kind, value, include_subdomains, purpose, label FROM exempted_resources"
        " ORDER BY kind, value"
    ).fetchall()
    return [
        dict(zip(KEYS, (str(r[0]), r[1], r[2], bool(r[3]), r[4], r[5]), strict=True)) for r in rows
    ]


RULES = content(
    categories={**content()["categories"], "GAMING": "BLOCK"},
    applications=[
        {
            "action": "BLOCK",
            "match_type": "EXE_NAME",
            "value": "game.exe",
            "reason": "Homework first",
        }
    ],
    domains=[
        {
            "action": "BLOCK",
            "domain": "videos.example",
            "include_subdomains": True,
            "reason": "Too late",
        }
    ],
)


def test_every_parent_view_lists_the_exemptions(
    bclient: TestClient, contract: Any, home: Household, db: sqlite3.Connection
) -> None:
    expected = stored(db)
    assert len(expected) >= 4
    published = publish(bclient, home, 1, RULES)
    assert published.status_code == 201, published.text
    device = enrolled(bclient, home)
    views = [
        contract.assert_matches(child_policy(bclient, home), "PolicyView", 200),
        contract.assert_matches(version(bclient, home, 2), "PolicyView", 200),
        published.json()["policy"],
        *versions(bclient, home).json()["items"],
        device_policy(bclient, home, device.device_id).json()["source"],
    ]
    for view in views:
        assert view["exemptions"] == expected


def test_the_child_view_shows_the_parents_exemptions_and_reasons(
    bclient: TestClient, contract: Any, home: Household
) -> None:
    assert publish(bclient, home, 1, RULES).status_code == 201
    device = enrolled(bclient, home)
    parent = child_policy(bclient, home).json()
    child = contract.assert_matches(
        bclient.get(f"{API}/child-view/policy", headers=child_view_headers(bclient, device)),
        "PolicyView",
        200,
    )
    assert child["exemptions"] == parent["exemptions"] != []
    assert [r["reason"] for r in child["content"]["applications"]] == ["Homework first"]
    assert [r["reason"] for r in child["content"]["domains"]] == ["Too late"]
    assert child["content"]["categories"]["GAMING"] == "BLOCK"
    assert child["content"] == parent["content"]
