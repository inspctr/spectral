# Spectral — Project Status

**Last updated:** 2026-03-24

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
instance-scoped preconditions and invariants. **Observation system** enables
verifying real system state matches the model after actions, with configurable
timeouts for eventually-consistent systems. **Unbounded name generation** via
`unique()` domains enables Hypothesis to explore beyond fixed name pools while
BFS uses configurable finite substitution for sanity checking. 229 unit tests
passing; live cluster smoke tests and exploration verified against OSD 4.14
with GitOps operator v1.20. **Coverage-guided exploration** uses
`hypothesis.target()` to bias search toward unexplored state-transition
regions.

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
| `types.py` | Done | `FizzSpec`, `ActionDef`, `NondetChoice` (with `is_unique`/`unique_prefix`), `InvariantDef`, `InitBlock`, `RoleDef`, `ActionStub`, `Surface`, `Parameter`, `ObserveClause` |
| `results.py` | Done | `VerificationResult`, `CounterexampleTrace`, `TraceStep`, `ActionResult`, `ReproStep`, `DiscrepancyReport` |
| `config.py` | Done | `CheckerConfig` (with `unique_pool_size`) |
| `project.py` | Done | `ProjectConfig`, `SurfaceConfig`, `SubModelConfig` — loads `spectral.toml` project config including sub-model definitions |

### spectral-checker (Model Checking)

**Status: Complete — concrete BFS simulation with unique() pool substitution**

Chose concrete simulation over Z3 to reach live testing faster. The `.fizz`
language subset is AST-validated to keep future transpilation (TLA+/Quint/Alloy)
possible. `unique()` domains are substituted with finite pools during BFS.

| Module | Status | Description |
|--------|--------|-------------|
| `parser.py` | Done | FizzBee-dialect parser: block identification, state var extraction, `any` binding peeling, guard extraction, `observable:` block parsing, `observe ... within ...` clause extraction |
| `validator.py` | Done | AST-based transpilable Python subset validator. Rejects imports, lambdas, f-strings, arbitrary calls, try/except, async. Allows `unique()` |
| `simulator.py` | Done | Concrete BFS state explorer with `exec()`-based action evaluation, cartesian nondet enumeration, invariant checking. `unique()` domains substituted with `prefix-0`, `prefix-1`, ... pools (configurable size) |
| `roundtrips.py` | Done | BFS-based minimal cycle finder in state graphs (for CRUD-style smoke test loops) |
| `bounded.py` | Done | Bounded k-step invariant checking (delegates to Simulator) |
| `reachability.py` | Done | Action reachability analysis (delegates to Simulator) |
| `deadlock.py` | Done | Deadlock freedom checking (delegates to Simulator) |
| `pluscal.py` | Done | Fizz-to-PlusCal/TLA+ transpiler: centralized + distributed specs, dict/record/list literals, nondets, guards, channels, quiescent invariants |
| `cli.py` | Done | `spectral-check check <file>` with `--bound`, `--timeout`, `--verbose`, `--validate-only` flags; `spectral-check pluscal <file>` with `--output` |

### spectral-driver (Instrumentation)

**Status: Complete — oc/kubectl driver with command logging, snapshots, stubs, and observers**

| Module | Status | Description |
|--------|--------|-------------|
| `base.py` | Done | `Driver` protocol, `DriverRegistry` (action + observer registration), `BoundAction`, `BoundObserver`, `ObservedState`, `KubeConfig` with `from_surface_params()` factory, `ResourceTracker`, login credentials |
| `kubectl.py` | Done | Async oc/kubectl wrapper: configurable binary, `oc login` (user/password or token), auto-retry on Unauthorized, `CommandRecord` logging, explicit `-n` override support, isolated kubeconfig, apply, delete, patch, label, observe, wait_for |
| `playwright.py` | Done | Async Playwright browser driver: `PlaywrightConfig` (from_surface_params), `PlaywrightDriver` (setup/teardown/screenshot/vision_query/vision_verify), `ScreenshotRecord`, LLM vision verification via Claude API |
| `decorators.py` | Done | `@action_impl(action_name, surface)` and `@observe_impl(model_name, surface)` decorators for stub/observer registration |
| `loader.py` | Done | `load_stubs_module(path)`, `register_stubs(module, registry)` — discovers and registers both `@action_impl` and `@observe_impl` functions |
| `snapshots.py` | Done | `SnapshotStore` with K8s-aware diffing (auto-ignores uid, resourceVersion, etc.) |
| `cli.py` | Done | `spectral-driver list/run` with `--dry-run`, `--snapshot-create/update`, `--action`, `--namespace`, `--context` |

