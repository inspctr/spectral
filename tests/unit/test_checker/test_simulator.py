"""Tests for the concrete simulator."""

import os

import pytest

from spectral.checker.parser import FizzParser
from spectral.checker.simulator import Simulator
from spectral.core.config import CheckerConfig

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "../../fixtures/sample_specs")


class TestSimulatorCounter:
    """Test simulation of the counter spec."""

    def setup_method(self) -> None:
        self.parser = FizzParser()
        self.simulator = Simulator(CheckerConfig(bound=15))

    def test_counter_all_invariants_hold(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        result = self.simulator.simulate(spec)
        assert result.verification.valid
        assert result.states_explored > 0

    def test_counter_all_actions_reachable(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        result = self.simulator.simulate(spec)
        assert result.verification.unreachable_actions == []
        assert "Increment" in result.actions_fired
        assert "Decrement" in result.actions_fired
        assert "Reset" in result.actions_fired

    def test_counter_no_deadlocks(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        result = self.simulator.simulate(spec)
        assert result.verification.deadlock_states == []

    def test_counter_state_space(self) -> None:
        """Counter has 11 states (x=0..10), all should be explored."""
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "counter.fizz"))
        result = self.simulator.simulate(spec)
        # At minimum we should explore all 11 distinct states
        assert result.states_explored >= 11


class TestSimulatorK8sOperator:
    """Test simulation of the Kubernetes operator spec."""

    def setup_method(self) -> None:
        self.parser = FizzParser()
        # Use a moderate bound — the state space is larger
        self.simulator = Simulator(CheckerConfig(bound=5))

    def test_k8s_operator_invariants_hold(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "k8s_operator.fizz"))
        result = self.simulator.simulate(spec)
        assert result.verification.valid

    def test_k8s_operator_actions_reachable(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "k8s_operator.fizz"))
        result = self.simulator.simulate(spec)
        assert "CreateCluster" in result.actions_fired
        assert "DeleteCluster" in result.actions_fired
        assert "ReconcileLoop" in result.actions_fired
        assert "ScaleCluster" in result.actions_fired

    def test_k8s_operator_explores_states(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "k8s_operator.fizz"))
        result = self.simulator.simulate(spec)
        assert result.states_explored > 1


class TestSimulatorInvariantViolation:
    """Test that the simulator catches invariant violations."""

    def setup_method(self) -> None:
        self.parser = FizzParser()
        self.simulator = Simulator(CheckerConfig(bound=10))

    def test_detects_violation(self) -> None:
        source = """\
action Init:
    x = 0

action Overshoot:
    x = x + 5

always assertion Bounded:
    return x <= 10
"""
        spec = self.parser.parse(source)
        result = self.simulator.simulate(spec)
        assert not result.verification.valid
        assert len(result.verification.counterexamples) == 1
        ce = result.verification.counterexamples[0]
        assert ce.violated_invariant == "Bounded"
        assert len(ce.steps) > 0

    def test_detects_init_violation(self) -> None:
        source = """\
action Init:
    x = -1

always assertion NonNegative:
    return x >= 0
"""
        spec = self.parser.parse(source)
        result = self.simulator.simulate(spec)
        assert not result.verification.valid
        ce = result.verification.counterexamples[0]
        assert ce.violated_invariant == "NonNegative"
        # Violation at init — no steps needed
        assert len(ce.steps) == 0

    def test_multi_step_violation(self) -> None:
        """Violation requires multiple steps to reach."""
        source = """\
action Init:
    x = 0

action Step:
    if x < 3:
        x = x + 1

always assertion NotThree:
    return x != 3
"""
        spec = self.parser.parse(source)
        result = self.simulator.simulate(spec)
        assert not result.verification.valid
        ce = result.verification.counterexamples[0]
        assert ce.violated_invariant == "NotThree"
        assert len(ce.steps) == 3  # Three increments to reach x=3

    def test_violation_with_nondets(self) -> None:
        """Violation that only happens with specific nondeterministic choice."""
        source = """\
action Init:
    x = 0

action Choose:
    any val in [1, 5, 100]:
        x = val

always assertion Small:
    return x < 50
"""
        spec = self.parser.parse(source)
        result = self.simulator.simulate(spec)
        assert not result.verification.valid
        ce = result.verification.counterexamples[0]
        assert ce.violated_invariant == "Small"
        # Should find the choice val=100
        assert any(
            step.nondet_choices.get("val") == 100
            for step in ce.steps
        )


class TestSimulatorReachability:
    """Test reachability detection."""

    def setup_method(self) -> None:
        self.parser = FizzParser()
        self.simulator = Simulator(CheckerConfig(bound=10))

    def test_unreachable_action(self) -> None:
        source = """\
action Init:
    x = 0

action Reachable:
    x = x + 1

action Unreachable:
    if x > 100:
        x = 0

always assertion Bounded:
    return x <= 10
"""
        spec = self.parser.parse(source)
        # With bound=10, x can reach at most 10, so Unreachable's guard is never true
        result = self.simulator.simulate(spec)
        # Note: the spec will actually violate Bounded at x=11 (no guard on Reachable)
        # Let's fix the spec to have a guard
        source2 = """\
action Init:
    x = 0

action Reachable:
    if x < 10:
        x = x + 1

action Unreachable:
    if x > 100:
        x = 0

always assertion Bounded:
    return x <= 10
"""
        spec2 = self.parser.parse(source2)
        result2 = self.simulator.simulate(spec2)
        assert result2.verification.valid
        assert "Unreachable" in result2.verification.unreachable_actions


