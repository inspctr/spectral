"""Decorator for registering action implementations.

Usage in stub files:

    from spectral.driver import action_impl, Surface

    @action_impl("CreateCluster", Surface.CLI)
    async def create_cluster_cli(driver, name: str, replicas: int):
        return await driver.kubectl("apply", "-f", "-", stdin=manifest)

The decorator marks the function with metadata. When a stubs module is loaded,
the registry scans for decorated functions and registers them.
"""

from __future__ import annotations

from typing import Any, Callable

from spectral.core.types import Surface

# Attribute name used to store metadata on decorated functions
_SPECTRAL_ACTION_IMPL = "_spectral_action_impl"


def action_impl(
    action_name: str,
    surface: Surface,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator that marks a function as an action implementation.

    Args:
        action_name: The model action this implements (e.g. "CreateCluster").
        surface: The surface this implementation targets (e.g. Surface.CLI).
    """

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        setattr(fn, _SPECTRAL_ACTION_IMPL, {
            "action_name": action_name,
            "surface": surface,
        })
        return fn

    return decorator


def is_action_impl(fn: Any) -> bool:
    """Check if a function is decorated with @action_impl."""
    return hasattr(fn, _SPECTRAL_ACTION_IMPL)


def get_action_impl_meta(fn: Any) -> dict[str, Any] | None:
    """Get the action_impl metadata from a decorated function."""
    return getattr(fn, _SPECTRAL_ACTION_IMPL, None)