### spectral-explorer (Property-Based Testing)

**Status: Complete — Hypothesis state machine + roundtrip smoke tests + sub-model support + observation + unique() strategies**

| Module | Status | Description |
|--------|--------|-------------|
| `builder.py` | Done | Builds Hypothesis `RuleBasedStateMachine` from `.fizz` spec. Uses `precondition()` for state-only guards and dynamic domain emptiness (AST-based guard analysis), `assume()` only for choice-dependent guards. Sub-model actions flattened as `{sm_name}__{action}` rules with instance-scoped preconditions. `_execute_observations()` polls observer stubs after actions with observe clauses. Resets unique counters per test run. Optional `coverage_guided=True` records (action, state-region) transitions and feeds coverage metrics to `hypothesis.target()`. Action log + command capture for deterministic reproducer output on failure |
| `findings.py` | Done | Deterministic reproducer output on exploration failure: shell script with exact CLI commands (heredocs for stdin) + markdown report with trace table, command blocks, exit codes. No LLM — all derived from action log and driver command records |
| `coverage.py` | Done | Coverage tracker for guided exploration. `abstract_state()` reduces model state to coarse-grained regions (bool values, int sign buckets, collection cardinality buckets). `CoverageTracker` tracks per-case and global (action, region) pairs with JSON save/load persistence. `ExplorationProgress` tracks examples, steps, action counts, errors with periodic console reporting, state persistence for suspend/resume |
| `model.py` | Done | Model state tracker with sub-model support: `ModelState` (initialize, apply_action, check_invariants, notify_sub_models, check_all_invariants), `SubModelInstance` (per-instance state with param injection), `SubModelManager` (instance lifecycle, ready_when gating, param_mapping, cross-instance invariant checking) |
| `strategies.py` | Done | Translates `NondetChoice` to Hypothesis strategies; splits static vs dynamic domains. `unique()` → counter-based strategy producing `prefix-0`, `prefix-1`, etc. Thread-safe counters reset per test run |
| `smoke.py` | Done | Roundtrip-based smoke tests. Model-only actions (no stub) update model state and continue without aborting |
| `validation.py` | Done | Stub parameter validation against spec, roundtrip classification (full/partial/model_only), roundtrip filtering by executability, stub coverage warning for unstubbed actions with parameters |
| `cli.py` | Done | `spectral-explore roundtrips/smoke/explore` — accepts project dir or explicit --spec/--stubs. Loads sub-models from spectral.toml. Supports `--surface`, `--filter`, `--dry-run`, `--no-validate`, `--show-commands`, `--model-only`, `--coverage`, `--progress-interval`, `--state-dir`, `--resume`. Ctrl+C graceful interruption with state persistence |

### spectral-modeler (Doc → Model)

**Status: Scaffolded only (Phase 4)**

Placeholder CLI that exits with "not yet implemented".

---

## Unbounded Name Generation (`unique()`)

The `unique()` domain enables models to generate arbitrary fresh identifiers
instead of choosing from fixed name pools. This removes artificial bounds on
state space exploration.

**Fizz syntax:**
```fizz
action CreateArgoCD:
    any instance_name in unique("argocd"):
        any ns in unique("ns"):
            if instance_name not in argocd_instances:
                ...

action CreateApplication:
    any app_name in unique("app"):
        any project in app_projects:        # dynamic domain — existing projects
            any dest_ns in unique("dest-ns"):
                ...
```

**Dual behavior:**
- **BFS (model checking)**: Substitutes a finite pool of synthetic names
  (`argocd-0`, `argocd-1`, `argocd-2`). Pool size configurable via
  `CheckerConfig.unique_pool_size` (default 3). Sufficient for invariant
  checking, reachability analysis, and deadlock detection.
- **Hypothesis (exploration)**: Counter-based strategy produces fresh names
  monotonically (`argocd-0`, `argocd-1`, ..., `argocd-N`). No upper bound —
  Hypothesis naturally limits via step count. Counters reset per test run.

**Design rationale:**
- Names in ArgoCD/K8s are opaque identifiers — the specific value doesn't
  affect system behavior
- Fixed pools (`["team-a", "team-b"]`) artificially limit state space to 2–3
  instances, missing multi-instance interaction bugs
