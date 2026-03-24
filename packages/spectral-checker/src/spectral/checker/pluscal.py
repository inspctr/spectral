"""Fizz-to-PlusCal transpiler.

Converts a FizzSpec AST into PlusCal source code suitable for the
TLA+ toolbox and TLC model checker.

Mapping overview:

    Fizz                          PlusCal / TLA+
    ─────────────────────────     ──────────────────────────────────
    x = 0  (state var)           variables x = 0;
    action Name:                  label in fair process
    atomic action Name:           single-label block (no yield points)
    any x in [1,2,3]:             with x \\in {1, 2, 3}
    any x in dict:                with x \\in DOMAIN dict
    any x in expr where cond:     with x \\in {y \\in expr : cond(y)}
    if guard:  (top-level)        await guard;
    always assertion Inv:          Inv == body  (TLA+ definition)
    process Name:                 process Name = "Name"
    process Name(id):             process Name \\in ProcessSet
    channel ch                    variable ch = <<>>;
    send ch -> dst <- msg         ch := Append(ch, msg);
    receive msg from ch:          await ch /= <<>>; msg := Head(ch); ch := Tail(ch);

Usage:
    from spectral.checker.pluscal import transpile
    pluscal_source = transpile(spec)
"""

from __future__ import annotations

import ast
import re
import textwrap
from dataclasses import dataclass, field
from typing import Any

from spectral.core.types import (
    ActionDef,
    ChannelDef,
    FizzSpec,
    InvariantDef,
    NondetChoice,
    ProcessDef,
    VarDef,
)


def transpile(spec: FizzSpec) -> str:
    """Transpile a FizzSpec to PlusCal source wrapped in a TLA+ module.

    Returns a complete .tla file content that can be processed by the
    TLA+ toolbox's PlusCal translator.
    """
    t = _Transpiler(spec)
    return t.emit()