class TestSimulatorDeadlock:
    """Test deadlock detection."""

    def setup_method(self) -> None:
        self.parser = FizzParser()
        self.simulator = Simulator(CheckerConfig(bound=10))

    def test_detects_deadlock(self) -> None:
        source = """\
action Init:
    x = 0

action StepUp:
    if x < 3:
        x = x + 1

always assertion NonNegative:
    return x >= 0
"""
        spec = self.parser.parse(source)
        result = self.simulator.simulate(spec)
        assert result.verification.valid
        # At x=3, no action is enabled → deadlock
        assert len(result.verification.deadlock_states) > 0
        # The deadlock state should be x=3
        assert any(s.get("x") == 3 for s in result.verification.deadlock_states)

    def test_no_deadlock_with_reset(self) -> None:
        source = """\
action Init:
    x = 0

action StepUp:
    if x < 3:
        x = x + 1

action Reset:
    x = 0

always assertion NonNegative:
    return x >= 0
"""
        spec = self.parser.parse(source)
        result = self.simulator.simulate(spec)
        assert result.verification.valid
        assert result.verification.deadlock_states == []


class TestSimulatorBound:
    """Test that the bound parameter works correctly."""

    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_shallow_bound_misses_deep_violation(self) -> None:
        source = """\
action Init:
    x = 0

action Step:
    if x < 10:
        x = x + 1

always assertion NotTen:
    return x != 10
"""
        spec = self.parser.parse(source)
        # Bound of 5 shouldn't reach x=10
        shallow = Simulator(CheckerConfig(bound=5))
        result = shallow.simulate(spec)
        assert result.verification.valid

        # Bound of 15 should reach x=10
        deep = Simulator(CheckerConfig(bound=15))
        result = deep.simulate(spec)
        assert not result.verification.valid


class TestSimulatorUniqueDomains:
    """Test simulation with unique() domains."""

    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_unique_domain_substitutes_pool(self) -> None:
        source = """\
action Init:
    items = {}

action AddItem:
    any name in unique("item"):
        if name not in items:
            items[name] = True

always assertion NotEmpty:
    return True
"""
        spec = self.parser.parse(source)
        sim = Simulator(CheckerConfig(bound=4, unique_pool_size=3))
        result = sim.simulate(spec)
        assert result.verification.valid
        # Should fire AddItem with pool names
        assert "AddItem" in result.actions_fired

    def test_unique_pool_size_configurable(self) -> None:
        source = """\
action Init:
    items = {}

action AddItem:
    any name in unique("item"):
        if name not in items:
            items[name] = True

always assertion AtMostTwo:
    return len(items) <= 2
"""
        spec = self.parser.parse(source)
        # Pool=2 → max 2 items → invariant holds
        sim2 = Simulator(CheckerConfig(bound=5, unique_pool_size=2))
        result2 = sim2.simulate(spec)
        assert result2.verification.valid

        # Pool=3 → can reach 3 items → violates invariant
        sim3 = Simulator(CheckerConfig(bound=5, unique_pool_size=3))
        result3 = sim3.simulate(spec)
        assert not result3.verification.valid
        assert result3.verification.counterexamples[0].violated_invariant == "AtMostTwo"

    def test_unique_prefix_in_pool_names(self) -> None:
        source = """\
action Init:
    items = {}

action AddItem:
    any name in unique("app"):
        if name not in items:
            items[name] = True

always assertion HasPrefix:
    return all(k.startswith("app-") for k in items)
"""
        spec = self.parser.parse(source)
        sim = Simulator(CheckerConfig(bound=3, unique_pool_size=3))
        result = sim.simulate(spec)
        assert result.verification.valid


class TestSimulatorGitOpsOperator:
    """Test simulation of the GitOps operator spec."""

    def setup_method(self) -> None:
        self.parser = FizzParser()
        # Shallow bound — state space is large with many nondets
        self.simulator = Simulator(CheckerConfig(bound=3))

    def test_gitops_operator_invariants_hold(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "gitops_operator.fizz"))
        result = self.simulator.simulate(spec)
        assert result.verification.valid

    def test_gitops_operator_core_actions_reachable(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "gitops_operator.fizz"))
        result = self.simulator.simulate(spec)
        # These actions should fire within 3 steps
        assert "OperatorReconcile" in result.actions_fired
        assert "CreateArgoCD" in result.actions_fired
        assert "CreateApplication" in result.actions_fired
        assert "SyncApplication" in result.actions_fired

    def test_gitops_operator_explores_states(self) -> None:
        spec = self.parser.parse_file(os.path.join(FIXTURES_DIR, "gitops_operator.fizz"))
        result = self.simulator.simulate(spec)
        assert result.states_explored > 100
