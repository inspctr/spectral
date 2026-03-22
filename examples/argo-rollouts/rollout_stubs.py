"""Instrumentation stubs for Argo Rollouts actions.

These stubs implement user-initiated actions from rollout.fizz as real
kubectl commands against the Argo Rollouts CRDs. Controller-driven
actions (canary progression, analysis runs, scaling RS) are model-only.

All created resources are tracked via driver.tracker for cleanup and
labeled with the test run ID for crash-safe cleanup by label selector.

Requires:
  - argo-rollouts controller installed in the cluster
  - Rollout CRD (argoproj.io/v1alpha1)
  - AnalysisTemplate CRD (for analysis-related tests)
"""

import json

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver import KubectlDriver, action_impl, observe_impl

# Map model image versions to real nginx tags
_IMAGE_TAGS = {
    "v1": "1.25",
    "v2": "1.26",
    "v3": "1.27",
    "v4": "1.28",
}


# =============================================================================
# Rollout Lifecycle
# =============================================================================


@action_impl("CreateRollout", Surface.CLI)
async def create_rollout_cli(
    driver: KubectlDriver,
    name: str,
    strategy: str,
) -> ActionResult:
    """Create a Rollout CR via kubectl apply."""
    run_label = driver.tracker.label.split("=")

    if strategy == "canary":
        strategy_yaml = (
            "  strategy:\n"
            "    canary:\n"
            "      steps:\n"
            "        - setWeight: 25\n"
            "        - pause: {}\n"
            "        - setWeight: 75\n"
        )
    else:
        strategy_yaml = (
            f"  strategy:\n"
            f"    blueGreen:\n"
            f"      activeService: {name}-active\n"
            f"      previewService: {name}-preview\n"
            f"      autoPromotionEnabled: true\n"
        )

    result = await driver.run("apply", "-f", "-", stdin=(
        f"apiVersion: argoproj.io/v1alpha1\n"
        f"kind: Rollout\n"
        f"metadata:\n"
        f"  name: {name}\n"
        f"  labels:\n"
        f"    {run_label[0]}: {run_label[1]}\n"
        f"spec:\n"
        f"  replicas: 1\n"
        f"  revisionHistoryLimit: 3\n"
        f"  selector:\n"
        f"    matchLabels:\n"
        f"      app: {name}\n"
        f"{strategy_yaml}"
        f"  template:\n"
        f"    metadata:\n"
        f"      labels:\n"
        f"        app: {name}\n"
        f"    spec:\n"
        f"      containers:\n"
        f"        - name: app\n"
        f"          image: nginx:1.25\n"
        f"          ports:\n"
        f"            - containerPort: 80\n"
    ))

    if result.success:
        driver.tracker.track("rollout", name, driver.config.namespace)

    return result


