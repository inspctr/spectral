"""Tests for distributed process support in the explorer (model + builder)."""

import unittest

from hypothesis import HealthCheck, settings as h_settings

from spectral.checker.parser import FizzParser
from spectral.core.config import FaultConfig
from spectral.driver.base import DriverRegistry
from spectral.explorer.builder import build_state_machine
from spectral.explorer.model import ChannelState, DistributedModelState


def _run_machine(machine_cls, max_examples=50, steps=20):
    """Helper to run a state machine and return the unittest result."""
    machine_cls.TestCase.settings = h_settings(
        max_examples=max_examples,
        stateful_step_count=steps,
        deadline=None,
        database=None,
        suppress_health_check=[HealthCheck.filter_too_much],
    )
    suite = unittest.TestLoader().loadTestsFromTestCase(machine_cls.TestCase)
    runner = unittest.TextTestRunner(verbosity=0)
    return runner.run(suite)


# =============================================================================
# ChannelState Tests
# =============================================================================


class TestChannelState:
    def test_send_and_receive(self) -> None:
        ch = ChannelState()
        ch.send("A", "B", {"data": 1})
        assert ch.can_receive("B")
        assert not ch.can_receive("A")
        options = ch.receive_options("B")
        assert len(options) == 1
        key, idx, msg = options[0]
        assert key == ("A", "B")
        assert msg == {"data": 1}
        ch.pop(key, idx)
        assert not ch.can_receive("B")

    def test_ordered_channel_fifo(self) -> None:
        ch = ChannelState(ordered=True)
        ch.send("A", "B", {"seq": 0})
        ch.send("A", "B", {"seq": 1})
        options = ch.receive_options("B")
        # Ordered: only index 0 available
        assert len(options) == 1
        assert options[0][2] == {"seq": 0}

    def test_unordered_channel_all_available(self) -> None:
        ch = ChannelState(ordered=False)
        ch.send("A", "B", {"seq": 0})
        ch.send("A", "B", {"seq": 1})
        options = ch.receive_options("B")
        assert len(options) == 2

    def test_all_empty(self) -> None:
        ch = ChannelState()
        assert ch.all_empty()
        ch.send("A", "B", "msg")
        assert not ch.all_empty()
        ch.pop(("A", "B"), 0)
        assert ch.all_empty()

    def test_deep_copy(self) -> None:
        ch = ChannelState()
        ch.send("A", "B", {"data": [1, 2]})
        copy = ch.deep_copy()
        copy.pop(("A", "B"), 0)
        # Original unaffected
        assert ch.can_receive("B")


# =============================================================================
# DistributedModelState Tests
# =============================================================================


SINGLETON_SPEC = """\
process Counter:
    var x: int = 0

    action Inc:
        if x < 3:
            x = x + 1

    action Dec:
        if x > 0:
            x = x - 1

    always assertion Bounded:
        return x <= 3
"""

CHANNEL_SPEC = """\
channel msgs

process A:
    var sent: int = 0

    action Send:
        send msgs -> "B" <- {"n": sent}
        sent = sent + 1

process B:
    var received: int = 0

    action Recv:
        receive m from msgs:
            received = received + 1

always assertion BNeverExceedsA:
    return B.received <= A.sent
"""

DYNAMIC_SPEC = """\
process Master:
    var workers: dict = {}

    action Spawn:
        any name in ["w-0", "w-1"]:
            if name not in workers:
                workers[name] = True
                create Worker(name)

process Worker(worker_id):
    var done: bool = False

    action Work:
        done = True
"""

DURABLE_SPEC = """\
process Node(node_id):
    durable var data: dict = {}
    var cache: dict = {}

    action Write:
        any key in ["k1", "k2"]:
            data[key] = "value"
            cache[key] = "cached"
"""


