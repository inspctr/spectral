"""Instrumentation stubs for ArgoCD instance-level actions.

These stubs implement the actions from argocd_instance.fizz as real `oc`
CLI commands. They operate against the ArgoCD instance's namespace, which
is passed as a read-only param from the parent model.

When running as a sub-model, `instance_name` and `namespace` are injected
by the framework from the parent's param_mapping. When running standalone,
they come from the [params] section in spectral.toml.
"""

import json

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver import KubectlDriver, action_impl, observe_impl


# =============================================================================
# Instance Configuration
# =============================================================================


@action_impl("ConfigureHA", Surface.CLI)
async def configure_ha_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable HA via oc patch."""
    patch = json.dumps({"spec": {"ha": {"enabled": enabled}}})
    return await driver.run(
        "-n", namespace, "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ScaleArgoCD", Surface.CLI)
async def scale_argocd_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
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
        "-n", namespace, "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ConfigureSSO", Surface.CLI)
async def configure_sso_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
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
        "-n", namespace, "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ConfigureRBAC", Surface.CLI)
async def configure_rbac_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
    policy: str,
    default_role: str,
) -> ActionResult:
    """Set RBAC policy via oc patch."""
    patch = json.dumps({
        "spec": {"rbac": {"policy": policy, "defaultPolicy": default_role}},
    })
    return await driver.run(
        "-n", namespace, "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ToggleNotifications", Surface.CLI)
async def toggle_notifications_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable notifications via oc patch."""
    patch = json.dumps({"spec": {"notifications": {"enabled": enabled}}})
    return await driver.run(
        "-n", namespace, "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("ToggleAdminUser", Surface.CLI)
async def toggle_admin_user_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
    disabled: bool,
) -> ActionResult:
    """Enable or disable built-in admin user via oc patch."""
    patch = json.dumps({"spec": {"disableAdmin": disabled}})
    return await driver.run(
        "-n", namespace, "patch", "argocd", instance_name,
        "--type=merge", f"-p={patch}",
    )


# =============================================================================
# AppProject Management
# =============================================================================


