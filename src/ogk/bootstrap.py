"""Composition root: builds adapters and wires use cases (research R-05, R-33).

This is the only place that knows concrete implementations. Ports declared in a module's
``application/ports.py`` are bound here exactly once in ``PORT_BINDINGS``; the bootstrap wiring
test enforces that.

Only the composition root decides what the exposure profile composes (T257). Health-only cloud
staging gets the platform parts alone: no business or authentication service is constructed, and
no business route, login handler, or job is registered. Each story adds its registrations to the
``register_business_*`` functions and to ``build_business_services``, never elsewhere.
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass, field
from typing import Any, cast

from fastapi import APIRouter, FastAPI
from fastapi.routing import iter_route_contexts
from sqlalchemy import Engine

from ogk.modules.activity.application import retention as activity_retention
from ogk.modules.activity.application.context import ActivityContext
from ogk.modules.activity.application.services import ActivityServices
from ogk.modules.activity.domain.events import EventValidator
from ogk.modules.activity.infrastructure.name_rules import SubjectNameRules
from ogk.modules.activity.infrastructure.repositories import SqlEventStore
from ogk.modules.activity.presentation.routers import build_event_router
from ogk.modules.activity.public import (
    ActivityDeviceEraser,
    ActivityPrivacyEraser,
    ActivityReportReader,
)
from ogk.modules.audit.application import security_retention
from ogk.modules.audit.presentation.child_view import build_child_view_history_router
from ogk.modules.audit.presentation.policy_history import build_policy_history_router
from ogk.modules.audit.public import AuditRecorder, PolicyHistory, SecurityRetention
from ogk.modules.child_requests.application import expiry as request_expiry
from ogk.modules.child_requests.application.context import ChildRequestsContext
from ogk.modules.child_requests.application.services import ChildRequestsServices
from ogk.modules.child_requests.infrastructure.repository import SqlRequestRepository
from ogk.modules.child_requests.presentation.child_view import (
    build_child_view_requests_router,
)
from ogk.modules.child_requests.presentation.routers import build_child_requests_router
from ogk.modules.child_requests.public import (
    ChildRequestsPrivacyEraser,
    RequestReferences,
    RequestRetention,
)
from ogk.modules.classification.application.use_cases import (
    ClassificationContext,
    ClassificationServices,
)
from ogk.modules.classification.infrastructure.reader import SqlClassificationReader
from ogk.modules.classification.infrastructure.suffix_list import BundledSuffixList
from ogk.modules.classification.presentation.routers import build_classification_router
from ogk.modules.classification.public import (
    read_classification,
    read_system_revisions,
    registrable_domain,
)
from ogk.modules.commands.application import expiry as command_expiry
from ogk.modules.commands.application import retention as command_retention
from ogk.modules.commands.application.context import CommandsContext
from ogk.modules.commands.application.services import CommandsServices
from ogk.modules.commands.infrastructure.repositories import SqlCommandRepository
from ogk.modules.commands.presentation.routers import (
    build_command_router,
    build_device_command_router,
)
from ogk.modules.commands.public import (
    CloseOpenCommands,
    CommandGrantedTime,
    CommandNotifier,
    CommandsDeviceEraser,
    CommandsPrivacyEraser,
    OperationalRetentionStep,
    RequestGrantStatuses,
)
from ogk.modules.device_gateway.application.context import GatewayContext
from ogk.modules.device_gateway.application.services import GatewayServices
from ogk.modules.device_gateway.presentation.rest_fallback import build_rest_fallback_router
from ogk.modules.device_gateway.presentation.ws import build_device_ws_router
from ogk.modules.device_gateway.public import (
    CLOCK_SKEW,
    CommandPushNotifier,
    ConnectionRegistry,
    InstructionPushNotifier,
    PolicyPushNotifier,
    SocketTerminator,
)
from ogk.modules.devices.application import purge as device_purge
from ogk.modules.devices.application.context import DevicesContext
from ogk.modules.devices.application.ports import (
    DeactivationSteps,
    DeviceConnectionTerminator,
    DeviceDataEraser,
    DeviceDeactivationStep,
    DeviceLifecycleListener,
    DeviceReferenceChecker,
    GrantedTimeReader,
    NoLifecycleListener,
    UsageTombstones,
)
from ogk.modules.devices.application.services import DevicesServices
from ogk.modules.devices.domain.credentials import ACCESS_TTL
from ogk.modules.devices.infrastructure.policy_scope_adapter import DevicePolicyScopeAdapter
from ogk.modules.devices.infrastructure.repositories import (
    SqlCredentialRepository,
    SqlDeviceRepository,
    SqlEnrollmentCodeRepository,
)
from ogk.modules.devices.infrastructure.usage import SqlDeviceUsageRepository
from ogk.modules.devices.presentation.resolvers import (
    ChildViewBearerResolver,
    DeviceBearerResolver,
)
from ogk.modules.devices.presentation.routers import (
    build_device_router,
    build_enrollment_router,
)
from ogk.modules.devices.public import (
    SqlDeviceDirectory,
    allocate_command_seq,
    begin_child_deletion,
    child_devices,
    child_has_device,
    delete_child_usage,
)
from ogk.modules.households.application.context import HouseholdsContext
from ogk.modules.households.application.ports import (
    ChildPolicyInitializer,
    ChildTimeZoneChanged,
)
from ogk.modules.households.application.services import HouseholdsServices
from ogk.modules.households.infrastructure.repositories import SqlChildRepository
from ogk.modules.households.presentation.routers import build_children_router
from ogk.modules.households.public import SqlChildDirectory
from ogk.modules.identity.application import cleanup as identity_cleanup
from ogk.modules.identity.application.context import IdentityContext
from ogk.modules.identity.application.services import IdentityServices
from ogk.modules.identity.infrastructure.repositories import (
    SqlSessionRepository,
    SqlUserRepository,
)
from ogk.modules.identity.presentation.resolver import SessionCookieResolver
from ogk.modules.identity.presentation.routers import build_admin_router, build_auth_router
from ogk.modules.policies.application.context import PoliciesContext
from ogk.modules.policies.application.ports import (
    DeviceScopeReader,
    PolicyChangeNotifier,
)
from ogk.modules.policies.application.services import PoliciesServices
from ogk.modules.policies.infrastructure.child_policy_initializer import (
    DefaultPolicyInitializer,
)
from ogk.modules.policies.infrastructure.device_policy_state import (
    SqlDevicePolicyStateRepository,
)
from ogk.modules.policies.infrastructure.exemptions import SqlExemptionRepository
from ogk.modules.policies.infrastructure.membership import PolicyMembership
from ogk.modules.policies.infrastructure.repositories import SqlPolicyRepository
from ogk.modules.policies.infrastructure.time_zone_listener import PolicyTimeZoneListener
from ogk.modules.policies.presentation.child_view import build_child_view_policy_router
from ogk.modules.policies.presentation.device_policy import build_device_policy_router
from ogk.modules.policies.presentation.routers import build_policy_router
from ogk.modules.policies.public import delete_child_policies
from ogk.modules.privacy.application import child_purge, child_revocation
from ogk.modules.privacy.application import retention as privacy_retention
from ogk.modules.privacy.application import server_deletion as privacy_deletions
from ogk.modules.privacy.application.context import PrivacyContext
from ogk.modules.privacy.application.ports import (
    ActivityDataEraser,
    ChildRequestsEraser,
    CommandsEraser,
    DeletionJournalPort,
    DeletionKick,
    InstructionNotifier,
    NoKick,
)
from ogk.modules.privacy.application.services import PrivacyServices
from ogk.modules.privacy.infrastructure.journal import DeletionJournal
from ogk.modules.privacy.infrastructure.kick import JobKick
from ogk.modules.privacy.infrastructure.repositories import SqlDeletionRepository
from ogk.modules.privacy.presentation.device import build_device_privacy_router
from ogk.modules.privacy.presentation.parent import build_privacy_router
from ogk.modules.privacy.public import (
    CloseOpenInstructions,
    InstructionReferences,
    JournalCoverageRefused,
    MalformedJournal,
    TombstoneUsageFilter,
    deleted_ranges,
    replay_journal,
)
from ogk.modules.reporting.presentation.routers import (
    build_child_view_report_router,
    build_report_router,
)
from ogk.modules.reporting.public import ReportQueryService, build_report_query_service
from ogk.platform.clock import Clock, SystemClock
from ogk.platform.config import Settings
from ogk.platform.db.engine import checkpoint_wal, create_db_engine
from ogk.platform.db.uow import UnitOfWorkFactory
from ogk.platform.ids import IdGenerator, Uuid4Generator
from ogk.platform.instance import StartupRefused
from ogk.platform.jobs import CancelToken, JobRunner
from ogk.platform.security.cipher import FieldCipher
from ogk.platform.security.hmac_index import BlindIndexer
from ogk.platform.security.passwords import PasswordHasher
from ogk.platform.security.signing import PolicySigner
from ogk.platform.security.tokens import TokenGenerator
from ogk.platform.transport import STAGING_DOCS_PATHS, STAGING_HEALTH_PATHS
from ogk.platform.web.auth_guards import PrincipalResolvers
from ogk.platform.web.pagination import CursorCodec
from ogk.shared.domain.value_objects import ParentScope

# Port Protocol -> bound implementation. Filled in as modules gain ports (R-33).
PORT_BINDINGS: dict[type[Any], object] = {
    # The device gateway closes the socket with 4403 (T122). A class: it needs the container's
    # ConnectionRegistry, so build_business_services constructs it.
    DeviceConnectionTerminator: SocketTerminator,
    # No consumer until commands (T166) and privacy (T192) bind theirs.
    DeviceLifecycleListener: NoLifecycleListener(),
    # privacy: the purge waits while a deletion instruction names the device (T147, R-91);
    # child requests: while a request names it (T431, R-101).
    DeviceReferenceChecker: (InstructionReferences(), RequestReferences()),
    # activity deletes a due device's events and sync records with it (T361, research R-68);
    # commands deletes its commands (T167, research R-78).
    DeviceDataEraser: (ActivityDeviceEraser(), CommandsDeviceEraser()),
    # commands closes a deactivated device's open commands inside the revoke's transaction
    # (T166, research R-76). A class: it needs the container's clock.
    DeviceDeactivationStep: (CloseOpenCommands, CloseOpenInstructions),
    # commands reports a device's executed extra-time grants of the day (T382, research R-74).
    GrantedTimeReader: CommandGrantedTime(),
    # The device gateway pushes command.deliver and command.cancelled (T165). A class: it needs
    # the container's ConnectionRegistry, like the terminator.
    CommandNotifier: CommandPushNotifier,
    # privacy's journal file under OGK_DATA_DIR (T187, R-93). A class: it needs the settings.
    DeletionJournalPort: DeletionJournal,
    # The device gateway posts deletion.instruction after a deletion commits (T193, R-91). A
    # class: it needs the registry, and is bound to privacy's DeviceInstructions afterwards.
    InstructionNotifier: InstructionPushNotifier,
    # The privacy_deletions job is kicked after each request (T412). A class: it needs the
    # container's JobRunner, so register_business_jobs constructs it.
    DeletionKick: JobKick,
    # activity deletes a child's events in a deleted range for privacy (T412, research R-89).
    ActivityDataEraser: ActivityPrivacyEraser(),
    # privacy tells heartbeats which local dates a deletion covers (T191, research R-90).
    UsageTombstones: TombstoneUsageFilter(),
    # commands deletes a deleted child's devices' commands for privacy (T267, research R-92).
    CommandsEraser: CommandsPrivacyEraser(),
    # child_requests deletes a deleted child's requests for privacy (US10, T440, research R-101).
    ChildRequestsEraser: ChildRequestsPrivacyEraser(),
    # child_requests' resolved requests in retention_operational (US10, T209, research R-101).
    OperationalRetentionStep: RequestRetention(),
    # devices answers policies' device questions on top of its DeviceDirectory (T111).
    DeviceScopeReader: DevicePolicyScopeAdapter(),
    # The device gateway pushes policy.updated (T123). A class, like the terminator.
    PolicyChangeNotifier: PolicyPushNotifier,
    # policies creates the default child policy (T113). A class: it needs the policies context,
    # so build_business_services constructs it with that context.
    ChildPolicyInitializer: DefaultPolicyInitializer,
    # policies raises the child's devices when the time zone changes (T323). A class, likewise.
    ChildTimeZoneChanged: PolicyTimeZoneListener,
}

# Background jobs that health-only staging may run. Adding one needs a new approval (STG-4).
STAGING_APPROVED_JOBS: frozenset[str] = frozenset()


@dataclass
class BusinessServices:
    """Authentication and business services. Never constructed for health-only staging."""

    cipher: FieldCipher
    indexer: BlindIndexer
    tokens: TokenGenerator
    signer: PolicySigner
    hasher: PasswordHasher
    cursors: CursorCodec
    audit: AuditRecorder
    identity: IdentityServices
    households: HouseholdsServices
    devices: DevicesServices
    policies: PoliciesServices
    classification: ClassificationServices
    policy_history: PolicyHistory
    security_retention: SecurityRetention
    gateway: GatewayServices
    activity: ActivityServices
    commands: CommandsServices
    privacy: PrivacyServices
    child_requests: ChildRequestsServices
    reporting: ReportQueryService


@dataclass
class Container:
    settings: Settings
    engine: Engine
    uow: UnitOfWorkFactory
    clock: Clock
    ids: IdGenerator
    jobs: JobRunner
    business: BusinessServices | None
    principal_resolvers: PrincipalResolvers = field(default_factory=PrincipalResolvers)
    # Set by the lifespan once the start-up steps (the deletion journal replay, R-93) are done;
    # readiness answers 503 until then (analysis H3).
    startup_complete: bool = False


def build_business_services(
    settings: Settings,
    uow: UnitOfWorkFactory,
    clock: Clock,
    ids: IdGenerator,
    hasher: PasswordHasher | None = None,
) -> BusinessServices:
    cipher = FieldCipher(settings.data_key_bytes(), settings.active_data_key_id)
    index_key = settings.index_key_bytes()
    indexer = BlindIndexer(index_key)
    tokens = TokenGenerator()
    hasher = hasher or PasswordHasher()
    audit = AuditRecorder(cipher, clock, ids)
    # One Ed25519 signer (R-42): policies signs with it, enrollment publishes its public key.
    signer = PolicySigner(
        settings.policy_signing_key.get_secret_value(), settings.policy_signing_key_id
    )
    # The open device sockets (R-21): one registry per container, owned by its event loop.
    registry = ConnectionRegistry(clock, revoked_ttl=ACCESS_TTL + CLOCK_SKEW)
    notifier = cast(type[PolicyPushNotifier], PORT_BINDINGS[PolicyChangeNotifier])
    terminator = cast(type[SocketTerminator], PORT_BINDINGS[DeviceConnectionTerminator])
    identity = IdentityServices(
        IdentityContext(
            uow=uow,
            users=lambda u: SqlUserRepository(u.session, cipher, indexer),
            sessions=lambda u: SqlSessionRepository(u.session),
            hasher=hasher,
            tokens=tokens,
            clock=clock,
            ids=ids,
            audit=audit,
        )
    )
    policies = PoliciesServices(
        PoliciesContext(
            uow=uow,
            policies=lambda u: SqlPolicyRepository(u.session),
            states=lambda u: SqlDevicePolicyStateRepository(u.session),
            exemptions=lambda u: SqlExemptionRepository(u.session),
            system_revisions=lambda u: read_system_revisions(u.session),
            classification=lambda u: read_classification(u.session),
            children=SqlChildDirectory(cipher),
            devices=cast(DeviceScopeReader, PORT_BINDINGS[DeviceScopeReader]),
            notifier=notifier(registry),
            clock=clock,
            ids=ids,
            audit=audit,
            signer=signer,
        )
    )
    initializer = cast(type[DefaultPolicyInitializer], PORT_BINDINGS[ChildPolicyInitializer])
    listener = cast(type[PolicyTimeZoneListener], PORT_BINDINGS[ChildTimeZoneChanged])
    households = HouseholdsServices(
        HouseholdsContext(
            uow=uow,
            children=lambda u: SqlChildRepository(u.session, cipher),
            clock=clock,
            ids=ids,
            audit=audit,
            policy_initializer=initializer(policies.ctx),
            time_zone_changed=listener(policies.ctx),
        )
    )
    command_notifier = cast(type[CommandPushNotifier], PORT_BINDINGS[CommandNotifier])(registry)
    commands = CommandsServices(
        CommandsContext(
            uow=uow,
            clock=clock,
            ids=ids,
            audit=audit,
            devices=SqlDeviceDirectory(),
            children=SqlChildDirectory(cipher),
            allocate_seq=allocate_command_seq,
            commands=lambda u: SqlCommandRepository(u.session),
            notifier=command_notifier,
            request_retention=cast(
                OperationalRetentionStep, PORT_BINDINGS[OperationalRetentionStep]
            ),
        )
    )
    command_notifier.bind(commands.mark_delivered.execute)
    if settings.consent_text_version is None:  # validated settings always have it here
        raise RuntimeError("OGK_CONSENT_TEXT_VERSION is required for business services")
    devices = DevicesServices(
        DevicesContext(
            uow=uow,
            codes=lambda u: SqlEnrollmentCodeRepository(u.session),
            devices=lambda u: SqlDeviceRepository(u.session),
            credentials=lambda u: SqlCredentialRepository(u.session),
            usage=lambda u: SqlDeviceUsageRepository(u.session),
            children=SqlChildDirectory(cipher),
            code_hash=indexer.index,
            fingerprint_hash=indexer.index,
            new_token=tokens.new_token,
            token_hash=tokens.hash_token,
            clock=clock,
            ids=ids,
            audit=audit,
            consent_text_version=settings.consent_text_version,
            terminator=terminator(registry),
            lifecycle=cast(DeviceLifecycleListener, PORT_BINDINGS[DeviceLifecycleListener]),
            reference_checkers=cast(
                tuple[DeviceReferenceChecker, ...], PORT_BINDINGS[DeviceReferenceChecker]
            ),
            data_erasers=cast(tuple[DeviceDataEraser, ...], PORT_BINDINGS[DeviceDataEraser]),
            policy_facts=policies.facts,
            granted_time=cast(GrantedTimeReader, PORT_BINDINGS[GrantedTimeReader]),
            deactivation=DeactivationSteps(
                [
                    step(clock)
                    for step in cast(
                        tuple[type[CloseOpenCommands] | type[CloseOpenInstructions], ...],
                        PORT_BINDINGS[DeviceDeactivationStep],
                    )
                ]
            ),
            usage_tombstones=cast(UsageTombstones, PORT_BINDINGS[UsageTombstones]),
        )
    )
    instruction_notifier = cast(type[InstructionPushNotifier], PORT_BINDINGS[InstructionNotifier])(
        registry
    )
    privacy = PrivacyServices(
        PrivacyContext(
            uow=uow,
            clock=clock,
            ids=ids,
            audit=audit,
            children=SqlChildDirectory(cipher),
            child_devices=child_devices,
            deletions=lambda u: SqlDeletionRepository(u.session),
            journal=cast(type[DeletionJournal], PORT_BINDINGS[DeletionJournalPort])(
                settings.data_dir
            ),
            notifier=instruction_notifier,
            kick=NoKick(),  # replaced by the bound JobKick once the jobs are registered
            activity_eraser=cast(ActivityDataEraser, PORT_BINDINGS[ActivityDataEraser]),
            delete_usage=delete_child_usage,
            begin_child_deletion=begin_child_deletion,
            commands_eraser=cast(CommandsEraser, PORT_BINDINGS[CommandsEraser]),
            requests_eraser=cast(ChildRequestsEraser, PORT_BINDINGS[ChildRequestsEraser]),
            delete_policies=delete_child_policies,
            revoke_device=devices.revoke_deleted_child_device,
            checkpoint=lambda: checkpoint_wal(uow.engine),
        )
    )
    instruction_notifier.bind(privacy.instructions)
    return BusinessServices(
        cipher=cipher,
        indexer=indexer,
        tokens=tokens,
        signer=signer,
        hasher=hasher,
        cursors=CursorCodec(indexer.index("ogk.pagination.cursor")),
        audit=audit,
        identity=identity,
        households=households,
        devices=devices,
        policies=policies,
        classification=ClassificationServices(
            ClassificationContext(
                uow=uow,
                reader=lambda u: SqlClassificationReader(u.session),
                suffixes=BundledSuffixList(),
            )
        ),
        policy_history=PolicyHistory(
            uow,
            cipher,
            child_belongs=lambda u, parent_id, child_id: SqlChildDirectory(cipher).belongs_to(
                u, ParentScope(parent_id), child_id
            ),
            device_belongs=child_has_device,
        ),
        security_retention=SecurityRetention(uow, clock, cipher),
        gateway=GatewayServices(
            GatewayContext(
                uow=uow,
                clock=clock,
                directory=SqlDeviceDirectory(),
                record=devices.record_heartbeat,
                policy_facts=policies.facts,
                authenticate=lambda token: devices.authenticate.execute(
                    token, allow_deletion_pending=True
                ),
                commands=commands.queue,
                acknowledge=commands.acknowledge.execute,
                report_result=commands.report_result.execute,
                mark_delivered=commands.mark_delivered.execute,
                instructions=privacy.instructions,
                confirm_instruction=lambda device_id, instruction_id, source_ip: (
                    privacy.confirm_instruction.execute(
                        device_id, instruction_id, source_ip=source_ip, close_socket=False
                    )
                ),
            ),
            registry,
        ),
        activity=ActivityServices(
            ActivityContext(
                uow=uow,
                clock=clock,
                directory=SqlDeviceDirectory(),
                membership=PolicyMembership(),
                validator=EventValidator(SubjectNameRules(BundledSuffixList())),
                events=lambda u: SqlEventStore(u.session, cipher, indexer),
                deleted_ranges=deleted_ranges,
            )
        ),
        commands=commands,
        privacy=privacy,
        child_requests=ChildRequestsServices(
            ChildRequestsContext(
                uow=uow,
                clock=clock,
                ids=ids,
                requests=lambda u: SqlRequestRepository(u.session),
                registrable_domain=registrable_domain,
                children=SqlChildDirectory(cipher),
                grants=RequestGrantStatuses(),
                audit=audit,
                grant_issuer=commands.child_request_grants,
            )
        ),
        reporting=build_report_query_service(
            children=SqlChildDirectory(cipher),
            activity_reader=ActivityReportReader(cipher),
            policy_facts=policies.facts,
            clock=clock,
        ),
    )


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
    full = settings.exposure_profile == "full"
    container = Container(
        settings=settings,
        engine=engine,
        uow=uow,
        clock=clock,
        ids=ids,
        jobs=JobRunner(uow, clock, owner=f"{socket.gethostname()}:{os.getpid()}"),
        business=build_business_services(settings, uow, clock, ids, hasher) if full else None,
    )
    register_platform_jobs(container)
    if full:
        register_business_resolvers(container)
        register_business_jobs(container)
    return container


def run_startup_replay(container: Container) -> None:
    """The deletion journal replay (R-93), before jobs, the gateway or any request. A malformed
    journal or a database older than the journal covers refuses the start."""
    if getattr(container.business, "privacy", None) is None:  # no business services composed
        return
    try:
        replay_journal(container)
    except MalformedJournal as exc:
        raise StartupRefused(f"the deletion journal is malformed: {exc}") from None
    except JournalCoverageRefused as exc:
        raise StartupRefused(str(exc)) from None


def register_platform_jobs(container: Container) -> None:
    """Jobs every profile runs (research R-07). Staging also needs them in its allowlist."""
    del container


def _business(container: Container) -> BusinessServices:
    if container.business is None:
        raise RuntimeError("business services are not composed for this profile")
    return container.business


def register_business_jobs(container: Container) -> None:
    """Business background jobs are registered here as modules provide them (research R-07)."""
    identity = _business(container).identity
    devices = _business(container).devices
    activity = _business(container).activity
    commands = _business(container).commands

    def cleanup_auth(token: CancelToken) -> None:
        identity.cleanup.run(token)
        devices.cleanup.run(token)  # device credentials and pairing codes (T095)

    def purge_removed_devices(token: CancelToken) -> None:
        devices.purge.run(token)

    def retention_activity(token: CancelToken) -> None:
        activity.retention.run(token)

    container.jobs.register(
        identity_cleanup.JOB_NAME, identity_cleanup.INTERVAL_SECONDS, cleanup_auth
    )
    container.jobs.register(
        device_purge.JOB_NAME, device_purge.INTERVAL_SECONDS, purge_removed_devices
    )
    container.jobs.register(
        activity_retention.JOB_NAME, activity_retention.INTERVAL_SECONDS, retention_activity
    )

    def expire_commands(token: CancelToken) -> None:
        commands.expiry.run(token)

    container.jobs.register(
        command_expiry.JOB_NAME, command_expiry.INTERVAL_SECONDS, expire_commands
    )

    def retention_operational(token: CancelToken) -> None:
        commands.retention.run(token)  # US8 and US10 add their rows to this job

    container.jobs.register(
        command_retention.JOB_NAME, command_retention.INTERVAL_SECONDS, retention_operational
    )

    child_requests = _business(container).child_requests

    def expire_child_requests(token: CancelToken) -> None:
        child_requests.expiry.run(token)  # pending 30 days or more (US10)

    container.jobs.register(
        request_expiry.JOB_NAME, request_expiry.INTERVAL_SECONDS, expire_child_requests
    )

    privacy = _business(container).privacy

    def run_privacy_deletions(token: CancelToken) -> None:
        privacy.server_deletion.run(token)

    container.jobs.register(
        privacy_deletions.JOB_NAME, privacy_deletions.INTERVAL_SECONDS, run_privacy_deletions
    )

    def revoke_deleted_child_devices(token: CancelToken) -> None:
        privacy.revoke_deleted_child_devices.run(token)  # 30 days after a child deletion

    def purge_deleted_children(token: CancelToken) -> None:
        privacy.purge_deleted_children.run(token)  # once no device row of the child remains

    container.jobs.register(
        child_revocation.JOB_NAME, child_revocation.INTERVAL_SECONDS, revoke_deleted_child_devices
    )
    container.jobs.register(
        child_purge.JOB_NAME, child_purge.INTERVAL_SECONDS, purge_deleted_children
    )

    def retention_privacy(token: CancelToken) -> None:
        privacy.retention.run(token)  # tombstones, requests, journal lines (R-95)

    container.jobs.register(
        privacy_retention.JOB_NAME, privacy_retention.INTERVAL_SECONDS, retention_privacy
    )
    privacy.ctx.kick = cast(type[JobKick], PORT_BINDINGS[DeletionKick])(
        container.jobs, privacy_deletions.JOB_NAME
    )

    def retention_security(token: CancelToken) -> None:
        _business(container).security_retention.run(token)  # security events only (R-84)

    container.jobs.register(
        security_retention.JOB_NAME, security_retention.INTERVAL_SECONDS, retention_security
    )


def register_business_resolvers(container: Container) -> None:
    """Login handlers (principal resolvers) are registered here by identity and devices."""
    business = _business(container)
    container.principal_resolvers.session = SessionCookieResolver(business.identity)
    container.principal_resolvers.device = DeviceBearerResolver(business.devices)
    container.principal_resolvers.child_view = ChildViewBearerResolver(business.devices)


def register_business_routes(api: APIRouter, container: Container) -> None:
    """Each story adds its routers here and nowhere else."""
    business = _business(container)
    api.include_router(build_auth_router(business.identity))
    api.include_router(build_admin_router(business.identity, business.cursors))
    api.include_router(build_children_router(business.households, business.cursors))
    api.include_router(build_device_router(business.devices))
    api.include_router(build_rest_fallback_router(business.gateway))
    api.include_router(build_device_ws_router(business.gateway))
    api.include_router(
        build_enrollment_router(
            business.devices,
            signing_public_key=business.signer.public_key_raw(),
            signing_key_id=container.settings.policy_signing_key_id,
        )
    )
    api.include_router(build_policy_router(business.policies, business.cursors))
    api.include_router(build_child_view_policy_router(business.policies))
    api.include_router(build_device_policy_router(business.policies))
    api.include_router(build_event_router(business.activity))
    api.include_router(build_command_router(business.commands, business.cursors))
    api.include_router(build_device_command_router(business.commands))
    api.include_router(build_privacy_router(business.privacy, business.cursors))
    api.include_router(build_device_privacy_router(business.privacy))
    api.include_router(build_classification_router(business.classification))
    api.include_router(build_child_view_history_router(business.policy_history, business.cursors))
    api.include_router(build_policy_history_router(business.policy_history, business.cursors))
    api.include_router(build_child_view_requests_router(business.child_requests, business.cursors))
    api.include_router(build_child_requests_router(business.child_requests, business.cursors))
    api.include_router(build_report_router(business.reporting, container.uow))
    api.include_router(build_child_view_report_router(business.reporting, container.uow))


def verify_composition(settings: Settings, container: Container, application: FastAPI) -> None:
    """Refuse health-only staging if anything beyond the platform has been composed.

    Covers routes (including WebSockets and mounted applications), services, login handlers, and
    jobs, whenever they were added. Every request is also checked by ``ApprovedRoutesMiddleware``.
    """
    if settings.exposure_profile != "health_only":
        return
    found = []
    approved = STAGING_HEALTH_PATHS | (STAGING_DOCS_PATHS if settings.expose_docs else frozenset())
    paths = {str(getattr(r, "path", "")) for r in iter_route_contexts(application.routes)}
    if paths - approved:
        found.append(f"{len(paths - approved)} route(s) beyond the approved health endpoints")
    resolvers = application.state.principal_resolvers
    if container.settings.exposure_profile != "health_only":
        found.append("the container was built for another profile")
    if container.business is not None:
        found.append("business services are constructed")
    if any(r != PrincipalResolvers() for r in (container.principal_resolvers, resolvers)):
        found.append("authentication handlers are registered")
    unapproved = sorted(set(container.jobs.names) - STAGING_APPROVED_JOBS)
    if unapproved:
        found.append(f"unapproved background jobs: {', '.join(unapproved)}")
    if found:
        raise StartupRefused(
            f"health-only staging refused: {'; '.join(found)}. Enabling them needs a new "
            "approval (STG-4, STG-6)."
        )
