"""Instrumentation stubs for the OpenShift GitOps Operator.

These stubs implement the actions from gitops_operator.fizz as real
`oc` CLI commands. Each @action_impl maps a model action to a CLI
surface implementation that executes against a live OpenShift cluster.

Parameters come from the .fizz spec's `any` bindings via Hypothesis
strategies (in explore mode) or from roundtrip traces (in smoke mode).

Usage:
    spectral-explore smoke examples/gitops-operator/
    spectral-explore smoke examples/gitops-operator/ --show-commands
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
    """Create an ArgoCD instance via oc apply."""
    # Ensure namespace exists
    await driver.run(
        "create", "namespace", ns,
        "--dry-run=client", "-o", "yaml",
    )
    await driver.run("apply", "-f", "-", stdin=(
        f"apiVersion: v1\n"
        f"kind: Namespace\n"
        f"metadata:\n"
        f"  name: {ns}\n"
    ))

    # Apply ArgoCD CR — override namespace since it may differ from driver default
    result = await driver.run("-n", ns, "apply", "-f", "-", stdin=(
        f"apiVersion: argoproj.io/v1beta1\n"
        f"kind: ArgoCD\n"
        f"metadata:\n"
        f"  name: {instance_name}\n"
        f"  namespace: {ns}\n"
        f"spec:\n"
        f"  server:\n"
        f"    route:\n"
        f"      enabled: true\n"
    ))

    if result.success:
        await driver.run(
            "-n", ns, "wait",
            f"argocd/{instance_name}",
            f"--for=jsonpath=.status.phase=Available",
            f"--timeout={driver.config.timeout}s",
        )
    return result


@action_impl("DeleteArgoCD", Surface.CLI)
async def delete_argocd_cli(
    driver: KubectlDriver,
    instance_name: str,
) -> ActionResult:
    """Delete an ArgoCD instance via oc delete."""
    return await driver.run("delete", "argocd", instance_name, "--wait=false")


@action_impl("ScaleArgoCD", Surface.CLI)
async def scale_argocd_cli(
    driver: KubectlDriver,
    instance_name: str,
    component: str,
    replicas: int,
) -> ActionResult:
    """Scale server or repo-server replicas via oc patch."""
    path_map = {
        "server_replicas": "server",
        "repo_replicas": "repo",
    }
    component_key = path_map.get(component, component)
    patch = json.dumps({"spec": {component_key: {"replicas": replicas}}})
    return await driver.run(
        "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ConfigureHA", Surface.CLI)
async def configure_ha_cli(
    driver: KubectlDriver,
    instance_name: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable HA via oc patch."""
    patch = json.dumps({"spec": {"ha": {"enabled": enabled}}})
    return await driver.run(
        "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ConfigureSSO", Surface.CLI)
async def configure_sso_cli(
    driver: KubectlDriver,
    instance_name: str,
    provider: str | None,
) -> ActionResult:
    """Configure SSO provider via oc patch."""
    if provider is None:
        patch = json.dumps({"spec": {"sso": None}})
    elif provider == "dex":
        patch = json.dumps({
            "spec": {"sso": {"dex": {"openShiftOAuth": True}, "provider": "dex"}},
        })
    elif provider == "keycloak":
        patch = json.dumps({"spec": {"sso": {"provider": "keycloak"}}})
    else:
        return ActionResult(
            success=False, surface=Surface.CLI,
            error=f"Unknown provider: {provider}",
        )
    return await driver.run(
        "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ConfigureRBAC", Surface.CLI)
async def configure_rbac_cli(
    driver: KubectlDriver,
    instance_name: str,
    policy: str,
    default_role: str,
) -> ActionResult:
    """Set RBAC policy via oc patch."""
    patch = json.dumps({
        "spec": {"rbac": {"policy": policy, "defaultPolicy": default_role}},
    })
    return await driver.run(
        "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ToggleNotifications", Surface.CLI)
