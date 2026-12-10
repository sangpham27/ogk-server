"""0006 seed classification: the classification dataset v1 and its propagation (T135).

- Loads the v1 entries into ``domain_classifications`` (``updated_by_user_id`` NULL, a release
  load) and sets the ``classification`` system revision from 0 to the dataset version, 1. No
  schema change.
- In the same transaction (R-51), every ACTIVE device with a ``device_policy_state`` row is raised
  by exactly one in one statement: ``effective_revision + 1``, the new dataset revision recorded,
  the cached document cleared. A device without a row has never held a document; REVOKED and
  REMOVED devices are left as they are.
- One ``DATASET_CHANGED`` record per affected child policy (the child-scope policy of each child
  with a raised device): actor ``SYSTEM``, no address, origin
  ``migration:0006_seed_classification`` and ``origin_run_at`` = the start of this upgrade, no
  device and no policy version, ``new_value`` the change summary with only that child's devices,
  chained per household with a frozen copy of the R-40 hash formula (version 1).
- Idempotent: guarded by the revision. When it is already at least the dataset version nothing
  changes; inserts are ``INSERT ... WHERE NOT EXISTS``.

The entries are a frozen copy of ``data/classification/v1/domains.json`` (dataset v1, reviewed
2026-12-10, CC0-1.0); a test pins it to the file, the hash formula to the audit module's, and
checks that nothing is imported from ``ogk``. Migrations never import application code.

The downgrade (local throwaway databases only; the VPS rolls back by restoring the backup)
deletes the v1 rows and resets the counter to 0. Device revisions only rise and audit records
are append-only, so both stay; upgrading again is a new dataset event.

Raw SQL justification (Constitution V): a data migration with a revision guard, one set-based
UPDATE and chained inserts whose hashes depend on the previous row.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-10 12:00:00.000000
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORIGIN = "migration:0006_seed_classification"
DATASET_VERSION = 1
ISO_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"  # ogk.platform.db.types.UtcDateTime
POLICY_HASH_V1 = 1
GENESIS_HASH = bytes(32)

# Frozen copy of data/classification/v1/domains.json: (domain, category), sorted by domain.
ENTRIES: tuple[tuple[str, str], ...] = (
    ("12bet.com", "AGE_INAPPROPRIATE"),
    ("188bet.com", "AGE_INAPPROPRIATE"),
    ("1xbet.com", "AGE_INAPPROPRIATE"),
    ("2sao.vn", "ENTERTAINMENT"),
    ("888casino.com", "AGE_INAPPROPRIATE"),
    ("9gag.com", "ENTERTAINMENT"),
    ("abcya.com", "EDUCATION"),
    ("adultfriendfinder.com", "AGE_INAPPROPRIATE"),
    ("ashleymadison.com", "AGE_INAPPROPRIATE"),
    ("ask.fm", "SOCIAL_NETWORKING"),
    ("babbel.com", "EDUCATION"),
    ("badoo.com", "AGE_INAPPROPRIATE"),
    ("battle.net", "GAMING"),
    ("bet365.com", "AGE_INAPPROPRIATE"),
    ("betway.com", "AGE_INAPPROPRIATE"),
    ("bilibili.tv", "ENTERTAINMENT"),
    ("blizzard.com", "GAMING"),
    ("bongacams.com", "AGE_INAPPROPRIATE"),
    ("brazzers.com", "AGE_INAPPROPRIATE"),
    ("brilliant.org", "EDUCATION"),
    ("britannica.com", "EDUCATION"),
    ("bsky.app", "SOCIAL_NETWORKING"),
    ("busuu.com", "EDUCATION"),
    ("cambridge.org", "EDUCATION"),
    ("chatroulette.com", "AGE_INAPPROPRIATE"),
    ("chaturbate.com", "AGE_INAPPROPRIATE"),
    ("chess.com", "GAMING"),
    ("ck12.org", "EDUCATION"),
    ("clashofclans.com", "GAMING"),
    ("clubhouse.com", "SOCIAL_NETWORKING"),
    ("code.org", "EDUCATION"),
    ("codecademy.com", "EDUCATION"),
    ("coursera.org", "EDUCATION"),
    ("crazygames.com", "GAMING"),
    ("crunchyroll.com", "ENTERTAINMENT"),
    ("dafabet.com", "AGE_INAPPROPRIATE"),
    ("dailymotion.com", "ENTERTAINMENT"),
    ("deezer.com", "ENTERTAINMENT"),
    ("desmos.com", "EDUCATION"),
    ("discord.com", "SOCIAL_NETWORKING"),
    ("disneyplus.com", "ENTERTAINMENT"),
    ("duolingo.com", "EDUCATION"),
    ("ea.com", "GAMING"),
    ("edx.org", "EDUCATION"),
    ("elsaspeak.com", "EDUCATION"),
    ("epicgames.com", "GAMING"),
    ("eporner.com", "AGE_INAPPROPRIATE"),
    ("facebook.com", "SOCIAL_NETWORKING"),
    ("fortnite.com", "GAMING"),
    ("fptplay.vn", "ENTERTAINMENT"),
    ("friv.com", "GAMING"),
    ("fun88.com", "AGE_INAPPROPRIATE"),
    ("funtap.vn", "GAMING"),
    ("galaxyplay.vn", "ENTERTAINMENT"),
    ("game24h.vn", "GAMING"),
    ("gamek.vn", "GAMING"),
    ("gamevui.vn", "GAMING"),
    ("gapo.vn", "SOCIAL_NETWORKING"),
    ("garena.com", "GAMING"),
    ("garena.vn", "GAMING"),
    ("geogebra.org", "EDUCATION"),
    ("gog.com", "GAMING"),
    ("gosu.vn", "GAMING"),
    ("hoc247.net", "EDUCATION"),
    ("hoclieu.vn", "EDUCATION"),
    ("hocmai.vn", "EDUCATION"),
    ("hoyolab.com", "GAMING"),
    ("hoyoverse.com", "GAMING"),
    ("hulu.com", "ENTERTAINMENT"),
    ("imdb.com", "ENTERTAINMENT"),
    ("instagram.com", "SOCIAL_NETWORKING"),
    ("iqiyi.com", "ENTERTAINMENT"),
    ("itch.io", "GAMING"),
    ("ixl.com", "EDUCATION"),
    ("kakao.com", "SOCIAL_NETWORKING"),
    ("keeng.vn", "ENTERTAINMENT"),
    ("kenh14.vn", "ENTERTAINMENT"),
    ("khanacademy.org", "EDUCATION"),
    ("kik.com", "SOCIAL_NETWORKING"),
    ("kongregate.com", "GAMING"),
    ("kplus.vn", "ENTERTAINMENT"),
    ("leagueoflegends.com", "GAMING"),
    ("line.me", "SOCIAL_NETWORKING"),
    ("linkedin.com", "SOCIAL_NETWORKING"),
    ("livejasmin.com", "AGE_INAPPROPRIATE"),
    ("loigiaihay.com", "EDUCATION"),
    ("lotus.vn", "SOCIAL_NETWORKING"),
    ("m88.com", "AGE_INAPPROPRIATE"),
    ("mangadex.org", "ENTERTAINMENT"),
    ("mastodon.social", "SOCIAL_NETWORKING"),
    ("mathway.com", "EDUCATION"),
    ("max.com", "ENTERTAINMENT"),
    ("memrise.com", "EDUCATION"),
    ("merriam-webster.com", "EDUCATION"),
    ("messenger.com", "SOCIAL_NETWORKING"),
    ("mihoyo.com", "GAMING"),
    ("minecraft.net", "GAMING"),
    ("miniclip.com", "GAMING"),
    ("mobilelegends.com", "GAMING"),
    ("moet.gov.vn", "EDUCATION"),
    ("monkey.edu.vn", "EDUCATION"),
    ("myclip.vn", "ENTERTAINMENT"),
    ("netflix.com", "ENTERTAINMENT"),
    ("nexon.com", "GAMING"),
    ("nhaccuatui.com", "ENTERTAINMENT"),
    ("nhentai.net", "AGE_INAPPROPRIATE"),
    ("nintendo.com", "GAMING"),
    ("olm.vn", "EDUCATION"),
    ("omegle.com", "AGE_INAPPROPRIATE"),
    ("onluyen.vn", "EDUCATION"),
    ("onlyfans.com", "AGE_INAPPROPRIATE"),
    ("oxfordlearnersdictionaries.com", "EDUCATION"),
    ("pandora.com", "ENTERTAINMENT"),
    ("paramountplus.com", "ENTERTAINMENT"),
    ("pbskids.org", "EDUCATION"),
    ("peacocktv.com", "ENTERTAINMENT"),
    ("pinterest.com", "SOCIAL_NETWORKING"),
    ("playstation.com", "GAMING"),
    ("playvalorant.com", "GAMING"),
    ("pokerstars.com", "AGE_INAPPROPRIATE"),
    ("poki.com", "GAMING"),
    ("pops.vn", "ENTERTAINMENT"),
    ("porn.com", "AGE_INAPPROPRIATE"),
    ("pornhub.com", "AGE_INAPPROPRIATE"),
    ("primevideo.com", "ENTERTAINMENT"),
    ("prodigygame.com", "EDUCATION"),
    ("pubg.com", "GAMING"),
    ("quizlet.com", "EDUCATION"),
    ("quora.com", "SOCIAL_NETWORKING"),
    ("readtheory.org", "EDUCATION"),
    ("reddit.com", "SOCIAL_NETWORKING"),
    ("redtube.com", "AGE_INAPPROPRIATE"),
    ("riotgames.com", "GAMING"),
    ("roblox.com", "GAMING"),
    ("sex.com", "AGE_INAPPROPRIATE"),
    ("signal.org", "SOCIAL_NETWORKING"),
    ("skype.com", "SOCIAL_NETWORKING"),
    ("snapchat.com", "SOCIAL_NETWORKING"),
    ("soundcloud.com", "ENTERTAINMENT"),
    ("spankbang.com", "AGE_INAPPROPRIATE"),
    ("splashlearn.com", "EDUCATION"),
    ("spotify.com", "ENTERTAINMENT"),
    ("stake.com", "AGE_INAPPROPRIATE"),
    ("starfall.com", "EDUCATION"),
    ("steamcommunity.com", "GAMING"),
    ("steampowered.com", "GAMING"),
    ("stripchat.com", "AGE_INAPPROPRIATE"),
    ("studocu.com", "EDUCATION"),
    ("supercell.com", "GAMING"),
    ("ted.com", "EDUCATION"),
    ("telegram.org", "SOCIAL_NETWORKING"),
    ("tellonym.me", "SOCIAL_NETWORKING"),
    ("threads.net", "SOCIAL_NETWORKING"),
    ("thuvienhoclieu.com", "EDUCATION"),
    ("tidal.com", "ENTERTAINMENT"),
    ("tienganh123.com", "EDUCATION"),
    ("tiktok.com", "SOCIAL_NETWORKING"),
    ("tinder.com", "AGE_INAPPROPRIATE"),
    ("tinhte.vn", "SOCIAL_NETWORKING"),
    ("tinkercad.com", "EDUCATION"),
    ("tube8.com", "AGE_INAPPROPRIATE"),
    ("tumblr.com", "SOCIAL_NETWORKING"),
    ("tuyensinh247.com", "EDUCATION"),
    ("tv360.vn", "ENTERTAINMENT"),
    ("twitch.tv", "ENTERTAINMENT"),
    ("twitter.com", "SOCIAL_NETWORKING"),
    ("typing.com", "EDUCATION"),
    ("ubisoft.com", "GAMING"),
    ("unibet.com", "AGE_INAPPROPRIATE"),
    ("valvesoftware.com", "GAMING"),
    ("viber.com", "SOCIAL_NETWORKING"),
    ("vieon.vn", "ENTERTAINMENT"),
    ("vietjack.com", "EDUCATION"),
    ("vimeo.com", "ENTERTAINMENT"),
    ("violet.vn", "EDUCATION"),
    ("viu.com", "ENTERTAINMENT"),
    ("vk.com", "SOCIAL_NETWORKING"),
    ("vndoc.com", "EDUCATION"),
    ("vnggames.com", "GAMING"),
    ("voz.vn", "SOCIAL_NETWORKING"),
    ("vtcgame.vn", "GAMING"),
    ("vtv.vn", "ENTERTAINMENT"),
    ("vtvgo.vn", "ENTERTAINMENT"),
    ("vuihoc.vn", "EDUCATION"),
    ("vungoi.vn", "EDUCATION"),
    ("w88.com", "AGE_INAPPROPRIATE"),
    ("wattpad.com", "ENTERTAINMENT"),
    ("webtoons.com", "ENTERTAINMENT"),
    ("webtretho.com", "SOCIAL_NETWORKING"),
    ("wechat.com", "SOCIAL_NETWORKING"),
    ("weibo.com", "SOCIAL_NETWORKING"),
    ("wetv.vn", "ENTERTAINMENT"),
    ("whatsapp.com", "SOCIAL_NETWORKING"),
    ("wikihow.com", "EDUCATION"),
    ("wikipedia.org", "EDUCATION"),
    ("williamhill.com", "AGE_INAPPROPRIATE"),
    ("wolframalpha.com", "EDUCATION"),
    ("x.com", "SOCIAL_NETWORKING"),
    ("xbox.com", "GAMING"),
    ("xhamster.com", "AGE_INAPPROPRIATE"),
    ("xnxx.com", "AGE_INAPPROPRIATE"),
    ("xvideos.com", "AGE_INAPPROPRIATE"),
    ("y8.com", "GAMING"),
    ("yan.vn", "ENTERTAINMENT"),
    ("youporn.com", "AGE_INAPPROPRIATE"),
    ("youtube.com", "ENTERTAINMENT"),
    ("yubo.live", "SOCIAL_NETWORKING"),
    ("zalo.me", "SOCIAL_NETWORKING"),
    ("zingmp3.vn", "ENTERTAINMENT"),
    ("zingplay.com", "GAMING"),
)


# ----------------------------------------------------------------------------- frozen formula
def _canonical(value: Any) -> bytes:
    """A frozen copy of canonical JSON (R-17) for the values written here: keys sorted, no
    whitespace, UTF-8."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _policy_record_hash(prev_hash: bytes, fields: dict[str, Any]) -> bytes:
    """A frozen copy of the R-40 policy chain formula, hash version 1:
    SHA-256(prev_hash || canonical_json(every column but the hashes))."""
    return hashlib.sha256(prev_hash + _canonical(fields)).digest()


