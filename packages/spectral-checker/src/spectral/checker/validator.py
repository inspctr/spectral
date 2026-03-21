"""Subset validator — ensures .fizz body code stays within the transpilable subset.

Walks Python AST of action bodies and invariant bodies, rejecting constructs
that cannot be transpiled to modeling languages (TLA+, Quint, Alloy).

Allowed:
  - Assignments (simple, subscript, augmented)
  - Dict/list/set/tuple literals and comprehensions
  - Arithmetic, comparisons, boolean ops
  - if/else (statements and expressions)
  - for loops over finite collections
  - del on subscripts
  - Calls to: all, any, len, range, set, list, dict, tuple, sorted, min, max, abs
  - return statements (in invariants)
  - String/int/float/bool/None literals
  - Subscript access (dict[key])
  - Attribute access (obj.method) for dict/list methods: .values(), .keys(), .items(), .get(), .pop(), .update(), .append(), .extend()

Rejected:
  - import / from-import
  - class / async / await / yield / with
  - exec() / eval() / globals() / locals() / __import__()
  - f-strings
  - try / except / raise (model code shouldn't need error handling)
  - Arbitrary function calls (only allowlisted builtins)
  - Lambda (use comprehensions instead)
  - Walrus operator (:=)
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field


# Builtins allowed in .fizz body code
ALLOWED_BUILTINS = frozenset({
    "all", "any", "len", "range", "set", "list", "dict", "tuple",
    "sorted", "min", "max", "abs", "int", "float", "bool", "str",
    "enumerate", "zip", "reversed", "sum",
    "unique",
})

# Methods allowed on collection objects
ALLOWED_METHODS = frozenset({
    "values", "keys", "items", "get", "pop", "update",
    "append", "extend", "remove", "insert", "copy", "clear",
    "add", "discard",
    "startswith", "endswith",  # minimal string ops for guards
})


@dataclass
class ValidationError:
    """A single validation error found in body code."""
    message: str
    line: int | None = None
    col: int | None = None
    node_type: str = ""


@dataclass
class ValidationResult:
    """Result of validating body code against the transpilable subset."""
    valid: bool
    errors: list[ValidationError] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.valid


class SubsetValidator(ast.NodeVisitor):
    """Validates that Python AST stays within the transpilable subset."""

    def __init__(self) -> None:
        self.errors: list[ValidationError] = []

    def validate(self, source: str, context: str = "") -> ValidationResult:
        """Validate a code string. context is used in error messages (e.g. 'action CreateCluster')."""
        self.errors = []
        self._context = context
        try:
            tree = ast.parse(source, mode="exec")
        except SyntaxError as e:
            self.errors.append(ValidationError(
                message=f"Syntax error in {context}: {e.msg}",
                line=e.lineno,
                col=e.offset,
            ))
            return ValidationResult(valid=False, errors=list(self.errors))

        self.visit(tree)
        return ValidationResult(valid=len(self.errors) == 0, errors=list(self.errors))

    def _reject(self, node: ast.AST, reason: str) -> None:
        self.errors.append(ValidationError(
            message=f"{self._context}: {reason}" if self._context else reason,
            line=getattr(node, "lineno", None),
            col=getattr(node, "col_offset", None),
            node_type=type(node).__name__,
        ))

    # --- Allowed nodes (visit children) ---

    def visit_Module(self, node: ast.Module) -> None:
        self.generic_visit(node)

    def visit_Expr(self, node: ast.Expr) -> None:
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.generic_visit(node)

    def visit_Delete(self, node: ast.Delete) -> None:
        self.generic_visit(node)

    def visit_If(self, node: ast.If) -> None:
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self.generic_visit(node)

    def visit_While(self, node: ast.While) -> None:
        # Allow simple while loops (useful for model simulation)
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> None:
        self.generic_visit(node)

    def visit_Pass(self, node: ast.Pass) -> None:
        pass

    def visit_Break(self, node: ast.Break) -> None:
        pass

    def visit_Continue(self, node: ast.Continue) -> None:
        pass

    # --- Expressions ---

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        self.generic_visit(node)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        self.generic_visit(node)

    def visit_UnaryOp(self, node: ast.UnaryOp) -> None:
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        self.generic_visit(node)

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        pass

    def visit_Constant(self, node: ast.Constant) -> None:
        pass

    def visit_Starred(self, node: ast.Starred) -> None:
        self.generic_visit(node)

    def visit_Tuple(self, node: ast.Tuple) -> None:
        self.generic_visit(node)

    def visit_List(self, node: ast.List) -> None:
        self.generic_visit(node)

    def visit_Set(self, node: ast.Set) -> None:
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        self.generic_visit(node)

    def visit_Slice(self, node: ast.Slice) -> None:
        self.generic_visit(node)

    # --- Comprehensions ---

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self.generic_visit(node)

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self.generic_visit(node)

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self.generic_visit(node)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self.generic_visit(node)

    def visit_comprehension(self, node: ast.comprehension) -> None:
        self.generic_visit(node)

    # --- Function calls (only allowlisted) ---

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name):
            if node.func.id not in ALLOWED_BUILTINS:
                self._reject(node, f"call to '{node.func.id}()' is not allowed; "
                             f"only {sorted(ALLOWED_BUILTINS)} are permitted")
                return
        elif isinstance(node.func, ast.Attribute):
            if node.func.attr not in ALLOWED_METHODS:
                self._reject(node, f"method call '.{node.func.attr}()' is not allowed; "
                             f"only {sorted(ALLOWED_METHODS)} are permitted")
                return
        else:
            self._reject(node, "complex call expressions are not allowed")
            return
        # Visit arguments
        self.generic_visit(node)

    # --- Keyword args in calls ---

    def visit_keyword(self, node: ast.keyword) -> None:
        self.generic_visit(node)

    # --- Rejected nodes ---

    def visit_Import(self, node: ast.Import) -> None:
        self._reject(node, "import statements are not allowed in model code")

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self._reject(node, "import statements are not allowed in model code")

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._reject(node, "function definitions are not allowed in model code")

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._reject(node, "async code is not allowed in model code")

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._reject(node, "class definitions are not allowed in model code")

    def visit_Await(self, node: ast.Await) -> None:
        self._reject(node, "async/await is not allowed in model code")

    def visit_Yield(self, node: ast.Yield) -> None:
        self._reject(node, "yield is not allowed in model code")

    def visit_YieldFrom(self, node: ast.YieldFrom) -> None:
        self._reject(node, "yield is not allowed in model code")

    def visit_Raise(self, node: ast.Raise) -> None:
        self._reject(node, "raise is not allowed in model code")

    def visit_Try(self, node: ast.Try) -> None:
        self._reject(node, "try/except is not allowed in model code")

    def visit_TryStar(self, node: ast.TryStar) -> None:
        self._reject(node, "try/except is not allowed in model code")

    def visit_With(self, node: ast.With) -> None:
        self._reject(node, "with statements are not allowed in model code")

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        self._reject(node, "async code is not allowed in model code")

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._reject(node, "async code is not allowed in model code")

    def visit_Global(self, node: ast.Global) -> None:
        self._reject(node, "global statements are not allowed in model code")

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self._reject(node, "nonlocal statements are not allowed in model code")

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._reject(node, "lambda is not allowed; use comprehensions instead")

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        self._reject(node, "f-strings are not allowed in model code")

    def visit_FormattedValue(self, node: ast.FormattedValue) -> None:
        self._reject(node, "f-strings are not allowed in model code")

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self._reject(node, "walrus operator (:=) is not allowed in model code")

    def visit_Assert(self, node: ast.Assert) -> None:
        self._reject(node, "assert is not allowed in model code; use invariants instead")

    def visit_Match(self, node: ast.Match) -> None:
        self._reject(node, "match/case is not allowed in model code")

    def generic_visit(self, node: ast.AST) -> None:
        """Visit all child nodes."""
        for child in ast.iter_child_nodes(node):
            self.visit(child)


def validate_spec(spec: object) -> ValidationResult:
    """Validate all action and invariant bodies in a FizzSpec.

    Accepts a FizzSpec but typed as object to avoid circular imports
    during early development.
    """
    from spectral.core.types import FizzSpec
    assert isinstance(spec, FizzSpec)

    validator = SubsetValidator()
    all_errors: list[ValidationError] = []

    for action in spec.actions:
        if action.body:
            result = validator.validate(action.body, context=f"action {action.name}")
            all_errors.extend(result.errors)
        if action.guard:
            # Guards are expressions, wrap in a return to make them parseable as statements
            result = validator.validate(f"__guard__ = {action.guard}", context=f"guard of action {action.name}")
            all_errors.extend(result.errors)

    for inv in spec.invariants:
        if inv.body:
            result = validator.validate(inv.body, context=f"invariant {inv.name}")
            all_errors.extend(result.errors)

    return ValidationResult(valid=len(all_errors) == 0, errors=all_errors)