@dataclass
class _Transpiler:
    """Stateful transpiler that walks the FizzSpec AST."""

    spec: FizzSpec
    _indent: int = 0
    _lines: list[str] = field(default_factory=list)
    _label_counter: int = 0

    def emit(self) -> str:
        module_name = _module_name(self.spec)
        self._lines = []

        # TLA+ module header
        self._raw(f"---- MODULE {module_name} ----")
        self._raw("EXTENDS Integers, Sequences, TLC, FiniteSets")
        self._raw("")
        self._raw("Range(f) == {f[x] : x \\in DOMAIN f}")
        self._raw("")

        if self.spec.is_distributed:
            self._emit_distributed()
        else:
            self._emit_centralized()

        # Invariants as TLA+ definitions
        self._emit_invariants()

        # TLA+ module footer
        self._raw("")
        self._raw(f"====")

        return "\n".join(self._lines) + "\n"

    # ------------------------------------------------------------------
    # Centralized model
    # ------------------------------------------------------------------

    def _emit_centralized(self) -> None:
        self._raw("(*--algorithm Spec")

        # Variables
        self._raw("variables")
        with self._indented():
            for name, init_expr in self.spec.state_vars.items():
                val = _py_to_pluscal_expr(init_expr)
                self._line(f"{name} = {val};")

        self._raw("")

        # Single fair process containing all actions as either/or
        self._raw("fair process Main = \"main\"")
        self._raw("begin")
        with self._indented():
            self._line("Loop:")
            with self._indented():
                self._line("while TRUE do")
                with self._indented():
                    actions = [a for a in self.spec.actions if a.name != "Init"]
                    self._emit_action_dispatch(actions)
                self._line("end while;")
        self._raw("end process;")
        self._raw("")
        self._raw("end algorithm; *)")

    # ------------------------------------------------------------------
    # Distributed model
    # ------------------------------------------------------------------

    def _emit_distributed(self) -> None:
        self._raw("(*--algorithm Spec")

        # Channels as global variables
        self._raw("variables")
        with self._indented():
            for ch in self.spec.channels:
                self._line(f"{ch.name} = <<>>;")
            # Global state vars (if any)
            for name, init_expr in self.spec.state_vars.items():
                val = _py_to_pluscal_expr(init_expr)
                self._line(f"{name} = {val};")

        self._raw("")

        # Each process definition becomes a PlusCal process
        for proc_def in self.spec.processes:
            self._emit_process(proc_def)

        self._raw("end algorithm; *)")

    def _emit_process(self, proc: ProcessDef) -> None:
        if proc.is_parameterized:
            # Use a set of process IDs
            set_name = f"{proc.name}Set"
            self._raw(f"fair process {proc.name} \\in {set_name}")
        else:
            self._raw(f"fair process {proc.name} = \"{proc.name}\"")

        # Process-local variables
        if proc.variables:
            self._raw("variables")
            with self._indented():
                for v in proc.variables:
                    val = _py_to_pluscal_expr(v.init_expr)
                    self._line(f"{v.name} = {val};")

        self._raw("begin")
        with self._indented():
            label = f"{proc.name}_Loop"
            self._line(f"{label}:")
            with self._indented():
                self._line("while TRUE do")
                with self._indented():
                    actions = [a for a in proc.actions if a.name != "Init"]
                    if actions:
                        self._emit_action_dispatch(actions, proc)
                    else:
                        self._line("skip;")
                self._line("end while;")
        self._raw("end process;")
        self._raw("")

    # ------------------------------------------------------------------
    # Action dispatch (either/or)
    # ------------------------------------------------------------------

    def _emit_action_dispatch(
        self,
        actions: list[ActionDef],
        proc: ProcessDef | None = None,
    ) -> None:
        """Emit an either/or block dispatching to each action."""
        if not actions:
            self._line("skip;")
            return

        for i, action in enumerate(actions):
            keyword = "either" if i == 0 else "or"
            self._line(f"{keyword}")
            with self._indented():
                self._emit_action_body(action, proc)

        self._line("end either;")

    def _emit_action_body(
        self,
        action: ActionDef,
        proc: ProcessDef | None = None,
    ) -> None:
        """Emit a single action's body as PlusCal statements."""
        # Label for the action
        label = _make_label(action.name, proc)
        self._line(f"{label}:")

        with self._indented():
            # Nondeterministic choices → with x \in domain
            indent_depth = 0
            for nd in action.nondets:
                domain = _py_to_pluscal_domain(nd)
                if nd.where_clause:
                    filtered = _py_to_pluscal_expr(nd.where_clause)
                    self._line(f"with {nd.variable} \\in {{{nd.variable} \\in {domain} : {filtered}}} do")
                else:
                    self._line(f"with {nd.variable} \\in {domain} do")
                self._indent += 1
                indent_depth += 1

            # Guard → await
            if action.guard:
                guard_expr = _py_to_pluscal_expr(action.guard)
                self._line(f"await {guard_expr};")

            # Body statements
            self._emit_body(action.body, proc)

            # Close with blocks
            for _ in range(indent_depth):
                self._indent -= 1
                self._line("end with;")

    def _emit_body(self, body: str, proc: ProcessDef | None = None) -> None:
        """Transpile Python-like body statements to PlusCal."""
        if not body.strip():
            self._line("skip;")
            return

        for stmt in _split_statements(body):
            stmt = stmt.strip()
            if not stmt or stmt.startswith("#") or stmt.startswith('"""') or stmt.startswith("'''"):
                continue

            pluscal = _transpile_statement(stmt, proc)
            if pluscal:
                for line in pluscal:
                    self._line(line)

    # ------------------------------------------------------------------
    # Invariants
    # ------------------------------------------------------------------

    def _emit_invariants(self) -> None:
        all_invs: list[tuple[str, InvariantDef]] = []

        # Top-level invariants
        for inv in self.spec.invariants:
            all_invs.append(("", inv))

        # Process-scoped invariants
        for proc in self.spec.processes:
            for inv in proc.invariants:
                all_invs.append((proc.name, inv))

        if not all_invs:
            return

        self._raw("")
        self._raw("\\* Invariants")
        for prefix, inv in all_invs:
            name = f"{prefix}_{inv.name}" if prefix else inv.name
            body_expr = _invariant_body_to_tla(inv.body, self.spec)
            self._raw(f"{name} == {body_expr}")
            self._raw("")

        # Combined invariant
        names = [f"{p}_{inv.name}" if p else inv.name for p, inv in all_invs]
        self._raw("TypeInvariant == " + r" /\ ".join(names))

    # ------------------------------------------------------------------
    # Output helpers
    # ------------------------------------------------------------------

    def _raw(self, text: str) -> None:
        """Emit a raw line (no indentation)."""
        self._lines.append(text)

    def _line(self, text: str) -> None:
        """Emit an indented line."""
        prefix = "    " * self._indent
        self._lines.append(f"{prefix}{text}")

    class _indented_ctx:
        def __init__(self, transpiler: _Transpiler):
            self.t = transpiler

        def __enter__(self):
            self.t._indent += 1
            return self

        def __exit__(self, *args):
            self.t._indent -= 1

    def _indented(self):
        return self._indented_ctx(self)


