"""Builder — constructs a Hypothesis RuleBasedStateMachine from a .fizz spec.

Translates:
  - Each action → @rule (with strategies from `any` bindings)
  - State-only guards → @precondition (checked before input generation)
  - Choice-dependent guards → assume() (checked after generation)
  - Dynamic nondet emptiness → @precondition (skip if domain empty)
  - Each `always assertion` → @invariant
  - Init block → initialize()

Nondeterministic choices are split into:
  - Static domains (e.g. `any x in [1,2,3]`) → Hypothesis strategies
  - Dynamic domains (e.g. `any name in items`) → resolved from model state at runtime

Performance: precondition() tells Hypothesis to skip inapplicable rules before
generating inputs, avoiding the filter_too_much health check issue that occurs
when assume() rejects most generated inputs.
"""

from __future__ import annotations

import ast
import asyncio
import random
from typing import Any

from hypothesis import HealthCheck, assume, settings as h_settings
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
)

from spectral.core.types import ActionDef, FizzSpec, NondetChoice, Surface
from spectral.driver.base import DriverRegistry
from spectral.explorer.model import ModelState
from spectral.explorer.strategies import is_static_domain, nondets_to_strategies


def _guard_references_nondets(guard_expr: str, nondet_vars: set[str]) -> bool:
    """Check if a guard expression references any nondet choice variables.

    Uses AST analysis to find Name nodes matching nondet variable names.
    """
    if not nondet_vars:
        return False
    try:
        tree = ast.parse(guard_expr, mode="eval")
    except SyntaxError:
        return True  # Can't parse — assume it does for safety
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in nondet_vars:
            return True
    return False


def _make_precondition_check(
    action: ActionDef,
    dynamic_nondets: list[NondetChoice],
    guard_is_state_only: bool,
) -> Any:
    """Create a precondition function for an action.

    Checks:
    1. All dynamic nondet domains are non-empty in current state
    2. If the guard only references state vars (not choices), evaluates it
    """
    action_name = action.name
    guard_expr = action.guard if guard_is_state_only else None

    def check(self: Any) -> bool:
        state = dict(self._model._state)

        # Check dynamic nondet domains are non-empty
        for nd in dynamic_nondets:
            try:
                domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, state)
                if not list(domain):
                    return False
            except Exception:
                return False

        # Check state-only guard
        if guard_expr is not None:
            try:
                return bool(eval(guard_expr, {"__builtins__": __builtins__}, state))
            except Exception:
                return False

        return True

    return check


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

        # Determine if the guard only depends on model state (no nondet vars)
        nondet_vars = {nd.variable for nd in action.nondets}
        guard_is_state_only = (
            action.guard is not None
            and not _guard_references_nondets(action.guard, nondet_vars)
        )

        # Create the rule method — only use assume() for choice-dependent guards
        has_choice_guard = (
            action.guard is not None and not guard_is_state_only
        )
        method = _make_rule(action, registry, surfaces, dynamic_nondets, has_choice_guard)

        # Add precondition if there are dynamic nondets or state-only guards
        needs_precondition = bool(dynamic_nondets) or guard_is_state_only
        if needs_precondition:
            check = _make_precondition_check(action, dynamic_nondets, guard_is_state_only)
            method = precondition(check)(method)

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
    has_choice_guard: bool,
) -> Any:
    """Create a rule method that updates model AND drives the real system.

    Dynamic nondet choices are resolved from model state at runtime.
    Only choice-dependent guards use assume() — state-only guards are
    handled by precondition() for efficiency.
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
            # (precondition should catch this, but belt-and-suspenders)
            assume(len(domain_list) > 0)
            # Pick a random element (Hypothesis controls the seed)
            kwargs[nd.variable] = random.choice(domain_list)

        # Check choice-dependent guard with resolved choices
        if has_choice_guard and action.guard is not None:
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
