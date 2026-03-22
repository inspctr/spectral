"""Tests for driver base abstractions."""

import asyncio

import pytest

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver.base import (
    BoundAction,
    DriverRegistry,
    KubeConfig,
    ObservedState,
    ResourceTracker,
)


class FakeDriver:
    """Minimal driver for testing."""

    def __init__(self) -> None:
        self.setup_called = False
        self.teardown_called = False

    async def setup(self) -> None:
        self.setup_called = True

    async def teardown(self) -> None:
        self.teardown_called = True

    async def execute(self, action: str, **params) -> ActionResult:
        return ActionResult(success=True, surface=Surface.CLI)

    async def observe(self, resource: str) -> ObservedState:
        return ObservedState(data={}, timestamp=0.0, surface=Surface.CLI)


class TestDriverRegistry:
    def test_register_and_get(self) -> None:
        registry = DriverRegistry()
        driver = FakeDriver()
        registry.register_driver(Surface.CLI, driver)

        async def my_impl(driver, name: str) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("CreateThing", Surface.CLI, my_impl)
        bound = registry.get("CreateThing", Surface.CLI)
        assert bound.action_name == "CreateThing"
        assert bound.surface == Surface.CLI

    def test_surfaces_for(self) -> None:
        registry = DriverRegistry()

        async def cli_impl(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        async def api_impl(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.API)

        registry.register("Create", Surface.CLI, cli_impl)
        registry.register("Create", Surface.API, api_impl)
        surfaces = registry.surfaces_for("Create")
        assert Surface.CLI in surfaces
        assert Surface.API in surfaces

    def test_get_missing_action_raises(self) -> None:
        registry = DriverRegistry()
        driver = FakeDriver()
        registry.register_driver(Surface.CLI, driver)
        with pytest.raises(KeyError, match="No implementation"):
            registry.get("NonExistent", Surface.CLI)

    def test_get_missing_driver_raises(self) -> None:
        registry = DriverRegistry()

        async def impl(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Create", Surface.CLI, impl)
        with pytest.raises(KeyError, match="No driver"):
            registry.get("Create", Surface.CLI)

    def test_actions_list(self) -> None:
        registry = DriverRegistry()

        async def impl(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Beta", Surface.CLI, impl)
        registry.register("Alpha", Surface.CLI, impl)
        assert registry.actions() == ["Alpha", "Beta"]

    def test_all_bindings(self) -> None:
        registry = DriverRegistry()

        async def impl(driver) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        registry.register("Create", Surface.CLI, impl)
        registry.register("Create", Surface.API, impl)
        bindings = registry.all_bindings()
        assert ("Create", Surface.API) in bindings
        assert ("Create", Surface.CLI) in bindings

    def test_setup_teardown_all(self) -> None:
        registry = DriverRegistry()
        d1 = FakeDriver()
        d2 = FakeDriver()
        registry.register_driver(Surface.CLI, d1)
        registry.register_driver(Surface.API, d2)

        asyncio.run(registry.setup_all())
        assert d1.setup_called
        assert d2.setup_called

        asyncio.run(registry.teardown_all())
        assert d1.teardown_called
        assert d2.teardown_called


class TestBoundAction:
    def test_call(self) -> None:
        driver = FakeDriver()

        async def my_impl(drv, name: str = "test") -> ActionResult:
            return ActionResult(
                success=True,
                surface=Surface.CLI,
                response_data={"name": name},
            )

        bound = BoundAction(
            action_name="Create",
            surface=Surface.CLI,
            impl=my_impl,
            driver=driver,
        )

        result = asyncio.run(bound(name="hello"))
        assert result.success
        assert result.response_data == {"name": "hello"}


class TestKubeConfig:
    def test_defaults(self) -> None:
        config = KubeConfig()
        assert config.namespace is None
        assert config.context is None
        assert config.kubeconfig is None
        assert config.timeout == 60

    def test_custom(self) -> None:
        config = KubeConfig(
            namespace="test-ns",
            context="kind-test",
            kubeconfig="/tmp/kubeconfig",
            timeout=30,
        )
        assert config.namespace == "test-ns"
        assert config.context == "kind-test"


class TestResourceTracker:
    def test_track_and_list(self) -> None:
        t = ResourceTracker(run_id="test123")
        t.track("rollout", "my-rollout", "test-ns")
        t.track("service", "my-svc", "test-ns")
        assert len(t) == 2
        assert t.resources[0].kind == "rollout"
        assert t.resources[0].name == "my-rollout"
        assert t.resources[0].namespace == "test-ns"
        assert t.resources[0].ref == "rollout/my-rollout"

    def test_deduplication(self) -> None:
        t = ResourceTracker()
        t.track("rollout", "r1", "ns")
        t.track("rollout", "r1", "ns")
        assert len(t) == 1

    def test_reverse_order(self) -> None:
        t = ResourceTracker()
        t.track("namespace", "test-ns")
        t.track("rollout", "r1", "test-ns")
        t.track("rollout", "r2", "test-ns")
        rev = t.resources_reversed
        assert rev[0].name == "r2"
        assert rev[1].name == "r1"
        assert rev[2].name == "test-ns"

    def test_label(self) -> None:
        t = ResourceTracker(run_id="abc123")
        assert t.label == "spectral.io/run=abc123"
        assert t.label_selector == "spectral.io/run=abc123"

    def test_clear(self) -> None:
        t = ResourceTracker()
        t.track("rollout", "r1")
        assert len(t) == 1
        t.clear()
        assert len(t) == 0
        # Can re-add after clear
        t.track("rollout", "r1")
        assert len(t) == 1

    def test_save_and_load(self, tmp_path) -> None:
        t = ResourceTracker(run_id="save-test")
        t.track("namespace", "test-ns")
        t.track("rollout", "r1", "test-ns")
        t.track("secret", "s1", "test-ns")

        manifest = tmp_path / "resources.json"
        t.save(manifest)

        loaded = ResourceTracker.load(manifest)
        assert loaded.run_id == "save-test"
        assert len(loaded) == 3
        assert loaded.resources[0].kind == "namespace"
        assert loaded.resources[1].name == "r1"
        assert loaded.resources[2].namespace == "test-ns"
        assert loaded.label == "spectral.io/run=save-test"
