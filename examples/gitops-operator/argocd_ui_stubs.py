"""UI stubs for ArgoCD instance-level actions via the ArgoCD web UI.

These stubs automate the ArgoCD web console using Playwright to perform
the same operations as the CLI stubs in argocd_stubs.py. They cover
instance configuration, AppProject management, and Application lifecycle.

Some actions (ConfigureHA, ScaleArgoCD, ConfigureSSO, ConfigureRBAC,
ToggleNotifications, ToggleAdminUser) operate on the ArgoCD CR via the
OpenShift Console since the ArgoCD UI doesn't expose these settings.
The remaining actions use the ArgoCD UI directly.

When running as a sub-model, `instance_name` and `namespace` are injected
by the framework from the parent's param_mapping.

Surface config in spectral.toml:

    [sub_models.argocd.surfaces.ui]
    stubs = "argocd_ui_stubs.py"
    url = "https://openshift-gitops-server-openshift-gitops.apps.example.com"
    console_url = "https://console-openshift-console.apps.example.com"
"""

import json

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver import PlaywrightDriver, action_impl, observe_impl


# =============================================================================
# Helpers — ArgoCD UI navigation
# =============================================================================


async def _nav_to_apps(driver: PlaywrightDriver) -> None:
    """Navigate to the ArgoCD Applications list."""
    page = driver.page
    await page.goto(f"{driver.config.base_url}/applications")
    await page.wait_for_load_state("networkidle")


async def _nav_to_app(driver: PlaywrightDriver, app_name: str, namespace: str) -> None:
    """Navigate to a specific application's detail page."""
    page = driver.page
    await page.goto(
        f"{driver.config.base_url}/applications/{namespace}/{app_name}"
    )
    await page.wait_for_load_state("networkidle")


async def _nav_to_settings(driver: PlaywrightDriver) -> None:
    """Navigate to ArgoCD Settings."""
    page = driver.page
    await page.goto(f"{driver.config.base_url}/settings")
    await page.wait_for_load_state("networkidle")


async def _nav_to_projects(driver: PlaywrightDriver) -> None:
    """Navigate to ArgoCD Settings → Projects."""
    page = driver.page
    await page.goto(f"{driver.config.base_url}/settings/projects")
    await page.wait_for_load_state("networkidle")


async def _fill_yaml_editor(page, yaml_content: str) -> None:
    """Fill a Monaco YAML editor via keyboard shortcuts."""
    editor = page.locator(".react-monaco-editor-container textarea, .monaco-editor textarea")
    await editor.click()
    await page.keyboard.press("Control+A")
    await page.keyboard.type(yaml_content)


def _console_url(driver: PlaywrightDriver) -> str:
    """Get the OpenShift Console URL from surface params."""
    return driver.config.params.get("console_url", "")


# =============================================================================
# Instance Configuration (via OpenShift Console — CR editing)
# =============================================================================


