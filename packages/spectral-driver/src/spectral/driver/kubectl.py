"""Kubernetes CLI driver — thin async wrapper around oc/kubectl.

Provides structured JSON output parsing, wait-for-condition support,
and manifest application. Supports both `oc` and `kubectl` binaries,
with command logging for post-run inspection.
"""

from __future__ import annotations

import asyncio
import json
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any

import yaml

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver.base import DriverConfig, KubeConfig, ObservedState


@dataclass
class CommandRecord:
    """Record of a CLI command that was executed."""

    command: list[str]
    stdin: str | None
    returncode: int
    stdout: str
    stderr: str
    duration_ms: float
    success: bool

    @property
    def command_str(self) -> str:
        """Shell-safe string representation of the command."""
        parts = [shlex.quote(p) for p in self.command]
        cmd = " ".join(parts)
        if self.stdin:
            # Show a truncated version of stdin
            preview = self.stdin[:200]
            if len(self.stdin) > 200:
                preview += "..."
            cmd += f" <<EOF\n{preview}\nEOF"
        return cmd


class KubectlDriver:
    """Drives a system via oc/kubectl commands.

    Captures structured state via `oc get -o json`.
    All commands run in a thread pool to avoid blocking the event loop.
    Records all commands for post-run inspection.
    """

    def __init__(self, config: KubeConfig | None = None) -> None:
        from spectral.driver.base import ResourceTracker

        self.config = config or KubeConfig()
        self._command_log: list[CommandRecord] = []
        self.tracker: ResourceTracker = ResourceTracker()

    @property
    def command_log(self) -> list[CommandRecord]:
        """All commands executed by this driver, in order."""
        return list(self._command_log)

    def clear_command_log(self) -> None:
        """Clear the command log."""
        self._command_log.clear()

    async def login(self) -> ActionResult:
        """Log in to a cluster via `oc login`.

        Uses login_server, login_user/login_password or login_token
        from config. Skips if no login_server is configured.
        """
        if not self.config.login_server:
            return ActionResult(success=True, surface=Surface.CLI)

        args = ["login", self.config.login_server, "--insecure-skip-tls-verify=true"]

        if self.config.login_token:
            args += ["--token", self.config.login_token]
        elif self.config.login_user:
            args += ["-u", self.config.login_user]
            if self.config.login_password:
                args += ["-p", self.config.login_password]

        return await self.run(*args)

    async def setup(self) -> None:
        """Log in if configured, then verify the CLI can reach the cluster."""
        # Login if credentials are configured
        if self.config.login_server:
            login_result = await self.login()
            if not login_result.success:
                raise RuntimeError(
                    f"Login to {self.config.login_server} failed: {login_result.error}"
                )

        # Verify connectivity
        result = await self.run("version", "--client", "--output=json")
        if not result.success:
            raise RuntimeError(
                f"{self.config.binary} not available or misconfigured: {result.error}"
            )

    async def teardown(self) -> None:
        """No cleanup needed."""

    async def execute(self, action: str, **params: Any) -> ActionResult:
        """Execute a named action. Delegates to registered implementations."""
        raise NotImplementedError(
            "KubectlDriver.execute() should not be called directly. "
            "Use the DriverRegistry to look up action implementations."
        )

    async def observe(self, resource: str) -> ObservedState:
        """Get current state of a Kubernetes resource as structured JSON."""
        result = await self.run("get", resource, "-o", "json")
        return ObservedState(
            data=result.response_data or {},
            timestamp=time.time(),
            surface=Surface.CLI,
            raw=result,
        )

    async def observe_list(self, resource_type: str) -> ObservedState:
        """List all resources of a type as structured JSON."""
        result = await self.run("get", resource_type, "-o", "json")
        return ObservedState(
            data=result.response_data or {},
            timestamp=time.time(),
            surface=Surface.CLI,
            raw=result,
        )

    async def run(self, *args: str, stdin: str | None = None) -> ActionResult:
        """Run a CLI command and return structured result.

        This is the core method — all other methods delegate here.
        Automatically retries once on Unauthorized errors if login
        credentials are configured.

        Args:
            *args: Subcommand and arguments (e.g. "get", "pods", "-o", "json").
            stdin: Optional string to pass as stdin (e.g. for `apply -f -`).
        """
        result = await self._run_once(*args, stdin=stdin)

        # Auto-retry on Unauthorized if login credentials are available
        if (
            not result.success
            and result.error
            and "Unauthorized" in result.error
            and self.config.login_server
            and args[:1] != ("login",)  # Don't retry login itself
        ):
            login_result = await self.login()
            if login_result.success:
                result = await self._run_once(*args, stdin=stdin)

        return result

    async def _run_once(self, *args: str, stdin: str | None = None) -> ActionResult:
        """Execute a single CLI command without retry logic."""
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
            self._command_log.append(CommandRecord(
                command=cmd, stdin=stdin, returncode=-1,
                stdout="", stderr=f"timed out after {self.config.timeout}s",
                duration_ms=elapsed, success=False,
            ))
            return ActionResult(
                success=False,
                surface=Surface.CLI,
                error=f"Command timed out after {self.config.timeout}s",
                duration_ms=elapsed,
            )
        except FileNotFoundError:
            self._command_log.append(CommandRecord(
                command=cmd, stdin=stdin, returncode=-1,
                stdout="", stderr=f"{self.config.binary} not found on PATH",
                duration_ms=0.0, success=False,
            ))
            return ActionResult(
                success=False,
                surface=Surface.CLI,
                error=f"{self.config.binary} not found on PATH",
                duration_ms=0.0,
            )

        elapsed = (time.monotonic() - start) * 1000

        self._command_log.append(CommandRecord(
            command=cmd,
            stdin=stdin,
            returncode=result.returncode,
            stdout=result.stdout,
            stderr=result.stderr,
            duration_ms=elapsed,
            success=result.returncode == 0,
        ))

        return ActionResult(
            success=result.returncode == 0,
            surface=Surface.CLI,
            response_data=self._parse_output(result.stdout),
            error=result.stderr.strip() if result.returncode != 0 else None,
            duration_ms=elapsed,
        )

    # Keep kubectl() as an alias for backwards compatibility
    async def kubectl(self, *args: str, stdin: str | None = None) -> ActionResult:
        """Alias for run(). Kept for backwards compatibility."""
        return await self.run(*args, stdin=stdin)

    async def wait_for(
        self,
        resource: str,
        condition: str,
        timeout: int = 60,
    ) -> bool:
        """Wait for a condition on a resource."""
        result = await self.run(
            "wait", resource,
            f"--for={condition}",
            f"--timeout={timeout}s",
        )
        return result.success

    async def apply_manifest(self, manifest: str | dict[str, Any]) -> ActionResult:
        """Apply a YAML manifest from string or dict."""
        if isinstance(manifest, dict):
            manifest = yaml.dump(manifest, default_flow_style=False)
        return await self.run("apply", "-f", "-", stdin=manifest)

    async def delete(
        self,
        resource: str,
        name: str | None = None,
        wait: bool = False,
    ) -> ActionResult:
        """Delete a Kubernetes resource."""
        args = ["delete", resource]
        if name:
            args.append(name)
        if not wait:
            args.append("--wait=false")
        return await self.run(*args)

    async def patch(
        self,
        resource: str,
        name: str,
        patch_data: str | dict[str, Any],
        patch_type: str = "merge",
    ) -> ActionResult:
        """Patch a Kubernetes resource."""
        if isinstance(patch_data, dict):
            patch_str = json.dumps(patch_data)
        else:
            patch_str = patch_data
        return await self.run(
            "patch", resource, name,
            f"--type={patch_type}",
            f"-p={patch_str}",
        )

    async def label(
        self,
        resource: str,
        name: str,
        *labels: str,
    ) -> ActionResult:
        """Add or remove labels on a resource.

        Args:
            resource: Resource type (e.g. "namespace").
            name: Resource name.
            *labels: Labels to set (e.g. "key=value") or remove (e.g. "key-").
        """
        return await self.run("label", resource, name, *labels, "--overwrite")

    async def create(
        self,
        resource: str,
        name: str,
        **flags: str,
    ) -> ActionResult:
        """Create a resource via `oc create`."""
        args = ["create", resource, name]
        for k, v in flags.items():
            args.append(f"--{k.replace('_', '-')}={v}")
        return await self.run(*args)

    async def new_project(self, name: str) -> ActionResult:
        """Create a new OpenShift project (namespace with extras)."""
        return await self.run("new-project", name)

    async def project(self, name: str) -> ActionResult:
        """Switch to a project/namespace."""
        return await self.run("project", name)

    def _build_command(self, *args: str) -> list[str]:
        """Build the full command with config flags."""
        cmd = [self.config.binary]
        if self.config.kubeconfig:
            cmd += ["--kubeconfig", self.config.kubeconfig]
        if self.config.context:
            cmd += ["--context", self.config.context]
        # Don't add namespace for login/project-level commands or if already specified
        ns_exempt = {"login", "new-project", "project", "version", "cluster-info"}
        has_explicit_ns = "-n" in args or "--namespace" in args or any(
            a.startswith("--namespace=") for a in args
        )
        if self.config.namespace and args and args[0] not in ns_exempt and not has_explicit_ns:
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
            return {"text": stdout.strip()}
