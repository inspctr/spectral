"""CLI entry point for spectral-driver.

Usage:
    spectral-driver run stubs.py                        # Run stubs, compare to snapshots
    spectral-driver run stubs.py --snapshot-create       # First run: create golden snapshots
    spectral-driver run stubs.py --snapshot-update       # Update golden snapshots
    spectral-driver run stubs.py --action CreateCluster  # Run a specific action only
    spectral-driver list stubs.py                        # List registered actions
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from spectral.core.types import Surface
from spectral.driver.base import DriverRegistry, KubeConfig
from spectral.driver.kubectl import KubectlDriver
from spectral.driver.loader import load_stubs_module, register_stubs

console = Console()


@click.group()
def main() -> None:
    """Spectral driver — execute action stubs against live systems."""


@main.command("list")
@click.argument("stubs_file", type=click.Path(exists=True, path_type=Path))
def list_actions(stubs_file: Path) -> None:
    """List all action implementations in a stubs file."""
    module = load_stubs_module(stubs_file)
    registry = DriverRegistry()
    registered = register_stubs(module, registry)

    if not registered:
        console.print("[yellow]No @action_impl functions found.[/yellow]")
        raise SystemExit(1)

    table = Table(title=f"Actions in {stubs_file.name}")
    table.add_column("Action", style="cyan")
    table.add_column("Surface", style="green")
    for action_name, surface_val in sorted(registered):
        table.add_row(action_name, surface_val)
    console.print(table)


@main.command()
@click.argument("stubs_file", type=click.Path(exists=True, path_type=Path))
@click.option("--namespace", "-n", default=None, help="Kubernetes namespace.")
@click.option("--context", default=None, help="Kubernetes context.")
@click.option("--kubeconfig", default=None, help="Path to kubeconfig file.")
@click.option("--action", "-a", multiple=True, help="Run only specific action(s).")
@click.option("--snapshot-dir", type=click.Path(path_type=Path), default=None,
              help="Directory for golden snapshots (default: .spectral-snapshots/).")
@click.option("--snapshot-create", is_flag=True, help="Create golden snapshots from this run.")
@click.option("--snapshot-update", is_flag=True, help="Update golden snapshots from this run.")
@click.option("--dry-run", is_flag=True, help="Load and validate stubs without executing.")
def run(
    stubs_file: Path,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
    action: tuple[str, ...],
    snapshot_dir: Path | None,
    snapshot_create: bool,
    snapshot_update: bool,
    dry_run: bool,
) -> None:
    """Run action stubs against the target system."""
    # Load stubs
    module = load_stubs_module(stubs_file)
    registry = DriverRegistry()
    registered = register_stubs(module, registry)

    if not registered:
        console.print("[red]No @action_impl functions found in stubs file.[/red]")
        raise SystemExit(1)

    console.print(f"Loaded {len(registered)} action implementation(s) from {stubs_file.name}")

    # Filter actions if specified
    if action:
        available = {a for a, _ in registered}
        for a in action:
            if a not in available:
                console.print(f"[red]Action '{a}' not found. Available: {sorted(available)}[/red]")
                raise SystemExit(1)

    # Set up drivers
    kube_config = KubeConfig(
        namespace=namespace,
        context=context,
        kubeconfig=kubeconfig,
    )
    kubectl_driver = KubectlDriver(kube_config)
    registry.register_driver(Surface.CLI, kubectl_driver)

    if dry_run:
        console.print("[green]Dry run: stubs loaded and validated successfully.[/green]")
        _print_action_table(registered)
        raise SystemExit(0)

    # Run
    asyncio.run(_execute(
        registry=registry,
        registered=registered,
        filter_actions=set(action) if action else None,
        snapshot_dir=snapshot_dir or Path(".spectral-snapshots"),
        snapshot_create=snapshot_create,
        snapshot_update=snapshot_update,
    ))


async def _execute(
    registry: DriverRegistry,
    registered: list[tuple[str, str]],
    filter_actions: set[str] | None,
    snapshot_dir: Path,
    snapshot_create: bool,
    snapshot_update: bool,
) -> None:
    """Execute action stubs and manage snapshots."""
    from spectral.driver.snapshots import SnapshotStore

    await registry.setup_all()
    store = SnapshotStore(snapshot_dir)

    try:
        actions_to_run = registered
        if filter_actions:
            actions_to_run = [(a, s) for a, s in registered if a in filter_actions]

        for step, (action_name, surface_val) in enumerate(actions_to_run):
            surface = Surface(surface_val)
            bound = registry.get(action_name, surface)
            console.print(f"\n[bold]Step {step + 1}:[/bold] {action_name} ({surface_val})")

            result = await bound()

            if result.success:
                console.print(f"  [green]OK[/green] ({result.duration_ms:.0f}ms)")
            else:
                console.print(f"  [red]FAILED[/red]: {result.error}")
                raise SystemExit(1)

            # Snapshot handling
            if result.snapshot:
                from spectral.driver.base import ObservedState
                import time
                obs = ObservedState(
                    data=result.snapshot,
                    timestamp=time.time(),
                    surface=surface,
                )
                if snapshot_create or snapshot_update:
                    store.capture(action_name, step, obs)
                    console.print(f"  [blue]Snapshot saved[/blue]")
                elif store.has_snapshot(action_name, step):
                    diff = store.compare(action_name, step, obs)
                    if diff.changed:
                        console.print(f"  [red]Snapshot mismatch:[/red]")
                        console.print(diff.summary)
                    else:
                        console.print(f"  [green]Snapshot matches[/green]")

        console.print(f"\n[bold green]All {len(actions_to_run)} action(s) completed.[/bold green]")

    finally:
        await registry.teardown_all()


def _print_action_table(registered: list[tuple[str, str]]) -> None:
    table = Table()
    table.add_column("Action", style="cyan")
    table.add_column("Surface", style="green")
    for action_name, surface_val in sorted(registered):
        table.add_row(action_name, surface_val)
    console.print(table)
