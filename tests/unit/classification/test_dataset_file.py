"""The shipped classification dataset file (task T133; US4.10, US4.11; FR-035, FR-103, FR-104,
SC-020; research R-49).

Build-time gate on ``data/classification/v1/domains.json`` and its ``PROVENANCE.md``. Tests never
depend on a particular real domain: only the file's invariants are checked. The suffix list is
tldextract's bundled snapshot; nothing is fetched from the network.
"""

from __future__ import annotations

import json
from collections import Counter
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import tldextract

from ogk.modules.policies.domain.content import hostname_issue

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-035", "FR-103", "FR-104", "SC-020")]

ROOT = Path(__file__).resolve().parents[3]
DATASET_DIR = ROOT / "data" / "classification" / "v1"
DATASET = DATASET_DIR / "domains.json"
PROVENANCE = DATASET_DIR / "PROVENANCE.md"
BASELINE = ROOT / "docs" / "contract-pack" / "v1" / "exemption-baseline.json"
CLASSIFIED = ("EDUCATION", "ENTERTAINMENT", "SOCIAL_NETWORKING", "GAMING", "AGE_INAPPROPRIATE")
MIN_TOTAL, MIN_PER_CATEGORY = 200, 20


@cache
def dataset() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(DATASET.read_text(encoding="utf-8"))
    return loaded


def entries() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = dataset()["entries"]
    return found


def domains() -> list[str]:
    return [e["domain"] for e in entries()]


@cache
def suffixes() -> tldextract.TLDExtract:
    """tldextract with its bundled public suffix snapshot only: no network, no cache dir."""
    return tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


def test_the_file_has_the_r49_shape_and_its_version_matches_the_directory() -> None:
    assert set(dataset()) == {"version", "entries"}
    assert dataset()["version"] == 1 == int(DATASET_DIR.name.removeprefix("v"))
    assert all(set(e) == {"domain", "category"} for e in entries())  # no comments, no extras


def test_entries_are_sorted_by_domain_with_no_duplicate() -> None:
    assert domains() == sorted(domains())
    assert [d for d, n in Counter(domains()).items() if n > 1] == []


def test_every_domain_passes_the_policy_hostname_check_unchanged() -> None:
    """Values are validated, never rewritten: lower case, punycode, no trailing dot (FR-102)."""
    assert [d for d in domains() if hostname_issue(d) is not None] == []


def test_every_domain_is_a_registrable_domain() -> None:
    """eTLD+1 by the public suffix list (data-model §3.5): no subdomain, no bare suffix."""
    extract = suffixes()
    wrong = [d for d in domains() if extract(d).top_domain_under_public_suffix != d]
    assert wrong == []


def test_categories_are_the_five_classified_codes_and_never_unclassified() -> None:
    assert {e["category"] for e in entries()} == set(CLASSIFIED)


def test_at_least_200_domains_and_20_in_each_classified_category() -> None:
    counts = Counter(e["category"] for e in entries())
    assert len(entries()) >= MIN_TOTAL
    assert {c: counts[c] for c in CLASSIFIED if counts[c] < MIN_PER_CATEGORY} == {}


@pytest.mark.req("FR-038")
def test_no_entry_is_an_exempted_resource_or_a_parent_domain_of_one() -> None:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))["resources"]
    exempted = [r["value"] for r in baseline if r["kind"] == "DOMAIN"]
    clashes = [(d, e) for d in domains() for e in exempted if e == d or e.endswith("." + d)]
    assert clashes == []


def test_provenance_names_its_sources_curator_date_and_licence() -> None:
    text = PROVENANCE.read_text(encoding="utf-8").lower()
    for heading in ("source", "curator", "date", "licence"):
        assert heading in text, heading
