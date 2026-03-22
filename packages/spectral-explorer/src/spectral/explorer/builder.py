"""Builder — constructs a Hypothesis RuleBasedStateMachine from a .fizz spec.

Translates:
  - Each action → @rule (with strategies from `any` bindings)
  - State-only guards → @precondition (checked before input generation)
  - Choice-dependent guards → assume() (checked after generation)
  - Dynamic nondet emptiness → @precondition (skip if domain empty)
  - Each `always assertion` → @invariant
  - Init block → initialize()
  - Sub-model actions → flattened rules with instance-scoped preconditions

Nondeterministic choices are split into:
  - Static domains (e.g. `any x in [1,2,3]`) → Hypothesis strategies
  - Dynamic domains (e.g. `any name in items`) → resolved from model state at runtime

Sub-model actions are prefixed with the sub-model name (e.g. argocd__CreateApplication)
and include a precondition that at least one ready instance exists.

Performance: precondition() tells Hypothesis to skip inapplicable rules before
generating inputs, avoiding the filter_too_much health check issue that occurs
when assume() rejects most generated inputs.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import random
from dataclasses import dataclass
from typing import Any

from hypothesis import HealthCheck, assume, settings as h_settings, target
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
)

import time

from spectral.core.types import ActionDef, FizzSpec, NondetChoice, ObserveClause, Surface


def _get_event_loop() -> asyncio.AbstractEventLoop:
    """Get the current event loop, creating one if needed."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        return loop
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop
from spectral.driver.base import DriverRegistry
from spectral.explorer.coverage import CoverageTracker, ExplorationProgress
from spectral.explorer.model import ModelState, SubModelManager
from spectral.explorer.strategies import is_static_domain, nondets_to_strategies, _reset_unique_counters


@dataclass
class SubModelSpec:
    """Parsed sub-model configuration for the builder."""

    name: str
    spec: FizzSpec
    created_by: str
    destroyed_by: str
    instance_var: str
    ready_when: str | None = None
    param_mapping: dict[str, str] | None = None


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
    """Create a precondition function for a parent-level action.

    Checks:
    1. All dynamic nondet domains are non-empty in current state
    2. If the guard only references state vars (not choices), evaluates it
    """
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


def _make_sub_model_precondition(
    sm_name: str,
    action: ActionDef,
    dynamic_nondets: list[NondetChoice],
    guard_is_state_only: bool,
) -> Any:
    """Create a precondition for a sub-model action.

    Checks that at least one ready instance exists, and optionally
    checks state-only guards against instance state.
    """
    guard_expr = action.guard if guard_is_state_only else None

    def check(self: Any) -> bool:
        sm = self._model.get_sub_model(sm_name)
        parent_state = dict(self._model._state)

        # Must have at least one ready instance
        ready_keys = [k for k in sm.instance_keys() if sm.is_ready(k, parent_state)]
        if not ready_keys:
            return False

        # Check if any ready instance has non-empty dynamic domains and satisfies guard
        for key in ready_keys:
            instance = sm.get_instance(key)
            inst_state = dict(instance._state)
            all_ok = True

            for nd in dynamic_nondets:
                try:
                    domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, {**inst_state, **instance.params})
                    if not list(domain):
                        all_ok = False
                        break
                except Exception:
                    all_ok = False
                    break

            if not all_ok:
                continue

            if guard_expr is not None:
                try:
                    if not bool(eval(guard_expr, {"__builtins__": __builtins__}, {**inst_state, **instance.params})):
                        continue
                except Exception:
                    continue

            return True  # Found at least one viable instance

        return False

    return check


