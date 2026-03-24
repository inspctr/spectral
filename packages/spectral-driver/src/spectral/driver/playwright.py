"""Playwright-based browser driver with LLM vision verification.

Drives web UIs via Playwright's async API and optionally uses Claude's
vision capabilities to verify UI state from screenshots.

Requires the 'ui' extra: pip install spectral-driver[ui]

Usage in stubs:

    from spectral.driver import PlaywrightDriver, action_impl, Surface

    @action_impl("CreateApplication", Surface.WEB_UI)
    async def create_app_ui(driver: PlaywrightDriver, app_name: str) -> ActionResult:
        page = driver.page
        await page.goto(f"{driver.config.base_url}/applications")
        await page.click("text=New App")
        await page.fill("#app-name", app_name)
        await page.click("text=Create")
        await page.wait_for_selector(f"text={app_name}")
        return driver.ok()

    @observe_impl("argocd", Surface.WEB_UI)
    async def observe_argocd_ui(driver: PlaywrightDriver, instance_name: str) -> dict:
        screenshot = await driver.screenshot()
        result = await driver.vision_query(
            screenshot,
            "What is the sync status and health of each application visible? "
            "Return JSON: {app_name: {sync_status: ..., health: ...}}"
        )
        return result
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field
from typing import Any

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver.base import DriverConfig, ObservedState


@dataclass
class ScreenshotRecord:
    """Record of a screenshot taken during a test run."""

    label: str
    timestamp: float
    png_bytes: bytes
    action: str | None = None
    url: str | None = None

    @property
    def base64(self) -> str:
        return base64.b64encode(self.png_bytes).decode()


@dataclass
class PlaywrightConfig(DriverConfig):
    """Configuration for the Playwright browser driver."""

    base_url: str = ""
    browser_type: str = "chromium"
    headless: bool = True
    slow_mo: int = 0
    viewport_width: int = 1280
    viewport_height: int = 720
    ignore_https_errors: bool = True

    # Login configuration
    login_url: str | None = None
    login_user: str | None = None
    login_password: str | None = None
    login_user_selector: str = "#inputUsername"
    login_password_selector: str = "#inputPassword"
    login_submit_selector: str = "button[type='submit']"

    # Vision / LLM configuration
    vision_model: str = "claude-sonnet-4-20250514"
    vision_api_key: str | None = None
    vision_enabled: bool = False
    vision_max_tokens: int = 1024

    @classmethod
    def from_surface_params(cls, params: dict[str, Any]) -> PlaywrightConfig:
        return cls(
            base_url=params.get("base_url", params.get("url", "")),
            browser_type=params.get("browser", params.get("browser_type", "chromium")),
            headless=params.get("headless", True),
            slow_mo=params.get("slow_mo", 0),
            viewport_width=params.get("viewport_width", 1280),
            viewport_height=params.get("viewport_height", 720),
            ignore_https_errors=params.get("ignore_https_errors", True),
            login_url=params.get("login_url"),
            login_user=params.get("login_user"),
            login_password=params.get("login_password"),
            login_user_selector=params.get("login_user_selector", "#inputUsername"),
            login_password_selector=params.get("login_password_selector", "#inputPassword"),
            login_submit_selector=params.get("login_submit_selector", "button[type='submit']"),
            vision_model=params.get("vision_model", "claude-sonnet-4-20250514"),
            vision_api_key=params.get("vision_api_key"),
            vision_enabled=params.get("vision_enabled", False),
            vision_max_tokens=params.get("vision_max_tokens", 1024),
            timeout=params.get("timeout", 60),
            params=params,
        )


class PlaywrightDriver:
    """Drives a system via browser automation with optional LLM vision.

    Manages browser lifecycle, captures screenshots, and can use Claude's
    vision API to verify UI state. All screenshots are recorded for
    post-run inspection, mirroring KubectlDriver's command log.
    """

    def __init__(self, config: PlaywrightConfig | None = None) -> None:
        self.config = config or PlaywrightConfig()
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._screenshot_log: list[ScreenshotRecord] = []
        self._vision_client: Any = None

    @property
    def page(self) -> Any:
        """The current browser page. Raises if not set up."""
        if self._page is None:
            raise RuntimeError("PlaywrightDriver not set up — call setup() first")
        return self._page

    @property
    def screenshot_log(self) -> list[ScreenshotRecord]:
        return list(self._screenshot_log)

    def clear_screenshot_log(self) -> None:
        self._screenshot_log.clear()

    async def setup(self) -> None:
        """Launch browser and create page. Log in if configured."""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            raise ImportError(
                "Playwright is required for WEB_UI surface. "
                "Install with: pip install spectral-driver[ui] && playwright install"
            )

        self._playwright = await async_playwright().start()

        launcher = getattr(self._playwright, self.config.browser_type)
        self._browser = await launcher.launch(
            headless=self.config.headless,
            slow_mo=self.config.slow_mo,
        )
        self._context = await self._browser.new_context(
            viewport={
                "width": self.config.viewport_width,
                "height": self.config.viewport_height,
            },
            ignore_https_errors=self.config.ignore_https_errors,
        )
        self._page = await self._context.new_page()

        # Login if configured
        if self.config.login_url and self.config.login_user:
            await self._login()

        # Navigate to base URL if set
        if self.config.base_url:
            await self._page.goto(self.config.base_url)

    async def _login(self) -> None:
        """Perform login via form submission."""
        page = self._page
        url = self.config.login_url or self.config.base_url
        if not url:
            return

        await page.goto(url)
        await page.wait_for_load_state("networkidle")

        await page.fill(self.config.login_user_selector, self.config.login_user or "")
        await page.fill(self.config.login_password_selector, self.config.login_password or "")
        await page.click(self.config.login_submit_selector)
        await page.wait_for_load_state("networkidle")

    async def teardown(self) -> None:
        """Close browser and clean up."""
        if self._context:
            await self._context.close()
            self._context = None
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None
        self._page = None

    async def execute(self, action: str, **params: Any) -> ActionResult:
        """Execute a named action. Delegates to registered implementations."""
        raise NotImplementedError(
            "PlaywrightDriver.execute() should not be called directly. "
            "Use the DriverRegistry to look up action implementations."
        )

    async def observe(self, resource: str) -> ObservedState:
        """Take a screenshot and return it as observed state."""
        png = await self.screenshot(label=f"observe:{resource}")
        return ObservedState(
            data={"screenshot_base64": base64.b64encode(png).decode()},
            timestamp=time.time(),
            surface=Surface.WEB_UI,
        )

    async def screenshot(
        self,
        label: str = "",
        full_page: bool = False,
        selector: str | None = None,
        action: str | None = None,
    ) -> bytes:
        """Capture a screenshot and record it.

        Args:
            label: Human-readable label for the screenshot.
            full_page: Capture the full scrollable page.
            selector: CSS selector to screenshot a specific element.
            action: Action name this screenshot is associated with.

        Returns:
            PNG bytes.
        """
        page = self.page

        if selector:
            element = page.locator(selector)
            png = await element.screenshot()
        else:
            png = await page.screenshot(full_page=full_page)

        self._screenshot_log.append(ScreenshotRecord(
            label=label or f"screenshot-{len(self._screenshot_log)}",
            timestamp=time.time(),
            png_bytes=png,
            action=action,
            url=page.url,
        ))
        return png

    async def vision_query(
        self,
        screenshot: bytes,
        prompt: str,
        parse_json: bool = True,
    ) -> Any:
        """Send a screenshot to Claude's vision API and get a response.

        Args:
            screenshot: PNG bytes to analyze.
            prompt: Question to ask about the screenshot.
            parse_json: If True, attempt to parse the response as JSON.

        Returns:
            Parsed JSON dict/list if parse_json=True and response is valid JSON,
            otherwise the raw text response.
        """
        client = self._get_vision_client()
        if client is None:
            raise RuntimeError(
                "Vision not configured. Set vision_enabled=true and "
                "vision_api_key in surface config, or set ANTHROPIC_API_KEY."
            )

        b64 = base64.b64encode(screenshot).decode()

        response = client.messages.create(
            model=self.config.vision_model,
            max_tokens=self.config.vision_max_tokens,
            messages=[{
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": b64,
                        },
                    },
                    {
                        "type": "text",
                        "text": prompt,
                    },
                ],
            }],
        )

        text = response.content[0].text

        if parse_json:
            # Try to extract JSON from the response
            return _extract_json(text)
        return text

    async def vision_verify(
        self,
        screenshot: bytes,
        assertion: str,
    ) -> ActionResult:
        """Verify a visual assertion against a screenshot.

        Args:
            screenshot: PNG bytes to verify.
            assertion: Natural language assertion (e.g. "The app 'web' shows Healthy status").

        Returns:
            ActionResult with success=True if the assertion holds.
        """
        prompt = (
            f"Look at this screenshot and determine if the following assertion is true or false.\n\n"
            f"Assertion: {assertion}\n\n"
            f"Respond with exactly one JSON object: "
            f'{{"result": true/false, "reason": "brief explanation"}}'
        )

        result = await self.vision_query(screenshot, prompt, parse_json=True)

        if isinstance(result, dict):
            return ActionResult(
                success=bool(result.get("result", False)),
                surface=Surface.WEB_UI,
                response_data=result,
                error=result.get("reason") if not result.get("result") else None,
            )

        # Fallback if JSON parsing failed
        return ActionResult(
            success=False,
            surface=Surface.WEB_UI,
            error=f"Vision verification returned non-JSON: {result}",
        )

    def ok(self, **data: Any) -> ActionResult:
        """Shorthand for a successful ActionResult."""
        return ActionResult(
            success=True,
            surface=Surface.WEB_UI,
            response_data=data or None,
        )

    def fail(self, error: str, **data: Any) -> ActionResult:
        """Shorthand for a failed ActionResult."""
        return ActionResult(
            success=False,
            surface=Surface.WEB_UI,
            error=error,
            response_data=data or None,
        )

    def _get_vision_client(self) -> Any:
        """Lazily create the Anthropic client for vision queries."""
        if self._vision_client is not None:
            return self._vision_client

        if not self.config.vision_enabled:
            return None

        import os

        api_key = self.config.vision_api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            return None

        try:
            import anthropic
            self._vision_client = anthropic.Anthropic(api_key=api_key)
            return self._vision_client
        except ImportError:
            raise ImportError(
                "anthropic package required for vision verification. "
                "Install with: pip install anthropic"
            )


def _extract_json(text: str) -> Any:
    """Try to extract JSON from LLM response text.

    Handles responses that wrap JSON in markdown code blocks.
    """
    # Try direct parse first
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Try extracting from ```json ... ``` blocks
    import re
    match = re.search(r"```(?:json)?\s*\n?(.*?)\n?\s*```", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass

    # Try finding first { ... } or [ ... ]
    for start, end in [("{", "}"), ("[", "]")]:
        idx = text.find(start)
        if idx >= 0:
            ridx = text.rfind(end)
            if ridx > idx:
                try:
                    return json.loads(text[idx:ridx + 1])
                except json.JSONDecodeError:
                    pass

    return text
