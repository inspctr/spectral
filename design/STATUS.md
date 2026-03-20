# Spectral — Project Status

**Last updated:** 2026-03-20

---

## Overall Progress

Phases 1–3 are complete. The checker uses concrete BFS simulation (not Z3),
the driver provides kubectl instrumentation with snapshot diffing, and the
explorer integrates Hypothesis RuleBasedStateMachine with roundtrip-based
smoke testing. 162 tests passing.

| Phase | Scope | Status |
|-------|-------|--------|
| Phase 1 | Core types + Checker + Parser | **Complete** |
| Phase 2 | Driver + Snapshots | **Complete** |
| Phase 3 | Explorer | **Complete** |
| Phase 4 | Modeler (Doc → Model) | Not started |
| Phase 5 | End-to-End + Polish | Not started |

---

## Package Status

### spectral-core (Shared Types)

**Status: Complete**

All interchange types implemented as dataclasses and enums. Zero dependencies.

| Module | Status | Description |
|--------|--------|-------------|
| `types.py` | Done | `FizzSpec`, `ActionDef`, `NondetChoice`, `InvariantDef`, `InitBlock`, `RoleDef`, `ActionStub`, `Surface`, `Parameter` |
| `results.py` | Done | `VerificationResult`, `CounterexampleTrace`, `TraceStep`, `ActionResult`, `ReproStep`, `DiscrepancyReport` |
| `config.py` | Done | `CheckerConfig` |

### spectral-checker (Model Checking)

**Status: Complete — concrete BFS simulation**

Chose concrete simulation over Z3 to reach live testing faster. The `.fizz`
language subset is AST-validated to keep future transpilation (TLA+/Quint/Alloy)
possible.

| Module | Status | Description |
|--------|--------|-------------|
| `parser.py` | Done | FizzBee-dialect parser: block identification, state var extraction, `any` binding peeling, guard extraction |
| `validator.py` | Done | AST-based transpilable Python subset validator. Rejects imports, lambdas, f-strings, arbitrary calls, try/except, async |
| `simulator.py` | Done | Concrete BFS state explorer with `exec()`-based action evaluation, cartesian nondet enumeration, invariant checking |
| `roundtrips.py` | Done | BFS-based minimal cycle finder in state graphs (for CRUD-style smoke test loops) |
| `bounded.py` | Done | Bounded k-step invariant checking (delegates to Simulator) |
| `reachability.py` | Done | Action reachability analysis (delegates to Simulator) |
| `deadlock.py` | Done | Deadlock freedom checking (delegates to Simulator) |
| `cli.py` | Done | `spectral-check check <file>` with `--bound`, `--timeout`, `--verbose`, `--validate-only` flags |

### spectral-driver (Instrumentation)

**Status: Complete — kubectl driver with snapshots and stubs**

| Module | Status | Description |
|--------|--------|-------------|
| `base.py` | Done | `Driver` protocol, `DriverRegistry`, `BoundAction`, `ObservedState`, `KubeConfig` |
| `kubectl.py` | Done | Async kubectl wrapper: apply, delete, patch, observe, wait_for |
| `decorators.py` | Done | `@action_impl(action_name, surface)` decorator for stub registration |
| `loader.py` | Done | `load_stubs_module(path)`, `register_stubs(module, registry)` |
| `snapshots.py` | Done | `SnapshotStore` with K8s-aware diffing (auto-ignores uid, resourceVersion, etc.) |
| `cli.py` | Done | `spectral-driver list/run` with `--dry-run`, `--snapshot-create/update`, `--action`, `--namespace`, `--context` |

### spectral-explorer (Property-Based Testing)

**Status: Complete — Hypothesis state machine + roundtrip smoke tests**

| Module | Status | Description |
|--------|--------|-------------|
| `builder.py` | Done | Builds Hypothesis `RuleBasedStateMachine` from `.fizz` spec. Static nondets become strategies, dynamic nondets resolved at runtime |
| `model.py` | Done | Model state tracker: initialize, apply_action, check_invariants, is_action_enabled |
| `strategies.py` | Done | Translates `NondetChoice` to Hypothesis strategies; splits static vs dynamic domains |
| `smoke.py` | Done | Roundtrip-based smoke tests: executes minimal cycles from state graph via stubs |
| `cli.py` | Done | `spectral-explore roundtrips/smoke/explore` commands |

### spectral-modeler (Doc → Model)

**Status: Scaffolded only (Phase 4)**

Placeholder CLI that exits with "not yet implemented".

---

## Test Suite

162 tests, all passing.

