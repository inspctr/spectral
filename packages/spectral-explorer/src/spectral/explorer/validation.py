"""Validation — checks that stubs match the spec they implement.

Validates:
  - Stub parameter names match the spec's `any` variable names for each action
  - All stubbed actions exist in the spec
  - Roundtrip executability classification
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any

from spectral.checker.roundtrips import Roundtrip
from spectral.core.types import FizzSpec, Surface
from spectral.driver.base import DriverRegistry
from spectral.driver.decorators import get_action_impl_meta


@dataclass
class StubMismatch:
    """A mismatch between a stub's parameters and the spec's nondet variables."""

    action_name: str
    surface: Surface
    stub_params: list[str]
    spec_nondets: list[str]
    error: str


@dataclass
class ValidationReport:
    """Result of validating stubs against a spec."""

    mismatches: list[StubMismatch]
    warnings: list[str]

    @property
    def ok(self) -> bool:
        return len(self.mismatches) == 0


def validate_stubs_against_spec(
    spec: FizzSpec,
    registry: DriverRegistry,
    extra_specs: list[FizzSpec] | None = None,
    injected_params: set[str] | None = None,
) -> ValidationReport:
    """Check that registered stub signatures match the spec's nondet bindings.

    For each action that has both nondets in the spec and a registered stub,
    verifies that the stub's parameters (excluding 'driver' and 'self')
    match the spec's `any` variable names.

    Args:
        spec: Parsed .fizz specification (parent).
        registry: DriverRegistry with stubs registered.
        extra_specs: Additional specs to validate against (e.g. sub-model specs).
        injected_params: Parameter names injected by the framework (e.g.
            sub-model instance_var and param_mapping keys) that stubs may
            accept but aren't nondet variables.

    Returns:
        ValidationReport with any mismatches found.
    """
    mismatches: list[StubMismatch] = []
    warnings: list[str] = []
    injected = injected_params or set()

    # Build action name -> nondet variable names map from all specs
    action_nondets: dict[str, list[str]] = {}
    action_names_in_spec = set()
    all_specs = [spec] + (extra_specs or [])
    for s in all_specs:
        for action in s.actions:
            action_names_in_spec.add(action.name)
            if action.nondets:
                action_nondets[action.name] = [nd.variable for nd in action.nondets]

    # Check each registered stub
    for action_name, surface in registry.all_bindings():
        # Warn if stub action doesn't exist in spec
        if action_name not in action_names_in_spec:
            warnings.append(
                f"Stub '{action_name}' ({surface.value}) has no matching action in the spec."
            )
            continue

        # Get the stub function's parameters
        impl = registry._impls.get((action_name, surface))
        if impl is None:
            continue

        sig = inspect.signature(impl)
        stub_params = [
            name for name in sig.parameters
            if name not in ("self", "driver")
        ]

        # Get spec nondet variables
        spec_vars = action_nondets.get(action_name, [])

        if not spec_vars:
            # Action has no nondets — stub shouldn't expect params (except injected)
            non_injected = [p for p in stub_params if p not in injected]
            if non_injected:
                mismatches.append(StubMismatch(
                    action_name=action_name,
                    surface=surface,
                    stub_params=stub_params,
                    spec_nondets=spec_vars,
                    error=(
                        f"Stub expects parameters {stub_params} but action "
                        f"'{action_name}' has no `any` bindings in the spec."
                    ),
                ))
            continue

        # Check that stub params match spec nondets
        stub_set = set(stub_params)
        spec_set = set(spec_vars)

        missing_in_stub = spec_set - stub_set
        extra_in_stub = stub_set - spec_set - injected

        if missing_in_stub or extra_in_stub:
            parts = []
            if missing_in_stub:
                parts.append(f"missing from stub: {sorted(missing_in_stub)}")
            if extra_in_stub:
                parts.append(f"extra in stub: {sorted(extra_in_stub)}")

            mismatches.append(StubMismatch(
                action_name=action_name,
                surface=surface,
                stub_params=stub_params,
                spec_nondets=spec_vars,
                error=f"Parameter mismatch for '{action_name}': {'; '.join(parts)}",
            ))

    # Warn about spec actions that have nondets but no registered stubs.
    # Actions with `any` bindings are typically user-facing and need stubs
    # to actually execute against the system under test.
    stubbed_actions = {name for name, _ in registry.all_bindings()}
    for action_name, nondet_vars in action_nondets.items():
        if action_name == "Init":
            continue
        if action_name not in stubbed_actions and nondet_vars:
            warnings.append(
                f"Action '{action_name}' has parameters ({', '.join(nondet_vars)}) "
                f"but no stub — it will only update model state, not the real system."
            )

    return ValidationReport(mismatches=mismatches, warnings=warnings)


def classify_roundtrip(
    rt: Roundtrip,
    registry: DriverRegistry,
) -> str:
    """Classify a roundtrip by how executable it is.

    Returns:
        "full" — all actions have stubs
        "partial" — some actions have stubs, some are model-only
        "model_only" — no actions have stubs
    """
    has_stub = 0
    for step in rt.steps:
        if registry.surfaces_for(step.action):
            has_stub += 1

    if has_stub == len(rt.steps):
        return "full"
    elif has_stub > 0:
        return "partial"
    else:
        return "model_only"


def filter_roundtrips(
    roundtrips: list[Roundtrip],
    registry: DriverRegistry,
    mode: str = "all",
) -> list[Roundtrip]:
    """Filter roundtrips by executability.

    Args:
        roundtrips: List of roundtrips to filter.
        registry: DriverRegistry with stubs registered.
        mode: Filter mode:
            "all" — return all roundtrips (default)
            "executable" — return only roundtrips with at least one stubbed action
            "full" — return only roundtrips where all actions have stubs

    Returns:
        Filtered list of roundtrips.
    """
    if mode == "all":
        return roundtrips

    result = []
    for rt in roundtrips:
        cls = classify_roundtrip(rt, registry)
        if mode == "executable" and cls in ("full", "partial"):
            result.append(rt)
        elif mode == "full" and cls == "full":
            result.append(rt)

    return result
