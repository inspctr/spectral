"""CLI entry point for spectral-modeler."""

from __future__ import annotations

import click


@click.group()
def main() -> None:
    """Spectral modeler — generate .fizz specs from project documentation."""


@main.command()
@click.argument("doc_dirs", nargs=-1, type=click.Path(exists=True))
@click.option("--output", "-o", type=click.Path(), help="Output .fizz file path.")
def generate(doc_dirs: tuple[str, ...], output: str | None) -> None:
    """Generate a .fizz spec from documentation sources."""
    click.echo("spectral-modeler: not yet implemented (Phase 4)")
    raise SystemExit(1)
