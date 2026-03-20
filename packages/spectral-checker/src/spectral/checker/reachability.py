"""Action reachability analysis — checks if every action can fire from some reachable state."""

from __future__ import annotations

from spectral.checker.simulator import Simulator
from spectral.core.config import CheckerConfig
from spectral.core.types import FizzSpec


def check_reachability(spec: FizzSpec, bound: int = 20) -> list[str]:
    """Return list of action names that are unreachable within the given bound."""
    config = CheckerConfig(bound=bound)
    sim = Simulator(config)
    result = sim.simulate(spec)
    return result.verification.unreachable_actions
