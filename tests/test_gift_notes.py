import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from pages.tools_page import ToolsPage
from tools import get_tools, shutdown_all_tools
from util.gift_notes import GiftNotes, sample_notes
from util.models import (CONTROL_STATUS_FINISH, ChatMessage, ControlMessage, EmojiChatMessage,
                         EnterMessage, GiftMessage, GiftProgressMessage, LikeMessage,
                         OnlineMessage, RoomRankMessage)


def gift(uid="1", price=10, count=1, msg_id="", name="小满"):
    return GiftMessage(name, uid, "测试礼物", 0, count, 1, price, msg_id)


class NoteDataTests(unittest.TestCase):
    def test_online_snapshot_replaced_expires_and_does_not_change_activity(self):
        book = GiftNotes()
        book.apply(OnlineMessage(40, 150, frozenset({"1", "3"})), now=1)
        self.assertFalse(book.notes)
        one = book.apply(gift("1"), now=2).note
        two = book.apply(gift("2"), now=3).note
        book.apply(gift(""), now=4)
        self.assertEqual(set(book.visible_on_board(5)), {one})
        self.assertIsNone(book.apply(RoomRankMessage([{"user_id":"2"}]), now=6))
        book.apply(EnterMessage("小满", "2"), now=7)
        self.assertEqual(set(book.visible_on_board(7)), {one})
        book.apply(OnlineMessage(ranked_ids=frozenset({"2"})), now=8)
        self.assertEqual(set(book.visible_on_board(37.9)), {two})
        self.assertEqual((one.last_activity, two.last_activity), (2, 3))
        self.assertFalse(book.visible_on_board(38))
        book.apply(OnlineMessage(ranked_ids=frozenset({"1"})), now=40)
        book.apply(OnlineMessage(current=100), now=41)
        self.assertFalse(book.visible_on_board(41))

    def test_interaction_updates_only_on_new_events_for_existing_sender(self):
        book = GiftNotes()
        book.apply(LikeMessage("小满", "2"), now=0)
        self.assertFalse(book.notes)
        def combo(mid, count, end=0):
            return GiftMessage("小满", "1", "小心心", 209, count, end, 1, mid, "99")
        note = book.apply(combo("10", 1), now=1).note
        book.apply(combo("11", 1), now=2)
        self.assertEqual(note.last_activity, 1)
        book.apply(combo("12", 3), now=4)
        self.assertEqual(note.last_activity, 4)
        chat = ChatMessage("小满", "1", "下一首", msg_id="chat")
        book.apply(chat, now=8)
        book.apply(chat, now=9)
        book.apply(combo("13", 3, 1), now=12)
        book.apply(LikeMessage("小满", "2"), now=13)
        book.apply(LikeMessage("小满", ""), now=14)
        self.assertEqual((note.last_action, note.last_activity), ("弹幕", 8))
        self.assertEqual((len(note.chats), note.diamonds), (1, 3))
        book.apply(EmojiChatMessage("小满", "1", "emoji"), now=16)
        self.assertEqual(note.last_action, "表情弹幕")
        book.apply(LikeMessage("小满", "1", 3), now=20)
        self.assertEqual(note.last_action, "点赞")
        self.assertEqual(len(note.chats), 1)
        self.assertEqual([note.activity_text(t) for t in (21, 52, 81, 7221)],
                         ["最后互动 刚刚", "最后互动 32 秒前", "最后互动 1 分钟前", "最后互动 2 小时前"])

    def test_gifters_only_preserve_original_order_and_distinguish_names(self):
        book = GiftNotes()
        for uid in ("1", "2", "3", ""):
            book.receive(ChatMessage("小满", uid, "之前" + uid))
        self.assertFalse(book.notes)
        book.receive(gift("2"))
        book.receive(gift("1"))
        book.receive(ChatMessage("小满", "2", "之后"))
        self.assertEqual(len(book.notes), 2)
        self.assertEqual([x.text for x in book.notes["2"].history], ["之前2", "测试礼物", "之后"])
        self.assertEqual([x.text for x in book.notes["1"].chats], ["之前1"])
        self.assertEqual(book.ranked(2)[0], book.notes["2"])

    def test_missing_id_never_joins_by_name(self):
        book = GiftNotes()
        for uid in ("0", "", "***"):
            book.receive(gift(uid))
            book.receive(ChatMessage("小满", uid, "无法确认"))
        self.assertEqual(len(book.notes), 3)
        self.assertTrue(all(n.unidentified and not n.chats for n in book.notes.values()))

    def test_ranking_value_not_count_and_unknown_last(self):
        book = GiftNotes()
        with patch("util.models.get_diamonds", return_value=None):
            for message in (gift("1", 1, 30), gift("1", 10), gift("2", 39),
                            gift("3", None), gift("4", 0), gift("2", None)):
                book.receive(message)
        self.assertEqual([n.diamonds for n in book.ranked(0)], [40, 39, 0, None])
        self.assertEqual([n.diamonds for n in book.ranked(1)], [0, 39, 40, None])
        self.assertTrue(book.notes["2"].incomplete)
        self.assertEqual(book.notes["1"].gifts["测试礼物"], 31)
        with patch("util.models.get_diamonds", return_value=6):
            self.assertTrue(book.receive(gift("5", None)).estimate)

    def test_combo_and_duplicate_frames(self):
        book = GiftNotes()
        final = gift(msg_id="7", count=12)
        self.assertIsNone(book.receive(LikeMessage()))
        first = book.receive(GiftProgressMessage(final))
        self.assertEqual(first.provisional_count, 12)
        self.assertIsNone(first.diamonds)
        self.assertIsNone(book.receive(GiftProgressMessage(final)))
        chat = ChatMessage("小满", "1", "原话", msg_id="8")
        for msg in (chat, final, final, chat, GiftProgressMessage(final)):
            book.receive(msg)
        self.assertEqual(book.notes["1"].diamonds, 120)
        self.assertEqual(len(book.notes["1"].chats), 1)
        self.assertEqual(first.provisional_count, 0)
        self.assertEqual(first.gifts["测试礼物"], 12)
        self.assertEqual(len(first.history), 2)

    def test_groups_revise_in_place_keep_first_time_and_independent_gifts(self):
        book = GiftNotes()
        def send(group, count, final, number, price=7):
            event = GiftMessage("观众", "1", "冬日限定", 999991, count, final, price, str(number), group)
            return book.apply(event, f"t{number}", now=number)
        note = send("101", 1, 0, 1).note
        send("101", 5, 0, 2)
        send("102", 3, 0, 3)
        send("101", 4, 0, 4)
        self.assertEqual((note.gifts["冬日限定"], note.provisional_count, note.display_value), (8, 8, 56))
        self.assertIsNone(note.diamonds)
        send("102", 3, 1, 6)
        self.assertEqual((note.diamonds, note.provisional_count), (21, 5))
        send("101", 10, 1, 88, None)
        self.assertEqual(note.history[0].clock, "t1")
        self.assertEqual(note.history[0].value, 70)
        self.assertEqual((note.diamonds, note.provisional_count, note.provisional_value), (91, 0, 0))
        self.assertEqual(send("101", 10, 1, 89).action, "重复跳过")
        self.assertEqual(send("101", 2, 0, 90).action, "重复跳过")
        send("", 1, 1, 91)
        send("", 1, 1, 92)
        self.assertEqual(note.gifts["冬日限定"], 15)

    def test_without_group_preserves_distinct_sends_and_separates_missing_users(self):
        book = GiftNotes()
        one = GiftMessage("***", "1", "灯牌", 685, 1, 0, 1)
        note = book.apply(one, now=1).note
        book.apply(one, now=18)
        book.apply(GiftMessage("***", "1", "灯牌", 685, 1, 1, 1), now=19)
        self.assertEqual((note.diamonds, note.provisional_count, note.gifts["灯牌"]), (1, 1, 2))
        for i in range(2):
            book.receive(GiftMessage("***", "", "灯牌", 685, 1, 0, 1))
        self.assertEqual(len(book.notes), 3)
        self.assertIsNone(book.receive(ChatMessage("***", "", "不要串卡")))

    def test_unknown_gift_ranks_after_priced_and_acquires_final_value(self):
        book = GiftNotes()
        book.receive(gift("2", 7))
        item = book.receive(GiftMessage("小满", "1", "新年限定", 999999, 1, 0))
        self.assertIn("缺价", item.amount)
        self.assertEqual(item.gifts["新年限定"], 1)
        self.assertIs(book.ranked(0)[-1], item)
        book.receive(GiftMessage("小满", "1", "新年限定", 999999, 1, 1, 50))
        self.assertEqual(item.amount, "50 钻")
        self.assertIs(book.ranked(0)[0], item)

    def test_replay_multiple_increments_and_one_sided_group(self):
        book = GiftNotes()
        for i, count in enumerate([1, 3, 6, 9, 12, 15, 16, 18]):
            msg = GiftMessage("***", "1", "为你闪耀", 860, count, 0, 9, str(i+1))
            g = book.apply(GiftProgressMessage(msg), now=10+i).note
            self.assertEqual(g.gifts["为你闪耀"], count)
        book.apply(GiftMessage("***", "1", "为你闪耀", 860, 18, 1, 9, "9", "771"), now=20)
        self.assertEqual((len(g.history), g.provisional_count, g.diamonds), (1, 0, 162))
        book.apply(GiftMessage("***", "1", "为你闪耀", 860, 2, 0, 9, "10", "772"), now=30)
        book.apply(GiftMessage("***", "1", "为你闪耀", 860, 3, 1, 9, "11"), now=34)
        self.assertEqual((len(g.history), g.gifts["为你闪耀"], g.provisional_count), (2, 21, 0))

    def test_sample_real_aggregation_and_full_text_search(self):
        book = sample_notes()
        self.assertEqual([n.diamonds for n in book.ranked(0)], [1956, 1040, 708, 398, 198, 52])
        self.assertEqual(len(book.ranked(3)[0].chats), 16)
        self.assertEqual(book.ranked(2)[0].name, "小满")
        self.assertTrue(book.ranked(0)[0].matches("毕业"))


class NotesPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance()
        cls.owns_app = cls.app is None
        if cls.owns_app:
            cls.app = QApplication(["notes-test", "-platform", "offscreen"])

    @classmethod
    def tearDownClass(cls):
        if cls.owns_app:
            cls.app.shutdown()

    def setUp(self):
        self.enterContext(patch("util.theme.on_change"))
        self.output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("tools.notes_tool.log_dir", return_value=self.output))
        self.enterContext(patch("tools.tool_common._TOOLS_PAGE"))
        self.page = ToolsPage()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(shutdown_all_tools)
        self.page._open_tool_deferred(next(t for t in get_tools() if t.name == "弹幕便签"))
        self.win = self.page._open_wins["弹幕便签"]
        self.app.processEvents()

    def test_presence_timer_and_teardown_do_not_change_queue_or_keep_old_ids(self):
        w = self.win
        self.assertTrue(w.cards[0].presence.listed)
        self.assertEqual(w.cards[3].presence.elapsed, "最后互动 32 秒前")
        self.assertFalse(w._presence_timer.isActive())
        self.page.set_room("123")
        self.assertTrue(w._presence_timer.isActive())
        uid = "private-sender"
        snapshot = OnlineMessage(ranked_ids=frozenset({uid, "private-spectator"}))
        self.page.on_message(gift(uid))
        self.page.on_message(gift("other"))
        w.refresh()
        card, other = w.cards
        card.edit.setText("手写批注")
        card.add.click()
        card.edit.setText("还在输入")
        first = w.book.queue.pending[0]
        self.assertEqual(card.presence.label, "状态未知")
        self.page.on_message(snapshot)
        self.assertEqual(card.presence.label, "在线榜可见")
        self.assertEqual(other.presence.label, "状态未知")
        self.assertIn("1 / 2", w.stats.toolTip())
        card.note.last_activity -= 32
        w._presence_timer.timeout.emit()
        self.assertIn("32 秒前", card.presence.elapsed)
        self.page.on_message(LikeMessage("小满", uid))
        w._presence_timer.timeout.emit()
        self.assertEqual(card.presence.elapsed, "最后互动 刚刚")
        w.book.rank_at -= 31
        w._presence_timer.timeout.emit()
        self.assertEqual(card.presence.label, "状态未知")
        self.assertIs(first, w.book.queue.pending[0])
        self.assertEqual(card.edit.text(), "还在输入")
        self.assertEqual(len(w.book.notes), 2)
        self.page.on_message(snapshot)
        audit = w.audit
        w.close()
        self.assertFalse(w._presence_timer.isActive())
        report = audit.summary.read_text("utf-8-sig") + audit.details.read_text("utf-8")
        self.assertIn("在线榜    收到 2 次", report)
        self.assertIn("最多匹配 1 位送礼观众", report)
        self.assertNotIn(uid, report)
        self.assertNotIn("private-spectator", report)
        w.show()
        self.app.processEvents()
        self.assertFalse(card.presence.listed)
        self.page.on_message(snapshot)
        self.page.set_room("456")
        self.page.on_message(gift(uid))
        w.refresh()
        self.assertFalse(w.cards[0].presence.listed)
        self.page.on_message(snapshot)
        self.page.on_message(ControlMessage(status=CONTROL_STATUS_FINISH))
        self.assertEqual(w.cards[0].presence.label, "看播结束")
        self.assertFalse(w._presence_timer.isActive())

    def test_online_rank_is_distinct_from_gift_order_and_follows_only_current_snapshot(self):
        w = self.win
        self.page.set_room("123")
        self.page.on_message(OnlineMessage.from_rows(900, 1500, [("a", 7, 1), ("b", None, 3)]))
        self.page.on_message(gift("a", 50))
        self.page.on_message(gift("b", 20))
        w.refresh()
        a, b = w.cards
        self.assertEqual((a.rank, a.presence.label), (1, "在线榜可见 · 第 7 位"))
        self.assertEqual((b.rank, b.presence.label), (2, "在线榜可见 · 本批第 3 位"))
        self.assertIn("没有提供全榜名次", b.presence.toolTip())
        w.sort_by(1)
        self.assertEqual((a.rank, a.presence.label), (2, "在线榜可见 · 第 7 位"))
        self.page.on_message(OnlineMessage.from_rows(300, 1600, [("a", 4, 1)]))
        self.assertEqual(a.presence.label, "在线榜可见 · 第 4 位")
        self.assertEqual(b.presence.label, "状态未知")
        w.book.rank_at -= 31
        w._presence_timer.timeout.emit()
        self.assertEqual(a.presence.label, "状态未知")
        self.assertNotIn("第 4 位", a.presence.toolTip())

    def test_viewer_can_test_mention_without_sending_or_losing_private_notes(self):
        from concurrent.futures import Future
        w = self.win
        self.page.set_room("123")
        self.page.on_message(gift("334", name="小雨", msg_id="823"))
        w.refresh()
        card = w.cards[0]
        card.edit.setText("不要公开")
        self.assertTrue(card.reply_btn.isVisible())
        self.assertIn("@", card.reply_btn.text())
        card.reply_btn.click()
        self.assertTrue(card.reply_edit.isVisible())
        self.assertFalse(card.reply_edit.text())
        future = Future()
        with patch("tools.notes_tool.replies.prepare", return_value=future) as prepare:
            QTest.keyClick(card.reply_edit, Qt.Key_Return)
            prepare.assert_not_called()
            card.reply_submit.click()
            self.assertFalse(card.reply_submit.isEnabled())
            prepare.assert_called_once_with("123", "334", "小雨", "", ["823"], False,
                                            chats=[], gifts=["测试礼物"])
            future.set_result("已打开资料卡，请点 @，未发送")
            w._poll_reply()
            self.assertIn("未发送", card.reply_result.text())
        card.reply_edit.setText("待确认回复")
        card.reply_cancel.click()
        self.assertEqual(card.edit.text(), "不要公开")
        self.assertFalse(w.book.queue.pending)
        card.reply_btn.click()
        self.assertEqual(card.reply_edit.text(), "待确认回复")
        audit = w.audit
        audit.record_reply("网页已选中该观众，未发送")
        audit.record_reply("网页已有草稿，未覆盖")
        audit.record_reply("近期公屏未找到该观众，等待新互动再试")
        audit.record_reply("网页未找到小雨的弹幕")
        self.page.set_room("")
        log = audit.details.read_text(encoding="utf-8") + audit.summary.read_text(encoding="utf-8-sig")
        self.assertIn("网页选中观众 1 次，需手动点 @ 1 次，待检查 1 次", log)
        self.assertIn("已有草稿 1 次，未找到近期记录 1 次", log)
        for secret in ("不要公开", "待确认回复", "小雨"):
            self.assertNotIn(secret, log)

    def test_reply_copy_copies_only_body_after_explicit_click(self):
        self.page.set_room("123")
        self.page.on_message(gift("334", name="小雨"))
        self.page.on_message(gift("335", name="***"))
        self.win.refresh()
        for card in self.win.cards:
            with patch("tools.note_card.QApplication") as app:
                card.reply_btn.click()
                card.reply_copy.click()
                self.assertEqual(card.reply_result.text(), "请先填写回复正文")
                card.reply_edit.setText("谢谢你的支持")
                app.clipboard.assert_not_called()
                card.reply_copy.click()
                app.clipboard.return_value.setText.assert_called_once_with("谢谢你的支持")
                self.assertIn("已复制正文", card.reply_result.text())

    def test_scroll_inside_card_search_select_and_compact_window(self):
        w = self.win
        self.assertEqual(len(w.cards), 6)
        self.assertNotEqual(w.cards[3].name, w.cards[5].name)
        w.sort_menu.actions()[1].trigger()
        self.assertEqual(w.cards[0].note.diamonds, 52)
        w.only_chats.click()
        self.assertEqual(len(w.cards), 5)
        w.resize(390, 610)
        self.app.processEvents()
        self.assertTrue(w.compact_filter.isChecked())
        w.compact_filter.trigger()
        self.assertEqual(len(w.cards), 6)
        w.search.setText("毕业")
        self.app.processEvents()
        self.assertEqual(len(w.cards), 1)
        card = w.cards[0]
        chats = card.chats
        self.assertEqual(chats.model().rowCount(), 16)
        target = chats.model().index(9, 0)
        rect = chats.visualRect(target)
        self.assertTrue(chats.viewport().rect().contains(rect.center()))
        QTest.mouseClick(chats.viewport(), Qt.LeftButton, pos=rect.center())
        self.assertIn("毕业", card.edit.text())
        self.assertIsNone(w.details)
        card.edit.setText("已写好")
        bar = chats.verticalScrollBar()
        before = bar.maximum(), bar.value()
        self.assertGreater(before[0], 0)
        for _ in range(2):
            w.queue_btn.click()
            self.app.processEvents()
        self.assertEqual(before, (bar.maximum(), bar.value()))
        w.search.setText("已写好")
        self.assertEqual(w.cards[0].note.remark, "已写好")
        w.search.setText("没有这条弹幕")
        self.assertTrue(w.empty.isVisible())

    def test_room_changes_clear_sample_and_do_not_mix_sessions(self):
        w = self.win
        w.cards[0].gift_button.click()
        self.assertEqual(w.details.table.rowCount(), 7)
        w.details.each.click()
        self.assertEqual(w.details.table.rowCount(), 8)
        self.page.set_room("123")
        self.assertIsNone(w.details)
        self.assertFalse(w.cards)
        self.assertFalse(w.book.queue.done or w.book.queue.pending)
        self.page.on_message(ChatMessage("***", "1", "<b>改成平安</b>"))
        self.page.on_message(gift(name="***"))
        w.refresh()
        self.assertEqual(len(w.cards), 1)
        self.assertIn("A01", w.cards[0].name)
        self.assertEqual(w.cards[0].chats.model().index(0, 0).data(), "<b>改成平安</b>")
        w.cards[0].add.click()
        self.assertTrue(w.book.queue.pending)
        self.page.set_room("")
        self.assertEqual(len(w.cards), 1)
        self.page.set_room("456")
        self.assertFalse(w.cards or w.book.queue.pending)
        self.page.on_message(gift("1"))
        w.refresh()
        self.assertEqual(w.cards[0].note.chats, [])

    def test_scroll_many_messages_follow_only_at_bottom_and_keep_identity(self):
        w = self.win
        self.page.set_room("88")
        self.page.on_message(gift("1", 10))
        self.page.on_message(gift("2", 1))
        for i in range(220):
            self.page.on_message(ChatMessage("小满", "1", f"第{i}条" + "长弹幕"*12))
        w.refresh()
        self.app.processEvents()
        card = w.cards[0]
        bar = card.chats.verticalScrollBar()
        self.assertGreater(bar.maximum(), 200)
        self.assertEqual(bar.value(), bar.maximum())
        bar.setValue(80)
        card.edit.setText("保留批注")
        self.page.on_message(ChatMessage("小满", "1", "新消息"))
        self.page.on_message(gift("2", 100))
        w.refresh()
        self.app.processEvents()
        self.assertIs(w.cards[1], card)
        self.assertEqual(card.edit.text(), "保留批注")
        self.assertEqual(bar.value(), 80)
        self.assertIn("1 条新弹幕", card.latest.text())
        card.latest.click()
        self.page.on_message(ChatMessage("小满", "1", "继续跟随"))
        w.refresh()
        self.app.processEvents()
        self.assertEqual(bar.value(), bar.maximum())
        self.assertFalse(card.latest.isEnabled())

    def test_live_gift_detail_only_and_incremental_updates(self):
        w = self.win
        self.page.set_room("88")
        for i in range(50):
            self.page.on_message(gift(count=i+1))
        w.refresh()
        card = w.cards[0]
        card.gift_button.click()
        table = w.details.table
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 1).text(), "1275")
        w.details.each.click()
        self.app.processEvents()
        self.assertEqual(table.rowCount(), 50)
        self.assertEqual(table.item(0, 2).text(), "50")
        table.verticalScrollBar().setValue(300)
        self.page.on_message(ChatMessage("小满", "1", "只在便签显示"))
        self.page.on_message(gift(count=51))
        w.refresh()
        self.app.processEvents()
        self.assertEqual(table.rowCount(), 51)
        self.assertEqual(table.item(0, 2).text(), "51")
        self.assertEqual(table.item(1, 2).text(), "50")
        self.assertEqual(table.verticalScrollBar().value(), 300 + table.rowHeight(0))
        self.assertEqual(len(card.note.chats), 1)
        w.details.close()

    def test_repeat_move_mark_and_restore_per_performance(self):
        w = self.win
        self.page.set_room("77")
        for uid in ("1", "2"):
            self.page.on_message(gift(uid))
        w.refresh()
        first, second = w.cards
        first.edit.setText("节目甲")
        QTest.keyClick(first.edit, Qt.Key_Return)
        self.assertEqual(first.edit.text(), "")
        second.edit.setText("节目乙")
        second.add.click()
        panel, queue = w.panel, w.book.queue
        a, b = queue.pending
        panel.repeat(a)
        c = queue.pending[-1]
        self.assertIsNot(a, c)
        self.assertIs(a.viewer, c.viewer)
        self.assertEqual(c.title, "节目甲")
        w.sort_by(1)
        self.page.on_message(gift("2", 500))
        w.refresh()
        self.assertEqual(queue.pending, [a, b, c])
        panel.widgets[b].findChildren(QPushButton, "move")[0].click()
        self.assertEqual(queue.pending, [b, a, c])
        panel.widgets[a].findChild(QPushButton, "finish").click()
        self.assertEqual(queue.pending, [b, c])
        self.assertEqual(queue.done, [a])
        self.assertIn("已演完 1 次", first.status.text())
        self.assertIn("第 2 位", first.status.text())
        panel.done.click()
        self.assertIn(a, panel.widgets)
        panel.widgets[a].findChild(QPushButton, "finish").click()
        self.assertEqual(queue.pending, [b, a, c])
        self.assertFalse(queue.done)
        panel.move(c, 0)
        panel.remove(a)
        self.assertEqual(queue.pending, [c, b])

    def simulate_drag(self, source, start, target, *, cancel=False, on_move=None):
        panel = self.win.panel
        QTest.mousePress(source, Qt.LeftButton, pos=start)
        QTest.mouseMove(source, start + QPoint(26, 1))
        self.app.processEvents()
        self.assertTrue(panel.dragging)
        pt = target(panel)
        QTest.mouseMove(panel, pt)
        if on_move:
            on_move(panel)
        if cancel:
            QTest.keyClick(self.win, Qt.Key_Escape)
        QTest.mouseRelease(panel, Qt.LeftButton, pos=pt)
        self.app.processEvents()
        self.assertFalse(panel.marker.isVisible() or panel.dragging or panel._scroll_timer.isActive())

    def test_quick_drop_without_intermediate_move_and_room_switch(self):
        w = self.win
        w.resize(1356, 794)
        self.app.processEvents()
        view, panel = w.cards[0].chats, w.panel
        start = view.visualRect(view.rows.index(view.rows.length-1, 0)).center()
        prior = list(w.book.queue.pending)
        QTest.mousePress(view.viewport(), Qt.LeftButton, pos=start)
        QTest.mouseRelease(panel, Qt.LeftButton, pos=panel.drop_tip.geometry().center())
        self.assertEqual(w.book.queue.pending[:-1], prior)
        self.assertEqual(w.book.queue.pending[-1].title, view.rows.lines[-1].text)
        QTest.mousePress(view.viewport(), Qt.LeftButton, pos=start)
        QTest.mouseMove(view.viewport(), start + QPoint(27, 0))
        self.assertTrue(panel.dragging)
        self.page.set_room("2323")
        QTest.mouseRelease(panel, Qt.LeftButton, pos=panel.drop_tip.geometry().center())
        self.assertFalse(panel.dragging)
        self.assertFalse(w.book.queue.pending)
        self.assertFalse(panel.marker.isVisible())

    def test_drag_chat_between_entries_keeps_original_and_draft(self):
        w = self.win
        w.resize(1356, 794)
        self.app.processEvents()
        queue, card = w.book.queue, w.cards[0]
        old = list(queue.pending)
        card.edit.setText("未提交的批注")
        lines = card.note.chats.copy()
        view = card.chats
        start = view.visualRect(view.rows.index(len(lines)-2, 0)).center()
        self.assertTrue(view.viewport().rect().contains(start))
        before_second = lambda p: p.widgets[old[1]].mapTo(p, QPoint(40, 6))
        hint = []
        self.simulate_drag(view.viewport(), start, before_second,
                           on_move=lambda p: hint.append((p.marker.isVisible(), p.drop_tip.text())))
        self.assertEqual(hint, [(True, "松开排到第 2 位")])
        entry = queue.pending[1]
        self.assertIs(entry.viewer, card.note)
        self.assertEqual(entry.title, lines[-2].text)
        self.assertEqual(queue.pending, [old[0], entry, *old[1:]])
        self.assertEqual(card.edit.text(), "未提交的批注")
        self.assertEqual(card.note.chats, lines)
        # 移动的是已排节目，不能复制一份。
        grip = w.panel.widgets[entry].findChild(QLabel, "pos")
        self.simulate_drag(grip, grip.rect().center(), lambda p: p.drop_tip.geometry().center())
        self.assertEqual(queue.pending, [*old, entry])
        grip = w.panel.widgets[entry].findChild(QLabel, "pos")
        self.simulate_drag(grip, grip.rect().center(), lambda p: p.widgets[old[0]].mapTo(p, QPoint(40, 6)))
        self.assertEqual(queue.pending, [entry, *old])

    def test_drag_narrow_cancel_and_restore_scroll(self):
        w = self.win
        w.resize(390, 680)
        self.app.processEvents()
        view = w.cards[0].chats
        bar = view.verticalScrollBar()
        bar.setValue(89)
        before = bar.maximum(), bar.value()
        start = view.visualRect(view.rows.index(5, 0)).center()
        self.assertTrue(view.viewport().rect().contains(start))
        queue = w.book.queue
        old = list(queue.pending)
        w.panel.done.click()
        tail = lambda p: p.drop_tip.geometry().center()
        self.simulate_drag(view.viewport(), start, tail, cancel=True)
        self.assertEqual(old, queue.pending)
        self.assertTrue(w.panel.done.isChecked())
        self.assertFalse(w.panel.isVisible())
        self.simulate_drag(view.viewport(), start, tail)
        self.assertEqual(queue.pending[:-1], old)
        self.assertEqual(queue.pending[-1].title, view.rows.lines[5].text)
        self.assertTrue(w.scroll.isVisible())
        self.assertEqual((bar.maximum(), bar.value()), before)

    def test_drag_to_empty_and_scroll_long_queue(self):
        w = self.win
        self.page.set_room("812")
        self.page.on_message(ChatMessage("小满", "1", "演一段"))
        self.page.on_message(gift())
        w.resize(1080, 580)
        w.refresh()
        self.app.processEvents()
        panel, queue = w.panel, w.book.queue
        view = w.cards[0].chats
        start = view.visualRect(view.rows.index(0, 0)).center()
        self.simulate_drag(view.viewport(), start, lambda p: p.scroll.geometry().center())
        self.assertEqual([e.title for e in queue.pending], ["演一段"])
        for i in range(15):
            queue.add(w.cards[0].note, f"节目{i}")
        panel.render(False)
        self.app.processEvents()
        edge = lambda p: p.scroll.viewport().mapTo(p, QPoint(50, p.scroll.viewport().height()-4))
        old = queue.pending.copy()
        self.simulate_drag(view.viewport(), start, edge, on_move=lambda p: p._scroll_drag(), cancel=True)
        self.assertGreater(panel.scroll.verticalScrollBar().value(), 0)
        self.assertEqual(queue.pending, old)

    def test_manual_from_collapsed_queue_without_gifts_or_chat(self):
        w = self.win
        self.page.set_room("812")
        w.resize(390, 675)
        w.activateWindow()
        self.app.processEvents()
        panel, queue = w.panel, w.book.queue
        self.assertFalse(panel.isVisible())
        QTest.keyClick(w.search, Qt.Key_N, Qt.ControlModifier)
        self.app.processEvents()
        self.assertTrue(panel.isVisible())
        dialog = panel.manual_dialog
        self.assertFalse(dialog.pick.isEnabled())
        dialog.title.setText("  ")
        self.assertFalse(dialog.confirm.isEnabled())
        dialog.title.setText("  开场舞  ")
        QTest.keyClick(dialog.title, Qt.Key_Return)
        self.assertIsNone(panel.manual_dialog)
        first, = queue.pending
        self.assertTrue(first.manual)
        self.assertEqual(first.title, "开场舞")
        self.assertEqual(panel.viewer_name(first.viewer), "未填观众")
        panel.manual.click()
        dialog = panel.manual_dialog
        dialog.name.setText("  小满  ")
        dialog.position.setCurrentIndex(dialog.position.findData(0))
        dialog.count.setValue(10)
        dialog.confirm.click()
        self.assertEqual(len(set(queue.pending)), 11)
        self.assertIs(queue.pending[-1], first)
        self.assertTrue(all(e.title == "节目待定" and e.viewer.name == "小满" for e in queue.pending[:-1]))
        self.assertFalse(w.cards or w.book.notes)
        entry = queue.pending[0]
        panel.edit(entry)
        dialog = panel.manual_dialog
        dialog.title.setText("写长乐未央")
        dialog.confirm.click()
        self.assertEqual(entry.title, "写长乐未央")
        self.assertEqual(queue.pending[1].title, "节目待定")
        panel.change_state(entry, False)
        self.assertEqual(len(queue.pending), 10)
        self.assertIn("小满", panel.recent.text())
        panel.undo.click()
        self.assertIs(queue.pending[0], entry)
        panel.repeat(entry)
        self.assertTrue(queue.pending[-1].manual)
        self.assertIsNot(queue.pending[-1], entry)
        w.refresh()
        self.assertEqual(len(panel.widgets), 12)

    def test_manual_explicit_link_only_and_live_refresh(self):
        w = self.win
        self.page.set_room("812")
        panel, queue = w.panel, w.book.queue
        panel.manual.click()
        dialog = panel.manual_dialog
        dialog.name.setText("小满")
        self.page.on_message(gift("1", 12))
        w.refresh()
        self.assertTrue(dialog.pick.isEnabled())
        dialog.confirm.click()
        original = w.book.notes["1"]
        entry, = queue.pending
        self.assertIsNot(entry.viewer, original)
        panel.edit(entry)
        dialog = panel.manual_dialog
        dialog.populate()
        dialog.menu.actions()[0].trigger()
        self.assertIs(dialog.selected, original)
        self.page.on_message(gift("2", 35))
        w.refresh()
        self.assertIs(dialog.selected, original)
        self.assertIn("01", dialog.name.text())
        dialog.confirm.click()
        self.assertIs(entry.viewer, original)
        self.assertIn("第 1 位", w._by_viewer[original].status.text())
        panel.change_state(entry, False)
        self.assertIn("已演完 1 次", w._by_viewer[original].status.text())
        self.assertTrue(panel.done.isChecked())
        panel.manual.click()
        dialog = panel.manual_dialog
        dialog.populate()
        dialog.menu.actions()[1].trigger()
        dialog.name.setText("小满")
        self.assertIsNone(dialog.selected)
        dialog.confirm.click()
        self.assertTrue(panel.pending.isChecked())
        self.assertNotIn(queue.pending[0].viewer, w.book.notes.values())
        self.assertEqual([note.diamonds for note in w.book.notes.values()], [12, 35])
        self.assertEqual(sum(len(note.history) for note in w.book.notes.values()), 2)

    def test_manual_offline_switch_cancel_and_new_room(self):
        w = self.win
        panel = w.panel
        sample = w.book
        sample_action, offline_action = w.source.menu().actions()
        offline_action.trigger()
        self.assertTrue(panel.isVisible())
        self.assertFalse(w.scroll.isVisible())
        self.assertFalse(w.cards or w.book.queue.pending or w.book.queue.done)
        panel.manual.click()
        panel.manual_dialog.title.setText("取消")
        QTest.keyClick(panel.manual_dialog, Qt.Key_Escape)
        self.assertFalse(w.book.queue.pending)
        panel.manual.click()
        panel.manual_dialog.title.setText("舞蹈")
        panel.manual_dialog.confirm.click()
        sample_action.trigger()
        self.assertIs(w.book, sample)
        self.assertEqual(len(w.book.queue.pending), 3)
        offline_action.trigger()
        self.assertEqual([e.title for e in w.book.queue.pending], ["舞蹈"])
        panel.manual.click()
        panel.manual_dialog.title.setText("不带入新房")
        self.page.set_room("812")
        self.assertIsNone(panel.manual_dialog)
        self.assertIsNone(w.offline_book)
        self.assertIs(w.source.menu(), w.log_menu)
        self.assertTrue(w.search.isVisible())
        self.assertFalse(w.book.queue.pending)
        panel.manual.click()
        panel.manual_dialog.name.setText("小满")
        self.page.set_room("123")
        self.assertIsNone(panel.manual_dialog)
        self.assertFalse(w.book.queue.pending)

    def test_drag_manual_entry_in_mixed_queue(self):
        w = self.win
        w.resize(1170, 750)
        panel = w.panel
        panel.manual.click()
        dialog = panel.manual_dialog
        dialog.title.setText("返场")
        dialog.position.setCurrentIndex(dialog.position.findData(1))
        dialog.confirm.click()
        self.app.processEvents()
        queue = w.book.queue
        entry = queue.pending[1]
        number = panel.widgets[entry].findChild(QLabel, "pos")
        self.simulate_drag(number, number.rect().center(), lambda p: p.drop_tip.geometry().center())
        self.assertIs(queue.pending[-1], entry)
        self.assertEqual(entry.title, "返场")
        self.assertIn("手动", panel.widgets[entry].findChild(QLabel, "hint").text())

    def test_automatic_report_observes_the_real_receipts_without_viewer_data(self):
        w = self.win
        self.assertIsNone(w.audit)
        self.assertFalse((self.output / "notes").exists())
        self.page.set_room("812")
        self.assertIn("记录中", w.source.text())
        u1, u2, name = "private-id-1", "private-id-2", "测试同名昵称"
        chat = ChatMessage(name, u1, "私密文本", msg_id="private-chat-id")
        end = gift(u1, 6, 8, "private-gift-id", name)
        for msg in (chat, chat, gift(u2, name=name), GiftProgressMessage(gift(u1, 6, 7, name=name)),
                    end, end, ChatMessage(name, u1, "后续内容"), ChatMessage("匿名用户", "hidden-uid", "别名"),
                    gift("hidden-uid", name="匿名用户"), ChatMessage("***", "", "不应串人"),
                    gift("", name="***"), gift("", name="***")):
            self.page.on_message(msg)
        audit = w.audit
        self.assertTrue(audit.summary.exists())
        w.mark_now()
        self.assertIn("已标记", w.source.text())
        self.page.set_room("")
        self.assertIn("上场日志", w.source.text())
        self.assertFalse(w.mark_action.isEnabled())
        lines = audit.details.read_text(encoding="utf-8")
        summary = audit.summary.read_text(encoding="utf-8-sig")
        for private in (name, u1, u2, "私密文本", "后续内容", "private-chat-id", "private-gift-id",
                        "hidden-uid", "匿名用户", "别名", "不应串人"):
            self.assertNotIn(private, lines + summary)
        events = [json.loads(line) for line in lines.splitlines()]
        self.assertEqual([e["序"] for e in events], list(range(1, len(events)+1)))
        self.assertEqual([e["事件"] for e in events[-2:]], ["手动标记", "结束"])
        self.assertEqual(events[-1]["原因"], "结束看播")
        self.assertNotEqual(events[3]["观众"], events[5]["观众"])
        self.assertNotEqual(events[3]["便签"], events[5]["便签"])
        self.assertEqual(events[3]["昵称编号"], events[5]["昵称编号"])
        self.assertEqual(events[1]["观众"], events[5]["观众"])
        self.assertEqual(events[4]["找回弹幕"], 1)
        self.assertTrue(events[4]["暂记"])
        self.assertFalse(events[5]["暂记"])
        self.assertEqual(events[4]["卡内序号"], events[5]["卡内序号"])
        self.assertEqual(events[5]["此前过程最大件数"], 7)
        self.assertEqual(events[5]["本笔钻数"], 48)
        self.assertEqual(events[7]["已关联弹幕"], 2)
        self.assertTrue(events[8]["匿名"])
        self.assertEqual(events[8]["观众"], events[9]["观众"])
        self.assertIsNone(events[10]["观众"])
        self.assertNotEqual(events[11]["便签"], events[12]["便签"])
        self.assertIn("1 组非匿名昵称", summary)
        self.assertIn("2 位观众送礼时共找回 2 条弹幕", summary)
        self.assertIn("忽略重复弹幕 1 条、重复礼物 1 笔", summary)
        self.assertIn("计入 5 笔共 12 件", summary)
        self.assertIn("单列 2 笔礼物", summary)
        self.assertEqual(len(w.book.notes), 5)
        self.assertEqual(w.book.notes[u1].diamonds, 48)

    def test_name_and_id_diagnostics_preserve_only_field_states(self):
        from listener import LiveProtobuf as pb
        self.page.set_room("812")
        packet = pb.LiveResponse()
        chat = pb.ChatMessage(content="私密消息")
        chat.user.id_str = "9007199254740987"
        chat.user.display_id = "private-handle"
        chat.user.mystery_man = 1
        chat.user.nickname = "正常昵称"
        chat.user.desensitized_nickname = "正***"
        packet.messagesList.add(method="WebcastChatMessage", payload=chat.SerializeToString())
        gift_msg = pb.GiftMessage(repeatEnd=0)
        gift_msg.gift.name = "新礼"
        gift_msg.user.CopyFrom(chat.user)
        gift_msg.user.is_anonymous = True
        packet.messagesList.add(method="WebcastGiftMessage", payload=gift_msg.SerializeToString())
        chat.user.Clear()
        chat.user.webcast_uid = "private-backup"
        chat.user.nickname = "已***"
        chat.user.display_id = "***"
        packet.messagesList.add(method="WebcastChatMessage", payload=chat.SerializeToString())
        chat.user.nickname = ""
        packet.messagesList.add(method="WebcastChatMessage", payload=chat.SerializeToString())
        _, messages = pb.try_parse_viewer_frame(pb.PushFrame(payload=packet.SerializeToString()).SerializeToString())
        self.assertEqual([m.gift.user if isinstance(m, GiftProgressMessage) else m.user for m in messages],
                         ["正常昵称", "正***", "已***", "***"])
        for msg in messages:
            self.page.on_message(msg)
        audit = self.win.audit
        self.page.set_room("")
        lines = audit.details.read_text(encoding="utf-8")
        summary = audit.summary.read_text(encoding="utf-8-sig")
        for value in ("9007199254740987", "private-handle", "private-backup", "正常昵称", "正***", "已***", "私密消息"):
            self.assertNotIn(value, lines + summary)
        rows = [json.loads(line) for line in lines.splitlines()][1:-1]
        self.assertEqual([e["原昵称状态"] for e in rows], ["未遮挡", "未遮挡", "已遮挡", "缺失"])
        self.assertEqual([e["标识来源"] for e in rows], ["用户ID", "用户ID", "备用标识", "备用标识"])
        self.assertEqual([e["有可用抖音号"] for e in rows], [True, True, False, False])
        self.assertEqual([e["匿名标志"] for e in rows], [False, True, False, False])
        self.assertEqual([e["mystery_man"] for e in rows], [1, 1, 0, 0])
        self.assertIn("状态 1 共 2 条", summary)
        self.assertEqual(rows[0]["观众"], rows[1]["观众"])
        self.assertEqual(rows[2]["观众"], rows[3]["观众"])
        self.assertEqual(rows[1]["找回弹幕"], 1)
        self.assertIn("原昵称未遮挡但本机遮挡 1 条", summary)

    def test_log_segments_show_late_close_reopen_and_room_change(self):
        w = self.win
        w.close()
        self.page.set_room("812")
        self.page.on_message(gift("1"))
        self.assertIsNone(w.audit)
        w.show()
        self.app.processEvents()
        first = w.audit
        self.assertIsNotNone(first)
        self.page.on_message(gift("2"))
        w.close()
        self.assertEqual(first.stopped, "关闭便签")
        self.page.on_message(gift("3"))
        self.assertEqual(first.counts["计入笔数"], 1)
        w.show()
        self.app.processEvents()
        second = w.audit
        self.assertNotEqual(first.details, second.details)
        self.page.set_room("812")
        self.assertIs(w.audit, second)
        self.page.on_message(gift("2"))
        self.page.set_room("913")
        self.assertEqual(second.stopped, "切换房间")
        self.page.on_message(gift("4"))
        w._audit_timer.timeout.emit()
        third = w.audit
        self.assertNotEqual(second.details, third.details)
        self.assertEqual(third.room, "913")
        events = [json.loads(row) for row in third.details.read_text("utf-8").splitlines()]
        self.assertEqual(len(events), 2)
        self.assertEqual(events[-1]["观众"], 1)
        self.assertEqual(events[-1]["便签"], 1)
        self.assertEqual(len(list((self.output / "notes").glob("*.txt"))), 3)
        self.assertEqual(len(list((self.output / "notes").glob("*.jsonl"))), 3)

    def test_unwritable_report_retries_without_stopping_notes(self):
        w = self.win
        with patch("util.note_audit.Path.mkdir", side_effect=PermissionError):
            self.page.set_room("812")
            self.page.on_message(gift())
            w.refresh()
            self.assertEqual(len(w.cards), 1)
            self.assertIn("写入失败", w.source.text())
        w._audit_timer.timeout.emit()
        self.assertFalse(w.audit.error)
        self.assertIn("记录中", w.source.text())
        self.assertEqual(len(w.audit.details.read_text("utf-8").splitlines()), 2)
        with patch("tools.notes_tool.QDesktopServices.openUrl") as view:
            w.log_menu.actions()[1].trigger()
            self.assertEqual(Path(view.call_args.args[0].toLocalFile()), w.audit.summary)

    def test_unfinished_combo_flags_and_temp_chat_eviction(self):
        w = self.win
        self.page.set_room("812")
        for i in range(5001):
            w.process_message(ChatMessage("昵称", "1", "暂存"))
        w.process_message(GiftProgressMessage(gift("2", count=7)))
        w.process_message(GiftProgressMessage(gift("1", count=4)))
        w.process_message(gift("1", count=2))
        w.process_message(GiftProgressMessage(gift("", count=4)))
        self.page.set_room("")
        summary = w.audit.summary.read_text("utf-8-sig")
        self.assertIn("找回 5000 条弹幕，暂存超限淘汰 1 条", summary)
        self.assertIn("数量回落 1 笔，暂未见后续计入 2 组", summary)
        self.assertIn("2 笔共 11 件，已显示在便签里", summary)
        self.assertIn("计入 1 笔共 2 件", summary)
        self.assertIn("1 条无观众标识", summary)
        self.assertEqual(len(w.book.notes["1"].chats), 5000)

    def test_no_chat_first_progress_visible_filter_and_late_settlement(self):
        w = self.win
        self.page.set_room("123")
        self.page.on_message(GiftProgressMessage(GiftMessage("***", "1", "粉丝团灯牌", 685, 1, 0, 1)))
        w.refresh()
        self.assertEqual(len(w.cards), 1)
        card = w.cards[0]
        self.assertFalse(card.note.chats)
        self.assertIn("暂计", card.note.amount)
        w.only_chats.setChecked(True)
        self.assertEqual(w.cards, [])
        self.assertIn("只看有弹幕", w.empty.text())
        w.only_chats.setChecked(False)
        card.gift_button.click()
        w.details.each.click()
        table = w.details.table
        self.assertEqual(table.item(0, 5).text(), "暂记")
        self.page.on_message(ChatMessage("***", "1", "原位更新"))
        self.page.on_message(GiftMessage("***", "1", "粉丝团灯牌", 685, 5, 1, 1))
        w.refresh()
        self.assertIs(w.cards[0], card)
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 2).text(), "5")
        self.assertEqual(table.item(0, 5).text(), "已结算")
        self.assertEqual(card.note.amount, "5 钻")
        w.details.close()
        self.page.set_room("456")
        self.assertFalse(w.book.notes)
