# Spectral: AI-Driven Model-Based Exploratory Testing

## Architecture Specification & Implementation Plan (v2)

**Working Name:** Spectral (SPECification-based Testing with Reasoning And Learning)
**Language:** Python 3.12+
**Structure:** Monorepo, four packages
**First target system:** Kubernetes operator + related services
**Date:** March 2026

---

## 1. Vision

Spectral is a tool you point at project documentation and a deployed service. It ingests
the docs, builds a formal behavioral model, then systematically explores the system
through its CLI, API, and UI surfaces. Every time it encounters behavior that doesn't
match the model, it produces a minimal, reproducible set of steps to demonstrate the
discrepancy.

A central design goal is **cross-surface consistency**: the same logical action (e.g.
"create a CustomResource") may be available via kubectl, the operator's REST API, and
a web UI. A common real-world failure mode is that these surfaces don't behave
identically. Spectral should find that.

---

## 2. Four Sub-Projects

The system decomposes into four packages with clear boundaries. Each package has a
single responsibility, a well-defined interface, and can be developed and tested
independently. The arrows below show data flow, not dependency direction — each
package depends only on shared model types, not on the others' internals.

```
 ┌──────────────────────┐
 │  spectral-modeler     │   Docs in → Model out (.fizz + instrumentation stubs)
 │  (doc → model)        │
 └──────────┬─────────────┘
            │ .fizz spec + action stubs
            ▼
 ┌──────────────────────┐
 │  spectral-checker     │   Model in → Verification result out
 │  (model checking)     │   (Z3 bounded checking, no external runtime)
 └──────────┬─────────────┘
            │ verified model + reachability info
            ▼
 ┌──────────────────────┐      ┌──────────────────────┐
 │  spectral-driver      │◄────│  spectral-explorer    │
 │  (instrumentation)    │     │  (property-based      │
 │                       │     │   exploratory testing) │
 └───────────────────────┘     └───────────────────────┘
   Actions executed against       Orchestrates everything:
   the real system; snapshots     model → Hypothesis machine,
   captured and compared          drives actions through driver,
                                  shrinks failures, reports
```

### 2.1 Package Responsibilities

**`spectral-modeler`** — Documentation → checkable model of the system.

- Ingests Markdown, OpenAPI specs, CRD schemas, `--help` output, man pages.
- Uses an LLM to extract entities, actions, states, invariants.
- Outputs a `.fizz` spec (FizzBee-dialect, parsed as Python AST).
- Also generates **initial instrumentation stubs** — skeleton action implementations
  that the user fills in or that the LLM populates with best-guess kubectl/API calls.
- Runs the Genefication loop: generate → verify (via spectral-checker) → fix → repeat.

**`spectral-checker`** — Lightweight model verification.

- Takes a `.fizz` spec, parses it, encodes it as Z3 constraints.
- Performs bounded invariant checking: "can any sequence of ≤k actions from init
  violate an invariant?"
- Performs guard reachability: "is every action reachable from some valid state?"
- Performs deadlock detection: "is there a reachable state where no action is enabled?"
- Returns structured results: valid / counterexample trace / unreachable actions.
- **No external runtime dependencies** — pure Python + z3-solver.

**`spectral-driver`** — Multi-surface instrumentation with snapshot self-checking.

- Generic async framework for executing actions and observing state across surfaces.
- Surfaces: CLI (kubectl, custom CLIs), API (REST, gRPC), UI (Playwright).
- Built-in snapshot system: captures state after each action, compares against
  stored expectations. Enables isolated feature verification without the full
  property-based explorer.
- Action implementations are pluggable — the modeler generates stubs, the user
  refines them, or an LLM fills them in.
- Designed to be useful standalone: `spectral-driver run action_suite.py` should
  work without a model, for teams that just want structured multi-surface testing.

**`spectral-explorer`** — Property-based exploratory testing.

- The thinnest package — mostly orchestration glue.
- Translates a verified `.fizz` model into a Hypothesis `RuleBasedStateMachine`.
- Each model action → `@rule`, each `any` → Hypothesis strategy, each
  `always assertion` → `@invariant`.
- Drives actions through `spectral-driver`, checks invariants against observations.
- Cross-surface mode: executes the same logical action through multiple surfaces
  and asserts consistency.
- Reports minimal reproducing sequences via Hypothesis shrinking.

### 2.2 Shared Types (`spectral-core`)

A tiny fifth package (or just a shared module) that defines the interchange types all
four packages use. No logic, just dataclasses and protocols.

```python
# spectral-core: the types that cross package boundaries

@dataclass
class FizzSpec:
    """Parsed .fizz specification."""
    source: str                          # Raw .fizz source text
    init: InitBlock                      # Initial state setup
    actions: list[ActionDef]             # Action definitions
    invariants: list[InvariantDef]       # Always-assertions
    roles: list[RoleDef]                 # Actor definitions (optional)

@dataclass
class ActionDef:
    name: str
    atomic: bool
    nondets: list[NondetChoice]          # `any x in expr` bindings
    guard: str | None                    # Python expression, or None
    body: str                            # Python code (Starlark subset)
    surfaces: list[Surface]              # Which surfaces implement this
    stub: str | None                     # Generated instrumentation stub

@dataclass
class NondetChoice:
    variable: str                        # Name bound by `any`
    domain_expr: str                     # Python expression for the domain

@dataclass
class InvariantDef:
    name: str
    body: str                            # Python boolean expression

@dataclass
class ActionStub:
    """Generated instrumentation skeleton for one action on one surface."""
    action_name: str
    surface: Surface
    code: str                            # Python async function body
    parameters: list[Parameter]
    expected_observation: str | None      # What to snapshot-check after

class Surface(Enum):
    CLI = "cli"
    API = "api"
    WEB_UI = "web_ui"

@dataclass
class VerificationResult:
    valid: bool
    counterexamples: list[CounterexampleTrace]
    unreachable_actions: list[str]
    deadlock_states: list[dict]

@dataclass
class CounterexampleTrace:
    steps: list[TraceStep]
    violated_invariant: str
    final_state: dict

@dataclass
class TraceStep:
    action: str
    nondet_choices: dict[str, Any]
    state_after: dict

@dataclass
class ActionResult:
    success: bool
    surface: Surface
    response_data: dict | None
    error: str | None
    duration_ms: float
    snapshot: dict | None                # Captured state for comparison

@dataclass
class DiscrepancyReport:
    title: str
    summary: str
    minimal_steps: list[ReproStep]
    expected_behavior: str
    actual_behavior: str
    surfaces_tested: list[Surface]
    cross_surface_consistent: bool
    suggested_model_update: str | None
```

