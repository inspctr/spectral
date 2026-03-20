"""Result types produced by Spectral components."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spectral.core.types import Surface


@dataclass
class TraceStep:
    """A single step in a counterexample trace."""

    action: str
    nondet_choices: dict[str, Any] = field(default_factory=dict)
    state_after: dict[str, Any] = field(default_factory=dict)


@dataclass
class CounterexampleTrace:
    """A trace demonstrating an invariant violation."""

    steps: list[TraceStep] = field(default_factory=list)
    violated_invariant: str = ""
    final_state: dict[str, Any] = field(default_factory=dict)


@dataclass
class VerificationResult:
    """Result of model checking a .fizz spec."""

    valid: bool
    counterexamples: list[CounterexampleTrace] = field(default_factory=list)
    unreachable_actions: list[str] = field(default_factory=list)
    deadlock_states: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ActionResult:
    """Result of executing an action through a driver."""

    success: bool
    surface: Surface
    response_data: dict[str, Any] | None = None
    error: str | None = None
    duration_ms: float = 0.0
    snapshot: dict[str, Any] | None = None


@dataclass
class ReproStep:
    """A single step in a minimal reproduction sequence."""

    action: str
    surface: Surface
    parameters: dict[str, Any] = field(default_factory=dict)
    description: str = ""


@dataclass
class DiscrepancyReport:
    """Report of a discrepancy found during exploration."""

    title: str
    summary: str
    minimal_steps: list[ReproStep] = field(default_factory=list)
    expected_behavior: str = ""
    actual_behavior: str = ""
    surfaces_tested: list[Surface] = field(default_factory=list)
    cross_surface_consistent: bool = True
    suggested_model_update: str | None = None
