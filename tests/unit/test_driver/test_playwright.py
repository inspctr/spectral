"""Tests for the PlaywrightDriver.

These tests mock Playwright and Anthropic to avoid needing a real browser or API key.
"""

import asyncio
import base64
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from spectral.core.results import ActionResult
from spectral.core.types import Surface
from spectral.driver.playwright import (
    PlaywrightConfig,
    PlaywrightDriver,
    ScreenshotRecord,
    _extract_json,
)


def _run(coro):
    """Run an async coroutine synchronously."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class TestPlaywrightConfig:
    def test_defaults(self) -> None:
        config = PlaywrightConfig()
        assert config.base_url == ""
        assert config.browser_type == "chromium"
        assert config.headless is True
        assert config.slow_mo == 0
        assert config.viewport_width == 1280
        assert config.viewport_height == 720
        assert config.vision_enabled is False
        assert config.timeout == 60

    def test_from_surface_params(self) -> None:
        params = {
            "url": "https://console.example.com",
            "browser": "firefox",
            "headless": False,
            "slow_mo": 100,
            "vision_enabled": True,
            "vision_api_key": "sk-test",
            "timeout": 30,
            "login_url": "https://console.example.com/login",
            "login_user": "admin",
            "login_password": "secret",
        }
        config = PlaywrightConfig.from_surface_params(params)
        assert config.base_url == "https://console.example.com"
        assert config.browser_type == "firefox"
        assert config.headless is False
        assert config.slow_mo == 100
        assert config.vision_enabled is True
        assert config.vision_api_key == "sk-test"
        assert config.timeout == 30
        assert config.login_url == "https://console.example.com/login"
        assert config.login_user == "admin"

    def test_from_surface_params_base_url_key(self) -> None:
        config = PlaywrightConfig.from_surface_params({"base_url": "https://argocd.local"})
        assert config.base_url == "https://argocd.local"

    def test_from_surface_params_defaults(self) -> None:
        config = PlaywrightConfig.from_surface_params({})
        assert config.base_url == ""
        assert config.browser_type == "chromium"
        assert config.headless is True


class TestScreenshotRecord:
    def test_base64_encoding(self) -> None:
        png = b"\x89PNG\r\n\x1a\nfakedata"
        record = ScreenshotRecord(
            label="test",
            timestamp=1000.0,
            png_bytes=png,
        )
        assert record.base64 == base64.b64encode(png).decode()

    def test_fields(self) -> None:
        record = ScreenshotRecord(
            label="after-click",
            timestamp=1234.5,
            png_bytes=b"png",
            action="CreateApp",
            url="https://example.com/apps",
        )
        assert record.label == "after-click"
        assert record.action == "CreateApp"
        assert record.url == "https://example.com/apps"


class TestExtractJson:
    def test_plain_json(self) -> None:
        assert _extract_json('{"a": 1}') == {"a": 1}

    def test_json_in_code_block(self) -> None:
        text = 'Here is the result:\n```json\n{"status": "ok"}\n```'
        assert _extract_json(text) == {"status": "ok"}

    def test_json_in_bare_code_block(self) -> None:
        text = '```\n[1, 2, 3]\n```'
        assert _extract_json(text) == [1, 2, 3]

    def test_json_embedded_in_text(self) -> None:
        text = 'The result is {"result": true, "reason": "visible"} as shown.'
        assert _extract_json(text) == {"result": True, "reason": "visible"}

    def test_non_json_returns_text(self) -> None:
        text = "No JSON here at all."
        assert _extract_json(text) == text

    def test_json_array(self) -> None:
        assert _extract_json('[{"a": 1}, {"b": 2}]') == [{"a": 1}, {"b": 2}]


class TestPlaywrightDriverHelpers:
    def test_ok(self) -> None:
        driver = PlaywrightDriver()
        result = driver.ok(app_name="web")
        assert result.success is True
        assert result.surface == Surface.WEB_UI
        assert result.response_data == {"app_name": "web"}

    def test_ok_no_data(self) -> None:
        result = PlaywrightDriver().ok()
        assert result.success is True
        assert result.response_data is None

    def test_fail(self) -> None:
        driver = PlaywrightDriver()
        result = driver.fail("element not found", selector="#btn")
        assert result.success is False
        assert result.error == "element not found"
        assert result.response_data == {"selector": "#btn"}

    def test_page_raises_before_setup(self) -> None:
        driver = PlaywrightDriver()
        with pytest.raises(RuntimeError, match="not set up"):
            _ = driver.page

    def test_screenshot_log_starts_empty(self) -> None:
        driver = PlaywrightDriver()
        assert driver.screenshot_log == []

    def test_clear_screenshot_log(self) -> None:
        driver = PlaywrightDriver()
        driver._screenshot_log.append(
            ScreenshotRecord(label="x", timestamp=0, png_bytes=b"")
        )
        assert len(driver.screenshot_log) == 1
        driver.clear_screenshot_log()
        assert len(driver.screenshot_log) == 0


def _make_mock_page():
    """Create a mock Playwright page."""
    page = AsyncMock()
    page.url = "https://console.example.com/apps"
    page.screenshot = AsyncMock(return_value=b"\x89PNGfake")
    page.locator = MagicMock()
    page.locator.return_value.screenshot = AsyncMock(return_value=b"\x89PNGelement")
    return page


def _make_driver_with_page():
    """Create a PlaywrightDriver with a pre-set mock page."""
    driver = PlaywrightDriver(PlaywrightConfig(base_url="https://console.example.com"))
    driver._page = _make_mock_page()
    return driver


class TestPlaywrightDriverScreenshot:
    def test_screenshot_records(self) -> None:
        driver = _make_driver_with_page()
        png = _run(driver.screenshot(label="test-shot", action="CreateApp"))
        assert png == b"\x89PNGfake"
        assert len(driver.screenshot_log) == 1

        record = driver.screenshot_log[0]
        assert record.label == "test-shot"
        assert record.action == "CreateApp"
        assert record.url == "https://console.example.com/apps"
        assert record.png_bytes == b"\x89PNGfake"

    def test_screenshot_full_page(self) -> None:
        driver = _make_driver_with_page()
        _run(driver.screenshot(full_page=True))
        driver._page.screenshot.assert_awaited_once_with(full_page=True)

    def test_screenshot_element(self) -> None:
        driver = _make_driver_with_page()
        png = _run(driver.screenshot(selector=".app-card"))
        driver._page.locator.assert_called_once_with(".app-card")
        assert png == b"\x89PNGelement"

    def test_multiple_screenshots_indexed(self) -> None:
        driver = _make_driver_with_page()
        _run(driver.screenshot())
        _run(driver.screenshot())
        assert len(driver.screenshot_log) == 2
        assert driver.screenshot_log[0].label == "screenshot-0"
        assert driver.screenshot_log[1].label == "screenshot-1"


class TestPlaywrightDriverObserve:
    def test_observe_returns_screenshot(self) -> None:
        driver = _make_driver_with_page()
        state = _run(driver.observe("applications"))
        assert state.surface == Surface.WEB_UI
        assert "screenshot_base64" in state.data
        b64 = state.data["screenshot_base64"]
        assert base64.b64decode(b64) == b"\x89PNGfake"


class TestPlaywrightDriverVision:
    def test_vision_query_not_enabled(self) -> None:
        driver = _make_driver_with_page()
        with pytest.raises(RuntimeError, match="Vision not configured"):
            _run(driver.vision_query(b"png", "what do you see?"))

    def test_vision_query_with_mock_client(self) -> None:
        driver = _make_driver_with_page()
        driver.config.vision_enabled = True

        mock_response = MagicMock()
        mock_response.content = [MagicMock(text='{"status": "healthy"}')]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response
        driver._vision_client = mock_client

        result = _run(driver.vision_query(b"fake-png", "what status?"))
        assert result == {"status": "healthy"}

        mock_client.messages.create.assert_called_once()
        call_kwargs = mock_client.messages.create.call_args[1]
        assert call_kwargs["model"] == "claude-sonnet-4-20250514"
        assert call_kwargs["messages"][0]["content"][0]["type"] == "image"
        assert call_kwargs["messages"][0]["content"][1]["text"] == "what status?"

    def test_vision_query_raw_text(self) -> None:
        driver = _make_driver_with_page()
        driver.config.vision_enabled = True

        mock_response = MagicMock()
        mock_response.content = [MagicMock(text="The app looks healthy")]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response
        driver._vision_client = mock_client

        result = _run(driver.vision_query(b"png", "describe", parse_json=False))
        assert result == "The app looks healthy"

    def test_vision_verify_success(self) -> None:
        driver = _make_driver_with_page()
        driver.config.vision_enabled = True

        mock_response = MagicMock()
        mock_response.content = [MagicMock(text='{"result": true, "reason": "app visible"}')]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response
        driver._vision_client = mock_client

        result = _run(driver.vision_verify(b"png", "The app 'web' is visible"))
        assert result.success is True
        assert result.surface == Surface.WEB_UI
        assert result.response_data["reason"] == "app visible"

    def test_vision_verify_failure(self) -> None:
        driver = _make_driver_with_page()
        driver.config.vision_enabled = True

        mock_response = MagicMock()
        mock_response.content = [MagicMock(text='{"result": false, "reason": "app not found"}')]

        mock_client = MagicMock()
        mock_client.messages.create.return_value = mock_response
        driver._vision_client = mock_client

        result = _run(driver.vision_verify(b"png", "The app 'web' is visible"))
        assert result.success is False
        assert result.error == "app not found"


def _mock_playwright_module(mock_pw):
    """Inject a fake playwright.async_api module into sys.modules.

    Returns a context manager that cleans up after itself.
    """
    import sys
    import types
    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        mock_async_pw = MagicMock()
        mock_async_pw.return_value.start = AsyncMock(return_value=mock_pw)

        fake_async_api = types.ModuleType("playwright.async_api")
        fake_async_api.async_playwright = mock_async_pw

        fake_pw = types.ModuleType("playwright")
        fake_pw.async_api = fake_async_api

        saved = {}
        for key in ("playwright", "playwright.async_api"):
            saved[key] = sys.modules.get(key)

        sys.modules["playwright"] = fake_pw
        sys.modules["playwright.async_api"] = fake_async_api

        try:
            yield mock_async_pw
        finally:
            for key, val in saved.items():
                if val is None:
                    sys.modules.pop(key, None)
                else:
                    sys.modules[key] = val

    return _ctx()


class TestPlaywrightDriverSetupTeardown:
    def test_setup_launches_browser(self) -> None:
        mock_pw = AsyncMock()
        mock_browser = AsyncMock()
        mock_context = AsyncMock()
        mock_page = AsyncMock()

        mock_pw.chromium.launch.return_value = mock_browser
        mock_browser.new_context.return_value = mock_context
        mock_context.new_page.return_value = mock_page

        with _mock_playwright_module(mock_pw):
            driver = PlaywrightDriver(PlaywrightConfig())
            _run(driver.setup())

            assert driver._page is mock_page
            mock_pw.chromium.launch.assert_awaited_once_with(headless=True, slow_mo=0)
            mock_browser.new_context.assert_awaited_once()

    def test_setup_with_firefox(self) -> None:
        mock_pw = AsyncMock()
        mock_browser = AsyncMock()
        mock_context = AsyncMock()
        mock_page = AsyncMock()

        mock_pw.firefox.launch.return_value = mock_browser
        mock_browser.new_context.return_value = mock_context
        mock_context.new_page.return_value = mock_page

        with _mock_playwright_module(mock_pw):
            driver = PlaywrightDriver(PlaywrightConfig(browser_type="firefox"))
            _run(driver.setup())

            mock_pw.firefox.launch.assert_awaited_once()

    def test_setup_with_login(self) -> None:
        mock_pw = AsyncMock()
        mock_browser = AsyncMock()
        mock_context = AsyncMock()
        mock_page = AsyncMock()

        mock_pw.chromium.launch.return_value = mock_browser
        mock_browser.new_context.return_value = mock_context
        mock_context.new_page.return_value = mock_page

        config = PlaywrightConfig(
            base_url="https://console.example.com",
            login_url="https://console.example.com/login",
            login_user="admin",
            login_password="pass123",
        )

        with _mock_playwright_module(mock_pw):
            driver = PlaywrightDriver(config)
            _run(driver.setup())

            # Login should navigate, fill fields, and submit
            mock_page.goto.assert_any_await("https://console.example.com/login")
            mock_page.fill.assert_any_await("#inputUsername", "admin")
            mock_page.fill.assert_any_await("#inputPassword", "pass123")
            mock_page.click.assert_awaited_with("button[type='submit']")

    def test_teardown_cleans_up(self) -> None:
        driver = PlaywrightDriver()
        driver._page = AsyncMock()
        ctx = driver._context = AsyncMock()
        browser = driver._browser = AsyncMock()
        pw = driver._playwright = AsyncMock()

        _run(driver.teardown())

        ctx.close.assert_awaited_once()
        browser.close.assert_awaited_once()
        pw.stop.assert_awaited_once()
        assert driver._page is None
        assert driver._context is None

    def test_teardown_handles_none(self) -> None:
        driver = PlaywrightDriver()
        _run(driver.teardown())  # Should not raise
