# Spectral — Project Status

**Last updated:** 2026-03-20

---

## Overall Progress

Phase 1 (Core Types + Checker + Parser) is in progress. Monorepo scaffolding is
complete with all five packages wired up. The parser is implemented; the Z3 encoder
and bounded checker are next.

| Phase | Scope | Status |
|-------|-------|--------|
| Phase 1 | Core types + Checker + Parser | **In Progress** |
| Phase 2 | Driver + Snapshots | Not started |
| Phase 3 | Explorer | Not started |
| Phase 4 | Modeler | Not started |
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

**Status: In Progress — parser done, encoder/checker not started**

| Module | Status | Description |
|--------|--------|-------------|
| `parser.py` | **Done** | FizzBee-dialect parser: block identification, state var extraction, `any` binding peeling, guard extraction, docstring handling |
| `encoder.py` | Stub | Z3 encoding of state vars, transitions, invariants |
| `bounded.py` | Stub | Bounded k-step invariant checking |
| `reachability.py` | Stub | Action reachability analysis |
| `deadlock.py` | Stub | Deadlock freedom checking |
| `cli.py` | **Done** | `spectral-check check <file>` with `--bound`, `--timeout`, `--verbose` flags |

### spectral-modeler (Doc → Model)

**Status: Scaffolded only (Phase 4)**

Placeholder CLI that exits with "not yet implemented".

### spectral-driver (Instrumentation)

**Status: Scaffolded only (Phase 2)**

Placeholder CLI that exits with "not yet implemented".

### spectral-explorer (Property-Based Testing)

**Status: Scaffolded only (Phase 3)**

Placeholder CLI that exits with "not yet implemented".

---

## Test Suite

30 tests, all passing.

| Test File | Tests | Status |
|-----------|-------|--------|
| `tests/unit/test_core/test_types.py` | 5 | All passing |
| `tests/unit/test_checker/test_parser.py` | 25 | All passing |

### Test Coverage for Parser

- Minimal spec (Init only)
- Simple actions with guards
- Atomic and fair action modifiers
- Single and nested `any` bindings
- Guard extraction from wrapping `if`
- No guard for multi-statement bodies
- State variable extraction from preamble
- Dict/list state vars
- Invariant bodies (single-line, multi-line, with docstrings)
- Role parsing
- Edge cases: empty source, comments only, action without body
- **Fixture files:** `counter.fizz` and `k8s_operator.fizz` parse correctly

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
| SMT solver | z3-solver |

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
│   ├── spectral-checker/       # Model checking — parser done
│   ├── spectral-modeler/       # Doc → model — scaffolded
│   ├── spectral-driver/        # Instrumentation — scaffolded
│   └── spectral-explorer/      # Exploratory testing — scaffolded
├── tests/
│   ├── unit/test_core/         # Core type tests
│   ├── unit/test_checker/      # Parser tests
│   ├── integration/            # Empty
│   └── fixtures/sample_specs/  # counter.fizz, k8s_operator.fizz
└── examples/k8s-operator/      # Empty structure
```

---

## Next Steps (Phase 1 remaining)

1. **`encoder.py`** — Z3 encoding for fixed-key dicts, ints, bools
2. **`bounded.py`** — Bounded invariant checking (k-step)
3. **`reachability.py`** — Action reachability analysis
4. **`deadlock.py`** — Deadlock freedom checking
5. Test suite: hand-written .fizz specs with known valid/invalid invariants
6. End-to-end: `spectral-check check counter.fizz` produces correct results
