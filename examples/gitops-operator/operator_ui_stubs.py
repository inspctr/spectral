"""UI stubs for operator-level actions via the OpenShift Console.

These stubs automate the OpenShift web console using Playwright to perform
the same operations as the CLI stubs in operator_stubs.py. They cover
ArgoCD instance lifecycle and namespace management.

The OpenShift Console uses PatternFly components. Selectors use data-test
attributes where available, falling back to role/text-based locators.

Parameters come from the .fizz spec's `any` bindings via Hypothesis
strategies (in explore mode) or from roundtrip traces (in smoke mode).

Surface config in spectral.toml:

    [surfaces.ui]
    stubs = "operator_ui_stubs.py"
    url = "https://console-openshift-console.apps.example.com"
    login_url = "https://oauth-openshift.apps.example.com/login"
    login_user = "kubeadmin"
    login_password = "..."
"""

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver import PlaywrightDriver, action_impl


# =============================================================================
# Helpers — OpenShift Console navigation
# =============================================================================


async def _nav_to_installed_operators(driver: PlaywrightDriver, ns: str) -> None:
    """Navigate to Installed Operators in a namespace."""
    page = driver.page
    base = driver.config.base_url
    await page.goto(f"{base}/k8s/ns/{ns}/operators.coreos.com~v1alpha1~ClusterServiceVersion")
    await page.wait_for_load_state("networkidle")


async def _nav_to_operator_instance(
    driver: PlaywrightDriver, ns: str, csv_name: str, kind: str,
) -> None:
    """Navigate to a specific CR tab within an operator CSV."""
    page = driver.page
    base = driver.config.base_url
    await page.goto(
        f"{base}/k8s/ns/{ns}/operators.coreos.com~v1alpha1~ClusterServiceVersion"
        f"/{csv_name}/{kind}"
    )
    await page.wait_for_load_state("networkidle")


async def _nav_to_namespaces(driver: PlaywrightDriver) -> None:
    """Navigate to the Namespaces list."""
    page = driver.page
    base = driver.config.base_url
    await page.goto(f"{base}/k8s/cluster/namespaces")
    await page.wait_for_load_state("networkidle")


async def _click_kebab_action(page, resource_name: str, action: str) -> None:
    """Click a kebab menu action on a resource row."""
    row = page.locator(f"tr:has-text('{resource_name}')")
    await row.locator("[data-test='kebab-button']").click()
    await page.locator(f"[data-test-action='{action}']").click()


async def _fill_yaml_editor(page, yaml_content: str) -> None:
    """Switch to YAML view and fill the editor."""
    # Click "YAML view" radio if present
    yaml_radio = page.locator("[data-test='yaml-view-input']")
    if await yaml_radio.is_visible():
        await yaml_radio.click()
    # The Monaco editor is tricky — use the textarea overlay
    editor = page.locator(".react-monaco-editor-container textarea")
    await editor.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.type(yaml_content)


# =============================================================================
# ArgoCD Instance Lifecycle
# =============================================================================


@action_impl("CreateArgoCD", Surface.WEB_UI)
async def create_argocd_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    ns: str,
) -> ActionResult:
    """Create an ArgoCD instance via the OpenShift Console.

    Navigates to: Installed Operators → GitOps → ArgoCD tab → Create
    """
    page = driver.page
    base = driver.config.base_url

    # Ensure namespace exists first
    await page.goto(f"{base}/k8s/cluster/namespaces")
    await page.wait_for_load_state("networkidle")

    # Check if namespace already exists, create if not
    await page.goto(f"{base}/k8s/cluster/namespaces/{ns}")
    response_ok = await page.locator("h1").first.is_visible()
    if not response_ok or "not found" in (await page.content()).lower():
        await page.goto(f"{base}/k8s/cluster/namespaces/~new")
        await page.wait_for_load_state("networkidle")
        await page.fill("[data-test='namespace-name']", ns)
        await page.click("[data-test='save-changes']")
        await page.wait_for_load_state("networkidle")

    # Navigate to the GitOps operator and create ArgoCD CR
    await page.goto(
        f"{base}/k8s/ns/{ns}/argoproj.io~v1beta1~ArgoCD/~new"
    )
    await page.wait_for_load_state("networkidle")

    yaml_content = (
        f"apiVersion: argoproj.io/v1beta1\n"
        f"kind: ArgoCD\n"
        f"metadata:\n"
        f"  name: {instance_name}\n"
        f"  namespace: {ns}\n"
        f"spec:\n"
        f"  server:\n"
        f"    route:\n"
        f"      enabled: true\n"
    )
    await _fill_yaml_editor(page, yaml_content)
    await page.click("[data-test='save-changes']")
    await page.wait_for_load_state("networkidle")

    # Wait for the instance to appear
    await page.goto(f"{base}/k8s/ns/{ns}/argoproj.io~v1beta1~ArgoCD/{instance_name}")
    await page.wait_for_load_state("networkidle")

    # Verify via screenshot
    screenshot = await driver.screenshot(label=f"create-argocd-{instance_name}", action="CreateArgoCD")

    if driver.config.vision_enabled:
        return await driver.vision_verify(
            screenshot,
            f"The ArgoCD instance '{instance_name}' exists and its details page is showing",
        )

    return driver.ok()


