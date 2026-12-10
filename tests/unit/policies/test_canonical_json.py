"""Canonical JSON for policy documents (tasks T101; FR-040, R-17).

Policy documents are signed over these bytes, so they must be identical every time: keys sorted
by code point, no insignificant whitespace, UTF-8, NFC strings, integers only (floats refused).
The policies domain uses the one shared serializer, the same rules as the Contract Pack
reference serializer (scripts/contract_pack/make_vectors.py).
"""

from __future__ import annotations

import json
import unicodedata
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from scripts.contract_pack import make_vectors

from ogk.modules.policies.domain.canonical import CanonicalJsonError, canonical_json

pytestmark = [pytest.mark.unit, pytest.mark.req("FR-040")]

# NFC can map a BMP character outside the BMP (U+FA6C becomes U+242EE), so the filter comes
# after normalizing.
BMP_NFC_TEXT = (
    st.text(alphabet=st.characters(max_codepoint=0xFFFF, exclude_categories=("Cs",)), max_size=20)
    .map(lambda s: unicodedata.normalize("NFC", s))
    .filter(lambda s: all(ord(c) <= 0xFFFF for c in s))
)
SAFE_INT = st.integers(min_value=-(2**53 - 1), max_value=2**53 - 1)
SCALARS = st.none() | st.booleans() | SAFE_INT | BMP_NFC_TEXT
VALUES = st.recursive(
    SCALARS,
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(BMP_NFC_TEXT, inner, max_size=4),
    max_leaves=20,
)


@settings(max_examples=200)
@given(VALUES)
def test_output_is_deterministic_and_round_trips(value: Any) -> None:
    first = canonical_json(value)
    assert canonical_json(value) == first
    assert canonical_json(json.loads(first.decode("utf-8"))) == first
    assert json.loads(first.decode("utf-8")) == value


@settings(max_examples=200)
@given(st.dictionaries(BMP_NFC_TEXT, SAFE_INT, max_size=8))
def test_keys_are_sorted_whatever_the_insertion_order(value: dict[str, int]) -> None:
    reversed_order = dict(reversed(list(value.items())))
    encoded = canonical_json(reversed_order)
    assert encoded == canonical_json(value)
    assert list(json.loads(encoded.decode("utf-8"))) == sorted(value)


@settings(max_examples=200)
@given(VALUES)
def test_there_is_no_insignificant_whitespace(value: Any) -> None:
    compact = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert canonical_json(value) == compact.encode("utf-8")


@settings(max_examples=200)
@given(BMP_NFC_TEXT)
def test_strings_are_nfc_utf8_and_not_escaped(text: str) -> None:
    encoded = canonical_json({"reason": text}).decode("utf-8")
    assert unicodedata.is_normalized("NFC", encoded)
    for char in text:
        if ord(char) >= 0x80:  # raw UTF-8, never a \u escape
            assert char in encoded


def test_a_string_that_is_not_nfc_is_refused() -> None:
    decomposed = unicodedata.normalize("NFD", "Không")
    assert decomposed != "Không"
    with pytest.raises(CanonicalJsonError, match="NFC"):
        canonical_json({"reason": decomposed})


@settings(max_examples=100)
@given(st.floats(allow_nan=False))
def test_floats_are_refused(number: float) -> None:
    with pytest.raises(CanonicalJsonError, match="float"):
        canonical_json({"weekday_quota_min": number})


@pytest.mark.parametrize("value", [2**53, -(2**53), "\U0001f600", "\U000242ee"])
def test_values_outside_the_subset_are_refused(value: Any) -> None:
    with pytest.raises(CanonicalJsonError):
        canonical_json([value])


@settings(max_examples=200)
@given(VALUES)
def test_the_backend_and_the_reference_serializer_agree(value: Any) -> None:
    assert canonical_json(value) == make_vectors.canonical_json(value)
