"""Instrumentation stubs for the OpenShift GitOps Operator.

These stubs implement the actions from gitops_operator.fizz as real
kubectl commands. Each @action_impl maps a model action to a CLI surface
implementation that executes against a live cluster.

Usage:
    spectral-driver list examples/gitops-operator/stubs.py
    spectral-driver run examples/gitops-operator/stubs.py -n openshift-gitops --dry-run
"""

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver import KubectlDriver, action_impl


# --- ArgoCD Instance Lifecycle ---


@action_impl("CreateArgoCD", Surface.CLI)
async def create_argocd_cli(
    driver: KubectlDriver,
    instance_name: str = "team-a-argocd",
    namespace: str = "team-a-ns",
) -> ActionResult:
    """Create an ArgoCD instance via kubectl apply."""
    manifest = {
        "apiVersion": "argoproj.io/v1beta1",
        "kind": "ArgoCD",
        "metadata": {
            "name": instance_name,
            "namespace": namespace,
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
    instance_name: str = "team-a-argocd",
) -> ActionResult:
    """Delete an ArgoCD instance."""
    return await driver.delete("argocd", instance_name)


@action_impl("ScaleArgoCD", Surface.CLI)
async def scale_argocd_cli(
    driver: KubectlDriver,
    instance_name: str = "team-a-argocd",
    component: str = "server_replicas",
    replicas: int = 2,
) -> ActionResult:
    """Scale server or repo-server replicas on an ArgoCD instance."""
    # Map model field names to CRD spec paths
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
    instance_name: str = "team-a-argocd",
    enabled: bool = True,
) -> ActionResult:
    """Enable or disable HA on an ArgoCD instance."""
    patch_data = {"spec": {"ha": {"enabled": enabled}}}
    return await driver.patch("argocd", instance_name, patch_data)


@action_impl("ConfigureSSO", Surface.CLI)
async def configure_sso_cli(
    driver: KubectlDriver,
    instance_name: str = "team-a-argocd",
    provider: str | None = "dex",
) -> ActionResult:
    """Configure SSO provider."""
    if provider is None:
        # Remove SSO config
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
    ns_name: str = "app-ns-1",
    argocd_name: str = "team-a-argocd",
) -> ActionResult:
    """Label a namespace with argocd.argoproj.io/managed-by."""
    # First ensure namespace exists
    ns_manifest = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": ns_name},
    }
    await driver.apply_manifest(ns_manifest)
    # Then label it
    return await driver.kubectl(
        "label", "namespace", ns_name,
        f"argocd.argoproj.io/managed-by={argocd_name}",
        "--overwrite",
    )


@action_impl("RemoveNamespaceLabel", Surface.CLI)
async def remove_namespace_label_cli(
    driver: KubectlDriver,
    ns_name: str = "app-ns-1",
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
    argocd_name: str = "team-a-argocd",
    app_name: str = "frontend",
    project: str = "default",
    repo: str = "https://github.com/example/app.git",
    dest_ns: str = "app-ns-1",
) -> ActionResult:
    """Create an Argo CD Application."""
    # Determine the ArgoCD instance's namespace from the driver config
    # (in practice, you'd look this up or pass it explicitly)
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
    app_name: str = "frontend",
) -> ActionResult:
    """Trigger a sync on an application via kubectl patch.

    Note: In practice you'd use `argocd app sync` or the Argo CD API.
    This stub uses a kubectl annotation patch to trigger sync, which is
    a common pattern when argocd CLI isn't available.
    """
    import time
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
    app_name: str = "frontend",
) -> ActionResult:
    """Delete an Argo CD Application."""
    return await driver.delete("application", app_name)


@action_impl("EnableAutoSync", Surface.CLI)
async def enable_auto_sync_cli(
    driver: KubectlDriver,
    app_name: str = "frontend",
) -> ActionResult:
    """Enable automated sync policy on an application."""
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
    instance_name: str = "team-a-argocd",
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
    app_name: str = "frontend",
) -> ActionResult:
    """Observe the current state of an Application."""
    state = await driver.observe(f"application/{app_name}")
    return ActionResult(
        success=bool(state.data),
        surface=Surface.CLI,
        response_data=state.data,
        snapshot=state.data,
    )
