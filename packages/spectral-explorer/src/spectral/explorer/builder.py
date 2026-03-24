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

from spectral.core.config import FaultConfig
from spectral.core.types import ActionDef, FizzSpec, NondetChoice, ObserveClause, ProcessDef, Surface
from spectral.explorer.findings import ActionStep, CommandStep, write_finding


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
from spectral.explorer.model import DistributedModelState, ModelState, SubModelManager
from spectral.explorer.strategies import is_static_domain, nondets_to_strategies, _reset_unique_counters


@dataclass
class SubModelSpec:
    """Parsed sub-model configuration for the builder."""

    name: str
    spec: FizzSpec
    created_by: str
    destroyed_by: str | list[str]
    instance_var: str
    ready_when: str | None = None
    param_mapping: dict[str, str] | None = None
    children: list[SubModelSpec] | None = None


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


def _has_viable_path(
    owner: Any,
    sm_path: list[str],
    depth: int,
    dynamic_nondets: list[NondetChoice],
    guard_expr: str | None,
) -> bool:
    """Recursively check if any viable instance chain exists along sm_path.

    At each level, checks for ready instances. At the leaf level, also checks
    that dynamic nondet domains are non-empty and the guard is satisfied.
    """
    sm_name = sm_path[depth]
    sm = owner.get_sub_model(sm_name)
    parent_state = dict(owner._state)

    ready_keys = [k for k in sm.instance_keys() if sm.is_ready(k, parent_state)]
    if not ready_keys:
        return False

    if depth < len(sm_path) - 1:
        # Not at leaf — recurse to next level
        for key in ready_keys:
            instance = sm.get_instance(key)
            if _has_viable_path(instance, sm_path, depth + 1, dynamic_nondets, guard_expr):
                return True
        return False

    # Leaf level — check action viability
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

        return True

    return False


def _make_sub_model_precondition(
    sm_path: list[str],
    action: ActionDef,
    dynamic_nondets: list[NondetChoice],
    guard_is_state_only: bool,
) -> Any:
    """Create a precondition for a sub-model action at any nesting depth.

    Checks that a viable chain of ready instances exists along sm_path,
    with the leaf instance satisfying nondet domains and guard.
    """
    guard_expr = action.guard if guard_is_state_only else None

    def check(self: Any) -> bool:
        return _has_viable_path(self._model, sm_path, 0, dynamic_nondets, guard_expr)

    return check


def _create_manager(sm: SubModelSpec) -> SubModelManager:
    """Recursively create a SubModelManager with child templates."""
    child_templates = [_create_manager(child) for child in (sm.children or [])]
    mgr = SubModelManager(
        name=sm.name,
        spec=sm.spec,
        instance_var=sm.instance_var,
        ready_when=sm.ready_when,
        param_mapping=sm.param_mapping,
        child_templates=child_templates,
    )
    mgr.created_by = sm.created_by
    mgr.destroyed_by = sm.destroyed_by
    return mgr


def _flatten_sub_models(
    sub_models: list[SubModelSpec],
    parent_path: list[str] | None = None,
) -> list[tuple[list[str], SubModelSpec]]:
    """Flatten nested sub-models into (path, spec) pairs.

    Returns e.g. [
        (["argocd"], argocd_spec),
        (["argocd", "app"], app_spec),
    ]
    """
    parent_path = parent_path or []
    result: list[tuple[list[str], SubModelSpec]] = []
    for sm in sub_models:
        path = parent_path + [sm.name]
        result.append((path, sm))
        if sm.children:
            result.extend(_flatten_sub_models(sm.children, path))
    return result


