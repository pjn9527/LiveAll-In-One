import asyncio
import csv
import gzip
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from listener import LiveProtobuf as pb
from orderlab.book import Book, export_csv, read_book, summary
from orderlab.engine import Engine, Rule
from orderlab.rules import RuleSet, FIXED, MIXED
from orderlab.words import Guess, suggest
from util.models import ChatMessage, GiftMessage, GiftProgressMessage


def gift(uid="1", count=1, end=1, name="客人"):
    return GiftMessage(name, uid, "玫瑰", 2001, count, end, 1)


def chat(text, uid="1"):
    return ChatMessage("客人", uid, text)


class PredictionTests(unittest.TestCase):
    def setUp(self):
        self.e = Engine(Book(None, "123", 1))
        self.now = 100

    def send(self, *messages):
        for message in messages:
            self.now += 1
            self.e.feed(str(self.now), message, self.now)

    def rows(self):
        return self.e.snapshot(self.now).rows

    def test_order_at_threshold_and_missing_terminal(self):
        self.e.rule = Rule(("玫瑰",), 2, 2)
        self.send(gift("1", 1, 0), gift("2", 2, 0), gift("1", 2, 1), gift("2", 4, 1),
                  gift("3", 1, 1), gift("4", 2, 0))
        self.assertEqual([t.uid for t in self.e.queue.values()], ["2", "1", "4"])
        self.assertEqual([t.pending for t in self.rows()], [False, False, True])
        self.assertEqual(self.rows()[0].gift, "玫瑰 × 4")
        self.assertEqual(self.e.gifts, 4)
        self.e.rule = Rule(("另一种礼物",))
        self.send(gift("5"))
        self.assertEqual(len(self.rows()), 3)

    def test_ids_deduplicate_delivery_and_not_two_identical_gifts(self):
        for n, end in (("7", 0), ("7", 0), ("7", 1), ("7", 1), ("8", 1)):
            self.e.feed(n, gift(end=end), 2)
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.e.duplicates, 2)
        self.assertFalse(self.rows()[0].pending)
        self.send(chat("写山"))
        self.assertTrue(all(not r.text for r in self.rows()))
        self.assertTrue(all("多单" in r.reason for r in self.rows()))

    def test_same_name_precise_ids_no_fallback_and_pre_or_post_gift(self):
        a, b = "9007199254740992", "9007199254740993"
        self.send(chat("写林欣然", a), chat("写林欣然", b), gift(a), chat("欣改成心，谢谢", a),
                  chat("写林开心", b), chat("666", a), gift(""), chat("写山", ""), gift("3"),
                  chat("点歌《稻香》", "3"))
        self.assertEqual([r.text for r in self.rows()], ["林心然", "", "稻香"])
        self.assertEqual([line.text for line in self.e.queue[1].lines], ["写林欣然", "欣改成心，谢谢", "666"])
        self.assertIn("没有用户", self.rows()[1].reason)

    def test_short_text_echo_expiry_and_prior_order_not_reused(self):
        self.send(chat("写安康"), gift(), chat("改成平安"), gift())
        self.assertEqual([r.text for r in self.rows()], ["平安", ""])
        self.send(chat("欢迎回家", "4"), chat("欢迎回家", "5"), gift("6"), chat("欢迎回家", "6"))
        self.assertFalse(self.rows()[-1].text)
        self.send(chat("很久前的名字", "7"))
        self.now += 91
        self.send(gift("7"))
        self.assertFalse(self.rows()[-1].text)
        self.send(chat("王小雨", "7"), chat("你好呀", "7"))
        self.assertEqual(self.rows()[-1].text, "王小雨")
        self.assertEqual(suggest("请帮我写个平安", Guess()).text, "平安")

    def test_lock_before_correction_later_arrivals_and_undo(self):
        self.send(gift(), chat("写林欣然"))
        self.e.toggle_lock(self.now)
        locked = self.e.snapshot(self.now)
        self.send(chat("欣改成心"), gift("2"))
        self.assertEqual(self.rows(), locked.rows)
        self.e.review(locked, 1, self.now, content="错", actual_text="林心然")
        self.assertEqual(self.e.book.results[0]["target"]["text"], "林欣然")
        self.assertEqual(self.rows()[0].no, 2)
        self.e.undo(self.now)
        self.assertEqual(self.e.book.results, [])
        self.assertEqual(self.rows(), locked.rows)
        self.e.toggle_lock(self.now)
        self.assertEqual([r.text for r in self.rows()], ["林心然", ""])

    def test_first_plain_request_after_gift_supersedes_weak_guess(self):
        self.send(chat("刚进直播间"), chat("好久不见"), gift(), chat("长乐未央"), chat("666"))
        self.assertEqual(self.rows()[0].text, "长乐未央")
        displayed = self.e.snapshot(self.now)
        self.send(chat("改成岁岁平安"))
        self.e.toggle_lock(self.now, displayed)
        self.assertEqual(self.rows()[0].text, "长乐未央")
        self.e.toggle_lock(self.now)
        self.assertEqual(self.rows()[0].text, "岁岁平安")

    def test_explicit_song_request_not_overwritten_by_repeats(self):
        self.send(chat("请点一首《稻香》"), gift(), chat("喜欢"), chat("好听"), chat("唱晴天"))
        self.assertEqual(self.rows()[0].text, "稻香")
        self.assertIn("待核实", self.rows()[0].reason)

    def test_wrong_person_does_not_remove_the_head(self):
        self.send(gift(), chat("写一帆风顺"), gift("2"), chat("写平安", "2"), gift("3"))
        self.e.review(self.e.snapshot(110), 2, 112, order="错", content="对")
        self.assertEqual([r.no for r in self.rows()], [1, 3])
        self.assertEqual(self.e.book.results[0]["head"]["no"], 1)
        self.assertEqual(self.e.book.results[0]["target"]["no"], 2)
        self.e.review(self.e.snapshot(114), None, 116, result="漏单")
        self.e.review(self.e.snapshot(117), 3, 119, result="非点播")
        self.assertEqual(summary(self.e.book.results), "顺序 0/1    内容 1/1    漏单 1    误报 1")
        self.assertEqual([r.no for r in self.rows()], [1])
        self.e.undo(120)
        self.e.undo(121)
        self.e.undo(122)
        self.assertEqual([r.no for r in self.rows()], [1, 2, 3])

    def test_journal_and_csv_no_viewer_id_or_unrelated_chat(self):
        with tempfile.TemporaryDirectory() as directory:
            self.e = Engine(Book(Path(directory), "123", 100))
            self.send(chat("没有送礼的无关弹幕", "12345"), gift("9007199254740999"), chat("写春", "9007199254740999"))
            self.e.review(self.e.snapshot(105), 1, 106, note="撤销记录")
            self.e.undo(107)
            self.e.review(self.e.snapshot(108), 1, 110, order="无法判断", content="错", actual_text="=A1")
            book = self.e.book
            self.assertFalse(book.error)
            rows, versions = read_book(book.path)
            self.assertEqual(rows, book.results)
            self.assertEqual(len(versions), 2)
            self.assertNotIn("9007199254740999", book.path.read_text(encoding="utf-8"))
            self.assertNotIn("无关弹幕", book.path.read_text(encoding="utf-8"))
            path = Path(directory) / "记录.csv"
            export_csv(path, rows)
            with path.open(encoding="utf-8-sig", newline="") as f:
                values = list(csv.reader(f))
            self.assertEqual(len(values), 2)
            self.assertIn("'=A1", values[1])
            self.assertIn("顺序 —", summary(rows))


