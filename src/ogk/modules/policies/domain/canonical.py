"""Canonical JSON for policy documents (research R-17; FR-040).

The policies domain signs the bytes of the one shared serializer, which follows the Contract Pack
reference serializer byte for byte (keys sorted by code point, no insignificant whitespace,
UTF-8, NFC strings in the BMP, safe integers, no floats). Arrays keep the producer's order; the
compiler sorts them by an explicit key before serializing.
"""

from __future__ import annotations

from ogk.shared.domain.canonical_json import CanonicalJsonError, canonical_json

__all__ = ["CanonicalJsonError", "canonical_json"]