# ======================================================================
# Expression translation helpers
# ======================================================================


def _module_name(spec: FizzSpec) -> str:
    """Derive a TLA+ module name from the spec source."""
    # Try to extract from comment header
    for line in spec.source.split("\n")[:5]:
        m = re.match(r"#\s*spec:\s*(\w+)", line)
        if m:
            return m.group(1)
    return "Spec"


def _make_label(action_name: str, proc: ProcessDef | None) -> str:
    """Create a PlusCal label for an action."""
    if proc:
        return f"{proc.name}_{action_name}"
    return action_name


def _py_to_pluscal_expr(expr: str) -> str:
    """Convert a Python expression to PlusCal/TLA+ syntax.

    Handles common patterns:
        {}          → [x \\in {} |-> {}]  or <<>>
        []          → <<>>
        {a, b}      → {a, b}   (sets stay as sets)
        True/False  → TRUE/FALSE
        and/or/not  → /\\ \\/ ~
        in          → \\in
        not in      → \\notin
        len(x)      → Len(x)
        ==          → =
        !=          → /=
        dict[key]   → dict[key]
    """
    if expr is None:
        return "TRUE"

    expr = expr.strip()

    # Empty collections
    if expr == "{}":
        return "{}"
    if expr == "[]":
        return "<<>>"
    if expr == "None":
        return "NULL"

    # Booleans
    expr = re.sub(r'\bTrue\b', 'TRUE', expr)
    expr = re.sub(r'\bFalse\b', 'FALSE', expr)
    expr = re.sub(r'\bNone\b', 'NULL', expr)

    # Membership (before logical ops so "not in" is handled first)
    expr = re.sub(r'\bnot\s+in\b', r'\\notin', expr)

    # Logical operators (use raw replacement strings)
    expr = re.sub(r'\band\b', r'/\\', expr)
    expr = re.sub(r'\bor\b', r'\\/', expr)
    expr = re.sub(r'\bnot\b', '~', expr)

    # Membership (after "not in" is already handled)
    expr = re.sub(r'\bin\b', r'\\in', expr)

    # Python tuple as set: (a, b) → {a, b} (for `in` membership checks)
    expr = re.sub(r'\\\s*in\s+\(([^)]+)\)', lambda m: r'\in {' + m.group(1) + '}', expr)

    # Comparison
    expr = expr.replace("!=", "/=")
    expr = expr.replace("==", "=")

    # Builtins
    expr = re.sub(r'\blen\(', 'Len(', expr)

    # Dict literals: {"key": val, ...} → [key |-> val, ...]  (before string-key sub)
    expr = _convert_dict_literals(expr)

    # String-key dict subscript: x["key"] → x.key  (also after ] for chained access)
    expr = re.sub(r'(\w|\])\["(\w+)"\]', r'\1.\2', expr)
    expr = re.sub(r"(\w|\])\['(\w+)'\]", r'\1.\2', expr)

    # List literals → sequences
    expr = _convert_list_literals(expr)

    # .values() → range of function
    expr = re.sub(r'(\w+)\.values\(\)', r'Range(\1)', expr)
    expr = re.sub(r'(\w+)\.keys\(\)', r'DOMAIN \1', expr)

    return expr


