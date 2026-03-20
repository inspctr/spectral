"""Snapshot store — capture, compare, and manage golden state snapshots.

Enables a standalone workflow where you can verify individual features
without the full property-based explorer:

    First run:  spectral-driver run --snapshot-create
    Later runs: spectral-driver run  (compares to golden snapshots)
    Updates:    spectral-driver run --snapshot-update
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deepdiff import DeepDiff

from spectral.driver.base import ObservedState


# Kubernetes metadata fields that change on every operation and should
# be ignored during snapshot comparison by default.
K8S_DYNAMIC_FIELDS = frozenset({
    "metadata.uid",
    "metadata.resourceVersion",
    "metadata.creationTimestamp",
    "metadata.generation",
    "metadata.managedFields",
    "status.observedGeneration",
})


@dataclass
class Snapshot:
    """A stored snapshot of observed state."""

    action: str
    step: int
    data: dict[str, Any]
    surface: str
    timestamp: float | None = None


@dataclass
class SnapshotDiff:
    """The difference between expected and actual state."""

    action: str
    step: int
    changed: bool
    diff: dict[str, Any] = field(default_factory=dict)
    summary: str = ""


class SnapshotStore:
    """Manages golden state snapshots on disk.

    Snapshots are stored as JSON files in a directory, keyed by
    action name and step number.
    """

    def __init__(
        self,
        snapshot_dir: Path,
        ignore_fields: frozenset[str] | None = None,
    ) -> None:
        self.snapshot_dir = snapshot_dir
        self.ignore_fields = ignore_fields or K8S_DYNAMIC_FIELDS

    def capture(
        self,
        action: str,
        step: int,
        state: ObservedState,
    ) -> Snapshot:
        """Store a snapshot of observed state after an action."""
        snapshot = Snapshot(
            action=action,
            step=step,
            data=state.data,
            surface=state.surface.value,
            timestamp=state.timestamp,
        )
        self._save(snapshot)
        return snapshot

    def compare(
        self,
        action: str,
        step: int,
        state: ObservedState,
    ) -> SnapshotDiff:
        """Compare observed state to stored snapshot.

        Returns a SnapshotDiff with changed=False if they match,
        or changed=True with a structured diff if they differ.
        """
        stored = self._load(action, step)
        if stored is None:
            return SnapshotDiff(
                action=action,
                step=step,
                changed=True,
                summary="No stored snapshot found (run with --snapshot-create first)",
            )
        return self._diff(stored, state, action, step)

    def has_snapshot(self, action: str, step: int) -> bool:
        """Check if a snapshot exists for this action and step."""
        return self._snapshot_path(action, step).exists()

    def list_snapshots(self) -> list[tuple[str, int]]:
        """List all stored (action, step) pairs."""
        result = []
        if not self.snapshot_dir.exists():
            return result
        for path in sorted(self.snapshot_dir.glob("*.json")):
            parts = path.stem.rsplit("_", 1)
            if len(parts) == 2:
                try:
                    result.append((parts[0], int(parts[1])))
                except ValueError:
                    continue
        return result

    def clear(self) -> int:
        """Remove all stored snapshots. Returns count of files removed."""
        count = 0
        if self.snapshot_dir.exists():
            for path in self.snapshot_dir.glob("*.json"):
                path.unlink()
                count += 1
        return count

    def _diff(
        self,
        stored: Snapshot,
        actual: ObservedState,
        action: str,
        step: int,
    ) -> SnapshotDiff:
        """Structural diff with configurable field ignoring."""
        exclude_paths = set()
        for field_path in self.ignore_fields:
            # Convert dotted paths to DeepDiff format: root['metadata']['uid']
            parts = field_path.split(".")
            dd_path = "root" + "".join(f"['{p}']" for p in parts)
            exclude_paths.add(dd_path)

        diff = DeepDiff(
            stored.data,
            actual.data,
            exclude_paths=exclude_paths,
            ignore_order=True,
        )

        if not diff:
            return SnapshotDiff(action=action, step=step, changed=False)

        # Build a human-readable summary
        summary_parts = []
        if "values_changed" in diff:
            for path, change in diff["values_changed"].items():
                summary_parts.append(
                    f"  {path}: {change['old_value']!r} -> {change['new_value']!r}"
                )
        if "dictionary_item_added" in diff:
            for path in diff["dictionary_item_added"]:
                summary_parts.append(f"  + {path}")
        if "dictionary_item_removed" in diff:
            for path in diff["dictionary_item_removed"]:
                summary_parts.append(f"  - {path}")
        if "iterable_item_added" in diff:
            for path in diff["iterable_item_added"]:
                summary_parts.append(f"  + {path}")
        if "iterable_item_removed" in diff:
            for path in diff["iterable_item_removed"]:
                summary_parts.append(f"  - {path}")

        return SnapshotDiff(
            action=action,
            step=step,
            changed=True,
            diff=dict(diff),
            summary="\n".join(summary_parts) if summary_parts else str(diff),
        )

    def _snapshot_path(self, action: str, step: int) -> Path:
        """File path for a snapshot."""
        return self.snapshot_dir / f"{action}_{step}.json"

    def _save(self, snapshot: Snapshot) -> None:
        """Write a snapshot to disk."""
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        path = self._snapshot_path(snapshot.action, snapshot.step)
        path.write_text(json.dumps({
            "action": snapshot.action,
            "step": snapshot.step,
            "data": snapshot.data,
            "surface": snapshot.surface,
            "timestamp": snapshot.timestamp,
        }, indent=2, default=str))

    def _load(self, action: str, step: int) -> Snapshot | None:
        """Load a snapshot from disk."""
        path = self._snapshot_path(action, step)
        if not path.exists():
            return None
        raw = json.loads(path.read_text())
        return Snapshot(
            action=raw["action"],
            step=raw["step"],
            data=raw["data"],
            surface=raw["surface"],
            timestamp=raw.get("timestamp"),
        )
