# Spectral — Project Status

**Last updated:** 2026-03-20

---

## Overall Progress

Phases 1–3 are complete and **verified against a live cluster**. The checker
uses concrete BFS simulation (not Z3), the driver provides `oc`/`kubectl`
instrumentation with snapshot diffing and command logging, and the explorer
integrates Hypothesis RuleBasedStateMachine with roundtrip-based smoke testing.
Projects are configured via `spectral.toml` with per-surface stubs, config
params, and optional login credentials. **Sub-model support** enables
hierarchical model composition — parameterized sub-model templates (e.g.,
ArgoCD instances) are flattened into the parent state machine with
instance-scoped preconditions and invariants. 203 unit tests passing; 16/16
smoke test roundtrips pass against a live OSD 4.14 cluster with GitOps
operator v1.20.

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
| `project.py` | Done | `ProjectConfig`, `SurfaceConfig`, `SubModelConfig` — loads `spectral.toml` project config including sub-model definitions |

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

**Status: Complete — Hypothesis state machine + roundtrip smoke tests + sub-model support**

| Module | Status | Description |
|--------|--------|-------------|
| `builder.py` | Done | Builds Hypothesis `RuleBasedStateMachine` from `.fizz` spec. Uses `precondition()` for state-only guards and dynamic domain emptiness (AST-based guard analysis), `assume()` only for choice-dependent guards. Sub-model actions flattened as `{sm_name}__{action}` rules with instance-scoped preconditions. `SubModelSpec` dataclass for builder-level config |
| `model.py` | Done | Model state tracker with sub-model support: `ModelState` (initialize, apply_action, check_invariants, notify_sub_models, check_all_invariants), `SubModelInstance` (per-instance state with param injection), `SubModelManager` (instance lifecycle, ready_when gating, param_mapping, cross-instance invariant checking) |
| `strategies.py` | Done | Translates `NondetChoice` to Hypothesis strategies; splits static vs dynamic domains |
| `smoke.py` | Done | Roundtrip-based smoke tests. Model-only actions (no stub) update model state and continue without aborting |
| `validation.py` | Done | Stub parameter validation against spec, roundtrip classification (full/partial/model_only), roundtrip filtering by executability |
| `cli.py` | Done | `spectral-explore roundtrips/smoke/explore` — accepts project dir or explicit --spec/--stubs. Supports `--surface`, `--filter`, `--dry-run`, `--no-validate`, `--show-commands` |

### spectral-modeler (Doc → Model)

**Status: Scaffolded only (Phase 4)**

Placeholder CLI that exits with "not yet implemented".

---

## Sub-Model Architecture

Sub-models enable hierarchical model composition. A parent `.fizz` model
(e.g., `operator.fizz`) manages multiple operand instances (e.g., ArgoCD),
each described by its own `.fizz` file with instance-scoped state and invariants.

**Key concepts:**
- **Parameterized templates**: A sub-model `.fizz` file describes one instance. The framework instantiates it per parent `created_by` action.
- **Unidirectional data flow**: Parent → child only via `param_mapping`. Sub-models receive read-only params (e.g., `namespace`, `instance_name`).
- **`ready_when` gating**: Expression evaluated against parent state to gate sub-model actions (e.g., `argocd_instances[instance_name]['phase'] == 'Available'`).
- **Action flattening**: Sub-model actions appear as `{sm_name}__{action}` rules in Hypothesis with preconditions checking instance existence, readiness, and domain emptiness.
- **Per-instance invariants**: Sub-model invariants are checked per-instance and reported as `sm_name[key].InvariantName`.
- **Standalone testing**: Sub-models can run independently with `[params]` section providing default values.

**Configuration in `spectral.toml`:**
```toml
[sub_models.argocd]
spec = "argocd_instance.fizz"
created_by = "CreateArgoCD"
destroyed_by = "DeleteArgoCD"
instance_var = "instance_name"
ready_when = "argocd_instances[instance_name]['phase'] == 'Available'"
params = {namespace = "ns"}

[sub_models.argocd.surfaces.cli]
stubs = "argocd_stubs.py"
binary = "argocd"
```

---

## Project Configuration

Tests are organized as project directories with a `spectral.toml`:

```toml
[project]
spec = "operator.fizz"
description = "OpenShift GitOps Operator tests"

[surfaces.cli]
stubs = "operator_stubs.py"
binary = "oc"
namespace = "openshift-gitops"
timeout = 120

# Login credentials:
# login_server = "https://api.cluster.example.com:6443"
# login_user = "kubeadmin"
# login_password = "secret"
# Or: login_token = "sha256~..."

[sub_models.argocd]
spec = "argocd_instance.fizz"
created_by = "CreateArgoCD"
destroyed_by = "DeleteArgoCD"
instance_var = "instance_name"
ready_when = "argocd_instances[instance_name]['phase'] == 'Available'"
params = {namespace = "ns"}

[sub_models.argocd.surfaces.cli]
stubs = "argocd_stubs.py"
binary = "argocd"
```

Each surface gets its own stubs file and arbitrary config params. The framework
is surface-agnostic — it loads stubs, passes config through to drivers, and runs
the same model against whichever surfaces are configured.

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

203 tests, all passing.