@action_impl("ConfigureHA", Surface.WEB_UI)
async def configure_ha_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    namespace: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable HA via the OpenShift Console ArgoCD CR editor."""
    page = driver.page
    console = _console_url(driver)
    if not console:
        return driver.fail("console_url not configured in surface params")

    await page.goto(
        f"{console}/k8s/ns/{namespace}/argoproj.io~v1beta1~ArgoCD/{instance_name}/yaml"
    )
    await page.wait_for_load_state("networkidle")

    # Use the YAML editor to patch HA
    screenshot = await driver.screenshot(label=f"ha-before-{instance_name}", action="ConfigureHA")

    # Click "Save" after editing — for now, use the form-based approach
    # Navigate to the details and patch via the Actions menu
    await page.goto(
        f"{console}/k8s/ns/{namespace}/argoproj.io~v1beta1~ArgoCD/{instance_name}"
    )
    await page.wait_for_load_state("networkidle")

    await page.click("[data-test-id='actions-menu-button']")
    await page.click("[data-test-action='Edit ArgoCD']")
    await page.wait_for_load_state("networkidle")

    # Switch to YAML view and modify
    patch = (
        f"apiVersion: argoproj.io/v1beta1\n"
        f"kind: ArgoCD\n"
        f"metadata:\n"
        f"  name: {instance_name}\n"
        f"  namespace: {namespace}\n"
        f"spec:\n"
        f"  ha:\n"
        f"    enabled: {str(enabled).lower()}\n"
    )
    await _fill_yaml_editor(page, patch)
    await page.click("[data-test='save-changes']")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("ScaleArgoCD", Surface.WEB_UI)
async def scale_argocd_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    namespace: str,
    component: str,
    replicas: int,
) -> ActionResult:
    """Scale server or repo-server replicas via OpenShift Console CR edit."""
    page = driver.page
    console = _console_url(driver)
    if not console:
        return driver.fail("console_url not configured")

    path_map = {"server_replicas": "server", "repo_replicas": "repo"}
    component_key = path_map.get(component, component)

    await page.goto(
        f"{console}/k8s/ns/{namespace}/argoproj.io~v1beta1~ArgoCD/{instance_name}"
    )
    await page.wait_for_load_state("networkidle")

    await page.click("[data-test-id='actions-menu-button']")
    await page.click("[data-test-action='Edit ArgoCD']")
    await page.wait_for_load_state("networkidle")

    patch = (
        f"apiVersion: argoproj.io/v1beta1\n"
        f"kind: ArgoCD\n"
        f"metadata:\n"
        f"  name: {instance_name}\n"
        f"  namespace: {namespace}\n"
        f"spec:\n"
        f"  {component_key}:\n"
        f"    replicas: {replicas}\n"
    )
    await _fill_yaml_editor(page, patch)
    await page.click("[data-test='save-changes']")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("ConfigureSSO", Surface.WEB_UI)
async def configure_sso_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    namespace: str,
    provider: str | None,
) -> ActionResult:
    """Configure SSO provider via OpenShift Console CR edit."""
    page = driver.page
    console = _console_url(driver)
    if not console:
        return driver.fail("console_url not configured")

    await page.goto(
        f"{console}/k8s/ns/{namespace}/argoproj.io~v1beta1~ArgoCD/{instance_name}"
    )
    await page.wait_for_load_state("networkidle")
    await page.click("[data-test-id='actions-menu-button']")
    await page.click("[data-test-action='Edit ArgoCD']")
    await page.wait_for_load_state("networkidle")

    if provider is None:
        sso_yaml = "  sso: null"
    elif provider == "dex":
        sso_yaml = (
            "  sso:\n"
            "    dex:\n"
            "      openShiftOAuth: true\n"
            "    provider: dex"
        )
    elif provider == "keycloak":
        sso_yaml = "  sso:\n    provider: keycloak"
    else:
        return driver.fail(f"Unknown provider: {provider}")

    patch = (
        f"apiVersion: argoproj.io/v1beta1\n"
        f"kind: ArgoCD\n"
        f"metadata:\n"
        f"  name: {instance_name}\n"
        f"  namespace: {namespace}\n"
        f"spec:\n"
        f"{sso_yaml}\n"
    )
    await _fill_yaml_editor(page, patch)
    await page.click("[data-test='save-changes']")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("ConfigureRBAC", Surface.WEB_UI)
async def configure_rbac_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    namespace: str,
    policy: str,
    default_role: str,
) -> ActionResult:
    """Set RBAC policy via OpenShift Console CR edit."""
    page = driver.page
    console = _console_url(driver)
    if not console:
        return driver.fail("console_url not configured")

    await page.goto(
        f"{console}/k8s/ns/{namespace}/argoproj.io~v1beta1~ArgoCD/{instance_name}"
    )
    await page.wait_for_load_state("networkidle")
    await page.click("[data-test-id='actions-menu-button']")
    await page.click("[data-test-action='Edit ArgoCD']")
    await page.wait_for_load_state("networkidle")

    patch = (
        f"apiVersion: argoproj.io/v1beta1\n"
        f"kind: ArgoCD\n"
        f"metadata:\n"
        f"  name: {instance_name}\n"
        f"  namespace: {namespace}\n"
        f"spec:\n"
        f"  rbac:\n"
        f"    policy: {policy}\n"
        f"    defaultPolicy: {default_role}\n"
    )
    await _fill_yaml_editor(page, patch)
    await page.click("[data-test='save-changes']")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("ToggleNotifications", Surface.WEB_UI)
async def toggle_notifications_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    namespace: str,
    enabled: bool,
) -> ActionResult:
    """Enable or disable notifications via OpenShift Console CR edit."""
    page = driver.page
    console = _console_url(driver)
    if not console:
        return driver.fail("console_url not configured")

    await page.goto(
        f"{console}/k8s/ns/{namespace}/argoproj.io~v1beta1~ArgoCD/{instance_name}"
    )
    await page.wait_for_load_state("networkidle")
    await page.click("[data-test-id='actions-menu-button']")
    await page.click("[data-test-action='Edit ArgoCD']")
    await page.wait_for_load_state("networkidle")

    patch = (
        f"apiVersion: argoproj.io/v1beta1\n"
        f"kind: ArgoCD\n"
        f"metadata:\n"
        f"  name: {instance_name}\n"
        f"  namespace: {namespace}\n"
        f"spec:\n"
        f"  notifications:\n"
        f"    enabled: {str(enabled).lower()}\n"
    )
    await _fill_yaml_editor(page, patch)
    await page.click("[data-test='save-changes']")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("ToggleAdminUser", Surface.WEB_UI)
async def toggle_admin_user_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    namespace: str,
    disabled: bool,
) -> ActionResult:
    """Enable or disable built-in admin user via OpenShift Console CR edit."""
    page = driver.page
    console = _console_url(driver)
    if not console:
        return driver.fail("console_url not configured")

    await page.goto(
        f"{console}/k8s/ns/{namespace}/argoproj.io~v1beta1~ArgoCD/{instance_name}"
    )
    await page.wait_for_load_state("networkidle")
    await page.click("[data-test-id='actions-menu-button']")
    await page.click("[data-test-action='Edit ArgoCD']")
    await page.wait_for_load_state("networkidle")

    patch = (
        f"apiVersion: argoproj.io/v1beta1\n"
        f"kind: ArgoCD\n"
        f"metadata:\n"
        f"  name: {instance_name}\n"
        f"  namespace: {namespace}\n"
        f"spec:\n"
        f"  disableAdmin: {str(disabled).lower()}\n"
    )
    await _fill_yaml_editor(page, patch)
    await page.click("[data-test='save-changes']")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


# =============================================================================
# AppProject Management (via ArgoCD UI)
# =============================================================================


@action_impl("CreateAppProject", Surface.WEB_UI)
async def create_app_project_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    namespace: str,
    project_name: str,
) -> ActionResult:
    """Create an AppProject via the ArgoCD Settings → Projects UI."""
    page = driver.page
    await _nav_to_projects(driver)

    # Click "New Project" button
    await page.click("button:has-text('New Project'), .projects-list__new-button")
    await page.wait_for_selector("[data-test='project-create-panel'], .sliding-panel")

    # Fill project name
    name_input = page.locator("input[name='project-name'], input[placeholder*='project']").first
    await name_input.fill(project_name)

    # Submit
    await page.click("button:has-text('Create')")
    await page.wait_for_load_state("networkidle")

    # Verify project was created
    screenshot = await driver.screenshot(
        label=f"create-project-{project_name}", action="CreateAppProject",
    )

    if driver.config.vision_enabled:
        return await driver.vision_verify(
            screenshot,
            f"The project '{project_name}' appears in the ArgoCD projects list or its detail page is shown",
        )

    return driver.ok()


@action_impl("RestrictProjectSources", Surface.WEB_UI)
async def restrict_project_sources_ui(
    driver: PlaywrightDriver,
    namespace: str,
    project_name: str,
    repos: list[str],
) -> ActionResult:
    """Restrict AppProject source repos via ArgoCD project settings."""
    page = driver.page
    await page.goto(f"{driver.config.base_url}/settings/projects/{project_name}")
    await page.wait_for_load_state("networkidle")

    # Click "Edit" on Source Repositories section
    await page.click("[data-test='source-repos-edit'], button:has-text('Edit'):near(:has-text('Source'))")
    await page.wait_for_load_state("networkidle")

    # Clear existing and add new repos
    # This typically uses a chip-input pattern
    for repo in repos:
        repo_input = page.locator("input[placeholder*='repo'], input[name*='source']").first
        await repo_input.fill(repo)
        await repo_input.press("Enter")

    await page.click("button:has-text('Save')")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("RestrictProjectDestinations", Surface.WEB_UI)
async def restrict_project_destinations_ui(
    driver: PlaywrightDriver,
    namespace: str,
    project_name: str,
    destinations: list[str],
) -> ActionResult:
    """Restrict AppProject destinations via ArgoCD project settings."""
    page = driver.page
    await page.goto(f"{driver.config.base_url}/settings/projects/{project_name}")
    await page.wait_for_load_state("networkidle")

    await page.click("[data-test='destinations-edit'], button:has-text('Edit'):near(:has-text('Destination'))")
    await page.wait_for_load_state("networkidle")

    for dest_ns in destinations:
        ns_input = page.locator("input[placeholder*='namespace'], input[name*='dest']").first
        await ns_input.fill(dest_ns)
        server_input = page.locator("input[placeholder*='server'], input[name*='server']").first
        await server_input.fill("*")
        await page.click("button:has-text('Add')")

    await page.click("button:has-text('Save')")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("DeleteAppProject", Surface.WEB_UI)
async def delete_app_project_ui(
    driver: PlaywrightDriver,
    namespace: str,
    project_name: str,
) -> ActionResult:
    """Delete an AppProject via the ArgoCD UI."""
    page = driver.page
    await _nav_to_projects(driver)

    # Find and click the project's delete button
    project_row = page.locator(f".argo-table-list__row:has-text('{project_name}')")
    await project_row.locator("button[aria-label='delete'], .fa-trash").click()

    # Confirm deletion
    confirm = page.locator("input[name='confirm'], input[placeholder*='name']")
    if await confirm.is_visible():
        await confirm.fill(project_name)
    await page.click("button:has-text('OK'), button:has-text('Delete')")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


# =============================================================================
# Application Lifecycle (via ArgoCD UI)
# =============================================================================


@action_impl("CreateApplication", Surface.WEB_UI)
async def create_application_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    namespace: str,
    app_name: str,
    project: str,
    repo: str,
    dest_ns: str,
) -> ActionResult:
    """Create an Argo CD Application via the ArgoCD UI.

    Navigates to: Applications → + New App → fill form → Create
    """
    page = driver.page
    await _nav_to_apps(driver)

    # Click "New App"
    await page.click("button:has-text('New App')")
    await page.wait_for_selector(".sliding-panel, [data-test='new-app-panel']")

    # Fill application form
    await page.fill("input[name='app-name'], input[qe-id='application-create-field-app-name']", app_name)

    # Select project
    project_select = page.locator("[qe-id='application-create-field-project'], select[name='project']")
    await project_select.select_option(project)

    # Source — Repository URL
    await page.fill(
        "input[name='repo-url'], input[qe-id='application-create-field-repository-url']",
        repo,
    )

    # Source — Path
    path_input = page.locator("input[name='path'], input[qe-id='application-create-field-path']")
    await path_input.fill(".")

    # Destination — Cluster URL
    cluster_input = page.locator(
        "input[name='dest-server'], input[qe-id='application-create-field-cluster-url']"
    )
    await cluster_input.fill("https://kubernetes.default.svc")

    # Destination — Namespace
    dest_ns_input = page.locator(
        "input[name='dest-namespace'], input[qe-id='application-create-field-namespace']"
    )
    await dest_ns_input.fill(dest_ns)

    # Click Create
    await page.click("button:has-text('Create')")
    await page.wait_for_load_state("networkidle")

    # Verify app appears
    screenshot = await driver.screenshot(
        label=f"create-app-{app_name}", action="CreateApplication",
    )

    if driver.config.vision_enabled:
        return await driver.vision_verify(
            screenshot,
            f"The application '{app_name}' is visible in the ArgoCD applications list or detail view",
        )

    return driver.ok()


@action_impl("SyncApplication", Surface.WEB_UI)
async def sync_application_ui(
    driver: PlaywrightDriver,
    namespace: str,
    app_name: str,
) -> ActionResult:
    """Trigger a sync via the ArgoCD UI Sync button."""
    page = driver.page
    await _nav_to_app(driver, app_name, namespace)

    # Click Sync button
    await page.click("button:has-text('Sync')")
    await page.wait_for_selector(".sliding-panel, [data-test='sync-panel']")

    # Click Synchronize in the sync panel
    await page.click("button:has-text('Synchronize')")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("EnableAutoSync", Surface.WEB_UI)
async def enable_auto_sync_ui(
    driver: PlaywrightDriver,
    namespace: str,
    app_name: str,
    prune: bool,
    self_heal: bool,
) -> ActionResult:
    """Enable automated sync policy via the ArgoCD UI app details."""
    page = driver.page
    await _nav_to_app(driver, app_name, namespace)

    # Navigate to App Details
    await page.click("button:has-text('App Details'), a:has-text('Details')")
    await page.wait_for_load_state("networkidle")

    # Find Sync Policy section and click Enable Auto-Sync
    await page.click("button:has-text('Enable Auto-Sync')")

    # Confirm in dialog
    await page.click("button:has-text('OK'), button:has-text('Confirm')")
    await page.wait_for_load_state("networkidle")

    # Toggle prune and self-heal if needed
    if prune:
        prune_toggle = page.locator("input[name='prune'], [data-test='prune-toggle']")
        if not await prune_toggle.is_checked():
            await prune_toggle.click()

    if self_heal:
        heal_toggle = page.locator("input[name='self-heal'], [data-test='self-heal-toggle']")
        if not await heal_toggle.is_checked():
            await heal_toggle.click()

    return driver.ok()


@action_impl("DisableAutoSync", Surface.WEB_UI)
async def disable_auto_sync_ui(
    driver: PlaywrightDriver,
    namespace: str,
    app_name: str,
) -> ActionResult:
    """Disable automated sync via the ArgoCD UI app details."""
    page = driver.page
    await _nav_to_app(driver, app_name, namespace)

    await page.click("button:has-text('App Details'), a:has-text('Details')")
    await page.wait_for_load_state("networkidle")

    await page.click("button:has-text('Disable Auto-Sync')")
    # Confirm
    await page.click("button:has-text('OK'), button:has-text('Confirm')")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


@action_impl("DeleteApplication", Surface.WEB_UI)
async def delete_application_ui(
    driver: PlaywrightDriver,
    namespace: str,
    app_name: str,
) -> ActionResult:
    """Delete an Application via the ArgoCD UI."""
    page = driver.page
    await _nav_to_app(driver, app_name, namespace)

    # Click Delete button
    await page.click("button:has-text('Delete')")
    await page.wait_for_selector(".popup-overlay, [data-test='delete-dialog']")

    # Type app name to confirm
    confirm_input = page.locator("input[name='confirm'], input[placeholder*='name']")
    await confirm_input.fill(app_name)

    # Click OK
    await page.click("button:has-text('OK')")
    await page.wait_for_load_state("networkidle")

    return driver.ok()


# =============================================================================
# Observer — queries ArgoCD UI state for comparison with model
# =============================================================================


@observe_impl("argocd", Surface.WEB_UI)
async def observe_argocd_ui(
    driver: PlaywrightDriver,
    instance_name: str,
    namespace: str,
) -> dict:
    """Observe ArgoCD state by screenshotting the UI and using vision.

    Falls back to empty dict if vision is not enabled — the CLI observer
    will be used as the primary data source in that case.
    """
    if not driver.config.vision_enabled:
        return {}

    page = driver.page
    await _nav_to_apps(driver)

    screenshot = await driver.screenshot(
        label=f"observe-{instance_name}", action="observe",
    )

    result = await driver.vision_query(
        screenshot,
        "Look at this ArgoCD applications list screenshot. "
        "For each visible application, report its sync status and health status. "
        "Return JSON: {\"apps\": {\"app_name\": {\"sync\": \"...\", \"health\": \"...\"}}}",
    )

    if isinstance(result, dict):
        return result
    return {}