# ----------------------------------------------------------------------------- the release
def _revision(bind: sa.Connection) -> int:
    row = bind.exec_driver_sql(
        "SELECT revision FROM system_revisions WHERE name = 'classification'"
    ).first()
    if row is None:  # pragma: no cover - seeded by 0005
        raise RuntimeError("0006: the classification system revision is missing")
    return int(row[0])


def _record(
    bind: sa.Connection,
    *,
    parent_id: str,
    child_id: str,
    policy_id: str,
    new_value: str,
    at: str,
) -> None:
    last = bind.exec_driver_sql(
        "SELECT seq, record_hash FROM policy_audit_records WHERE parent_id = ?"
        " ORDER BY seq DESC LIMIT 1",
        (parent_id,),
    ).first()
    seq, prev_hash = (1, GENESIS_HASH) if last is None else (last[0] + 1, bytes(last[1]))
    record_id = str(uuid.uuid4())
    fields: dict[str, Any] = {
        "id": record_id,
        "parent_id": parent_id,
        "seq": seq,
        "child_id": child_id,
        "policy_id": policy_id,
        "device_id": None,
        "action": "DATASET_CHANGED",
        "policy_version": None,
        "actor_user_id": None,
        "actor_role": "SYSTEM",
        "occurred_at": at,
        "source_ip": None,
        "previous_value": None,
        "new_value": new_value,
        "origin": ORIGIN,
        "origin_run_at": at,
        "hash_version": POLICY_HASH_V1,
        "created_at": at,
    }
    bind.exec_driver_sql(
        "INSERT INTO policy_audit_records (id, parent_id, seq, child_id, policy_id, device_id,"
        " action, policy_version, actor_user_id, actor_role, occurred_at, source_ip_enc, origin,"
        " origin_run_at, previous_value, new_value, prev_hash, record_hash, hash_version,"
        " created_at) VALUES (?, ?, ?, ?, ?, NULL, 'DATASET_CHANGED', NULL, NULL, 'SYSTEM', ?,"
        " NULL, ?, ?, NULL, ?, ?, ?, ?, ?)",
        (
            record_id,
            parent_id,
            seq,
            child_id,
            policy_id,
            at,
            ORIGIN,
            at,
            new_value,
            prev_hash,
            _policy_record_hash(prev_hash, fields),
            POLICY_HASH_V1,
            at,
        ),
    )


