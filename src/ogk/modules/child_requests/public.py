"""Public interface of the ``child_requests`` module.

Other modules may import only this module (research R-05, R-33). ``bootstrap`` binds the adapters
for other modules' ports: the device purge's reference checker, the privacy eraser and the
retention step.
"""

from __future__ import annotations

from ogk.modules.child_requests.infrastructure.eraser import ChildRequestsPrivacyEraser
from ogk.modules.child_requests.infrastructure.reference_checker import RequestReferences
from ogk.modules.child_requests.infrastructure.retention import RequestRetention

__all__ = ["ChildRequestsPrivacyEraser", "RequestReferences", "RequestRetention"]
