import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from listener.edge_viewer import FollowedTabs
from listener.like_session import LikeSession
from util.models import ControlMessage


class EdgeLikeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.s = LikeSession()
        self.page = Mock(url="https://live.douyin.com/123", evaluate=AsyncMock(return_value=""))
        self.s.bind("123", 1)
        self.now = 100
        self.enterContext(patch("listener.like_session.time", monotonic=lambda: self.now))
        self.delay = self.enterContext(patch("listener.like_session.random.uniform", return_value=2))

    async def test_manual_start_random_delay_bounded_and_stop(self):
        await self.s.tick(self.page, 1)
        self.page.evaluate.assert_not_awaited()
        self.s.start("123", 2, 1, 4)
        await self.s.tick(self.page, 1)
        self.page.evaluate.assert_not_awaited()
        for n in range(6):
            self.now += 1
            await self.s.tick(self.page, 1)
        self.assertEqual(self.page.evaluate.await_count, 2)
        self.assertEqual(self.s.status().sent, 2)
        self.assertFalse(self.s.status().running)
        self.delay.assert_called_with(1, 4)
        self.s.start("123", 3, 1, 4)
        self.s.stop()
        self.now += 5
        await self.s.tick(self.page, 1)
        self.assertEqual(self.page.evaluate.await_count, 2)

    async def test_wrong_room_missing_target_and_navigation_never_continue(self):
        with self.assertRaises(ValueError):
            self.s.start("124", 5, 2, 4)
        self.s.start("123", 5, 2, 4)
        self.now += 5
        self.page.url = "https://live.douyin.com/456"
        await self.s.tick(self.page, 1)
        self.page.evaluate.assert_not_awaited()
        self.assertFalse(self.s.status().running)
        self.page.url = "https://live.douyin.com/123"
        self.page.evaluate.return_value = "按钮不明确"
        self.s.start("123", 10, 2, 4)
        self.now += 5
        await self.s.tick(self.page, 1)
        self.assertFalse(self.s.status().running)
        self.assertEqual(self.s.status().sent, 0)
        self.s.start("123", 10, 2, 4)
        self.s.bind("123", 2)
        self.assertFalse(self.s.status().running)

    async def test_late_click_cannot_restart_or_modify_new_run(self):
        started, finished = asyncio.Event(), asyncio.Event()
        async def click(*_):
            started.set()
            await finished.wait()
            return ""
        self.page.evaluate.side_effect = click
        self.s.start("123", 3, 1, 4)
        self.now += 3
        t = asyncio.create_task(self.s.tick(self.page, 1))
        await started.wait()
        await self.s.tick(self.page, 1)
        self.s.stop()
        self.s.start("123", 9, 1, 2)
        finished.set()
        await t
        self.assertEqual((self.s.status().sent, self.s.status().limit), (0, 9))
        self.page.evaluate.assert_awaited_once()

    async def test_switch_refresh_end_and_close_stop_without_second_connection(self):
        tabs = FollowedTabs(Mock(), Mock(), self.s)
        events, ws_events = {}, {}
        self.page.on.side_effect = lambda name, action: events.update({name:action})
        tabs.attach(self.page)
        self.s.start("123", 5, 2, 4)
        events["framenavigated"](self.page.main_frame)
        self.assertFalse(self.s.status().running)
        self.s.start("123", 5, 2, 4)
        ws = Mock(url="wss://example.invalid/push/v2/test")
        ws.on.side_effect = lambda name, action: ws_events.update({name:action})
        events["websocket"](ws)
        with patch("listener.edge_viewer.try_parse_frame", return_value=(True,[ControlMessage(status=3)])):
            ws_events["framereceived"](b"end")
        self.assertFalse(self.s.status().running)
        self.assertFalse(self.s.status().room)
        self.page.url = "https://live.douyin.com/222"
        events["framenavigated"](self.page.main_frame)
        self.s.start("222", 5, 2, 4)
        events["close"](self.page)
        self.assertFalse(self.s.status().running)
        self.assertFalse(self.s.status().room)
