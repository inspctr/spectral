"""CLI entry point for spectral-explorer.

Usage:
    spectral-explore smoke spec.fizz --stubs stubs.py           # Run roundtrip smoke tests
    spectral-explore explore spec.fizz --stubs stubs.py         # Full Hypothesis exploration
    spectral-explore roundtrips spec.fizz                       # List roundtrips (no execution)
    spectral-explore explore spec.fizz                          # Model-only (no stubs needed)
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from spectral.checker.parser import FizzParser
from spectral.checker.roundtrips import find_roundtrips
from spectral.core.types import Surface
from spectral.driver.base import DriverRegistry, KubeConfig
from spectral.driver.kubectl import KubectlDriver
from spectral.driver.loader import load_stubs_module, register_stubs

console = Console()


@click.group()
def main() -> None:
    """Spectral explorer — property-based exploratory testing."""


@main.command()
@click.argument("spec_file", type=click.Path(exists=True, path_type=Path))
@click.option("--bound", "-k", default=6, help="Maximum roundtrip length.")
@click.option("--max", "max_count", default=20, help="Maximum roundtrips to show.")
@click.option("--init-only", is_flag=True, help="Only show roundtrips returning to init.")
def roundtrips(spec_file: Path, bound: int, max_count: int, init_only: bool) -> None:
    """List roundtrip action sequences found in the spec (no execution)."""
    parser = FizzParser()
    spec = parser.parse_file(str(spec_file))

    rts = find_roundtrips(spec, bound=bound, max_roundtrips=max_count, init_only=init_only)

    if not rts:
        console.print("[yellow]No roundtrips found within bound.[/yellow]")
        raise SystemExit(0)

    table = Table(title=f"Roundtrips in {spec_file.name} (bound={bound})")
    table.add_column("#", style="dim", width=4)
    table.add_column("Sequence", style="cyan")
    table.add_column("Length", justify="right")
    table.add_column("Returns To", style="green")

    for i, rt in enumerate(rts, 1):
        table.add_row(
            str(i),
            " → ".join(rt.action_names),
            str(len(rt.steps)),
            "init" if rt.returns_to_init else rt.target_state_label,
        )

    console.print(table)
    console.print(f"\nFound {len(rts)} roundtrip(s).")


@main.command()
@click.argument("spec_file", type=click.Path(exists=True, path_type=Path))
@click.option("--stubs", type=click.Path(exists=True, path_type=Path), required=True,
              help="Instrumentation stubs file.")
@click.option("--namespace", "-n", default=None, help="Kubernetes namespace.")
@click.option("--context", default=None, help="Kubernetes context.")
@click.option("--kubeconfig", default=None, help="Path to kubeconfig file.")
@click.option("--bound", "-k", default=6, help="Maximum roundtrip length.")
@click.option("--max", "max_count", default=20, help="Maximum roundtrips to test.")
@click.option("--init-only", is_flag=True, help="Only test roundtrips returning to init.")
def smoke(
    spec_file: Path,
    stubs: Path,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
    bound: int,
    max_count: int,
    init_only: bool,
) -> None:
    """Run roundtrip smoke tests to verify stubs are executable."""
    from spectral.explorer.smoke import run_smoke_tests

    parser = FizzParser()
    spec = parser.parse_file(str(spec_file))

    # Set up registry
    registry = DriverRegistry()
    module = load_stubs_module(stubs)
    register_stubs(module, registry)

    kube_config = KubeConfig(namespace=namespace, context=context, kubeconfig=kubeconfig)
    kubectl_driver = KubectlDriver(kube_config)
    registry.register_driver(Surface.CLI, kubectl_driver)

    console.print(f"Running smoke tests: {spec_file.name} + {stubs.name}")

    report = run_smoke_tests(
        spec, registry,
        bound=bound,
        max_roundtrips=max_count,
        init_only=init_only,
    )

    # Display results
    for r in report.results:
        seq = " → ".join(s.action for s in r.steps) if r.steps else r.roundtrip.action_sequence
        if r.passed:
            console.print(f"  [green]PASS[/green] {seq}")
        elif r.error and "No stub" in r.error:
            console.print(f"  [yellow]SKIP[/yellow] {seq} ({r.error})")
        else:
            console.print(f"  [red]FAIL[/red] {seq}")
            if r.error:
                console.print(f"        {r.error}")

    console.print(f"\n{report.passed} passed, {report.failed} failed, {report.skipped} skipped "
                  f"(of {report.total} roundtrips)")

    raise SystemExit(0 if report.all_passed else 1)


@main.command()
@click.argument("spec_file", type=click.Path(exists=True, path_type=Path))
@click.option("--stubs", type=click.Path(exists=True, path_type=Path), default=None,
              help="Instrumentation stubs file (optional — model-only if omitted).")
@click.option("--namespace", "-n", default=None, help="Kubernetes namespace.")
@click.option("--context", default=None, help="Kubernetes context.")
@click.option("--kubeconfig", default=None, help="Path to kubeconfig file.")
@click.option("--max-examples", default=50, help="Hypothesis max examples.")
@click.option("--stateful-step-count", default=10, help="Max steps per test case.")
def explore(
    spec_file: Path,
    stubs: Path | None,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
    max_examples: int,
    stateful_step_count: int,
) -> None:
    """Run full Hypothesis exploratory testing against a .fizz spec."""
    from hypothesis import settings as h_settings

    from spectral.explorer.builder import build_state_machine

    parser = FizzParser()
    spec = parser.parse_file(str(spec_file))

    # Set up registry
    registry = DriverRegistry()
    if stubs:
        module = load_stubs_module(stubs)
        registered = register_stubs(module, registry)
        console.print(f"Loaded {len(registered)} stub(s) from {stubs.name}")

        kube_config = KubeConfig(namespace=namespace, context=context, kubeconfig=kubeconfig)
        kubectl_driver = KubectlDriver(kube_config)
        registry.register_driver(Surface.CLI, kubectl_driver)
    else:
        console.print("[yellow]No stubs provided — running model-only exploration.[/yellow]")

    console.print(f"Exploring {spec_file.name} (max_examples={max_examples}, "
                  f"steps={stateful_step_count})")

    # Build the state machine
    machine_cls = build_state_machine(spec, registry)

    # Configure and run Hypothesis
    test_settings = h_settings(
        max_examples=max_examples,
        stateful_step_count=stateful_step_count,
        deadline=None,  # No per-example deadline for live system testing
    )

    # Hypothesis runs the state machine via its TestCase integration
    try:
        machine_cls.TestCase.settings = test_settings
        # Run via unittest
        import unittest

        suite = unittest.TestLoader().loadTestsFromTestCase(machine_cls.TestCase)
        runner = unittest.TextTestRunner(verbosity=2)
        result = runner.run(suite)

        if result.wasSuccessful():
            console.print("\n[bold green]Exploration passed.[/bold green]")
            raise SystemExit(0)
        else:
            console.print("\n[bold red]Exploration found failures.[/bold red]")
            raise SystemExit(1)

    except Exception as e:
        console.print(f"\n[bold red]Exploration error: {e}[/bold red]")
        raise SystemExit(1)