def build_state_machine(
    spec: FizzSpec,
    registry: DriverRegistry,
    surfaces: list[Surface] | None = None,
    sub_models: list[SubModelSpec] | None = None,
    coverage_guided: bool = False,
    progress: ExplorationProgress | None = None,
) -> type[RuleBasedStateMachine]:
    """Build a Hypothesis RuleBasedStateMachine from a .fizz spec.

    Args:
        spec: Parsed .fizz specification.
        registry: DriverRegistry with action implementations registered.
        surfaces: Which surfaces to test. If None, uses all registered surfaces.
        sub_models: Sub-model configurations to flatten into the state machine.
        coverage_guided: If True, use hypothesis.target() to maximize
            state-transition coverage across test cases.
        progress: Optional progress reporter for live stats during exploration.

    Returns:
        A RuleBasedStateMachine subclass ready for Hypothesis to run.
    """
    attrs: dict[str, Any] = {}
    sub_models = sub_models or []
    tracker = CoverageTracker() if coverage_guided else None

    # Track which parent actions trigger sub-model lifecycle
    lifecycle_actions: dict[str, list[str]] = {}  # action_name -> [sm_name, ...]
    for sm in sub_models:
        lifecycle_actions.setdefault(sm.created_by, []).append(sm.name)
        lifecycle_actions.setdefault(sm.destroyed_by, []).append(sm.name)

    # --- Initialize ---

    def spectral_init(self: Any) -> None:
        _reset_unique_counters()
        self._model = ModelState(spec)
        self._model.initialize()
        self._registry = registry
        self._surfaces = surfaces
        self._step_count = 0
        self._coverage = tracker
        self._progress = progress

        if tracker is not None:
            tracker.reset_case()
        if progress is not None:
            progress.on_case_start()

        # Set up sub-model managers
        for sm in sub_models:
            mgr = SubModelManager(
                name=sm.name,
                spec=sm.spec,
                instance_var=sm.instance_var,
                ready_when=sm.ready_when,
                param_mapping=sm.param_mapping,
            )
            mgr.created_by = sm.created_by
            mgr.destroyed_by = sm.destroyed_by
            self._model.add_sub_model(mgr)

    attrs["spectral_init"] = initialize()(spectral_init)

    # --- Parent Rules (one per non-Init action) ---

    actions = [a for a in spec.actions if a.name != "Init"]

    for action in actions:
        static_strategies, dynamic_nondets = nondets_to_strategies(action.nondets)

        nondet_vars = {nd.variable for nd in action.nondets}
        guard_is_state_only = (
            action.guard is not None
            and not _guard_references_nondets(action.guard, nondet_vars)
        )
        has_choice_guard = action.guard is not None and not guard_is_state_only

        # Check if this action triggers sub-model lifecycle
        triggers_lifecycle = action.name in lifecycle_actions
        method = _make_parent_rule(
            action, registry, surfaces, dynamic_nondets, has_choice_guard, triggers_lifecycle,
            observables=spec.observables or None,
        )

        needs_precondition = bool(dynamic_nondets) or guard_is_state_only
        if needs_precondition:
            check = _make_precondition_check(action, dynamic_nondets, guard_is_state_only)
            method = precondition(check)(method)

        ruled = rule(**static_strategies)(method)
        attrs[action.name] = ruled

    # --- Sub-model Rules ---

    for sm in sub_models:
        sm_actions = [a for a in sm.spec.actions if a.name != "Init"]

        for action in sm_actions:
            static_strategies, dynamic_nondets = nondets_to_strategies(action.nondets)

            nondet_vars = {nd.variable for nd in action.nondets}
            guard_is_state_only = (
                action.guard is not None
                and not _guard_references_nondets(action.guard, nondet_vars)
            )
            has_choice_guard = action.guard is not None and not guard_is_state_only

            method = _make_sub_model_rule(
                sm.name, action, registry, surfaces, dynamic_nondets, has_choice_guard,
                sm_spec=sm.spec,
            )

            # Sub-model actions always need a precondition (instance must exist and be ready)
            sm_check = _make_sub_model_precondition(
                sm.name, action, dynamic_nondets, guard_is_state_only,
            )
            method = precondition(sm_check)(method)

            ruled = rule(**static_strategies)(method)
            # Prefix sub-model action names to avoid collisions
            attrs[f"{sm.name}__{action.name}"] = ruled

    # --- Invariants (parent) ---

    for inv in spec.invariants:
        check = _make_invariant(inv.name, include_sub_models=False)
        attrs[f"check_{inv.name}"] = invariant()(check)

    # --- Invariants (sub-models) ---

    for sm in sub_models:
        for inv in sm.spec.invariants:
            check = _make_sub_model_invariant(sm.name, inv.name)
            attrs[f"check_{sm.name}__{inv.name}"] = invariant()(check)

    # --- Combined invariant check ---

    if sub_models:
        check = _make_invariant("__all__", include_sub_models=True)
        attrs["check___sub_model_invariants"] = invariant()(check)

    # --- Teardown ---

    def teardown(self: Any) -> None:
        # Report coverage to Hypothesis optimizer
        if self._coverage is not None:
            try:
                target(float(self._coverage.case_coverage()), label="transition_coverage")
                target(float(self._coverage.new_coverage()), label="new_coverage")
            except Exception:
                pass  # target() errors shouldn't break teardown
            self._coverage.commit_case()

        # Report progress
        if self._progress is not None:
            self._progress.on_case_end()

        try:
            loop = _get_event_loop()
            if loop.is_closed():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
            loop.run_until_complete(self._registry.teardown_all())
        except Exception:
            pass

    attrs["teardown"] = teardown

    # Use a unique name to avoid Hypothesis class/database collisions
    import hashlib
    content_hash = hashlib.md5(spec.source.encode()).hexdigest()[:8]
    class_name = f"SpectralExplorer_{content_hash}"
    cls = type(class_name, (RuleBasedStateMachine,), attrs)
    cls._spectral_coverage = tracker  # type: ignore[attr-defined]
    cls._spectral_progress = progress  # type: ignore[attr-defined]
    return cls


