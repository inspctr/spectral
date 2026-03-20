"""Tests for the Hypothesis RuleBasedStateMachine builder.

These tests run model-only exploration (no stubs/drivers needed).
"""

from hypothesis import HealthCheck, settings as h_settings

from spectral.checker.parser import FizzParser
from spectral.driver.base import DriverRegistry
from spectral.explorer.builder import build_state_machine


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
        machine_cls.TestCase.settings = h_settings(
            max_examples=50,
            stateful_step_count=20,
            deadline=None,
            suppress_health_check=[HealthCheck.filter_too_much],
        )

        # Run via unittest — should pass
        import unittest

        suite = unittest.TestLoader().loadTestsFromTestCase(machine_cls.TestCase)
        runner = unittest.TextTestRunner(verbosity=0)
        result = runner.run(suite)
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
        machine_cls.TestCase.settings = h_settings(
            max_examples=100,
            stateful_step_count=10,
            deadline=None,
            suppress_health_check=[HealthCheck.filter_too_much],
        )

        import unittest

        suite = unittest.TestLoader().loadTestsFromTestCase(machine_cls.TestCase)
        runner = unittest.TextTestRunner(verbosity=0)
        result = runner.run(suite)
        # Should find the invariant violation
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
        machine_cls.TestCase.settings = h_settings(
            max_examples=50,
            stateful_step_count=15,
            deadline=None,
            suppress_health_check=[HealthCheck.filter_too_much],
        )

        import unittest

        suite = unittest.TestLoader().loadTestsFromTestCase(machine_cls.TestCase)
        runner = unittest.TextTestRunner(verbosity=0)
        result = runner.run(suite)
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
        machine_cls.TestCase.settings = h_settings(
            max_examples=50,
            stateful_step_count=15,
            deadline=None,
            suppress_health_check=[HealthCheck.filter_too_much],
        )

        import unittest

        suite = unittest.TestLoader().loadTestsFromTestCase(machine_cls.TestCase)
        runner = unittest.TextTestRunner(verbosity=0)
        result = runner.run(suite)
        assert result.wasSuccessful()
