"""CLI entry point for spectral-explorer.

Usage:
    spectral-explore smoke spec.fizz --stubs stubs.py           # Run roundtrip smoke tests
    spectral-explore explore spec.fizz --stubs stubs.py         # Full Hypothesis exploration
    spectral-explore roundtrips spec.fizz                       # List roundtrips (no execution)
    spectral-explore live spec.fizz --stubs stubs.py            # Run against a live cluster
    spectral-explore explore spec.fizz                          # Model-only (no stubs needed)
"""

from __future__ import annotations

import asyncio
import subprocess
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


def _setup_registry(
    stubs: Path,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
    timeout: int = 60,
) -> DriverRegistry:
    """Create a DriverRegistry with stubs loaded and kubectl driver configured."""
    registry = DriverRegistry()
    module = load_stubs_module(stubs)
    registered = register_stubs(module, registry)

    kube_config = KubeConfig(
        namespace=namespace,
        context=context,
        kubeconfig=kubeconfig,
        timeout=timeout,
    )
    kubectl_driver = KubectlDriver(kube_config)
    registry.register_driver(Surface.CLI, kubectl_driver)

    return registry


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

    registry = _setup_registry(stubs, namespace, context, kubeconfig)

    console.print(f"Running smoke tests: {spec_file.name} + {stubs.name}")

    report = run_smoke_tests(
        spec, registry,
        bound=bound,
        max_roundtrips=max_count,
        init_only=init_only,
    )

    _print_smoke_report(report)
    raise SystemExit(0 if report.all_passed else 1)


@main.command()
@click.argument("spec_file", type=click.Path(exists=True, path_type=Path))
@click.option("--stubs", type=click.Path(exists=True, path_type=Path), required=True,
              help="Instrumentation stubs file.")
@click.option("--namespace", "-n", default="openshift-gitops",
              help="Kubernetes namespace (default: openshift-gitops).")
@click.option("--context", default=None, help="Kubernetes context.")
@click.option("--kubeconfig", default=None, help="Path to kubeconfig file.")
@click.option("--server", default=None, help="OpenShift API server URL (runs oc login).")
@click.option("--token", default=None, help="OpenShift login token (used with --server).")
@click.option("--timeout", default=120, help="Per-action timeout in seconds.")
@click.option("--bound", "-k", default=4, help="Maximum roundtrip length.")
@click.option("--max", "max_count", default=20, help="Maximum roundtrips to test.")
@click.option("--init-only", is_flag=True, help="Only test roundtrips returning to init.")
@click.option("--dry-run", is_flag=True, help="Show what would run without executing.")
def live(
    spec_file: Path,
    stubs: Path,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
    server: str | None,
    token: str | None,
    timeout: int,
    bound: int,
    max_count: int,
    init_only: bool,
    dry_run: bool,
) -> None:
    """Run roundtrip tests against a live OpenShift/Kubernetes cluster.

    Assumes the GitOps operator is already installed on the cluster.
    Actions without stubs (e.g. OperatorReconcile, SyncCompletes) are
    tracked in the model only — the real cluster handles them automatically.

    \b
    Examples:
      # Using current kubeconfig/oc login session:
      spectral-explore live spec.fizz --stubs stubs.py

      # With explicit OpenShift login:
      spectral-explore live spec.fizz --stubs stubs.py \\
          --server https://api.cluster.example.com:6443 \\
          --token sha256~...

      # With a specific kubeconfig and namespace:
      spectral-explore live spec.fizz --stubs stubs.py \\
          --kubeconfig ~/.kube/my-cluster --namespace my-gitops-ns
    """
    from spectral.explorer.smoke import run_smoke_tests

    parser = FizzParser()
    spec = parser.parse_file(str(spec_file))

    # --- OpenShift login (if --server/--token provided) ---
    if server:
        _oc_login(server, token)

    # --- Set up driver registry ---
    registry = _setup_registry(stubs, namespace, context, kubeconfig, timeout=timeout)
    registered = [
        (name, surf) for name, surf in registry.all_bindings()
    ]

    console.print(f"\n[bold]Spectral Live Test[/bold]: {spec_file.name}")
    console.print(f"  Stubs: {stubs.name} ({len(registered)} actions)")
    console.print(f"  Namespace: {namespace or '(default)'}")
    console.print(f"  Timeout: {timeout}s per action")
    console.print()

    # --- Pre-flight checks ---
    if not dry_run:
        _preflight_checks(registry, namespace)

    # --- Find roundtrips ---
    rts = find_roundtrips(spec, bound=bound, max_roundtrips=max_count, init_only=init_only)

    if not rts:
        console.print("[yellow]No roundtrips found within bound.[/yellow]")
        raise SystemExit(0)

    # Show what we'll run
    stub_actions = {name for name, _ in registered}
    for i, rt in enumerate(rts, 1):
        steps_desc = []
        for name in rt.action_names:
            if name in stub_actions:
                steps_desc.append(f"[cyan]{name}[/cyan]")
            else:
                steps_desc.append(f"[dim]{name}[/dim]")
        console.print(f"  {i}. {' → '.join(steps_desc)}")

    console.print(
        f"\n  [dim]cyan = executed via stub, dim = model-only[/dim]\n"
    )

    if dry_run:
        console.print("[yellow]Dry run — not executing.[/yellow]")
        raise SystemExit(0)

    # --- Execute ---
    console.print("[bold]Running...[/bold]\n")

    report = run_smoke_tests(
        spec, registry,
        bound=bound,
        max_roundtrips=max_count,
        init_only=init_only,
    )

    _print_smoke_report(report)

    if report.all_passed:
        console.print("\n[bold green]All live tests passed.[/bold green]")
    else:
        console.print("\n[bold red]Some live tests failed.[/bold red]")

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


