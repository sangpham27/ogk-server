"""Every consumer-owned port is bound exactly once in the composition root (tasks T053; R-33)."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from typing import Any, Protocol

import pytest

import ogk.modules
from ogk.bootstrap import PORT_BINDINGS

pytestmark = [pytest.mark.integration, pytest.mark.req("NFR-015")]


def declared_ports() -> list[type[Any]]:
    ports: list[type[Any]] = []
    for module in pkgutil.iter_modules(ogk.modules.__path__):
        name = f"ogk.modules.{module.name}.application.ports"
        try:
            mod = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name is not None and name.startswith(exc.name):
                continue
            raise
        for _, obj in inspect.getmembers(mod, inspect.isclass):
            if (
                obj.__module__ == name
                and Protocol in getattr(obj, "__mro__", ())
                and obj is not Protocol
            ):
                ports.append(obj)
    return ports


def test_every_declared_port_is_bound() -> None:
    missing = [p.__qualname__ for p in declared_ports() if p not in PORT_BINDINGS]
    assert not missing, f"unbound ports: {missing}"


def test_bindings_only_reference_declared_ports() -> None:
    declared = set(declared_ports())
    stray = [p.__qualname__ for p in PORT_BINDINGS if p not in declared]
    assert not stray, f"bindings for undeclared ports: {stray}"
