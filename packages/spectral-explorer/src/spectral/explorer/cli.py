"""CLI entry point for spectral-explorer.

Usage with project config (spectral.toml):
    spectral-explore smoke tests/gitops-operator/
    spectral-explore smoke tests/gitops-operator/ --surface cli
    spectral-explore explore tests/gitops-operator/
    spectral-explore roundtrips tests/gitops-operator/

Usage with explicit spec + stubs (no project config):
    spectral-explore smoke --spec spec.fizz --stubs stubs.py
    spectral-explore explore --spec spec.fizz
    spectral-explore roundtrips --spec spec.fizz
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.table import Table

import asyncio

from spectral.checker.parser import FizzParser
from spectral.checker.roundtrips import find_roundtrips
from spectral.core.project import ProjectConfig
from spectral.core.types import FizzSpec, Surface
from spectral.driver.base import DriverRegistry, KubeConfig
from spectral.driver.kubectl import KubectlDriver
from spectral.driver.playwright import PlaywrightConfig, PlaywrightDriver
from spectral.driver.loader import load_stubs_module, register_stubs
from spectral.explorer.builder import SubModelSpec

console = Console()

# Map surface names from TOML to Surface enum values
_SURFACE_MAP: dict[str, Surface] = {
    "cli": Surface.CLI,
    "api": Surface.API,
    "ui": Surface.WEB_UI,
    "web_ui": Surface.WEB_UI,
}

# Map surface enum to driver factory
_DRIVER_FACTORIES: dict[Surface, Any] = {
    Surface.CLI: lambda params: KubectlDriver(KubeConfig.from_surface_params(params)),
    Surface.WEB_UI: lambda params: PlaywrightDriver(PlaywrightConfig.from_surface_params(params)),
}


def _load_from_project(
    project_path: str | Path,
    surface_filter: str | None = None,
) -> tuple[FizzSpec, DriverRegistry, ProjectConfig, list[SubModelSpec]]:
    """Load spec, stubs, and drivers from a spectral.toml project."""
    config = ProjectConfig.load(project_path)
    parser = FizzParser()
    spec = parser.parse_file(str(config.spec_path))

    registry = DriverRegistry()

    for surface_name, surface_config in config.surfaces.items():
        surface_enum = _SURFACE_MAP.get(surface_name)
        if surface_enum is None:
            console.print(f"[yellow]Unknown surface '{surface_name}', skipping.[/yellow]")
            continue

        if surface_filter and surface_name != surface_filter:
            continue

        # Load stubs
        stubs_path = config.surface_stubs_path(surface_name)
        if not stubs_path.exists():
            console.print(f"[yellow]Stubs file not found: {stubs_path}, skipping.[/yellow]")
            continue

        module = load_stubs_module(stubs_path)
        register_stubs(module, registry)

        # Create driver from surface params (resolve relative paths)
        factory = _DRIVER_FACTORIES.get(surface_enum)
        if factory:
            params = _resolve_kube_paths(surface_config.params, config.project_dir)
            driver = factory(params)
            registry.register_driver(surface_enum, driver)

    # Load sub-models (recursively)
    sub_model_specs = _load_sub_models(
        config.sub_models, config.project_dir, parser, registry, surface_filter,
    )

    return spec, registry, config, sub_model_specs


def _load_sub_models(
    sub_models: dict[str, Any],
    project_dir: Path,
    parser: Any,
    registry: DriverRegistry,
    surface_filter: str | None,
) -> list[SubModelSpec]:
    """Recursively load sub-model specs, stubs, and drivers."""
    from spectral.core.project import SubModelConfig

    result: list[SubModelSpec] = []
    for sm_name, sm_config in sub_models.items():
        if not isinstance(sm_config, SubModelConfig):
            continue

        sm_spec_path = project_dir / sm_config.spec
        if not sm_spec_path.exists():
            console.print(f"[yellow]Sub-model spec not found: {sm_spec_path}, skipping.[/yellow]")
            continue

        sm_spec = parser.parse_file(str(sm_spec_path))

        # Load sub-model stubs
        for surface_name, surface_config in sm_config.surfaces.items():
            surface_enum = _SURFACE_MAP.get(surface_name)
            if surface_enum is None:
                continue
            if surface_filter and surface_name != surface_filter:
                continue

            sm_stubs_path = project_dir / surface_config.stubs
            if not sm_stubs_path.exists():
                console.print(f"[yellow]Sub-model stubs not found: {sm_stubs_path}, skipping.[/yellow]")
                continue

            module = load_stubs_module(sm_stubs_path)
            register_stubs(module, registry)

            factory = _DRIVER_FACTORIES.get(surface_enum)
            if factory and surface_enum not in registry._drivers:
                params = _resolve_kube_paths(surface_config.params, project_dir)
                driver = factory(params)
                registry.register_driver(surface_enum, driver)

        # Recursively load children
        children = _load_sub_models(
            sm_config.sub_models, project_dir, parser, registry, surface_filter,
        )

        result.append(SubModelSpec(
            name=sm_name,
            spec=sm_spec,
            created_by=sm_config.created_by,
            destroyed_by=sm_config.destroyed_by,
            instance_var=sm_config.instance_var,
            ready_when=sm_config.ready_when,
            param_mapping=sm_config.param_mapping,
            children=children or None,
        ))

    return result


def _load_from_args(
    spec_file: Path,
    stubs: Path | None,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
) -> tuple[FizzSpec, DriverRegistry]:
    """Load spec and stubs from explicit CLI arguments (no project config)."""
    parser = FizzParser()
    spec = parser.parse_file(str(spec_file))

    registry = DriverRegistry()
    if stubs:
        module = load_stubs_module(stubs)
        register_stubs(module, registry)

        kube_config = KubeConfig(namespace=namespace, context=context, kubeconfig=kubeconfig)
        kubectl_driver = KubectlDriver(kube_config)
        registry.register_driver(Surface.CLI, kubectl_driver)

    return spec, registry


@click.group()
def main() -> None:
    """Spectral explorer — property-based exploratory testing."""


@main.command()
@click.argument("project", type=click.Path(exists=True, path_type=Path), required=False)
@click.option("--spec", "spec_file", type=click.Path(exists=True, path_type=Path), default=None,
              help="Path to .fizz spec (alternative to project dir).")
@click.option("--bound", "-k", default=6, help="Maximum roundtrip length.")
@click.option("--max", "max_count", default=20, help="Maximum roundtrips to show.")
@click.option("--init-only", is_flag=True, help="Only show roundtrips returning to init.")
def roundtrips(
    project: Path | None,
    spec_file: Path | None,
    bound: int,
    max_count: int,
    init_only: bool,
) -> None:
    """List roundtrip action sequences found in the spec (no execution)."""
    spec = _resolve_spec(project, spec_file)

    rts = find_roundtrips(spec, bound=bound, max_roundtrips=max_count, init_only=init_only)

    if not rts:
        console.print("[yellow]No roundtrips found within bound.[/yellow]")
        raise SystemExit(0)

    table = Table(title=f"Roundtrips (bound={bound})")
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
@click.argument("project", type=click.Path(exists=True, path_type=Path), required=False)
@click.option("--spec", "spec_file", type=click.Path(exists=True, path_type=Path), default=None,
              help="Path to .fizz spec (alternative to project dir).")
@click.option("--stubs", type=click.Path(exists=True, path_type=Path), default=None,
              help="Stubs file (alternative to project dir).")
@click.option("--surface", "surface_filter", default=None,
              help="Run only this surface (e.g. cli, ui, api).")
@click.option("--namespace", "-n", default=None, help="Kubernetes namespace (with --spec).")
@click.option("--context", default=None, help="Kubernetes context (with --spec).")
@click.option("--kubeconfig", default=None, help="Path to kubeconfig file (with --spec).")
@click.option("--bound", "-k", default=6, help="Maximum roundtrip length.")
@click.option("--max", "max_count", default=20, help="Maximum roundtrips to test.")
@click.option("--init-only", is_flag=True, help="Only test roundtrips returning to init.")
@click.option("--filter", "rt_filter", default="all",
              type=click.Choice(["all", "executable", "full"]),
              help="Filter roundtrips: all, executable (has stubs), full (all steps have stubs).")
@click.option("--dry-run", is_flag=True, help="Show plan without executing.")
@click.option("--no-validate", is_flag=True, help="Skip stub parameter validation.")
@click.option("--show-commands", is_flag=True, help="Print all CLI commands after the run.")
def smoke(
    project: Path | None,
    spec_file: Path | None,
    stubs: Path | None,
    surface_filter: str | None,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
    bound: int,
    max_count: int,
    init_only: bool,
    rt_filter: str,
    dry_run: bool,
    no_validate: bool,
    show_commands: bool,
) -> None:
    """Run roundtrip smoke tests against stubs.

    \b
    From a project directory (reads spectral.toml):
        spectral-explore smoke tests/gitops-operator/
        spectral-explore smoke tests/gitops-operator/ --surface cli

    \b
    With explicit spec + stubs:
        spectral-explore smoke --spec spec.fizz --stubs stubs.py

    \b
    Filter roundtrips by executability:
        spectral-explore smoke project/ --filter full        # all steps have stubs
        spectral-explore smoke project/ --filter executable  # at least one stub
    """
    from spectral.explorer.smoke import run_smoke_tests
    from spectral.explorer.validation import (
        filter_roundtrips,
        validate_stubs_against_spec,
    )

    spec, registry, project_config, sub_models = _resolve_project_or_args(
        project, spec_file, stubs, namespace, context, kubeconfig, surface_filter,
    )

    # Show config summary
    registered = registry.all_bindings()
    if project_config:
        console.print(f"\n[bold]Smoke Test[/bold]: {project_config.spec}")
        for sname in project_config.surface_names():
            if surface_filter and sname != surface_filter:
                continue
            sc = project_config.surfaces[sname]
            console.print(f"  [{sname}] {sc.stubs} ({sc.params})")
    else:
        console.print(f"\n[bold]Smoke Test[/bold]")

    console.print(f"  {len(registered)} action binding(s) registered")

    # Pre-flight: verify cluster connectivity
    if registered and not dry_run:
        _preflight_check(registry)

    # Validate stubs against spec (include sub-model specs and injected params)
    if not no_validate and registered:
        extra_specs = [sm.spec for sm in sub_models]
        injected_params: set[str] = set()
        for sm in sub_models:
            injected_params.add(sm.instance_var)
            if sm.param_mapping:
                injected_params.update(sm.param_mapping.keys())
        report = validate_stubs_against_spec(
            spec, registry, extra_specs=extra_specs, injected_params=injected_params,
        )
        for w in report.warnings:
            console.print(f"  [yellow]warning:[/yellow] {w}")
        if not report.ok:
            for m in report.mismatches:
                console.print(f"  [red]error:[/red] {m.error}")
            console.print("\n[red]Stub validation failed. Use --no-validate to skip.[/red]")
            raise SystemExit(1)

    # Find roundtrips
    rts = find_roundtrips(spec, bound=bound, max_roundtrips=max_count, init_only=init_only)

    if not rts:
        console.print("[yellow]No roundtrips found within bound.[/yellow]")
        raise SystemExit(0)

    # Filter roundtrips
    rts = filter_roundtrips(rts, registry, mode=rt_filter)
    if not rts:
        console.print(f"[yellow]No roundtrips match filter '{rt_filter}'.[/yellow]")
        raise SystemExit(0)

    # Show plan
    stub_actions = {name for name, _ in registered}
    _print_roundtrip_plan(rts, stub_actions)

    if dry_run:
        console.print("[yellow]Dry run — not executing.[/yellow]")
        raise SystemExit(0)

    # Execute
    console.print("[bold]Running...[/bold]\n")

    smoke_report = run_smoke_tests(
        spec, registry,
        bound=bound,
        max_roundtrips=max_count,
        init_only=init_only,
        rt_filter=rt_filter,
    )

    _print_smoke_report(smoke_report)

    if show_commands:
        _print_command_log(registry)

    raise SystemExit(0 if smoke_report.all_passed else 1)


@main.command()
@click.argument("project", type=click.Path(exists=True, path_type=Path), required=False)
@click.option("--spec", "spec_file", type=click.Path(exists=True, path_type=Path), default=None,
              help="Path to .fizz spec (alternative to project dir).")
@click.option("--stubs", type=click.Path(exists=True, path_type=Path), default=None,
              help="Stubs file (alternative to project dir).")
@click.option("--surface", "surface_filter", default=None,
              help="Run only this surface.")
@click.option("--namespace", "-n", default=None, help="Kubernetes namespace (with --spec).")
@click.option("--context", default=None, help="Kubernetes context (with --spec).")
@click.option("--kubeconfig", default=None, help="Path to kubeconfig file (with --spec).")
@click.option("--max-examples", default=50, help="Hypothesis max examples.")
@click.option("--stateful-step-count", default=10, help="Max steps per test case.")
@click.option("--model-only", is_flag=True, help="Skip stubs — explore model state only.")
@click.option("--coverage", "coverage_guided", is_flag=True,
              help="Enable coverage-guided exploration (bias toward unexplored state transitions).")
@click.option("--progress-interval", default=10, help="Seconds between progress reports (0 to disable).")
@click.option("--state-dir", type=click.Path(path_type=Path), default=None,
              help="Directory for saving/resuming exploration state.")
@click.option("--resume", is_flag=True, help="Resume a previously interrupted exploration.")
@click.option("--cleanup/--no-cleanup", default=True,
              help="Clean up created resources after exploration (default: cleanup).")
def explore(
    project: Path | None,
    spec_file: Path | None,
    stubs: Path | None,
    surface_filter: str | None,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
    max_examples: int,
    stateful_step_count: int,
    model_only: bool,
    coverage_guided: bool,
    progress_interval: int,
    state_dir: Path | None,
    resume: bool,
    cleanup: bool,
) -> None:
    """Run full Hypothesis exploratory testing against a .fizz spec.

    \b
    From a project directory:
        spectral-explore explore examples/gitops-operator/
        spectral-explore explore examples/gitops-operator/ --surface cli

    \b
    Model-only (no stubs, no cluster):
        spectral-explore explore examples/gitops-operator/ --model-only
        spectral-explore explore --spec spec.fizz

    \b
    With progress reporting and resume:
        spectral-explore explore project/ --coverage --progress-interval 10
        spectral-explore explore project/ --coverage --state-dir .spectral-state
        # Ctrl+C to interrupt, then:
        spectral-explore explore project/ --coverage --state-dir .spectral-state --resume
    """
    import signal

    from hypothesis import HealthCheck, settings as h_settings

    from spectral.explorer.builder import build_state_machine
    from spectral.explorer.coverage import ExplorationProgress

    if model_only:
        spec, registry, project_config, sub_models = _resolve_model_only(
            project, spec_file,
        )
    else:
        spec, registry, project_config, sub_models = _resolve_project_or_args(
            project, spec_file, stubs, namespace, context, kubeconfig, surface_filter,
        )

    registered = registry.all_bindings()
    if not registered:
        console.print("[yellow]No stubs loaded — running model-only exploration.[/yellow]")

    if registered:
        _preflight_check(registry)
        _ensure_test_namespace(registry)

    if sub_models:
        console.print(f"  Sub-models: {', '.join(sm.name for sm in sub_models)}")

    if coverage_guided:
        console.print(f"Exploring with coverage guidance (max_examples={max_examples}, steps={stateful_step_count})")
    else:
        console.print(f"Exploring (max_examples={max_examples}, steps={stateful_step_count})")

    # Set up state directory for persistence
    state_file = None
    if state_dir is not None:
        state_dir.mkdir(parents=True, exist_ok=True)
        state_file = state_dir / "progress.json"

    # Build state machine with progress reporting
    progress_reporter = ExplorationProgress(
        report_interval=progress_interval if progress_interval > 0 else 999999,
        state_file=state_file,
    )

    # Get fault config from project if available
    fault_config = None
    if project_config and project_config.faults and project_config.faults.enabled:
        fault_config = project_config.faults

    machine_cls = build_state_machine(
        spec, registry,
        sub_models=sub_models or None,
        coverage_guided=coverage_guided,
        progress=progress_reporter,
        faults=fault_config,
    )

    # Link tracker to progress reporter
    tracker = getattr(machine_cls, "_spectral_coverage", None)
    progress_reporter.tracker = tracker

    # Resume from previous state if requested
    if resume and state_file is not None:
        progress_reporter.load_state()
        prev_examples = progress_reporter.examples_run
        prev_coverage = tracker.total_coverage() if tracker else 0
        console.print(f"  Resuming from {prev_examples} examples, {prev_coverage} coverage transitions")

    # Set up Ctrl+C handler for graceful interruption
    interrupted = False

    def signal_handler(sig: int, frame: Any) -> None:
        nonlocal interrupted
        if interrupted:
            # Second Ctrl+C — force exit
            raise SystemExit(130)
        interrupted = True
        progress_reporter.interrupt()
        console.print("\n[yellow]Interrupted — saving state...[/yellow]")
        progress_reporter.save_state()
        _save_resource_manifest(registry, state_dir or project or Path("."))
        progress_reporter.print_summary()
        if cleanup and registered:
            _cleanup_tracked_resources(registry)
        raise SystemExit(130)

    original_handler = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, signal_handler)

    test_settings = h_settings(
        max_examples=max_examples,
        stateful_step_count=stateful_step_count,
        deadline=None,
        suppress_health_check=[HealthCheck.filter_too_much],
    )

    try:
        machine_cls.TestCase.settings = test_settings
        import unittest

        suite = unittest.TestLoader().loadTestsFromTestCase(machine_cls.TestCase)
        runner = unittest.TextTestRunner(verbosity=2)
        result = runner.run(suite)

        # Save final state
        progress_reporter.save_state()
        _save_resource_manifest(registry, state_dir or project or Path("."))
        progress_reporter.print_summary()

        if cleanup and registered:
            _cleanup_tracked_resources(registry)

        if result.wasSuccessful():
            console.print("[bold green]Exploration passed.[/bold green]")
            raise SystemExit(0)
        else:
            console.print("[bold red]Exploration found failures.[/bold red]")
            raise SystemExit(1)

    except SystemExit:
        raise
    except Exception as e:
        progress_reporter.save_state()
        _save_resource_manifest(registry, state_dir or project or Path("."))
        if cleanup and registered:
            _cleanup_tracked_resources(registry)
        console.print(f"\n[bold red]Exploration error: {e}[/bold red]")
        raise SystemExit(1)
    finally:
        signal.signal(signal.SIGINT, original_handler)


@main.command()
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.option("--binary", default="kubectl", help="CLI binary to use (kubectl or oc).")
@click.option("--namespace", "-n", default=None, help="Override namespace for cleanup.")
@click.option("--context", default=None, help="Kubernetes context.")
@click.option("--kubeconfig", default=None, help="Path to kubeconfig file.")
@click.option("--dry-run", is_flag=True, help="Show what would be deleted without deleting.")
def cleanup(
    path: Path,
    binary: str,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
    dry_run: bool,
) -> None:
    """Clean up resources from a previous exploration run.

    \b
    Reads a resource manifest (.spectral-resources.json) and deletes
    all tracked resources in reverse creation order.

    \b
    Usage:
        spectral-explore cleanup examples/argo-rollouts/
        spectral-explore cleanup /tmp/spectral-state/
        spectral-explore cleanup .spectral-resources.json
        spectral-explore cleanup examples/argo-rollouts/ --dry-run
    """
    from spectral.driver.base import ResourceTracker

    # Resolve manifest path and try to infer settings from spectral.toml
    if path.is_file() and path.suffix == ".json":
        manifest_path = path
    elif path.is_dir():
        manifest_path = path / ".spectral-resources.json"
        # Try to infer binary/namespace from spectral.toml if present
        toml_path = path / "spectral.toml"
        if toml_path.exists() and namespace is None:
            try:
                config = ProjectConfig.load(path)
                for sname, sconfig in config.surfaces.items():
                    if namespace is None and sconfig.params.get("namespace"):
                        namespace = sconfig.params["namespace"]
                    if binary == "kubectl" and sconfig.params.get("binary"):
                        binary = sconfig.params["binary"]
                    break
            except Exception:
                pass
    else:
        console.print(f"[red]Cannot find resource manifest at {path}[/red]")
        raise SystemExit(1)

    if not manifest_path.exists():
        console.print(f"[yellow]No resource manifest found at {manifest_path}[/yellow]")
        console.print("[dim]Run an exploration first, or check the path.[/dim]")
        raise SystemExit(0)

    tracker = ResourceTracker.load(manifest_path)
    if len(tracker) == 0:
        console.print("[yellow]No resources to clean up.[/yellow]")
        raise SystemExit(0)

    console.print(f"[bold]Resource manifest:[/bold] {manifest_path}")
    console.print(f"  Run ID: {tracker.run_id}")
    console.print(f"  Resources: {len(tracker)}")
    if namespace:
        console.print(f"  Namespace: {namespace}")

    # Show what will be deleted
    ns_resources = []
    other_resources = []
    for res in tracker.resources_reversed:
        if res.kind == "namespace":
            ns_resources.append(res)
        else:
            other_resources.append(res)

    for res in other_resources + ns_resources:
        ns_info = f" (ns: {res.namespace})" if res.namespace else ""
        console.print(f"    {res.ref}{ns_info}")

    if dry_run:
        console.print("\n[yellow]Dry run — nothing deleted.[/yellow]")
        raise SystemExit(0)

    # Build a driver for cleanup
    kube_config = KubeConfig(
        binary=binary,
        namespace=namespace,
        context=context,
        kubeconfig=kubeconfig,
    )
    from spectral.driver.kubectl import KubectlDriver as _KubectlDriver
    driver = _KubectlDriver(kube_config)

    loop = _get_or_create_event_loop()
    total_cleaned = 0

    console.print(f"\n[bold]Deleting {len(tracker)} resource(s)...[/bold]")

    for res in other_resources:
        ns_args = ["-n", res.namespace] if res.namespace else []
        result = loop.run_until_complete(
            driver.run(*ns_args, "delete", res.kind, res.name, "--wait=false")
        )
        if result.success:
            console.print(f"  [dim]deleted {res.ref}[/dim]")
            total_cleaned += 1
        else:
            console.print(f"  [yellow]failed to delete {res.ref}: {result.error}[/yellow]")

    for res in ns_resources:
        result = loop.run_until_complete(
            driver.run("delete", "namespace", res.name, "--wait=false")
        )
        if result.success:
            console.print(f"  [dim]deleted namespace/{res.name}[/dim]")
            total_cleaned += 1
        else:
            console.print(f"  [yellow]failed to delete namespace/{res.name}: {result.error}[/yellow]")

    console.print(f"\n  Cleaned up {total_cleaned}/{len(tracker)} resource(s).")

    # Remove the manifest file after successful cleanup
    if total_cleaned == len(tracker):
        manifest_path.unlink()
        console.print(f"  [dim]Removed {manifest_path}[/dim]")

    raise SystemExit(0)


# --- Helpers ---


def _resolve_kube_paths(params: dict[str, Any], project_dir: Path) -> dict[str, Any]:
    """Resolve kubeconfig path relative to project_dir if it's relative."""
    if "kubeconfig" in params and params["kubeconfig"]:
        kc = Path(params["kubeconfig"])
        if not kc.is_absolute():
            params = dict(params)
            params["kubeconfig"] = str(project_dir / kc)
    return params


