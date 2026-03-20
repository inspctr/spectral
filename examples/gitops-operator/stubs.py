"""Instrumentation stubs for the OpenShift GitOps Operator.

These stubs implement the actions from gitops_operator.fizz as real
kubectl commands. Each @action_impl maps a model action to a CLI surface
implementation that executes against a live cluster.

Parameters are NOT hardcoded — they come from the .fizz spec's `any` bindings
via Hypothesis strategies (in explore mode) or from roundtrip traces (in smoke
mode).

Usage:
    spectral-explore explore gitops_operator.fizz --stubs stubs.py
    spectral-explore smoke gitops_operator.fizz --stubs stubs.py
    spectral-driver list stubs.py
"""

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver import KubectlDriver, action_impl


# --- ArgoCD Instance Lifecycle ---


@action_impl("CreateArgoCD", Surface.CLI)
async def create_argocd_cli(
    driver: KubectlDriver,
    instance_name: str,
    ns: str,
) -> ActionResult:
    """Create an ArgoCD instance via kubectl apply."""
    manifest = {
        "apiVersion": "argoproj.io/v1beta1",
        "kind": "ArgoCD",
        "metadata": {
            "name": instance_name,
            "namespace": ns,
        },
        "spec": {
            "server": {
                "route": {"enabled": True},
            },
        },
    }
    result = await driver.apply_manifest(manifest)
    if result.success:
        await driver.wait_for(
            f"argocd/{instance_name}",
            condition="jsonpath=.status.phase=Available",
            timeout=120,
        )
    return result


@action_impl("DeleteArgoCD", Surface.CLI)
async def delete_argocd_cli(
    driver: KubectlDriver,
    instance_name: str,
) -> ActionResult:
    """Delete an ArgoCD instance."""
    return await driver.delete("argocd", instance_name)


@action_impl("ScaleArgoCD", Surface.CLI)
async def scale_argocd_cli(
    driver: KubectlDriver,
    instance_name: str,
    component: str,
    replicas: int,
) -> ActionResult:
    """Scale server or repo-server replicas on an ArgoCD instance."""
    path_map = {
        "server_replicas": "server",
        "repo_replicas": "repo",
    }
    component_key = path_map.get(component, component)
    patch_data = {"spec": {component_key: {"replicas": replicas}}}
    return await driver.patch("argocd", instance_name, patch_data)


@action_impl("ConfigureHA", Surface.CLI)
async def configure_ha_cli(
    driver: KubectlDriver,
    instance_name: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable HA on an ArgoCD instance."""
    patch_data = {"spec": {"ha": {"enabled": enabled}}}
    return await driver.patch("argocd", instance_name, patch_data)


@action_impl("ConfigureSSO", Surface.CLI)
async def configure_sso_cli(
    driver: KubectlDriver,
    instance_name: str,
    provider: str | None,
) -> ActionResult:
    """Configure SSO provider."""
    if provider is None:
        patch_data = {"spec": {"sso": None}}
    elif provider == "dex":
        patch_data = {"spec": {"sso": {"dex": {"openShiftOAuth": True}, "provider": "dex"}}}
    elif provider == "keycloak":
        patch_data = {"spec": {"sso": {"provider": "keycloak"}}}
    else:
        return ActionResult(success=False, surface=Surface.CLI, error=f"Unknown provider: {provider}")
    return await driver.patch("argocd", instance_name, patch_data)


# --- Namespace Management ---


@action_impl("LabelNamespaceForManagement", Surface.CLI)
async def label_namespace_cli(
    driver: KubectlDriver,
    ns_name: str,
    argocd_name: str,
) -> ActionResult:
    """Label a namespace with argocd.argoproj.io/managed-by."""
    ns_manifest = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": ns_name},
    }
    await driver.apply_manifest(ns_manifest)
    return await driver.kubectl(
        "label", "namespace", ns_name,
        f"argocd.argoproj.io/managed-by={argocd_name}",
        "--overwrite",
    )


@action_impl("RemoveNamespaceLabel", Surface.CLI)
async def remove_namespace_label_cli(
    driver: KubectlDriver,
    ns_name: str,
) -> ActionResult:
    """Remove the managed-by label from a namespace."""
    return await driver.kubectl(
        "label", "namespace", ns_name,
        "argocd.argoproj.io/managed-by-",
    )


# --- Application Lifecycle ---


@action_impl("CreateApplication", Surface.CLI)
async def create_application_cli(
    driver: KubectlDriver,
    argocd_name: str,
    app_name: str,
    project: str,
    repo: str,
    dest_ns: str,
) -> ActionResult:
    """Create an Argo CD Application."""
    argocd_ns = driver.config.namespace or "openshift-gitops"

    manifest = {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Application",
        "metadata": {
            "name": app_name,
            "namespace": argocd_ns,
        },
        "spec": {
            "project": project,
            "source": {
                "repoURL": repo,
                "targetRevision": "HEAD",
                "path": ".",
            },
            "destination": {
                "server": "https://kubernetes.default.svc",
                "namespace": dest_ns,
            },
        },
    }
    return await driver.apply_manifest(manifest)


@action_impl("SyncApplication", Surface.CLI)
async def sync_application_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Trigger a sync on an application via kubectl annotation patch."""
    import time

    _, app_name = key
    patch_data = {
        "metadata": {
            "annotations": {
                "argocd.argoproj.io/refresh": str(time.time()),
            },
        },
    }
    return await driver.patch("application", app_name, patch_data)


@action_impl("DeleteApplication", Surface.CLI)
async def delete_application_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Delete an Argo CD Application."""
    _, app_name = key
    return await driver.delete("application", app_name)


@action_impl("EnableAutoSync", Surface.CLI)
async def enable_auto_sync_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Enable automated sync policy on an application."""
    _, app_name = key
    patch_data = {
        "spec": {
            "syncPolicy": {
                "automated": {
                    "prune": False,
                    "selfHeal": False,
                },
            },
        },
    }
    return await driver.patch("application", app_name, patch_data)


# --- Observation helpers ---


@action_impl("ObserveArgoCD", Surface.CLI)
async def observe_argocd_cli(
    driver: KubectlDriver,
    instance_name: str,
) -> ActionResult:
    """Observe the current state of an ArgoCD instance."""
    state = await driver.observe(f"argocd/{instance_name}")
    return ActionResult(
        success=bool(state.data),
        surface=Surface.CLI,
        response_data=state.data,
        snapshot=state.data,
    )


@action_impl("ObserveApplication", Surface.CLI)
async def observe_application_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Observe the current state of an Application."""
    _, app_name = key
    state = await driver.observe(f"application/{app_name}")
    return ActionResult(
        success=bool(state.data),
        surface=Surface.CLI,
        response_data=state.data,
        snapshot=state.data,
    )
