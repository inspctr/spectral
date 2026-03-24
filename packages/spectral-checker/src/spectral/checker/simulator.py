"""Concrete simulator — executes .fizz specs by direct Python evaluation.

Performs bounded state exploration via BFS over concrete states, executing action
bodies with exec() and checking invariants after each step. Tracks which actions
fired (reachability) and whether any state has no enabled actions (deadlock).
"""

from __future__ import annotations

import copy
import itertools
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from spectral.core.config import CheckerConfig
from spectral.core.results import (
    CounterexampleTrace,
    TraceStep,
    VerificationResult,
)
from spectral.core.types import (
    ActionDef,
    ChannelDef,
    FizzSpec,
    NondetChoice,
    ProcessDef,
    VarDef,
)


@dataclass(frozen=True)
class _FrozenState:
    """Hashable representation of a state dict for visited-set tracking."""
    data: tuple[tuple[str, Any], ...]

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> _FrozenState:
        return cls(data=tuple(sorted((k, _freeze(v)) for k, v in d.items())))

    def to_dict(self) -> dict[str, Any]:
        return {k: _thaw(v) for k, v in self.data}


def _freeze(v: Any) -> Any:
    """Recursively convert mutable containers to hashable equivalents."""
    if isinstance(v, dict):
        return tuple(sorted((k, _freeze(val)) for k, val in v.items()))
    if isinstance(v, (list, tuple)):
        return tuple(_freeze(x) for x in v)
    if isinstance(v, set):
        return frozenset(_freeze(x) for x in v)
    return v


def _thaw(v: Any) -> Any:
    """Reverse of _freeze — convert back to mutable containers."""
    if isinstance(v, tuple):
        # Distinguish between frozen dicts (tuple of pairs) and frozen lists
        if v and isinstance(v[0], tuple) and len(v[0]) == 2:
            # Could be a frozen dict — try to reconstruct
            try:
                return {k: _thaw(val) for k, val in v}
            except (ValueError, TypeError):
                return [_thaw(x) for x in v]
        return [_thaw(x) for x in v]
    if isinstance(v, frozenset):
        return {_thaw(x) for x in v}
    return v


@dataclass
class _TraceEntry:
    """A step in the exploration trace (for counterexample reconstruction)."""
    action: str
    nondet_choices: dict[str, Any]
    state_after: dict[str, Any]


@dataclass
class SimulationResult:
    """Full result of a simulation run."""
    verification: VerificationResult
    states_explored: int = 0
    max_depth_reached: int = 0
    actions_fired: set[str] = field(default_factory=set)