def _resolve_spec(project: Path | None, spec_file: Path | None) -> FizzSpec:
    """Resolve a FizzSpec from either a project dir or explicit --spec."""
    parser = FizzParser()
    if project:
        config = ProjectConfig.load(project)
        return parser.parse_file(str(config.spec_path))
    elif spec_file:
        return parser.parse_file(str(spec_file))
    else:
        raise click.UsageError("Provide a project directory or --spec path.")


def _resolve_model_only(
    project: Path | None,
    spec_file: Path | None,
) -> tuple[FizzSpec, DriverRegistry, ProjectConfig | None, list[SubModelSpec]]:
    """Load spec and sub-models for model-only exploration (no stubs/drivers)."""
    parser = FizzParser()
    registry = DriverRegistry()

    if project:
        config = ProjectConfig.load(project)
        spec = parser.parse_file(str(config.spec_path))

        sub_model_specs = _load_sub_models_model_only(
            config.sub_models, config.project_dir, parser,
        )
        return spec, registry, config, sub_model_specs
    elif spec_file:
        spec = parser.parse_file(str(spec_file))
        return spec, registry, None, []
    else:
        raise click.UsageError("Provide a project directory or --spec path.")


def _load_sub_models_model_only(
    sub_models: dict[str, Any],
    project_dir: Path,
    parser: Any,
) -> list[SubModelSpec]:
    """Recursively load sub-model specs for model-only exploration (no stubs)."""
    from spectral.core.project import SubModelConfig

    result: list[SubModelSpec] = []
    for sm_name, sm_config in sub_models.items():
        if not isinstance(sm_config, SubModelConfig):
            continue

        sm_spec_path = project_dir / sm_config.spec
        if not sm_spec_path.exists():
            console.print(f"[yellow]Sub-model spec not found: {sm_spec_path}, skipping.[/yellow]")
            continue

        sm_spec = parser.parse_file(str(sm_spec_path))
        children = _load_sub_models_model_only(
            sm_config.sub_models, project_dir, parser,
        )

        result.append(SubModelSpec(
            name=sm_name,
            spec=sm_spec,
            created_by=sm_config.created_by,
            destroyed_by=sm_config.destroyed_by,
            instance_var=sm_config.instance_var,
            ready_when=sm_config.ready_when,
            param_mapping=sm_config.param_mapping,
            children=children or None,
        ))

    return result


