"""Tests for the findings reproducer output."""

import os
import tempfile
from pathlib import Path

from spectral.explorer.findings import (
    ActionStep,
    CommandStep,
    write_finding,
)


class TestWriteFinding:
    def test_creates_finding_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log = [
                ActionStep(
                    action="CreateArgoCD",
                    kwargs={"instance_name": "test", "ns": "test-ns"},
                    commands=[
                        CommandStep(
                            command=["oc", "-n", "test-ns", "apply", "-f", "-"],
                            stdin="apiVersion: argoproj.io/v1beta1\nkind: ArgoCD\n",
                            returncode=0,
                            stdout="argocd.argoproj.io/test created",
                            stderr="",
                        ),
                    ],
                ),
                ActionStep(
                    action="argocd__SyncApplication",
                    kwargs={"app_name": "web", "namespace": "test-ns"},
                    commands=[
                        CommandStep(
                            command=["oc", "-n", "test-ns", "patch", "application", "web"],
                            stdin=None,
                            returncode=1,
                            stdout="",
                            stderr='Error from server (NotFound): applications.argoproj.io "web" not found',
                        ),
                    ],
                ),
            ]

            finding_dir = write_finding(
                output_dir=Path(tmpdir),
                action_log=log,
                error_message='Action SyncApplication failed on cli: "web" not found',
                failing_action="argocd__SyncApplication",
            )

            assert finding_dir.exists()
            assert (finding_dir / "reproduce.sh").exists()
            assert (finding_dir / "finding.md").exists()
            assert "findings" in str(finding_dir)

    def test_shell_script_is_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log = [
                ActionStep(action="CreateApp", kwargs={"name": "test"}),
            ]
            finding_dir = write_finding(
                Path(tmpdir), log, "test error", "CreateApp",
            )
            script = finding_dir / "reproduce.sh"
            assert os.access(script, os.X_OK)

    def test_shell_script_contains_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log = [
                ActionStep(
                    action="CreateArgoCD",
                    kwargs={"instance_name": "test"},
                    commands=[
                        CommandStep(
                            command=["oc", "apply", "-f", "-"],
                            stdin="kind: ArgoCD\nmetadata:\n  name: test\n",
                            returncode=0, stdout="", stderr="",
                        ),
                    ],
                ),
            ]
            finding_dir = write_finding(
                Path(tmpdir), log, "error", "CreateArgoCD",
            )
            script_text = (finding_dir / "reproduce.sh").read_text()
            assert "#!/usr/bin/env bash" in script_text
            assert "oc" in script_text
            assert "SPECTRAL_EOF" in script_text
            assert "kind: ArgoCD" in script_text

    def test_shell_script_model_only_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log = [
                ActionStep(action="ReconcileLoop", kwargs={}),
            ]
            finding_dir = write_finding(
                Path(tmpdir), log, "error", "ReconcileLoop",
            )
            script_text = (finding_dir / "reproduce.sh").read_text()
            assert "model-only" in script_text

    def test_markdown_contains_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log = [
                ActionStep(
                    action="CreateArgoCD",
                    kwargs={"instance_name": "test", "ns": "ns1"},
                ),
                ActionStep(
                    action="SyncApplication",
                    kwargs={"app_name": "web"},
                ),
            ]
            finding_dir = write_finding(
                Path(tmpdir), log, "web not found", "SyncApplication",
            )
            md_text = (finding_dir / "finding.md").read_text()
            assert "# Exploration Finding" in md_text
            assert "CreateArgoCD" in md_text
            assert "SyncApplication" in md_text
            assert "web not found" in md_text
            assert "FAILED" in md_text

    def test_markdown_contains_error_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log = [
                ActionStep(
                    action="SyncApp",
                    kwargs={"app": "web"},
                    commands=[
                        CommandStep(
                            command=["oc", "patch", "app", "web"],
                            stdin=None,
                            returncode=1,
                            stdout="",
                            stderr="not found",
                        ),
                    ],
                ),
            ]
            finding_dir = write_finding(
                Path(tmpdir), log, "failed", "SyncApp",
            )
            md_text = (finding_dir / "finding.md").read_text()
            assert "Exit code 1" in md_text
            assert "not found" in md_text

    def test_finding_dir_naming(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log = [ActionStep(action="argocd__SyncApp", kwargs={})]
            finding_dir = write_finding(
                Path(tmpdir), log, "err", "argocd__SyncApp",
            )
            # Double underscores replaced with dashes in dir name
            assert "argocd-SyncApp" in finding_dir.name
