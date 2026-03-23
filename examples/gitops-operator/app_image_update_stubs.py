"""Instrumentation stubs for per-app Image Updater actions.

These stubs implement user-initiated actions from app_image_update.fizz as
real oc/kubectl commands. The image updater is configured via annotations
on ArgoCD Application resources.

When running as a nested sub-model, `app_name` is injected by the framework
from the parent's instance_var. The parent's `namespace` param is also
available.

Controller-driven actions (polling, write-back) and external events
(registry availability, git conflicts) are model-only.

Requires:
  - ArgoCD installed in the cluster
  - argocd-image-updater controller installed
  - Application CRD (argoproj.io/v1alpha1)
"""

import json

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver import KubectlDriver, action_impl, observe_impl

# Annotation keys used by argocd-image-updater
_ANN_PREFIX = "argocd-image-updater.argoproj.io"
_ANN_IMAGE_LIST = f"{_ANN_PREFIX}/image-list"
_ANN_UPDATE_STRATEGY = f"{_ANN_PREFIX}/update-strategy"
_ANN_WRITE_BACK = f"{_ANN_PREFIX}/write-back-method"
_ANN_GIT_BRANCH = f"{_ANN_PREFIX}/git-branch"


# =============================================================================
# Configuration
# =============================================================================


@action_impl("SetUpdateStrategy", Surface.CLI)
async def set_update_strategy_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
    strategy: str,
) -> ActionResult:
    """Change the image update strategy via Application annotation."""
    patch = json.dumps({
        "metadata": {
            "annotations": {
                _ANN_UPDATE_STRATEGY: strategy,
            },
        },
    })
    return await driver.run(
        "-n", namespace, "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("SetWriteBackMethod", Surface.CLI)
async def set_write_back_method_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
    method: str,
) -> ActionResult:
    """Change the write-back method via Application annotation."""
    annotations = {_ANN_WRITE_BACK: method}
    if method == "git":
        annotations[_ANN_GIT_BRANCH] = "main"

    patch = json.dumps({"metadata": {"annotations": annotations}})
    return await driver.run(
        "-n", namespace, "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("SetConstraint", Surface.CLI)
async def set_constraint_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
    new_constraint: str,
) -> ActionResult:
    """Change the version constraint via Application annotation."""
    # The constraint is embedded in the image-list annotation
    # Format: alias=registry/image:constraint
    patch = json.dumps({
        "metadata": {
            "annotations": {
                _ANN_IMAGE_LIST: f"app=nginx:{new_constraint}",
            },
        },
    })
    return await driver.run(
        "-n", namespace, "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("DisableUpdater", Surface.CLI)
async def disable_updater_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
) -> ActionResult:
    """Disable image updates by adding an ignore-tags annotation."""
    patch = json.dumps({
        "metadata": {
            "annotations": {
                f"{_ANN_PREFIX}/app.ignore-tags": "*",
            },
        },
    })
    return await driver.run(
        "-n", namespace, "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("EnableUpdater", Surface.CLI)
async def enable_updater_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
) -> ActionResult:
    """Re-enable image updates by removing the ignore-tags annotation."""
    ann_key = f"{_ANN_PREFIX}/app.ignore-tags"
    patch = json.dumps([
        {"op": "remove", "path": f"/metadata/annotations/{ann_key.replace('/', '~1')}"},
    ])
    result = await driver.run(
        "-n", namespace, "patch", "application", app_name,
        "--type=json", f"-p={patch}",
    )
    # Ignore errors from missing annotations
    if not result.success and result.error and "not found" in result.error.lower():
        return ActionResult(success=True, surface=Surface.CLI)
    return result


# =============================================================================
# Registry Configuration
# =============================================================================


@action_impl("ConfigureRegistry", Surface.CLI)
async def configure_registry_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
    reg_name: str,
) -> ActionResult:
    """Point the image updater at a specific registry via annotation."""
    patch = json.dumps({
        "metadata": {
            "annotations": {
                _ANN_IMAGE_LIST: f"app={reg_name}/nginx",
            },
        },
    })
    return await driver.run(
        "-n", namespace, "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


# =============================================================================
# Credential Management
# =============================================================================


@action_impl("CredentialRefresh", Surface.CLI)
async def credential_refresh_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
) -> ActionResult:
    """Refresh registry credentials by creating/updating a pull secret.

    The image updater reads Docker config secrets for registry auth.
    """
    run_label = driver.tracker.label.split("=")
    secret_name = f"{app_name}-pull-secret"

    result = await driver.run("-n", namespace, "apply", "-f", "-", stdin=(
        f"apiVersion: v1\n"
        f"kind: Secret\n"
        f"metadata:\n"
        f"  name: {secret_name}\n"
        f"  labels:\n"
        f"    {run_label[0]}: {run_label[1]}\n"
        f"type: kubernetes.io/dockerconfigjson\n"
        f"stringData:\n"
        f"  .dockerconfigjson: '{{\"auths\": {{}}}}'\n"
    ))

    if result.success:
        driver.tracker.track("secret", secret_name, namespace)

    return result


# =============================================================================
# Observer
# =============================================================================


@observe_impl("app_image_update", Surface.CLI)
async def observe_app_image_update_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
) -> dict:
    """Observe per-app Image Updater state from the live cluster.

    Reads annotations on the Application CR to determine image updater
    configuration and status.
    """
    result = await driver.run(
        "-n", namespace, "get", "application", app_name, "-o", "json",
    )
    if not result.success or not result.response_data:
        return {}

    data = result.response_data
    annotations = data.get("metadata", {}).get("annotations", {})

    # Determine update strategy
    update_strategy = annotations.get(_ANN_UPDATE_STRATEGY, "semver")

    # Determine write-back method
    write_back_method = annotations.get(_ANN_WRITE_BACK, "argocd")

    # Check if disabled (ignore-tags = *)
    ignore_tags = annotations.get(f"{_ANN_PREFIX}/app.ignore-tags", "")
    enabled = ignore_tags != "*"

    # Check if image updater is configured at all
    has_image_list = _ANN_IMAGE_LIST in annotations

    return {
        "update_strategy": update_strategy,
        "write_back_method": write_back_method,
        "enabled": enabled,
        "registry_name": has_image_list,  # simplified: just check if configured
    }
