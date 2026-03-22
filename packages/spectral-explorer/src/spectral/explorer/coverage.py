"""Coverage tracker for guided exploration.

Abstracts model state into coarse-grained "regions" and tracks which
(action, region) transitions have been exercised. Hypothesis's target()
mechanism uses the coverage count to bias search toward unexplored regions.

State abstraction:
  - bools: exact value
  - ints: sign bucket (negative, zero, positive)
  - strings: just "str" (identity doesn't matter for coverage)
  - dicts/lists/sets: cardinality bucket (0, 1, 2, 3+)
  - None: None
  - other: type name

This deliberately loses detail — the goal is to identify structurally
different states (empty vs non-empty collections, zero vs nonzero counters)
rather than distinguish every possible value.
"""

from __future__ import annotations

from typing import Any


def _abstract_value(v: Any) -> Any:
    """Reduce a value to its coverage-relevant abstraction."""
    if isinstance(v, bool):
        return v
    elif isinstance(v, int):
        if v == 0:
            return 0
        return 1 if v > 0 else -1
    elif isinstance(v, float):
        if v == 0.0:
            return 0
        return 1 if v > 0 else -1
    elif isinstance(v, str):
        return "str"
    elif isinstance(v, dict):
        return min(len(v), 3)
    elif isinstance(v, (list, set, frozenset, tuple)):
        return min(len(v), 3)
    elif v is None:
        return None
    else:
        return type(v).__name__


def abstract_state(state: dict[str, Any]) -> tuple[tuple[str, Any], ...]:
    """Convert model state to a hashable region identifier.

    Filters out internal variables (starting with '_') and reduces
    each value to its coverage-relevant abstraction.
    """
    return tuple(
        sorted(
            (k, _abstract_value(v))
            for k, v in state.items()
            if not k.startswith("_")
        )
    )


class CoverageTracker:
    """Tracks (action, state_region) coverage across test cases.

    Each test case reports its transitions. The tracker maintains a global
    set of seen transitions so later test cases can measure how many NEW
    transitions they discovered.
    """

    def __init__(self) -> None:
        self._global_seen: set[tuple[str, tuple]] = set()
        self._case_seen: set[tuple[str, tuple]] = set()

    def reset_case(self) -> None:
        """Start tracking a new test case."""
        self._case_seen = set()

    def record(self, action_name: str, state: dict[str, Any]) -> None:
        """Record that action_name was taken, resulting in the given state."""
        region = abstract_state(state)
        pair = (action_name, region)
        self._case_seen.add(pair)

    def case_coverage(self) -> int:
        """Number of unique (action, region) pairs seen in this test case."""
        return len(self._case_seen)

    def new_coverage(self) -> int:
        """Number of (action, region) pairs in this case not seen globally before."""
        return len(self._case_seen - self._global_seen)

    def commit_case(self) -> None:
        """Merge this case's transitions into the global set."""
        self._global_seen.update(self._case_seen)

    def total_coverage(self) -> int:
        """Total unique (action, region) pairs seen across all cases."""
        return len(self._global_seen)

    def reset(self) -> None:
        """Reset all coverage data."""
        self._global_seen.clear()
        self._case_seen.clear()
