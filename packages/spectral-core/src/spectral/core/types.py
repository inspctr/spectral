"""Core type definitions for the Spectral model format."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Surface(Enum):
    """Execution surface for an action."""

    CLI = "cli"
    API = "api"
    WEB_UI = "web_ui"


@dataclass
class NondetChoice:
    """A nondeterministic choice binding from `any x in expr [where cond]`."""

    variable: str
    domain_expr: str
    where_clause: str | None = None

    @property
    def is_unique(self) -> bool:
        """True if this domain is a unique() generator."""
        return self.domain_expr.startswith("unique(")

    @property
    def unique_prefix(self) -> str | None:
        """Extract prefix from unique("prefix") or return None."""
        if not self.is_unique:
            return None
        expr = self.domain_expr
        # unique() → no prefix
        if expr == "unique()":
            return ""
        # unique("prefix") or unique('prefix')
        inner = expr[7:-1].strip()
        if (inner.startswith('"') and inner.endswith('"')) or \
           (inner.startswith("'") and inner.endswith("'")):
            return inner[1:-1]
        return ""


@dataclass
class Parameter:
    """A parameter for an action stub."""

    name: str
    type_hint: str
    default: str | None = None


@dataclass
class ObserveClause:
    """An observation directive from an action body.

    Declares which observable state variables to verify against the real
    system after this action executes, with a timeout for eventual consistency.
    """

    variables: list[str]
    timeout_seconds: float


@dataclass
class ActionDef:
    """Definition of a single action in a .fizz spec."""

    name: str
    atomic: bool
    nondets: list[NondetChoice] = field(default_factory=list)
    guard: str | None = None
    body: str = ""
    surfaces: list[Surface] = field(default_factory=list)
    stub: str | None = None
    fair: bool = False
    observe: list[ObserveClause] = field(default_factory=list)


@dataclass
class InvariantDef:
    """An always-assertion from a .fizz spec."""

    name: str
    body: str


@dataclass
class InitBlock:
    """The initial state setup block."""

    body: str
    state_vars: dict[str, str] = field(default_factory=dict)


@dataclass
class RoleDef:
    """An actor/role definition."""

    name: str
    actions: list[str] = field(default_factory=list)
    body: str = ""


@dataclass
class ActionStub:
    """Generated instrumentation skeleton for one action on one surface."""

    action_name: str
    surface: Surface
    code: str
    parameters: list[Parameter] = field(default_factory=list)
    expected_observation: str | None = None


@dataclass
class VarDef:
    """A state variable declaration, optionally marked as durable."""

    name: str
    init_expr: str
    durable: bool = False


@dataclass
class ChannelDef:
    """A named message channel between processes."""

    name: str
    ordered: bool = False


@dataclass
class ProcessDef:
    """A process (actor) definition in a distributed .fizz spec.

    Singleton processes have no parameter. Parameterized processes
    (dynamic membership) have a parameter name for instance identity.
    """

    name: str
    parameter: str | None = None
    symmetric: bool = False
    variables: list[VarDef] = field(default_factory=list)
    actions: list[ActionDef] = field(default_factory=list)
    invariants: list[InvariantDef] = field(default_factory=list)
    observables: set[str] = field(default_factory=set)

    @property
    def is_parameterized(self) -> bool:
        return self.parameter is not None


@dataclass
class FizzSpec:
    """Parsed .fizz specification — the central interchange type."""

    source: str
    init: InitBlock
    actions: list[ActionDef] = field(default_factory=list)
    invariants: list[InvariantDef] = field(default_factory=list)
    roles: list[RoleDef] = field(default_factory=list)
    state_vars: dict[str, str] = field(default_factory=dict)
    observables: set[str] = field(default_factory=set)
    processes: list[ProcessDef] = field(default_factory=list)
    channels: list[ChannelDef] = field(default_factory=list)

    @property
    def is_distributed(self) -> bool:
        """True if this spec uses the distributed process model."""
        return len(self.processes) > 0
