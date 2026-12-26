import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from playwright.async_api import Error

from listener.edge_viewer import follow_rooms
from util.playwright_bootstrap import launch_system_browser


class BrowserLaunchTests(unittest.IsolatedAsyncioTestCase):
    @patch("util.playwright_bootstrap.sys", SimpleNamespace(platform="win32"))
    async def test_windows_prefers_edge(self):
        driver = Mock()
        launch = driver.chromium.launch = AsyncMock()
        browser, channel = await launch_system_browser(driver)
        self.assertIs(browser, launch.return_value)
        self.assertEqual(channel, "msedge")
        launch.assert_awaited_once_with(channel="msedge", headless=False)

    @patch("util.playwright_bootstrap.sys", SimpleNamespace(platform="darwin"))
    async def test_mac_prefers_chrome_and_can_fall_back_to_edge(self):
        driver = Mock()
        browser = AsyncMock()
        launch = driver.chromium.launch = AsyncMock(side_effect=[Error("chrome unavailable"), browser])
        self.assertEqual(await launch_system_browser(driver), (browser, "msedge"))
        self.assertEqual(launch.await_args_list, [
            call(channel="chrome", headless=False), call(channel="msedge", headless=False)])

    @patch("util.playwright_bootstrap.sys", SimpleNamespace(platform="win32"))
    async def test_automatic_falls_back_only_at_launch(self):
        driver = Mock()
        browser = AsyncMock()
        launch = driver.chromium.launch = AsyncMock(side_effect=[Error("edge unavailable"), browser])
        self.assertEqual(await launch_system_browser(driver), (browser, "chrome"))
        self.assertEqual(launch.await_args_list, [
            call(channel="msedge", headless=False), call(channel="chrome", headless=False)])
        launch.side_effect = Error("missing")
        with self.assertRaisesRegex(RuntimeError, "Edge 或 Chrome"):
            await launch_system_browser(driver)

    async def test_pinned_browser_never_switches(self):
        for channel, name in (("msedge", "Microsoft Edge"), ("chrome", "Google Chrome")):
            with self.subTest(channel=channel):
                driver = Mock()
                launch = driver.chromium.launch = AsyncMock(side_effect=Error("missing"))
                with self.assertRaisesRegex(RuntimeError, name):
                    await launch_system_browser(driver, channel=channel)
                launch.assert_awaited_once_with(channel=channel, headless=False)

    async def test_cancellation_does_not_start_chrome(self):
        driver = Mock()
        launch = driver.chromium.launch = AsyncMock(side_effect=asyncio.CancelledError)
        with self.assertRaises(asyncio.CancelledError):
            await launch_system_browser(driver)
        self.assertEqual(launch.await_count, 1)

    @patch("util.playwright_bootstrap.sys", SimpleNamespace(platform="win32"))
    async def test_context_error_does_not_open_another_window(self):
        driver = Mock()
        browser = AsyncMock()
        browser.new_context.side_effect = Error("session unavailable")
        launch = driver.chromium.launch = AsyncMock(return_value=browser)
        with (patch("listener.edge_viewer.async_playwright") as playwright,
              patch("listener.edge_viewer.close_playwright") as close):
            playwright.return_value.start = AsyncMock(return_value=driver)
            with self.assertRaisesRegex(Error, "session unavailable"):
                await follow_rooms("", Mock(), Mock())
            launch.assert_awaited_once_with(channel="msedge", headless=False)
            close.assert_awaited_once_with(driver, browser=browser, context=None)

    @patch("util.playwright_bootstrap.sys", SimpleNamespace(platform="win32"))
    async def test_fallback_reports_actual_channel_and_preserves_initial_room(self):
        driver, browser, context = Mock(), Mock(), Mock()
        page = AsyncMock()
        driver.chromium.launch = AsyncMock(side_effect=[OSError(), browser])
        browser.new_context = AsyncMock(return_value=context)
        context.new_page = AsyncMock(return_value=page)
        context.pages = []
        opened = Mock()
        with (patch("listener.edge_viewer.async_playwright") as playwright,
              patch("listener.edge_viewer.close_playwright") as close):
            playwright.return_value.start = AsyncMock(return_value=driver)
            await follow_rooms("", Mock(), Mock(), initial_room="123", on_browser=opened)
            opened.assert_called_once_with("chrome")
            page.goto.assert_awaited_once_with("https://live.douyin.com/123", wait_until="commit", timeout=15000)
            close.assert_awaited_once_with(driver, browser=browser, context=context)

    async def test_login_and_both_background_routes_respect_manual_selection(self):
        from listener.login import _launch_installed_chromium
        from app_main import ListenerThread

        with (patch("config.viewer_browser", return_value="chrome"),
              patch("listener.login.ensure_configured"),
              patch("listener.login.launch_chromium") as launch):
            driver = Mock()
            await _launch_installed_chromium(driver)
            launch.assert_awaited_once_with(driver, headless=False, force_system=True, channel="chrome")
        for route in ("1", "2"):
            with self.subTest(route=route), patch(f"listener.listener{route}._run") as run:
                thread = ListenerThread("123", route=route, state_file="unused", browser_channel="chrome")
                await thread._listen()
                self.assertEqual(run.await_args.kwargs["browser_channel"], "chrome")
                self.assertTrue(run.await_args.kwargs["force_system"])
