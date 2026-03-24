"""CLI entry point for spectral-checker: `spectral-check spec.fizz`."""

from __future__ import annotations

from pathlib import Path

import click

from spectral.checker.bounded import BoundedChecker
from spectral.checker.parser import FizzParser
from spectral.checker.pluscal import transpile
from spectral.checker.simulator import Simulator
from spectral.checker.validator import validate_spec
from spectral.core.config import CheckerConfig


@click.group()
def main() -> None:
    """Spectral checker — verify .fizz model specifications."""


@main.command()
@click.argument("spec_file", type=click.Path(exists=True, path_type=Path))
@click.option("--bound", "-k", default=20, help="Maximum number of steps to check.")
@click.option("--timeout", "-t", default=60, help="Solver timeout in seconds.")
@click.option("--verbose", "-v", is_flag=True, help="Verbose output.")
@click.option("--validate-only", is_flag=True, help="Only validate subset compliance, don't simulate.")
def check(spec_file: Path, bound: int, timeout: int, verbose: bool, validate_only: bool) -> None:
    """Check a .fizz spec for invariant violations, unreachable actions, and deadlocks."""
    parser = FizzParser()
    spec = parser.parse_file(str(spec_file))

    # Subset validation
    val_result = validate_spec(spec)
    if not val_result.valid:
        click.secho("VALIDATION ERRORS:", fg="red", bold=True)
        for err in val_result.errors:
            click.echo(f"  {err.message}")
            if err.line is not None:
                click.echo(f"    at line {err.line}")
        raise SystemExit(1)

    if validate_only:
        click.secho("VALID", fg="green", bold=True)
        click.echo("  All code stays within the transpilable subset.")
        raise SystemExit(0)

    # Concrete simulation
    config = CheckerConfig(bound=bound, timeout_seconds=timeout, verbose=verbose)
    simulator = Simulator(config)
    sim_result = simulator.simulate(spec)
    result = sim_result.verification

    if verbose:
        click.echo(f"\n  States explored: {sim_result.states_explored}")
        click.echo(f"  Max depth reached: {sim_result.max_depth_reached}")
        click.echo(f"  Actions fired: {sorted(sim_result.actions_fired)}")

    if result.valid:
        click.secho("PASS", fg="green", bold=True)
        click.echo(f"  All invariants hold within {bound} steps "
                    f"({sim_result.states_explored} states explored).")
    else:
        click.secho("FAIL", fg="red", bold=True)
        for ce in result.counterexamples:
            click.echo(f"\n  Invariant violated: {ce.violated_invariant}")
            for i, step in enumerate(ce.steps):
                click.echo(f"    Step {i + 1}: {step.action}")
                if verbose and step.nondet_choices:
                    for k, v in step.nondet_choices.items():
                        click.echo(f"      {k} = {v}")
            if verbose:
                click.echo(f"    Final state: {ce.final_state}")

    if result.unreachable_actions:
        click.secho("\nWARNING: Unreachable actions:", fg="yellow")
        for name in result.unreachable_actions:
            click.echo(f"  - {name}")

    if result.deadlock_states:
        click.secho(f"\nWARNING: {len(result.deadlock_states)} deadlock state(s) found.", fg="yellow")
        if verbose:
            for ds in result.deadlock_states:
                click.echo(f"  State: {ds}")

    raise SystemExit(0 if result.valid else 1)


@main.command()
@click.argument("spec_file", type=click.Path(exists=True, path_type=Path))
@click.option("--output", "-o", type=click.Path(path_type=Path), default=None,
              help="Output .tla file (default: stdout).")
def pluscal(spec_file: Path, output: Path | None) -> None:
    """Transpile a .fizz spec to PlusCal/TLA+."""
    parser = FizzParser()
    spec = parser.parse_file(str(spec_file))

    tla_source = transpile(spec)

    if output:
        output.write_text(tla_source)
        click.echo(f"Wrote {output}")
    else:
        click.echo(tla_source, nl=False)
