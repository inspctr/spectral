"""Z3 encoder — translates FizzSpec state and transitions into Z3 formulas."""

from __future__ import annotations

from spectral.core.types import ActionDef, FizzSpec, InvariantDef


class NotZ3Encodable(Exception):
    """Raised when a construct cannot be symbolically encoded in Z3."""


class Z3Encoder:
    """
    Encodes FizzSpec state and transitions as Z3 formulas.

    Z3-encodable (fast path):
    - Dict with fixed known keys, scalar values
    - Integer/boolean state variables
    - Arithmetic and comparisons
    - if/else, in-membership for finite sets
    - all()/any() over finite collections

    Falls back to concrete simulation for dynamic dicts, string ops, etc.
    """

    def __init__(self) -> None:
        self._fallback_actions: list[str] = []

    @property
    def fallback_actions(self) -> list[str]:
        """Actions that could not be symbolically encoded."""
        return list(self._fallback_actions)
