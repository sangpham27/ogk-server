# Classification dataset v1: provenance

`domains.json` in this directory is the classification dataset shipped with the User Story 4
release (spec FR-035, FR-103, FR-104; research R-49). It is loaded by migration
`0006_seed_classification`, which embeds a frozen copy of it. This directory is never edited
after release; a new dataset is `v2/` with a new migration.

## Content

- 210 registrable domains (eTLD+1), each in exactly one of the five classified categories:
  `EDUCATION` 50, `ENTERTAINMENT` 41, `SOCIAL_NETWORKING` 37, `GAMING` 44,
  `AGE_INAPPROPRIATE` 38. `UNCLASSIFIED` holds no entry: absence means unclassified.
- Domain names and categories only. A domain covers its subdomains when compiled (R-52).
- Every category includes sites popular in Vietnam where they exist (Vietnamese education
  portals, music and video services, social networks and forums, game publishers, and betting
  brands advertised to Vietnamese users), next to widely used international sites.

## Sources

- **Curator's selection from general knowledge** of widely used websites, international and
  Vietnamese, grouped by what each site is mainly used for. Nothing is copied from a third-party
  blocklist or ranking file, so no third-party licence applies to the list.
- **Public rankings consulted for the choice of sites, not copied**: the kind of top-site
  rankings published for Vietnam and worldwide (for example Similarweb's and Semrush's public top
  website lists and the Tranco research list). They guided which sites are popular; the entries
  were written by hand.
- **Checks**: every entry passes the policy hostname check and is a registrable domain by the
  public suffix list bundled with `tldextract` (no network), and none equals or covers an
  exempted resource (tests/unit/classification/test_dataset_file.py).

## Curator and date

- Curator: the OpenGuard Kids project. The draft was prepared with an AI coding assistant on
  2026-12-10. Reviewed by the project team on 2026-12-10: the 38 `AGE_INAPPROPRIATE` entries
  one by one, the other categories skimmed; approved as is (recorded in tasks.md T334).
- Date: 2026-12-10 (dataset version 1).

## Licence

- The dataset (a list of domain names and their categories) is released under
  **CC0-1.0** (Creative Commons Zero v1.0 Universal, public domain dedication):
  https://creativecommons.org/publicdomain/zero/1.0/
- The rest of the repository is under the MIT licence (`LICENSE` at the repository root).

## Known limits

- Classification is by a site's main use; a site can host other content (for example video
  platforms). Parents adjust with allow and block rules, which take precedence over categories
  while use is permitted (FR-108).
- Some brands move to new domains often (betting and adult sites). The list holds their
  well-known main domains only; later versions may add others.
