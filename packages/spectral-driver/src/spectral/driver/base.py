"""Core abstractions for the driver framework.

Defines the Driver protocol, DriverRegistry, ObservedState, ResourceTracker,
and configuration types. All surface-specific drivers implement the Driver
protocol.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from spectral.core.results import ActionResult
from spectral.core.types import Surface


@dataclass
class ObservedState:
    """Snapshot of system state after an action."""

    data: dict[str, Any]
    timestamp: float
    surface: Surface
    raw: Any = None


@dataclass
class DriverConfig:
    """Base configuration for all drivers."""

    timeout: int = 60
    params: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_surface_params(cls, params: dict[str, Any]) -> "DriverConfig":
        """Create a DriverConfig from surface params (spectral.toml)."""
        return cls(
            timeout=params.get("timeout", 60),
            params=params,
        )


@dataclass
class KubeConfig(DriverConfig):
    """Configuration for the Kubernetes CLI driver."""

    binary: str = "oc"
    namespace: str | None = None
    context: str | None = None
    kubeconfig: str | None = None
    login_server: str | None = None
    login_user: str | None = None
    login_password: str | None = None
    login_token: str | None = None

    @classmethod
    def from_surface_params(cls, params: dict[str, Any]) -> "KubeConfig":
        """Create a KubeConfig from surface params (spectral.toml)."""
        return cls(
            binary=params.get("binary", "oc"),
            namespace=params.get("namespace"),
            context=params.get("context"),
            kubeconfig=params.get("kubeconfig"),
            login_server=params.get("login_server"),
            login_user=params.get("login_user"),
            login_password=params.get("login_password"),
            login_token=params.get("login_token"),
            timeout=params.get("timeout", 60),
            params=params,
        )


@dataclass
class TrackedResource:
    """A Kubernetes resource created during a test run."""

    kind: str
    name: str
    namespace: str | None = None

    @property
    def ref(self) -> str:
        """Return a kubectl-style resource reference like 'rollout/my-rollout'."""
        return f"{self.kind}/{self.name}"


class ResourceTracker:
    """Tracks Kubernetes resources created during a test run for cleanup.

    Stubs call `tracker.track("rollout", name)` after creating objects.
    At the end of the run, `cleanup()` deletes all tracked resources in
    reverse creation order.

    Resources are also labeled with a run ID so they can be cleaned up
    by label selector as a fallback (e.g. after a crash).
    """

    def __init__(self, run_id: str | None = None) -> None:
        self.run_id = run_id or uuid.uuid4().hex[:8]
        self._resources: list[TrackedResource] = []
        self._seen: set[tuple[str, str, str | None]] = set()

    @property
    def label(self) -> str:
        """The label applied to all tracked resources."""
        return f"spectral.io/run={self.run_id}"

    @property
    def label_selector(self) -> str:
        """Label selector to find all resources from this run."""
        return f"spectral.io/run={self.run_id}"

    def track(self, kind: str, name: str, namespace: str | None = None) -> None:
        """Record a resource for later cleanup.

        Deduplicates — tracking the same resource twice is a no-op.
        """
        key = (kind, name, namespace)
        if key not in self._seen:
            self._seen.add(key)
            self._resources.append(TrackedResource(kind=kind, name=name, namespace=namespace))

    @property
    def resources(self) -> list[TrackedResource]:
        """All tracked resources in creation order."""
        return list(self._resources)

    @property
    def resources_reversed(self) -> list[TrackedResource]:
        """All tracked resources in reverse creation order (for cleanup)."""
        return list(reversed(self._resources))

    def clear(self) -> None:
        """Clear all tracked resources."""
        self._resources.clear()
        self._seen.clear()

    def save(self, path: Path) -> None:
        """Persist tracked resources to a JSON manifest for later cleanup."""
        data = {
            "run_id": self.run_id,
            "resources": [
                {"kind": r.kind, "name": r.name, "namespace": r.namespace}
                for r in self._resources
            ],
        }
        path.write_text(json.dumps(data, indent=2))

    @classmethod
    def load(cls, path: Path) -> "ResourceTracker":
        """Restore a ResourceTracker from a saved JSON manifest."""
        data = json.loads(path.read_text())
        tracker = cls(run_id=data["run_id"])
        for entry in data["resources"]:
            tracker.track(entry["kind"], entry["name"], entry.get("namespace"))
        return tracker

    def __len__(self) -> int:
        return len(self._resources)


class Driver(Protocol):
    """A surface-specific action executor."""

    async def execute(self, action: str, **params: Any) -> ActionResult: ...
    async def observe(self, resource: str) -> ObservedState: ...
    async def setup(self) -> None: ...
    async def teardown(self) -> None: ...


# Type for a bound action implementation: async fn(driver, **params) -> ActionResult
ActionImpl = Callable[..., Any]
# Type for observer: async fn(driver, **params) -> dict[str, Any]
ObserverImpl = Callable[..., Any]


@dataclass
class BoundAction:
    """An action implementation bound to its driver and metadata."""

    action_name: str
    surface: Surface
    impl: ActionImpl
    driver: Driver

    async def __call__(self, **params: Any) -> ActionResult:
        return await self.impl(self.driver, **params)


@dataclass
class BoundObserver:
    """An observer implementation bound to its driver."""

    model_name: str
    surface: Surface
    impl: ObserverImpl
    driver: Driver

    async def __call__(self, **params: Any) -> dict[str, Any]:
        return await self.impl(self.driver, **params)


class DriverRegistry:
    """Maps (action_name, surface) to driver + implementation.

    The registry is the central coordination point: stubs register themselves
    via @action_impl and @observe_impl, then the explorer or CLI looks up
    implementations by action name and surface.
    """

    def __init__(self) -> None:
        self._impls: dict[tuple[str, Surface], ActionImpl] = {}
        self._drivers: dict[Surface, Driver] = {}
        self._action_surfaces: dict[str, list[Surface]] = defaultdict(list)
        self._observers: dict[tuple[str, Surface], ObserverImpl] = {}
        self._observer_surfaces: dict[str, list[Surface]] = defaultdict(list)

    def register_driver(self, surface: Surface, driver: Driver) -> None:
        """Register a driver instance for a surface."""
        self._drivers[surface] = driver

    def register(self, action: str, surface: Surface, impl: ActionImpl) -> None:
        """Register an action implementation for a specific surface."""
        key = (action, surface)
        self._impls[key] = impl
        if surface not in self._action_surfaces[action]:
            self._action_surfaces[action].append(surface)

    def register_observer(
        self, model_name: str, surface: Surface, impl: ObserverImpl,
    ) -> None:
        """Register an observer implementation for a model on a surface."""
        key = (model_name, surface)
        self._observers[key] = impl
        if surface not in self._observer_surfaces[model_name]:
            self._observer_surfaces[model_name].append(surface)

    def get(self, action: str, surface: Surface) -> BoundAction:
        """Look up a bound action by name and surface."""
        key = (action, surface)
        impl = self._impls.get(key)
        if impl is None:
            raise KeyError(f"No implementation for action '{action}' on surface '{surface.value}'")
        driver = self._drivers.get(surface)
        if driver is None:
            raise KeyError(f"No driver registered for surface '{surface.value}'")
        return BoundAction(action_name=action, surface=surface, impl=impl, driver=driver)

    def get_observer(self, model_name: str, surface: Surface) -> BoundObserver:
        """Look up a bound observer by model name and surface."""
        key = (model_name, surface)
        impl = self._observers.get(key)
        if impl is None:
            raise KeyError(
                f"No observer for model '{model_name}' on surface '{surface.value}'"
            )
        driver = self._drivers.get(surface)
        if driver is None:
            raise KeyError(f"No driver registered for surface '{surface.value}'")
        return BoundObserver(
            model_name=model_name, surface=surface, impl=impl, driver=driver,
        )

    def observers_for(self, model_name: str) -> list[Surface]:
        """Return the surfaces that have observers for a model."""
        return list(self._observer_surfaces.get(model_name, []))

    def surfaces_for(self, action: str) -> list[Surface]:
        """Return the surfaces that have implementations for an action."""
        return list(self._action_surfaces.get(action, []))

    def actions(self) -> list[str]:
        """Return all registered action names."""
        return sorted(self._action_surfaces.keys())

    def all_bindings(self) -> list[tuple[str, Surface]]:
        """Return all registered (action, surface) pairs."""
        return sorted(self._impls.keys(), key=lambda x: (x[0], x[1].value))

    async def setup_all(self) -> None:
        """Run setup on all registered drivers."""
        for driver in self._drivers.values():
            await driver.setup()

    async def teardown_all(self) -> None:
        """Run teardown on all registered drivers."""
        for driver in self._drivers.values():
            await driver.teardown()