def wire_frame():
    response = pb.LiveResponse()
    for number, uid, value in [(1, 101, "写林欣然"), (2, 101, 0), (3, 102, 1), (4, 101, 1),
                               (5, 101, "欣改成心"), (6, 102, "写长乐未央")]:
        if isinstance(value, str):
            msg = pb.ChatMessage(content=value)
        else:
            msg = pb.GiftMessage(repeatEnd=value, comboCount=1)
            msg.gift.name = "玫瑰"
        msg.user.id = uid
        msg.user.nickname = "小雨" if uid == 101 else "山月"
        response.messagesList.add(method="Webcast"+msg.DESCRIPTOR.name, payload=msg.SerializeToString(), msgId=number)
    return pb.PushFrame(payload=gzip.compress(response.SerializeToString())).SerializeToString()


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.single = Rule(("玫瑰",), mode=FIXED, program="唱歌")
        self.ten = Rule(("玫瑰",), count=10, mode=FIXED, program="唱跳")
        self.dance = Rule(("跑车",), mode=MIXED, program="点舞")
        self.rules = RuleSet((self.ten, self.dance, self.single, Rule(("小心心",))))
        self.e = Engine(Book(None, "987", 1), self.rules)

    def test_same_queue_fixed_mixed_free(self):
        self.e.feed("1", gift(), 1)
        self.e.feed("2", chat("点歌《稻香》"), 2)
        self.e.feed("3", GiftMessage("客人", "2", "跑车", 4353), 3)
        self.assertEqual(self.e.queue[2].view.display, "点舞 · 待补充")
        self.assertFalse(self.e.queue[2].view.text)
        self.e.feed("4", chat("点《青花瓷》", "2"), 4)
        self.e.feed("5", GiftMessage("来宾", "1", "小心心", 463), 5)
        self.assertEqual([r.text for r in self.e.snapshot(6).rows], ["唱歌", "点舞 · 青花瓷", "稻香"])
        self.e.feed("6", gift(""), 6)
        self.assertEqual(self.e.queue[4].view.text, "唱歌")

    def test_never_auto_upgrade_in_progress_or_on_single_final(self):
        self.e.feed("1", gift(count=1, end=0), 1)
        self.e.feed("2", gift("2"), 2)
        self.e.feed("3", gift(count=10, end=0), 3)
        self.e.feed("4", gift(count=10), 4)
        self.e.feed("5", gift("3", count=10), 5)
        self.assertEqual([t.view.text for t in self.e.queue.values()], ["唱歌"] * 3)
        self.assertEqual(self.e.queue[1].options, ((self.single, 10), (self.ten, 1)))
        self.assertEqual(self.e.queue[3].options, self.e.queue[1].options)
        self.e.arrange(1, self.ten, 1, 6)
        self.assertEqual(self.e.snapshot(7).rows[0].text, "唱跳")
        self.assertEqual(self.e.queue[1].view.received, 1)
        with self.assertRaises(ValueError):
            self.e.arrange(1, self.ten, 2, 7)

    def test_ten_plays_keep_position_undo_and_separate_manual_accuracy(self):
        self.e.feed("1", gift(count=10), 1)
        self.e.feed("2", gift("2"), 2)
        self.e.toggle_lock(3)
        with self.assertRaises(ValueError):
            self.e.arrange(1, self.single, 10, 4)
        self.e.toggle_lock(5)
        self.e.arrange(1, self.single, 10, 6)
        for index in range(1, 11):
            snap = self.e.snapshot(10+index)
            self.assertEqual((snap.rows[0].index, snap.rows[0].no), (index, 1))
            self.e.review(snap, 1, 10+index)
        self.assertEqual(list(self.e.queue), [2])
        self.assertIn("内容 —", summary(self.e.book.results))
        self.e.undo(25)
        self.assertEqual(self.e.snapshot(26).rows[0].display, "唱歌  10/10")

    def test_one_program_allocates_all_plays_and_done_does_not_score(self):
        e = Engine(Book(None, "123", 0), self.single)
        e.feed("a", gift(count=2, end=0), 1)
        e.feed("b", gift(count=10), 2)
        e.feed("c", gift("2"), 3)
        self.assertEqual([p.remaining for p in e.snapshot(4).rows], [10, 1])
        for i in range(10):
            snap = e.snapshot(5+i)
            self.assertEqual(snap.rows[0].remaining, 10-i)
            e.review(snap, 1, 5+i, result="已完成")
        self.assertEqual(e.snapshot(16).rows[0].no, 2)
        self.assertEqual(len(e.book.results), 10)
        self.assertIn("顺序 —    内容 —", summary(e.book.results))
        e.undo(17)
        self.assertEqual(e.snapshot(17).rows[0].remaining, 1)
        self.assertEqual(len(e.book.results), 9)

    def test_distinct_programs_must_be_selected_before_deduction(self):
        self.e.feed("1", gift(count=7, end=0), 1)
        stale = self.e.snapshot(1)
        self.assertEqual(stale.rows[0].remaining, 7)
        self.e.feed("2", gift(count=10), 2)
        self.assertTrue(self.e.snapshot(2).rows[0].needs_choice)
        self.assertEqual(self.e.snapshot(2).rows[0].remaining, 0)
        with self.assertRaises(ValueError):
            self.e.review(stale, 1, 3, result="已完成")
        self.assertFalse(self.e.book.results)
        self.e.arrange(1, self.ten, 1, 4)
        self.assertEqual(self.e.snapshot(4).rows[0].remaining, 1)
        self.e.review(self.e.snapshot(4), 1, 5, result="已完成")
        self.assertFalse(self.e.queue)

    def test_thresholds_same_program_and_partial_units(self):
        self.e.rule = RuleSet((Rule(("玫瑰",), 3, mode=FIXED, program="歌"),
                               Rule(("玫瑰",), 5, mode=FIXED, program="歌")))
        self.e.feed("1", gift(count=11), 1)
        p = self.e.snapshot(2).rows[0]
        self.assertFalse(p.needs_choice)
        self.assertEqual(p.remaining, 3)

    def test_unfinished_combo_cannot_be_dropped_before_more_gifts(self):
        self.e.feed("1", gift(count=1, end=0), 1)
        with self.assertRaises(ValueError):
            self.e.review(self.e.snapshot(2), 1, 2, result="已完成")
        self.e.feed("2", gift(count=4), 4)
        self.e.review(self.e.snapshot(5), 1, 5, result="已完成")
        self.assertEqual(self.e.snapshot(6).rows[0].remaining, 3)

    def test_prior_config_and_threshold_specificity(self):
        old = RuleSet.from_config({"gifts": ["玫瑰"], "count": 2, "diamonds": 2})
        self.assertEqual(old.rules, (Rule(("玫瑰",), 2, 2),))
        self.assertFalse(RuleSet((Rule(), self.ten)).matches(gift(count=9)))
        self.assertEqual(RuleSet((Rule(("2001",)),)).matches(gift())[0][1], 1)
        self.assertEqual(Rule(diamonds=3).capacity(gift(count=10)), 3)
        with self.assertRaises(ValueError):
            RuleSet((self.ten, self.ten))
        with self.assertRaises(ValueError):
            Rule(("玫瑰",), mode=FIXED)

    def test_rule_edit_does_not_change_an_existing_combo(self):
        self.e.feed("1", gift(count=1, end=0), 1)
        self.e.set_rule(RuleSet((Rule(("玫瑰",), mode=FIXED, program="新节目"),)), 2)
        self.e.feed("2", gift(count=10), 3)
        self.e.feed("3", gift(), 4)
        self.assertEqual([p.text for p in self.e.snapshot(5).rows], ["唱歌", "新节目"])
        self.assertEqual(self.e.queue[1].options[1][0], self.ten)