- `unique()` lets Hypothesis explore 5, 10, 15+ instances per run
- BFS remains useful as a spec sanity check with bounded substitution

---

## Coverage-Guided Exploration

The coverage system biases Hypothesis toward unexplored state-transition
regions. Instead of random walk through the state space, the explorer
tracks which (action, state-region) pairs have been exercised and uses
`hypothesis.target()` to maximize coverage across test cases.

**State abstraction:**
Model state is reduced to coarse-grained "regions" — structurally distinct
states rather than every possible value:
- Bools: exact value
- Ints: sign bucket (negative, zero, positive)
- Strings: opaque ("str")
- Collections (dict/list/set): cardinality bucket (0, 1, 2, 3+)

Two states are in the same region if they have the same structure: same
variables with the same abstracted values. This means "1 item in items" and
"2 items in items" are different regions, but "items = {a: 1}" and
"items = {b: 2}" are the same region.

**How it works:**
1. `CoverageTracker` records (action_name, state_region) after each action
2. At test case teardown, two `target()` calls report metrics:
   - `transition_coverage`: total unique pairs in this test case
   - `new_coverage`: pairs not seen in any previous test case
3. Hypothesis optimizes toward test cases with higher coverage values
4. Global coverage accumulates across test cases — later cases must find
   genuinely new regions to score high on `new_coverage`

**CLI usage:**
```bash
spectral-explore explore project/ --coverage
spectral-explore explore project/ --coverage --max-examples 1000  # more examples = stronger effect
```

**Results on gitops-operator model:**
- Without coverage: random walk, explores same regions repeatedly
- With coverage (50 examples × 15 steps): 58 unique (action, region) transitions
- Effect is more pronounced with more examples (Hypothesis docs recommend 1000+)

**Future extension:**
- Instrumentation-based coverage: use real system coverage (code lines, API endpoints)
  as an additional `target()` signal alongside model-based coverage

---

## Observation System

The observation system verifies that the real system state matches what the
model predicts after actions execute. This is the oracle mechanism that turns
action fuzzing into true model-based testing.

**Fizz syntax:**
```fizz
# Declare which state vars can be checked against reality
observable:
    ha_enabled
    server_replicas
    notifications_enabled

action ConfigureHA:
    any enabled in [True, False]:
        ha_enabled = enabled
        observe ha_enabled within 30s

action ScaleArgoCD:
    any component in ["server_replicas", "repo_replicas"]:
        any replicas in [1, 2, 3]:
            ...
            observe server_replicas, repo_replicas within 30s
```

**Observer stubs** — one per model per surface, returning multiple observed
values per call to conserve API/CLI calls:
```python
@observe_impl("argocd", Surface.CLI)
async def observe_argocd_cli(driver, instance_name, namespace) -> dict:
    result = await driver.run("-n", namespace, "get", "argocd", instance_name, "-o", "json")
    spec = (result.response_data or {}).get("spec", {})
    return {
        "ha_enabled": spec.get("ha", {}).get("enabled", False),
        "server_replicas": spec.get("server", {}).get("replicas", 1),
        "notifications_enabled": spec.get("notifications", {}).get("enabled", False),
    }
```

**Execution flow:**
1. Action stubs execute (existing behavior)
2. If the action has `observe` clauses, the framework calls registered observers
3. Compares returned values against model state for each observed variable
4. If mismatch, retries every 2s up to the `within` timeout
5. If still mismatched after timeout → `AssertionError` with clear mismatch details
6. If no observer registered → silently skipped (model-only mode works unchanged)

**Design principles:**
- `observable:` marks where user expectation can clash with reality
- `within 30s` encodes the user's expectation of system responsiveness
- Different surfaces can observe different vars (CLI shows spec, UI shows status)
- Framework intersects: (observe clause vars) ∩ (observable declaration) ∩ (observer returned keys)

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
binary = "oc"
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
binary = "oc"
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
spectral-explore explore examples/gitops-operator/             # Hypothesis (with stubs)
spectral-explore explore examples/gitops-operator/ --model-only  # model-only (no cluster)
spectral-explore roundtrips examples/gitops-operator/          # list cycles

