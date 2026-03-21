"""Decorators for registering action and observer implementations.

Usage in stub files:

    from spectral.driver import action_impl, observe_impl, Surface

    @action_impl("CreateCluster", Surface.CLI)
    async def create_cluster_cli(driver, name: str, replicas: int):
        return await driver.kubectl("apply", "-f", "-", stdin=manifest)

    @observe_impl("cluster_model", Surface.CLI)
    async def observe_cluster(driver, name: str) -> dict:
        result = await driver.run("get", "cluster", name, "-o", "json")
        return {"replicas": result.response_data["spec"]["replicas"]}

The decorators mark functions with metadata. When a stubs module is loaded,
the registry scans for decorated functions and registers them.
"""

from __future__ import annotations

from typing import Any, Callable

from spectral.core.types import Surface

# Attribute names used to store metadata on decorated functions
_SPECTRAL_ACTION_IMPL = "_spectral_action_impl"
_SPECTRAL_OBSERVE_IMPL = "_spectral_observe_impl"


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


def observe_impl(
    model_name: str,
    surface: Surface,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator that marks a function as an observer implementation.

    An observer queries the real system and returns a dict of observed
    state variable values. Multiple observables can be returned from
    a single call to conserve API/CLI calls.

    Args:
        model_name: The model this observes (e.g. "argocd_instance").
                    Use "__parent__" for the top-level model.
        surface: The surface this observer uses (e.g. Surface.CLI).
    """

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        setattr(fn, _SPECTRAL_OBSERVE_IMPL, {
            "model_name": model_name,
            "surface": surface,
        })
        return fn

    return decorator


def is_action_impl(fn: Any) -> bool:
    """Check if a function is decorated with @action_impl."""
    return hasattr(fn, _SPECTRAL_ACTION_IMPL)


def is_observe_impl(fn: Any) -> bool:
    """Check if a function is decorated with @observe_impl."""
    return hasattr(fn, _SPECTRAL_OBSERVE_IMPL)


def get_action_impl_meta(fn: Any) -> dict[str, Any] | None:
    """Get the action_impl metadata from a decorated function."""
    return getattr(fn, _SPECTRAL_ACTION_IMPL, None)


def get_observe_impl_meta(fn: Any) -> dict[str, Any] | None:
    """Get the observe_impl metadata from a decorated function."""
    return getattr(fn, _SPECTRAL_OBSERVE_IMPL, None)
