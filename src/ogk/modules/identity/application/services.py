"""The identity use cases, assembled once by the composition root."""

from __future__ import annotations

from dataclasses import dataclass, field

from ogk.modules.identity.application.admin import (
    BootstrapAdmin,
    GetProfile,
    ListParents,
    ProvisionParent,
    ResetTemporaryPassword,
    UpdateProfile,
)
from ogk.modules.identity.application.auth import (
    LOGIN_LIMIT,
    LOGIN_WINDOW_SECONDS,
    ChangePassword,
    GetSession,
    Login,
    Logout,
    ResolveSession,
)
from ogk.modules.identity.application.cleanup import CleanupAuth
from ogk.modules.identity.application.context import IdentityContext
from ogk.platform.ratelimit import SlidingWindowRateLimiter


@dataclass
class IdentityServices:
    ctx: IdentityContext
    login: Login = field(init=False)
    logout: Logout = field(init=False)
    resolve_session: ResolveSession = field(init=False)
    get_session: GetSession = field(init=False)
    change_password: ChangePassword = field(init=False)
    bootstrap_admin: BootstrapAdmin = field(init=False)
    provision_parent: ProvisionParent = field(init=False)
    reset_temporary_password: ResetTemporaryPassword = field(init=False)
    list_parents: ListParents = field(init=False)
    get_profile: GetProfile = field(init=False)
    update_profile: UpdateProfile = field(init=False)
    cleanup: CleanupAuth = field(init=False)

    def __post_init__(self) -> None:
        ctx = self.ctx
        limiter = SlidingWindowRateLimiter(
            ctx.clock, limit=LOGIN_LIMIT, window_seconds=LOGIN_WINDOW_SECONDS
        )
        self.login = Login(ctx, limiter)
        self.logout = Logout(ctx)
        self.resolve_session = ResolveSession(ctx)
        self.get_session = GetSession(ctx)
        self.change_password = ChangePassword(ctx)
        self.bootstrap_admin = BootstrapAdmin(ctx)
        self.provision_parent = ProvisionParent(ctx)
        self.reset_temporary_password = ResetTemporaryPassword(ctx)
        self.list_parents = ListParents(ctx)
        self.get_profile = GetProfile(ctx)
        self.update_profile = UpdateProfile(ctx)
        self.cleanup = CleanupAuth(ctx)
