"""Instrumentation stubs for ArgoCD Image Updater actions.

These stubs implement user-initiated actions from image_updater.fizz as
real kubectl commands against ArgoCD Application CRDs. The image updater
is configured via annotations on Application resources rather than its
own CRD.

Controller-driven actions (polling, write-back) and external events
(registry availability, git conflicts) are model-only.

All created resources are tracked via driver.tracker for cleanup.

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
_ANN_FORCE_UPDATE = f"{_ANN_PREFIX}/force-update"


# =============================================================================
# Application Lifecycle
# =============================================================================


@action_impl("CreateApplication", Surface.CLI)
async def create_application_cli(
    driver: KubectlDriver,
    app_name: str,
    app_type: str,
    sync_policy: str,
) -> ActionResult:
    """Create an ArgoCD Application CR."""
    run_label = driver.tracker.label.split("=")

    sync_policy_yaml = ""
    if sync_policy == "auto":
        sync_policy_yaml = (
            "  syncPolicy:\n"
            "    automated:\n"
            "      prune: true\n"
            "      selfHeal: true\n"
        )

    # Use a helm or kustomize source based on app_type
    if app_type == "helm":
        source_yaml = (
            "  source:\n"
            "    repoURL: https://charts.example.com\n"
            "    chart: myapp\n"
            "    targetRevision: 1.0.0\n"
            "    helm:\n"
            "      parameters:\n"
            "        - name: image.tag\n"
            "          value: v1.0.0\n"
        )
    else:
        source_yaml = (
            "  source:\n"
            "    repoURL: https://git.example.com/myapp.git\n"
            "    targetRevision: HEAD\n"
            "    path: overlays/prod\n"
        )

    result = await driver.run("apply", "-f", "-", stdin=(
        f"apiVersion: argoproj.io/v1alpha1\n"
        f"kind: Application\n"
        f"metadata:\n"
        f"  name: {app_name}\n"
        f"  labels:\n"
        f"    {run_label[0]}: {run_label[1]}\n"
        f"    app-type: {app_type}\n"
        f"spec:\n"
        f"  project: default\n"
        f"{source_yaml}"
        f"  destination:\n"
        f"    server: https://kubernetes.default.svc\n"
        f"    namespace: {app_name}\n"
        f"{sync_policy_yaml}"
    ))

    if result.success:
        driver.tracker.track("application", app_name, driver.config.namespace)

    return result


@action_impl("DeleteApplication", Surface.CLI)
async def delete_application_cli(
    driver: KubectlDriver,
    app_name: str,
) -> ActionResult:
    """Delete an ArgoCD Application."""
    return await driver.run("delete", "application", app_name, "--wait=false")


@action_impl("ManualSync", Surface.CLI)
async def manual_sync_cli(
    driver: KubectlDriver,
    app_name: str,
) -> ActionResult:
    """Trigger a manual sync via refresh annotation."""
    import time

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


@action_impl("ManualImageUpdate", Surface.CLI)
async def manual_image_update_cli(
    driver: KubectlDriver,
    app_name: str,
    new_image: str,
) -> ActionResult:
    """Manually update application image via helm parameter override."""
    patch = json.dumps({
        "spec": {
            "source": {
                "helm": {
                    "parameters": [
                        {"name": "image.tag", "value": new_image},
                    ],
                },
            },
        },
    })
    return await driver.run(
        "patch", "application", app_name,
        "--type=merge", f"-p={patch}",
    )


# =============================================================================
# ImageUpdater CR Lifecycle (via Application annotations)
# =============================================================================


@action_impl("CreateImageUpdaterCR", Surface.CLI)
async def create_image_updater_cr_cli(
    driver: KubectlDriver,
    cr_name: str,
    target_app: str,
    strategy: str,
    write_back: str,
) -> ActionResult:
    """Configure image updater on an Application via annotations.

    ArgoCD Image Updater uses annotations on Application resources
    rather than its own CRD.
    """
    annotations = {
        _ANN_IMAGE_LIST: f"{cr_name}=nginx",
        f"{_ANN_PREFIX}/{cr_name}.update-strategy": strategy,
        f"{_ANN_PREFIX}/{cr_name}.helm.image-tag": "image.tag",
    }

    if write_back == "git":
        annotations[_ANN_WRITE_BACK] = "git"
        annotations[_ANN_GIT_BRANCH] = "main"
    else:
        annotations[_ANN_WRITE_BACK] = "argocd"

    patch = json.dumps({"metadata": {"annotations": annotations}})
    return await driver.run(
        "patch", "application", target_app,
        "--type=merge", f"-p={patch}",
    )


@action_impl("DeleteImageUpdaterCR", Surface.CLI)
async def delete_image_updater_cr_cli(
    driver: KubectlDriver,
    cr_name: str,
) -> ActionResult:
    """Remove image updater annotations from an Application.

    Finds the target Application by searching for one with annotations
    referencing this cr_name, then removes the image-updater annotations.
    """
    target_app = await _find_app_for_cr(driver, cr_name)
    if not target_app:
        return ActionResult(success=True, surface=Surface.CLI)

    patch = json.dumps([
        {"op": "remove", "path": f"/metadata/annotations/{_ANN_IMAGE_LIST.replace('/', '~1')}"},
        {"op": "remove", "path": f"/metadata/annotations/{_ANN_WRITE_BACK.replace('/', '~1')}"},
    ])
    result = await driver.run(
        "patch", "application", target_app,
        "--type=json", f"-p={patch}",
    )
    # Ignore errors from missing annotations (already cleaned up)
    if not result.success and result.error and "not found" in result.error.lower():
        return ActionResult(success=True, surface=Surface.CLI)
    return result


@action_impl("AssignRegistry", Surface.CLI)
async def assign_registry_cli(
    driver: KubectlDriver,
    cr_name: str,
    reg_name: str,
) -> ActionResult:
    """Point the image updater at a specific registry via annotation.

    Updates the image-list annotation to reference the registry.
    """
    target_app = await _find_app_for_cr(driver, cr_name)
    if not target_app:
        return ActionResult(success=True, surface=Surface.CLI)

    patch = json.dumps({
        "metadata": {
            "annotations": {
                _ANN_IMAGE_LIST: f"{cr_name}={reg_name}/nginx",
            },
        },
    })
    return await driver.run(
        "patch", "application", target_app,
        "--type=merge", f"-p={patch}",
    )


@action_impl("DisableUpdater", Surface.CLI)
async def disable_updater_cli(
    driver: KubectlDriver,
    cr_name: str,
) -> ActionResult:
    """Disable image updates by adding an exclude annotation that matches all tags."""
    target_app = await _find_app_for_cr(driver, cr_name)
    if not target_app:
        return ActionResult(success=True, surface=Surface.CLI)

    patch = json.dumps({
        "metadata": {
            "annotations": {
                f"{_ANN_PREFIX}/{cr_name}.ignore-tags": "*",
            },
        },
    })
    return await driver.run(
        "patch", "application", target_app,
        "--type=merge", f"-p={patch}",
    )


@action_impl("EnableUpdater", Surface.CLI)
async def enable_updater_cli(
    driver: KubectlDriver,
    cr_name: str,
) -> ActionResult:
    """Re-enable image updates by removing the exclude annotation."""
    target_app = await _find_app_for_cr(driver, cr_name)
    if not target_app:
        return ActionResult(success=True, surface=Surface.CLI)

    ann_key = f"{_ANN_PREFIX}/{cr_name}.ignore-tags"
    patch = json.dumps([
        {"op": "remove", "path": f"/metadata/annotations/{ann_key.replace('/', '~1')}"},
    ])
    result = await driver.run(
        "patch", "application", target_app,
        "--type=json", f"-p={patch}",
    )
    if not result.success and result.error and "not found" in result.error.lower():
        return ActionResult(success=True, surface=Surface.CLI)
    return result


# =============================================================================
# Credential Management
# =============================================================================


@action_impl("CredentialRefresh", Surface.CLI)
async def credential_refresh_cli(
    driver: KubectlDriver,
    cr_name: str,
) -> ActionResult:
    """Refresh registry credentials by updating the pull secret.

    In practice, this creates/updates a Secret containing registry
    credentials that the image updater reads.
    """
    run_label = driver.tracker.label.split("=")
    secret_name = f"{cr_name}-pull-secret"

    result = await driver.run("apply", "-f", "-", stdin=(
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
        driver.tracker.track("secret", secret_name, driver.config.namespace)

    return result


@action_impl("CreateConflictingUpdater", Surface.CLI)
async def create_conflicting_updater_cli(
    driver: KubectlDriver,
    cr_name: str,
    target_app: str,
    strategy: str,
) -> ActionResult:
    """Add a second image-list entry to an already-managed Application.

    This models the thrashing scenario where multiple updater configs
    target the same app with different strategies/constraints.
    """
    # Append to the image-list annotation (comma-separated)
    # First, get the current annotation value
    result = await driver.run(
        "get", "application", target_app,
        "-o", f"jsonpath={{.metadata.annotations['{_ANN_IMAGE_LIST}']}}",
    )
    current = ""
    if result.success and result.response_data:
        current = result.response_data.get("text", "")

    if current:
        new_list = f"{current}, {cr_name}=nginx"
    else:
        new_list = f"{cr_name}=nginx"

    patch = json.dumps({
        "metadata": {
            "annotations": {
                _ANN_IMAGE_LIST: new_list,
                f"{_ANN_PREFIX}/{cr_name}.update-strategy": strategy,
                f"{_ANN_PREFIX}/{cr_name}.helm.image-tag": "image.tag",
            },
        },
    })
    return await driver.run(
        "patch", "application", target_app,
        "--type=merge", f"-p={patch}",
    )


# =============================================================================
# Helpers
# =============================================================================


async def _find_app_for_cr(driver: KubectlDriver, cr_name: str) -> str | None:
    """Find which Application has image-updater annotations for a given cr_name.

    Searches all Applications in the current namespace for one whose
    image-list annotation contains the cr_name alias.
    """
    result = await driver.run("get", "applications", "-o", "json")
    if not result.success or not result.response_data:
        return None

    items = result.response_data.get("items", [])
    for item in items:
        annotations = item.get("metadata", {}).get("annotations", {})
        image_list = annotations.get(_ANN_IMAGE_LIST, "")
        if cr_name in image_list:
            return item["metadata"]["name"]
    return None


# =============================================================================
# Observer — queries real application state for comparison with model
# =============================================================================


@observe_impl("image_updater", Surface.CLI)
async def observe_image_updater_cli(
    driver: KubectlDriver,
    app_name: str,
) -> dict:
    """Observe Application state relevant to image updater."""
    result = await driver.run("get", "application", app_name, "-o", "json")
    if not result.success or not result.response_data:
        return {}

    data = result.response_data
    metadata = data.get("metadata", {})
    annotations = metadata.get("annotations", {})
    spec = data.get("spec", {})
    status = data.get("status", {})

    # Determine sync status
    sync_status = status.get("sync", {}).get("status", "Unknown")

    # Check if managed by image updater
    managed_by = annotations.get(_ANN_IMAGE_LIST)

    # Determine sync policy
    sync_policy = "manual"
    if spec.get("syncPolicy", {}).get("automated"):
        sync_policy = "auto"

    return {
        "sync_status": sync_status,
        "sync_policy": sync_policy,
        "managed_by_updater": managed_by,
    }
