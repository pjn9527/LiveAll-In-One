import asyncio
import gzip
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QEvent
from PySide6.QtQml import QJSEngine
from PySide6.QtWidgets import QApplication

from gift import gift_info
from listener import LiveProtobuf as pb
from listener.listener1 import _build, _HOOK_JS
from pages.tools_page import ToolsPage
from tools import get_tools, shutdown_all_tools
from util.models import ChatMessage, GiftMessage, LikeMessage


class CatalogTestCase(unittest.TestCase):
    def setUp(self):
        # 自动学习会改变真实价格表。所有礼物测试都使用独立的目录文件。
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json", delete=False) as f:
            self.path = Path(f.name)
            self.addCleanup(self.path.unlink, missing_ok=True)
            json.dump({"玫瑰": {"price": 1, "gift_id": 2001}, "嘉年华": {"price": 30000, "gift_id": 789}}, f)
        self.enterContext(patch.object(gift_info, "_JSON", str(self.path)))

    def saved(self):
        return json.loads(self.path.read_text(encoding="utf-8"))


class CatalogUpdateTests(CatalogTestCase):
    def test_edge_updates_the_file_before_broadcast_without_open_tools(self):
        from app_main import ListenerThread

        messages = [
            ChatMessage(user="观众", content="你好"),
            GiftMessage(gift="新礼物", gift_id=8001, count=20, reported_unit_diamonds=5),
            GiftMessage(gift_id=2001, count=4, reported_unit_diamonds=7),
        ]
        thread = ListenerThread("", route="edge", state_file="unused")
        received, prices_at_dispatch = [], []

        def receive(msg):
            received.append(msg)
            if isinstance(msg, GiftMessage):
                prices_at_dispatch.append(gift_info.get_diamonds("", msg.gift_id))

        thread.message_received.connect(receive)

        async def watch(state_file, on_room, on_message):
            for msg in messages:
                on_message(msg)

        with patch("listener.edge_viewer.follow_rooms", watch):
            asyncio.run(thread._listen())
        self.assertEqual(received, messages)
        self.assertEqual(prices_at_dispatch, [5, 7])
        self.assertEqual(self.saved()["新礼物"], {"gift_id": 8001, "price": 5})
        self.assertEqual(self.saved()["玫瑰"]["price"], 7)
        gift_info.reload()
        self.assertEqual(GiftMessage(gift_id=8001).unit_diamonds, 5)

    def test_missing_details_zero_and_repeat_observations(self):
        with patch.object(gift_info, "_save", wraps=gift_info._save) as save:
            self.assertFalse(gift_info.observe_gift("无 ID", 0, 5))
            self.assertFalse(gift_info.observe_gift("", 8001, 5))
            self.assertTrue(gift_info.observe_gift("新礼物", 8001, None))
            self.assertIsNone(self.saved()["新礼物"]["price"])
            self.assertFalse(gift_info.observe_gift("新礼物", 8001, None))
            self.assertTrue(gift_info.observe_gift("", 8001, 0))
            self.assertFalse(gift_info.observe_gift("新礼物", 8001, 0))
            self.assertFalse(gift_info.observe_gift("新礼物", 8001, None))
            self.assertFalse(gift_info.observe_gift("玫瑰", 2001, -1))
            self.assertEqual(save.call_count, 2)
        self.assertEqual(self.saved()["新礼物"]["price"], 0)
        self.assertEqual(gift_info.get_diamonds("玫瑰"), 1)

    def test_same_name_and_renamed_gifts_keep_their_ids(self):
        self.assertTrue(gift_info.observe_gift("玫瑰", 8001, 5))
        self.assertFalse(gift_info.observe_gift("玫瑰", 8001, 5))
        self.assertEqual(gift_info.get_diamonds("", 2001), 1)
        self.assertEqual(gift_info.get_diamonds("", 8001), 5)
        self.assertEqual(gift_info.get_gift_name(8001), "玫瑰")
        self.assertIsNone(gift_info.get_diamonds("玫瑰"))
        self.assertTrue(gift_info.observe_gift("星星", 8001, None))
        self.assertEqual(self.saved()["星星"]["price"], 5)
        self.assertEqual(gift_info.get_gift_id("玫瑰"), 2001)
        self.assertEqual(len(self.saved()), 3)

    def test_concurrent_writes_merge_with_existing_custom_fields(self):
        entries = self.saved()
        entries["玫瑰"]["note"] = "自定义"
        self.path.write_text(json.dumps(entries), encoding="utf-8")
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(gift_info.observe_gift, "玫瑰", 2001, 3)
            second = pool.submit(gift_info.observe_gift, "星星", 8001, 5)
            self.assertTrue(first.result())
            self.assertTrue(second.result())
        self.assertEqual(self.saved()["玫瑰"], {"gift_id": 2001, "price": 3, "note": "自定义"})
        self.assertEqual(self.saved()["星星"]["price"], 5)

    def test_damaged_file_and_failed_save_can_be_retried(self):
        self.path.write_bytes(b"{")
        with self.assertLogs("gift.gift_info", level="WARNING"):
            self.assertFalse(gift_info.observe_gift("星星", 8001, 5))
        self.assertEqual(self.path.read_bytes(), b"{")
        self.path.write_bytes(b"{}")
        with patch.object(gift_info, "_save", side_effect=OSError("fixture")), self.assertLogs("gift.gift_info"):
            self.assertFalse(gift_info.observe_gift("星星", 8001, 5))
        self.assertEqual(self.saved(), {})
        self.assertTrue(gift_info.observe_gift("星星", 8001, 5))
        self.assertEqual(self.saved()["星星"]["price"], 5)


