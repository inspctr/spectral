"""Roundtrip finder — extracts minimal action loops that return to a known state.

Given a .fizz spec, finds sequences of actions that start from the initial state
and return to it (or to any previously visited state). These become "smoke tests"
for stubs: each roundtrip verifies that a set of actions is executable and
leaves the system in a consistent state.

Examples of roundtrips:
  - Create → Delete (back to empty)
  - Create → Update → Revert → (back to post-create state)
  - Create → Read → Delete → Read (CRUD cycle back to init)
"""

from __future__ import annotations

import copy
import itertools
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from spectral.core.config import CheckerConfig
from spectral.core.results import TraceStep
from spectral.core.types import ActionDef, FizzSpec, NondetChoice
from spectral.checker.simulator import Simulator, _FrozenState


@dataclass
class Roundtrip:
    """A minimal action sequence that returns to a previously visited state."""

    steps: list[TraceStep]
    returns_to_init: bool
    target_state_label: str  # "init" or a hash of the target state

    @property
    def action_names(self) -> list[str]:
        return [s.action for s in self.steps]

    def __repr__(self) -> str:
        actions = " → ".join(self.action_names)
        target = "init" if self.returns_to_init else self.target_state_label
        return f"Roundtrip({actions} → [{target}])"


def find_roundtrips(
    spec: FizzSpec,
    bound: int = 6,
    max_roundtrips: int = 50,
    init_only: bool = False,
) -> list[Roundtrip]:
    """Find minimal roundtrip action sequences in the spec's state graph.

    Args:
        spec: The parsed .fizz spec.
        bound: Maximum sequence length to search.
        max_roundtrips: Stop after finding this many roundtrips.
        init_only: If True, only find roundtrips that return to the initial state.

    Returns:
        List of Roundtrip objects, shortest first.
    """
    sim = Simulator(CheckerConfig(bound=bound))
    init_state = sim._eval_init(spec)
    init_frozen = _FrozenState.from_dict(init_state)

    actions = [a for a in spec.actions if a.name != "Init"]
    roundtrips: list[Roundtrip] = []

    # BFS: (state, trace, depth)
    # We track visited states WITH their first-visit depth so we can
    # detect when a path returns to a previously visited state.
    visited: dict[_FrozenState, int] = {init_frozen: 0}

    queue: deque[tuple[dict[str, Any], list[TraceStep], int]] = deque()
    queue.append((init_state, [], 0))

    while queue and len(roundtrips) < max_roundtrips:
        state, trace, depth = queue.popleft()

        if depth >= bound:
            continue

        for action in actions:
            for choices in sim._enumerate_nondets(action.nondets, state):
                if not sim._eval_guard(action, state, choices):
                    continue

                new_state = sim._exec_action(action, state, choices)
                new_frozen = _FrozenState.from_dict(new_state)

                step = TraceStep(
                    action=action.name,
                    nondet_choices=dict(choices),
                    state_after=dict(new_state),
                )
                new_trace = [*trace, step]

                # Check if this returns to a visited state
                if new_frozen in visited:
                    returns_to_init = (new_frozen == init_frozen)
                    if init_only and not returns_to_init:
                        continue

                    # Check we haven't already found an identical roundtrip
                    action_sequence = tuple(s.action for s in new_trace)
                    existing = {
                        tuple(r.action_names) for r in roundtrips
                    }
                    if action_sequence not in existing:
                        label = "init" if returns_to_init else f"state@depth{visited[new_frozen]}"
                        roundtrips.append(Roundtrip(
                            steps=new_trace,
                            returns_to_init=returns_to_init,
                            target_state_label=label,
                        ))
                        if len(roundtrips) >= max_roundtrips:
                            break
                else:
                    # New state — add to frontier
                    visited[new_frozen] = depth + 1
                    queue.append((new_state, new_trace, depth + 1))

            if len(roundtrips) >= max_roundtrips:
                break

    # Sort: init-returning first, then by length
    roundtrips.sort(key=lambda r: (not r.returns_to_init, len(r.steps)))
    return roundtrips
