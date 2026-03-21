"""Stubs module loader — discovers @action_impl functions and registers them."""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from spectral.driver.base import DriverRegistry
from spectral.driver.decorators import (
    get_action_impl_meta,
    get_observe_impl_meta,
    is_action_impl,
    is_observe_impl,
)


def load_stubs_module(path: str | Path) -> ModuleType:
    """Load a Python stubs file as a module.

    Args:
        path: Path to a .py file containing @action_impl decorated functions.

    Returns:
        The loaded module.
    """
    path = Path(path)
    module_name = f"spectral_stubs.{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load stubs from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def register_stubs(module: ModuleType, registry: DriverRegistry) -> list[tuple[str, str]]:
    """Scan a module for @action_impl and @observe_impl functions and register them.

    Args:
        module: A loaded stubs module.
        registry: The DriverRegistry to register into.

    Returns:
        List of (action_name, surface_value) pairs that were registered.
    """
    registered: list[tuple[str, str]] = []

    for name, obj in inspect.getmembers(module):
        if not callable(obj):
            continue

        # Register action implementations
        meta = get_action_impl_meta(obj)
        if meta is not None:
            action_name = meta["action_name"]
            surface = meta["surface"]
            registry.register(action_name, surface, obj)
            registered.append((action_name, surface.value))

        # Register observer implementations
        obs_meta = get_observe_impl_meta(obj)
        if obs_meta is not None:
            model_name = obs_meta["model_name"]
            surface = obs_meta["surface"]
            registry.register_observer(model_name, surface, obj)
            registered.append((f"observe:{model_name}", surface.value))

    return registered
