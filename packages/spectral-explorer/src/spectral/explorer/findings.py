"""Deterministic reproducer output for exploration failures.

When exploration finds a failing trace, this module writes:
  findings/<timestamp>-<action>/
    reproduce.sh   — shell script that replays the CLI commands
    finding.md     — markdown description of the failure

No LLM usage — all output is derived directly from the action log
and driver command log.
"""

from __future__ import annotations

import shlex
import textwrap
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class ActionStep:
    """A single step in the exploration trace."""

    action: str
    kwargs: dict[str, Any]
    qualified_name: str = ""
    commands: list[CommandStep] = field(default_factory=list)


@dataclass
class CommandStep:
    """A CLI command executed during a step."""

    command: list[str]
    stdin: str | None
    returncode: int
    stdout: str
    stderr: str


def write_finding(
    output_dir: Path,
    action_log: list[ActionStep],
    error_message: str,
    failing_action: str,
) -> Path:
    """Write a reproducer for a failing exploration trace.

    Args:
        output_dir: Base directory (e.g. project dir or state_dir).
        action_log: Ordered list of ActionSteps with recorded commands.
        error_message: The assertion error message.
        failing_action: The action that failed.

    Returns:
        Path to the created findings directory.
    """
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    # Sanitize action name for use in directory name
    safe_action = failing_action.replace("__", "-").replace(" ", "_")
    finding_dir = output_dir / "findings" / f"{ts}-{safe_action}"
    finding_dir.mkdir(parents=True, exist_ok=True)

    _write_shell_script(finding_dir / "reproduce.sh", action_log, error_message)
    _write_markdown(finding_dir / "finding.md", action_log, error_message, failing_action)

    return finding_dir


def _write_shell_script(
    path: Path,
    action_log: list[ActionStep],
    error_message: str,
) -> None:
    """Write a shell script that replays the CLI commands."""
    lines = [
        "#!/usr/bin/env bash",
        "# Auto-generated reproducer — spectral exploration failure",
        f"# Generated: {datetime.now(timezone.utc).isoformat()}",
        "#",
        f"# Error: {error_message}",
        "#",
        "# This script replays the CLI commands from the failing trace.",
        "# Review and adjust before running against a live cluster.",
        "",
        'set -euo pipefail',
        "",
    ]

    for i, step in enumerate(action_log):
        step_num = i + 1
        # Action header comment
        kwargs_str = ", ".join(f"{k}={v!r}" for k, v in step.kwargs.items())
        lines.append(f"# Step {step_num}: {step.action}({kwargs_str})")

        if not step.commands:
            lines.append("# (no CLI commands — model-only action)")
            lines.append("")
            continue

        for cmd in step.commands:
            cmd_str = " ".join(shlex.quote(p) for p in cmd.command)
            if cmd.stdin:
                # Use heredoc for stdin
                lines.append(f"{cmd_str} <<'SPECTRAL_EOF'")
                lines.append(cmd.stdin.rstrip())
                lines.append("SPECTRAL_EOF")
            else:
                lines.append(cmd_str)

            if cmd.returncode != 0:
                lines.append(f"# ^ returned {cmd.returncode}: {cmd.stderr.strip()}")

        lines.append("")

    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o755)


def _write_markdown(
    path: Path,
    action_log: list[ActionStep],
    error_message: str,
    failing_action: str,
) -> None:
    """Write a markdown description of the finding."""
    lines = [
        "# Exploration Finding",
        "",
        f"**Date:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
        f"**Failing action:** `{failing_action}`",
        f"**Error:** `{error_message}`",
        "",
        "## Trace",
        "",
        "| Step | Action | Parameters |",
        "|------|--------|------------|",
    ]

    for i, step in enumerate(action_log):
        step_num = i + 1
        kwargs_str = ", ".join(f"`{k}={v!r}`" for k, v in step.kwargs.items())
        marker = " **FAILED**" if step is action_log[-1] else ""
        lines.append(f"| {step_num} | `{step.action}` | {kwargs_str}{marker} |")

    lines.append("")
    lines.append("## CLI Commands")
    lines.append("")

    for i, step in enumerate(action_log):
        if not step.commands:
            continue
        step_num = i + 1
        lines.append(f"### Step {step_num}: `{step.action}`")
        lines.append("")
        for cmd in step.commands:
            cmd_str = " ".join(shlex.quote(p) for p in cmd.command)
            lines.append("```bash")
            if cmd.stdin:
                lines.append(f"{cmd_str} <<'EOF'")
                lines.append(cmd.stdin.rstrip())
                lines.append("EOF")
            else:
                lines.append(cmd_str)
            lines.append("```")
            if cmd.returncode != 0:
                lines.append(f"\n> Exit code {cmd.returncode}: `{cmd.stderr.strip()}`")
            lines.append("")

    lines.append("## Reproducer")
    lines.append("")
    lines.append("```bash")
    lines.append("./reproduce.sh")
    lines.append("```")
    lines.append("")

    path.write_text("\n".join(lines) + "\n")