# --- Helpers ---


def _oc_login(server: str, token: str | None) -> None:
    """Log in to an OpenShift cluster via `oc login`."""
    cmd = ["oc", "login", server]
    if token:
        cmd += ["--token", token]
    cmd += ["--insecure-skip-tls-verify=true"]

    console.print(f"Logging in to {server}...")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            console.print(f"[red]oc login failed:[/red] {result.stderr.strip()}")
            raise SystemExit(1)
        console.print("[green]Login successful.[/green]")
    except FileNotFoundError:
        console.print("[red]'oc' command not found. Install the OpenShift CLI or use "
                      "--kubeconfig/--context instead.[/red]")
        raise SystemExit(1)


def _preflight_checks(registry: DriverRegistry, namespace: str | None) -> None:
    """Verify cluster connectivity and GitOps operator presence."""
    driver: KubectlDriver = registry._drivers[Surface.CLI]  # type: ignore[assignment]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        # 1. Can we reach the cluster?
        console.print("Pre-flight: checking cluster connectivity...", end=" ")
        result = loop.run_until_complete(driver.kubectl("cluster-info"))
        if not result.success:
            console.print("[red]FAIL[/red]")
            console.print(f"  Cannot reach cluster: {result.error}")
            console.print("  Make sure you are logged in (oc login) or have a valid kubeconfig.")
            raise SystemExit(1)
        console.print("[green]OK[/green]")

        # 2. Is the GitOps operator CRD present?
        console.print("Pre-flight: checking GitOps operator CRD...", end=" ")
        result = loop.run_until_complete(
            driver.kubectl("get", "crd", "argocds.argoproj.io", "-o", "name")
        )
        if not result.success:
            console.print("[red]FAIL[/red]")
            console.print("  ArgoCD CRD not found. Is the GitOps operator installed?")
            raise SystemExit(1)
        console.print("[green]OK[/green]")

        # 3. Does the target namespace exist?
        ns = namespace or "openshift-gitops"
        console.print(f"Pre-flight: checking namespace '{ns}'...", end=" ")
        result = loop.run_until_complete(
            driver.kubectl("get", "namespace", ns, "-o", "name")
        )
        if not result.success:
            console.print("[red]FAIL[/red]")
            console.print(f"  Namespace '{ns}' not found.")
            raise SystemExit(1)
        console.print("[green]OK[/green]")

        console.print()
    finally:
        loop.close()


def _print_smoke_report(report: "spectral.explorer.smoke.SmokeReport") -> None:  # type: ignore[name-defined]  # noqa: F821
    """Print a formatted smoke test report."""
    for r in report.results:
        if r.steps:
            parts = []
            for s in r.steps:
                if s.model_only:
                    parts.append(f"[dim]{s.action}[/dim]")
                elif s.success:
                    parts.append(f"[cyan]{s.action}[/cyan]")
                else:
                    parts.append(f"[red]{s.action}[/red]")
            seq = " → ".join(parts)
        else:
            seq = " → ".join(r.roundtrip.action_names)

        if r.passed:
            has_real = any(not s.model_only for s in r.steps)
            if has_real:
                console.print(f"  [green]PASS[/green] {seq}")
            else:
                console.print(f"  [yellow]SKIP[/yellow] {seq} [dim](model-only)[/dim]")
        else:
            console.print(f"  [red]FAIL[/red] {seq}")
            if r.error:
                console.print(f"        {r.error}")

    console.print(f"\n{report.passed} passed, {report.failed} failed, {report.skipped} skipped "
                  f"(of {report.total} roundtrips)")
