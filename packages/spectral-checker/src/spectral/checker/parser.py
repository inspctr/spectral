"""FizzBee-dialect parser — converts .fizz source into FizzSpec."""

from __future__ import annotations

import re
import textwrap

from spectral.core.types import (
    ActionDef,
    ChannelDef,
    FizzSpec,
    InitBlock,
    InvariantDef,
    NondetChoice,
    ObserveClause,
    ProcessDef,
    RoleDef,
    VarDef,
)

# Block header patterns (must appear at column 0)
_ACTION_RE = re.compile(
    r"^(?P<prefix>(?:atomic|fair)\s+)?action\s+(?P<name>\w+)\s*:"
)
_ASSERTION_RE = re.compile(
    r"^always\s+assertion\s+(?P<name>\w+)\s*:"
)
_ROLE_RE = re.compile(
    r"^role\s+(?P<name>\w+)\s*:"
)
_OBSERVABLE_RE = re.compile(
    r"^observable\s*:"
)

# Distributed process model patterns (column 0)
_PROCESS_RE = re.compile(
    r"^process\s+(?P<name>\w+)"
    r"(?:\((?P<param>\w+)\))?"
    r"(?:\s*:\s*(?P<modifier>\w+))?\s*:?\s*$"
)
_CHANNEL_RE = re.compile(
    r"^channel\s+(?P<name>\w+)(?:\s*:\s*(?P<modifier>\w+))?\s*$"
)

# Inside action bodies
# Matches: any var in expr:  OR  any var in expr where condition:
_ANY_RE = re.compile(
    r"^(?P<indent>\s*)any\s+(?P<var>\w+)\s+in\s+(?P<expr>.+?)"
    r"(?:\s+where\s+(?P<where>.+?))?\s*:\s*$"
)
_OBSERVE_RE = re.compile(
    r"^\s*observe\s+(?P<vars>.+?)\s+within\s+(?P<timeout>\d+)(?P<unit>[sm])\s*$"
)

# Inside process bodies (indented)
_DURABLE_VAR_RE = re.compile(
    r"^\s*durable\s+var\s+(?P<name>\w+)\s*(?::\s*\w+)?\s*=\s*(?P<expr>.+)$"
)
_VAR_RE = re.compile(
    r"^\s*var\s+(?P<name>\w+)\s*(?::\s*\w+)?\s*=\s*(?P<expr>.+)$"
)

# Send/receive/create/destroy in action bodies (parsed as pseudo-statements)
_SEND_RE = re.compile(
    r"^\s*send\s+(?P<channel>\w+)\s*->\s*(?P<target>.+?)\s*<-\s*(?P<msg>.+)$"
)
_RECEIVE_RE = re.compile(
    r"^\s*receive\s+(?P<var>\w+)\s+from\s+(?P<channel>\w+)\s*:\s*$"
)
_CREATE_RE = re.compile(
    r"^\s*create\s+(?P<process>\w+)\((?P<arg>.+)\)\s*$"
)
_DESTROY_RE = re.compile(
    r"^\s*destroy\s+(?P<process>\w+)\((?P<arg>.+)\)\s*$"
)


