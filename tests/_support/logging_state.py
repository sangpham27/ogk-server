"""Save and restore the process's logging setup around code that configures it (``ogk serve``,
``configure_logging``).

``configure_logging`` replaces the root logger's handlers and ``logging.lastResort`` with the
application's handlers, which write to the ``sys.stderr`` of that moment. In a test that is a
capture stream pytest closes afterwards, so the setup must not outlive the test. The pattern is
the ``restore_logging`` fixture of tests/unit/platform/test_log_privacy.py, which also resets
loggers created while the setup was changed.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

_State = tuple[list[logging.Handler], bool, int, bool]


def _loggers() -> dict[str, logging.Logger]:
    found = {
        name: value
        for name, value in logging.root.manager.loggerDict.items()
        if isinstance(value, logging.Logger)
    }
    found[""] = logging.getLogger()
    return found


@contextmanager
def restored_logging() -> Iterator[None]:
    saved: dict[str, _State] = {
        name: (list(logger.handlers), logger.propagate, logger.level, logger.disabled)
        for name, logger in _loggers().items()
    }
    last_resort = logging.lastResort
    try:
        yield
    finally:
        logging.lastResort = last_resort
        for name, logger in _loggers().items():
            handlers, propagate, level, disabled = saved.get(
                name, ([], True, logging.NOTSET, False)
            )
            logger.handlers, logger.propagate, logger.disabled = handlers, propagate, disabled
            logger.setLevel(level)


def application_handlers() -> list[logging.Handler]:
    """The application's handlers (``_ApplicationHandler``) currently installed anywhere."""
    handlers = [h for logger in _loggers().values() for h in logger.handlers]
    if logging.lastResort is not None:
        handlers.append(logging.lastResort)
    return [h for h in handlers if type(h).__name__ == "_ApplicationHandler"]