class GiftValueTests(CatalogTestCase):
    def test_received_price_catalog_and_unknown(self):
        for gift, gift_id, price, expected in [
            ("玫瑰", 2001, "7", 7),
            ("玫瑰", 2001, 0, 0),
            ("玫瑰", 789, None, 30000),  # ID 优先于同名礼物
            ("玫瑰", 0, None, 1),
            ("玫瑰", "bad id", -1, 1),
            ("新礼物", 0, None, None),
            ("新礼物", 0, False, None),
        ]:
            with self.subTest(gift=gift, gift_id=gift_id, price=price):
                msg = GiftMessage(gift=gift, gift_id=gift_id, reported_unit_diamonds=price)
                self.assertEqual(msg.unit_diamonds, expected)
        self.assertEqual(GiftMessage(gift_id=789).display_name, "嘉年华")

    def test_protobuf_frame_filters_combo_progress_and_preserves_zero(self):
        response = pb.LiveResponse()
        for end, price in [(0, 7), (1, 7), (1, 0), (1, None)]:
            event = pb.GiftMessage(repeatEnd=end)
            event.user.nickname = "观众"
            # 外层 giftId=2001 (uint64)，每组 2 个，连击 3 次。
            event.MergeFromString(bytes.fromhex("10 d1 0f 20 02 28 03"))
            if price is not None:
                event.gift.MergeFromString(bytes((0x60, price)))  # diamondCount
            response.messagesList.add(method="WebcastGiftMessage", payload=event.SerializeToString())
        frame = pb.PushFrame(payload=gzip.compress(response.SerializeToString()))
        connected, gifts = pb.try_parse_frame(frame.SerializeToString())
        self.assertTrue(connected)
        self.assertEqual([(g.gift_id, g.display_name, g.count) for g in gifts], [(2001, "玫瑰", 6)] * 3)
        self.assertEqual([g.reported_unit_diamonds for g in gifts], [7, 0, None])
        self.assertEqual([g.unit_diamonds for g in gifts], [7, 0, 1])