def _resolve_project_or_args(
    project: Path | None,
    spec_file: Path | None,
    stubs: Path | None,
    namespace: str | None,
    context: str | None,
    kubeconfig: str | None,
    surface_filter: str | None,
) -> tuple[FizzSpec, DriverRegistry, ProjectConfig | None, list[SubModelSpec]]:
    """Resolve spec + registry from either project config or explicit args."""
    if project:
        spec, registry, config, sub_models = _load_from_project(project, surface_filter)
        return spec, registry, config, sub_models
    elif spec_file:
        spec, registry = _load_from_args(spec_file, stubs, namespace, context, kubeconfig)
        return spec, registry, None, []
    else:
        raise click.UsageError("Provide a project directory or --spec path.")


def _save_resource_manifest(registry: DriverRegistry, output_dir: Path) -> None:
    """Save tracked resources to a manifest file for later cleanup.

    Writes to `output_dir/.spectral-resources.json`. This file persists
    across runs so `spectral-explore cleanup` can delete resources even
    if the exploration was run with `--no-cleanup`.
    """
    from spectral.driver.base import ResourceTracker

    for surface, driver in registry._drivers.items():
        tracker = getattr(driver, "tracker", None)
        if not tracker or len(tracker) == 0:
            continue

        manifest_path = output_dir / ".spectral-resources.json"
        tracker.save(manifest_path)
        console.print(f"  Resource manifest saved to {manifest_path}")
        break