# Or without project config:
spectral-explore smoke --spec spec.fizz --stubs stubs.py
```

---

## Test Suite

441 tests, all passing.

| Test File | Tests | Description |
|-----------|-------|-------------|
| `tests/unit/test_core/test_types.py` | 7 | Core type construction, `NondetChoice.is_unique` |
| `tests/unit/test_core/test_project.py` | 22 | ProjectConfig loading: surfaces, sub-models, params, nested sub-models |
| `tests/unit/test_checker/test_parser.py` | 34 | Parser: blocks, guards, nondets, roles, fixtures, observables, distributed |
| `tests/unit/test_checker/test_validator.py` | 36 | Subset validator: allowed/rejected constructs |
| `tests/unit/test_checker/test_simulator.py` | 21 | Simulator: counter, k8s_operator, gitops_operator, violations, reachability, deadlock, unique() pools |
| `tests/unit/test_checker/test_distributed.py` | 40 | Distributed simulator: process model, channels, send/receive, fault injection |
| `tests/unit/test_checker/test_pluscal.py` | 54 | PlusCal transpiler: expressions, statements, invariants, counter/k8s/distributed specs |
| `tests/unit/test_driver/test_base.py` | 16 | Registry, bound actions, config, resource tracker |
| `tests/unit/test_driver/test_decorators.py` | 4 | `@action_impl` decorator metadata |
| `tests/unit/test_driver/test_kubectl.py` | 22 | Kubectl driver: command building, binary config, login, isolated kubeconfig, mocked subprocess |
| `tests/unit/test_driver/test_playwright.py` | 33 | PlaywrightDriver: config, screenshots, vision query/verify, setup/teardown, mocked browser |
| `tests/unit/test_driver/test_loader.py` | 6 | Stubs loading from temp files |
| `tests/unit/test_driver/test_snapshots.py` | 12 | Snapshot capture, compare, K8s field ignoring |
| `tests/unit/test_explorer/test_strategies.py` | 12 | Static/dynamic domain splitting, unique() counter strategy |
| `tests/unit/test_explorer/test_model.py` | 25 | Model state, sub-model instances, sub-model managers, lifecycle notifications |
| `tests/unit/test_explorer/test_builder.py` | 11 | Hypothesis state machine runs, violation detection, observation pass/fail/skip, unique() unbounded growth |
| `tests/unit/test_explorer/test_distributed_explorer.py` | 30 | Distributed explorer: process rules, channel operations, fault rules |
| `tests/unit/test_explorer/test_coverage.py` | 25 | State abstraction, coverage tracker, save/load persistence, ExplorationProgress tracking, coverage-guided builder integration |
| `tests/unit/test_explorer/test_roundtrips.py` | 9 | Roundtrip extraction from counter and gitops specs |
| `tests/unit/test_explorer/test_validation.py` | 15 | Stub validation, roundtrip classification, filtering, stub coverage warnings |
| `tests/unit/test_explorer/test_findings.py` | 7 | Findings reproducer: directory creation, shell script generation, markdown report |

---

## Fixture Specs

| File | Description |
|------|-------------|
| `tests/fixtures/sample_specs/counter.fizz` | Simple counter (x=0..10, Increment/Decrement/Reset) |
| `tests/fixtures/sample_specs/k8s_operator.fizz` | Kubernetes operator (FooCluster CRUD) |
| `tests/fixtures/sample_specs/buggy_counter.fizz` | Counter with no upper bound guard (deliberate bug) |
| `tests/fixtures/sample_specs/gitops_operator.fizz` | OpenShift GitOps Operator: 20 actions, 11 invariants |
| `tests/fixtures/sample_specs/distributed_ping_pong.fizz` | Distributed ping-pong: 2 processes, channels, quiescent invariant |

## Example Projects

| Directory | Description |
|-----------|-------------|
| `examples/gitops-operator/` | Split model: `operator.fizz` (10 actions, 3 invariants, `unique()` names) + `argocd_instance.fizz` (49 actions, 16 invariants, 6 observables, 5 observe clauses, `unique()` names). Covers: instance config (HA, SSO, RBAC, scaling, notifications, admin), sync windows (allow/deny with manual override), sync options (ServerSideApply, Replace, CreateNamespace, PruneLast, FailOnSharedResource), resource hooks (PreSync/PostSync/SyncFail), ApplicationSets (template-based app generation), health transitions (Healthy, Progressing, Degraded, Suspended), orphaned resources, cascade/non-cascade deletion, multi-source apps, tracking strategies. Split stubs: `operator_stubs.py` (4 stubs) + `argocd_stubs.py` (15 stubs + 1 observer). Sub-model composition wired end-to-end via CLI. |
| `examples/argo-rollouts/` | `rollout.fizz` (27 actions, 10 invariants). Covers: rollout lifecycle (Healthy/Progressing/Paused/Degraded), canary strategy (setWeight steps, pause steps, inline analysis, promotion), blue-green strategy (preview scale-up, pre/post-promotion analysis, promotion gate, active switch, rollback), AnalysisRun lifecycle (Pending/Running/Successful/Failed/Inconclusive), background analysis, manual abort/promote, recovery from degraded, traffic management, ReplicaSet scaling. BFS: 16,781 states at bound=5. Hypothesis: 118 coverage transitions at 100×20. |
| `examples/image-updater/` | `image_updater.fizz` (25 actions, 7 invariants). Covers: ImageUpdater CR lifecycle, application matching, registry polling, update strategies (semver/newest-build/alphabetical/digest), write-back methods (ArgoCD API imperative vs git commit declarative), ArgoCD sync reaction (auto/manual), credential lifecycle (valid/expired/auth_error), multi-CR conflict detection (thrashing), rate limiting, git push conflicts. BFS: 31,780 states at bound=4. Hypothesis: 71 coverage transitions at 100×20. |
| `examples/argo-platform/` | Composed model: `platform.fizz` (29 actions, 10 invariants) + `argocd_config.fizz` sub-model (7 actions, 3 invariants). Models the full Argo platform with cross-system interactions: ArgoCD operator + ArgoCD instances + Image Updater + Rollouts. Applications are the shared nexus. Key cross-system scenarios: image update during active rollout, rollout abort → image updater retry loop, auto-sync + manual promotion gate, operator deletes ArgoCD while rollout in progress, credential expiry during canary. BFS: 70,667 states at bound=6 (all reachable at bound=9). Hypothesis composed: 72 coverage transitions at 100×25. |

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
│   └── spectral-explorer/      # Hypothesis state machine + sub-models + observation — complete
├── tests/
│   ├── unit/test_core/         # 29 tests
│   ├── unit/test_checker/      # 185 tests
│   ├── unit/test_driver/       # 81 tests
│   ├── unit/test_explorer/     # 146 tests
│   ├── integration/            # Empty
│   └── fixtures/sample_specs/  # counter, k8s_operator, buggy_counter, gitops_operator, distributed_ping_pong
├── examples/gitops-operator/   # Split model: operator.fizz + argocd_instance.fizz + stubs + observer
├── examples/argo-rollouts/    # rollout.fizz — progressive delivery (canary + blue-green)
├── examples/image-updater/    # image_updater.fizz — automatic container image updates
└── examples/argo-platform/    # Composed: platform.fizz + argocd_config.fizz sub-model
```

