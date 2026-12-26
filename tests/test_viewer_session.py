import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from listener.edge_viewer import FollowedTabs, room_from_url
from util.models import RoomAnchor, RoomEnterStatusMessage


class Tab:
    def __init__(self, url="", visibility=2):
        self.url = url
        self.visibility = visibility
        self.events = {}
        self.main_frame = object()
        self.context = Mock(new_cdp_session=AsyncMock(return_value=AsyncMock()))

    def on(self, event, callback):
        self.events[event] = callback

    def navigate(self, url):
        self.url = url
        self.events["framenavigated"](self.main_frame)

    async def evaluate(self, _):
        return self.visibility


class FollowTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_anchor_ignores_prefetch_background_and_previous_visit(self):
        rooms, messages = [], []
        tabs = FollowedTabs(rooms.append, messages.append)
        a, b = Tab("https://live.douyin.com/111"), Tab("https://live.douyin.com/222", visibility=0)
        tabs.attach(a)
        tabs.attach(b)

        def request(tab, room, name):
            payload = {"data": {"data": [{"status": 2, "owner": {"nickname": name, "web_rid": room}}]}}
            response = Mock(ok=True, body=AsyncMock(return_value=json.dumps(payload).encode()))
            return Mock(url=f"https://live.douyin.com/webcast/room/web/enter/?web_rid={room}", frame=tab.main_frame,
                        response=AsyncMock(return_value=response))

        await a.events["request"](request(a, "999", "预加载"))
        await b.events["request"](request(b, "222", "乙"))
        self.assertEqual(messages, [])
        await a.events["request"](request(a, "111", "甲"))
        a.visibility, b.visibility = 0, 2
        await tabs.select_visible([a, b])
        self.assertEqual([m.anchor.nickname for m in messages], ["甲", "乙"])
        started, finish = asyncio.Event(), asyncio.Event()
        delayed = request(b, "222", "过期")
        response = delayed.response.return_value
        async def body():
            started.set()
            await finish.wait()
            return b'{"data":{"data":[{"owner":{"nickname":"old"}}]}}'
        response.body.side_effect = body
        pending = asyncio.create_task(b.events["request"](delayed))
        await started.wait()
        b.navigate("https://live.douyin.com/333")
        b.navigate("https://live.douyin.com/222")
        finish.set()
        await pending
        self.assertEqual([m.anchor.nickname for m in messages], ["甲", "乙"])
        state = {"state": {"roomStore": {"roomInfo": {"room": {"id_str": "888", "status": 2},
                                                      "anchor": {"nickname": "乙的新昵称", "web_rid": "222"}}}}}
        b.evaluate = AsyncMock(return_value=[json.dumps(state)])
        await b.events["domcontentloaded"]()
        self.assertEqual(messages[-1].anchor.nickname, "乙的新昵称")

    def test_room_urls(self):
        cases = {
            "https://live.douyin.com/123/?from=feed": "123",
            "https://www.douyin.com/follow/live/456": "456",
            "https://www.douyin.com/?live_room_id=789": "789",
            "https://live.douyin.com/category/123": "",
            "https://www.douyin.com/video/123": "",
            "https://live.douyin.com.example.org/123": "",
            "about:blank": "",
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(room_from_url(url), expected)

    async def test_room_changes_and_background_tabs(self):
        rooms, messages = [], []
        tabs = FollowedTabs(rooms.append, messages.append)
        first = Tab("https://live.douyin.com/")
        second = Tab("https://live.douyin.com/222", visibility=0)
        tabs.attach(first)
        tabs.attach(second)
        first.navigate("https://live.douyin.com/111")
        old_socket = Tab("wss://example.invalid/push/v2/")
        first.events["websocket"](old_socket)
        with patch("listener.edge_viewer.try_parse_frame", side_effect=lambda data: (True, [data])):
            old_socket.events["framereceived"](b"first")
            first.visibility, second.visibility = 0, 2
            await tabs.select_visible([first, second])
            for tab in (first, second):
                tab.context.new_cdp_session.return_value.send.assert_awaited_once_with(
                    "Emulation.setFocusEmulationEnabled", {"enabled": False}
                )
            old_socket.events["framereceived"](b"background")
            second.events["close"](second)
            await tabs.select_visible([first])
            first.navigate("https://live.douyin.com/333")
            first.navigate("https://live.douyin.com/111")
            old_socket.events["framereceived"](b"old visit to same room")
            first.navigate("https://www.douyin.com/")
        self.assertEqual(rooms, ["", "111", "222", "111", "333", "111", ""])
        self.assertEqual(messages, [b"first"])


class AccountTests(unittest.TestCase):
    def test_sign_out_closes_follow_window_and_refreshes_all_account_controls(self):
        from app_main import App
        from pages.account import AccountControls
        from pages.home_page import HomePage
        from pages.settings_page import AccountSettings

        async def watch(state_file, on_room, on_message, *, channel, on_browser, initial_room):
            self.assertEqual(Path(state_file), saved)
            self.assertEqual((channel, initial_room), ("chrome", ""))
            on_browser("chrome")
            on_room("123")
            on_message(RoomEnterStatusMessage(web_room_id="123", anchor=RoomAnchor("测试主播", "42", "fixture")))
            await asyncio.Event().wait()

        def wait_for(condition):
            deadline = time.monotonic() + 4
            while not condition() and time.monotonic() < deadline:
                app._qt.processEvents()
                time.sleep(0.01)
            self.assertTrue(condition())

        with tempfile.TemporaryDirectory() as directory:
            saved = Path(directory) / "state.json"
            saved.write_text(json.dumps({"cookies": [{"name": "sessionid", "value": "fixture", "expires": -1}]}))
            config = Path(directory) / "config.json"
            config.write_text('{"route3_enabled":false,"minimize_to_tray":false,"viewer_browser":"chrome"}')
            with (
                patch("config._FILE", str(config)),
                patch("pages.account.state_file", return_value=saved),
                patch("app_main.default_state_file", return_value=saved),
                patch("util.room_anchors.room_anchors_file", return_value=Path(directory) / "room_anchors.json"),
                patch("listener.edge_viewer.follow_rooms", watch),
            ):
                app = App(["test", "-platform", "offscreen"])
                try:
                    home = app._win.get_page(HomePage)
                    home._enter_route("edge")
                    self.assertIn("Chrome", home.follow_page._conn_label.text())
                    home.follow_page._conn_btn.click()
                    wait_for(lambda: "123" in home.follow_page._conn_label.text())
                    self.assertIn("Chrome", home.follow_page._conn_label.text())
                    wait_for(lambda: "测试主播" in home.follow_page.anchor_label.text())
                    self.assertIn("抖音号 fixture", home.follow_page.anchor_label.text())
                    self.assertFalse(home.follow_page.anchor_label.isHidden())
                    settings = app._win._settings_page
                    idx = next(i for i, p in enumerate(settings._panels) if isinstance(p, AccountSettings))
                    app._win._navigate_settings()
                    settings._navigate(idx)
                    controls = app._win.findChildren(AccountControls)
                    self.assertTrue(all(c.session is app._account for c in controls))
                    panel = settings._panels[idx].findChild(AccountControls)
                    self.assertFalse(panel.logout_btn.isHidden())
                    with patch("pages.account.logout", side_effect=PermissionError("fixture")):
                        panel.logout_btn.click()
                    self.assertTrue(saved.exists())
                    self.assertIsNotNone(app._thread)
                    self.assertIn("退出失败", panel.status.text())
                    panel.logout_btn.click()
                    wait_for(lambda: app._thread is None)
                    self.assertFalse(saved.exists())
                    self.assertTrue(all("未登录" in c.status.text() for c in controls))
                    self.assertTrue(all(c.logout_btn.isHidden() for c in controls))
                    self.assertEqual(home.follow_page._conn_btn.text(), "打开看播窗口")
                    self.assertTrue(home.follow_page.anchor_label.isHidden())
                    app._account.logout()  # 已退出时可重复操作
                    async def sign_in_again(path):
                        Path(path).write_text(json.dumps({"cookies": [
                            {"name": "sessionid", "value": "new-fixture", "expires": -1}
                        ]}))
                        return True

                    with patch("pages.account.login_async", side_effect=sign_in_again) as login:
                        panel.login_btn.click()
                        app._account.login()
                        wait_for(lambda: app._account.worker is None)
                        login.assert_awaited_once()
                    self.assertTrue(all("已登录" in c.status.text() for c in controls))
                finally:
                    app.disconnect_and_wait()
                    app._win.hide()