class TestDistributedModelState:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_initialize_singleton(self) -> None:
        spec = self.parser.parse(SINGLETON_SPEC)
        model = DistributedModelState(spec)
        model.initialize()
        assert "Counter" in model._processes
        assert model._processes["Counter"]["x"] == 0

    def test_apply_action_singleton(self) -> None:
        spec = self.parser.parse(SINGLETON_SPEC)
        model = DistributedModelState(spec)
        model.initialize()
        model.apply_action("Counter.Inc", {})
        assert model._processes["Counter"]["x"] == 1

    def test_invariant_pass(self) -> None:
        spec = self.parser.parse(SINGLETON_SPEC)
        model = DistributedModelState(spec)
        model.initialize()
        model.apply_action("Counter.Inc", {})
        assert model.check_invariants() is None

    def test_invariant_fail(self) -> None:
        spec = self.parser.parse(SINGLETON_SPEC)
        model = DistributedModelState(spec)
        model.initialize()
        # Manually corrupt state
        model._processes["Counter"]["x"] = 5
        assert model.check_invariants() == "Counter(Counter).Bounded"

    def test_channel_send_receive(self) -> None:
        spec = self.parser.parse(CHANNEL_SPEC)
        model = DistributedModelState(spec)
        model.initialize()

        # Send a message
        model.apply_action("A.Send", {})
        assert model._processes["A"]["sent"] == 1
        assert model._channels["msgs"].can_receive("B")

        # Receive it
        options = model._channels["msgs"].receive_options("B")
        assert len(options) == 1
        model.apply_action("B.Recv", {}, proc_id="B", recv_option=options[0])
        assert model._processes["B"]["received"] == 1
        assert not model._channels["msgs"].can_receive("B")

    def test_channel_invariant(self) -> None:
        spec = self.parser.parse(CHANNEL_SPEC)
        model = DistributedModelState(spec)
        model.initialize()
        model.apply_action("A.Send", {})
        options = model._channels["msgs"].receive_options("B")
        model.apply_action("B.Recv", {}, proc_id="B", recv_option=options[0])
        assert model.check_invariants() is None

    def test_dynamic_process_creation(self) -> None:
        spec = self.parser.parse(DYNAMIC_SPEC)
        model = DistributedModelState(spec)
        model.initialize()

        assert "Master" in model._processes
        assert len(model._processes) == 1

        model.apply_action("Master.Spawn", {"name": "w-0"})
        assert "w-0" in model._processes
        assert model._process_types["w-0"] == "Worker"
        assert model._processes["w-0"]["done"] is False

        model.apply_action("Worker.Work", {}, proc_id="w-0")
        assert model._processes["w-0"]["done"] is True

    def test_is_action_enabled(self) -> None:
        spec = self.parser.parse(SINGLETON_SPEC)
        model = DistributedModelState(spec)
        model.initialize()
        assert model.is_action_enabled("Counter.Inc", {})
        model._processes["Counter"]["x"] = 3
        assert not model.is_action_enabled("Counter.Inc", {})

    def test_receive_action_enabled(self) -> None:
        spec = self.parser.parse(CHANNEL_SPEC)
        model = DistributedModelState(spec)
        model.initialize()
        # No messages yet
        assert not model.is_action_enabled("B.Recv", {})
        # Send a message
        model.apply_action("A.Send", {})
        assert model.is_action_enabled("B.Recv", {})

    def test_quiescent(self) -> None:
        spec = self.parser.parse(CHANNEL_SPEC)
        model = DistributedModelState(spec)
        model.initialize()
        assert model.quiescent()
        model.apply_action("A.Send", {})
        assert not model.quiescent()

    def test_state_summary(self) -> None:
        spec = self.parser.parse(SINGLETON_SPEC)
        model = DistributedModelState(spec)
        model.initialize()
        state = model.state
        assert "process:Counter" in state
        assert state["process:Counter"]["x"] == 0


class TestDistributedFaults:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_crash_resets_non_durable(self) -> None:
        spec = self.parser.parse(DURABLE_SPEC)
        faults = FaultConfig(enabled=["crash", "restart"])
        model = DistributedModelState(spec, faults)
        model.initialize()
        # Create a node instance
        model._processes["n1"] = {"data": {}, "cache": {}}
        model._process_types["n1"] = "Node"

        # Write some data
        model.apply_action("Node.Write", {"key": "k1"}, proc_id="n1")
        assert model._processes["n1"]["data"] == {"k1": "value"}
        assert model._processes["n1"]["cache"] == {"k1": "cached"}

        # Crash: durable var preserved, cache reset
        model._apply_fault("Fault.Crash(n1)")
        assert model._processes["n1"]["data"] == {"k1": "value"}
        assert model._processes["n1"]["cache"] == {}
        assert "n1" in model._crashed

        # Restart
        model._apply_fault("Fault.Restart(n1)")
        assert "n1" not in model._crashed

    def test_partition_blocks_messages(self) -> None:
        spec = self.parser.parse(CHANNEL_SPEC)
        faults = FaultConfig(enabled=["partition"])
        model = DistributedModelState(spec, faults)
        model.initialize()

        # Partition A and B
        model._apply_fault("Fault.Partition(A,B)")
        assert model.is_partitioned("A", "B")

        # Send should not deliver (partitioned)
        model.apply_action("A.Send", {})
        assert model._processes["A"]["sent"] == 1
        assert not model._channels["msgs"].can_receive("B")

        # Heal
        model._apply_fault("Fault.Heal(A,B)")
        assert not model.is_partitioned("A", "B")

    def test_drop_removes_message(self) -> None:
        spec = self.parser.parse(CHANNEL_SPEC)
        faults = FaultConfig(enabled=["drop"], max_drops=2)
        model = DistributedModelState(spec, faults)
        model.initialize()

        model.apply_action("A.Send", {})
        assert model._channels["msgs"].can_receive("B")

        model._apply_fault("Fault.Drop(msgs,A->B)")
        assert not model._channels["msgs"].can_receive("B")
        assert model._drops_used == 1

    def test_fault_labels(self) -> None:
        spec = self.parser.parse(CHANNEL_SPEC)
        faults = FaultConfig(enabled=["drop", "partition", "crash", "restart"])
        model = DistributedModelState(spec, faults)
        model.initialize()

        labels = model.fault_labels()
        # No messages → no drop faults, but partition and crash available
        assert any("Partition" in l for l in labels)
        assert any("Crash" in l for l in labels)
        assert not any("Drop" in l for l in labels)
        assert not any("Restart" in l for l in labels)

        # Send a message → drop becomes available
        model.apply_action("A.Send", {})
        labels = model.fault_labels()
        assert any("Drop" in l for l in labels)


