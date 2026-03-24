"""Shared configuration types."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FaultConfig:
    """Configuration for auto-generated fault actions in distributed specs."""

    enabled: list[str] = field(default_factory=lambda: [
        "drop", "reorder", "duplicate", "partition", "crash", "restart",
    ])
    max_drops: int = 3
    max_partitions: int = 2
    max_crashes: int = 2


@dataclass
class CheckerConfig:
    """Configuration for the bounded model checker."""

    bound: int = 20
    timeout_seconds: int = 60
    verbose: bool = False
    unique_pool_size: int = 3
    faults: FaultConfig = field(default_factory=FaultConfig)
