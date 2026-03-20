"""Instrumentation stubs for operator-level actions.

These stubs implement the actions from operator.fizz as real `oc` CLI
commands. They cover ArgoCD instance lifecycle and namespace management.

Parameters come from the .fizz spec's `any` bindings via Hypothesis
strategies (in explore mode) or from roundtrip traces (in smoke mode).
"""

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
    """Delete an ArgoCD instance via oc delete.

    Looks up the instance across all namespaces since it may not be in
    the driver's default namespace.
    """
    # Find which namespace the ArgoCD lives in
    lookup = await driver.run(
        "get", "argocd", "--all-namespaces",
        "-o", f"jsonpath={{.items[?(@.metadata.name=='{instance_name}')].metadata.namespace}}",
    )
    ns_text = (lookup.response_data or {}).get("text", "") if lookup.success else ""
    if ns_text:
        ns = ns_text.split()[0]  # Take first if multiple
        return await driver.run("-n", ns, "delete", "argocd", instance_name, "--wait=false")
    # Fallback to default namespace
    return await driver.run("delete", "argocd", instance_name, "--wait=false")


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