def _make_parent_rule(
    action: ActionDef,
    registry: DriverRegistry,
    surfaces: list[Surface] | None,
    dynamic_nondets: list[Any],
    has_choice_guard: bool,
    triggers_lifecycle: bool,
    observables: set[str] | None = None,
) -> Any:
    """Create a rule for a parent-level action."""

    def method(self: Any, **kwargs: Any) -> None:
        # Resolve dynamic nondets from parent state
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

            assume(len(domain_list) > 0)
            kwargs[nd.variable] = random.choice(domain_list)

        # Check choice-dependent guard
        if has_choice_guard and action.guard is not None:
            env = {**self._model._state, **kwargs}
            try:
                guard_ok = bool(eval(action.guard, {"__builtins__": __builtins__}, env))
            except Exception:
                guard_ok = False
            assume(guard_ok)

        # Update parent model state
        self._model.apply_action(action.name, kwargs)
        self._step_count += 1

        # Record coverage and progress
        if self._coverage is not None:
            self._coverage.record(action.name, self._model._state)
        if self._progress is not None:
            self._progress.on_action(action.name)

        # Notify sub-models of lifecycle events
        if triggers_lifecycle:
            self._model.notify_sub_models(action.name, kwargs)

        # Execute through real system
        _execute_stubs(action.name, kwargs, registry, surfaces, self)

        # Verify observations if declared
        if action.observe and observables:
            _execute_observations(
                observe_clauses=action.observe,
                observables=observables,
                model_name="__parent__",
                expected_state=dict(self._model._state),
                observer_params=kwargs,
                registry=registry,
                surfaces=surfaces,
            )

    method.__name__ = action.name
    method.__qualname__ = action.name
    return method


