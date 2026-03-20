# Spectral — Project Status

**Last updated:** 2026-03-20

---

## Overall Progress

Phases 1–3 are complete and **verified against a live cluster**. The checker
uses concrete BFS simulation (not Z3), the driver provides `oc`/`kubectl`
instrumentation with snapshot diffing and command logging, and the explorer
integrates Hypothesis RuleBasedStateMachine with roundtrip-based smoke testing.
Projects are configured via `spectral.toml` with per-surface stubs, config
params, and optional login credentials. 187 unit tests passing; 16/16 smoke
test roundtrips pass against a live OSD 4.14 cluster with GitOps operator v1.20.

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
| `project.py` | Done | `ProjectConfig`, `SurfaceConfig` — loads `spectral.toml` project config |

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

**Status: Complete — oc/kubectl driver with command logging, snapshots, and stubs**

| Module | Status | Description |
|--------|--------|-------------|
| `base.py` | Done | `Driver` protocol, `DriverRegistry`, `BoundAction`, `ObservedState`, `KubeConfig` with `from_surface_params()` factory, login credentials |
| `kubectl.py` | Done | Async oc/kubectl wrapper: configurable binary, `oc login` (user/password or token), `CommandRecord` logging, explicit `-n` override support, apply, delete, patch, label, observe, wait_for |
| `decorators.py` | Done | `@action_impl(action_name, surface)` decorator for stub registration |
| `loader.py` | Done | `load_stubs_module(path)`, `register_stubs(module, registry)` |
| `snapshots.py` | Done | `SnapshotStore` with K8s-aware diffing (auto-ignores uid, resourceVersion, etc.) |
| `cli.py` | Done | `spectral-driver list/run` with `--dry-run`, `--snapshot-create/update`, `--action`, `--namespace`, `--context` |

### spectral-explorer (Property-Based Testing)

**Status: Complete — Hypothesis state machine + roundtrip smoke tests**

| Module | Status | Description |
|--------|--------|-------------|
| `builder.py` | Done | Builds Hypothesis `RuleBasedStateMachine` from `.fizz` spec. Uses `precondition()` for state-only guards and dynamic domain emptiness (AST-based guard analysis), `assume()` only for choice-dependent guards. Static nondets → strategies, dynamic nondets resolved at runtime |
| `model.py` | Done | Model state tracker: initialize, apply_action, check_invariants, is_action_enabled |
| `strategies.py` | Done | Translates `NondetChoice` to Hypothesis strategies; splits static vs dynamic domains |
| `smoke.py` | Done | Roundtrip-based smoke tests. Model-only actions (no stub) update model state and continue without aborting |
| `validation.py` | Done | Stub parameter validation against spec, roundtrip classification (full/partial/model_only), roundtrip filtering by executability |
| `cli.py` | Done | `spectral-explore roundtrips/smoke/explore` — accepts project dir or explicit --spec/--stubs. Supports `--surface`, `--filter`, `--dry-run`, `--no-validate`, `--show-commands` |

### spectral-modeler (Doc → Model)

**Status: Scaffolded only (Phase 4)**

Placeholder CLI that exits with "not yet implemented".

---

## Project Configuration

Tests are organized as project directories with a `spectral.toml`:

```toml
[project]
spec = "gitops_operator.fizz"
description = "OpenShift GitOps Operator tests"

[surfaces.cli]
stubs = "stubs.py"
binary = "oc"
namespace = "openshift-gitops"
timeout = 120

# Login credentials:
# login_server = "https://api.cluster.example.com:6443"
# login_user = "kubeadmin"
# login_password = "secret"
# Or: login_token = "sha256~..."

[surfaces.ui]
stubs = "ui_stubs.py"
url = "https://console.example.com"
browser = "chromium"
```

Each surface gets its own stubs file and arbitrary config params. The framework
is surface-agnostic — it loads stubs, passes config through to drivers, and runs
the same model against whichever surfaces are configured. Stubs access config
via `driver.config.params["key"]`.

**CLI usage:**
```bash
spectral-explore smoke examples/gitops-operator/              # all surfaces
spectral-explore smoke examples/gitops-operator/ --surface cli # one surface
spectral-explore smoke examples/gitops-operator/ --dry-run     # show plan
spectral-explore smoke examples/gitops-operator/ --show-commands  # print oc commands
spectral-explore smoke examples/gitops-operator/ --filter full # only fully-stubbed roundtrips
spectral-explore explore examples/gitops-operator/             # Hypothesis
spectral-explore roundtrips examples/gitops-operator/          # list cycles

# Or without project config:
spectral-explore smoke --spec spec.fizz --stubs stubs.py
```

---

## Test Suite

187 tests, all passing.

| Test File | Tests | Description |
|-----------|-------|-------------|
| `tests/unit/test_core/test_types.py` | 5 | Core type construction |
| `tests/unit/test_core/test_project.py` | 8 | ProjectConfig loading from spectral.toml |
| `tests/unit/test_checker/test_parser.py` | 25 | Parser: blocks, guards, nondets, roles, fixtures |
| `tests/unit/test_checker/test_validator.py` | 36 | Subset validator: allowed/rejected constructs |
| `tests/unit/test_checker/test_simulator.py` | 18 | Simulator: counter, k8s_operator, gitops_operator, violations, reachability, deadlock |
| `tests/unit/test_driver/test_base.py` | 10 | Registry, bound actions, config |
| `tests/unit/test_driver/test_decorators.py` | 4 | `@action_impl` decorator metadata |
| `tests/unit/test_driver/test_kubectl.py` | 22 | Kubectl driver: command building, binary config, login, mocked subprocess |
| `tests/unit/test_driver/test_loader.py` | 6 | Stubs loading from temp files |
| `tests/unit/test_driver/test_snapshots.py` | 12 | Snapshot capture, compare, K8s field ignoring |
| `tests/unit/test_explorer/test_strategies.py` | 6 | Static/dynamic domain splitting |
| `tests/unit/test_explorer/test_model.py` | 7 | Model init, apply, guard, invariants |
| `tests/unit/test_explorer/test_builder.py` | 4 | Hypothesis state machine runs, violation detection |
| `tests/unit/test_explorer/test_roundtrips.py` | 9 | Roundtrip extraction from counter and gitops specs |
| `tests/unit/test_explorer/test_validation.py` | 15 | Stub validation, roundtrip classification, filtering |

