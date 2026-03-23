"""Tests for the Hypothesis RuleBasedStateMachine builder.

These tests run model-only exploration (no stubs/drivers needed),
plus observation integration tests with mock drivers.
"""

import unittest

from hypothesis import HealthCheck, settings as h_settings

from spectral.checker.parser import FizzParser
from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver.base import DriverRegistry
from spectral.driver.decorators import action_impl, observe_impl
from spectral.explorer.builder import build_state_machine


def _run_machine(machine_cls, max_examples=50, steps=20):
    """Helper to run a state machine and return the unittest result."""
    machine_cls.TestCase.settings = h_settings(
        max_examples=max_examples,
        stateful_step_count=steps,
        deadline=None,
        database=None,  # Don't persist/replay across tests
        suppress_health_check=[HealthCheck.filter_too_much],
    )
    suite = unittest.TestLoader().loadTestsFromTestCase(machine_cls.TestCase)
    runner = unittest.TextTestRunner(verbosity=0)
    return runner.run(suite)


class TestBuilderCounter:
    """Test building and running a state machine from the counter spec."""

    def test_counter_model_only(self) -> None:
        parser = FizzParser()
        source = """\
action Init:
    x = 0

action Increment:
    if x < 10:
        x = x + 1

action Decrement:
    if x > 0:
        x = x - 1

atomic action Reset:
    x = 0

always assertion Bounded:
    return 0 <= x <= 10

always assertion NonNegative:
    return x >= 0
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls)
        assert result.wasSuccessful()

    def test_buggy_counter_finds_violation(self) -> None:
        parser = FizzParser()
        source = """\
action Init:
    x = 0

action Increment:
    x = x + 1

always assertion Bounded:
    return x <= 5
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=100, steps=10)
        assert not result.wasSuccessful()


class TestBuilderWithNondets:
    """Test that nondeterministic choices become Hypothesis strategies."""

    def test_nondets_explored(self) -> None:
        parser = FizzParser()
        source = """\
action Init:
    items = {}

action Create:
    any name in ["alpha", "beta", "gamma"]:
        if name not in items:
            items[name] = True

action Delete:
    any name in items:
        del items[name]

always assertion NoDuplicates:
    return True
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=50, steps=15)
        assert result.wasSuccessful()


class TestBuilderGuards:
    """Test that guards work as preconditions."""

    def test_guard_prevents_invalid_actions(self) -> None:
        parser = FizzParser()
        source = """\
action Init:
    items = {}

action Create:
    any name in ["a", "b"]:
        if name not in items:
            items[name] = {"status": "pending"}

action Activate:
    any name in items:
        if items[name]["status"] == "pending":
            items[name]["status"] = "active"

always assertion ValidStatus:
    valid = {"pending", "active"}
    return all(v["status"] in valid for v in items.values())
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=50, steps=15)
        assert result.wasSuccessful()


class TestBuilderUniqueDomains:
    """Test that unique() domains produce distinct names in exploration."""

    def test_unique_creates_multiple_items(self) -> None:
        parser = FizzParser()
        source = """\
action Init:
    items = {}

action Create:
    any name in unique("item"):
        if name not in items:
            items[name] = True

action Delete:
    any name in items:
        del items[name]

always assertion Valid:
    return True
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=50, steps=10)
        assert result.wasSuccessful()

    def test_unique_unbounded_growth(self) -> None:
        """With unique(), the item count can exceed any fixed pool size."""
        parser = FizzParser()
        source = """\
action Init:
    items = {}

action Create:
    any name in unique("item"):
        if name not in items:
            items[name] = True

always assertion AtMostThree:
    return len(items) <= 3
"""
        spec = parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        # With enough steps, unique() should generate >3 distinct names
        result = _run_machine(machine_cls, max_examples=100, steps=10)
        assert not result.wasSuccessful()


class TestBuilderObservation:
    """Test that observe clauses trigger observer stubs and detect mismatches."""

    def _make_mock_driver(self):
        class MockDriver:
            async def setup(self):
                pass
            async def teardown(self):
                pass
            async def execute(self, action, **params):
                return ActionResult(success=True, surface=Surface.CLI)
            async def observe(self, resource):
                pass
        return MockDriver()

    def test_observation_passes_when_state_matches(self) -> None:
        """Observer returns values matching model state — should pass."""
        parser = FizzParser()
        source = """\
x = 0

observable:
    x

action Init:
    x = 0

action SetX:
    any val in [1, 2, 3]:
        x = val
        observe x within 5s
"""
        spec = parser.parse(source)

        # Track what the stub sets so observer can return it
        observed_values = {"x": 0}

        @action_impl("SetX", Surface.CLI)
        async def set_x_stub(driver, val: int) -> ActionResult:
            observed_values["x"] = val
            return ActionResult(success=True, surface=Surface.CLI)

        @observe_impl("__parent__", Surface.CLI)
        async def observe_parent(driver) -> dict:
            return {"x": observed_values["x"]}

        registry = DriverRegistry()
        driver = self._make_mock_driver()
        registry.register_driver(Surface.CLI, driver)
        registry.register("SetX", Surface.CLI, set_x_stub)
        registry.register_observer("__parent__", Surface.CLI, observe_parent)

        machine_cls = build_state_machine(spec, registry, surfaces=[Surface.CLI])
        result = _run_machine(machine_cls, max_examples=20, steps=5)
        assert result.wasSuccessful()

    def test_observation_fails_on_mismatch(self) -> None:
        """Observer returns wrong values — should fail."""
        parser = FizzParser()
        source = """\