def _make_sub_model_rule(
    sm_name: str,
    action: ActionDef,
    registry: DriverRegistry,
    surfaces: list[Surface] | None,
    dynamic_nondets: list[Any],
    has_choice_guard: bool,
    sm_spec: FizzSpec | None = None,
) -> Any:
    """Create a rule for a sub-model action.

    Picks a random ready instance, resolves nondets against its state,
    and applies the action to that instance.
    """

    def method(self: Any, **kwargs: Any) -> None:
        sm = self._model.get_sub_model(sm_name)
        parent_state = dict(self._model._state)

        # Pick a random ready instance
        ready_keys = [k for k in sm.instance_keys() if sm.is_ready(k, parent_state)]
        assume(len(ready_keys) > 0)
        instance_key = random.choice(ready_keys)
        instance = sm.get_instance(instance_key)

        # Resolve dynamic nondets from instance state
        for nd in dynamic_nondets:
            try:
                domain = eval(
                    nd.domain_expr,
                    {"__builtins__": __builtins__},
                    {**instance._state, **instance.params},
                )
                domain_list = list(domain)
            except Exception:
                domain_list = []

            assume(len(domain_list) > 0)
            kwargs[nd.variable] = random.choice(domain_list)

        # Check choice-dependent guard against instance state
        if has_choice_guard and action.guard is not None:
            env = {**instance._state, **instance.params, **kwargs}
            try:
                guard_ok = bool(eval(action.guard, {"__builtins__": __builtins__}, env))
            except Exception:
                guard_ok = False
            assume(guard_ok)

        # Update instance state
        instance.apply_action(action.name, kwargs)
        self._step_count += 1

        # Record coverage and progress (use sub-model-qualified action name)
        qualified_name = f"{sm_name}__{action.name}"
        if self._coverage is not None:
            self._coverage.record(qualified_name, instance._state)
        if self._progress is not None:
            self._progress.on_action(qualified_name)

        # Execute through real system
        # Sub-model stubs may need instance context — pass instance params
        stub_kwargs = {**instance.params, **kwargs}
        _execute_stubs(action.name, stub_kwargs, registry, surfaces, self)

        # Verify observations if declared
        if action.observe and sm_spec and sm_spec.observables:
            _execute_observations(
                observe_clauses=action.observe,
                observables=sm_spec.observables,
                model_name=sm_name,
                expected_state=dict(instance._state),
                observer_params=stub_kwargs,
                registry=registry,
                surfaces=surfaces,
            )

    method.__name__ = f"{sm_name}__{action.name}"
    method.__qualname__ = f"{sm_name}__{action.name}"
    return method


def _execute_stubs(
    action_name: str,
    kwargs: dict[str, Any],
    registry: DriverRegistry,
    surfaces: list[Surface] | None,
    machine: Any,
) -> None:
    """Execute action stubs through the driver registry.

    Filters kwargs to only include parameters the stub actually accepts,
    so sub-model instance params (e.g. namespace) don't cause TypeErrors
    when passed to stubs that don't declare them.
    """
    available = registry.surfaces_for(action_name)
    if not available:
        return

    target_surfaces = surfaces if surfaces else available
    for surface in target_surfaces:
        if surface not in available:
            continue
        bound = registry.get(action_name, surface)

        # Filter kwargs to match stub signature
        sig = inspect.signature(bound.impl)
        accepted = set(sig.parameters.keys()) - {"self", "driver"}
        has_var_keyword = any(
            p.kind == inspect.Parameter.VAR_KEYWORD
            for p in sig.parameters.values()
        )
        if has_var_keyword:
            filtered = kwargs
        else:
            filtered = {k: v for k, v in kwargs.items() if k in accepted}

        result = _get_event_loop().run_until_complete(
            bound(**filtered)
        )
        if not result.success:
            raise AssertionError(
                f"Action {action_name} failed on {surface.value}: {result.error}"
            )