def _ensure_test_namespace(registry: DriverRegistry) -> None:
    """Create the test namespace if it doesn't exist.

    Uses the namespace from the first registered driver's config.
    Labels the namespace with the run ID for cleanup.
    """
    loop = _get_or_create_event_loop()
    for surface, driver in registry._drivers.items():
        if not hasattr(driver, "config") or not hasattr(driver.config, "namespace"):
            continue
        ns = driver.config.namespace
        if not ns:
            continue

        tracker = getattr(driver, "tracker", None)
        label_args = []
        if tracker:
            label_args = [
                "--labels", tracker.label,
            ]

        # Create namespace if it doesn't exist (ignore AlreadyExists)
        result = loop.run_until_complete(driver.run(
            "create", "namespace", ns,
            "--dry-run=client", "-o", "yaml",
        ))
        if result.success:
            stdin = result.response_data.get("text", "") if result.response_data else ""
            if not stdin:
                stdin = (
                    f"apiVersion: v1\n"
                    f"kind: Namespace\n"
                    f"metadata:\n"
                    f"  name: {ns}\n"
                )
            loop.run_until_complete(driver.run("apply", "-f", "-", stdin=stdin))
            console.print(f"  [green]namespace/{ns} ready[/green]")

            # Label it for cleanup tracking
            if tracker:
                loop.run_until_complete(driver.run(
                    "label", "namespace", ns, tracker.label, "--overwrite",
                ))
                tracker.track("namespace", ns)
        break  # Only need one namespace