def _convert_dict_literals(expr: str) -> str:
    """Convert Python dict literals {"k": v} to TLA+ records [k |-> v]."""
    # Simple dict pattern: {"key": val, "key2": val2}
    def _replace_dict(m):
        inner = m.group(1)
        # Parse key: value pairs
        pairs = []
        for pair in re.finditer(r'"(\w+)"\s*:\s*([^,}]+)', inner):
            key, val = pair.group(1), pair.group(2).strip()
            val = val.rstrip(",").strip()
            pairs.append(f"{key} |-> {val}")
        if pairs:
            return "[" + ", ".join(pairs) + "]"
        return m.group(0)

    # Match dict literals (simple cases)
    expr = re.sub(r'\{([^{}]*"[^{}]*:[^{}]*)\}', _replace_dict, expr)
    return expr


def _convert_list_literals(expr: str) -> str:
    """Convert Python list literals [a, b, c] to TLA+ sequences <<a, b, c>>."""
    # Simple case: top-level list
    if expr.startswith("[") and expr.endswith("]"):
        inner = expr[1:-1]
        # Don't convert dict comprehensions, subscripts, or TLA+ records
        if "for" not in inner and ":" not in inner and "|->" not in inner:
            return f"<<{inner}>>"
    return expr


def _py_to_pluscal_domain(nd: NondetChoice) -> str:
    """Convert a NondetChoice domain to a PlusCal set expression."""
    domain = nd.domain_expr.strip()

    # List literal → set literal: [1, 2, 3] → {1, 2, 3}
    if domain.startswith("[") and domain.endswith("]"):
        inner = domain[1:-1]
        if "for" not in inner:
            return f"{{{inner}}}"

    # Set literal stays as-is
    if domain.startswith("{") and domain.endswith("}"):
        return domain

    # dict iteration → DOMAIN dict
    # "any x in some_dict" → DOMAIN some_dict
    if re.match(r'^[a-zA-Z_]\w*$', domain):
        # Could be a dict or set variable — use DOMAIN for dict-like
        return f"DOMAIN {domain}"

    return _py_to_pluscal_expr(domain)


