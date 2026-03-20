"""Model state tracker — executes .fizz action bodies in parallel with the real system.

Maintains a Python-side model of the system state by executing the .fizz action
bodies via exec(). After each real action, the model state is updated and can be
compared against observed state from the driver.
"""

from __future__ import annotations

import copy
from typing import Any

from spectral.core.types import ActionDef, FizzSpec


class ModelState:
    """Tracks the model-side state of a .fizz spec during exploration.

    The model state is updated by exec()ing action bodies with the current
    state and nondeterministic choices. Invariants are checked against this
    state after each action.
    """

    def __init__(self, spec: FizzSpec) -> None:
        self.spec = spec
        self._state: dict[str, Any] = {}
        self._action_map: dict[str, ActionDef] = {
            a.name: a for a in spec.actions
        }

    @property
    def state(self) -> dict[str, Any]:
        """Current model state (read-only copy)."""
        return copy.deepcopy(self._state)

    def initialize(self) -> None:
        """Execute the Init block to set up initial state."""
        env: dict[str, Any] = {}
        exec(self.spec.init.body, {"__builtins__": __builtins__}, env)
        self._state = env

    def is_action_enabled(self, action_name: str, choices: dict[str, Any]) -> bool:
        """Check if an action's guard is satisfied in the current state."""
        action = self._action_map.get(action_name)
        if action is None:
            return False

        # Check that nondet domains are non-empty
        for nd in action.nondets:
            domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, dict(self._state))
            try:
                domain_list = list(domain)
            except TypeError:
                domain_list = [domain]
            if not domain_list:
                return False

        if action.guard is None:
            return True
        env = {**self._state, **choices}
        try:
            return bool(eval(action.guard, {"__builtins__": __builtins__}, env))
        except Exception:
            return False

    def apply_action(self, action_name: str, choices: dict[str, Any]) -> dict[str, Any]:
        """Execute an action body and update the model state.

        Returns the new model state.
        """
        action = self._action_map[action_name]
        env = {**copy.deepcopy(self._state), **choices}
        exec(action.body, {"__builtins__": __builtins__}, env)

        # Update state, excluding nondet choice variables
        choice_names = {nd.variable for nd in action.nondets}
        for key in list(self._state.keys()):
            if key in env:
                self._state[key] = env[key]
        for key, val in env.items():
            if key not in choice_names and key not in self._state:
                self._state[key] = val

        return self.state

    def check_invariants(self) -> str | None:
        """Check all invariants against current state.

        Returns the name of the first violated invariant, or None.
        """
        for inv in self.spec.invariants:
            try:
                indented = "\n".join(f"    {line}" for line in inv.body.split("\n"))
                fn_code = f"def __inv__():\n{indented}\n"
                globs: dict[str, Any] = {"__builtins__": __builtins__, **self._state}
                exec(fn_code, globs)
                result = globs["__inv__"]()
                if result is not None and not bool(result):
                    return inv.name
            except Exception:
                return inv.name
        return None
