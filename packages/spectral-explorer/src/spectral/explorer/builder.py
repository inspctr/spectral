"""Builder — constructs a Hypothesis RuleBasedStateMachine from a .fizz spec.

Translates:
  - Each action → @rule (with strategies from `any` bindings)
  - Each guard → checked inside the rule (with assume())
  - Each `always assertion` → @invariant
  - Init block → initialize()

Nondeterministic choices are split into:
  - Static domains (e.g. `any x in [1,2,3]`) → Hypothesis strategies
  - Dynamic domains (e.g. `any name in items`) → resolved from model state at runtime

The state machine tracks model state in parallel with the real system
(via the driver registry) and checks invariants after each step.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any

from hypothesis import HealthCheck, assume, settings as h_settings
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    rule,
)

from spectral.core.types import ActionDef, FizzSpec, Surface
from spectral.driver.base import DriverRegistry
from spectral.explorer.model import ModelState
from spectral.explorer.strategies import nondets_to_strategies


def build_state_machine(
    spec: FizzSpec,
    registry: DriverRegistry,
    surfaces: list[Surface] | None = None,
) -> type[RuleBasedStateMachine]:
    """Build a Hypothesis RuleBasedStateMachine from a .fizz spec.

    Args:
        spec: Parsed .fizz specification.
        registry: DriverRegistry with action implementations registered.
        surfaces: Which surfaces to test. If None, uses all registered surfaces.

    Returns:
        A RuleBasedStateMachine subclass ready for Hypothesis to run.
    """
    attrs: dict[str, Any] = {}

    # --- Initialize ---

    def spectral_init(self: Any) -> None:
        self._model = ModelState(spec)
        self._model.initialize()
        self._registry = registry
        self._surfaces = surfaces
        self._step_count = 0

    attrs["spectral_init"] = initialize()(spectral_init)

    # --- Rules (one per non-Init action) ---

    actions = [a for a in spec.actions if a.name != "Init"]

    for action in actions:
        static_strategies, dynamic_nondets = nondets_to_strategies(action.nondets)

        method = _make_rule(action, registry, surfaces, dynamic_nondets)

        # Apply static strategies as rule kwargs
        ruled = rule(**static_strategies)(method)
        attrs[action.name] = ruled

    # --- Invariants ---

    for inv in spec.invariants:
        check = _make_invariant(inv.name)
        attrs[f"check_{inv.name}"] = invariant()(check)

    # --- Teardown ---

    def teardown(self: Any) -> None:
        try:
            loop = asyncio.get_event_loop()
            if loop.is_closed():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
            loop.run_until_complete(self._registry.teardown_all())
        except Exception:
            pass

    attrs["teardown"] = teardown

    return type("SpectralExplorer", (RuleBasedStateMachine,), attrs)


def _make_rule(
    action: ActionDef,
    registry: DriverRegistry,
    surfaces: list[Surface] | None,
    dynamic_nondets: list[Any],
) -> Any:
    """Create a rule method that updates model AND drives the real system.

    Dynamic nondet choices are resolved from model state at runtime.
    Guards are checked via assume() so Hypothesis skips invalid combinations.
    """

    def method(self: Any, **kwargs: Any) -> None:
        # Resolve dynamic nondets from current model state
        for nd in dynamic_nondets:
            try:
                domain = eval(
                    nd.domain_expr,
                    {"__builtins__": __builtins__},
                    dict(self._model._state),
                )
                domain_list = list(domain)
            except Exception:
                domain_list = []

            # If domain is empty, skip this action
            assume(len(domain_list) > 0)
            # Pick a random element (Hypothesis controls the seed)
            kwargs[nd.variable] = random.choice(domain_list)

        # Check guard with resolved choices
        if action.guard is not None:
            env = {**self._model._state, **kwargs}
            try:
                guard_ok = bool(eval(action.guard, {"__builtins__": __builtins__}, env))
            except Exception:
                guard_ok = False
            assume(guard_ok)

        # 1. Update model state
        self._model.apply_action(action.name, kwargs)
        self._step_count += 1

        # 2. Execute through real system (if stubs are registered)
        available = registry.surfaces_for(action.name)
        if not available:
            return  # No stubs for this action — model-only check

        target_surfaces = surfaces if surfaces else available
        for surface in target_surfaces:
            if surface not in available:
                continue
            bound = registry.get(action.name, surface)
            result = asyncio.get_event_loop().run_until_complete(
                bound(**kwargs)
            )
            if not result.success:
                raise AssertionError(
                    f"Action {action.name} failed on {surface.value}: {result.error}"
                )

    method.__name__ = action.name
    method.__qualname__ = action.name
    return method


def _make_invariant(inv_name: str) -> Any:
    """Create an invariant check method."""

    def check(self: Any) -> None:
        violation = self._model.check_invariants()
        if violation is not None:
            state = self._model.state
            raise AssertionError(
                f"Invariant '{violation}' violated after {self._step_count} steps.\n"
                f"Model state: {state}"
            )

    check.__name__ = f"check_{inv_name}"
    check.__qualname__ = f"check_{inv_name}"
    return check