class FizzParseError(Exception):
    """Raised when a .fizz file cannot be parsed."""

    def __init__(self, message: str, line: int | None = None) -> None:
        self.line = line
        prefix = f"line {line}: " if line is not None else ""
        super().__init__(f"{prefix}{message}")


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
        """Parse a .fizz source string into a FizzSpec."""
        lines = source.split("\n")
        blocks = self._identify_blocks(lines)
        return self._build_spec(source, blocks)

    def parse_file(self, path: str) -> FizzSpec:
        """Parse a .fizz file into a FizzSpec."""
        with open(path) as f:
            return self.parse(f.read())

    def _identify_blocks(
        self, lines: list[str]
    ) -> list[dict[str, object]]:
        """
        Identify block structure by scanning for keyword headers at column 0.
        Returns a list of block descriptors with type, name, metadata, and body lines.
        """
        blocks: list[dict[str, object]] = []
        preamble_lines: list[str] = []
        current_block: dict[str, object] | None = None

        for line_num, line in enumerate(lines):
            stripped = line.strip()

            # Skip blank lines and comments when not inside a block
            if current_block is None and (not stripped or stripped.startswith("#")):
                continue

            # Try matching block headers (only at column 0, non-indented)
            if line and not line[0].isspace():
                header = self._match_header(line, line_num)
                if header is not None:
                    if current_block is not None:
                        blocks.append(current_block)
                    current_block = header
                    continue

                # Non-header, non-comment at column 0 before any block → state var
                if current_block is None and stripped and not stripped.startswith("#"):
                    preamble_lines.append(line)
                    continue

            # Inside a block — collect body lines
            if current_block is not None:
                body_lines = current_block["body_lines"]
                assert isinstance(body_lines, list)
                body_lines.append(line)

        # Close last block
        if current_block is not None:
            blocks.append(current_block)

        # Prepend preamble as a special block if non-empty
        if preamble_lines:
            blocks.insert(0, {
                "type": "preamble",
                "body_lines": preamble_lines,
                "line_num": 0,
            })

        return blocks

    def _match_header(
        self, line: str, line_num: int
    ) -> dict[str, object] | None:
        """Try to match a block header. Returns block descriptor or None."""
        m = _ACTION_RE.match(line)
        if m:
            prefix = (m.group("prefix") or "").strip()
            return {
                "type": "action",
                "name": m.group("name"),
                "atomic": prefix == "atomic",
                "fair": prefix == "fair",
                "body_lines": [],
                "line_num": line_num,
            }

        m = _ASSERTION_RE.match(line)
        if m:
            return {
                "type": "assertion",
                "name": m.group("name"),
                "body_lines": [],
                "line_num": line_num,
            }

        m = _ROLE_RE.match(line)
        if m:
            return {
                "type": "role",
                "name": m.group("name"),
                "body_lines": [],
                "line_num": line_num,
            }

        m = _OBSERVABLE_RE.match(line)
        if m:
            return {
                "type": "observable",
                "body_lines": [],
                "line_num": line_num,
            }

        m = _PROCESS_RE.match(line)
        if m:
            modifier = (m.group("modifier") or "").strip()
            return {
                "type": "process",
                "name": m.group("name"),
                "parameter": m.group("param"),
                "symmetric": modifier == "symmetric",
                "body_lines": [],
                "line_num": line_num,
            }

        m = _CHANNEL_RE.match(line)
        if m:
            modifier = (m.group("modifier") or "").strip()
            return {
                "type": "channel",
                "name": m.group("name"),
                "ordered": modifier == "ordered",
                "body_lines": [],
                "line_num": line_num,
            }

        return None

    def _build_spec(
        self, source: str, blocks: list[dict[str, object]]
    ) -> FizzSpec:
        """Convert parsed blocks into a FizzSpec."""
        actions: list[ActionDef] = []
        invariants: list[InvariantDef] = []
        roles: list[RoleDef] = []
        state_vars: dict[str, str] = {}
        observables: set[str] = set()
        processes: list[ProcessDef] = []
        channels: list[ChannelDef] = []
        init: InitBlock | None = None

        for block in blocks:
            btype = block["type"]

            if btype == "preamble":
                state_vars = self._extract_state_vars(
                    block["body_lines"]  # type: ignore[arg-type]
                )

            elif btype == "observable":
                body_lines: list[str] = block["body_lines"]  # type: ignore[assignment]
                observables = self._extract_observables(body_lines)

            elif btype == "channel":
                channels.append(ChannelDef(
                    name=block["name"],  # type: ignore[arg-type]
                    ordered=bool(block.get("ordered", False)),
                ))

            elif btype == "process":
                body_lines = block["body_lines"]  # type: ignore[assignment]
                proc = self._parse_process_body(
                    name=block["name"],  # type: ignore[arg-type]
                    parameter=block.get("parameter"),  # type: ignore[arg-type]
                    symmetric=bool(block.get("symmetric", False)),
                    body_lines=body_lines,
                )
                processes.append(proc)

            elif btype == "action":
                name: str = block["name"]  # type: ignore[assignment]
                body_lines = block["body_lines"]  # type: ignore[assignment]
                body_text = self._clean_body(body_lines)

                if name == "Init":
                    init = InitBlock(body=body_text, state_vars=dict(state_vars))
                    # Also record Init as an action so the checker can use it
                    actions.append(ActionDef(
                        name="Init",
                        atomic=True,
                        body=body_text,
                    ))
                else:
                    nondets, guard, remaining_body = self._extract_nondets_and_guard(
                        body_text
                    )
                    observe_clauses, remaining_body = self._extract_observe_clauses(
                        remaining_body
                    )
                    actions.append(ActionDef(
                        name=name,
                        atomic=bool(block.get("atomic", False)),
                        fair=bool(block.get("fair", False)),
                        nondets=nondets,
                        guard=guard,
                        body=remaining_body,
                        observe=observe_clauses,
                    ))

            elif btype == "assertion":
                body_lines = block["body_lines"]  # type: ignore[assignment]
                body_text = self._clean_body(body_lines)
                invariants.append(InvariantDef(
                    name=block["name"],  # type: ignore[arg-type]
                    body=body_text,
                ))

            elif btype == "role":
                body_lines = block["body_lines"]  # type: ignore[assignment]
                body_text = self._clean_body(body_lines)
                roles.append(RoleDef(
                    name=block["name"],  # type: ignore[arg-type]
                    body=body_text,
                ))

        if init is None:
            # Synthesize init from preamble state vars if no explicit Init action
            if state_vars:
                init_body = "\n".join(f"{k} = {v}" for k, v in state_vars.items())
                init = InitBlock(body=init_body, state_vars=state_vars)
            else:
                init = InitBlock(body="")

        return FizzSpec(
            source=source,
            init=init,
            actions=actions,
            invariants=invariants,
            roles=roles,
            state_vars=state_vars,
            observables=observables,
            processes=processes,
            channels=channels,
        )

    def _parse_process_body(
        self,
        name: str,
        parameter: str | None,
        symmetric: bool,
        body_lines: list[str],
    ) -> ProcessDef:
        """Parse the body of a process block into variables, actions, invariants, and observables."""
        variables: list[VarDef] = []
        sub_blocks: list[dict[str, object]] = []
        observables: set[str] = set()

        # Separate var declarations from nested blocks (actions, assertions, observable)
        # Process body lines are indented — we need to identify sub-blocks within them
        current_sub: dict[str, object] | None = None
        pending_var_lines: list[str] = []

        for line in body_lines:
            if not line.strip():
                if current_sub is not None:
                    sub_body = current_sub["body_lines"]
                    assert isinstance(sub_body, list)
                    sub_body.append(line)
                continue

            # Check for indented block headers within the process
            stripped = line.strip()

            # Variable declarations (var / durable var)
            m = _DURABLE_VAR_RE.match(line)
            if m and current_sub is None:
                variables.append(VarDef(
                    name=m.group("name"),
                    init_expr=m.group("expr").strip(),
                    durable=True,
                ))
                continue

            m = _VAR_RE.match(line)
            if m and current_sub is None:
                variables.append(VarDef(
                    name=m.group("name"),
                    init_expr=m.group("expr").strip(),
                    durable=False,
                ))
                continue

            # Check for sub-block headers (action, assertion, observable)
            # These are indented relative to the process but act as block headers
            m = _ACTION_RE.match(stripped)
            if m and line[0].isspace():
                if current_sub is not None:
                    sub_blocks.append(current_sub)
                prefix = (m.group("prefix") or "").strip()
                current_sub = {
                    "type": "action",
                    "name": m.group("name"),
                    "atomic": prefix == "atomic",
                    "fair": prefix == "fair",
                    "body_lines": [],
                    "line_num": 0,
                }
                continue

            m = _ASSERTION_RE.match(stripped)
            if m and line[0].isspace():
                if current_sub is not None:
                    sub_blocks.append(current_sub)
                current_sub = {
                    "type": "assertion",
                    "name": m.group("name"),
                    "body_lines": [],
                    "line_num": 0,
                }
                continue

            m = _OBSERVABLE_RE.match(stripped)
            if m and line[0].isspace():
                if current_sub is not None:
                    sub_blocks.append(current_sub)
                current_sub = {
                    "type": "observable",
                    "body_lines": [],
                    "line_num": 0,
                }
                continue

            # Body line of current sub-block
            if current_sub is not None:
                sub_body = current_sub["body_lines"]
                assert isinstance(sub_body, list)
                sub_body.append(line)

        if current_sub is not None:
            sub_blocks.append(current_sub)

        # Build actions and invariants from sub-blocks
        proc_actions: list[ActionDef] = []
        proc_invariants: list[InvariantDef] = []

        for sb in sub_blocks:
            sb_type = sb["type"]
            sb_lines: list[str] = sb["body_lines"]  # type: ignore[assignment]
            sb_text = self._clean_body(sb_lines)

            if sb_type == "action":
                sb_name: str = sb["name"]  # type: ignore[assignment]
                nondets, guard, remaining = self._extract_nondets_and_guard(sb_text)
                observe_clauses, remaining = self._extract_observe_clauses(remaining)
                proc_actions.append(ActionDef(
                    name=sb_name,
                    atomic=bool(sb.get("atomic", False)),
                    fair=bool(sb.get("fair", False)),
                    nondets=nondets,
                    guard=guard,
                    body=remaining,
                    observe=observe_clauses,
                ))
            elif sb_type == "assertion":
                proc_invariants.append(InvariantDef(
                    name=sb["name"],  # type: ignore[arg-type]
                    body=sb_text,
                ))
            elif sb_type == "observable":
                observables = self._extract_observables(sb_lines)

        return ProcessDef(
            name=name,
            parameter=parameter,
            symmetric=symmetric,
            variables=variables,
            actions=proc_actions,
            invariants=proc_invariants,
            observables=observables,
        )

    def _clean_body(self, body_lines: list[str]) -> str:
        """Dedent and strip trailing whitespace from body lines."""
        # Remove trailing lines that are blank or unindented (comments, section markers)
        while body_lines:
            line = body_lines[-1]
            stripped = line.strip()
            if not stripped:
                body_lines = body_lines[:-1]
            elif not line[0].isspace():
                # Unindented line leaked into block body (e.g. "# --- Actions ---")
                body_lines = body_lines[:-1]
            else:
                break
        if not body_lines:
            return ""
        return textwrap.dedent("\n".join(body_lines)).strip()

    def _extract_state_vars(self, lines: list[str]) -> dict[str, str]:
        """Extract top-level variable assignments from preamble lines."""
        state_vars: dict[str, str] = {}
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            # Match simple assignments: name = expr
            m = re.match(r"^(\w+)\s*=\s*(.+)$", stripped)
            if m:
                state_vars[m.group(1)] = m.group(2).strip()
        return state_vars

    def _extract_nondets_and_guard(
        self, body: str
    ) -> tuple[list[NondetChoice], str | None, str]:
        """
        Extract `any x in expr:` bindings and optional guard from an action body.

        Skips leading docstrings, peels off `any` bindings from the outside in,
        then checks if the remaining code is wrapped in a single `if` (guard).

        Returns (nondets, guard_expr_or_none, remaining_body).
        """
        nondets: list[NondetChoice] = []
        lines = body.split("\n")

        # Skip leading docstrings (triple-quoted strings)
        lines = self._skip_docstring(lines)

        # Peel off `any` bindings layer by layer
        while lines:
            m = _ANY_RE.match(lines[0])
            if m:
                where = m.group("where")
                nondets.append(NondetChoice(
                    variable=m.group("var"),
                    domain_expr=m.group("expr").strip(),
                    where_clause=where.strip() if where else None,
                ))
                # The rest of the body is indented under this `any` — dedent it
                rest = lines[1:]
                if rest:
                    lines = textwrap.dedent("\n".join(rest)).split("\n")
                else:
                    lines = []
            else:
                break

        remaining = "\n".join(lines).strip()
        if not remaining:
            return nondets, None, ""

        # Check if the entire remaining body is wrapped in a single `if`
        guard, inner_body = self._extract_guard(remaining)
        return nondets, guard, inner_body if guard else remaining

    @staticmethod
    def _skip_docstring(lines: list[str]) -> list[str]:
        """Skip a leading triple-quoted docstring, returning remaining lines."""
        if not lines:
            return lines
        first = lines[0].strip()
        if not (first.startswith('"""') or first.startswith("'''")):
            return lines
        quote = first[:3]
        # Single-line docstring: """text"""
        if first.count(quote) >= 2 and first.endswith(quote) and len(first) > 6:
            return lines[1:]
        # Multi-line docstring
        for i in range(1, len(lines)):
            if quote in lines[i]:
                return lines[i + 1:]
        return lines

    def _extract_observables(self, lines: list[str]) -> set[str]:
        """Extract observable variable names from an observable: block body.

        Only considers indented lines (part of the block). Unindented lines
        that leaked in (e.g. state vars after the block) are ignored.
        """
        observables: set[str] = set()
        for line in lines:
            # Only accept indented lines (actual block content)
            if not line or not line[0].isspace():
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            # Each line lists one or more variable names, comma-separated
            for var in stripped.split(","):
                var = var.strip()
                if var and var.isidentifier():
                    observables.add(var)
        return observables

    def _extract_observe_clauses(
        self, body: str
    ) -> tuple[list[ObserveClause], str]:
        """Extract `observe var1, var2 within Ns` lines from an action body.

        Returns (observe_clauses, remaining_body_without_observe_lines).
        """
        clauses: list[ObserveClause] = []
        remaining: list[str] = []

        for line in body.split("\n"):
            m = _OBSERVE_RE.match(line)
            if m:
                variables = [v.strip() for v in m.group("vars").split(",")]
                timeout = int(m.group("timeout"))
                if m.group("unit") == "m":
                    timeout *= 60
                clauses.append(ObserveClause(
                    variables=variables,
                    timeout_seconds=float(timeout),
                ))
            else:
                remaining.append(line)

        return clauses, "\n".join(remaining).strip()

    def _extract_guard(self, body: str) -> tuple[str | None, str]:
        """
        If the body is a single `if <expr>:` wrapping all remaining code,
        extract the condition as a guard and return the inner body.

        Returns (guard_expr, inner_body) or (None, original_body).
        """
        lines = body.split("\n")
        if not lines:
            return None, body

        first = lines[0].strip()
        # Match `if <expr>:` but not `if ... else` on the same line
        m = re.match(r"^if\s+(.+)\s*:\s*$", first)
        if not m:
            return None, body

        # Check that all remaining lines are indented (part of the if body)
        # and there's no `else`/`elif` at the same level
        rest = lines[1:]
        if not rest:
            return None, body

        for line in rest:
            if not line.strip():
                continue
            # If a non-blank line is at column 0, the `if` doesn't wrap everything
            if line[0] != " " and line[0] != "\t":
                return None, body
            # Check for else/elif at the original indent level
            stripped = line.strip()
            indent = len(line) - len(line.lstrip())
            first_indent = len(rest[0]) - len(rest[0].lstrip()) if rest[0].strip() else 0
            if indent == 0 and (stripped.startswith("else") or stripped.startswith("elif")):
                return None, body

        guard_expr = m.group(1).strip()
        inner = textwrap.dedent("\n".join(rest)).strip()
        return guard_expr, inner