---

## Key Design Decisions

- **Concrete simulation over Z3**: Prioritized reaching live tests fast. Z3 encoding can be added later.
- **Transpilable Python subset**: AST-validated `.fizz` bodies reject imports, lambdas, arbitrary calls, etc. Keeps TLA+/Quint/Alloy transpilation open.
- **Static vs dynamic nondets**: `any x in [1,2,3]` becomes a Hypothesis strategy; `any name in items` is resolved from model state at runtime via `random.choice()`.
- **`unique()` domains**: `any name in unique("prefix")` generates unbounded fresh identifiers. BFS substitutes a finite pool (configurable size, default 3) for sanity checking. Hypothesis uses a counter-based strategy for unbounded exploration. Opaque identifiers (names, namespaces) use `unique()`; enum-like values (policies, booleans, providers) stay as fixed lists.
- **Roundtrip extraction**: BFS finds minimal cycles (e.g., Create→Delete) in the state graph for stub smoke tests, avoiding full exploration.
- **Guards as `precondition()` + `assume()`**: AST analysis splits guards — state-only guards become `@precondition` (Hypothesis skips the rule entirely before generating inputs), choice-dependent guards use `assume()`. This solved a critical `filter_too_much` issue with complex models (33 actions).
- **Parameterized sub-model templates**: Sub-models are `.fizz` files describing one instance. The framework instantiates them per parent lifecycle action, with unidirectional data flow (parent → child via param_mapping), `ready_when` gating, and action flattening into the parent Hypothesis state machine.
- **Observation as user expectation**: `observable:` marks state vars where model and reality can diverge. `observe X within 30s` encodes the user's expectation of system responsiveness — a timeout violation is a real finding.
- **Observer stubs per surface**: Different surfaces observe different state. One observer per model per surface returns multiple vars per call. Framework intersects requested vars with what the observer provides.
- **Project config (`spectral.toml`)**: Surface-agnostic project setup. Each surface has its own stubs and config params. Sub-models have their own surface configs. No platform-specific coupling in the framework.
- **Session management**: Auto-retry on Unauthorized in KubectlDriver, pre-flight connectivity check, login credentials in spectral.toml. Enables multi-hour unattended test runs.
- **Model-only actions**: Actions without stubs continue in smoke tests — model state is updated, real execution is skipped. Represents things the real system does automatically (e.g., operator reconciliation).
- **Configurable CLI binary**: `KubeConfig.binary` defaults to `oc`, supports `kubectl` or any compatible binary. Login credentials (user/password or token) configurable in spectral.toml.
- **Command logging**: `CommandRecord` captures all CLI commands executed during a run. `--show-commands` flag prints them for debugging and auditability.
- **Stub validation**: At load time, stub parameter names are checked against spec's `any` variable names. `--filter` controls which roundtrips run based on stub coverage.
- **Explicit namespace override**: Stubs can pass `-n <ns>` in `driver.run()` args to override the driver's default namespace. `_build_command` skips its default `-n` when an explicit one is present. Essential for cross-namespace operations.
- **Coverage-guided exploration**: `hypothesis.target()` maximizes state-transition coverage. State abstraction (sign buckets, cardinality buckets) identifies structurally distinct states. Tracks per-case and cross-case novelty. Effect strengthens with more examples. Extensible to instrumentation-based coverage.

