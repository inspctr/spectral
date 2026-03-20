"""Tests for the KubectlDriver.

These tests mock subprocess.run to avoid needing a live cluster.
"""

import asyncio
import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from spectral.core.types import Surface
from spectral.driver.kubectl import KubectlDriver
from spectral.driver.base import KubeConfig


class TestKubectlDriverCommand:
    """Test command building."""

    def test_default_command(self) -> None:
        driver = KubectlDriver()
        cmd = driver._build_command("get", "pods")
        assert cmd == ["oc", "get", "pods"]

    def test_command_with_custom_binary(self) -> None:
        driver = KubectlDriver(KubeConfig(binary="kubectl"))
        cmd = driver._build_command("get", "pods")
        assert cmd == ["kubectl", "get", "pods"]

    def test_command_with_namespace(self) -> None:
        driver = KubectlDriver(KubeConfig(namespace="test-ns"))
        cmd = driver._build_command("get", "pods")
        assert cmd == ["oc", "-n", "test-ns", "get", "pods"]

    def test_command_with_context(self) -> None:
        driver = KubectlDriver(KubeConfig(context="kind-test"))
        cmd = driver._build_command("get", "pods")
        assert cmd == ["oc", "--context", "kind-test", "get", "pods"]

    def test_command_with_kubeconfig(self) -> None:
        driver = KubectlDriver(KubeConfig(kubeconfig="/tmp/kc"))
        cmd = driver._build_command("get", "pods")
        assert cmd == ["oc", "--kubeconfig", "/tmp/kc", "get", "pods"]

    def test_command_all_options(self) -> None:
        driver = KubectlDriver(KubeConfig(
            namespace="ns",
            context="ctx",
            kubeconfig="/kc",
        ))
        cmd = driver._build_command("get", "pods")
        assert cmd == [
            "oc", "--kubeconfig", "/kc", "--context", "ctx", "-n", "ns",
            "get", "pods",
        ]

    def test_login_skips_namespace(self) -> None:
        driver = KubectlDriver(KubeConfig(namespace="ns"))
        cmd = driver._build_command("login", "https://api.example.com:6443")
        assert cmd == ["oc", "login", "https://api.example.com:6443"]
        assert "-n" not in cmd


class TestKubectlDriverKubectl:
    """Test the kubectl() method with mocked subprocess."""

    def _mock_run(self, stdout: str = "", stderr: str = "", returncode: int = 0):
        mock_result = MagicMock()
        mock_result.stdout = stdout
        mock_result.stderr = stderr
        mock_result.returncode = returncode
        return mock_result

    def test_successful_json_output(self) -> None:
        driver = KubectlDriver()
        json_output = json.dumps({"kind": "Pod", "metadata": {"name": "test"}})

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run(stdout=json_output)
            result = asyncio.run(driver.kubectl("get", "pod/test", "-o", "json"))

        assert result.success
        assert result.surface == Surface.CLI
        assert result.response_data == {"kind": "Pod", "metadata": {"name": "test"}}
        assert result.error is None
        assert result.duration_ms > 0

    def test_failed_command(self) -> None:
        driver = KubectlDriver()

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run(
                stderr="Error: pods \"missing\" not found",
                returncode=1,
            )
            result = asyncio.run(driver.kubectl("get", "pod/missing"))

        assert not result.success
        assert "not found" in result.error

    def test_non_json_output(self) -> None:
        driver = KubectlDriver()

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run(stdout="pod/test deleted\n")
            result = asyncio.run(driver.kubectl("delete", "pod/test"))

        assert result.success
        assert result.response_data == {"text": "pod/test deleted"}

    def test_empty_output(self) -> None:
        driver = KubectlDriver()

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run(stdout="")
            result = asyncio.run(driver.kubectl("apply", "-f", "-"))

        assert result.success
        assert result.response_data is None

    def test_timeout(self) -> None:
        driver = KubectlDriver(KubeConfig(timeout=5))

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.side_effect = subprocess.TimeoutExpired(cmd="kubectl", timeout=5)
            result = asyncio.run(driver.kubectl("get", "pods"))

        assert not result.success
        assert "timed out" in result.error

    def test_binary_not_found(self) -> None:
        driver = KubectlDriver()

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.side_effect = FileNotFoundError()
            result = asyncio.run(driver.kubectl("version"))

        assert not result.success
        assert "not found" in result.error

    def test_stdin_passed(self) -> None:
        driver = KubectlDriver()
        manifest = "apiVersion: v1\nkind: ConfigMap\n"

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run(stdout="configmap/test created\n")
            asyncio.run(driver.kubectl("apply", "-f", "-", stdin=manifest))

        mock_run.assert_called_once()
        call_kwargs = mock_run.call_args
        assert call_kwargs.kwargs.get("input") == manifest or call_kwargs[1].get("input") == manifest