| Test File | Tests | Description |
|-----------|-------|-------------|
| `tests/unit/test_core/test_types.py` | 5 | Core type construction |
| `tests/unit/test_core/test_project.py` | 13 | ProjectConfig loading: surfaces, sub-models, params |
| `tests/unit/test_checker/test_parser.py` | 25 | Parser: blocks, guards, nondets, roles, fixtures |
| `tests/unit/test_checker/test_validator.py` | 36 | Subset validator: allowed/rejected constructs |
| `tests/unit/test_checker/test_simulator.py` | 18 | Simulator: counter, k8s_operator, gitops_operator, violations, reachability, deadlock |
| `tests/unit/test_driver/test_base.py` | 10 | Registry, bound actions, config |
| `tests/unit/test_driver/test_decorators.py` | 4 | `@action_impl` decorator metadata |
| `tests/unit/test_driver/test_kubectl.py` | 22 | Kubectl driver: command building, binary config, login, mocked subprocess |
| `tests/unit/test_driver/test_loader.py` | 6 | Stubs loading from temp files |
| `tests/unit/test_driver/test_snapshots.py` | 12 | Snapshot capture, compare, K8s field ignoring |
| `tests/unit/test_explorer/test_strategies.py` | 6 | Static/dynamic domain splitting |
| `tests/unit/test_explorer/test_model.py` | 18 | Model state, sub-model instances, sub-model managers, lifecycle notifications |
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
| `examples/gitops-operator/` | Split model: `operator.fizz` (13 actions, 3 invariants) + `argocd_instance.fizz` (22 actions, 10 invariants). CLI stubs for `oc` and `argocd`. Sub-model composition verified with 50x10 model-only exploration. |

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
│   └── spectral-explorer/      # Hypothesis state machine + sub-models — complete
├── tests/
│   ├── unit/test_core/         # 18 tests
│   ├── unit/test_checker/      # 79 tests
│   ├── unit/test_driver/       # 54 tests
│   ├── unit/test_explorer/     # 52 tests
│   ├── integration/            # Empty
│   └── fixtures/sample_specs/  # counter, k8s_operator, buggy_counter, gitops_operator
└── examples/gitops-operator/   # Split model: operator.fizz + argocd_instance.fizz + stubs
```

---

## Key Design Decisions

- **Concrete simulation over Z3**: Prioritized reaching live tests fast. Z3 encoding can be added later.
- **Transpilable Python subset**: AST-validated `.fizz` bodies reject imports, lambdas, arbitrary calls, etc. Keeps TLA+/Quint/Alloy transpilation open.
- **Static vs dynamic nondets**: `any x in [1,2,3]` becomes a Hypothesis strategy; `any name in items` is resolved from model state at runtime via `random.choice()`.
- **Roundtrip extraction**: BFS finds minimal cycles (e.g., Create→Delete) in the state graph for stub smoke tests, avoiding full exploration.
- **Guards as `precondition()` + `assume()`**: AST analysis splits guards — state-only guards become `@precondition` (Hypothesis skips the rule entirely before generating inputs), choice-dependent guards use `assume()`. This solved a critical `filter_too_much` issue with complex models (33 actions).
- **Parameterized sub-model templates**: Sub-models are `.fizz` files describing one instance. The framework instantiates them per parent lifecycle action, with unidirectional data flow (parent → child via param_mapping), `ready_when` gating, and action flattening into the parent Hypothesis state machine.
- **Project config (`spectral.toml`)**: Surface-agnostic project setup. Each surface has its own stubs and config params. Sub-models have their own surface configs. No platform-specific coupling in the framework.
- **Model-only actions**: Actions without stubs continue in smoke tests — model state is updated, real execution is skipped. Represents things the real system does automatically (e.g., operator reconciliation).
- **Configurable CLI binary**: `KubeConfig.binary` defaults to `oc`, supports `kubectl` or any compatible binary. Login credentials (user/password or token) configurable in spectral.toml.
- **Command logging**: `CommandRecord` captures all CLI commands executed during a run. `--show-commands` flag prints them for debugging and auditability.
- **Stub validation**: At load time, stub parameter names are checked against spec's `any` variable names. `--filter` controls which roundtrips run based on stub coverage.
- **Explicit namespace override**: Stubs can pass `-n <ns>` in `driver.run()` args to override the driver's default namespace. `_build_command` skips its default `-n` when an explicit one is present. Essential for cross-namespace operations.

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
- 20 examples x 5 steps with live stubs — all pass (~3 min)
- 100 examples x 10 steps model-only — all pass (~53s)
- `precondition()` optimization eliminated the `filter_too_much` failures that previously made exploration impossible with the 33-action model

**Composed model exploration** (model-only):
- operator.fizz (13 actions, 3 invariants) + argocd_instance.fizz (22 actions, 10 invariants)
- 50 examples x 10 steps — all pass (~5.5s)
- All 13 invariants hold; 1 unreachable action warning (ApplicationDegrades)

---

## Next Steps

1. **Split stubs** — Separate `operator_stubs.py` (oc CLI) and `argocd_stubs.py` (argocd CLI)
2. **Wire CLI** — Update `spectral-explore` CLI to load sub-models from spectral.toml and pass to builder
3. **Integration test** — Test composed model with live cluster end-to-end
4. **Phase 4: Modeler** — LLM-driven generation of `.fizz` specs from operator documentation and CRDs
5. **Phase 5: End-to-End** — Full pipeline: doc → spec → check → explore → report
6. **More surfaces** — Add API and UI stubs for cross-surface parity testing