---

## Fixture Specs

| File | Description |
|------|-------------|
| `tests/fixtures/sample_specs/counter.fizz` | Simple counter (x=0..10, Increment/Decrement/Reset) |
| `tests/fixtures/sample_specs/k8s_operator.fizz` | Kubernetes operator (FooCluster CRUD) |
| `tests/fixtures/sample_specs/buggy_counter.fizz` | Counter with no upper bound guard (deliberate bug) |
| `tests/fixtures/sample_specs/gitops_operator.fizz` | OpenShift GitOps Operator: 20 actions, 11 invariants |

## Example Projects

| Directory | Description |
|-----------|-------------|
| `examples/gitops-operator/` | `spectral.toml` + 20 CLI stubs (`@action_impl` with `oc` commands), enhanced model (33 actions, 15 invariants) |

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
│   ├── spectral-core/          # Shared types + project config — complete
│   ├── spectral-checker/       # Concrete BFS simulation — complete
│   ├── spectral-modeler/       # Doc → model — scaffolded
│   ├── spectral-driver/        # oc/kubectl instrumentation — complete
│   └── spectral-explorer/      # Hypothesis state machine — complete
├── tests/
│   ├── unit/test_core/         # 13 tests
│   ├── unit/test_checker/      # 79 tests
│   ├── unit/test_driver/       # 54 tests
│   ├── unit/test_explorer/     # 41 tests
│   ├── integration/            # Empty
│   └── fixtures/sample_specs/  # counter, k8s_operator, buggy_counter, gitops_operator
└── examples/gitops-operator/   # spectral.toml + oc CLI stubs for live testing
```

---

## Key Design Decisions

- **Concrete simulation over Z3**: Prioritized reaching live tests fast. Z3 encoding can be added later.
- **Transpilable Python subset**: AST-validated `.fizz` bodies reject imports, lambdas, arbitrary calls, etc. Keeps TLA+/Quint/Alloy transpilation open.
- **Static vs dynamic nondets**: `any x in [1,2,3]` becomes a Hypothesis strategy; `any name in items` is resolved from model state at runtime via `random.choice()`.
- **Roundtrip extraction**: BFS finds minimal cycles (e.g., Create→Delete) in the state graph for stub smoke tests, avoiding full exploration.
- **Guards as `precondition()` + `assume()`**: AST analysis splits guards — state-only guards become `@precondition` (Hypothesis skips the rule entirely before generating inputs), choice-dependent guards use `assume()`. This solved a critical `filter_too_much` issue with complex models (33 actions).
- **Project config (`spectral.toml`)**: Surface-agnostic project setup. Each surface has its own stubs and config params. No platform-specific coupling in the framework.
- **Model-only actions**: Actions without stubs continue in smoke tests — model state is updated, real execution is skipped. Represents things the real system does automatically (e.g., operator reconciliation).
- **Configurable CLI binary**: `KubeConfig.binary` defaults to `oc`, supports `kubectl` or any compatible binary. Login credentials (user/password or token) configurable in spectral.toml.
- **Command logging**: `CommandRecord` captures all CLI commands executed during a run. `--show-commands` flag prints them for debugging and auditability.
- **Stub validation**: At load time, stub parameter names are checked against spec's `any` variable names. `--filter` controls which roundtrips run based on stub coverage.
- **Explicit namespace override**: Stubs can pass `-n <ns>` in `driver.run()` args to override the driver's default namespace. `_build_command` skips its default `-n` when an explicit one is present. Essential for cross-namespace operations (e.g., creating ArgoCD instances in non-default namespaces).

---

## Live Cluster Verification

Successfully ran 16/16 roundtrip smoke tests against a live OSD 4.14 cluster
with OpenShift GitOps operator v1.20.0 (March 2026).

**Results:**
- 7 single-step roundtrips: ConfigureHA, ScaleArgoCD, ConfigureSSO, ConfigureRBAC, ToggleNotifications, ToggleAdminUser, CreateApplication — all PASS (~800ms each)
- 9 multi-step roundtrips involving CreateArgoCD in non-default namespace — all PASS (including ~30s wait for ArgoCD availability on first creation)
- 49 `oc` commands executed total across 16 roundtrips
- Model-only steps (OperatorReconcile, DisableDefaultInstance, SetNamespaceResourceQuota) correctly skipped real execution while updating model state

**Hypothesis exploration** also verified against the same cluster:
- 20 examples × 5 steps with live stubs — all pass (~3 min)
- 100 examples × 10 steps model-only — all pass (~53s)
- `precondition()` optimization eliminated the `filter_too_much` failures that previously made exploration impossible with the 33-action model

---

## Next Steps

1. **Phase 4: Modeler** — LLM-driven generation of `.fizz` specs from operator documentation and CRDs
2. **Phase 5: End-to-End** — Full pipeline: doc → spec → check → explore → report
3. **More surfaces** — Add API and UI stubs for cross-surface parity testing
