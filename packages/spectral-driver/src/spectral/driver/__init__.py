"""Spectral driver — multi-surface instrumentation with snapshot self-checking."""

from spectral.core.types import Surface
from spectral.driver.base import (
    BoundAction,
    BoundObserver,
    DriverConfig,
    DriverRegistry,
    KubeConfig,
    ObservedState,
    ResourceTracker,
    TrackedResource,
)
from spectral.driver.decorators import action_impl, observe_impl
from spectral.driver.kubectl import KubectlDriver
from spectral.driver.playwright import PlaywrightConfig, PlaywrightDriver
from spectral.driver.snapshots import SnapshotStore

__all__ = [
    "BoundAction",
    "BoundObserver",
    "DriverConfig",
    "DriverRegistry",
    "KubeConfig",
    "KubectlDriver",
    "ObservedState",
    "PlaywrightConfig",
    "PlaywrightDriver",
    "ResourceTracker",
    "SnapshotStore",
    "Surface",
    "TrackedResource",
    "action_impl",
    "observe_impl",
]
