"""Shared configuration types."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CheckerConfig:
    """Configuration for the bounded model checker."""

    bound: int = 20
    timeout_seconds: int = 60
    verbose: bool = False
    unique_pool_size: int = 3