class SharedStreamTests(unittest.TestCase):
    def test_old_and_progress_aware_decoding(self):
        raw = wire_frame()
        self.assertEqual(len(pb.parse_frame(raw)), 5)
        ok, messages = pb.try_parse_viewer_frame(raw)
        self.assertTrue(ok)
        self.assertEqual(len(messages), 6)
        self.assertIsInstance(messages[1], GiftProgressMessage)
        self.assertEqual(messages[1].gift.msg_id, "2")
        self.assertEqual(sum(isinstance(m, GiftMessage) for m in messages), 2)

    def test_one_follow_session_two_tools_room_change_and_review(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialogButtonBox
        from app_main import App
        from pages.tools_page import ToolsPage
        from tools import get_tools, shutdown_all_tools
        from orderlab.dialogs import ReviewDialog, HistoryDialog

        sessions = []

        async def watch(state_file, on_room, on_message, **kwargs):
            self.assertEqual(kwargs["channel"], "auto")
            kwargs["on_browser"]("chrome")
            sessions.append(1)
            on_room("123")
            await asyncio.Event().wait()

        def wait_until(func):
            timeout = time.monotonic()+3
            while not func() and time.monotonic() < timeout:
                app._qt.processEvents()
                time.sleep(0.015)
            self.assertTrue(func())

        with (
            tempfile.TemporaryDirectory() as d,
            patch("config._FILE", str(Path(d) / "config.json")),
            patch("pages.account.state_file", return_value=Path(d) / "unused"),
            patch("app_main.default_state_file", return_value=Path(d) / "unused"),
            patch("tools.order_tool.log_dir", return_value=Path(d)),
            patch("listener.edge_viewer.follow_rooms", watch),
            patch("app_main.observe_gift") as observe,
        ):
            Path(d, "config.json").write_text(json.dumps({"route3_enabled":False, "minimize_to_tray":False}))
            app = App(["test", "-platform", "offscreen"])
            try:
                page = app._win.get_page(ToolsPage)
                available = {t.name:t for t in get_tools()}
                app.connect("", "edge")
                wait_until(lambda: page._room == "123")
                for name in ("备忘录", "点播验证", "点播验证"):
                    page._open_tool(available[name])
                wait_until(lambda: len(page._open_wins) == 2)
                w = page._open_wins["点播验证"]
                self.assertEqual(w.room, "123")
                self.assertEqual(sessions, [1])
                for msg in pb.try_parse_viewer_frame(wire_frame())[1]:
                    app._thread._on_message(msg)
                wait_until(lambda: w.displayed and len(w.displayed.rows) == 2)
                self.assertEqual(observe.call_count, 2)
                self.assertEqual([row.text for row in w.displayed.rows], ["林心然","长乐未央"])
                self.assertEqual([x.count for x in page._open_wins["备忘录"]._item_map.values()], [1, 1])
                self.assertEqual(w.engine.duplicates, 0)
                w.freeze.click()
                app._thread._on_message(chat("改成平安", "101"))
                self.assertEqual(w.engine.queue[1].view.text, "平安")
                self.assertEqual(w.displayed.rows[0].text, "林心然")
                def accept_review():
                    dlg = w.findChild(ReviewDialog)
                    if dlg is not None:
                        dlg.content.setCurrentText("对")
                        dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
                QTimer.singleShot(0, accept_review)
                w.pick(1, 0)
                self.assertIn("顺序 0/1", w.stats.text())
                self.assertIn("内容 1/1", w.stats.text())
                self.assertEqual(w.displayed.rows[0].text, "平安")
                w.back.click()
                self.assertEqual(w.displayed.rows[0].text, "林心然")
                w.good.click()
                self.assertEqual(w.displayed.rows[0].no, 2)
                dlg = HistoryDialog(w, w.root, w.engine.book)
                self.assertEqual(dlg.reviews.rowCount(), 1)
                self.assertGreaterEqual(dlg.changes.rowCount(), 4)
                app._thread._follow_room("456")
                self.assertIsNone(w.engine)
                app._thread._on_message(gift("101"))
                self.assertEqual(w.engine.queue[1].view.text, "")
                self.assertEqual(sessions, [1])
                app.stop_listener()
                wait_until(lambda: app._thread is None)
                self.assertFalse(w.room)
                w.example.click()
                self.assertEqual(w.displayed.rows[0].text, "林心然")
                self.assertIsNone(w.engine.book.path)
            finally:
                app.disconnect_and_wait()
                shutdown_all_tools()
                app._win.hide()
                app._qt.shutdown()