class MemoTests(CatalogTestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance()
        cls.owns_app = cls.app is None
        if cls.owns_app:
            cls.app = QApplication(["memo-test", "-platform", "offscreen"])

    @classmethod
    def tearDownClass(cls):
        if cls.owns_app:
            cls.app.shutdown()

    def setUp(self):
        super().setUp()
        self.settings = {}
        for p in (
            patch("config.get", side_effect=self.settings.get), patch("config.set"),
            patch("util.theme.on_change"), patch("tools.tool_common._TOOLS_PAGE"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.page = ToolsPage()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(shutdown_all_tools)
        registered = {tool.name: tool for tool in get_tools()}
        self.assertTrue({"加班挑战", "弹幕机"}.isdisjoint(registered))
        self.page._open_tool(registered["备忘录"])
        self.app.processEvents()
        self.memo = self.page._open_wins["备忘录"]

    def rows(self):
        layout = self.memo._main_tab._list_lay
        return [layout.itemAt(i).widget() for i in range(layout.count() - 1)]

    def send(self, price, count=1, gift="玫瑰", gift_id=0):
        self.page.on_message(GiftMessage(
            user="观众{A}", gift=gift, gift_id=gift_id, count=count, reported_unit_diamonds=price
        ))

    def test_prices_in_rows_and_filters(self):
        self.send(None, 2)
        self.send(1, gift_id=2001)
        self.send(5, 2)
        self.settings["memo.gift.min_diamonds"] = 4
        self.send(1, 100)
        self.send(None, gift="新礼物")
        self.assertEqual([r.label.text() for r in self.rows()], [
            "[观众{A}] 送了 3 个 玫瑰\n单价 1 钻 · 合计 3 钻（本地参考价）",
            "[观众{A}] 送了 2 个 玫瑰\n单价 5 钻 · 合计 10 钻",
            "[观众{A}] 送了 1 个 新礼物\n价值未知",
        ])

    def test_stack_toggle_dismiss_and_clear(self):
        self.send(0)
        self.settings["memo.gift.stack"] = False
        self.send(0)
        self.settings["memo.gift.stack"] = True
        self.send(0, 2)
        first, single, current = self.rows()
        first._dismiss()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.send(0, 2)
        self.assertEqual(self.rows(), [single, current])
        self.assertEqual(current.label.text(), "[观众{A}] 送了 4 个 玫瑰\n单价 0 钻 · 合计 0 钻")
        current._dismiss()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.send(0)
        self.assertEqual(self.rows()[-1].count, 1)
        self.memo._main_tab.clear_all()
        self.page.on_message(LikeMessage(user="观众{A}", count=3))
        self.page.on_message(LikeMessage(user="观众{A}", count=2))
        self.assertEqual([r.label.text() for r in self.rows()], ["[观众{A}] 点了 5 个赞"])

    def test_page_gift_messages_reach_the_memo(self):
        engine = QJSEngine()
        engine.evaluate("var window = {}, output = '', console = {log: line => output += line + '\\n'};")
        self.assertFalse(engine.evaluate(_HOOK_JS).isError())
        result = engine.evaluate("""
            const gifts = [], user = {nickname: '观众'};
            const detail = Object.assign(Object.create({diamond_count: 0}), {name: '玫瑰', id: '2001'});
            function push(payload) {
                gifts.push({method: 'WebcastGiftMessage', payload: Object.assign({user}, payload)});
            }
            push({gift: detail, repeat_end: 0, combo_count: 1});
            push({gift: detail, repeat_end: 1, combo_count: 3});
            push({gift: {name: '新礼物', diamondCount: '7'}, repeatEnd: true, repeatCount: 2, groupCount: 2});
            push({gift: {name: '玫瑰', diamond_count: 0}, repeat_end: 1});
            output
        """)
        self.assertFalse(result.isError(), result.toString())
        for line in result.toString().splitlines():
            self.page.on_message(_build(json.loads(line.removeprefix("DY_MSG:"))))
        self.assertEqual([r.label.text().splitlines()[-1] for r in self.rows()], [
            "单价 1 钻 · 合计 3 钻（本地参考价）", "单价 7 钻 · 合计 28 钻", "单价 0 钻 · 合计 0 钻",
        ])