def seed_classification(bind: sa.Connection, run_at: dt.datetime) -> int:
    """Load dataset v1 and propagate it; returns the number of records written. A second run
    changes nothing (the revision guard)."""
    from_version = _revision(bind)
    if from_version >= DATASET_VERSION:
        return 0
    at = run_at.astimezone(dt.UTC).strftime(ISO_FORMAT)
    added = 0
    for domain, category in ENTRIES:
        added += bind.exec_driver_sql(
            "INSERT INTO domain_classifications (domain, category_code, updated_by_user_id,"
            " updated_at) SELECT ?, ?, NULL, ? WHERE NOT EXISTS"
            " (SELECT 1 FROM domain_classifications WHERE domain = ?)",
            (domain, category, at, domain),
        ).rowcount
    bind.exec_driver_sql(
        "UPDATE system_revisions SET revision = ? WHERE name = 'classification'",
        (DATASET_VERSION,),
    )
    bind.exec_driver_sql(
        "UPDATE device_policy_state SET effective_revision = effective_revision + 1,"
        " classification_revision = ?, compiled_revision = NULL, compiled_document = NULL,"
        " signature = NULL, signing_key_id = NULL, updated_at = ?"
        " WHERE device_id IN (SELECT id FROM devices WHERE status = 'ACTIVE')",
        (DATASET_VERSION, at),
    )
    raised = bind.exec_driver_sql(
        "SELECT d.parent_id, d.child_id, p.id, s.device_id, s.effective_revision"
        " FROM device_policy_state s JOIN devices d ON d.id = s.device_id"
        " JOIN policies p ON p.child_id = d.child_id AND p.scope = 'CHILD'"
        " AND p.retired_at IS NULL"
        " WHERE d.status = 'ACTIVE' ORDER BY d.parent_id, d.child_id, s.device_id"
    ).fetchall()
    by_child: dict[tuple[str, str, str], dict[str, int]] = {}
    for parent_id, child_id, policy_id, device_id, effective in raised:
        key = (str(parent_id), str(child_id), str(policy_id))
        by_child.setdefault(key, {})[str(device_id)] = int(effective)
    for (parent_id, child_id, policy_id), revisions in by_child.items():
        summary = {
            "dataset": "classification",
            "from_version": from_version,
            "to_version": DATASET_VERSION,
            "added": added,
            "removed": 0,
            "changed": 0,
            "revisions": revisions,
        }
        _record(
            bind,
            parent_id=parent_id,
            child_id=child_id,
            policy_id=policy_id,
            new_value=_canonical(summary).decode(),
            at=at,
        )
    return len(by_child)


# ----------------------------------------------------------------------------- revision
def upgrade() -> None:
    seed_classification(op.get_bind(), dt.datetime.now(dt.UTC))


def downgrade() -> None:
    """Local throwaway databases only. Device revisions and audit records stay."""
    bind = op.get_bind()
    for domain, _category in ENTRIES:
        bind.exec_driver_sql(
            "DELETE FROM domain_classifications WHERE domain = ? AND updated_by_user_id IS NULL",
            (domain,),
        )
    bind.exec_driver_sql("UPDATE system_revisions SET revision = 0 WHERE name = 'classification'")