def _cleanup_tracked_resources(registry: DriverRegistry) -> None:
    """Delete all resources tracked during the test run, in reverse order.

    Falls back to label-based cleanup if individual deletes fail.
    """
    loop = _get_or_create_event_loop()
    total_cleaned = 0

    for surface, driver in registry._drivers.items():
        tracker = getattr(driver, "tracker", None)
        if not tracker or len(tracker) == 0:
            continue

        console.print(f"\n[bold]Cleaning up {len(tracker)} tracked resource(s)...[/bold]")

        # Delete in reverse creation order, namespace last
        ns_resources = []
        other_resources = []
        for res in tracker.resources_reversed:
            if res.kind == "namespace":
                ns_resources.append(res)
            else:
                other_resources.append(res)

        for res in other_resources:
            ns_args = ["-n", res.namespace] if res.namespace else []
            result = loop.run_until_complete(
                driver.run(*ns_args, "delete", res.kind, res.name, "--wait=false")
            )
            if result.success:
                console.print(f"  [dim]deleted {res.ref}[/dim]")
                total_cleaned += 1
            else:
                console.print(f"  [yellow]failed to delete {res.ref}: {result.error}[/yellow]")

        for res in ns_resources:
            result = loop.run_until_complete(
                driver.run("delete", "namespace", res.name, "--wait=false")
            )
            if result.success:
                console.print(f"  [dim]deleted namespace/{res.name}[/dim]")
                total_cleaned += 1
            else:
                console.print(f"  [yellow]failed to delete namespace/{res.name}: {result.error}[/yellow]")

        tracker.clear()

    if total_cleaned > 0:
        console.print(f"  Cleaned up {total_cleaned} resource(s).")