# =============================================================================
# Builder Tests (distributed)
# =============================================================================


class TestDistributedBuilder:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_singleton_model_only(self) -> None:
        spec = self.parser.parse(SINGLETON_SPEC)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=30, steps=10)
        assert result.wasSuccessful()

    def test_invariant_violation_found(self) -> None:
        source = """\
process Buggy:
    var x: int = 0

    action Inc:
        x = x + 1

    always assertion TooSmall:
        return x <= 3
"""
        spec = self.parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=50, steps=10)
        assert not result.wasSuccessful()

    def test_channel_flow(self) -> None:
        spec = self.parser.parse(CHANNEL_SPEC)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=50, steps=15)
        assert result.wasSuccessful()

    def test_dynamic_processes(self) -> None:
        spec = self.parser.parse(DYNAMIC_SPEC)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=30, steps=10)
        assert result.wasSuccessful()

    def test_with_faults(self) -> None:
        spec = self.parser.parse(CHANNEL_SPEC)
        registry = DriverRegistry()
        faults = FaultConfig(
            enabled=["drop", "partition"],
            max_drops=1,
            max_partitions=1,
        )
        machine_cls = build_state_machine(spec, registry, faults=faults)
        result = _run_machine(machine_cls, max_examples=30, steps=10)
        assert result.wasSuccessful()

    def test_quiescent_invariant(self) -> None:
        source = """\
channel msgs

process A:
    var sent: int = 0

    action Send:
        send msgs -> "B" <- {"n": sent}
        sent = sent + 1

process B:
    var received: int = 0

    action Recv:
        receive m from msgs:
            received = received + 1

always assertion QuiescentConsistency:
    if quiescent():
        return B.received == A.sent
    return True
"""
        spec = self.parser.parse(source)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=30, steps=10)
        assert result.wasSuccessful()

    def test_coverage_guided(self) -> None:
        spec = self.parser.parse(SINGLETON_SPEC)
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry, coverage_guided=True)
        result = _run_machine(machine_cls, max_examples=20, steps=8)
        assert result.wasSuccessful()
        assert machine_cls._spectral_coverage is not None


class TestDistributedBuilderFixtures:
    """Test with the fixture specs used by the checker tests."""

    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_ping_pong_fixture(self) -> None:
        import os
        fixtures = os.path.join(os.path.dirname(__file__), "../../fixtures/sample_specs")
        spec = self.parser.parse_file(os.path.join(fixtures, "distributed_ping_pong.fizz"))
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=30, steps=10)
        assert result.wasSuccessful()

    def test_hub_agent_fixture(self) -> None:
        import os
        fixtures = os.path.join(os.path.dirname(__file__), "../../fixtures/sample_specs")
        spec = self.parser.parse_file(os.path.join(fixtures, "distributed_hub_agent.fizz"))
        registry = DriverRegistry()
        machine_cls = build_state_machine(spec, registry)
        result = _run_machine(machine_cls, max_examples=30, steps=10)
        assert result.wasSuccessful()

    def test_hub_agent_with_faults(self) -> None:
        import os
        fixtures = os.path.join(os.path.dirname(__file__), "../../fixtures/sample_specs")
        spec = self.parser.parse_file(os.path.join(fixtures, "distributed_hub_agent.fizz"))
        registry = DriverRegistry()
        faults = FaultConfig(
            enabled=["crash", "restart"],
            max_crashes=1,
        )
        machine_cls = build_state_machine(spec, registry, faults=faults)
        result = _run_machine(machine_cls, max_examples=20, steps=8)
        assert result.wasSuccessful()
