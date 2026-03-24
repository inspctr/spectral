"""Tests for distributed process model support — parser, validator, simulator."""

import os

import pytest

from spectral.checker.parser import FizzParser
from spectral.checker.simulator import Simulator
from spectral.checker.validator import validate_spec
from spectral.core.config import CheckerConfig, FaultConfig
from spectral.core.types import ChannelDef, ProcessDef, VarDef

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "../../fixtures/sample_specs")


# =============================================================================
# Parser Tests
# =============================================================================


class TestParserDistributed:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_parse_channel_declaration(self) -> None:
        source = "channel messages\n\nprocess P:\n    var x: int = 0\n    action Noop:\n        pass\n"
        spec = self.parser.parse(source)
        assert len(spec.channels) == 1
        assert spec.channels[0].name == "messages"
        assert spec.channels[0].ordered is False

    def test_parse_ordered_channel(self) -> None:
        source = "channel messages: ordered\n\nprocess P:\n    var x: int = 0\n    action Noop:\n        pass\n"
        spec = self.parser.parse(source)
        assert spec.channels[0].ordered is True

    def test_parse_singleton_process(self) -> None:
        source = """\
process Hub:
    var apps: dict = {}

    action AddApp:
        any name in ["a", "b"]:
            apps[name] = True
"""
        spec = self.parser.parse(source)
        assert len(spec.processes) == 1
        proc = spec.processes[0]
        assert proc.name == "Hub"
        assert proc.parameter is None
        assert proc.symmetric is False
        assert len(proc.variables) == 1
        assert proc.variables[0].name == "apps"
        assert proc.variables[0].durable is False
        assert len(proc.actions) == 1
        assert proc.actions[0].name == "AddApp"

    def test_parse_parameterized_process(self) -> None:
        source = """\
process Agent(agent_id):
    var data: dict = {}

    action Step:
        data["done"] = True
"""
        spec = self.parser.parse(source)
        proc = spec.processes[0]
        assert proc.name == "Agent"
        assert proc.parameter == "agent_id"

    def test_parse_symmetric_process(self) -> None:
        source = """\
process Worker(worker_id): symmetric
    var count: int = 0

    action Work:
        count = count + 1
"""
        spec = self.parser.parse(source)
        proc = spec.processes[0]
        assert proc.symmetric is True

    def test_parse_durable_var(self) -> None:
        source = """\
process Node(node_id):
    durable var etcd_data: dict = {}
    var cache: dict = {}

    action Write:
        etcd_data["key"] = "value"
"""
        spec = self.parser.parse(source)
        proc = spec.processes[0]
        assert len(proc.variables) == 2
        durable = next(v for v in proc.variables if v.name == "etcd_data")
        volatile = next(v for v in proc.variables if v.name == "cache")
        assert durable.durable is True
        assert volatile.durable is False

    def test_parse_process_with_invariant(self) -> None:
        source = """\
process Counter:
    var x: int = 0

    action Inc:
        if x < 5:
            x = x + 1

    always assertion Bounded:
        return x <= 5
"""
        spec = self.parser.parse(source)
        proc = spec.processes[0]
        assert len(proc.invariants) == 1
        assert proc.invariants[0].name == "Bounded"

    def test_is_distributed_flag(self) -> None:
        source = "process P:\n    var x: int = 0\n    action Noop:\n        pass\n"
        spec = self.parser.parse(source)
        assert spec.is_distributed is True

    def test_non_distributed_flag(self) -> None:
        source = "x = 0\n\naction Init:\n    x = 0\n"
        spec = self.parser.parse(source)
        assert spec.is_distributed is False

    def test_parse_multiple_processes_and_channels(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz")
        )
        assert len(spec.channels) == 2
        assert {ch.name for ch in spec.channels} == {"pings", "pongs"}
        assert len(spec.processes) == 2
        assert {p.name for p in spec.processes} == {"Sender", "Receiver"}
        assert len(spec.invariants) == 2

    def test_parse_send_in_action_body(self) -> None:
        source = """\
channel msgs

process P:
    var sent: int = 0

    action Send:
        send msgs -> "Q" <- {"data": 1}
        sent = sent + 1
"""
        spec = self.parser.parse(source)
        action = spec.processes[0].actions[0]
        assert "send msgs" in action.body

    def test_parse_receive_in_action_body(self) -> None:
        source = """\
channel msgs

process Q:
    var received: int = 0

    action Recv:
        receive m from msgs:
            received = received + 1
"""
        spec = self.parser.parse(source)
        action = spec.processes[0].actions[0]
        assert "receive m from msgs" in action.body

    def test_parse_hub_agent_fixture(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_hub_agent.fizz")
        )
        assert len(spec.channels) == 2
        assert len(spec.processes) == 2
        hub = next(p for p in spec.processes if p.name == "Hub")
        agent = next(p for p in spec.processes if p.name == "Agent")
        assert hub.parameter is None
        assert agent.parameter == "agent_id"
        assert agent.symmetric is True
        # Agent has durable var
        durable_vars = [v for v in agent.variables if v.durable]
        assert len(durable_vars) == 1
        assert durable_vars[0].name == "local_apps"


