"""Public interface of the ``child_requests`` module.

Other modules may import only this module (research R-05, R-33).
"""

from __future__ import annotations

from ogk.modules.child_requests.infrastructure.reference_checker import RequestReferences

__all__ = ["RequestReferences"]
