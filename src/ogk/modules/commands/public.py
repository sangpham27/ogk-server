"""Public interface of the ``commands`` module.

Other modules may import only this module (research R-05, R-33).
"""

from ogk.modules.commands.infrastructure.device_eraser import CommandsDeviceEraser

__all__ = ["CommandsDeviceEraser"]
