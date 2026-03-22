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

import json
import time
from collections import Counter
from pathlib import Path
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

    def actions_seen(self) -> set[str]:
        """Return set of action names seen across all cases."""
        return {action for action, _ in self._global_seen}

    def save(self, path: Path) -> None:
        """Persist coverage state to a JSON file."""
        # Convert tuples to lists for JSON serialization
        data = {
            "global_seen": [
                [action, list(region)]
                for action, region in self._global_seen
            ],
        }
        path.write_text(json.dumps(data, indent=2))

    def load(self, path: Path) -> None:
        """Restore coverage state from a JSON file."""
        data = json.loads(path.read_text())
        self._global_seen = {
            (entry[0], tuple(tuple(x) if isinstance(x, list) else x for x in entry[1]))
            for entry in data["global_seen"]
        }


class ExplorationProgress:
    """Tracks and reports exploration progress during a Hypothesis run.

    Prints periodic updates showing examples completed, coverage,
    actions exercised, and errors found.
    """

    def __init__(
        self,
        tracker: CoverageTracker | None = None,
        report_interval: int = 10,
        state_file: Path | None = None,
    ) -> None:
        self.tracker = tracker
        self.report_interval = report_interval
        self.state_file = state_file
        self.examples_run = 0
        self.total_steps = 0
        self.action_counts: Counter[str] = Counter()
        self.errors: list[str] = []
        self._start_time = time.monotonic()
        self._last_report_time = self._start_time
        self._interrupted = False

    def on_case_start(self) -> None:
        """Called at the start of each test case."""
        pass

    def on_action(self, action_name: str) -> None:
        """Called after each action executes."""
        self.action_counts[action_name] += 1
        self.total_steps += 1

    def on_case_end(self) -> None:
        """Called at the end of each test case. Prints progress if due."""
        self.examples_run += 1
        now = time.monotonic()
        if now - self._last_report_time >= self.report_interval:
            self._print_progress()
            self._last_report_time = now

    def on_error(self, error: str) -> None:
        """Record an error/invariant violation found during exploration."""
        self.errors.append(error)

    def interrupt(self) -> None:
        """Mark exploration as interrupted (Ctrl+C)."""
        self._interrupted = True

    @property
    def elapsed_seconds(self) -> float:
        return time.monotonic() - self._start_time

    def _print_progress(self) -> None:
        elapsed = self.elapsed_seconds
        mins = int(elapsed) // 60
        secs = int(elapsed) % 60
        cov = self.tracker.total_coverage() if self.tracker else "n/a"
        actions = len(self.action_counts)
        rate = self.examples_run / elapsed if elapsed > 0 else 0

        print(
            f"  [{mins:02d}:{secs:02d}] "
            f"examples={self.examples_run} "
            f"steps={self.total_steps} "
            f"coverage={cov} "
            f"actions={actions} "
            f"errors={len(self.errors)} "
            f"({rate:.1f} ex/s)",
            flush=True,
        )

    def save_state(self) -> None:
        """Save progress state to disk for resume."""
        if self.state_file is None:
            return
        data = {
            "examples_run": self.examples_run,
            "total_steps": self.total_steps,
            "action_counts": dict(self.action_counts),
            "errors": self.errors,
            "elapsed_seconds": self.elapsed_seconds,
        }
        self.state_file.write_text(json.dumps(data, indent=2))
        if self.tracker:
            cov_file = self.state_file.with_suffix(".coverage.json")
            self.tracker.save(cov_file)

    def load_state(self) -> None:
        """Restore progress state from disk."""
        if self.state_file is None or not self.state_file.exists():
            return
        data = json.loads(self.state_file.read_text())
        self.examples_run = data.get("examples_run", 0)
        self.total_steps = data.get("total_steps", 0)
        self.action_counts = Counter(data.get("action_counts", {}))
        self.errors = data.get("errors", [])

        if self.tracker:
            cov_file = self.state_file.with_suffix(".coverage.json")
            if cov_file.exists():
                self.tracker.load(cov_file)

    def print_summary(self) -> None:
        """Print final exploration summary."""
        elapsed = self.elapsed_seconds
        mins = int(elapsed) // 60
        secs = int(elapsed) % 60

        print(f"\n{'=' * 60}")
        if self._interrupted:
            print("  EXPLORATION INTERRUPTED (state saved)")
        print(f"  Duration: {mins}m {secs}s")
        print(f"  Examples: {self.examples_run}")
        print(f"  Steps:    {self.total_steps}")
        if self.tracker:
            print(f"  Coverage: {self.tracker.total_coverage()} unique transitions")

        if self.action_counts:
            print(f"  Actions:  {len(self.action_counts)} distinct")
            # Top 10 most-fired actions
            top = self.action_counts.most_common(10)
            for name, count in top:
                print(f"    {name}: {count}")
            remaining = len(self.action_counts) - len(top)
            if remaining > 0:
                print(f"    ... and {remaining} more")

        if self.errors:
            print(f"  Errors:   {len(self.errors)}")
            for e in self.errors[:5]:
                print(f"    {e}")
            if len(self.errors) > 5:
                print(f"    ... and {len(self.errors) - 5} more")

        print(f"{'=' * 60}\n")