class TestKubectlDriverObserve:
    """Test observe() and observe_list()."""

    def test_observe_resource(self) -> None:
        driver = KubectlDriver(KubeConfig(namespace="test-ns"))
        pod_json = json.dumps({
            "kind": "Pod",
            "metadata": {"name": "my-pod", "namespace": "test-ns"},
            "status": {"phase": "Running"},
        })

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.stdout = pod_json
            mock_result.stderr = ""
            mock_result.returncode = 0
            mock_run.return_value = mock_result

            state = asyncio.run(driver.observe("pod/my-pod"))

        assert state.data["kind"] == "Pod"
        assert state.data["status"]["phase"] == "Running"
        assert state.surface == Surface.CLI
        assert state.timestamp > 0


class TestKubectlDriverHelpers:
    """Test helper methods: apply_manifest, delete, patch, wait_for."""

    def _mock_run_ok(self, stdout: str = ""):
        mock_result = MagicMock()
        mock_result.stdout = stdout
        mock_result.stderr = ""
        mock_result.returncode = 0
        return mock_result

    def test_apply_manifest_dict(self) -> None:
        driver = KubectlDriver()
        manifest = {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "test"},
        }

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run_ok()
            result = asyncio.run(driver.apply_manifest(manifest))

        assert result.success
        call_kwargs = mock_run.call_args
        stdin = call_kwargs.kwargs.get("input") or call_kwargs[1].get("input")
        assert "apiVersion" in stdin
        assert "ConfigMap" in stdin

    def test_apply_manifest_string(self) -> None:
        driver = KubectlDriver()
        manifest = "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: test\n"

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run_ok()
            result = asyncio.run(driver.apply_manifest(manifest))

        assert result.success

    def test_delete(self) -> None:
        driver = KubectlDriver()

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run_ok()
            result = asyncio.run(driver.delete("deployment", "my-app"))

        assert result.success
        cmd = mock_run.call_args[0][0]
        assert "delete" in cmd
        assert "deployment" in cmd
        assert "my-app" in cmd
        assert "--wait=false" in cmd

    def test_delete_with_wait(self) -> None:
        driver = KubectlDriver()

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run_ok()
            asyncio.run(driver.delete("pod", "test", wait=True))

        cmd = mock_run.call_args[0][0]
        assert "--wait=false" not in cmd

    def test_patch(self) -> None:
        driver = KubectlDriver()
        patch_data = {"spec": {"replicas": 3}}

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run_ok()
            result = asyncio.run(driver.patch("deployment", "my-app", patch_data))

        assert result.success
        cmd = mock_run.call_args[0][0]
        assert "patch" in cmd
        assert "deployment" in cmd
        assert "my-app" in cmd
        assert "--type=merge" in cmd

    def test_wait_for_success(self) -> None:
        driver = KubectlDriver()

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_run.return_value = self._mock_run_ok()
            ok = asyncio.run(driver.wait_for("pod/test", "condition=ready"))

        assert ok is True

    def test_wait_for_failure(self) -> None:
        driver = KubectlDriver()

        with patch("spectral.driver.kubectl.subprocess.run") as mock_run:
            mock_result = MagicMock()
            mock_result.stdout = ""
            mock_result.stderr = "timed out"
            mock_result.returncode = 1
            mock_run.return_value = mock_result
            ok = asyncio.run(driver.wait_for("pod/test", "condition=ready", timeout=5))

        assert ok is False
