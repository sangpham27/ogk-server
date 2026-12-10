"""The public suffix list: tldextract's bundled snapshot, network disabled (research R-49).

``suffix_list_urls=()`` stops any fetch and ``cache_dir=None`` any disk cache, so the answer
depends only on the installed tldextract version. Built once and shared.
"""

from __future__ import annotations

from functools import cache

import tldextract


@cache
def _extractor() -> tldextract.TLDExtract:
    return tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


class BundledSuffixList:
    def public_suffix(self, host: str) -> str:
        suffix: str = _extractor()(host).suffix
        return suffix

    def registrable_part(self, host: str) -> str:
        part: str = _extractor()(host).top_domain_under_public_suffix
        return part