async def toggle_notifications_cli(
    driver: KubectlDriver,
    instance_name: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable notifications via oc patch."""
    patch = json.dumps({"spec": {"notifications": {"enabled": enabled}}})
    return await driver.run(
        "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ToggleAdminUser", Surface.CLI)
async def toggle_admin_user_cli(
    driver: KubectlDriver,
    instance_name: str,
    disabled: bool,
) -> ActionResult:
    """Enable or disable built-in admin user via oc patch."""
    patch = json.dumps({"spec": {"disableAdmin": disabled}})
    return await driver.run(
        "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


# =============================================================================
# Namespace Management
# =============================================================================


@action_impl("LabelNamespaceForManagement", Surface.CLI)
async def label_namespace_cli(
    driver: KubectlDriver,
    ns_name: str,
    argocd_name: str,
) -> ActionResult:
    """Label a namespace with managed-by via oc label."""
    # Ensure namespace exists
    await driver.run("apply", "-f", "-", stdin=(
        f"apiVersion: v1\n"
        f"kind: Namespace\n"
        f"metadata:\n"
        f"  name: {ns_name}\n"
    ))
    return await driver.label(
        "namespace", ns_name,
        f"argocd.argoproj.io/managed-by={argocd_name}",
    )


@action_impl("RemoveNamespaceLabel", Surface.CLI)
async def remove_namespace_label_cli(
    driver: KubectlDriver,
    ns_name: str,
) -> ActionResult:
    """Remove the managed-by label via oc label."""
    return await driver.label(
        "namespace", ns_name,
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
    """Create an AppProject via oc apply."""
    ns = driver.config.namespace or "openshift-gitops"
    return await driver.run("apply", "-f", "-", stdin=(
        f"apiVersion: argoproj.io/v1alpha1\n"
        f"kind: AppProject\n"
        f"metadata:\n"
        f"  name: {project_name}\n"
        f"  namespace: {ns}\n"
        f"spec:\n"
        f"  sourceRepos:\n"
        f"    - '*'\n"
        f"  destinations:\n"
        f"    - namespace: '*'\n"
        f"      server: '*'\n"
        f"  description: ''\n"
    ))


@action_impl("RestrictProjectSources", Surface.CLI)
async def restrict_project_sources_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
    repos: list[str],
) -> ActionResult:
    """Restrict AppProject source repos via oc patch."""
    _, project_name = key
    patch = json.dumps({"spec": {"sourceRepos": repos}})
    return await driver.run(
        "patch", "appproject", project_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("RestrictProjectDestinations", Surface.CLI)
async def restrict_project_destinations_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
    destinations: list[str],
) -> ActionResult:
    """Restrict AppProject destinations via oc patch."""
    _, project_name = key
    dest_objects = [{"namespace": ns, "server": "*"} for ns in destinations]
    patch = json.dumps({"spec": {"destinations": dest_objects}})
    return await driver.run(
        "patch", "appproject", project_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("DeleteAppProject", Surface.CLI)
async def delete_app_project_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Delete an AppProject via oc delete."""
    _, project_name = key
    return await driver.run("delete", "appproject", project_name, "--wait=false")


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
    """Create an Argo CD Application via oc apply."""
    ns = driver.config.namespace or "openshift-gitops"
    return await driver.run("apply", "-f", "-", stdin=(
        f"apiVersion: argoproj.io/v1alpha1\n"
        f"kind: Application\n"
        f"metadata:\n"
        f"  name: {app_name}\n"
        f"  namespace: {ns}\n"
        f"spec:\n"
        f"  project: {project}\n"
        f"  source:\n"
        f"    repoURL: {repo}\n"
        f"    targetRevision: HEAD\n"
        f"    path: .\n"
        f"  destination:\n"
        f"    server: https://kubernetes.default.svc\n"
        f"    namespace: {dest_ns}\n"
    ))


@action_impl("SyncApplication", Surface.CLI)
async def sync_application_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Trigger a sync via oc annotation patch."""
    import time

    _, app_name = key
    patch = json.dumps({
        "metadata": {
            "annotations": {
                "argocd.argoproj.io/refresh": str(time.time()),
            },
        },
    })
    return await driver.run(
        "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("EnableAutoSync", Surface.CLI)
async def enable_auto_sync_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
    prune: bool,
    self_heal: bool,
) -> ActionResult:
    """Enable automated sync policy via oc patch."""
    _, app_name = key
    patch = json.dumps({
        "spec": {
            "syncPolicy": {
                "automated": {
                    "prune": prune,
                    "selfHeal": self_heal,
                },
            },
        },
    })
    return await driver.run(
        "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("DisableAutoSync", Surface.CLI)
async def disable_auto_sync_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Disable automated sync via oc json patch."""
    _, app_name = key
    patch = json.dumps([
        {"op": "remove", "path": "/spec/syncPolicy/automated"},
    ])
    return await driver.run(
        "patch", "application", app_name,
        "--type=json", f"-p={patch}",
    )


@action_impl("DeleteApplication", Surface.CLI)
async def delete_application_cli(
    driver: KubectlDriver,
    key: tuple[str, str],
) -> ActionResult:
    """Delete an Application via oc delete."""
    _, app_name = key
    return await driver.run("delete", "application", app_name, "--wait=false")
