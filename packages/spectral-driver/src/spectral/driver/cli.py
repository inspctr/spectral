"""CLI entry point for spectral-driver."""

from __future__ import annotations

import click


@click.group()
def main() -> None:
    """Spectral driver — execute action stubs against live systems."""


@main.command()
@click.argument("stubs_file", type=click.Path(exists=True))
def run(stubs_file: str) -> None:
    """Run action stubs against the target system."""
    click.echo("spectral-driver: not yet implemented (Phase 2)")
    raise SystemExit(1)