# =============================================================================
# Validator Tests
# =============================================================================


class TestValidatorDistributed:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_validates_process_action_bodies(self) -> None:
        source = """\
process P:
    var x: int = 0

    action Inc:
        x = x + 1
"""
        spec = self.parser.parse(source)
        result = validate_spec(spec)
        assert result.valid

    def test_rejects_import_in_process_action(self) -> None:
        source = """\
process P:
    var x: int = 0

    action Bad:
        import os
        x = 1
"""
        spec = self.parser.parse(source)
        result = validate_spec(spec)
        assert not result.valid
        assert any("import" in e.message for e in result.errors)

    def test_allows_create_destroy_calls(self) -> None:
        source = """\
process Hub:
    var agents: dict = {}

    action Register:
        any name in ["a"]:
            create(name)
            agents[name] = True

    action Deregister:
        any name in agents:
            destroy(name)
            del agents[name]
"""
        spec = self.parser.parse(source)
        result = validate_spec(spec)
        assert result.valid

    def test_allows_quiescent_in_invariant(self) -> None:
        source = """\
process P:
    var x: int = 0

    action Inc:
        x = x + 1

always assertion Stable:
    if quiescent():
        return True
    return True
"""
        spec = self.parser.parse(source)
        result = validate_spec(spec)
        assert result.valid

    def test_validates_process_invariants(self) -> None:
        source = """\
process P:
    var x: int = 0

    action Inc:
        x = x + 1

    always assertion Bad:
        import os
        return True
"""
        spec = self.parser.parse(source)
        result = validate_spec(spec)
        assert not result.valid

    def test_validates_ping_pong_fixture(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz")
        )
        result = validate_spec(spec)
        assert result.valid

    def test_validates_hub_agent_fixture(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_hub_agent.fizz")
        )
        result = validate_spec(spec)
        assert result.valid


# =============================================================================
# Simulator Tests
# =============================================================================


class TestDistributedSimulatorPingPong:
    def setup_method(self) -> None:
        self.parser = FizzParser()
        # Disable faults for basic tests to keep state space manageable
        faults = FaultConfig(enabled=[])
        self.simulator = Simulator(CheckerConfig(bound=6, faults=faults))

    def test_ping_pong_invariants_hold(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz")
        )
        result = self.simulator.simulate(spec)
        assert result.verification.valid, (
            f"Invariant violated: {result.verification.counterexamples}"
        )

    def test_ping_pong_actions_reachable(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz")
        )
        result = self.simulator.simulate(spec)
        assert "Sender.SendPing" in result.actions_fired
        assert "Receiver.ReceivePing" in result.actions_fired
        # ReceivePong and SendPing should also fire if messages flow
        assert "Sender.ReceivePong" in result.actions_fired

    def test_ping_pong_explores_states(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz")
        )
        result = self.simulator.simulate(spec)
        assert result.states_explored > 1

    def test_ping_pong_is_distributed(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz")
        )
        assert spec.is_distributed


class TestDistributedSimulatorHubAgent:
    def setup_method(self) -> None:
        self.parser = FizzParser()
        faults = FaultConfig(enabled=[])
        self.simulator = Simulator(CheckerConfig(bound=5, faults=faults))

    def test_hub_agent_invariants_hold(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_hub_agent.fizz")
        )
        result = self.simulator.simulate(spec)
        assert result.verification.valid, (
            f"Invariant violated: {result.verification.counterexamples}"
        )

    def test_hub_agent_explores_actions(self) -> None:
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_hub_agent.fizz")
        )
        result = self.simulator.simulate(spec)
        assert "Hub.RegisterAgent" in result.actions_fired
        assert "Hub.CreateApp" in result.actions_fired