class Simulator:
    """Concrete state explorer for .fizz specs.

    Performs BFS from the initial state, applying all possible action + nondet
    combinations at each step, checking invariants, and tracking reachability.
    """

    def __init__(self, config: CheckerConfig | None = None) -> None:
        self.config = config or CheckerConfig()

    def simulate(self, spec: FizzSpec) -> SimulationResult:
        """Run bounded concrete simulation and return results."""
        if spec.is_distributed:
            return DistributedSimulator(self.config).simulate(spec)

        # Evaluate initial state
        init_state = self._eval_init(spec)

        # Check invariants on initial state
        violation = self._check_invariants(spec, init_state)
        if violation is not None:
            return SimulationResult(
                verification=VerificationResult(
                    valid=False,
                    counterexamples=[CounterexampleTrace(
                        steps=[],
                        violated_invariant=violation,
                        final_state=dict(init_state),
                    )],
                ),
                states_explored=1,
            )

        # BFS exploration
        actions = [a for a in spec.actions if a.name != "Init"]
        visited: set[_FrozenState] = {_FrozenState.from_dict(init_state)}
        actions_fired: set[str] = set()
        deadlock_states: list[dict[str, Any]] = []
        states_explored = 0
        max_depth = 0

        # Queue entries: (state, trace, depth)
        queue: deque[tuple[dict[str, Any], list[_TraceEntry], int]] = deque()
        queue.append((init_state, [], 0))

        while queue:
            state, trace, depth = queue.popleft()
            states_explored += 1
            max_depth = max(max_depth, depth)

            if depth >= self.config.bound:
                continue

            any_action_enabled = False

            for action in actions:
                for choices in self._enumerate_nondets(action.nondets, state):
                    # Check guard
                    if not self._eval_guard(action, state, choices):
                        continue

                    any_action_enabled = True
                    actions_fired.add(action.name)

                    # Execute action
                    new_state = self._exec_action(action, state, choices)

                    # Check invariants
                    violation = self._check_invariants(spec, new_state)
                    if violation is not None:
                        entry = _TraceEntry(
                            action=action.name,
                            nondet_choices=dict(choices),
                            state_after=dict(new_state),
                        )
                        return SimulationResult(
                            verification=VerificationResult(
                                valid=False,
                                counterexamples=[CounterexampleTrace(
                                    steps=[
                                        TraceStep(
                                            action=e.action,
                                            nondet_choices=e.nondet_choices,
                                            state_after=e.state_after,
                                        )
                                        for e in [*trace, entry]
                                    ],
                                    violated_invariant=violation,
                                    final_state=dict(new_state),
                                )],
                            ),
                            states_explored=states_explored,
                            max_depth_reached=max_depth,
                            actions_fired=actions_fired,
                        )

                    # Add to frontier if not visited
                    frozen = _FrozenState.from_dict(new_state)
                    if frozen not in visited:
                        visited.add(frozen)
                        entry = _TraceEntry(
                            action=action.name,
                            nondet_choices=dict(choices),
                            state_after=dict(new_state),
                        )
                        queue.append((new_state, [*trace, entry], depth + 1))

            # Deadlock: no action was enabled from this state
            if not any_action_enabled and depth < self.config.bound:
                deadlock_states.append(dict(state))

        # Compute unreachable actions
        all_action_names = {a.name for a in actions}
        unreachable = sorted(all_action_names - actions_fired)

        return SimulationResult(
            verification=VerificationResult(
                valid=True,
                counterexamples=[],
                unreachable_actions=unreachable,
                deadlock_states=deadlock_states,
            ),
            states_explored=states_explored,
            max_depth_reached=max_depth,
            actions_fired=actions_fired,
        )

    def _eval_init(self, spec: FizzSpec) -> dict[str, Any]:
        """Execute the Init block to get the initial state."""
        env: dict[str, Any] = {}
        exec(spec.init.body, {"__builtins__": __builtins__}, env)
        return env

    def _enumerate_nondets(
        self,
        nondets: list[NondetChoice],
        state: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Enumerate all combinations of nondeterministic choices.

        Each `any x in expr [where cond]` is evaluated in the current state
        context to get its domain, optionally filtered by the where clause,
        then we take the cartesian product of all domains.

        For `unique()` domains, substitutes a finite pool of synthetic names.
        """
        if not nondets:
            return [{}]

        domains: list[list[Any]] = []
        names: list[str] = []
        for nd in nondets:
            if nd.is_unique:
                prefix = nd.unique_prefix or nd.variable
                pool_size = self.config.unique_pool_size
                domain_list = [f"{prefix}-{i}" for i in range(pool_size)]
            else:
                domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, dict(state))
                try:
                    domain_list = list(domain)
                except TypeError:
                    domain_list = [domain]
            # Apply where clause filter
            if nd.where_clause:
                filtered = []
                for val in domain_list:
                    env = {**state, nd.variable: val}
                    try:
                        if eval(nd.where_clause, {"__builtins__": __builtins__}, env):
                            filtered.append(val)
                    except Exception:
                        pass
                domain_list = filtered
            domains.append(domain_list)
            names.append(nd.variable)

        if any(len(d) == 0 for d in domains):
            return []

        result = []
        for combo in itertools.product(*domains):
            result.append(dict(zip(names, combo)))
        return result

    def _eval_guard(
        self,
        action: ActionDef,
        state: dict[str, Any],
        choices: dict[str, Any],
    ) -> bool:
        """Evaluate an action's guard in the given state + choices context."""
        if action.guard is None:
            return True
        env = {**state, **choices}
        try:
            return bool(eval(action.guard, {"__builtins__": __builtins__}, env))
        except Exception:
            return False

    def _exec_action(
        self,
        action: ActionDef,
        state: dict[str, Any],
        choices: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute an action body and return the new state."""
        new_state = copy.deepcopy(state)
        env = {**new_state, **choices}
        exec(action.body, {"__builtins__": __builtins__}, env)
        # Extract state vars back (exclude nondet choice vars)
        choice_names = {nd.variable for nd in action.nondets}
        for key in list(state.keys()):
            if key in env:
                new_state[key] = env[key]
        # Also pick up any new state vars introduced by the action
        for key, val in env.items():
            if key not in choice_names and key not in new_state:
                new_state[key] = val
        return new_state

    def _check_invariants(
        self,
        spec: FizzSpec,
        state: dict[str, Any],
    ) -> str | None:
        """Check all invariants against a state. Returns violated invariant name or None."""
        for inv in spec.invariants:
            try:
                result = self._eval_invariant(inv.body, state)
                if not result:
                    return inv.name
            except Exception:
                # Invariant evaluation error — treat as violation
                return inv.name
        return None

    def _eval_invariant(self, body: str, state: dict[str, Any]) -> bool:
        """Evaluate an invariant body and return its boolean result.

        Invariant bodies may use `return expr` — we wrap them in a function
        to capture the return value.
        """
        # Wrap the body in a function so `return` works.
        # Use globals for state vars so they're visible inside the function.
        indented = "\n".join(f"    {line}" for line in body.split("\n"))
        fn_code = f"def __inv__():\n{indented}\n"
        globs: dict[str, Any] = {"__builtins__": __builtins__, **state}
        exec(fn_code, globs)
        result = globs["__inv__"]()
        if result is None:
            # Body didn't return anything — assume True (side-effect-only invariant)
            return True
        return bool(result)


# =============================================================================
# Distributed Simulator
# =============================================================================


class _ChannelState:
    """Runtime state for a named channel during simulation.

    Channels are keyed by (src, dst) pairs. Each pair holds a list of messages.
    Unordered channels allow any message to be received; ordered channels
    enforce FIFO.
    """

    def __init__(self, ordered: bool = False) -> None:
        self.ordered = ordered
        # Mailboxes keyed by (src_process_id, dst_process_id)
        # For singleton processes, the id is the process name
        self.mailboxes: dict[tuple[str, str], list[Any]] = {}

    def send(self, src: str, dst: str, msg: Any) -> None:
        key = (src, dst)
        if key not in self.mailboxes:
            self.mailboxes[key] = []
        self.mailboxes[key].append(copy.deepcopy(msg))

    def can_receive(self, dst: str) -> bool:
        return any(
            len(msgs) > 0
            for (_, d), msgs in self.mailboxes.items()
            if d == dst
        )

    def receive_options(self, dst: str) -> list[tuple[tuple[str, str], int, Any]]:
        """Return all possible (key, index, message) triples receivable by dst.

        For ordered channels, only index 0 is available per mailbox.
        For unordered channels, any index is available.
        """
        options = []
        for key, msgs in self.mailboxes.items():
            if key[1] != dst or not msgs:
                continue
            if self.ordered:
                options.append((key, 0, msgs[0]))
            else:
                for i, m in enumerate(msgs):
                    options.append((key, i, m))
        return options

    def pop(self, key: tuple[str, str], index: int) -> Any:
        msg = self.mailboxes[key].pop(index)
        return msg

    def all_empty(self) -> bool:
        return all(len(msgs) == 0 for msgs in self.mailboxes.values())

    def to_frozen(self) -> tuple:
        items = []
        for key in sorted(self.mailboxes.keys()):
            items.append((key, tuple(_freeze(m) for m in self.mailboxes[key])))
        return tuple(items)

    def deep_copy(self) -> _ChannelState:
        cs = _ChannelState(ordered=self.ordered)
        cs.mailboxes = {k: copy.deepcopy(v) for k, v in self.mailboxes.items()}
        return cs


@dataclass
class _DistributedState:
    """Complete state of a distributed simulation.

    Tracks per-process instance state, channel contents, fault state,
    and fault budget counters.
    """
    # Process instance states: {process_id: {var_name: value}}
    processes: dict[str, dict[str, Any]]
    # Which ProcessDef each instance belongs to
    process_types: dict[str, str]
    # Channel states
    channels: dict[str, _ChannelState]
    # Partition state: set of frozenset({proc_a, proc_b})
    partitions: set[frozenset[str]]
    # Crashed processes
    crashed: set[str]
    # Fault budget counters
    drops_used: int = 0
    max_drops: int = 3
    max_partitions: int = 2
    max_crashes: int = 2

    def freeze(self) -> _FrozenState:
        """Convert to hashable form for visited-set tracking."""
        parts = []
        # Process states
        for pid in sorted(self.processes.keys()):
            parts.append(("proc", pid, _freeze(self.processes[pid])))
        # Channels
        for ch_name in sorted(self.channels.keys()):
            parts.append(("chan", ch_name, self.channels[ch_name].to_frozen()))
        # Partitions
        parts.append(("partitions", _freeze(sorted(
            tuple(sorted(p)) for p in self.partitions
        ))))
        # Crashed
        parts.append(("crashed", _freeze(sorted(self.crashed))))
        parts.append(("drops_used", self.drops_used))
        return _FrozenState(data=tuple(parts))

    def deep_copy(self) -> _DistributedState:
        return _DistributedState(
            processes={k: copy.deepcopy(v) for k, v in self.processes.items()},
            process_types=dict(self.process_types),
            channels={k: v.deep_copy() for k, v in self.channels.items()},
            partitions=set(self.partitions),
            crashed=set(self.crashed),
            drops_used=self.drops_used,
            max_drops=self.max_drops,
            max_partitions=self.max_partitions,
            max_crashes=self.max_crashes,
        )

    def is_partitioned(self, a: str, b: str) -> bool:
        return frozenset({a, b}) in self.partitions

    def quiescent(self) -> bool:
        if self.crashed:
            return False
        if self.partitions:
            return False
        return all(ch.all_empty() for ch in self.channels.values())

    def flat_state_for_invariants(self) -> dict[str, Any]:
        """Build a flat dict for invariant evaluation.

        Provides Process(id).var access via a helper class.
        """
        env: dict[str, Any] = {}

        # Make each process's state accessible as ProcessName.var (singleton)
        # or via a callable ProcessName(id).var (parameterized)
        for pid, pstate in self.processes.items():
            env[f"__proc_{pid}__"] = pstate

        env["quiescent"] = self.quiescent
        return env


class _ProcessAccessor:
    """Provides Process(id).var access in invariant evaluation."""

    def __init__(self, states: dict[str, dict[str, Any]]) -> None:
        self._states = states

    def __call__(self, instance_id: str) -> "_InstanceAccessor":
        return _InstanceAccessor(self._states.get(instance_id, {}))

    def __getattr__(self, name: str) -> Any:
        # For singleton process access like Hub.apps
        raise AttributeError(f"Use Process(id).{name} for parameterized processes")


class _InstanceAccessor:
    """Provides attribute access to a process instance's state."""

    def __init__(self, state: dict[str, Any]) -> None:
        self._state = state

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self._state:
            return self._state[name]
        raise AttributeError(f"Process instance has no variable '{name}'")


class DistributedSimulator:
    """BFS simulator for distributed .fizz specs with processes and channels.

    Explores all interleavings of process actions, message deliveries,
    and auto-generated fault actions.
    """

    def __init__(self, config: CheckerConfig | None = None) -> None:
        self.config = config or CheckerConfig()

    def simulate(self, spec: FizzSpec) -> SimulationResult:
        """Run bounded BFS exploration of a distributed spec."""
        init_state = self._build_initial_state(spec)

        # Check invariants on initial state
        violation = self._check_invariants(spec, init_state)
        if violation is not None:
            return SimulationResult(
                verification=VerificationResult(
                    valid=False,
                    counterexamples=[CounterexampleTrace(
                        steps=[],
                        violated_invariant=violation,
                        final_state=self._state_summary(init_state),
                    )],
                ),
                states_explored=1,
            )

        # Build action list: process actions + fault actions
        proc_actions = self._collect_process_actions(spec)

        visited: set[_FrozenState] = {init_state.freeze()}
        actions_fired: set[str] = set()
        deadlock_states: list[dict[str, Any]] = []
        states_explored = 0
        max_depth = 0

        queue: deque[tuple[_DistributedState, list[_TraceEntry], int]] = deque()
        queue.append((init_state, [], 0))

        while queue:
            state, trace, depth = queue.popleft()
            states_explored += 1
            max_depth = max(max_depth, depth)

            if depth >= self.config.bound:
                continue

            any_action_enabled = False

            # Try each process action across all matching instances
            for template_id, action, proc_def in proc_actions:
                # Determine which process instances this action applies to
                if template_id == "*":
                    # Parameterized — applies to all instances of this process type
                    instance_ids = [
                        pid for pid, ptype in state.process_types.items()
                        if ptype == proc_def.name
                    ]
                else:
                    instance_ids = [template_id]

                # Detect if action body contains a receive
                receive_info = self._detect_receive(action.body)

                for proc_id in instance_ids:
                    if proc_id not in state.processes:
                        continue
                    if proc_id in state.crashed:
                        continue

                    proc_state = state.processes[proc_id]

                    # If action has receive, enumerate receivable messages
                    if receive_info:
                        ch_name, recv_var = receive_info
                        if ch_name not in state.channels:
                            continue
                        recv_options = state.channels[ch_name].receive_options(proc_id)
                        if not recv_options:
                            continue
                    else:
                        recv_options = [None]  # type: ignore[list-item]

                    for recv_opt in recv_options:
                        for choices in self._enumerate_nondets(action.nondets, proc_state):
                            env = {**proc_state, **choices}
                            if proc_def.parameter:
                                env[proc_def.parameter] = proc_id

                            if not self._eval_guard(action, env):
                                continue

                            any_action_enabled = True
                            action_label = f"{proc_def.name}.{action.name}"
                            actions_fired.add(action_label)

                            new_state = self._exec_process_action(
                                state, proc_id, proc_def, action, choices,
                                spec, recv_opt,
                            )

                            violation = self._check_invariants(spec, new_state)
                            if violation is not None:
                                entry = _TraceEntry(
                                    action=action_label,
                                    nondet_choices=dict(choices),
                                    state_after=self._state_summary(new_state),
                                )
                                return SimulationResult(
                                    verification=VerificationResult(
                                        valid=False,
                                        counterexamples=[CounterexampleTrace(
                                            steps=[
                                                TraceStep(
                                                    action=e.action,
                                                    nondet_choices=e.nondet_choices,
                                                    state_after=e.state_after,
                                                )
                                                for e in [*trace, entry]
                                            ],
                                            violated_invariant=violation,
                                            final_state=self._state_summary(new_state),
                                        )],
                                    ),
                                    states_explored=states_explored,
                                    max_depth_reached=max_depth,
                                    actions_fired=actions_fired,
                                )

                            frozen = new_state.freeze()
                            if frozen not in visited:
                                visited.add(frozen)
                                entry = _TraceEntry(
                                    action=action_label,
                                    nondet_choices=dict(choices),
                                    state_after=self._state_summary(new_state),
                                )
                                queue.append((new_state, [*trace, entry], depth + 1))

            # Try fault actions
            for fault_result in self._generate_fault_successors(state, spec):
                fault_label, new_state = fault_result
                any_action_enabled = True
                actions_fired.add(fault_label)

                violation = self._check_invariants(spec, new_state)
                if violation is not None:
                    entry = _TraceEntry(
                        action=fault_label,
                        nondet_choices={},
                        state_after=self._state_summary(new_state),
                    )
                    return SimulationResult(
                        verification=VerificationResult(
                            valid=False,
                            counterexamples=[CounterexampleTrace(
                                steps=[
                                    TraceStep(
                                        action=e.action,
                                        nondet_choices=e.nondet_choices,
                                        state_after=e.state_after,
                                    )
                                    for e in [*trace, entry]
                                ],
                                violated_invariant=fault_label,
                                final_state=self._state_summary(new_state),
                            )],
                        ),
                        states_explored=states_explored,
                        max_depth_reached=max_depth,
                        actions_fired=actions_fired,
                    )

                frozen = new_state.freeze()
                if frozen not in visited:
                    visited.add(frozen)
                    entry = _TraceEntry(
                        action=fault_label,
                        nondet_choices={},
                        state_after=self._state_summary(new_state),
                    )
                    queue.append((new_state, [*trace, entry], depth + 1))

            if not any_action_enabled and depth < self.config.bound:
                deadlock_states.append(self._state_summary(state))

        # Compute unreachable
        all_action_names = set()
        for _, action, proc_def in proc_actions:
            all_action_names.add(f"{proc_def.name}.{action.name}")
        unreachable = sorted(all_action_names - actions_fired)

        return SimulationResult(
            verification=VerificationResult(
                valid=True,
                counterexamples=[],
                unreachable_actions=unreachable,
                deadlock_states=deadlock_states,
            ),
            states_explored=states_explored,
            max_depth_reached=max_depth,
            actions_fired=actions_fired,
        )

    def _build_initial_state(self, spec: FizzSpec) -> _DistributedState:
        """Build the initial distributed state from process definitions."""
        processes: dict[str, dict[str, Any]] = {}
        process_types: dict[str, str] = {}
        channels: dict[str, _ChannelState] = {}

        # Initialize channels
        for ch_def in spec.channels:
            channels[ch_def.name] = _ChannelState(ordered=ch_def.ordered)

        # Initialize singleton processes
        for proc_def in spec.processes:
            if not proc_def.is_parameterized:
                pid = proc_def.name
                proc_state: dict[str, Any] = {}
                for var in proc_def.variables:
                    proc_state[var.name] = eval(
                        var.init_expr,
                        {"__builtins__": __builtins__},
                    )
                processes[pid] = proc_state
                process_types[pid] = proc_def.name

        faults = self.config.faults
        return _DistributedState(
            processes=processes,
            process_types=process_types,
            channels=channels,
            partitions=set(),
            crashed=set(),
            max_drops=faults.max_drops,
            max_partitions=faults.max_partitions,
            max_crashes=faults.max_crashes,
        )

    def _collect_process_actions(
        self, spec: FizzSpec,
    ) -> list[tuple[str, ActionDef, ProcessDef]]:
        """Collect all (process_id, action, proc_def) triples.

        For singleton processes, process_id is the process name.
        For parameterized processes, we'll match at runtime against
        existing instances.
        """
        result = []
        for proc_def in spec.processes:
            if not proc_def.is_parameterized:
                for action in proc_def.actions:
                    result.append((proc_def.name, action, proc_def))
            else:
                # Parameterized: use a sentinel that means "any instance"
                for action in proc_def.actions:
                    result.append(("*", action, proc_def))
        return result

    def _enumerate_nondets(
        self,
        nondets: list[NondetChoice],
        state: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Enumerate nondet choices in process-local state context."""
        if not nondets:
            return [{}]

        domains: list[list[Any]] = []
        names: list[str] = []
        for nd in nondets:
            if nd.is_unique:
                prefix = nd.unique_prefix or nd.variable
                pool_size = self.config.unique_pool_size
                domain_list = [f"{prefix}-{i}" for i in range(pool_size)]
            else:
                domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, dict(state))
                try:
                    domain_list = list(domain)
                except TypeError:
                    domain_list = [domain]
            # Apply where clause filter
            if nd.where_clause:
                filtered = []
                for val in domain_list:
                    env = {**state, nd.variable: val}
                    try:
                        if eval(nd.where_clause, {"__builtins__": __builtins__}, env):
                            filtered.append(val)
                    except Exception:
                        pass
                domain_list = filtered
            domains.append(domain_list)
            names.append(nd.variable)

        if any(len(d) == 0 for d in domains):
            return []

        result = []
        for combo in itertools.product(*domains):
            result.append(dict(zip(names, combo)))
        return result

    def _eval_guard(self, action: ActionDef, env: dict[str, Any]) -> bool:
        if action.guard is None:
            return True
        try:
            return bool(eval(action.guard, {"__builtins__": __builtins__}, env))
        except Exception:
            return False

    def _detect_receive(self, body: str) -> tuple[str, str] | None:
        """Detect if an action body contains a receive statement.

        Returns (channel_name, variable_name) or None.
        """
        import re
        for line in body.split("\n"):
            m = re.match(r"^\s*receive\s+(\w+)\s+from\s+(\w+)\s*:", line)
            if m:
                return (m.group(2), m.group(1))
        return None

    def _exec_process_action(
        self,
        state: _DistributedState,
        proc_id: str,
        proc_def: ProcessDef,
        action: ActionDef,
        choices: dict[str, Any],
        spec: FizzSpec,
        recv_option: tuple[tuple[str, str], int, Any] | None = None,
    ) -> _DistributedState:
        """Execute a process action and return the new distributed state."""
        new_state = state.deep_copy()
        proc_state = new_state.processes[proc_id]

        # Build execution environment
        env = {**proc_state, **choices}
        if proc_def.parameter:
            env[proc_def.parameter] = proc_id

        # If there's a receive, pop the message and bind the variable
        if recv_option is not None:
            key, idx, msg = recv_option
            ch_name = self._detect_receive(action.body)
            if ch_name:
                recv_var = ch_name[1]
                env[recv_var] = copy.deepcopy(msg)
                # Pop from channel in the new state
                for ch_n, ch_st in new_state.channels.items():
                    if key in ch_st.mailboxes and idx < len(ch_st.mailboxes[key]):
                        ch_st.mailboxes[key].pop(idx)
                        break

        # Provide send/create/destroy as callable helpers
        sent_messages: list[tuple[str, str, Any]] = []
        created_processes: list[tuple[str, str]] = []
        destroyed_processes: list[str] = []

        def _send(channel_name: str, target: str, msg: Any) -> None:
            sent_messages.append((channel_name, target, msg))

        def create(process_id: str) -> None:
            created_processes.append((process_id, ""))

        def destroy(process_id: str) -> None:
            destroyed_processes.append(process_id)

        # Preprocess action body: convert send syntax and strip receive block
        body = self._transform_action_body(action.body)

        exec_env: dict[str, Any] = {
            "__builtins__": __builtins__,
            "_send": _send,
            "create": create,
            "destroy": destroy,
        }
        exec_env.update(env)
        exec(body, exec_env)

        # Write back process state vars
        var_names = {v.name for v in proc_def.variables}
        for vname in var_names:
            if vname in exec_env:
                proc_state[vname] = exec_env[vname]

        # Process sent messages
        for ch_name, target, msg in sent_messages:
            if ch_name in new_state.channels:
                if not new_state.is_partitioned(proc_id, str(target)):
                    new_state.channels[ch_name].send(proc_id, str(target), msg)

        # Process created/destroyed processes
        for created_id, _ in created_processes:
            for pd in spec.processes:
                if pd.is_parameterized:
                    init_vars: dict[str, Any] = {}
                    for var in pd.variables:
                        init_vars[var.name] = eval(
                            var.init_expr,
                            {"__builtins__": __builtins__},
                        )
                    new_state.processes[created_id] = init_vars
                    new_state.process_types[created_id] = pd.name
                    break

        for destroyed_id in destroyed_processes:
            if destroyed_id in new_state.processes:
                del new_state.processes[destroyed_id]
                if destroyed_id in new_state.process_types:
                    del new_state.process_types[destroyed_id]

        return new_state

    def _transform_action_body(self, body: str) -> str:
        """Transform send/receive/create/destroy syntax to valid Python.

        Converts:
            send ch -> target <- msg       →  _send("ch", target, msg)
            receive var from ch:           →  if True:  (var already bound by BFS)
            create ProcessName(arg)        →  create(arg)
            destroy ProcessName(arg)       →  destroy(arg)
        """
        import re
        lines = body.split("\n")
        result = []

        for line in lines:
            # Transform send
            m = re.match(r"^(\s*)send\s+(\w+)\s*->\s*(.+?)\s*<-\s*(.+)$", line)
            if m:
                indent, ch, target, msg = m.groups()
                result.append(f'{indent}_send("{ch}", {target}, {msg})')
                continue

            # Transform receive header — keep indented body via if True:
            m = re.match(r"^(\s*)receive\s+\w+\s+from\s+\w+\s*:", line)
            if m:
                result.append(f"{m.group(1)}if True:")
                continue

            # Transform create ProcessName(arg) → create(arg)
            m = re.match(r"^(\s*)create\s+\w+\((.+)\)\s*$", line)
            if m:
                result.append(f"{m.group(1)}create({m.group(2)})")
                continue

            # Transform destroy ProcessName(arg) → destroy(arg)
            m = re.match(r"^(\s*)destroy\s+\w+\((.+)\)\s*$", line)
            if m:
                result.append(f"{m.group(1)}destroy({m.group(2)})")
                continue

            result.append(line)

        return "\n".join(result)

    def _generate_fault_successors(
        self,
        state: _DistributedState,
        spec: FizzSpec,
    ) -> list[tuple[str, _DistributedState]]:
        """Generate all possible fault action successors from current state."""
        faults = self.config.faults
        results: list[tuple[str, _DistributedState]] = []

        proc_ids = list(state.processes.keys())

        # Drop: remove a message from a channel
        if "drop" in faults.enabled and state.drops_used < state.max_drops:
            for ch_name, ch_state in state.channels.items():
                for key, msgs in ch_state.mailboxes.items():
                    for i in range(len(msgs)):
                        ns = state.deep_copy()
                        ns.channels[ch_name].mailboxes[key].pop(i)
                        ns.drops_used += 1
                        results.append((
                            f"Fault.Drop({ch_name},{key[0]}->{key[1]})",
                            ns,
                        ))

        # Partition: block links between two processes
        if "partition" in faults.enabled:
            active_partitions = len(state.partitions)
            if active_partitions < state.max_partitions:
                for i, a in enumerate(proc_ids):
                    for b in proc_ids[i + 1:]:
                        link = frozenset({a, b})
                        if link not in state.partitions:
                            ns = state.deep_copy()
                            ns.partitions.add(link)
                            results.append((f"Fault.Partition({a},{b})", ns))

        # Heal: restore a partitioned link
        if "partition" in faults.enabled:
            for link in state.partitions:
                ns = state.deep_copy()
                ns.partitions.remove(link)
                a, b = sorted(link)
                results.append((f"Fault.Heal({a},{b})", ns))

        # Crash: reset a process
        if "crash" in faults.enabled:
            if len(state.crashed) < state.max_crashes:
                for pid in proc_ids:
                    if pid in state.crashed:
                        continue
                    proc_type = state.process_types.get(pid)
                    if not proc_type:
                        continue
                    # Find the proc def
                    proc_def = None
                    for pd in spec.processes:
                        if pd.name == proc_type:
                            proc_def = pd
                            break
                    if not proc_def:
                        continue

                    ns = state.deep_copy()
                    ns.crashed.add(pid)
                    # Reset non-durable vars to initial values
                    for var in proc_def.variables:
                        if not var.durable:
                            ns.processes[pid][var.name] = eval(
                                var.init_expr,
                                {"__builtins__": __builtins__},
                            )
                    results.append((f"Fault.Crash({pid})", ns))

        # Restart: bring a crashed process back
        if "restart" in faults.enabled:
            for pid in state.crashed:
                ns = state.deep_copy()
                ns.crashed.remove(pid)
                results.append((f"Fault.Restart({pid})", ns))

        return results

    def _check_invariants(
        self, spec: FizzSpec, state: _DistributedState,
    ) -> str | None:
        """Check all invariants (global and per-process) against distributed state."""
        # Build environment for invariant evaluation
        env = self._build_invariant_env(spec, state)

        # Check global invariants
        for inv in spec.invariants:
            try:
                if not self._eval_invariant(inv.body, env):
                    return inv.name
            except Exception:
                return inv.name

        # Check per-process invariants
        for proc_def in spec.processes:
            for inv in proc_def.invariants:
                # Evaluate for each instance of this process type
                for pid, ptype in state.process_types.items():
                    if ptype != proc_def.name:
                        continue
                    if pid in state.crashed:
                        continue
                    proc_env = {**env, **state.processes[pid]}
                    if proc_def.parameter:
                        proc_env[proc_def.parameter] = pid
                    try:
                        if not self._eval_invariant(inv.body, proc_env):
                            return f"{proc_def.name}({pid}).{inv.name}"
                    except Exception:
                        return f"{proc_def.name}({pid}).{inv.name}"

        return None

    def _build_invariant_env(
        self, spec: FizzSpec, state: _DistributedState,
    ) -> dict[str, Any]:
        """Build the evaluation environment for invariant checking.

        Provides:
        - Singleton process vars directly (e.g., Hub.apps → apps in Hub's scope)
        - ProcessName as accessor for singleton state (Hub.apps)
        - ProcessName(id) as accessor for parameterized instances (Agent("east").local_apps)
        - quiescent() function
        """
        env: dict[str, Any] = {}

        for proc_def in spec.processes:
            if not proc_def.is_parameterized:
                # Singleton: make an accessor object
                pid = proc_def.name
                if pid in state.processes:
                    accessor = _InstanceAccessor(state.processes[pid])
                    env[proc_def.name] = accessor
            else:
                # Parameterized: make a callable that returns instance accessors
                def make_accessor(pname: str) -> _ProcessAccessor:
                    proc_states = {
                        pid: pstate
                        for pid, pstate in state.processes.items()
                        if state.process_types.get(pid) == pname
                    }
                    return _ProcessAccessor(proc_states)
                env[proc_def.name] = make_accessor(proc_def.name)

        env["quiescent"] = state.quiescent
        return env

    def _eval_invariant(self, body: str, env: dict[str, Any]) -> bool:
        """Evaluate an invariant body in the given environment."""
        indented = "\n".join(f"    {line}" for line in body.split("\n"))
        fn_code = f"def __inv__():\n{indented}\n"
        globs: dict[str, Any] = {"__builtins__": __builtins__, **env}
        exec(fn_code, globs)
        result = globs["__inv__"]()
        if result is None:
            return True
        return bool(result)

    def _state_summary(self, state: _DistributedState) -> dict[str, Any]:
        """Convert distributed state to a plain dict for trace output."""
        summary: dict[str, Any] = {}
        for pid, pstate in sorted(state.processes.items()):
            summary[f"process:{pid}"] = dict(pstate)
        for ch_name, ch in sorted(state.channels.items()):
            ch_summary = {}
            for key, msgs in ch.mailboxes.items():
                if msgs:
                    ch_summary[f"{key[0]}->{key[1]}"] = list(msgs)
            if ch_summary:
                summary[f"channel:{ch_name}"] = ch_summary
        if state.partitions:
            summary["partitions"] = [sorted(list(p)) for p in state.partitions]
        if state.crashed:
            summary["crashed"] = sorted(state.crashed)
        return summary