def build_state_machine(
    spec: FizzSpec,
    registry: DriverRegistry,
    surfaces: list[Surface] | None = None,
    sub_models: list[SubModelSpec] | None = None,
    coverage_guided: bool = False,
    progress: ExplorationProgress | None = None,
    faults: FaultConfig | None = None,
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
        faults: Fault configuration for distributed specs.

    Returns:
        A RuleBasedStateMachine subclass ready for Hypothesis to run.
    """
    if spec.is_distributed:
        return _build_distributed_state_machine(
            spec, registry, surfaces, coverage_guided, progress, faults,
        )
    attrs: dict[str, Any] = {}
    sub_models = sub_models or []
    tracker = CoverageTracker() if coverage_guided else None

    # Track which parent actions trigger sub-model lifecycle
    lifecycle_actions: dict[str, list[str]] = {}  # action_name -> [sm_name, ...]
    for sm in sub_models:
        lifecycle_actions.setdefault(sm.created_by, []).append(sm.name)
        destroyed = sm.destroyed_by if isinstance(sm.destroyed_by, list) else [sm.destroyed_by]
        for d in destroyed:
            lifecycle_actions.setdefault(d, []).append(sm.name)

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
        self._action_log: list[ActionStep] = []

        if tracker is not None:
            tracker.reset_case()
        if progress is not None:
            progress.on_case_start()

        # Set up sub-model managers (recursively includes children)
        for sm in sub_models:
            self._model.add_sub_model(_create_manager(sm))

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

    # --- Sub-model Rules (flattened from all nesting levels) ---

    all_sm_paths = _flatten_sub_models(sub_models)

    for sm_path, sm in all_sm_paths:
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
                sm_path, action, registry, surfaces, dynamic_nondets, has_choice_guard,
                sm_spec=sm.spec,
            )

            # Sub-model actions always need a precondition (instance must exist and be ready)
            sm_check = _make_sub_model_precondition(
                sm_path, action, dynamic_nondets, guard_is_state_only,
            )
            method = precondition(sm_check)(method)

            ruled = rule(**static_strategies)(method)
            # Path-based naming: argocd__app__SyncApp
            qualified = "__".join(sm_path + [action.name])
            attrs[qualified] = ruled

    # --- Invariants (parent) ---

    for inv in spec.invariants:
        check = _make_invariant(inv.name, include_sub_models=False)
        attrs[f"check_{inv.name}"] = invariant()(check)

    # --- Invariants (sub-models at all nesting levels) ---

    for sm_path, sm in all_sm_paths:
        for inv in sm.spec.invariants:
            qualified_sm = "__".join(sm_path)
            check = _make_sub_model_invariant(sm_path, inv.name)
            attrs[f"check_{qualified_sm}__{inv.name}"] = invariant()(check)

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


def _build_distributed_state_machine(
    spec: FizzSpec,
    registry: DriverRegistry,
    surfaces: list[Surface] | None = None,
    coverage_guided: bool = False,
    progress: ExplorationProgress | None = None,
    faults: FaultConfig | None = None,
) -> type[RuleBasedStateMachine]:
    """Build a state machine from a distributed .fizz spec.

    Flattens process actions into rules named "Process__Action".
    Adds fault rules (drop, partition, crash, restart) as configured.
    Receive-based actions get preconditions checking message availability.
    """
    attrs: dict[str, Any] = {}
    tracker = CoverageTracker() if coverage_guided else None
    effective_faults = faults or FaultConfig(enabled=[])

    # --- Initialize ---

    def spectral_init(self: Any) -> None:
        _reset_unique_counters()
        self._model = DistributedModelState(spec, effective_faults)
        self._model.initialize()
        self._registry = registry
        self._surfaces = surfaces
        self._step_count = 0
        self._coverage = tracker
        self._progress = progress
        self._action_log: list[ActionStep] = []

        if tracker is not None:
            tracker.reset_case()
        if progress is not None:
            progress.on_case_start()

    attrs["spectral_init"] = initialize()(spectral_init)

    # --- Process action rules ---

    for proc_def in spec.processes:
        for action in proc_def.actions:
            action_label = f"{proc_def.name}.{action.name}"
            static_strategies, dynamic_nondets = nondets_to_strategies(action.nondets)

            nondet_vars = {nd.variable for nd in action.nondets}
            guard_is_state_only = (
                action.guard is not None
                and not _guard_references_nondets(action.guard, nondet_vars)
            )
            has_choice_guard = action.guard is not None and not guard_is_state_only

            method = _make_distributed_rule(
                proc_def, action, action_label, registry, surfaces,
                dynamic_nondets, has_choice_guard,
            )

            # Precondition: process exists, not crashed, receive has messages, domains non-empty
            pre_check = _make_distributed_precondition(
                proc_def, action, action_label, dynamic_nondets, guard_is_state_only,
            )
            method = precondition(pre_check)(method)

            ruled = rule(**static_strategies)(method)
            qualified = f"{proc_def.name}__{action.name}"
            attrs[qualified] = ruled

    # --- Fault rules ---

    if any(f in effective_faults.enabled for f in ["drop", "partition", "crash", "restart"]):
        fault_method = _make_fault_rule(effective_faults)
        fault_pre = _make_fault_precondition()
        fault_method = precondition(fault_pre)(fault_method)
        attrs["Fault__action"] = rule()(fault_method)

    # --- Invariants ---

    # Global invariants
    for inv in spec.invariants:
        check = _make_distributed_invariant(inv.name)
        attrs[f"check_{inv.name}"] = invariant()(check)

    # Per-process invariants
    for proc_def in spec.processes:
        for inv in proc_def.invariants:
            check = _make_distributed_invariant(f"{proc_def.name}__{inv.name}")
            attrs[f"check_{proc_def.name}__{inv.name}"] = invariant()(check)

    # Combined invariant
    check = _make_distributed_invariant("__all__")
    attrs["check___all_invariants"] = invariant()(check)

    # --- Teardown ---

    def teardown(self: Any) -> None:
        if self._coverage is not None:
            try:
                target(float(self._coverage.case_coverage()), label="transition_coverage")
                target(float(self._coverage.new_coverage()), label="new_coverage")
            except Exception:
                pass
            self._coverage.commit_case()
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

    import hashlib
    content_hash = hashlib.md5(spec.source.encode()).hexdigest()[:8]
    class_name = f"SpectralDistributed_{content_hash}"
    cls = type(class_name, (RuleBasedStateMachine,), attrs)
    cls._spectral_coverage = tracker  # type: ignore[attr-defined]
    cls._spectral_progress = progress  # type: ignore[attr-defined]
    return cls


def _make_distributed_precondition(
    proc_def: ProcessDef,
    action: ActionDef,
    action_label: str,
    dynamic_nondets: list[NondetChoice],
    guard_is_state_only: bool,
) -> Any:
    """Create a precondition for a distributed process action."""
    guard_expr = action.guard if guard_is_state_only else None

    def check(self: Any) -> bool:
        model: DistributedModelState = self._model
        instance_ids = model._get_instance_ids(proc_def)

        for proc_id in instance_ids:
            if proc_id in model._crashed:
                continue
            proc_state = model._processes.get(proc_id, {})

            # Check receive precondition
            recv_info = model.detect_receive(action.body)
            if recv_info:
                ch_name, _ = recv_info
                if ch_name not in model._channels or not model._channels[ch_name].can_receive(proc_id):
                    continue

            # Check dynamic nondet domains
            env = {**proc_state}
            if proc_def.parameter:
                env[proc_def.parameter] = proc_id
            domains_ok = True
            for nd in dynamic_nondets:
                try:
                    domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, env)
                    if not list(domain):
                        domains_ok = False
                        break
                except Exception:
                    domains_ok = False
                    break
            if not domains_ok:
                continue

            # Check state-only guard
            if guard_expr is not None:
                try:
                    if not bool(eval(guard_expr, {"__builtins__": __builtins__}, env)):
                        continue
                except Exception:
                    continue

            return True
        return False

    return check


def _make_distributed_rule(
    proc_def: ProcessDef,
    action: ActionDef,
    action_label: str,
    registry: DriverRegistry,
    surfaces: list[Surface] | None,
    dynamic_nondets: list[NondetChoice],
    has_choice_guard: bool,
) -> Any:
    """Create a rule for a distributed process action."""

    def method(self: Any, **kwargs: Any) -> None:
        model: DistributedModelState = self._model
        instance_ids = model._get_instance_ids(proc_def)
        # Filter to non-crashed instances
        live = [pid for pid in instance_ids if pid not in model._crashed]
        assume(len(live) > 0)

        # Pick a random viable instance
        random.shuffle(live)
        chosen_pid = None
        recv_option = None

        recv_info = model.detect_receive(action.body)

        for pid in live:
            proc_state = model._processes.get(pid, {})

            # Check receive availability
            if recv_info:
                ch_name, _ = recv_info
                if ch_name not in model._channels:
                    continue
                options = model._channels[ch_name].receive_options(pid)
                if not options:
                    continue
                recv_option = random.choice(options)

            # Resolve dynamic nondets
            env = {**proc_state}
            if proc_def.parameter:
                env[proc_def.parameter] = pid
            all_ok = True
            for nd in dynamic_nondets:
                try:
                    domain = eval(nd.domain_expr, {"__builtins__": __builtins__}, env)
                    domain_list = list(domain)
                except Exception:
                    domain_list = []
                if not domain_list:
                    all_ok = False
                    break
                # Apply where clause
                if nd.where_clause:
                    filtered = []
                    for val in domain_list:
                        wenv = {**env, nd.variable: val}
                        try:
                            if eval(nd.where_clause, {"__builtins__": __builtins__}, wenv):
                                filtered.append(val)
                        except Exception:
                            pass
                    domain_list = filtered
                    if not domain_list:
                        all_ok = False
                        break
                kwargs[nd.variable] = random.choice(domain_list)

            if not all_ok:
                continue

            # Check choice-dependent guard
            if has_choice_guard and action.guard is not None:
                guard_env = {**env, **kwargs}
                try:
                    guard_ok = bool(eval(action.guard, {"__builtins__": __builtins__}, guard_env))
                except Exception:
                    guard_ok = False
                if not guard_ok:
                    continue

            chosen_pid = pid
            break

        assume(chosen_pid is not None)

        model.apply_action(action_label, kwargs, proc_id=chosen_pid, recv_option=recv_option)
        self._step_count += 1

        if self._coverage is not None:
            self._coverage.record(action_label, model.state)
        if self._progress is not None:
            self._progress.on_action(action_label)

        # Execute stubs
        stub_kwargs = dict(kwargs)
        if proc_def.parameter:
            stub_kwargs[proc_def.parameter] = chosen_pid
        qualified_action = f"{proc_def.name}__{action.name}"
        step = ActionStep(action=qualified_action, kwargs=dict(stub_kwargs))
        try:
            step.commands = _execute_stubs(action.name, stub_kwargs, registry, surfaces, self)
        except AssertionError:
            self._action_log.append(step)
            _write_finding_from_log(self)
            raise
        self._action_log.append(step)

    qualified = f"{proc_def.name}__{action.name}"
    method.__name__ = qualified
    method.__qualname__ = qualified
    return method


def _make_fault_rule(faults: FaultConfig) -> Any:
    """Create a single rule that picks a random available fault action."""

    def method(self: Any) -> None:
        model: DistributedModelState = self._model
        available = model.fault_labels()
        assume(len(available) > 0)
        label = random.choice(available)
        model.apply_action(label, {})
        self._step_count += 1

        if self._coverage is not None:
            self._coverage.record(label, model.state)
        if self._progress is not None:
            self._progress.on_action(label)

    method.__name__ = "Fault__action"
    method.__qualname__ = "Fault__action"
    return method


def _make_fault_precondition() -> Any:
    """Precondition: at least one fault action is available."""

    def check(self: Any) -> bool:
        return len(self._model.fault_labels()) > 0

    return check


def _make_distributed_invariant(inv_name: str) -> Any:
    """Create an invariant check for a distributed model."""

    def check(self: Any) -> None:
        violation = self._model.check_all_invariants()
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
        step = ActionStep(action=action.name, kwargs=dict(kwargs))
        try:
            step.commands = _execute_stubs(action.name, kwargs, registry, surfaces, self)
        except AssertionError:
            self._action_log.append(step)
            _write_finding_from_log(self)
            raise
        self._action_log.append(step)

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
    sm_path: list[str],
    action: ActionDef,
    registry: DriverRegistry,
    surfaces: list[Surface] | None,
    dynamic_nondets: list[Any],
    has_choice_guard: bool,
    sm_spec: FizzSpec | None = None,
) -> Any:
    """Create a rule for a sub-model action at any nesting depth.

    Navigates the sm_path picking a random ready instance at each level,
    resolves nondets against the leaf instance's state, and applies the action.
    """

    def method(self: Any, **kwargs: Any) -> None:
        # Navigate the path, picking random ready instances at each level
        current: Any = self._model
        instance = None

        for sm_name in sm_path:
            sm = current.get_sub_model(sm_name)
            parent_state = dict(current._state)
            ready_keys = [k for k in sm.instance_keys() if sm.is_ready(k, parent_state)]
            assume(len(ready_keys) > 0)
            instance = sm.get_instance(random.choice(ready_keys))
            current = instance

        leaf = instance

        # Resolve dynamic nondets from leaf instance state
        for nd in dynamic_nondets:
            try:
                domain = eval(
                    nd.domain_expr,
                    {"__builtins__": __builtins__},
                    {**leaf._state, **leaf.params},
                )
                domain_list = list(domain)
            except Exception:
                domain_list = []

            assume(len(domain_list) > 0)
            kwargs[nd.variable] = random.choice(domain_list)

        # Check choice-dependent guard against leaf instance state
        if has_choice_guard and action.guard is not None:
            env = {**leaf._state, **leaf.params, **kwargs}
            try:
                guard_ok = bool(eval(action.guard, {"__builtins__": __builtins__}, env))
            except Exception:
                guard_ok = False
            assume(guard_ok)

        # Update leaf instance state
        leaf.apply_action(action.name, kwargs)
        self._step_count += 1

        # Notify leaf's child sub-models of lifecycle events
        leaf.notify_sub_models(action.name, kwargs)

        # Record coverage and progress (path-qualified action name)
        qualified_name = "__".join(sm_path + [action.name])
        if self._coverage is not None:
            self._coverage.record(qualified_name, leaf._state)
        if self._progress is not None:
            self._progress.on_action(qualified_name)

        # Execute through real system
        stub_kwargs = {**leaf.params, **kwargs}
        qualified_action = "__".join(sm_path + [action.name])
        step = ActionStep(action=qualified_action, kwargs=dict(stub_kwargs))
        try:
            step.commands = _execute_stubs(action.name, stub_kwargs, registry, surfaces, self)
        except AssertionError:
            self._action_log.append(step)
            _write_finding_from_log(self)
            raise
        self._action_log.append(step)

        # Verify observations if declared
        if action.observe and sm_spec and sm_spec.observables:
            _execute_observations(
                observe_clauses=action.observe,
                observables=sm_spec.observables,
                model_name=sm_path[-1],
                expected_state=dict(leaf._state),
                observer_params=stub_kwargs,
                registry=registry,
                surfaces=surfaces,
            )

    qualified = "__".join(sm_path + [action.name])
    method.__name__ = qualified
    method.__qualname__ = qualified
    return method


def _write_finding_from_log(machine: Any) -> None:
    """Write a finding from the state machine's action log on failure.

    Called when _execute_stubs raises an AssertionError. Determines the
    output directory from the machine's progress reporter or defaults to cwd.
    """
    from pathlib import Path
    import traceback

    action_log: list[ActionStep] = getattr(machine, "_action_log", [])
    if not action_log:
        return

    failing_step = action_log[-1]
    error_message = ""
    # Extract error from the current exception context
    import sys
    exc = sys.exc_info()[1]
    if exc:
        error_message = str(exc)

    # Determine output directory
    progress = getattr(machine, "_progress", None)
    if progress and hasattr(progress, "state_file") and progress.state_file:
        output_dir = progress.state_file.parent.parent
    else:
        output_dir = Path(".")

    try:
        finding_dir = write_finding(
            output_dir=output_dir,
            action_log=action_log,
            error_message=error_message,
            failing_action=failing_step.action,
        )
        import sys as _sys
        print(f"\nFinding written to: {finding_dir}", file=_sys.stderr)
    except Exception:
        pass  # Don't let finding output failures mask the real error


def _execute_stubs(
    action_name: str,
    kwargs: dict[str, Any],
    registry: DriverRegistry,
    surfaces: list[Surface] | None,
    machine: Any,
) -> list[CommandStep]:
    """Execute action stubs through the driver registry.

    Filters kwargs to only include parameters the stub actually accepts,
    so sub-model instance params (e.g. namespace) don't cause TypeErrors
    when passed to stubs that don't declare them.

    Returns a list of CommandSteps recorded from CLI drivers during execution.
    """
    commands: list[CommandStep] = []
    available = registry.surfaces_for(action_name)
    if not available:
        return commands

    target_surfaces = surfaces if surfaces else available
    for surface in target_surfaces:
        if surface not in available:
            continue
        bound = registry.get(action_name, surface)

        # Snapshot command log length before execution
        driver = registry._drivers.get(surface)
        log_before = len(driver.command_log) if hasattr(driver, "command_log") else 0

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

        # Capture new commands from driver log
        if hasattr(driver, "command_log"):
            for rec in driver.command_log[log_before:]:
                commands.append(CommandStep(
                    command=rec.command,
                    stdin=rec.stdin,
                    returncode=rec.returncode,
                    stdout=rec.stdout,
                    stderr=rec.stderr,
                ))

        if not result.success:
            raise AssertionError(
                f"Action {action_name} failed on {surface.value}: {result.error}"
            )

    return commands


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


def _check_invariant_at_path(
    owner: Any,
    sm_path: list[str],
    depth: int,
    inv_name: str,
) -> str | None:
    """Recursively check a specific invariant across all instances at sm_path depth."""
    sm_name = sm_path[depth]
    sm = owner.get_sub_model(sm_name)

    if depth < len(sm_path) - 1:
        # Intermediate level — check all instances and recurse
        for key in sm.instance_keys():
            instance = sm.get_instance(key)
            result = _check_invariant_at_path(instance, sm_path, depth + 1, inv_name)
            if result is not None:
                return f"{sm_name}[{key}].{result}"
        return None

    # Leaf level — check the specific invariant across all instances
    for key, instance in sm.instances.items():
        for inv in instance.spec.invariants:
            if inv.name != inv_name:
                continue
            try:
                indented = "\n".join(f"    {line}" for line in inv.body.split("\n"))
                fn_code = f"def __inv__():\n{indented}\n"
                globs: dict[str, Any] = {"__builtins__": __builtins__, **instance._state, **instance.params}
                exec(fn_code, globs)
                result = globs["__inv__"]()
                if result is not None and not bool(result):
                    return f"{sm_name}[{key}].{inv_name}"
            except Exception:
                return f"{sm_name}[{key}].{inv_name}"
    return None


def _make_sub_model_invariant(sm_path: list[str], inv_name: str) -> Any:
    """Create an invariant check for a sub-model invariant at any depth."""

    def check(self: Any) -> None:
        violation = _check_invariant_at_path(self._model, sm_path, 0, inv_name)
        if violation is not None:
            raise AssertionError(
                f"Sub-model invariant '{violation}' "
                f"violated after {self._step_count} steps."
            )

    qualified = "__".join(sm_path)
    check.__name__ = f"check_{qualified}__{inv_name}"
    check.__qualname__ = f"check_{qualified}__{inv_name}"
    return check
