"""Instrumentation stubs for per-app Argo Rollout actions.

These stubs implement user-initiated actions from app_rollout.fizz as real
oc/kubectl commands against the Argo Rollouts CRDs. Controller-driven
actions (canary progression, analysis runs, RS scaling) are model-only.

When running as a nested sub-model, `app_name` is injected by the framework
from the parent's instance_var. The parent's `namespace` param is also
available.

Requires:
  - argo-rollouts controller installed in the cluster
  - Rollout CRD (argoproj.io/v1alpha1)
"""

import json

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver import KubectlDriver, action_impl, observe_impl

# Map model image versions to real container image tags
_IMAGE_TAGS = {
    "v1": "1.25",
    "v2": "1.26",
    "v3": "1.27",
    "v4": "1.28",
}


def _real_image(model_image: str) -> str:
    """Map model image version to real nginx tag."""
    return f"nginx:{_IMAGE_TAGS.get(model_image, model_image)}"


# =============================================================================
# Rollout Trigger (gateway from parent — image updates)
# =============================================================================


@action_impl("TriggerRollout", Surface.CLI)
async def trigger_rollout_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
    new_image: str,
) -> ActionResult:
    """Trigger a rollout by patching the container image on the Rollout CR."""
    patch = json.dumps({
        "spec": {
            "template": {
                "spec": {
                    "containers": [{"name": "app", "image": _real_image(new_image)}],
                },
            },
        },
    })
    return await driver.run(
        "-n", namespace, "patch", "rollout", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("RestartRollout", Surface.CLI)
async def restart_rollout_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
    new_image: str,
) -> ActionResult:
    """Restart a rollout with a new image (during active progression)."""
    patch = json.dumps({
        "spec": {
            "template": {
                "spec": {
                    "containers": [{"name": "app", "image": _real_image(new_image)}],
                },
            },
        },
    })
    return await driver.run(
        "-n", namespace, "patch", "rollout", app_name,
        "--type=merge", f"-p={patch}",
    )


# =============================================================================
# Configuration
# =============================================================================


@action_impl("SetStrategy", Surface.CLI)
async def set_strategy_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
    new_strategy: str,
) -> ActionResult:
    """Change the rollout strategy by patching the Rollout CR.

    Note: changing strategy on a live Rollout requires replacing the
    strategy section entirely. We use merge patch which replaces the key.
    """
    if new_strategy == "canary":
        strategy_patch = {
            "canary": {
                "steps": [
                    {"setWeight": 25},
                    {"pause": {}},
                    {"setWeight": 75},
                ],
            },
        }
    else:
        strategy_patch = {
            "blueGreen": {
                "activeService": f"{app_name}-active",
                "previewService": f"{app_name}-preview",
                "autoPromotionEnabled": True,
            },
        }

    patch = json.dumps({"spec": {"strategy": strategy_patch}})
    return await driver.run(
        "-n", namespace, "patch", "rollout", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("SetAutoPromotion", Surface.CLI)
async def set_auto_promotion_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
    enabled: bool,
) -> ActionResult:
    """Toggle auto-promotion for a blue-green rollout."""
    patch = json.dumps({
        "spec": {"strategy": {"blueGreen": {"autoPromotionEnabled": enabled}}},
    })
    return await driver.run(
        "-n", namespace, "patch", "rollout", app_name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("SetTrafficManagement", Surface.CLI)
async def set_traffic_management_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable traffic management on a rollout."""
    if enabled:
        patch = json.dumps({
            "spec": {
                "strategy": {
                    "canary": {
                        "trafficRouting": {
                            "nginx": {"stableIngress": f"{app_name}-ingress"},
                        },
                    },
                },
            },
        })
    else:
        patch = json.dumps({
            "spec": {
                "strategy": {
                    "canary": {"trafficRouting": None},
                },
            },
        })
    return await driver.run(
        "-n", namespace, "patch", "rollout", app_name,
        "--type=merge", f"-p={patch}",
    )


# =============================================================================
# Manual Intervention
# =============================================================================


@action_impl("ManualAbort", Surface.CLI)
async def manual_abort_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
) -> ActionResult:
    """Abort a rollout by patching the status subresource."""
    patch = json.dumps({"status": {"abort": True}})
    return await driver.run(
        "-n", namespace, "patch", "rollout", app_name,
        "--type=merge", "--subresource=status", f"-p={patch}",
    )


@action_impl("ManualPromote", Surface.CLI)
async def manual_promote_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
) -> ActionResult:
    """Promote a paused rollout by clearing pause conditions."""
    patch = json.dumps({"status": {"pauseConditions": None}})
    return await driver.run(
        "-n", namespace, "patch", "rollout", app_name,
        "--type=merge", "--subresource=status", f"-p={patch}",
    )


# =============================================================================
# Observer
# =============================================================================


@observe_impl("app_rollout", Surface.CLI)
async def observe_app_rollout_cli(
    driver: KubectlDriver,
    app_name: str,
    namespace: str,
) -> dict:
    """Observe per-app Rollout state from the live cluster."""
    result = await driver.run(
        "-n", namespace, "get", "rollout", app_name, "-o", "json",
    )
    if not result.success or not result.response_data:
        return {}

    data = result.response_data
    spec = data.get("spec", {})
    status = data.get("status", {})

    strategy_spec = spec.get("strategy", {})
    strategy = "canary" if "canary" in strategy_spec else "bluegreen"

    # Reverse-map real image tag to model version
    container_image = (
        spec.get("template", {})
        .get("spec", {})
        .get("containers", [{}])[0]
        .get("image", "")
    )
    image = container_image
    for model_ver, real_tag in _IMAGE_TAGS.items():
        if container_image.endswith(real_tag):
            image = model_ver
            break

    return {
        "phase": status.get("phase", "Unknown"),
        "strategy": strategy,
        "image": image,
        "canary_weight": status.get("canary", {}).get("weight", 0)
        if strategy == "canary" else 0,
        "auto_promotion": strategy_spec.get("blueGreen", {}).get(
            "autoPromotionEnabled", True
        ),
    }