@action_impl("CreateAppProject", Surface.CLI)
async def create_app_project_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
    project_name: str,
) -> ActionResult:
    """Create an AppProject via oc apply."""
    return await driver.run("-n", namespace, "apply", "-f", "-", stdin=(
        f"apiVersion: argoproj.io/v1alpha1\n"
        f"kind: AppProject\n"
        f"metadata:\n"
        f"  name: {project_name}\n"
        f"  namespace: {namespace}\n"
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
    namespace: str,
    project_name: str,
    repos: list[str],
) -> ActionResult:
    """Restrict AppProject source repos via oc patch."""
    patch = json.dumps({"spec": {"sourceRepos": repos}})
    return await driver.run(
        "-n", namespace, "patch", "appproject", project_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("RestrictProjectDestinations", Surface.CLI)
async def restrict_project_destinations_cli(
    driver: KubectlDriver,
    namespace: str,
    project_name: str,
    destinations: list[str],
) -> ActionResult:
    """Restrict AppProject destinations via oc patch."""
    dest_objects = [{"namespace": ns, "server": "*"} for ns in destinations]
    patch = json.dumps({"spec": {"destinations": dest_objects}})
    return await driver.run(
        "-n", namespace, "patch", "appproject", project_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("DeleteAppProject", Surface.CLI)
async def delete_app_project_cli(
    driver: KubectlDriver,
    namespace: str,
    project_name: str,
) -> ActionResult:
    """Delete an AppProject via oc delete."""
    return await driver.run(
        "-n", namespace, "delete", "appproject", project_name, "--wait=false",
    )


# =============================================================================
# Application Lifecycle
# =============================================================================


@action_impl("CreateApplication", Surface.CLI)
async def create_application_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
    app_name: str,
    project: str,
    repo: str,
    dest_ns: str,
) -> ActionResult:
    """Create an Argo CD Application via oc apply."""
    return await driver.run("-n", namespace, "apply", "-f", "-", stdin=(
        f"apiVersion: argoproj.io/v1alpha1\n"
        f"kind: Application\n"
        f"metadata:\n"
        f"  name: {app_name}\n"
        f"  namespace: {namespace}\n"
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


@action_impl("CreateMultiSourceApplication", Surface.CLI)
async def create_multi_source_application_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
    app_name: str,
    project: str,
    dest_ns: str,
) -> ActionResult:
    """Create an Argo CD Application with multiple sources via oc apply."""
    return await driver.run("-n", namespace, "apply", "-f", "-", stdin=(
        f"apiVersion: argoproj.io/v1alpha1\n"
        f"kind: Application\n"
        f"metadata:\n"
        f"  name: {app_name}\n"
        f"  namespace: {namespace}\n"
        f"spec:\n"
        f"  project: {project}\n"
        f"  sources:\n"
        f"    - repoURL: https://github.com/example/app.git\n"
        f"      targetRevision: HEAD\n"
        f"      path: .\n"
        f"    - repoURL: https://github.com/example/config.git\n"
        f"      targetRevision: HEAD\n"
        f"      path: overlays/prod\n"
        f"  destination:\n"
        f"    server: https://kubernetes.default.svc\n"
        f"    namespace: {dest_ns}\n"
    ))


@action_impl("SyncApplication", Surface.CLI)
async def sync_application_cli(
    driver: KubectlDriver,
    namespace: str,
    app_name: str,
) -> ActionResult:
    """Trigger a sync via oc annotation patch."""
    import time

    patch = json.dumps({
        "metadata": {
            "annotations": {
                "argocd.argoproj.io/refresh": str(time.time()),
            },
        },
    })
    return await driver.run(
        "-n", namespace, "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("EnableAutoSync", Surface.CLI)
async def enable_auto_sync_cli(
    driver: KubectlDriver,
    namespace: str,
    app_name: str,
    prune: bool,
    self_heal: bool,
) -> ActionResult:
    """Enable automated sync policy via oc patch."""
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
        "-n", namespace, "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("DisableAutoSync", Surface.CLI)
async def disable_auto_sync_cli(
    driver: KubectlDriver,
    namespace: str,
    app_name: str,
) -> ActionResult:
    """Disable automated sync via oc json patch."""
    patch = json.dumps([
        {"op": "remove", "path": "/spec/syncPolicy/automated"},
    ])
    return await driver.run(
        "-n", namespace, "patch", "application", app_name,
        "--type=json", f"-p={patch}",
    )


@action_impl("DeleteApplication", Surface.CLI)
async def delete_application_cli(
    driver: KubectlDriver,
    namespace: str,
    app_name: str,
) -> ActionResult:
    """Delete an Application via oc delete."""
    return await driver.run(
        "-n", namespace, "delete", "application", app_name, "--wait=false",
    )


# =============================================================================
# Observer — queries real system state for comparison with model
# =============================================================================


@observe_impl("argocd", Surface.CLI)
async def observe_argocd_cli(
    driver: KubectlDriver,
    instance_name: str,
    namespace: str,
) -> dict:
    """Observe ArgoCD instance configuration from the live cluster.

    Returns a dict of observable state variable values. The framework
    compares these against the model's expected state.
    """
    result = await driver.run(
        "-n", namespace, "get", "argocd", instance_name, "-o", "json",
    )
    if not result.success or not result.response_data:
        return {}

    data = result.response_data
    spec = data.get("spec", {})

    return {
        "ha_enabled": spec.get("ha", {}).get("enabled", False),
        "server_replicas": spec.get("server", {}).get("replicas", 1),
        "repo_replicas": spec.get("repo", {}).get("replicas", 1),
        "notifications_enabled": spec.get("notifications", {}).get("enabled", False),
        "admin_disabled": spec.get("disableAdmin", False),
        "sso_provider": spec.get("sso", {}).get("provider") if spec.get("sso") else None,
    }
