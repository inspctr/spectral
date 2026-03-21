"""Translate .fizz nondeterministic choices to Hypothesis strategies.

Maps `any x in expr` to Hypothesis strategies:
  - any name in ["a", "b"]      → st.sampled_from(["a", "b"])
  - any count in [1, 3, 5]      → st.sampled_from([1, 3, 5])
  - any count in range(1, 10)   → st.integers(min_value=1, max_value=9)
  - any flag in [True, False]   → st.booleans()
  - any name in unique("app")   → counter-based string strategy
"""

from __future__ import annotations

import threading
from typing import Any

from hypothesis import strategies as st

from spectral.core.types import NondetChoice

# Thread-safe counter for unique() strategy
_unique_counters: dict[str, int] = {}
_unique_lock = threading.Lock()


def _reset_unique_counters() -> None:
    """Reset all unique counters (called at test initialization)."""
    with _unique_lock:
        _unique_counters.clear()


def _next_unique(prefix: str) -> str:
    """Generate the next unique name for a given prefix."""
    with _unique_lock:
        n = _unique_counters.get(prefix, 0)
        _unique_counters[prefix] = n + 1
        if prefix:
            return f"{prefix}-{n}"
        return f"u{n}"


def _unique_strategy(prefix: str) -> st.SearchStrategy[str]:
    """Create a Hypothesis strategy that produces unique prefixed names.

    Uses a monotonic counter — each draw produces a fresh name.
    Hypothesis can shrink toward lower counter values.
    """
    return st.builds(lambda: _next_unique(prefix))


def is_static_domain(nd: NondetChoice) -> bool:
    """Check if a domain expression can be evaluated without runtime state.

    unique() domains are treated as static — they don't depend on model state.
    """
    if nd.is_unique:
        return True
    try:
        eval(nd.domain_expr, {"__builtins__": __builtins__})
        return True
    except Exception:
        return False


def nondet_to_strategy(nd: NondetChoice) -> st.SearchStrategy[Any]:
    """Convert a single NondetChoice with a static domain to a Hypothesis strategy.

    The domain expression is evaluated to determine the strategy type.
    Raises ValueError if the domain depends on runtime state.
    """
    if nd.is_unique:
        prefix = nd.unique_prefix or nd.variable
        return _unique_strategy(prefix)

    try:
        domain = eval(nd.domain_expr, {"__builtins__": __builtins__})
    except NameError:
        raise ValueError(
            f"Domain for '{nd.variable}' depends on runtime state: {nd.domain_expr}. "
            f"Use nondet_to_deferred_strategy() instead."
        )

    if isinstance(domain, range):
        return st.integers(min_value=domain.start, max_value=domain.stop - 1)

    try:
        domain_list = list(domain)
    except TypeError:
        domain_list = [domain]

    if not domain_list:
        raise ValueError(
            f"Empty domain for nondet '{nd.variable}': {nd.domain_expr}"
        )

    # Special case: [True, False] → booleans
    try:
        if set(domain_list) == {True, False}:
            return st.booleans()
    except TypeError:
        pass  # domain contains unhashable types (e.g. lists)

    return st.sampled_from(domain_list)


def nondets_to_strategies(
    nondets: list[NondetChoice],
) -> tuple[dict[str, st.SearchStrategy[Any]], list[NondetChoice]]:
    """Convert NondetChoices to Hypothesis strategies where possible.

    Returns:
        (static_strategies, dynamic_nondets) — static strategies can be used
        as @rule kwargs, dynamic nondets must be resolved at runtime from
        model state.
    """
    static: dict[str, st.SearchStrategy[Any]] = {}
    dynamic: list[NondetChoice] = []

    for nd in nondets:
        if is_static_domain(nd):
            static[nd.variable] = nondet_to_strategy(nd)
        else:
            dynamic.append(nd)

    return static, dynamic


def nondets_to_fixed_args(
    nondets: list[NondetChoice],
    choices: dict[str, Any],
) -> dict[str, Any]:
    """Extract the subset of choices that correspond to nondet variables.

    Used when executing roundtrip smoke tests with predetermined values.
    """
    return {nd.variable: choices[nd.variable] for nd in nondets if nd.variable in choices}