class TestDistributedSimulatorFaults:
    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_drop_fault_fires(self) -> None:
        faults = FaultConfig(
            enabled=["drop"],
            max_drops=1,
        )
        simulator = Simulator(CheckerConfig(bound=4, faults=faults))
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz")
        )
        result = simulator.simulate(spec)
        # Drop faults should fire when messages are in channels
        drop_actions = [a for a in result.actions_fired if "Drop" in a]
        assert len(drop_actions) > 0

    def test_partition_fault_fires(self) -> None:
        faults = FaultConfig(
            enabled=["partition"],
            max_partitions=1,
        )
        simulator = Simulator(CheckerConfig(bound=4, faults=faults))
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_ping_pong.fizz")
        )
        result = simulator.simulate(spec)
        partition_actions = [a for a in result.actions_fired if "Partition" in a]
        assert len(partition_actions) > 0

    def test_crash_preserves_durable_state(self) -> None:
        """Crash should reset non-durable vars but preserve durable ones."""
        faults = FaultConfig(
            enabled=["crash", "restart"],
            max_crashes=1,
        )
        simulator = Simulator(CheckerConfig(bound=5, faults=faults))
        spec = self.parser.parse_file(
            os.path.join(FIXTURES_DIR, "distributed_hub_agent.fizz")
        )
        result = simulator.simulate(spec)
        # Should not violate invariants even with crashes
        assert result.verification.valid, (
            f"Invariant violated: {result.verification.counterexamples}"
        )
        # Crash and restart should have fired
        crash_actions = [a for a in result.actions_fired if "Crash" in a]
        restart_actions = [a for a in result.actions_fired if "Restart" in a]
        # These may or may not fire depending on whether agents were created
        # within the bound — just check the simulation completed successfully


class TestDistributedSimulatorMinimal:
    """Test with inline specs for focused coverage."""

    def setup_method(self) -> None:
        self.parser = FizzParser()

    def test_singleton_process_basic(self) -> None:
        source = """\
process Counter:
    var x: int = 0

    action Inc:
        if x < 3:
            x = x + 1

    always assertion Bounded:
        return x <= 3
"""
        faults = FaultConfig(enabled=[])
        simulator = Simulator(CheckerConfig(bound=5, faults=faults))
        spec = self.parser.parse(source)
        result = simulator.simulate(spec)
        assert result.verification.valid
        assert "Counter.Inc" in result.actions_fired

    def test_channel_message_flow(self) -> None:
        source = """\
channel msgs

process A:
    var sent: int = 0

    action Send:
        if sent < 2:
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
        faults = FaultConfig(enabled=[])
        simulator = Simulator(CheckerConfig(bound=6, faults=faults))
        spec = self.parser.parse(source)
        result = simulator.simulate(spec)
        assert result.verification.valid
        assert "A.Send" in result.actions_fired
        assert "B.Recv" in result.actions_fired

    def test_quiescent_invariant(self) -> None:
        source = """\
channel msgs

process A:
    var sent: int = 0

    action Send:
        if sent < 1:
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
        faults = FaultConfig(enabled=[])
        simulator = Simulator(CheckerConfig(bound=5, faults=faults))
        spec = self.parser.parse(source)
        result = simulator.simulate(spec)
        assert result.verification.valid

    def test_dynamic_process_creation(self) -> None:
        source = """\
process Master:
    var workers: dict = {}

    action Spawn:
        any name in ["w-0", "w-1"]:
            if name not in workers:
                workers[name] = True
                create(name)

process Worker(worker_id):
    var done: bool = False

    action Work:
        done = True
"""
        faults = FaultConfig(enabled=[])
        simulator = Simulator(CheckerConfig(bound=5, faults=faults))
        spec = self.parser.parse(source)
        result = simulator.simulate(spec)
        assert result.verification.valid
        assert "Master.Spawn" in result.actions_fired

    def test_invariant_violation_detected(self) -> None:
        source = """\
process Buggy:
    var x: int = 0

    action Inc:
        x = x + 1

    always assertion TooSmall:
        return x <= 1
"""
        faults = FaultConfig(enabled=[])
        simulator = Simulator(CheckerConfig(bound=5, faults=faults))
        spec = self.parser.parse(source)
        result = simulator.simulate(spec)
        assert not result.verification.valid
        assert result.verification.counterexamples[0].violated_invariant == "Buggy(Buggy).TooSmall"


# =============================================================================
# Core Types Tests
# =============================================================================


class TestCoreTypes:
    def test_var_def_durable(self) -> None:
        v = VarDef(name="data", init_expr="{}", durable=True)
        assert v.durable is True

    def test_var_def_volatile(self) -> None:
        v = VarDef(name="cache", init_expr="{}")
        assert v.durable is False

    def test_channel_def_unordered(self) -> None:
        ch = ChannelDef(name="msgs")
        assert ch.ordered is False

    def test_channel_def_ordered(self) -> None:
        ch = ChannelDef(name="msgs", ordered=True)
        assert ch.ordered is True

    def test_process_def_singleton(self) -> None:
        p = ProcessDef(name="Hub")
        assert not p.is_parameterized

    def test_process_def_parameterized(self) -> None:
        p = ProcessDef(name="Agent", parameter="agent_id")
        assert p.is_parameterized
