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
from util.models import ChatMessage, FansclubMessage, FollowMessage, GiftMessage, LikeMessage, StarGuardMessage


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
    def test_progress_only_activity_gift_updates_catalog_without_borrowing_price(self):
        from app_main import ListenerThread
        from util.models import GiftProgressMessage
        thread = ListenerThread("", route="edge", state_file="unused")
        self.assertIsNone(gift_info.get_diamonds("玫瑰", 818190))
        thread._on_message(GiftProgressMessage(GiftMessage("观众", "41", "玫瑰", 818190, 1, 0)))
        thread._on_message(GiftProgressMessage(GiftMessage("观众", "41", "节日新礼", 818191, 1, 0)))
        self.assertEqual(gift_info.get_gift_name(818191), "节日新礼")
        self.assertIsNone(gift_info.get_diamonds("玫瑰", 818190))
        self.assertIsNone(gift_info.get_diamonds("节日新礼", 818191))
        thread._on_message(GiftProgressMessage(GiftMessage("观众", "41", "节日新礼", 818191, 1, 0, 99)))
        self.assertEqual(gift_info.get_diamonds("节日新礼", 818191), 99)
        self.assertEqual(gift_info.get_diamonds("玫瑰", 2001), 1)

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

        async def watch(state_file, on_room, on_message, **kwargs):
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
    def test_user_sequence_uses_only_visible_rank_ids_and_preserves_count(self):
        def message(field, body):
            self.assertLess(len(body), 128)
            return bytes([field*8+2, len(body)]) + body
        def row(user, hidden=False, field=2, rank=0):
            return message(field, message(2, user.SerializeToString()) + bytes([24, rank]) +
                           (b"\x28\x01" if hidden else b""))
        viewer = pb.User(id_str="9007199254740993", nickname="测试")
        opaque = pb.User(webcast_uid="private-fallback")
        raw = (pb.RoomUserSeqMessage(total=400, totalPvForAnchor="521").SerializeToString()
               + row(viewer) + row(viewer, rank=11) + row(pb.User(id=53)) + row(pb.User(nickname="测试"))
               + row(pb.User(id=54), hidden=True) + row(pb.User(id=55, is_anonymous=True))
               + row(pb.User(id=56), field=5) + row(pb.User(id=57, mystery_man=2))
               + message(2, b"\x12\xff") + row(opaque))
        response = pb.LiveResponse()
        response.messagesList.add(method="WebcastRoomUserSeqMessage", payload=raw)
        frame = pb.PushFrame(payload=gzip.compress(response.SerializeToString()))
        success, items = pb.try_parse_viewer_frame(frame.SerializeToString())
        self.assertTrue(success)
        snapshot, = items
        self.assertEqual((snapshot.current, snapshot.total), (400, 521))
        self.assertEqual(snapshot.ranked_ids, {"9007199254740993", "53", pb._user_id(opaque)})
        self.assertEqual(snapshot.positions["9007199254740993"].label, "第 11 位")
        self.assertEqual(snapshot.positions["53"].label, "本批第 3 位")
        self.assertEqual(snapshot.positions[pb._user_id(opaque)].row, 9)
        formatted = pb.RoomUserSeqMessage.FromString(raw)
        formatted.totalPvForAnchor = "1.2万"
        retained = pb.parse_item("WebcastRoomUserSeqMessage", formatted.SerializeToString())
        self.assertEqual((retained.current, retained.ranked_ids), (400, snapshot.ranked_ids))
        self.assertNotIn("private-fallback", str(snapshot.ranked_ids))
        self.assertNotIn("9007199254740993", repr(snapshot))
        like = pb.LikeMessage(user=pb.User(id=53), count=1)
        self.assertEqual(pb.parse_item("WebcastLikeMessage", like.SerializeToString()).user_id, "53")

    def test_group_numbers_and_gifts_without_a_nickname(self):
        response = pb.LiveResponse()
        for i, group in enumerate([19, 23, 19]):
            event = pb.GiftMessage(repeatEnd=int(i==2))
            event.gift.id = 809909
            event.user.id = 131
            event.MergeFromString(bytes([11 << 3, group]))
            response.messagesList.add(method="WebcastGiftMessage", msgId=31+i, payload=event.SerializeToString())
        frame = pb.PushFrame(payload=gzip.compress(response.SerializeToString()))
        _, rows = pb.try_parse_viewer_frame(frame.SerializeToString())
        self.assertEqual([rows[0].gift.group_id, rows[1].gift.group_id, rows[2].group_id], ["19","23","19"])
        self.assertEqual(rows[0].gift.display_name, "礼物 #809909")
        self.assertEqual(rows[0].gift.user, "***")

    def test_room_announcements_decode_common_text_and_exclude_rank_and_chat(self):
        def nested(field, payload):
            self.assertLess(len(payload), 128)
            return bytes([field * 8 + 2, len(payload)]) + payload
        user = pb.User(id=223, nickname="s***").SerializeToString()
        common = nested(7, "恭喜 s*** 成为星守护".encode()) + nested(15, user)
        room = pb.RoomMessage(roomData=common)
        resp = pb.LiveResponse()
        resp.messagesList.add(method="WebcastRoomMessage", msgId=321, payload=room.SerializeToString())
        rank = pb.RoomMessage(text="恭喜 s*** 成为No.2本场1000贡献用户")
        resp.messagesList.add(method="WebcastRoomMessage", msgId=322, payload=rank.SerializeToString())
        chat = pb.ChatMessage(content="恭喜 s*** 成为星守护")
        chat.user.nickname = "普通观众"
        resp.messagesList.add(method="WebcastChatMessage", msgId=323, payload=chat.SerializeToString())
        frame = pb.PushFrame(payload=gzip.compress(resp.SerializeToString()))
        _, messages = pb.try_parse_viewer_frame(frame.SerializeToString())
        self.assertEqual(len(messages), 2)
        self.assertIsInstance(messages[0], StarGuardMessage)
        self.assertEqual((messages[0].user, messages[0].user_id, messages[0].msg_id), ("s***","223","321"))
        self.assertIsInstance(messages[1], ChatMessage)
        piece = nested(4, nested(1, user))
        rich = nested(2, "恭喜{0:user}续费了星守护".encode()) + nested(4, piece)
        msg = pb.RoomMessage(roomData=nested(8, rich))
        renewed = pb.parse_item("WebcastRoomMessage", msg.SerializeToString())
        self.assertEqual((renewed.user, renewed.action), ("s***", "续费星守护"))

    def test_viewer_id_priority_fallback_and_anonymous_name(self):
        msg = pb.LikeMessage(count=1)
        msg.user.is_anonymous = True
        msg.user.nickname = "不会显示这个名字"
        msg.user.desensitized_nickname = "小***"
        msg.user.id_str = "9007199254740993"
        msg.user.webcast_uid = "test_fallback_0001"
        get = lambda: pb.parse_item("WebcastLikeMessage", msg.SerializeToString())
        self.assertEqual((get().user, get().user_id), ("小***", "9007199254740993"))
        msg.user.id_str = "0"
        one = get()
        self.assertTrue(one.user_id)
        self.assertNotIn("test_fallback", one.user_id)
        self.assertEqual(one.user_id, get().user_id)
        msg.user.webcast_uid = "test_fallback_0002"
        self.assertNotEqual(one.user_id, get().user_id)
        msg.user.webcast_uid = "***"
        self.assertFalse(get().user_id)

    def test_viewer_state_is_not_a_boolean(self):
        for state, anonymous, name, handle, expected in (
            (0, False, "小禾", "", "小禾"),
            (1, False, "小禾", "valid-handle", "小禾"),
            (1, False, "小***", "valid-handle", "小***"),
            (1, True, "小禾", "valid-handle", "小***"),
            (1, False, "小禾", "***", "小***"),
            (1, False, "小禾", "", "小***"),
            (2, False, "小禾", "valid-handle", "小***"),
            (17, False, "小禾", "valid-handle", "小***"),
        ):
            with self.subTest(state=state, anonymous=anonymous, name=name, handle=handle):
                user = pb.User(id=232, mystery_man=state, nickname=name, is_anonymous=anonymous,
                               display_id=handle, desensitized_nickname="小***")
                packet = pb.LiveResponse()
                for kind, payload in (("Chat", pb.ChatMessage(content="点歌", user=user)),
                                      ("Gift", pb.GiftMessage(user=user, repeatEnd=0)),
                                      ("Gift", pb.GiftMessage(user=user, repeatEnd=1)),
                                      ("Like", pb.LikeMessage(count=1, user=user))):
                    if kind == "Gift":
                        payload.gift.name = "玫瑰"
                    packet.messagesList.add(method=f"Webcast{kind}Message", payload=payload.SerializeToString())
                _, msgs = pb.try_parse_viewer_frame(pb.PushFrame(payload=packet.SerializeToString()).SerializeToString())
                messages = [msgs[0], msgs[1].gift, msgs[2], msgs[3]]
                self.assertEqual([m.user for m in messages], [expected]*4)
                self.assertEqual([m.user_id for m in messages], ["232"]*4)
                self.assertEqual(messages[0].viewer_fields.mystery_state, state if state != 17 else -1)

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

    def settle(self):
        # 新控件显示、文本换行和滚动区域布局可能分几轮完成。
        for _ in range(4):
            self.app.processEvents()

    def fill_memo(self):
        self.send(1)
        for i in range(24):
            self.page.on_message(FollowMessage(user=f"观众{i}"))
        self.settle()
        bar = self.memo._main_tab._scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.value(), bar.maximum())
        return bar

    def test_latest_follows_new_rows_and_stacked_totals(self):
        bar = self.fill_memo()
        first = self.rows()[0]
        self.page.on_message(LikeMessage(user="观众", count=1))
        like = self.rows()[-1]
        self.page.on_message(FansclubMessage(user="团员"))
        self.send(1, 3)
        self.page.on_message(LikeMessage(user="观众", count=2))
        self.settle()
        self.assertEqual(self.rows()[-2:], [first, like])
        self.assertEqual([first.count, like.count], [4, 3])
        self.assertEqual(len(self.rows()), 27)
        self.assertEqual(bar.value(), bar.maximum())
        self.memo._switch(1)
        self.memo._add_item("手动记录" * 25)
        self.memo.resize(380, 560)
        self.settle()
        self.assertEqual(self.rows()[-1].label.text(), "手动记录" * 25)
        self.assertEqual(bar.value(), bar.maximum())

    def test_reading_history_updates_in_place_and_resumes_in_activity_order(self):
        bar = self.fill_memo()
        tab = self.memo._main_tab
        first = self.rows()[0]
        bar.setValue(42)
        self.send(1)
        self.page.on_message(LikeMessage(user="新观众"))
        like = self.rows()[-1]
        self.send(1, 2)
        self.settle()
        self.assertEqual(bar.value(), 42)
        self.assertIs(self.rows()[0], first)
        self.assertEqual(first.count, 4)
        self.assertIn("2 项更新", tab._latest.text())
        tab._latest.click()
        self.settle()
        self.assertEqual(self.rows()[-2:], [like, first])
        self.assertEqual(bar.value(), bar.maximum())
        bar.setValue(0)
        self.page.on_message(LikeMessage(user="新观众"))
        bar.setValue(bar.maximum())
        self.assertIs(self.rows()[-1], like)
        self.page.on_message(FollowMessage(user="后来者"))
        self.settle()
        self.assertEqual(bar.value(), bar.maximum())

    def test_dismiss_and_clear_do_not_restore_stale_updates(self):
        bar = self.fill_memo()
        tab = self.memo._main_tab
        bar.setValue(0)
        self.send(1)
        self.rows()[0]._dismiss()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.settle()
        self.assertNotIn("项更新", tab._latest.text())
        tab._latest.click()
        self.assertEqual(len(self.rows()), 24)
        bar.setValue(0)
        self.send(1, 4)
        tab.clear_all()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.fill_memo()
        self.assertEqual(len(self.rows()), 25)
        self.assertEqual(self.rows()[0].count, 1)
        self.assertFalse(tab._latest.isEnabled())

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

    def test_masked_users_share_codes_across_tools_without_merging_unknowns(self):
        self.page.set_room("100")
        self.page._open_tool_deferred(next(m for m in get_tools() if m.name == "点播验证"))
        orders = self.page._open_wins["点播验证"]
        with tempfile.TemporaryDirectory() as d:
            orders.root = Path(d)
            for msg in [LikeMessage("***", "101"), FollowMessage("***", "101"), LikeMessage("***", "102"),
                        LikeMessage("***", "0"), LikeMessage("***", "-1"), ChatMessage("***", "101", "写平安"),
                        GiftMessage("***", "101", "玫瑰", 2001), StarGuardMessage("***", "101", msg_id="7"),
                        StarGuardMessage("***", "101", msg_id="7")]:
                self.page.on_message(msg)
            labels = [r.label.text() for r in self.rows()]
            self.assertEqual(len(labels), 7)
            self.assertTrue(all("A01" in labels[i] for i in (0, 1, 5, 6)))
            self.assertIn("A02", labels[2])
            self.assertIn("无标识", labels[3])
            self.assertIn("无标识", labels[4])
            self.assertEqual(len(orders.engine.queue), 1)
            self.assertIn("A01", orders.engine.queue[1].view.name)
            self.assertEqual(orders.engine.queue[1].view.text, "平安")
        self.page.set_room("200")
        self.page.on_message(LikeMessage("***", "101"))
        self.assertIn("A03", self.rows()[-1].label.text())
        self.assertEqual(self.rows()[-1].count, 1)

    def test_star_guard_filter_and_hook_precision(self):
        engine = QJSEngine()
        engine.evaluate("var window={},out='',console={log:s=>out+=s+'\\n'};")
        self.assertFalse(engine.evaluate(_HOOK_JS).isError())
        logs = engine.evaluate("""
            const stream=[], user={nickname:'***',id:9007199254740992,id_str:'9007199254740993'};
            stream.push({method:'WebcastLikeMessage',payload:{user}});
            stream.push({method:'WebcastRoomMessage',payload:{common:{user,describe:'恭喜 *** 开通星守护'}}});
            stream.push({method:'WebcastRoomMessage',payload:{content:'成为No.2本场1000贡献用户'}});
            out
        """)
        data = [_build(json.loads(s.removeprefix("DY_MSG:"))) for s in logs.toString().splitlines()]
        self.assertEqual([m.user_id for m in data], ["9007199254740993"]*2)
        self.assertIsInstance(data[-1], StarGuardMessage)
        self.settings["memo.guard.enabled"] = False
        self.page.on_message(data[-1])
        self.assertFalse(self.rows())

    def test_page_online_snapshot_matches_gift_and_rejects_unsafe_or_hidden_ids(self):
        engine = QJSEngine()
        engine.evaluate("var window={},out='',console={log:s=>out+=s+'\\n'};")
        self.assertFalse(engine.evaluate(_HOOK_JS).isError())
        result = engine.evaluate("""
            const stream=[], opaque={webcastUid:'never-log-this',nickname:'观众'};
            const rows=[{user:{idStr:'9007199254740993'},rank:'15'},{user:{id:9007199254740992}},
                        {user:{id:252},isHidden:true},{user:{id:84,isAnonymous:true}},
                        {user:{id:43,mysteryMan:2}},{user:opaque},{user:{id:99}},{user:{id:99}}];
            stream.push({method:'WebcastRoomUserSeqMessage',payload:{total:456,ranksList:rows,totalPvForAnchor:'1万'}});
            stream.push({method:'WebcastGiftMessage',payload:{user:opaque,gift:{name:'测试'},repeatEnd:1}});
            stream.push({method:'WebcastRoomUserSeqMessage',payload:{ranks_list:[],total:324}});
            out
        """)
        self.assertFalse(result.isError(), result.toString())
        self.assertNotIn("never-log-this", result.toString())
        online, present, empty = [_build(json.loads(s.removeprefix("DY_MSG:"))) for s in result.toString().splitlines()]
        self.assertEqual(online.current, 456)
        self.assertTrue(present.user_id)
        self.assertEqual(online.ranked_ids, {"9007199254740993", "99", present.user_id})
        self.assertEqual(online.positions["9007199254740993"].rank, 15)
        self.assertEqual(online.positions[present.user_id].label, "本批第 6 位")
        self.assertEqual(online.positions["99"].row, 7)
        self.assertEqual(empty.ranked_ids, set())

    def test_page_viewer_field_states_and_anonymous_display(self):
        engine = QJSEngine()
        engine.evaluate("var window={},out='',console={log:s=>out+=s+'\\n'};")
        self.assertFalse(engine.evaluate(_HOOK_JS).isError())
        result = engine.evaluate("""
            const stream=[], user={nickname:'正常昵称', desensitizedNickname:'正***', idStr:'789',
                                   displayId:'private-handle'};
            stream.push({method:'WebcastChatMessage',payload:{user,content:'问好'}});
            user.mysteryMan = 1;
            stream.push({method:'WebcastGiftMessage',payload:{user,gift:{name:'测试'},repeatEnd:1}});
            for (const override of [{mysteryMan:2}, {mysteryMan:true}, {isAnonymous:true},
                                    {displayId:"***"}, {mysteryMan:88}, {nickname:"正***"}]) {
                const person = Object.assign({},user,override);
                stream.push({method:'WebcastChatMessage',payload:{user:person,content:'问好'}});
            }
            stream.push({method:'WebcastChatMessage',payload:{user:{idStr:'456'},content:'问好'}});
            out
        """)
        self.assertNotIn('private-handle', result.toString())
        chat, present, *protected, missing = [_build(json.loads(s.removeprefix("DY_MSG:"))) for s in result.toString().splitlines()]
        self.assertEqual((chat.user, present.user, missing.user), ("正常昵称", "正常昵称", "***"))
        self.assertEqual([m.user for m in protected], ["正***"]*6)
        self.assertEqual((chat.user_id, present.user_id, missing.user_id), ("789", "789", "456"))
        self.assertTrue(chat.viewer_fields.has_display_id)
        self.assertEqual(chat.viewer_fields.mystery_state, 0)
        self.assertEqual(present.viewer_fields.mystery_state, 1)
        self.assertEqual([m.viewer_fields.mystery_state for m in protected], [2, -1, 1, 1, -1, 1])
        self.assertFalse(missing.viewer_fields.has_nickname)

    def test_picker_numeric_sort_search_and_selection(self):
        from PySide6.QtCore import Qt
        from orderlab.gift_picker import GiftPicker
        catalog = {k:{"price":v} for k,v in [("礼物10",10),("礼物2",2),("未知",None),("免费",0)]}
        with patch("orderlab.gift_picker.all_gifts",return_value=catalog):
            picker = GiftPicker(("礼物10",), self.memo)
        self.addCleanup(picker.deleteLater)
        picker.search.setText("礼物2")
        picker.grid.item(1).setSelected(True)
        for mode, expected in [(1,[0,2,10,None]), (2,[10,2,0,None]), (0,[10,2,None,0])]:
            picker.sort.setCurrentIndex(mode)
            self.assertEqual([picker.grid.item(i).data(Qt.UserRole+1) for i in range(4)], expected)
            self.assertEqual(set(picker.selected), {"礼物10","礼物2"})
        picker.search.clear()
        self.assertTrue(picker.grid.item(0).isSelected())
        self.assertIn("10 钻", picker.grid.item(0).text())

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
