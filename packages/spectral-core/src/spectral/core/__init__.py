"""Spectral core types — shared dataclasses and protocols for all Spectral packages."""

from spectral.core.config import CheckerConfig
from spectral.core.project import ProjectConfig, SurfaceConfig
from spectral.core.results import (
    ActionResult,
    CounterexampleTrace,
    DiscrepancyReport,
    ReproStep,
    TraceStep,
    VerificationResult,
)
from spectral.core.types import (
    ActionDef,
    ActionStub,
    FizzSpec,
    InitBlock,
    InvariantDef,
    NondetChoice,
    Parameter,
    RoleDef,
    Surface,
)

__all__ = [
    "ActionDef",
    "ActionResult",
    "ActionStub",
    "CheckerConfig",
    "CounterexampleTrace",
    "DiscrepancyReport",
    "FizzSpec",
    "InitBlock",
    "InvariantDef",
    "NondetChoice",
    "Parameter",
    "ProjectConfig",
    "ReproStep",
    "RoleDef",
    "Surface",
    "SurfaceConfig",
    "TraceStep",
    "VerificationResult",
]
