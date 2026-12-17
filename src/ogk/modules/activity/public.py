"""Public interface of the ``activity`` module.

Other modules may import only this module (research R-05, R-33).
"""

from ogk.modules.activity.infrastructure.device_references import ActivityDeviceEraser
from ogk.modules.activity.infrastructure.privacy_eraser import ActivityPrivacyEraser

__all__ = ["ActivityDeviceEraser", "ActivityPrivacyEraser"]