@action_impl("UpdateImage", Surface.CLI)
async def update_image_cli(
    driver: KubectlDriver,
    name: str,
    new_image: str,
) -> ActionResult:
    """Update the Rollout container image to trigger a progressive rollout."""
    patch = json.dumps({
        "spec": {
            "template": {
                "spec": {
                    "containers": [{"name": "app", "image": f"nginx:{_IMAGE_TAGS.get(new_image, new_image)}"}],
                },
            },
        },
    })
    return await driver.run(
        "patch", "rollout", name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("RecoverFromDegraded", Surface.CLI)
async def recover_from_degraded_cli(
    driver: KubectlDriver,
    name: str,
    new_image: str,
) -> ActionResult:
    """Fix a degraded rollout by updating to a new image."""
    patch = json.dumps({
        "spec": {
            "template": {
                "spec": {
                    "containers": [{"name": "app", "image": f"nginx:{_IMAGE_TAGS.get(new_image, new_image)}"}],
                },
            },
        },
    })
    return await driver.run(
        "patch", "rollout", name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("DeleteRollout", Surface.CLI)
async def delete_rollout_cli(
    driver: KubectlDriver,
    name: str,
) -> ActionResult:
    """Delete a Rollout and let the controller clean up ReplicaSets."""
    return await driver.run("delete", "rollout", name, "--wait=false")


# =============================================================================
# Manual Intervention (via status subresource)
# =============================================================================


@action_impl("ManualAbort", Surface.CLI)
async def manual_abort_cli(
    driver: KubectlDriver,
    name: str,
) -> ActionResult:
    """Abort a rollout by patching the status subresource."""
    patch = json.dumps({"status": {"abort": True}})
    return await driver.run(
        "patch", "rollout", name,
        "--type=merge", "--subresource=status", f"-p={patch}",
    )


@action_impl("ManualPromote", Surface.CLI)
async def manual_promote_cli(
    driver: KubectlDriver,
    name: str,
) -> ActionResult:
    """Promote a paused rollout by clearing pause conditions via status patch."""
    patch = json.dumps({"status": {"pauseConditions": None}})
    return await driver.run(
        "patch", "rollout", name,
        "--type=merge", "--subresource=status", f"-p={patch}",
    )


# =============================================================================
# Configuration Changes
# =============================================================================


@action_impl("ScaleRollout", Surface.CLI)
async def scale_rollout_cli(
    driver: KubectlDriver,
    name: str,
    replicas: int,
) -> ActionResult:
    """Scale a Rollout's replica count."""
    patch = json.dumps({"spec": {"replicas": replicas}})
    return await driver.run(
        "patch", "rollout", name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("SetAutoPromotion", Surface.CLI)
async def set_auto_promotion_cli(
    driver: KubectlDriver,
    name: str,
    enabled: bool,
) -> ActionResult:
    """Toggle auto-promotion for a blue-green rollout."""
    patch = json.dumps({
        "spec": {"strategy": {"blueGreen": {"autoPromotionEnabled": enabled}}},
    })
    return await driver.run(
        "patch", "rollout", name,
        "--type=merge", f"-p={patch}",
    )


@action_impl("SetTrafficManagement", Surface.CLI)
async def set_traffic_management_cli(
    driver: KubectlDriver,
    name: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable traffic management on a rollout."""
    if enabled:
        patch = json.dumps({
            "spec": {
                "strategy": {
                    "canary": {
                        "trafficRouting": {
                            "nginx": {
                                "stableIngress": f"{name}-ingress",
                            },
                        },
                    },
                },
            },
        })
        return await driver.run(
            "patch", "rollout", name,
            "--type=merge", f"-p={patch}",
        )
    else:
        # Remove traffic routing — use merge patch with null to clear
        patch = json.dumps({
            "spec": {
                "strategy": {
                    "canary": {
                        "trafficRouting": None,
                    },
                },
            },
        })
        return await driver.run(
            "patch", "rollout", name,
            "--type=merge", f"-p={patch}",
        )


# =============================================================================
# Observer — queries real rollout state for comparison with model
# =============================================================================


@observe_impl("rollout", Surface.CLI)
async def observe_rollout_cli(
    driver: KubectlDriver,
    name: str,
) -> dict:
    """Observe Rollout state from the live cluster."""
    result = await driver.run("get", "rollout", name, "-o", "json")
    if not result.success or not result.response_data:
        return {}

    data = result.response_data
    spec = data.get("spec", {})
    status = data.get("status", {})

    strategy = "canary" if "canary" in spec.get("strategy", {}) else "bluegreen"
    phase = status.get("phase", "Unknown")

    return {
        "phase": phase,
        "strategy": strategy,
        "replicas": spec.get("replicas", 3),
        "image": (
            spec.get("template", {})
            .get("spec", {})
            .get("containers", [{}])[0]
            .get("image", "")
        ),
        "canary_weight": status.get("canary", {}).get("weight", 0)
            if strategy == "canary" else 0,
    }
