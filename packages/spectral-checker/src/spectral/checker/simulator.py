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
from spectral.core.types import ActionDef, FizzSpec, NondetChoice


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

        Each `any x in expr` is evaluated in the current state context
        to get its domain, then we take the cartesian product of all domains.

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