---

## 3. The Model Format: FizzBee-Dialect `.fizz`

The model format is the most important interface in the system. It needs to be:

1. **LLM-friendly** — easy for an LLM to generate and fix.
2. **Human-readable** — a developer should understand the spec without training.
3. **Machine-parseable** — the checker and explorer need to extract structure.
4. **Executable** — action bodies and invariants must be runnable Python.

FizzBee's Starlark-based syntax meets all four requirements. We adopt its structural
keywords (`action`, `atomic action`, `any`, `always assertion`, `role`) but execute
the body code as Python, since Starlark is a Python subset. We do not depend on the
FizzBee model checker at all — we only borrow the syntax conventions.

### 3.1 Example: Kubernetes Operator Spec

```python
# spec: my-operator.fizz
#
# Model of a Kubernetes operator that manages FooCluster custom resources.
# Generated by spectral-modeler from CRD schema + operator docs.

# --- State ---

clusters = {}          # name -> {status, replicas, version}
events = []            # observed Kubernetes events

# --- Init ---

action Init:
    clusters = {}
    events = []

# --- Actions ---

action CreateCluster:
    """Create a new FooCluster custom resource."""
    any name in ["test-cluster", "prod-cluster"]:
        any replicas in [1, 3, 5]:
            any version in ["v1.0", "v1.1", "v2.0"]:
                if name not in clusters:
                    clusters[name] = {
                        "status": "Provisioning",
                        "replicas": replicas,
                        "version": version,
                    }

    # --- instrumentation stubs ---
    # surface: cli
    #   kubectl apply -f - <<EOF
    #   apiVersion: foo.example.com/v1
    #   kind: FooCluster
    #   metadata:
    #     name: {name}
    #     namespace: test-ns
    #   spec:
    #     replicas: {replicas}
    #     version: {version}
    #   EOF
    #
    # surface: api
    #   POST /apis/foo.example.com/v1/namespaces/test-ns/fooclusters
    #   body: {crd_manifest}

atomic action ScaleCluster:
    """Scale an existing FooCluster."""
    any name in clusters:
        any new_replicas in [1, 3, 5]:
            if clusters[name]["status"] == "Ready":
                clusters[name]["replicas"] = new_replicas
                clusters[name]["status"] = "Scaling"

action ReconcileLoop:
    """Operator reconciliation cycle — eventually moves Provisioning/Scaling → Ready."""
    any name in clusters:
        if clusters[name]["status"] in ("Provisioning", "Scaling"):
            clusters[name]["status"] = "Ready"

action DeleteCluster:
    """Delete a FooCluster."""
    any name in clusters:
        del clusters[name]

# --- Invariants ---

always assertion NoOrphanedResources:
    """Every cluster in Ready state should have replicas > 0."""
    return all(
        c["replicas"] > 0
        for c in clusters.values()
        if c["status"] == "Ready"
    )

always assertion ValidStatuses:
    """Cluster status is always one of the known values."""
    valid = {"Provisioning", "Ready", "Scaling", "Terminating"}
    return all(c["status"] in valid for c in clusters.values())

always assertion MonotonicVersions:
    """A cluster's version never downgrades (if we track version history)."""
    # This would be checked against observed state, not model state
    return True  # placeholder — snapshot-based check handles this
```

### 3.2 Instrumentation Stubs in Comments

The key insight from your description is that `spectral-modeler` should generate both
the model AND initial instrumentation code in one pass. The stubs live as structured
comments inside the `.fizz` file (or as a companion `_stubs.py` file). They show the
LLM's best guess at how to execute each action via each surface.

For the Kubernetes case, the first pass generates kubectl stubs because that's the
most documentation-driven surface — CRD schemas and operator docs almost always
describe `kubectl apply` workflows. API stubs come from CRD→OpenAPI mapping.
UI stubs get added later when someone points Spectral at the UI docs.

```python
# Generated companion file: my-operator_stubs.py

from spectral.driver import action_impl, Surface, CLIAction, APIAction

@action_impl("CreateCluster", Surface.CLI)
async def create_cluster_cli(driver, name: str, replicas: int, version: str):
    manifest = f"""
apiVersion: foo.example.com/v1
kind: FooCluster
metadata:
  name: {name}
  namespace: {driver.config.namespace}
spec:
  replicas: {replicas}
  version: {version}
"""
    result = await driver.kubectl("apply", "-f", "-", stdin=manifest)
    # Wait for the resource to appear
    await driver.wait_for(
        f"foocluster/{name}",
        condition="jsonpath=.status.phase=Provisioning",
        timeout=30,
    )
    return result

@action_impl("CreateCluster", Surface.API)
async def create_cluster_api(driver, name: str, replicas: int, version: str):
    body = {
        "apiVersion": "foo.example.com/v1",
        "kind": "FooCluster",
        "metadata": {"name": name, "namespace": driver.config.namespace},
        "spec": {"replicas": replicas, "version": version},
    }
    return await driver.api_client.post(
        f"/apis/foo.example.com/v1/namespaces/{driver.config.namespace}/fooclusters",
        json=body,
    )

@action_impl("ScaleCluster", Surface.CLI)
async def scale_cluster_cli(driver, name: str, new_replicas: int):
    patch = f'{{"spec": {{"replicas": {new_replicas}}}}}'
    return await driver.kubectl(
        "patch", "foocluster", name,
        "--type=merge", f"-p={patch}",
    )

@action_impl("DeleteCluster", Surface.CLI)
async def delete_cluster_cli(driver, name: str):
    return await driver.kubectl("delete", "foocluster", name, "--wait=false")
```

