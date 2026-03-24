"""Project configuration — loads a spectral.toml that ties spec, stubs, and config together.

A project directory contains:
  - spectral.toml: project config
  - A .fizz spec file
  - One or more stubs files (one per surface)
  - Optionally, sub-model specs with their own stubs

Example spectral.toml:

    [project]
    spec = "operator.fizz"

    [params]
    instance_name = "openshift-gitops"

    [surfaces.cli]
    stubs = "operator_stubs.py"
    namespace = "openshift-gitops"

    [sub_models.argocd]
    spec = "argocd_instance.fizz"
    created_by = "CreateArgoCD"
    destroyed_by = "DeleteArgoCD"
    instance_var = "instance_name"
    ready_when = "argocd_instances[instance_name]['phase'] == 'Available'"
    params = {namespace = "ns"}

    [sub_models.argocd.surfaces.cli]
    stubs = "argocd_stubs.py"
    binary = "argocd"
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spectral.core.config import FaultConfig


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
class SubModelConfig:
    """Configuration for a parameterized sub-model.

    Sub-models are instantiated by a parent action and destroyed by another.
    Each instance gets its own state, scoped by instance_var.

    Sub-models can be nested to arbitrary depth — a sub-model can declare
    its own sub_models, which are instantiated per-instance.
    """

    name: str
    spec: str
    created_by: str
    destroyed_by: str | list[str]
    instance_var: str
    ready_when: str | None = None
    params: dict[str, str] = field(default_factory=dict)
    surfaces: dict[str, SurfaceConfig] = field(default_factory=dict)
    sub_models: dict[str, SubModelConfig] = field(default_factory=dict)

    @property
    def param_mapping(self) -> dict[str, str]:
        """Map from sub-model param name → parent nondet variable name.

        E.g. {"namespace": "ns"} means the sub-model's 'namespace' param
        comes from the parent action's 'ns' nondet variable.
        The instance_var is always mapped implicitly.
        """
        return dict(self.params)


@dataclass
class ProcessConfig:
    """Configuration for a distributed process in spectral.toml.

    Maps a process name to its cluster/surface configuration, enabling
    multi-cluster testing where each process runs on a different cluster.
    """

    name: str
    surfaces: dict[str, SurfaceConfig] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProjectConfig:
    """Parsed spectral.toml project configuration."""

    spec: str
    surfaces: dict[str, SurfaceConfig]
    project_dir: Path
    description: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    sub_models: dict[str, SubModelConfig] = field(default_factory=dict)
    faults: FaultConfig = field(default_factory=lambda: FaultConfig(enabled=[]))
    processes: dict[str, ProcessConfig] = field(default_factory=dict)

    @property
    def spec_path(self) -> Path:
        return self.project_dir / self.spec

    def surface_stubs_path(self, surface_name: str) -> Path:
        return self.project_dir / self.surfaces[surface_name].stubs

    def surface_names(self) -> list[str]:
        return list(self.surfaces.keys())

    def sub_model_spec_path(self, sub_model_name: str) -> Path:
        return self.project_dir / self.sub_models[sub_model_name].spec

    def sub_model_stubs_path(self, sub_model_name: str, surface_name: str) -> Path:
        return self.project_dir / self.sub_models[sub_model_name].surfaces[surface_name].stubs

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
        params = dict(data.get("params", {}))

        # Parse top-level surfaces
        surfaces = _parse_surfaces(data.get("surfaces", {}))

        # Parse sub-models (recursive)
        sub_models = _parse_sub_models(data.get("sub_models", {}))
        _check_unique_sub_model_names(sub_models)

        # Parse fault configuration
        faults_data = data.get("faults", {})
        faults = _parse_faults(faults_data)

        # Parse process configurations
        processes = _parse_processes(data.get("processes", {}))

        return cls(
            spec=spec,
            surfaces=surfaces,
            project_dir=project_dir.resolve(),
            description=description,
            params=params,
            sub_models=sub_models,
            faults=faults,
            processes=processes,
        )


def _parse_sub_models(
    data: dict[str, Any],
    path: str = "",
) -> dict[str, SubModelConfig]:
    """Recursively parse sub-model configs from TOML data."""
    sub_models: dict[str, SubModelConfig] = {}
    for sm_name, sm_data in data.items():
        if not isinstance(sm_data, dict):
            continue
        full_path = f"{path}.{sm_name}" if path else sm_name
        sm_spec = sm_data.get("spec")
        if not sm_spec:
            raise ValueError(
                f"Sub-model '{full_path}' must have spec = '...'"
            )
        children = _parse_sub_models(sm_data.get("sub_models", {}), full_path)
        sub_models[sm_name] = SubModelConfig(
            name=sm_name,
            spec=sm_spec,
            created_by=sm_data.get("created_by", ""),
            destroyed_by=sm_data.get("destroyed_by", ""),  # str or list[str]
            instance_var=sm_data.get("instance_var", ""),
            ready_when=sm_data.get("ready_when"),
            params=dict(sm_data.get("params", {})),
            surfaces=_parse_surfaces(sm_data.get("surfaces", {})),
            sub_models=children,
        )
    return sub_models


def _check_unique_sub_model_names(
    sub_models: dict[str, SubModelConfig],
    seen: set[str] | None = None,
) -> None:
    """Ensure no duplicate sub-model names across the hierarchy."""
    if seen is None:
        seen = set()
    for name, sm in sub_models.items():
        if name in seen:
            raise ValueError(
                f"Duplicate sub-model name '{name}' in model hierarchy"
            )
        seen.add(name)
        _check_unique_sub_model_names(sm.sub_models, seen)


def _parse_surfaces(surfaces_data: dict[str, Any]) -> dict[str, SurfaceConfig]:
    """Parse a surfaces dict from TOML data."""
    surfaces: dict[str, SurfaceConfig] = {}
    for name, surface_data in surfaces_data.items():
        if not isinstance(surface_data, dict):
            continue
        surface_data = dict(surface_data)  # Don't mutate original
        stubs = surface_data.pop("stubs", None)
        if not stubs:
            raise ValueError(
                f"Surface '{name}' must have stubs = '...'"
            )
        surfaces[name] = SurfaceConfig(
            name=name,
            stubs=stubs,
            params=surface_data,
        )
    return surfaces


def _parse_faults(data: dict[str, Any]) -> FaultConfig:
    """Parse [faults] section from TOML data."""
    if not data:
        return FaultConfig(enabled=[])
    return FaultConfig(
        enabled=list(data.get("enabled", [])),
        max_drops=data.get("max_drops", 3),
        max_partitions=data.get("max_partitions", 2),
        max_crashes=data.get("max_crashes", 2),
    )


def _parse_processes(data: dict[str, Any]) -> dict[str, ProcessConfig]:
    """Parse [processes] section from TOML data."""
    processes: dict[str, ProcessConfig] = {}
    for name, proc_data in data.items():
        if not isinstance(proc_data, dict):
            continue
        proc_data = dict(proc_data)
        surfaces = _parse_surfaces(proc_data.pop("surfaces", {}))
        processes[name] = ProcessConfig(
            name=name,
            surfaces=surfaces,
            params=proc_data,
        )
    return processes
