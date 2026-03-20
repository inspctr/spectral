"""Instrumentation stubs for the OpenShift GitOps Operator.

These stubs implement the actions from gitops_operator.fizz as real
kubectl commands. Each @action_impl maps a model action to a CLI surface
implementation that executes against a live cluster.

Parameters come from the .fizz spec's `any` bindings via Hypothesis
strategies (in explore mode) or from roundtrip traces (in smoke mode).

Usage:
    spectral-explore smoke examples/gitops-operator/
    spectral-explore explore examples/gitops-operator/
"""

import json

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver import KubectlDriver, action_impl


# =============================================================================
# ArgoCD Instance Lifecycle
# =============================================================================


@action_impl("CreateArgoCD", Surface.CLI)
async def create_argocd_cli(
    driver: KubectlDriver,
    instance_name: str,
    ns: str,
) -> ActionResult:
    """Create an ArgoCD instance via kubectl apply."""
    # Ensure namespace exists
    ns_manifest = {
        "apiVersion": "v1",
        "kind": "Namespace",
        "metadata": {"name": ns},
    }
    await driver.apply_manifest(ns_manifest)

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


@action_impl("ConfigureRBAC", Surface.CLI)
async def configure_rbac_cli(
    driver: KubectlDriver,
    instance_name: str,
    policy: str,
    default_role: str,
) -> ActionResult:
    """Set RBAC policy on an ArgoCD instance."""
    patch_data = {
        "spec": {
            "rbac": {
                "policy": policy,
                "defaultPolicy": default_role,
            },
        },
    }
    return await driver.patch("argocd", instance_name, patch_data)


@action_impl("ToggleNotifications", Surface.CLI)
async def toggle_notifications_cli(
    driver: KubectlDriver,
    instance_name: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable notifications."""
    patch_data = {"spec": {"notifications": {"enabled": enabled}}}
    return await driver.patch("argocd", instance_name, patch_data)


@action_impl("ToggleAdminUser", Surface.CLI)
async def toggle_admin_user_cli(
    driver: KubectlDriver,
    instance_name: str,
    disabled: bool,
) -> ActionResult:
    """Enable or disable the built-in admin user."""
    patch_data = {"spec": {"disableAdmin": disabled}}
    return await driver.patch("argocd", instance_name, patch_data)


# =============================================================================
# Namespace Management
# =============================================================================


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


# =============================================================================
# AppProject Management
# =============================================================================


@action_impl("CreateAppProject", Surface.CLI)
async def create_app_project_cli(
    driver: KubectlDriver,
    argocd_name: str,
    project_name: str,
) -> ActionResult:
    """Create an AppProject in an ArgoCD instance."""
    argocd_ns = driver.config.namespace or "openshift-gitops"

    manifest = {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "AppProject",
        "metadata": {
            "name": project_name,
            "namespace": argocd_ns,
        },
        "spec": {
            "sourceRepos": ["*"],
            "destinations": [{"namespace": "*", "server": "*"}],
            "description": "",
        },
    }
    return await driver.apply_manifest(manifest)


@action_impl("RestrictProjectSources", Surface.CLI)
async def restrict_project_sources_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
    repos: list[str],
) -> ActionResult:
    """Restrict which Git repos an AppProject's applications may use."""
    _, project_name = key
    patch_data = {"spec": {"sourceRepos": repos}}
    return await driver.patch("appproject", project_name, patch_data)


@action_impl("RestrictProjectDestinations", Surface.CLI)
async def restrict_project_destinations_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
    destinations: list[str],
) -> ActionResult:
    """Restrict which namespaces an AppProject's applications may deploy to."""
    _, project_name = key
    dest_objects = [{"namespace": ns, "server": "*"} for ns in destinations]
    patch_data = {"spec": {"destinations": dest_objects}}
    return await driver.patch("appproject", project_name, patch_data)


@action_impl("DeleteAppProject", Surface.CLI)
async def delete_app_project_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Delete an AppProject."""
    _, project_name = key
    return await driver.delete("appproject", project_name)


# =============================================================================
# Application Lifecycle
# =============================================================================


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


@action_impl("EnableAutoSync", Surface.CLI)
async def enable_auto_sync_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
    prune: bool,
    self_heal: bool,
) -> ActionResult:
    """Enable automated sync policy on an application."""
    _, app_name = key
    patch_data = {
        "spec": {
            "syncPolicy": {
                "automated": {
                    "prune": prune,
                    "selfHeal": self_heal,
                },
            },
        },
    }
    return await driver.patch("application", app_name, patch_data)


@action_impl("DisableAutoSync", Surface.CLI)
async def disable_auto_sync_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Disable automated sync, reverting to manual."""
    _, app_name = key
    # Remove the automated sync policy by setting it to null
    patch_data = json.dumps([
        {"op": "remove", "path": "/spec/syncPolicy/automated"},
    ])
    return await driver.patch("application", app_name, patch_data, patch_type="json")


@action_impl("DeleteApplication", Surface.CLI)
async def delete_application_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Delete an Argo CD Application."""
    _, app_name = key
    return await driver.delete("application", app_name)