def _transpile_statement(stmt: str, proc: ProcessDef | None = None) -> list[str]:
    """Transpile a single Python statement to PlusCal lines."""
    lines: list[str] = []

    # Assignment: x = expr
    m = re.match(r'^(\w+)\s*=\s*(.+)$', stmt)
    if m and not stmt.startswith("if ") and not stmt.startswith("for "):
        var = m.group(1)
        expr = _py_to_pluscal_expr(m.group(2))
        lines.append(f"{var} := {expr};")
        return lines

    # Augmented assignment: x += expr, x -= expr
    m = re.match(r'^(\w+)\s*(\+=|-=|\*=)\s*(.+)$', stmt)
    if m:
        var, op, expr = m.group(1), m.group(2), _py_to_pluscal_expr(m.group(3))
        ops = {"+=": "+", "-=": "-", "*=": "*"}
        lines.append(f"{var} := {var} {ops[op]} {expr};")
        return lines

    # Nested subscript: x[k1][k2] = expr  (before single subscript)
    m = re.match(r'^(\w+)\[(.+?)\]\[(.+?)\]\s*=\s*(.+)$', stmt)
    if m:
        var = m.group(1)
        k1 = _py_to_pluscal_expr(m.group(2))
        k2_raw = m.group(3).strip()
        expr = _py_to_pluscal_expr(m.group(4))
        # String key → .key in EXCEPT path
        k2_match = re.match(r'^["\'](\w+)["\']$', k2_raw)
        if k2_match:
            lines.append(f"{var} := [{var} EXCEPT ![{k1}].{k2_match.group(1)} = {expr}];")
        else:
            k2 = _py_to_pluscal_expr(k2_raw)
            lines.append(f"{var} := [{var} EXCEPT ![{k1}][{k2}] = {expr}];")
        return lines

    # Simple subscript: x[key] = expr
    m = re.match(r'^(\w+)\[(.+?)\]\s*=\s*(.+)$', stmt)
    if m:
        var = m.group(1)
        key = _py_to_pluscal_expr(m.group(2))
        expr = _py_to_pluscal_expr(m.group(3))
        lines.append(f"{var} := [{var} EXCEPT ![{key}] = {expr}];")
        return lines

    # del x[key] → remove key from dict
    m = re.match(r'^del\s+(\w+)\[(.+?)\]$', stmt)
    if m:
        var, key = m.group(1), _py_to_pluscal_expr(m.group(2))
        lines.append(f"{var} := [k \\in (DOMAIN {var} \\ {{{key}}}) |-> {var}[k]];")
        return lines

    # send ch -> target <- msg
    m = re.match(r'^send\s+(\w+)\s*->\s*(.+?)\s*<-\s*(.+)$', stmt)
    if m:
        ch, target, msg = m.group(1), m.group(2), _py_to_pluscal_expr(m.group(3))
        lines.append(f"{ch} := Append({ch}, {msg});")
        return lines

    # receive msg from ch:
    m = re.match(r'^receive\s+(\w+)\s+from\s+(\w+)\s*:', stmt)
    if m:
        var, ch = m.group(1), m.group(2)
        lines.append(f"await {ch} /= <<>>;")
        lines.append(f"{var} := Head({ch});")
        lines.append(f"{ch} := Tail({ch});")
        return lines

    # Dict literal assignment: x[k] = {key: val, ...}
    # Already handled by subscript assignment above

    # pass → skip
    if stmt == "pass":
        lines.append("skip;")
        return lines

    # Append: x.append(val)
    m = re.match(r'^(\w+)\.append\((.+)\)$', stmt)
    if m:
        var, val = m.group(1), _py_to_pluscal_expr(m.group(2))
        lines.append(f"{var} := Append({var}, {val});")
        return lines

    # Fallback: emit as comment
    lines.append(f"\\* TODO: {stmt}")
    return lines


def _split_statements(body: str) -> list[str]:
    """Split a Python body into individual statements.

    Handles multi-line dict literals by joining continuation lines.
    Strips docstrings.
    """
    lines = body.split("\n")
    statements: list[str] = []
    current: list[str] = []
    brace_depth = 0
    bracket_depth = 0
    paren_depth = 0
    in_docstring = False

    for line in lines:
        stripped = line.strip()

        # Skip docstrings
        if stripped.startswith('"""') or stripped.startswith("'''"):
            if in_docstring:
                in_docstring = False
                continue
            if stripped.endswith('"""') and len(stripped) > 3:
                continue  # Single-line docstring
            if stripped.endswith("'''") and len(stripped) > 3:
                continue
            in_docstring = True
            continue
        if in_docstring:
            continue

        if not stripped:
            continue

        # Track brace/bracket/paren depth for multi-line expressions
        for ch in stripped:
            if ch == '{':
                brace_depth += 1
            elif ch == '}':
                brace_depth -= 1
            elif ch == '[':
                bracket_depth += 1
            elif ch == ']':
                bracket_depth -= 1
            elif ch == '(':
                paren_depth += 1
            elif ch == ')':
                paren_depth -= 1

        current.append(stripped)

        if brace_depth <= 0 and bracket_depth <= 0 and paren_depth <= 0:
            statements.append(" ".join(current))
            current = []
            brace_depth = 0
            bracket_depth = 0
            paren_depth = 0

    if current:
        statements.append(" ".join(current))

    return statements