x = 0

observable:
    x

action Init:
    x = 0

action SetX:
    any val in [1, 2, 3]:
        x = val
        observe x within 1s
"""
        spec = parser.parse(source)

        @action_impl("SetX", Surface.CLI)
        async def set_x_stub(driver, val: int) -> ActionResult:
            return ActionResult(success=True, surface=Surface.CLI)

        @observe_impl("__parent__", Surface.CLI)
        async def observe_parent(driver) -> dict:
            return {"x": 999}  # Always wrong

        registry = DriverRegistry()
        driver = self._make_mock_driver()
        registry.register_driver(Surface.CLI, driver)
        registry.register("SetX", Surface.CLI, set_x_stub)
        registry.register_observer("__parent__", Surface.CLI, observe_parent)

        machine_cls = build_state_machine(spec, registry, surfaces=[Surface.CLI])
        result = _run_machine(machine_cls, max_examples=10, steps=3)
        assert not result.wasSuccessful()

    def test_no_observer_registered_skips_observation(self) -> None:
        """If no observer is registered, observation is silently skipped."""
        parser = FizzParser()
        source = """\
x = 0

observable:
    x

action Init:
    x = 0

action SetX:
    any val in [1, 2, 3]:
        x = val
        observe x within 5s
"""
        spec = parser.parse(source)
        registry = DriverRegistry()

        # No observer registered — model-only mode
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=20, steps=5)
        assert result.wasSuccessful()

    def test_observer_returns_extra_keys_ignored(self) -> None:
        """Observer can return keys not in observe clause — they're ignored."""
        parser = FizzParser()
        source = """\
x = 0
y = 0

observable:
    x

action Init:
    x = 0
    y = 0

action SetX:
    any val in [1, 2, 3]:
        x = val
        observe x within 5s
"""
        spec = parser.parse(source)

        observed_values = {"x": 0}

        @action_impl("SetX", Surface.CLI)
        async def set_x_stub(driver, val: int) -> ActionResult:
            observed_values["x"] = val
            return ActionResult(success=True, surface=Surface.CLI)

        @observe_impl("__parent__", Surface.CLI)
        async def observe_parent(driver) -> dict:
            return {"x": observed_values["x"], "y": 999, "extra_key": "ignored"}

        registry = DriverRegistry()
        driver = self._make_mock_driver()
        registry.register_driver(Surface.CLI, driver)
        registry.register("SetX", Surface.CLI, set_x_stub)
        registry.register_observer("__parent__", Surface.CLI, observe_parent)

        machine_cls = build_state_machine(spec, registry, surfaces=[Surface.CLI])
        result = _run_machine(machine_cls, max_examples=20, steps=5)
        assert result.wasSuccessful()


class TestNestedSubModels:
    """Test builder with nested sub-models (parent → child → grandchild)."""

    def test_nested_model_only(self) -> None:
        """Three-level nesting runs without errors in model-only mode."""
        from spectral.explorer.builder import SubModelSpec

        parser = FizzParser()

        root_spec = parser.parse("""\
action Init:
    containers = {}

action CreateContainer:
    any cid in ["c1", "c2"]:
        if cid not in containers:
            containers[cid] = {"status": "ready"}

action DeleteContainer:
    any cid in containers:
        del containers[cid]
""")

        mid_spec = parser.parse("""\
action Init:
    items = {}

action AddItem:
    any iid in ["i1", "i2"]:
        if iid not in items:
            items[iid] = {"ready": True}

action RemoveItem:
    any iid in items:
        del items[iid]

always assertion ItemsAreDict:
    return isinstance(items, dict)
""")

        leaf_spec = parser.parse("""\
action Init:
    tags = set()

action Tag:
    any t in ["a", "b"]:
        tags = tags | {t}

action Untag:
    any t in tags:
        tags = tags - {t}

always assertion TagsAreSet:
    return isinstance(tags, set)
""")

        sub_models = [
            SubModelSpec(
                name="container",
                spec=mid_spec,
                created_by="CreateContainer",
                destroyed_by="DeleteContainer",
                instance_var="cid",
                children=[
                    SubModelSpec(
                        name="leaf",
                        spec=leaf_spec,
                        created_by="AddItem",
                        destroyed_by="RemoveItem",
                        instance_var="iid",
                    ),
                ],
            ),
        ]

        registry = DriverRegistry()
        machine_cls = build_state_machine(root_spec, registry, sub_models=sub_models)
        result = _run_machine(machine_cls, max_examples=30, steps=10)
        assert result.wasSuccessful()
