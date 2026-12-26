from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from listener.reply_session import ReplySession
from listener.edge_viewer import FollowedTabs
from util.gift_notes import GiftNotes
from util.models import ChatMessage, GiftMessage


class DraftTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.service = ReplySession()
        self.page = Mock(url="https://live.douyin.com/1122")
        self.page.evaluate = AsyncMock(return_value="未确认原生 @，请在网页核对")
        self.page.bring_to_front = AsyncMock()
        self.visit = (id(self.page), 1)
        self.service.bind("1122", self.visit)

    def request(self):
        return self.service.prepare("1122", "123", "小雨", "", ("882",))

    async def test_one_manual_request_cannot_repeat_or_cross_rooms(self):
        first = self.request()
        with self.assertRaises(ValueError):
            self.request()
        await self.service.tick(self.page, self.visit)
        await self.service.tick(self.page, self.visit)
        self.page.evaluate.assert_awaited_once()
        args = self.page.evaluate.await_args.args[1]
        self.assertEqual((args["uid"], args["body"], args["ids"]), ("123", "", ["882"]))
        self.assertIn("未确认", first.result())
        self.page.bring_to_front.assert_not_awaited()
        second = self.request()
        self.page.url = "https://live.douyin.com/2233"
        await self.service.tick(self.page, self.visit)
        self.assertIn("变化", second.result())
        self.page.evaluate.assert_awaited_once()

    async def test_only_a_verified_draft_brings_the_original_page_forward(self):
        self.page.evaluate.return_value = "网页已选中该观众，未发送"
        request = self.request()
        await self.service.tick(self.page, self.visit)
        self.assertIn("已选中", request.result())
        self.page.bring_to_front.assert_awaited_once()
        self.page.evaluate.side_effect = lambda *_: self.service.bind()
        changed = self.request()
        await self.service.tick(self.page, self.visit)
        self.assertIn("切换", changed.result())
        self.page.bring_to_front.assert_awaited_once()

    async def test_cancelled_expired_switched_or_closed_requests_are_not_replayed(self):
        cancelled = self.request()
        cancelled.cancel()
        await self.service.tick(self.page, self.visit)
        with patch("listener.reply_session.monotonic", return_value=-10):
            expired = self.request()
        await self.service.tick(self.page, self.visit)
        self.assertIn("过期", expired.result())
        tabs = FollowedTabs(lambda *_: None, lambda *_: None, reply=self.service)
        tabs.attach(self.page)
        switched = self.request()
        other = Mock(url="https://live.douyin.com/1122")
        tabs.attach(other)
        await tabs.select_visible([other])
        self.assertIn("切换", switched.result())
        self.service.bind()
        with self.assertRaises(ValueError):
            self.request()
        self.page.evaluate.assert_not_awaited()

    async def test_gift_only_and_same_name_targets_keep_message_ids_private(self):
        book = GiftNotes()
        book.receive(ChatMessage("同名", "123", "私密原话", "321"))
        first = book.receive(GiftMessage("同名", "123", "花", msg_id="456"))
        second = book.receive(GiftMessage("同名", "124", "花", msg_id="789"))
        self.assertEqual(book.reply_target(first), ("123", "同名", ["321", "456"], True))
        self.assertEqual(book.reply_target(second), ("124", "同名", ["789"], True))
        self.assertNotIn("321", repr(first))
        for name, uid in (("*** · A03", "2"), ("匿名用户 · A05", "3"), ("小满", "")):
            with self.assertRaises(ValueError):
                book.reply_target(book.receive(GiftMessage(name, uid, "花")))
        with self.assertRaises(ValueError):
            GiftNotes().reply_target(first)
        with self.assertRaises(ValueError):
            self.service.prepare("1122", "123", "小雨", "多行\n输入")

    async def test_unpaid_same_name_viewer_also_blocks_name_based_search(self):
        book = GiftNotes()
        book.receive(ChatMessage("同名", "123", "一样的弹幕", "321"))
        note = book.receive(GiftMessage("同名", "124", "花", msg_id="789"))
        book.receive(ChatMessage("同名", "124", "一样的弹幕", "888"))
        self.assertTrue(book.reply_target(note)[-1])

    async def test_clues_are_scoped_to_the_single_request(self):
        self.service.prepare("1122", "123", "小雨", "", chats=["一条弹幕"], gifts=["花"])
        await self.service.tick(self.page, self.visit)
        args = self.page.evaluate.await_args.args[1]
        self.assertEqual((args["chats"], args["gifts"]), (["一条弹幕"], ["花"]))
        self.request()
        await self.service.tick(self.page, self.visit)
        args = self.page.evaluate.await_args.args[1]
        self.assertEqual((args["chats"], args["gifts"]), ([], []))