def _invariant_body_to_tla(body: str, spec_ref: FizzSpec | None = None) -> str:
    """Convert an invariant body to a TLA+ expression.

    Handles simple return expressions and all()/any() comprehensions.
    """
    # Strip docstrings
    lines = body.strip().split("\n")
    cleaned = []
    in_docstring = False
    for line in lines:
        s = line.strip()
        if s.startswith('"""') or s.startswith("'''"):
            if in_docstring:
                in_docstring = False
                continue
            if (s.endswith('"""') and len(s) > 3) or (s.endswith("'''") and len(s) > 3):
                continue
            in_docstring = True
            continue
        if in_docstring:
            continue
        cleaned.append(s)
    # Handle multi-statement invariants: local var assignment + return
    # e.g., "valid = {a, b}  return all(x in valid ...)"
    # → inline the local variable into the return expression
    local_vars: dict[str, str] = {}
    return_expr = None
    for line in cleaned:
        m = re.match(r'^(\w+)\s*=\s*(.+)$', line)
        if m and not line.startswith("return "):
            local_vars[m.group(1)] = m.group(2)
        elif line.startswith("return "):
            return_expr = line[7:].strip()
        else:
            # Could be a bare expression as the return
            return_expr = line

    if return_expr and local_vars:
        # Inline local vars into the return expression
        for var, val in local_vars.items():
            return_expr = re.sub(rf'\b{var}\b', val, return_expr)
        body = return_expr
    else:
        body = " ".join(cleaned).strip()

    # Strip "return" prefix
    if body.startswith("return "):
        body = body[7:].strip()

    # all(expr for x in coll if cond) → \\A x \\in coll : cond => expr
    # (check with `if` first since it's more specific)
    m = re.match(r'^all\(\s*(.+?)\s+for\s+(\w+)\s+in\s+(.+?)\s+if\s+(.+?)\s*\)$', body)
    if m:
        expr, var, coll, cond = m.group(1), m.group(2), m.group(3), m.group(4)
        expr = _py_to_pluscal_expr(expr)
        coll = _py_to_pluscal_expr(coll)
        cond = _py_to_pluscal_expr(cond)
        return f"\\A {var} \\in {coll} : ({cond}) => ({expr})"

    # all(expr for x in coll) → \\A x \\in coll : expr
    m = re.match(r'^all\(\s*(.+?)\s+for\s+(\w+)\s+in\s+(.+?)\s*\)$', body)
    if m:
        expr, var, coll = m.group(1), m.group(2), m.group(3)
        expr = _py_to_pluscal_expr(expr)
        coll = _py_to_pluscal_expr(coll)
        return f"\\A {var} \\in {coll} : {expr}"

    # any(expr for x in coll) → \\E x \\in coll : expr
    m = re.match(r'^any\(\s*(.+?)\s+for\s+(\w+)\s+in\s+(.+?)\s*\)$', body)
    if m:
        expr, var, coll = m.group(1), m.group(2), m.group(3)
        expr = _py_to_pluscal_expr(expr)
        coll = _py_to_pluscal_expr(coll)
        return f"\\E {var} \\in {coll} : {expr}"

    # if quiescent(): return expr1  return expr2
    # → (Len(ch1) = 0 /\ Len(ch2) = 0 ...) => (expr1) /\ (~(...) => expr2)
    # Simplified: quiescent => expr1  (since else is TRUE)
    m = re.match(r'^if\s+quiescent\(\)\s*:\s*return\s+(.+?)\s+return\s+(.+)$', body)
    if m:
        quiescent_expr, else_expr = m.group(1), m.group(2)
        quiescent_expr = _py_to_pluscal_expr(quiescent_expr)
        else_expr = _py_to_pluscal_expr(else_expr)
        # Build quiescence condition from channels
        ch_names = [ch.name for ch in spec_ref.channels] if spec_ref else []
        if ch_names:
            quiescent_cond = " /\\ ".join(f"Len({ch}) = 0" for ch in ch_names)
        else:
            quiescent_cond = "TRUE"
        if else_expr == "TRUE":
            return f"({quiescent_cond}) => ({quiescent_expr})"
        return f"(({quiescent_cond}) => ({quiescent_expr})) /\\ (~({quiescent_cond}) => ({else_expr}))"

    # Chained comparison: 0 <= x <= 10 → 0 <= x /\ x <= 10
    m = re.match(r'^(\w+|\d+)\s*(<=|<|>=|>)\s*(\w+)\s*(<=|<|>=|>)\s*(\w+|\d+)$', body)
    if m:
        left, op1, mid, op2, right = m.groups()
        return f"{left} {op1} {mid} /\\ {mid} {op2} {right}"

    return _py_to_pluscal_expr(body)