| Test File | Tests | Description |
|-----------|-------|-------------|
| `tests/unit/test_core/test_types.py` | 5 | Core type construction |
| `tests/unit/test_checker/test_parser.py` | 25 | Parser: blocks, guards, nondets, roles, fixtures |
| `tests/unit/test_checker/test_validator.py` | 36 | Subset validator: allowed/rejected constructs |
| `tests/unit/test_checker/test_simulator.py` | 18 | Simulator: counter, k8s_operator, gitops_operator, violations, reachability, deadlock |
| `tests/unit/test_driver/test_base.py` | 10 | Registry, bound actions, config |
| `tests/unit/test_driver/test_decorators.py` | 4 | `@action_impl` decorator metadata |
| `tests/unit/test_driver/test_kubectl.py` | 20 | Kubectl driver (mocked subprocess) |
| `tests/unit/test_driver/test_loader.py` | 6 | Stubs loading from temp files |
| `tests/unit/test_driver/test_snapshots.py` | 12 | Snapshot capture, compare, K8s field ignoring |
| `tests/unit/test_explorer/test_strategies.py` | 6 | Static/dynamic domain splitting |
| `tests/unit/test_explorer/test_model.py` | 7 | Model init, apply, guard, invariants |
| `tests/unit/test_explorer/test_builder.py` | 4 | Hypothesis state machine runs, violation detection |
| `tests/unit/test_explorer/test_roundtrips.py` | 9 | Roundtrip extraction from counter and gitops specs |

---

## Fixture Specs

| File | Description |
|------|-------------|
| `tests/fixtures/sample_specs/counter.fizz` | Simple counter (x=0..10, Increment/Decrement/Reset) |
| `tests/fixtures/sample_specs/k8s_operator.fizz` | Kubernetes operator (FooCluster CRUD) |
| `tests/fixtures/sample_specs/buggy_counter.fizz` | Counter with no upper bound guard (deliberate bug) |
| `tests/fixtures/sample_specs/gitops_operator.fizz` | OpenShift GitOps Operator: 20 actions, 11 invariants |

## Example Stubs

| File | Description |
|------|-------------|
| `examples/gitops-operator/stubs.py` | 13 `@action_impl` stubs for the GitOps operator spec (CLI surface) |

---

## Toolchain

| Tool | Version / Choice |
|------|-----------------|
| Python | 3.13+ |
| Package manager | uv (workspace mode) |
| Build backend | hatchling |
| CLI framework | click |
| Testing | pytest + hypothesis |
| Linting | ruff |
| Type checking | mypy |

---

## Monorepo Structure

```
spectral/
├── pyproject.toml              # uv workspace root + pytest/ruff/mypy config
├── .python-version             # 3.13
├── .gitignore
├── design/
│   ├── spectral-architecture-v2.md   # Full architecture spec
│   └── STATUS.md                     # This file
├── packages/
│   ├── spectral-core/          # Shared types — complete
│   ├── spectral-checker/       # Concrete BFS simulation — complete
│   ├── spectral-modeler/       # Doc → model — scaffolded
│   ├── spectral-driver/        # Kubectl instrumentation — complete
│   └── spectral-explorer/      # Hypothesis state machine — complete
├── tests/
│   ├── unit/test_core/         # 5 tests
│   ├── unit/test_checker/      # 79 tests
│   ├── unit/test_driver/       # 52 tests
│   ├── unit/test_explorer/     # 26 tests
│   ├── integration/            # Empty
│   └── fixtures/sample_specs/  # counter, k8s_operator, buggy_counter, gitops_operator
└── examples/gitops-operator/   # Stubs for live testing
```

---

## Key Design Decisions

- **Concrete simulation over Z3**: Prioritized reaching live tests fast. Z3 encoding can be added later.
- **Transpilable Python subset**: AST-validated `.fizz` bodies reject imports, lambdas, arbitrary calls, etc. Keeps TLA+/Quint/Alloy transpilation open.
- **Static vs dynamic nondets**: `any x in [1,2,3]` becomes a Hypothesis strategy; `any name in items` is resolved from model state at runtime via `random.choice()`.
- **Roundtrip extraction**: BFS finds minimal cycles (e.g., Create→Delete) in the state graph for stub smoke tests, avoiding full exploration.
- **Guards as `assume()`**: Hypothesis skips invalid action combinations rather than crashing.

---

## Next Steps

1. **Live cluster testing** — Run smoke tests and explore against a real OpenShift GitOps installation
2. **Phase 4: Modeler** — LLM-driven generation of `.fizz` specs from operator documentation and CRDs
3. **Phase 5: End-to-End** — Full pipeline: doc → spec → check → explore → report