def _get_or_create_event_loop() -> asyncio.AbstractEventLoop:
    """Get or create an event loop."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        return loop
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop


def _preflight_check(registry: DriverRegistry) -> None:
    """Run setup() on all registered drivers to verify connectivity.

    Logs in if credentials are configured, then verifies the CLI binary
    can reach the cluster. Exits with an error if any driver fails.
    """
    loop = asyncio.get_event_loop()
    for surface, driver in registry._drivers.items():
        if hasattr(driver, "setup"):
            try:
                loop.run_until_complete(driver.setup())
                console.print(f"  [green]connected[/green] ({surface.value})")
            except Exception as e:
                console.print(f"  [red]connection failed ({surface.value}): {e}[/red]")
                raise SystemExit(1)


def _print_roundtrip_plan(
    rts: list[Any],
    stub_actions: set[str],
) -> None:
    """Show roundtrips with stub/model-only distinction."""
    console.print()
    for i, rt in enumerate(rts, 1):
        steps_desc = []
        for name in rt.action_names:
            if name in stub_actions:
                steps_desc.append(f"[cyan]{name}[/cyan]")
            else:
                steps_desc.append(f"[dim]{name}[/dim]")
        console.print(f"  {i}. {' → '.join(steps_desc)}")

    console.print(f"\n  [dim]cyan = executed via stub, dim = model-only[/dim]\n")


def _print_smoke_report(report: Any) -> None:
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


def _print_command_log(registry: DriverRegistry) -> None:
    """Print all CLI commands executed by drivers in the registry."""
    console.print("\n[bold]Commands executed:[/bold]\n")

    for surface, driver in registry._drivers.items():
        if not hasattr(driver, "command_log"):
            continue

        log = driver.command_log
        if not log:
            console.print(f"  [{surface.value}] No commands executed.")
            continue

        for i, record in enumerate(log, 1):
            status = "[green]OK[/green]" if record.success else f"[red]EXIT {record.returncode}[/red]"
            duration = f"{record.duration_ms:.0f}ms"
            console.print(f"  {i}. {status} [{duration}]")
            console.print(f"     $ {record.command_str}")
            if not record.success and record.stderr:
                stderr_preview = record.stderr.strip()[:200]
                console.print(f"     [red]{stderr_preview}[/red]")

    console.print()