---

## Live Cluster Verification

Successfully ran against a live OSD 4.14 cluster with OpenShift GitOps
operator v1.20.0 (March 2026).

**Smoke tests (split stubs, unique() names):**
- 13 passed, 0 failed, 7 model-only skipped (20 roundtrips, 63 `oc` commands)
- Names generated: `argocd-0`, `argocd-1`, `ns-0`, `app-ns-0`
- Split stubs: `operator_stubs.py` (4 stubs) + `argocd_stubs.py` (15 stubs)

**Hypothesis exploration (unique() names):**
- Live: 5×5 with stubs — passes (~126s)
- Names generated: `argocd-0` through `argocd-5`, `ns-0` through `ns-5`
- Endurance run: 1135 examples × 20 steps — ran 3h12m, found missing stub bug (CreateMultiSourceApplication), fixed and verified with 167-example re-run (0 errors)
- Auto-login on Unauthorized kept session alive throughout

**Model-only exploration:**
- 50 examples × 10 steps — passes (~17s)
- Composed model: operator.fizz (10 actions) + argocd_instance.fizz (49 actions) = 59 rules

---

## Recent Additions (March 2026)

- **Distributed process model (Phase 6a-6b)**: Parser, validator, simulator, and explorer support for `process`, `channel`, `send`/`receive`, fault injection (drop, reorder, duplicate, partition, crash, restart)
- **Fizz-to-PlusCal transpiler**: `spectral-check pluscal` converts .fizz specs to PlusCal/TLA+ for verification with the TLA+ toolbox. Handles centralized + distributed specs, dict/record/list literals, nondets, guards, channel operations, quiescent invariants
- **PlaywrightDriver**: Browser automation driver with LLM vision verification for WEB_UI surface testing. 19 UI stubs for operator + ArgoCD actions via OpenShift Console and ArgoCD UI
- **Isolated kubeconfig**: Stubs can use a dedicated kubeconfig for parallel work during exploration
- **Stub coverage warning**: Validation warns when spec actions with parameters have no registered stubs (model-only execution risk)
- **Deterministic reproducer output**: On exploration failure, writes `findings/<timestamp>-<action>/` with `reproduce.sh` (shell script with exact CLI commands) and `finding.md` (markdown report with trace table). No LLM — all derived from action log and driver command records

## Next Steps

1. **Phase 4: Modeler** — LLM-driven generation of `.fizz` specs from operator documentation and CRDs
2. **Phase 5: End-to-End** — Full pipeline: doc → spec → check → explore → report
3. **Cross-surface parity testing** — Run same roundtrips through CLI and UI stubs, compare results
4. **More stubs** — Add stubs for remaining ArgoCD model features (sync windows, sync options, hooks, ApplicationSets)
