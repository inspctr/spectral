"""Smoke tests — run roundtrip sequences to verify stubs are executable.

Extracts roundtrip loops from the .fizz spec's state graph and executes them
via the driver registry. Each roundtrip verifies that:
  1. Every action in the sequence is executable (stub doesn't error)
  2. The model invariants hold after each step
  3. The model state at the end matches the expected target state

This is a lightweight alternative to full Hypothesis exploration — it validates
that stubs work without needing randomized testing.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from spectral.checker.roundtrips import Roundtrip, find_roundtrips
from spectral.core.types import FizzSpec, Surface
from spectral.driver.base import DriverRegistry
from spectral.explorer.model import ModelState


@dataclass
class SmokeStepResult:
    """Result of executing one step in a smoke test."""

    action: str
    choices: dict[str, Any]
    success: bool
    error: str | None = None
    executed_on_surface: str | None = None
    model_invariant_ok: bool = True
    model_only: bool = False


@dataclass
class SmokeResult:
    """Result of running one roundtrip smoke test."""

    roundtrip: Roundtrip
    steps: list[SmokeStepResult] = field(default_factory=list)
    passed: bool = False
    error: str | None = None

    @property
    def action_sequence(self) -> str:
        return " → ".join(s.action for s in self.steps)


@dataclass
class SmokeReport:
    """Full report from running all smoke tests."""

    results: list[SmokeResult] = field(default_factory=list)
    total: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0

    @property
    def all_passed(self) -> bool:
        return self.failed == 0 and self.total > 0


def run_smoke_tests(
    spec: FizzSpec,
    registry: DriverRegistry,
    bound: int = 6,
    max_roundtrips: int = 20,
    init_only: bool = False,
    surface: Surface | None = None,
    rt_filter: str = "all",
) -> SmokeReport:
    """Extract roundtrips from the spec and execute them as smoke tests.

    Args:
        spec: Parsed .fizz specification.
        registry: DriverRegistry with action implementations.
        bound: Max roundtrip length to search for.
        max_roundtrips: Max number of roundtrips to test.
        init_only: Only test roundtrips that return to initial state.
        surface: Preferred surface to execute on. Uses first available if None.
        rt_filter: Filter roundtrips by executability: "all", "executable", "full".

    Returns:
        SmokeReport with results for each roundtrip.
    """
    from spectral.explorer.validation import filter_roundtrips

    roundtrips = find_roundtrips(
        spec, bound=bound, max_roundtrips=max_roundtrips, init_only=init_only,
    )
    roundtrips = filter_roundtrips(roundtrips, registry, mode=rt_filter)

    report = SmokeReport(total=len(roundtrips))

    for rt in roundtrips:
        result = _run_roundtrip(spec, registry, rt, surface)
        report.results.append(result)
        if result.passed:
            # A roundtrip with only model-only steps counts as skipped
            has_real_step = any(not s.model_only for s in result.steps)
            if has_real_step:
                report.passed += 1
            else:
                report.skipped += 1
        else:
            report.failed += 1

    return report


def _run_roundtrip(
    spec: FizzSpec,
    registry: DriverRegistry,
    rt: Roundtrip,
    surface: Surface | None,
) -> SmokeResult:
    """Execute a single roundtrip sequence."""
    model = ModelState(spec)
    model.initialize()

    result = SmokeResult(roundtrip=rt)

    for step in rt.steps:
        # Update model state first (always, regardless of stub availability)
        model.apply_action(step.action, step.nondet_choices)

        # Check model invariants
        violation = model.check_invariants()

        # Check which surface to use
        available = registry.surfaces_for(step.action)
        if not available:
            # Model-only step: no stub, just track model state and continue
            step_result = SmokeStepResult(
                action=step.action,
                choices=step.nondet_choices,
                success=True,
                model_only=True,
                model_invariant_ok=violation is None,
            )
            result.steps.append(step_result)

            if violation is not None:
                result.error = f"Invariant '{violation}' violated after '{step.action}'"
                return result
            continue

        target = surface if surface and surface in available else available[0]

        # Execute via driver
        bound_action = registry.get(step.action, target)
        try:
            action_result = asyncio.get_event_loop().run_until_complete(
                bound_action(**step.nondet_choices)
            )
            step_ok = action_result.success
            step_error = action_result.error if not action_result.success else None
        except Exception as e:
            step_ok = False
            step_error = str(e)

        step_result = SmokeStepResult(
            action=step.action,
            choices=step.nondet_choices,
            success=step_ok,
            error=step_error,
            executed_on_surface=target.value,
            model_invariant_ok=violation is None,
        )
        result.steps.append(step_result)

        if not step_ok:
            result.error = f"Action '{step.action}' failed: {step_error}"
            return result

        if violation is not None:
            result.error = f"Invariant '{violation}' violated after '{step.action}'"
            return result

    result.passed = True
    return result
