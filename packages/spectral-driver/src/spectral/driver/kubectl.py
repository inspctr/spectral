"""Kubernetes CLI driver — thin async wrapper around kubectl.

Provides structured JSON output parsing, wait-for-condition support,
and manifest application. Designed to be the first and most commonly
used driver surface.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from typing import Any

import yaml

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver.base import DriverConfig, KubeConfig, ObservedState


class KubectlDriver:
    """Drives a system via kubectl commands.

    Captures structured state via `kubectl get -o json`.
    All commands run in a thread pool to avoid blocking the event loop.
    """

    def __init__(self, config: KubeConfig | None = None) -> None:
        self.config = config or KubeConfig()

    async def setup(self) -> None:
        """Verify kubectl is available and can reach the cluster."""
        result = await self.kubectl("version", "--client", "--output=json")
        if not result.success:
            raise RuntimeError(
                f"kubectl not available or misconfigured: {result.error}"
            )

    async def teardown(self) -> None:
        """No cleanup needed for kubectl."""

    async def execute(self, action: str, **params: Any) -> ActionResult:
        """Execute a named action. Delegates to registered implementations."""
        raise NotImplementedError(
            "KubectlDriver.execute() should not be called directly. "
            "Use the DriverRegistry to look up action implementations."
        )

    async def observe(self, resource: str) -> ObservedState:
        """Get current state of a Kubernetes resource as structured JSON.

        Args:
            resource: Resource identifier, e.g. "deployment/my-app" or
                      "argocds.argoproj.io/openshift-gitops".
        """
        result = await self.kubectl("get", resource, "-o", "json")
        return ObservedState(
            data=result.response_data or {},
            timestamp=time.time(),
            surface=Surface.CLI,
            raw=result,
        )

    async def observe_list(self, resource_type: str) -> ObservedState:
        """List all resources of a type as structured JSON.

        Args:
            resource_type: Resource type, e.g. "deployments" or "argocds".
        """
        result = await self.kubectl("get", resource_type, "-o", "json")
        return ObservedState(
            data=result.response_data or {},
            timestamp=time.time(),
            surface=Surface.CLI,
            raw=result,
        )

    async def kubectl(self, *args: str, stdin: str | None = None) -> ActionResult:
        """Run a kubectl command and return structured result.

        Args:
            *args: kubectl subcommand and arguments.
            stdin: Optional string to pass as stdin (e.g. for `apply -f -`).
        """
        cmd = self._build_command(*args)
        start = time.monotonic()

        try:
            result = await asyncio.to_thread(
                subprocess.run,
                cmd,
                input=stdin,
                capture_output=True,
                text=True,
                timeout=self.config.timeout,
            )
        except subprocess.TimeoutExpired:
            elapsed = (time.monotonic() - start) * 1000
            return ActionResult(
                success=False,
                surface=Surface.CLI,
                error=f"kubectl command timed out after {self.config.timeout}s",
                duration_ms=elapsed,
            )
        except FileNotFoundError:
            return ActionResult(
                success=False,
                surface=Surface.CLI,
                error="kubectl not found on PATH",
                duration_ms=0.0,
            )

        elapsed = (time.monotonic() - start) * 1000

        return ActionResult(
            success=result.returncode == 0,
            surface=Surface.CLI,
            response_data=self._parse_output(result.stdout),
            error=result.stderr.strip() if result.returncode != 0 else None,
            duration_ms=elapsed,
        )

    async def wait_for(
        self,
        resource: str,
        condition: str,
        timeout: int = 60,
    ) -> bool:
        """Wait for a kubectl condition.

        Args:
            resource: Resource identifier, e.g. "deployment/my-app".
            condition: Wait condition, e.g. "condition=available" or
                       "jsonpath=.status.phase=Ready".
            timeout: Max wait time in seconds.
        """
        result = await self.kubectl(
            "wait", resource,
            f"--for={condition}",
            f"--timeout={timeout}s",
        )
        return result.success

    async def apply_manifest(self, manifest: str | dict[str, Any]) -> ActionResult:
        """Apply a YAML manifest from string or dict.

        Args:
            manifest: YAML string or dict to apply.
        """
        if isinstance(manifest, dict):
            manifest = yaml.dump(manifest, default_flow_style=False)
        return await self.kubectl("apply", "-f", "-", stdin=manifest)

    async def delete(
        self,
        resource: str,
        name: str | None = None,
        wait: bool = False,
    ) -> ActionResult:
        """Delete a Kubernetes resource.

        Args:
            resource: Resource type or type/name, e.g. "deployment" or "deployment/my-app".
            name: Optional resource name (if not included in resource arg).
            wait: Whether to wait for deletion to complete.
        """
        args = ["delete", resource]
        if name:
            args.append(name)
        if not wait:
            args.append("--wait=false")
        return await self.kubectl(*args)

    async def patch(
        self,
        resource: str,
        name: str,
        patch_data: str | dict[str, Any],
        patch_type: str = "merge",
    ) -> ActionResult:
        """Patch a Kubernetes resource.

        Args:
            resource: Resource type, e.g. "deployment" or "argocd".
            name: Resource name.
            patch_data: JSON patch string or dict.
            patch_type: Patch type: "merge", "strategic", or "json".
        """
        if isinstance(patch_data, dict):
            patch_str = json.dumps(patch_data)
        else:
            patch_str = patch_data
        return await self.kubectl(
            "patch", resource, name,
            f"--type={patch_type}",
            f"-p={patch_str}",
        )

    def _build_command(self, *args: str) -> list[str]:
        """Build the full kubectl command with config flags."""
        cmd = ["kubectl"]
        if self.config.kubeconfig:
            cmd += ["--kubeconfig", self.config.kubeconfig]
        if self.config.context:
            cmd += ["--context", self.config.context]
        if self.config.namespace:
            cmd += ["-n", self.config.namespace]
        cmd += list(args)
        return cmd

    @staticmethod
    def _parse_output(stdout: str) -> dict[str, Any] | None:
        """Try to parse stdout as JSON. Returns None if not JSON."""
        if not stdout.strip():
            return None
        try:
            return json.loads(stdout)
        except json.JSONDecodeError:
            # Not JSON — return as a text wrapper
            return {"text": stdout.strip()}