### 3.3 Stub Lifecycle

```
  LLM generates        User reviews/edits       Spectral runs
  initial stubs   →    and fills gaps       →   actions through stubs
       │                     │                        │
       ▼                     ▼                        ▼
  Best-guess from       Correct kubectl          Snapshot of actual
  docs + CRD schema     commands, add waits,     system state captured
                        handle edge cases        after each action
                                                       │
                                                       ▼
                                                 On first run: snapshots
                                                 created (approval mode)
                                                       │
                                                       ▼
                                                 On subsequent runs:
                                                 compared to stored
                                                 snapshots (regression mode)
```

---

## 4. Sub-Project 1: `spectral-modeler`

### 4.1 Purpose

Transform project documentation into a verified `.fizz` spec and initial
instrumentation stubs. This is the most LLM-intensive component.

### 4.2 Input Sources

| Source | Parser | What It Provides |
|--------|--------|------------------|
| CRD YAML schemas | `pyyaml` + `jsonschema` | Resource structure, field types, validation rules |
| OpenAPI/Swagger | `prance` + `openapi-core` | API endpoints, request/response schemas, examples |
| Markdown docs | `markdown-it-py` | Action descriptions, state transitions, invariants in prose |
| `--help` / man pages | `subprocess` + regex | CLI command structure, flags, arguments |
| Kubernetes API discovery | `kubectl api-resources` | Available resource types, verbs |
| Existing test suites | AST parsing | Patterns of how the system is currently tested |

### 4.3 Pipeline

```python
class Modeler:
    """Orchestrates the doc → model pipeline."""

    async def generate(self, doc_sources: list[DocSource]) -> ModelOutput:
        # Step 1: Parse and structure all documentation
        doc_model = await self.ingest(doc_sources)

        # Step 2: LLM extracts entities, actions, states, invariants
        extraction = await self.extract(doc_model)

        # Step 3: LLM generates .fizz spec from extraction
        fizz_spec = await self.generate_spec(extraction)

        # Step 4: Verify spec (calls into spectral-checker)
        # This is the Genefication loop: generate → verify → fix
        verified_spec = await self.verify_loop(fizz_spec, extraction)

        # Step 5: Generate instrumentation stubs alongside
        stubs = await self.generate_stubs(verified_spec, doc_model)

        return ModelOutput(spec=verified_spec, stubs=stubs)

    async def verify_loop(self, spec: FizzSpec, context: Extraction) -> FizzSpec:
        """Generate → verify → feedback → regenerate until valid."""
        for attempt in range(self.max_attempts):
            result = self.checker.verify(spec)
            if result.valid:
                return spec
            # Feed counterexamples and errors back to LLM
            spec = await self.fix_spec(spec, result, context)
        raise ConvergenceError(...)
```

### 4.4 LLM Abstraction

```python
class LLMClient(Protocol):
    """Supports cloud APIs and local models interchangeably."""
    async def generate(self, messages: list[Message], **kwargs) -> str: ...

class AnthropicClient(LLMClient):
    """Claude via the Anthropic SDK."""
    def __init__(self, model: str = "claude-sonnet-4-20250514"): ...

class OpenAICompatibleClient(LLMClient):
    """Any OpenAI-compatible endpoint — OpenAI, vLLM, Ollama, LMStudio."""
    def __init__(self, base_url: str, model: str): ...
```

---

## 5. Sub-Project 2: `spectral-checker`

### 5.1 Purpose

Lightweight model verification using Z3. No FizzBee runtime, no external model
checker. Takes a `.fizz` spec, says "internally consistent" or "here's a
counterexample." Runs in seconds, uses constant memory proportional to formula
size, not state space.

### 5.2 Architecture

```
 .fizz source
      │
      ▼
 ┌──────────────┐
 │  Fizz Parser  │   Extracts structure: actions, nondets, guards, invariants
 │  (Python AST) │   Body code remains as Python strings
 └──────┬────────┘
        │ FizzSpec (dataclass)
        ▼
 ┌──────────────┐
 │  Z3 Encoder   │   Translates state vars → Z3 symbolic variables
 │               │   Translates actions → Z3 transition relations
 │               │   Translates invariants → Z3 boolean formulas
 └──────┬────────┘
        │ Z3 formulas
        ▼
 ┌──────────────┐
 │  Checks       │
 │  • Bounded invariant safety (k-step)
 │  • Guard reachability (can each action fire?)
 │  • Deadlock freedom (always some action enabled)
 │  • Init consistency (init satisfies all invariants)
 └──────┬────────┘
        │ VerificationResult
        ▼
```

### 5.3 The Fizz Parser

The parser handles FizzBee structural keywords and extracts Python body code.
It does NOT evaluate the body code — it stores it as strings for Z3 encoding
or later `exec()` by the explorer.

```python
class FizzParser:
    """
    Parses FizzBee-dialect .fizz files into FizzSpec.

    Structural keywords recognized:
      action <Name>:           — state transition (implicit yield points)
      atomic action <Name>:    — state transition (no interleaving)
      any <var> in <expr>:     — nondeterministic choice
      always assertion <Name>: — safety invariant
      role <Name>:             — actor definition
      fair action <Name>:      — (noted but not used for liveness)

    Everything else is Python/Starlark body code.
    """

    def parse(self, source: str) -> FizzSpec:
        lines = source.split("\n")
        # Two-pass: first identify block structure, then extract bodies
        blocks = self._identify_blocks(lines)
        return self._build_spec(blocks)

    def _identify_blocks(self, lines: list[str]) -> list[Block]:
        """
        Identify action/assertion/role blocks by their keyword headers.
        Uses indentation to determine block boundaries (Python-style).
        """
        ...

    def _extract_nondets(self, body_lines: list[str]) -> tuple[list[NondetChoice], str]:
        """
        Extract `any x in expr:` bindings from action body.
        Returns the nondets and the remaining body with `any` replaced
        by a simple assignment (for exec() by the explorer).
        """
        ...
```

