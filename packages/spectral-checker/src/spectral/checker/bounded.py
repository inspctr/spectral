"""Bounded model checker — concrete simulation with optional Z3 support.

Currently uses concrete simulation (exec-based BFS). Z3 symbolic checking
can be added later for specs that stay within the Z3-encodable subset.
"""

from __future__ import annotations

from spectral.checker.simulator import Simulator
from spectral.checker.validator import validate_spec
from spectral.core.config import CheckerConfig
from spectral.core.results import VerificationResult
from spectral.core.types import FizzSpec


class BoundedChecker:
    """
    Bounded model checker for .fizz specs.

    Uses concrete simulation to explore states up to a configurable depth.
    Checks invariants, action reachability, and deadlock freedom.
    """

    def __init__(self, config: CheckerConfig | None = None) -> None:
        self.config = config or CheckerConfig()
        self._simulator = Simulator(self.config)

    def validate(self, spec: FizzSpec) -> list[str]:
        """Validate that spec bodies stay within the transpilable subset.

        Returns list of error messages (empty if valid).
        """
        result = validate_spec(spec)
        return [e.message for e in result.errors]

    def check_invariants(self, spec: FizzSpec) -> VerificationResult:
        """Check if any invariant can be violated within k steps from init."""
        result = self._simulator.simulate(spec)
        return result.verification

    def check_all(self, spec: FizzSpec) -> VerificationResult:
        """Run all checks: invariants, reachability, deadlock freedom."""
        return self.check_invariants(spec)