def _execute_observations(
    observe_clauses: list[ObserveClause],
    observables: set[str],
    model_name: str,
    expected_state: dict[str, Any],
    observer_params: dict[str, Any],
    registry: DriverRegistry,
    surfaces: list[Surface] | None,
    poll_interval: float = 2.0,
) -> None:
    """Poll observer stubs until observed state matches model expectations.

    For each observe clause, queries the registered observer(s) and compares
    the returned values against the model's expected state. Retries up to
    the clause's timeout_seconds before failing.

    Args:
        observe_clauses: List of ObserveClause from the action definition.
        observables: Set of variable names declared observable in the spec.
        model_name: Model identifier for observer lookup (e.g. "argocd_instance").
        expected_state: The model's state after the action executed.
        observer_params: Parameters to pass to the observer (e.g. instance_name, namespace).
        registry: DriverRegistry with observer implementations.
        surfaces: Which surfaces to check. None = all registered.
        poll_interval: Seconds between observation retries.
    """
    available = registry.observers_for(model_name)
    if not available:
        return

    target_surfaces = surfaces if surfaces else available
    active_surfaces = [s for s in target_surfaces if s in available]
    if not active_surfaces:
        return

    loop = _get_event_loop()

    for clause in observe_clauses:
        # Only observe variables that are declared observable
        vars_to_check = [v for v in clause.variables if v in observables]
        if not vars_to_check:
            continue

        deadline = time.monotonic() + clause.timeout_seconds
        last_observed: dict[str, Any] = {}
        last_mismatches: dict[str, tuple[Any, Any]] = {}

        while True:
            for surface in active_surfaces:
                bound = registry.get_observer(model_name, surface)

                # Filter params to match observer signature
                sig = inspect.signature(bound.impl)
                accepted = set(sig.parameters.keys()) - {"self", "driver"}
                has_var_keyword = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD
                    for p in sig.parameters.values()
                )
                if has_var_keyword:
                    filtered = observer_params
                else:
                    filtered = {
                        k: v for k, v in observer_params.items() if k in accepted
                    }

                observed = loop.run_until_complete(bound(**filtered))
                last_observed.update(observed)

            # Check all requested variables
            last_mismatches = {}
            for var in vars_to_check:
                if var not in last_observed:
                    continue  # Observer didn't return this var — skip
                expected = expected_state.get(var)
                actual = last_observed[var]
                if actual != expected:
                    last_mismatches[var] = (expected, actual)

            if not last_mismatches:
                break  # All match

            if time.monotonic() >= deadline:
                mismatch_details = "; ".join(
                    f"{var}: expected {exp!r}, observed {act!r}"
                    for var, (exp, act) in last_mismatches.items()
                )
                raise AssertionError(
                    f"Observation mismatch after {clause.timeout_seconds}s on "
                    f"model '{model_name}': {mismatch_details}"
                )

            time.sleep(poll_interval)


def _make_invariant(inv_name: str, include_sub_models: bool = False) -> Any:
    """Create an invariant check method."""

    def check(self: Any) -> None:
        if include_sub_models:
            violation = self._model.check_all_invariants()
        else:
            violation = self._model.check_invariants()
        if violation is not None:
            state = self._model.state
            msg = (f"Invariant '{violation}' violated after {self._step_count} steps.\n"
                   f"Model state: {state}")
            if self._progress is not None:
                self._progress.on_error(f"Invariant '{violation}' at step {self._step_count}")
            raise AssertionError(msg)

    check.__name__ = f"check_{inv_name}"
    check.__qualname__ = f"check_{inv_name}"
    return check


def _make_sub_model_invariant(sm_name: str, inv_name: str) -> Any:
    """Create an invariant check for a specific sub-model invariant."""

    def check(self: Any) -> None:
        sm = self._model.get_sub_model(sm_name)
        result = sm.check_all_invariants()
        if result is not None:
            instance_key, violation = result
            raise AssertionError(
                f"Sub-model invariant '{sm_name}[{instance_key}].{violation}' "
                f"violated after {self._step_count} steps."
            )

    check.__name__ = f"check_{sm_name}__{inv_name}"
    check.__qualname__ = f"check_{sm_name}__{inv_name}"
    return check