### 5.4 Z3 Encoding Strategy

The key challenge: translating Python dict/list mutations into Z3 symbolic
constraints. We support a **"Z3-encodable subset"** and fall back to concrete
simulation for anything Z3 can't handle.

**Z3-encodable (fast path):**
- Dict with fixed known keys, scalar values → Z3 function from key to value
- Integer/boolean state variables → Z3 Int/Bool
- Arithmetic and comparisons → Z3 arithmetic
- `if`/`else` → Z3 `If()`
- `in` membership for finite sets → Z3 `Or()` over elements
- `all()`/`any()` over finite collections → Z3 `And()`/`Or()`

**Not Z3-encodable (fallback to concrete simulation):**
- Dynamic dict keys (can't enumerate ahead of time)
- String operations beyond equality
- Complex list mutations
- External function calls

```python
class Z3Encoder:
    """Encodes FizzSpec state and transitions as Z3 formulas."""

    def encode_state(self, spec: FizzSpec) -> dict[str, z3.ExprRef]:
        """Create Z3 variables for each state variable found in Init."""
        state_vars = {}
        # Execute Init to discover state shape
        init_state = self._concrete_eval(spec.init.body)
        for name, value in init_state.items():
            state_vars[name] = self._encode_value(name, value)
        return state_vars

    def encode_transition(
        self,
        action: ActionDef,
        state: dict[str, z3.ExprRef],
        state_prime: dict[str, z3.ExprRef],
    ) -> z3.BoolRef:
        """
        Encode: state' = action(state, nondet_choices)

        For Z3-encodable actions, produces a symbolic constraint.
        For others, returns z3.BoolVal(True) (unconstrained — defer to runtime).
        """
        try:
            return self._symbolic_encode(action, state, state_prime)
        except NotZ3Encodable:
            # Log that this action will only be checked at runtime
            self._fallback_actions.append(action.name)
            return z3.BoolVal(True)

    def encode_invariant(
        self,
        inv: InvariantDef,
        state: dict[str, z3.ExprRef],
    ) -> z3.BoolRef:
        """Encode invariant as Z3 boolean formula over state."""
        ...
```

### 5.5 Bounded Checking

```python
class BoundedChecker:
    """
    Z3-based bounded model checking for .fizz specs.
    Memory usage: O(state_vars × bound_depth × formula_size).
    No state enumeration.
    """

    def __init__(self, bound: int = 20):
        self.bound = bound

    def check_invariants(self, spec: FizzSpec) -> VerificationResult:
        encoder = Z3Encoder()
        solver = z3.Solver()

        # Create state variables for each step: s_0, s_1, ..., s_k
        states = [encoder.encode_state(spec) for _ in range(self.bound + 1)]

        # Constrain s_0 to satisfy Init
        solver.add(encoder.encode_init(spec, states[0]))

        # For each step i, some action's transition relates s_i to s_{i+1}
        for i in range(self.bound):
            step_options = []
            for action in spec.actions:
                trans = encoder.encode_transition(action, states[i], states[i + 1])
                step_options.append(trans)
            solver.add(z3.Or(*step_options))  # Some action fires at each step

        # Check: can we reach a state where any invariant is violated?
        for inv in spec.invariants:
            solver.push()
            # Invariant violated at some step
            violation_at_any_step = z3.Or(*[
                z3.Not(encoder.encode_invariant(inv, states[i]))
                for i in range(self.bound + 1)
            ])
            solver.add(violation_at_any_step)

            if solver.check() == z3.sat:
                model = solver.model()
                trace = self._extract_trace(model, states, spec)
                return VerificationResult(
                    valid=False,
                    counterexamples=[CounterexampleTrace(
                        steps=trace,
                        violated_invariant=inv.name,
                        final_state=self._extract_state(model, states[-1]),
                    )],
                )
            solver.pop()

        return VerificationResult(valid=True, counterexamples=[])

    def check_reachability(self, spec: FizzSpec) -> list[str]:
        """Which actions can never fire from any reachable state?"""
        ...

    def check_deadlock_freedom(self, spec: FizzSpec) -> list[dict]:
        """Are there reachable states where no action is enabled?"""
        ...
```

---

## 6. Sub-Project 3: `spectral-driver`

### 6.1 Purpose

Multi-surface instrumentation framework with built-in snapshot self-checking.
Designed to be useful standalone, without a model or the explorer.

### 6.2 Core Abstractions

```python
class Driver(Protocol):
    """A surface-specific action executor."""
    async def execute(self, action: str, **params) -> ActionResult: ...
    async def observe(self, resource: str) -> ObservedState: ...
    async def setup(self) -> None: ...
    async def teardown(self) -> None: ...

class DriverRegistry:
    """Maps (action_name, surface) → driver + implementation."""
    def register(self, action: str, surface: Surface, impl: Callable): ...
    def get(self, action: str, surface: Surface) -> BoundAction: ...
    def surfaces_for(self, action: str) -> list[Surface]: ...

@dataclass
class ObservedState:
    """Snapshot of system state after an action."""
    data: dict                    # Structured state (e.g., kubectl get -o json)
    timestamp: float
    surface: Surface
    raw: Any = None               # Raw response for debugging
```

### 6.3 Kubernetes CLI Driver

The first and most important driver. Thin wrapper around kubectl with structured
output parsing and wait-for-condition support.

```python
class KubectlDriver(Driver):
    """
    Drives a system via kubectl commands.
    Captures structured state via `kubectl get -o json`.
    """

    def __init__(self, config: KubeConfig):
        self.namespace = config.namespace
        self.context = config.context
        self.kubeconfig = config.kubeconfig

    async def kubectl(self, *args: str, stdin: str | None = None) -> ActionResult:
        """Run a kubectl command and return structured result."""
        cmd = ["kubectl"]
        if self.kubeconfig:
            cmd += ["--kubeconfig", self.kubeconfig]
        if self.context:
            cmd += ["--context", self.context]
        if self.namespace:
            cmd += ["-n", self.namespace]
        cmd += list(args)

        result = await asyncio.to_thread(
            subprocess.run, cmd,
            input=stdin, capture_output=True, text=True, timeout=60,
        )

        return ActionResult(
            success=result.returncode == 0,
            surface=Surface.CLI,
            response_data=self._parse_output(result.stdout),
            error=result.stderr if result.returncode != 0 else None,
            duration_ms=...,
            snapshot=None,  # Filled by observe()
        )

    async def observe(self, resource: str) -> ObservedState:
        """Get current state of a Kubernetes resource as structured JSON."""
        result = await self.kubectl("get", resource, "-o", "json")
        return ObservedState(
            data=result.response_data,
            timestamp=time.time(),
            surface=Surface.CLI,
            raw=result,
        )

    async def wait_for(
        self,
        resource: str,
        condition: str,
        timeout: int = 60,
    ) -> bool:
        """Wait for a kubectl condition (e.g., 'jsonpath=.status.phase=Ready')."""
        try:
            await self.kubectl(
                "wait", resource,
                f"--for={condition}",
                f"--timeout={timeout}s",
            )
            return True
        except asyncio.TimeoutError:
            return False

    async def apply_manifest(self, manifest: str | dict) -> ActionResult:
        """Apply a YAML manifest from string or dict."""
        if isinstance(manifest, dict):
            manifest = yaml.dump(manifest)
        return await self.kubectl("apply", "-f", "-", stdin=manifest)
```

### 6.4 Snapshot Self-Checking

The driver has built-in snapshot testing that works without the explorer.
This enables a workflow where you can verify individual features in isolation:

```python
class SnapshotStore:
    """
    Manages expected state snapshots.

    Workflow:
      First run:  spectral-driver run --snapshot-create
                  → captures actual state, stores as golden snapshots
      Later runs: spectral-driver run
                  → compares actual state to golden snapshots
      After changes: spectral-driver run --snapshot-update
                  → updates golden snapshots from current actual state
    """

    def __init__(self, snapshot_dir: Path):
        self.snapshot_dir = snapshot_dir

    def capture(self, action: str, state: ObservedState) -> Snapshot:
        """Store a snapshot of observed state after an action."""
        ...

    def compare(self, action: str, state: ObservedState) -> SnapshotDiff | None:
        """Compare observed state to stored snapshot. Returns diff or None."""
        stored = self.load(action)
        if stored is None:
            return None  # No snapshot yet — create mode
        return self._diff(
            stored, state,
            ignore_fields=self.config.dynamic_fields,  # e.g., timestamps, UIDs
        )

    def _diff(self, expected: Snapshot, actual: ObservedState, ignore_fields) -> SnapshotDiff:
        """
        Structural diff with configurable field ignoring.
        For Kubernetes resources, automatically ignores:
          metadata.uid, metadata.resourceVersion, metadata.creationTimestamp,
          metadata.generation, status.observedGeneration
        """
        ...
```

### 6.5 API and UI Drivers (Future)

```python
class HTTPDriver(Driver):
    """REST/gRPC API driver. Added when API surface is needed."""
    def __init__(self, base_url: str, auth: AuthConfig | None = None):
        self.client = httpx.AsyncClient(base_url=base_url, http2=True)
    ...

class PlaywrightDriver(Driver):
    """Web UI driver. Added when UI surface is needed."""
    def __init__(self, base_url: str, headless: bool = True):
        ...
    ...
```

### 6.6 Cross-Surface Consistency

The driver registry enables running the same logical action through multiple surfaces
and comparing results:

```python
class CrossSurfaceChecker:
    """
    Executes the same action through multiple surfaces and checks
    that the system ends up in the same state regardless of surface.
    """

    async def check(
        self,
        action: str,
        params: dict,
        registry: DriverRegistry,
        observe_resource: str,
    ) -> ConsistencyResult:
        surfaces = registry.surfaces_for(action)
        results = {}

        for surface in surfaces:
            # Reset system state (e.g., delete the resource)
            await self._reset(observe_resource)

            # Execute action through this surface
            bound_action = registry.get(action, surface)
            action_result = await bound_action(**params)

            # Wait for reconciliation
            await asyncio.sleep(self.reconcile_wait)

            # Observe resulting state (always through the same surface for fairness)
            state = await self.observe_driver.observe(observe_resource)
            results[surface] = state

        # Compare states across surfaces
        return self._compare_states(action, params, results)
```

---

## 7. Sub-Project 4: `spectral-explorer`

### 7.1 Purpose

Thin orchestration layer that wires the model to Hypothesis and drives
actions through the driver.

### 7.2 Model → Hypothesis Translation

```python
class ExplorerBuilder:
    """
    Builds a Hypothesis RuleBasedStateMachine from a verified .fizz spec
    and a DriverRegistry with action implementations.
    """

    def build(self, spec: FizzSpec, registry: DriverRegistry) -> type:
        attrs = {}

        # Model state tracking
        attrs["_model_state"] = None
        attrs["_snapshot_store"] = None

        # Initialize
        attrs["spectral_init"] = initialize()(self._make_init(spec))

        # One @rule per action
        for action in spec.actions:
            method = self._make_rule(action, registry)
            strategies = self._nondet_to_strategies(action.nondets)
            ruled = rule(**strategies)(method)
            if action.guard:
                ruled = precondition(self._make_guard(action))(ruled)
            attrs[action.name] = ruled

        # One @invariant per always-assertion
        for inv in spec.invariants:
            attrs[f"check_{inv.name}"] = invariant()(self._make_invariant(inv, registry))

        # Teardown
        attrs["teardown"] = self._make_teardown(registry)

        return type("SpectralExplorer", (RuleBasedStateMachine,), attrs)

    def _nondet_to_strategies(self, nondets: list[NondetChoice]) -> dict:
        """
        Translate `any x in expr` to Hypothesis strategies.

        any name in ["test-cluster", "prod-cluster"]
          → name=st.sampled_from(["test-cluster", "prod-cluster"])

        any replicas in [1, 3, 5]
          → replicas=st.sampled_from([1, 3, 5])

        any replicas in range(1, 10)
          → replicas=st.integers(min_value=1, max_value=9)
        """
        strategies = {}
        for nd in nondets:
            domain = eval(nd.domain_expr, {"__builtins__": {}})
            if isinstance(domain, range):
                strategies[nd.variable] = st.integers(
                    min_value=domain.start,
                    max_value=domain.stop - 1,
                )
            elif isinstance(domain, (list, set, tuple)):
                strategies[nd.variable] = st.sampled_from(list(domain))
            else:
                strategies[nd.variable] = st.sampled_from(list(domain))
        return strategies

    def _make_rule(self, action: ActionDef, registry: DriverRegistry):
        """Create a rule method that updates model AND drives real system."""

        def method(self_machine, **kwargs):
            # 1. Update model state (execute the Python body)
            exec_env = {**self_machine._model_state}
            exec(action.body, {"__builtins__": __builtins__}, exec_env)
            self_machine._model_state = exec_env

            # 2. Execute through real system
            #    In cross-surface mode, execute through ALL surfaces
            surfaces = registry.surfaces_for(action.name)
            for surface in surfaces:
                bound = registry.get(action.name, surface)
                result = asyncio.get_event_loop().run_until_complete(
                    bound(**kwargs)
                )

                # 3. Compare model state to observed state
                if result.snapshot:
                    self_machine._check_consistency(
                        action.name, surface,
                        self_machine._model_state, result.snapshot,
                    )

        method.__name__ = action.name
        return method

    def _make_invariant(self, inv: InvariantDef, registry: DriverRegistry):
        """Create an invariant that checks both model and observed state."""
        def check(self_machine):
            # Check model state
            model_ok = eval(inv.body, {"__builtins__": __builtins__}, self_machine._model_state)
            assert model_ok, f"Model invariant '{inv.name}' violated"

            # Optionally check observed state too
            # (depends on whether the invariant is observable)

        check.__name__ = f"check_{inv.name}"
        return check
```

### 7.3 Cross-Surface Exploration Mode

The explorer's most valuable mode: for each action that's implemented on
multiple surfaces, randomly choose which surface to use at each step. If the
model state and observed state diverge depending on the surface, Hypothesis
will shrink to the minimal sequence that demonstrates the inconsistency.

```python
def _make_rule_cross_surface(self, action: ActionDef, registry: DriverRegistry):
    """
    Rule that randomly picks a surface to execute through.
    If surfaces produce different results, that's a test failure.
    """
    surfaces = registry.surfaces_for(action.name)

    def method(self_machine, surface_idx, **kwargs):
        surface = surfaces[surface_idx]
        bound = registry.get(action.name, surface)
        result = asyncio.get_event_loop().run_until_complete(bound(**kwargs))
        ...

    # Add surface selection as a strategy parameter
    strategies = self._nondet_to_strategies(action.nondets)
    strategies["surface_idx"] = st.integers(min_value=0, max_value=len(surfaces) - 1)

    method.__name__ = action.name
    return method
```

---

## 8. Monorepo Structure

```
spectral/
├── pyproject.toml                    # Workspace root (hatch/PDM/uv workspace)
├── README.md
├── ARCHITECTURE.md                   # This document
│
├── packages/
│   ├── spectral-core/                # Shared types only
│   │   ├── pyproject.toml
│   │   └── src/spectral/core/
│   │       ├── __init__.py
│   │       ├── types.py              # FizzSpec, ActionDef, Surface, etc.
│   │       ├── results.py            # VerificationResult, ActionResult, etc.
│   │       └── config.py             # Shared configuration types
│   │
│   ├── spectral-modeler/             # Sub-project 1: doc → model
│   │   ├── pyproject.toml            # Depends on: spectral-core, spectral-checker
│   │   └── src/spectral/modeler/
│   │       ├── __init__.py
│   │       ├── cli.py                # `spectral model generate docs/ -o spec.fizz`
│   │       ├── pipeline.py           # Orchestrates ingestion → generation → verification
│   │       ├── ingestion/
│   │       │   ├── __init__.py
│   │       │   ├── openapi.py        # OpenAPI/Swagger parsing
│   │       │   ├── crd.py            # Kubernetes CRD schema parsing
│   │       │   ├── markdown.py       # Markdown doc parsing
│   │       │   ├── cli_help.py       # --help / man page parsing
│   │       │   └── k8s_discovery.py  # kubectl api-resources, etc.
│   │       ├── generation/
│   │       │   ├── __init__.py
│   │       │   ├── genefication.py   # Generate → verify → fix loop
│   │       │   ├── spec_generator.py # LLM prompt management for .fizz generation
│   │       │   └── stub_generator.py # LLM prompt management for stub generation
│   │       └── llm/
│   │           ├── __init__.py
│   │           ├── client.py         # LLMClient protocol
│   │           ├── anthropic.py      # Claude client
│   │           └── openai_compat.py  # OpenAI-compatible client
│   │
│   ├── spectral-checker/             # Sub-project 2: model checking
│   │   ├── pyproject.toml            # Depends on: spectral-core, z3-solver
│   │   └── src/spectral/checker/
│   │       ├── __init__.py
│   │       ├── cli.py                # `spectral check spec.fizz`
│   │       ├── parser.py             # FizzBee-dialect → FizzSpec
│   │       ├── encoder.py            # FizzSpec → Z3 formulas
│   │       ├── bounded.py            # Bounded invariant checking
│   │       ├── reachability.py       # Action reachability analysis
│   │       └── deadlock.py           # Deadlock freedom checking
│   │
│   ├── spectral-driver/              # Sub-project 3: instrumentation
│   │   ├── pyproject.toml            # Depends on: spectral-core
│   │   └── src/spectral/driver/
│   │       ├── __init__.py
│   │       ├── cli.py                # `spectral driver run stubs.py`
│   │       ├── base.py               # Driver protocol, DriverRegistry
│   │       ├── kubectl.py            # Kubernetes CLI driver
│   │       ├── http.py               # REST/gRPC API driver (future)
│   │       ├── playwright.py         # Web UI driver (future)
│   │       ├── snapshots.py          # Snapshot store + diff
│   │       ├── cross_surface.py      # Cross-surface consistency checking
│   │       └── decorators.py         # @action_impl decorator
│   │
│   └── spectral-explorer/            # Sub-project 4: property-based exploration
│       ├── pyproject.toml            # Depends on: spectral-core, spectral-checker,
│       │                             #             spectral-driver, hypothesis
│       └── src/spectral/explorer/
│           ├── __init__.py
│           ├── cli.py                # `spectral explore spec.fizz --stubs stubs.py`
│           ├── builder.py            # FizzSpec → RuleBasedStateMachine
│           ├── strategies.py         # NondetChoice → Hypothesis strategies
│           ├── runner.py             # Test execution + phased approach
│           └── reporting.py          # DiscrepancyReport formatting
│
├── tests/
│   ├── unit/                         # Per-package unit tests
│   ├── integration/                  # Cross-package integration tests
│   └── fixtures/
│       ├── sample_specs/             # Example .fizz files
│       ├── sample_stubs/             # Example instrumentation stubs
│       ├── sample_docs/              # Example documentation inputs
│       └── sample_crds/              # Example Kubernetes CRDs
│
└── examples/
    ├── k8s-operator/                 # Full example with a K8s operator
    │   ├── docs/                     # Operator documentation
    │   ├── crds/                     # CRD definitions
    │   ├── generated/                # Output of spectral-modeler
    │   │   ├── operator.fizz         # Generated spec
    │   │   └── operator_stubs.py     # Generated stubs
    │   └── README.md
    ├── petstore-api/                 # Simple REST API example
    └── todo-app/                     # Multi-surface example (future)
```

---

## 9. Dependencies

### Per-Package Dependencies

**spectral-core:**
```toml
dependencies = []  # Zero dependencies — just dataclasses and enums
```

**spectral-modeler:**
```toml
dependencies = [
    "spectral-core",
    "spectral-checker",           # For the verification loop
    "anthropic>=0.40",            # Claude API
    "openai>=1.50",               # OpenAI-compatible
    "prance>=23.0",               # OpenAPI $ref resolution
    "openapi-core>=0.19",         # OpenAPI validation
    "markdown-it-py>=3.0",        # Markdown parsing
    "pyyaml>=6.0",                # YAML parsing
    "pydantic>=2.5",              # Data validation
]
```

**spectral-checker:**
```toml
dependencies = [
    "spectral-core",
    "z3-solver>=4.12",            # Z3 with Python bindings
]
```

**spectral-driver:**
```toml
dependencies = [
    "spectral-core",
    "pyyaml>=6.0",                # YAML for manifests
    "syrupy>=4.0",                # Snapshot testing
    "deepdiff>=7.0",              # Structural diffing
    "rich>=13.0",                 # Terminal output
]

[project.optional-dependencies]
api = ["httpx[http2]>=0.27"]
ui = ["playwright>=1.40"]
```

**spectral-explorer:**
```toml
dependencies = [
    "spectral-core",
    "spectral-checker",
    "spectral-driver",
    "hypothesis>=6.100",          # Property-based testing engine
    "click>=8.1",                 # CLI
    "rich>=13.0",                 # Terminal output
]
```

### External Tools

| Tool | Required By | When | Install |
|------|-------------|------|---------|
| kubectl | spectral-driver | Always (first surface) | System package manager |
| Python 3.12+ | Everything | Always | System |
| Node.js | Nothing | Never (we don't use FizzBee runtime) | — |
| Java | Nothing | Never (we don't use Apalache) | — |

---

## 10. Implementation Phases

### Phase 1: Core Types + Checker + Parser (Weeks 1-3)

Build the foundation that everything else depends on.

- [ ] `spectral-core`: All shared types (FizzSpec, ActionDef, etc.)
- [ ] `spectral-checker/parser.py`: FizzBee-dialect parser → FizzSpec
- [ ] `spectral-checker/encoder.py`: Z3 encoding for fixed-key dicts, ints, bools
- [ ] `spectral-checker/bounded.py`: Bounded invariant checking (k-step)
- [ ] `spectral-checker/cli.py`: `spectral check my-spec.fizz`
- [ ] Test suite: hand-written .fizz specs with known valid/invalid invariants
- [ ] Test suite: parser edge cases (nested `any`, guards, multi-action)

**Success criteria:** `spectral check` takes a .fizz file and says "valid" or
prints a counterexample trace. Works on the K8s operator example spec.

### Phase 2: Driver + Snapshots (Weeks 3-5)

Build the instrumentation layer, starting with kubectl.

- [ ] `spectral-driver/base.py`: Driver protocol, DriverRegistry, @action_impl
- [ ] `spectral-driver/kubectl.py`: KubectlDriver with structured JSON output
- [ ] `spectral-driver/snapshots.py`: Snapshot store with create/compare/update
- [ ] `spectral-driver/cli.py`: `spectral driver run stubs.py`
- [ ] Snapshot diff with automatic Kubernetes metadata field ignoring
- [ ] Test suite: stub execution against a kind/minikube cluster
- [ ] Test suite: snapshot create → modify resource → snapshot diff detected

**Success criteria:** Can execute a sequence of kubectl-based action stubs against
a real cluster, capture snapshots, detect when a resource changes unexpectedly.
Works standalone without a model.

### Phase 3: Explorer (Weeks 5-7)

Wire the model to Hypothesis and the driver.

- [ ] `spectral-explorer/builder.py`: FizzSpec → RuleBasedStateMachine
- [ ] `spectral-explorer/strategies.py`: NondetChoice → Hypothesis strategies
- [ ] `spectral-explorer/runner.py`: Execute state machine, collect results
- [ ] `spectral-explorer/reporting.py`: Format DiscrepancyReport
- [ ] Cross-surface consistency mode (when multiple surfaces implement an action)
- [ ] Test suite: known-buggy spec+stubs → explorer finds and shrinks the bug
- [ ] Test suite: cross-surface inconsistency detection

**Success criteria:** Explorer takes a .fizz spec + stubs, runs Hypothesis against
a live cluster, finds an injected bug, and shrinks to minimal repro steps.

### Phase 4: Modeler (Weeks 7-10)

The LLM-powered documentation → model pipeline.

- [ ] `spectral-modeler/ingestion/`: CRD, OpenAPI, Markdown, CLI help parsers
- [ ] `spectral-modeler/generation/genefication.py`: Generate → verify → fix loop
- [ ] `spectral-modeler/generation/spec_generator.py`: LLM → .fizz prompts
- [ ] `spectral-modeler/generation/stub_generator.py`: LLM → kubectl stubs
- [ ] `spectral-modeler/llm/`: Claude + OpenAI-compatible clients
- [ ] `spectral-modeler/cli.py`: `spectral model generate docs/ crds/ -o spec.fizz`
- [ ] Test suite: CRD + docs → generated spec passes checker
- [ ] Test suite: generated stubs are syntactically valid and runnable

**Success criteria:** Point at a real K8s operator's CRDs + docs, get a .fizz spec
and stubs that pass verification and can drive real testing.

### Phase 5: End-to-End + Polish (Weeks 10-13)

- [ ] Unified `spectral` CLI that chains modeler → checker → explorer
- [ ] `spectral run docs/ --cluster-context=kind-test` one-command experience
- [ ] Report formats: terminal (rich), markdown, JSON
- [ ] Example: complete K8s operator testing workflow
- [ ] Documentation
- [ ] CI/CD for the monorepo
- [ ] PyPI publishing for all packages

---

## 11. Key Design Decisions & Rationale

**Q: Why parse FizzBee syntax instead of inventing our own?**
A: FizzBee's syntax is already documented, has examples, and LLMs have seen it in
training data. Inventing a new DSL means the LLM has zero prior exposure. Using
FizzBee syntax means the modeler LLM benefits from any FizzBee specs in its training
set, even though we don't use FizzBee's runtime.

**Q: Why not use FizzBee's model checker?**
A: It keeps all states in memory and can't handle large state spaces. Z3 bounded
checking operates symbolically — memory is proportional to formula size, not state
space. For spec validation (is this model internally consistent?), bounded checking
is sufficient. For exhaustive state exploration, Hypothesis against the real system
is better anyway.

**Q: Why start with the checker, not the modeler?**
A: The checker validates the model format. Without it, we can't tell if an
LLM-generated spec is well-formed. The Genefication loop in the modeler depends on
the checker. Building the checker first also forces us to nail down the .fizz parser,
which every other package depends on.

**Q: Why are instrumentation stubs generated alongside the model?**
A: Because the LLM has maximum context during model generation — it has just processed
all the documentation and understands the system's entities, actions, and surfaces. Generating
stubs in the same pass means the stubs are consistent with the model. Generating
them later would require re-processing the docs or depending on the model alone
(which lacks surface-specific details like kubectl command syntax).

**Q: Why snapshot-based self-checking in the driver (not just in the explorer)?**
A: Two reasons. First, it makes the driver useful standalone — teams can use snapshot
testing for individual feature verification without the full property-based framework.
Second, it provides a bootstrapping mechanism: before the explorer exists, you can
validate that stubs work correctly by running them once and approving the snapshots.

**Q: Why kubectl first, not the API?**
A: For Kubernetes operators, kubectl is the most universally documented and most
commonly used surface. CRD docs almost always show kubectl examples. The API
surface (direct K8s API calls) is structurally derivable from the CRD schema,
so it can be added semi-automatically later. The UI surface is the least documented
and most variable.

---

## 12. References

### Core Technology
- **Hypothesis stateful testing** — https://hypothesis.readthedocs.io/en/latest/stateful.html
- **FizzBee language** — https://fizzbee.io/design/tutorials/getting-started/
- **Z3 Python API** — https://theory.stanford.edu/~nikolaj/programmingz3.html
- **Z3 bounded model checking** — https://www.cs.cmu.edu/~15414/s23/s22/lectures/17-bmc.pdf
- **Starlark spec** — https://github.com/bazelbuild/starlark/blob/master/spec.md
- **starlark-go Python bindings** — https://pypi.org/project/starlark-go/

### Architecture References
- **Schemathesis** — Property-based API testing from OpenAPI specs. Reference for how to translate specs into Hypothesis strategies. https://schemathesis.readthedocs.io/
- **Quint MBT** — ITF trace format and model-based testing workflow. Reference for trace-driven testing. https://quint-lang.org/docs/model-based-testing
- **FizzBee MBT** — gRPC-based test runner with adapter pattern. Reference for stub architecture. https://fizzbee.io/testing/

### Research
- **Genefication** (2025) — LLM + formal verification convergence loop. https://www.mydistributed.systems/2025/01/genefication.html
- **The 4/N Bound** (arXiv 2512.02080) — Proof that generate→verify→fix loops converge.
- **SpecGPT** (arXiv 2510.14348) — LLM extraction of state machines from docs, >90% precision.
- **PGS Framework** (arXiv 2506.18315) — Generator+Tester LLM agents for property-based testing.

### Python Libraries
- **z3-solver** — SMT solver with Python bindings. https://pypi.org/project/z3-solver/
- **syrupy** — Pytest snapshot testing. https://github.com/syrupy-project/syrupy
- **deepdiff** — Structural diffing for Python objects. https://pypi.org/project/deepdiff/
- **prance** — OpenAPI $ref resolution. https://pypi.org/project/prance/
- **httpx** — Async HTTP client. https://www.python-httpx.org/
- **playwright** — Browser automation. https://playwright.dev/python/
