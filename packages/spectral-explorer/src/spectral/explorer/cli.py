"""CLI entry point for spectral-explorer."""

from __future__ import annotations

import click


@click.group()
def main() -> None:
    """Spectral explorer — property-based exploratory testing."""


@main.command()
@click.argument("spec_file", type=click.Path(exists=True))
@click.option("--stubs", type=click.Path(exists=True), help="Instrumentation stubs file.")
def explore(spec_file: str, stubs: str | None) -> None:
    """Run exploratory testing against a .fizz spec."""
    click.echo("spectral-explorer: not yet implemented (Phase 3)")
    raise SystemExit(1)