@action_impl("DeleteArgoCD", Surface.WEB_UI)
async def delete_argocd_ui(
    driver: PlaywrightDriver,
    instance_name: str,
) -> ActionResult:
    """Delete an ArgoCD instance via the OpenShift Console.

    Navigates to the ArgoCD instance page and uses the Actions → Delete menu.
    """
    page = driver.page
    base = driver.config.base_url

    # Find which namespace the ArgoCD lives in — check openshift-gitops first
    for ns_candidate in ["openshift-gitops"]:
        await page.goto(
            f"{base}/k8s/ns/{ns_candidate}/argoproj.io~v1beta1~ArgoCD/{instance_name}"
        )
        await page.wait_for_load_state("networkidle")
        if "not found" not in (await page.content()).lower():
            break

    # Click Actions → Delete ArgoCD
    await page.click("[data-test-id='actions-menu-button']")
    await page.click("[data-test-action='Delete ArgoCD']")

    # Confirm deletion dialog
    confirm_input = page.locator("[data-test='confirm-action-input']")
    if await confirm_input.is_visible():
        await confirm_input.fill(instance_name)
    await page.click("[data-test='confirm-action']")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


# =============================================================================
# Namespace Management
# =============================================================================


@action_impl("LabelNamespaceForManagement", Surface.WEB_UI)
async def label_namespace_ui(
    driver: PlaywrightDriver,
    ns_name: str,
    argocd_name: str,
) -> ActionResult:
    """Label a namespace with managed-by via OpenShift Console.

    Navigates to: Namespace detail → Edit Labels
    """
    page = driver.page
    base = driver.config.base_url

    # Ensure namespace exists
    await page.goto(f"{base}/k8s/cluster/namespaces/{ns_name}")
    await page.wait_for_load_state("networkidle")

    if "not found" in (await page.content()).lower():
        await page.goto(f"{base}/k8s/cluster/namespaces/~new")
        await page.wait_for_load_state("networkidle")
        await page.fill("[data-test='namespace-name']", ns_name)
        await page.click("[data-test='save-changes']")
        await page.wait_for_load_state("networkidle")
        await page.goto(f"{base}/k8s/cluster/namespaces/{ns_name}")
        await page.wait_for_load_state("networkidle")

    # Edit labels
    await page.click("[data-test-id='actions-menu-button']")
    await page.click("[data-test-action='Edit labels']")
    await page.wait_for_selector("[data-test='label-editor']")

    label_input = page.locator("[data-test='label-editor'] input")
    await label_input.fill(f"argocd.argoproj.io/managed-by={argocd_name}")
    await label_input.press("Enter")
    await page.click("[data-test='save-changes']")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("RemoveNamespaceLabel", Surface.WEB_UI)
async def remove_namespace_label_ui(
    driver: PlaywrightDriver,
    ns_name: str,
) -> ActionResult:
    """Remove the managed-by label from a namespace via OpenShift Console."""
    page = driver.page
    base = driver.config.base_url

    await page.goto(f"{base}/k8s/cluster/namespaces/{ns_name}")
    await page.wait_for_load_state("networkidle")

    # Edit labels
    await page.click("[data-test-id='actions-menu-button']")
    await page.click("[data-test-action='Edit labels']")
    await page.wait_for_selector("[data-test='label-editor']")

    # Find and remove the managed-by label chip
    label_chip = page.locator(
        "[data-test='label-editor'] .pf-v5-c-label:has-text('argocd.argoproj.io/managed-by')"
    )
    if await label_chip.is_visible():
        await label_chip.locator("button[aria-label='close']").click()

    await page.click("[data-test='save-changes']")
    await page.wait_for_load_state("networkidle")

    return driver.ok()
