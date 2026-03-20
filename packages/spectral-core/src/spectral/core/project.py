"""Project configuration — loads a spectral.toml that ties spec, stubs, and config together.

A project directory contains:
  - spectral.toml: project config
  - A .fizz spec file
  - One or more stubs files (one per surface)

Example spectral.toml:

    [project]
    spec = "gitops_operator.fizz"

    [surfaces.cli]
    stubs = "cli_stubs.py"
    namespace = "openshift-gitops"
    timeout = 120

    [surfaces.ui]
    stubs = "ui_stubs.py"
    url = "https://console.cluster.example.com"
    browser = "chromium"
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class SurfaceConfig:
    """Configuration for one testing surface (cli, api, ui, etc.)."""

    name: str
    stubs: str
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def stubs_path(self) -> str:
        """Just the stubs filename — resolve against project_dir externally."""
        return self.stubs


@dataclass
class ProjectConfig:
    """Parsed spectral.toml project configuration."""

    spec: str
    surfaces: dict[str, SurfaceConfig]
    project_dir: Path
    description: str = ""

    @property
    def spec_path(self) -> Path:
        return self.project_dir / self.spec

    def surface_stubs_path(self, surface_name: str) -> Path:
        return self.project_dir / self.surfaces[surface_name].stubs

    def surface_names(self) -> list[str]:
        return list(self.surfaces.keys())

    @classmethod
    def load(cls, path: str | Path) -> ProjectConfig:
        """Load a project config from a file or directory.

        Args:
            path: Path to a spectral.toml file, or a directory containing one.

        Returns:
            Parsed ProjectConfig.
        """
        path = Path(path)

        if path.is_dir():
            toml_path = path / "spectral.toml"
            project_dir = path
        else:
            toml_path = path
            project_dir = path.parent

        if not toml_path.exists():
            raise FileNotFoundError(f"No spectral.toml found at {toml_path}")

        with open(toml_path, "rb") as f:
            data = tomllib.load(f)

        project = data.get("project", {})
        spec = project.get("spec")
        if not spec:
            raise ValueError("spectral.toml must have [project] spec = '...'")

        description = project.get("description", "")

        surfaces: dict[str, SurfaceConfig] = {}
        for name, surface_data in data.get("surfaces", {}).items():
            if not isinstance(surface_data, dict):
                continue
            stubs = surface_data.pop("stubs", None)
            if not stubs:
                raise ValueError(
                    f"Surface '{name}' in spectral.toml must have stubs = '...'"
                )
            surfaces[name] = SurfaceConfig(
                name=name,
                stubs=stubs,
                params=surface_data,
            )

        return cls(
            spec=spec,
            surfaces=surfaces,
            project_dir=project_dir.resolve(),
            description=description,
        )
