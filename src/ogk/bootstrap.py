"""Composition root: builds adapters and wires use cases (research R-05, R-33).

This is the only place that knows concrete implementations. Ports declared in a module's
``application/ports.py`` are bound here exactly once in ``PORT_BINDINGS``; the bootstrap wiring
test enforces that.
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine

from ogk.modules.audit.public import AuditRecorder
from ogk.platform.clock import Clock, SystemClock
from ogk.platform.config import Settings
from ogk.platform.db.engine import create_db_engine
from ogk.platform.db.uow import UnitOfWorkFactory
from ogk.platform.ids import IdGenerator, Uuid4Generator
from ogk.platform.jobs import JobRunner
from ogk.platform.security.cipher import FieldCipher
from ogk.platform.security.hmac_index import BlindIndexer
from ogk.platform.security.passwords import PasswordHasher
from ogk.platform.security.signing import PolicySigner
from ogk.platform.security.tokens import TokenGenerator
from ogk.platform.web.auth_guards import PrincipalResolvers
from ogk.platform.web.pagination import CursorCodec

# Port Protocol -> bound implementation. Filled in as modules gain ports (R-33).
PORT_BINDINGS: dict[type[Any], object] = {}


@dataclass
class Container:
    settings: Settings
    engine: Engine
    uow: UnitOfWorkFactory
    clock: Clock
    ids: IdGenerator
    cipher: FieldCipher
    indexer: BlindIndexer
    tokens: TokenGenerator
    signer: PolicySigner
    hasher: PasswordHasher
    cursors: CursorCodec
    audit: AuditRecorder
    jobs: JobRunner
    principal_resolvers: PrincipalResolvers = field(default_factory=PrincipalResolvers)


def build_container(
    settings: Settings,
    *,
    clock: Clock | None = None,
    ids: IdGenerator | None = None,
    hasher: PasswordHasher | None = None,
) -> Container:
    clock = clock or SystemClock()
    ids = ids or Uuid4Generator()
    engine = create_db_engine(settings.database_file)
    uow = UnitOfWorkFactory(engine)
    cipher = FieldCipher(settings.data_key_bytes(), settings.active_data_key_id)
    index_key = settings.index_key_bytes()
    container = Container(
        settings=settings,
        engine=engine,
        uow=uow,
        clock=clock,
        ids=ids,
        cipher=cipher,
        indexer=BlindIndexer(index_key),
        tokens=TokenGenerator(),
        signer=PolicySigner(
            settings.policy_signing_key.get_secret_value(), settings.policy_signing_key_id
        ),
        hasher=hasher or PasswordHasher(),
        cursors=CursorCodec(BlindIndexer(index_key).index("ogk.pagination.cursor")),
        audit=AuditRecorder(cipher, clock, ids),
        jobs=JobRunner(uow, clock, owner=f"{socket.gethostname()}:{os.getpid()}"),
    )
    _register_jobs(container)
    return container


def _register_jobs(container: Container) -> None:
    """Background jobs are registered here as modules provide them (research R-07)."""
    del container
