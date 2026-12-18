"""Device cleanup for the VPS smoke tests (docs/deployment/vps.md, "Running the smokes").

Every ``scripts/vps_smoke_us*.py`` enrols synthetic devices for a synthetic parent. A smoke that
stopped half-way used to leave them ``ACTIVE`` (the US10 deployment on 2026-12-18 left two from a
US6 run refused at its third enrolment). Now each scenario:

- ``track``s every device it enrols, and revokes and removes them through ``revoke`` /
  ``remove``, which record what is done (an already revoked device answers 409 and an already
  removed one 404: both count as done, so a retry is safe);
- ``forget``s a device the server ends itself (the US8 smoke's deleted child);
- calls ``release`` before signing out, and ``cleans_up`` calls it again in a ``finally``, so a
  failed or raising step still revokes and removes what is left with the synthetic parent's
  session. A passing run sends no request here.

What cannot be cleaned is printed as ``orphaned devices: N`` (a count, never an id) and counts
as a failure, so the run exits non-zero.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

import httpx

OK = 200
NO_CONTENT = 204
NOT_FOUND = 404
CONFLICT = 409
T = TypeVar("T")


class Caller(Protocol):
    def call(
        self, method: str, path: str, *, json: dict[str, Any] | None = None
    ) -> httpx.Response: ...


class Reporter(Protocol):
    failures: int

    def say(self, text: str) -> None: ...


class SmokeDevices:
    """The devices a smoke enrolled and not yet removed, with whether each is revoked."""

    def __init__(self) -> None:
        self.parent: Caller | None = None  # the synthetic parent's session, once signed in
        self._open: dict[str, bool] = {}

    def track(self, device_id: object) -> str:
        key = str(device_id)
        self._open[key] = False
        return key

    def forget(self, device_id: object) -> None:
        self._open.pop(str(device_id), None)

    def _caller(self) -> Caller:
        if self.parent is None:
            raise RuntimeError("no parent session")
        return self.parent

    def revoke(self, device_id: object) -> httpx.Response:
        key = str(device_id)
        response = self._caller().call("POST", f"/devices/{key}/revoke")
        if response.status_code in (OK, CONFLICT) and key in self._open:
            self._open[key] = True  # 409: not active any more (revoked already)
        return response

    def remove(self, device_id: object) -> httpx.Response:
        key = str(device_id)
        response = self._caller().call("DELETE", f"/devices/{key}")
        if response.status_code in (NO_CONTENT, NOT_FOUND):
            self._open.pop(key, None)  # 404: removed already
        return response

    def release(self, report: Reporter) -> None:
        """Revoke and remove whatever is still open; report counts only."""
        left = list(self._open)
        if not left:
            return
        for key in left:
            try:
                if not self._open[key]:
                    self.revoke(key)
                self.remove(key)
            except (httpx.HTTPError, RuntimeError):
                continue  # counted below; never printed
        orphaned = len(self._open)
        if len(left) - orphaned:
            report.say(
                f"  cleanup after the failure: {len(left) - orphaned} device(s) revoked and removed"
            )
        if orphaned:
            report.failures += 1
            report.say(f"  orphaned devices: {orphaned}")


def cleans_up(scenario: Callable[..., T]) -> Callable[..., T]:
    """Run ``scenario`` with a fresh ``fleet`` and release it in a ``finally``.

    The scenario takes a ``report`` argument and a keyword-only ``fleet``; callers pass neither
    the fleet nor anything new."""
    signature = inspect.signature(scenario)

    @functools.wraps(scenario)
    def run(*args: Any, **kwargs: Any) -> T:
        report: Reporter = signature.bind_partial(*args, **kwargs).arguments["report"]
        fleet = SmokeDevices()
        try:
            return scenario(*args, fleet=fleet, **kwargs)
        finally:
            fleet.release(report)

    return run
