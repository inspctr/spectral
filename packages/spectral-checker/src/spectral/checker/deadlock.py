"""Deadlock freedom checking — finds reachable states where no action is enabled."""

from __future__ import annotations

from typing import Any

from spectral.checker.simulator import Simulator
from spectral.core.config import CheckerConfig
from spectral.core.types import FizzSpec


def check_deadlock_freedom(spec: FizzSpec, bound: int = 20) -> list[dict[str, Any]]:
    """Return list of reachable deadlock states (states where no action guard is satisfied)."""
    config = CheckerConfig(bound=bound)
    sim = Simulator(config)
    result = sim.simulate(spec)
    return result.verification.deadlock_states
