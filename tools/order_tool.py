"""工具页的观察窗口。只消费 LiveAIO 已经分发的消息，没有浏览器和网络入口。"""
import time
from dataclasses import asdict
from html import escape

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QHeaderView, QMainWindow, QMessageBox,
    QSizePolicy, QVBoxLayout, QWidget,
)

import config
from orderlab.book import Book, summary, time_label
from orderlab.dialogs import ComboDialog, HistoryDialog, ReviewDialog, RuleDialog, button, label, populate, table
from orderlab.engine import Engine
from orderlab.rules import FIXED, MIXED, Rule, RuleSet
from tools import register_tool
from tools.tool_common import ToolSingleton
from util import theme
from util.models import ChatMessage, GiftMessage, GiftProgressMessage
from util.paths import log_dir


def _style():
    c = theme.get()
    return f"""
    QWidget {{ color: {c['text']}; font: 14px "{theme.UI_FONT}"; }}
    #desk, QDialog {{ background: {c['bg']}; }}
    #hero, #ledger {{ background: {c['card']}; border-radius: 12px; }}
    QLabel {{ background: transparent; border: none; }}
    #muted {{ font-size: 12px; color: {c['text_muted']}; }}
    #live {{ font-size: 14px; font-weight: 600; color: {c['active_line']}; }}
    #strong {{ font-size: 15px; font-weight: 600; }}
    #guess {{ font: 600 28px "{theme.UI_FONT}"; }}
    #warning {{ color: {c['close_hover']}; font-size: 13px; }}
    QPushButton {{ padding: 6px 11px; border: 1px solid {c['border']}; color: {c['text']};
                  border-radius: 7px; background: {c['card']}; font-size: 13px; }}
    QPushButton:hover {{ background: {c['hover']}; }}
    QPushButton:checked, QPushButton#primary {{ background: {c['active_line']}; color: {c['card']};
                  border: 1px solid {c['active_line']}; font-weight: 600; }}
    QPushButton#primary:hover {{ border: 1px solid {c['text']}; }}
    QPushButton#flat {{ background: transparent; padding: 4px 6px; border: none; color: {c['active_line']}; }}
    QPushButton#flat:hover {{ background: {c['hover']}; }}
    QPushButton:disabled, QPushButton#flat:disabled, QPushButton#primary:disabled {{
                  color: {c['text_muted']}; background: {c['sidebar']}; border-color: {c['border']}; font-weight: 400; }}
    QTableWidget {{ background: {c['card']}; border: none; selection-background-color: {c['hover']};
                    selection-color: {c['text']}; font-size: 13px; }}
    QHeaderView::section {{ background: {c['sidebar']}; color: {c['text_muted']}; font-size: 12px;
                           padding: 5px; border: none; }}
    QTableWidget::item {{ padding: 4px; border-bottom: 1px solid {c['bg']}; }}
    QTableWidget::item:hover {{ background: {c['hover']}; }}
    QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QTabBar::tab, QListView {{
           padding: 6px; background: {c['card']}; color: {c['text']}; border: 1px solid {c['border']}; border-radius: 5px; }}
    QTabBar::tab:selected {{ color: {c['active_line']}; font-weight: 600; }}
    """


def _fit(widget, text):
    widget.setToolTip("<qt>" + escape(text) + "</qt>")
    widget.setText(widget.fontMetrics().elidedText(text.replace("\n", " "), Qt.ElideRight, max(10, widget.width()-2)))


def _stretch(text="", role="muted"):
    widget = label(text, role)
    widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return widget


def _row(parent, *items):
    row = QHBoxLayout()
    row.setSpacing(8)
    for item in items:
        if item is None:
            row.addStretch()
        elif isinstance(item, tuple):
            row.addWidget(*item)
        else:
            row.addWidget(item)
    parent.addLayout(row)
    return row


@register_tool(name="点播验证", desc="跟随当前直播间，预测下一位和点播内容，核对后可复盘。", icon="🎯", order=1)
class OrderTool(ToolSingleton, QMainWindow):
    def __init__(self, parent=None):
        if not self.guard_init(self):
            return
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("点播验证 · LiveAIO")
        self.resize(520, 690)
        self.setMinimumSize(456, 594)
        self.root = log_dir() / "orderlab"
        self.room = ""
        self.engine = self.displayed = None
        self.demo = False
        self._history_rows = []
        self._done_rows = []
        self._done_records = []
        self._notice_until = 0
        self._updated = QTimer(self)
        self._updated.setSingleShot(True)
        self._updated.timeout.connect(self.refresh)
        self.rule = self.load_rule("")
        self.build()
        self.setStyleSheet(_style())
        theme.on_change(self._theme_changed)
        self.undo_key = QShortcut(QKeySequence.Undo, self)
        self.undo_key.activated.connect(self.undo)
        self.refresh()

    @staticmethod
    def load_rule(room):
        saved = config.get("orderlab.rule.default", {})
        if room:
            saved = config.get(f"orderlab.rule.{room}", saved)
        try:
            return RuleSet.from_config(saved)
        except (TypeError, ValueError, AttributeError):
            return RuleSet()

    def _theme_changed(self, _):
        self.setStyleSheet(_style())
        self.request_refresh()

    def build(self):
        root = QWidget()
        root.setObjectName("desk")
        self.setCentralWidget(root)
        box = QVBoxLayout(root)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(10)
        self.source = _stretch(role="live")
        self.example = button("试用示例", self.run_demo)
        self.topmost = button("置顶", self.pin)
        self.topmost.setCheckable(True)
        _row(box, (self.source, 1), self.example, self.topmost)
        self.rule_name = _stretch()
        self.rules = button("点播规则", self.settings, "flat")
        _row(box, (self.rule_name, 1), self.rules)

        hero = QFrame()
        hero.setObjectName("hero")
        detail = QVBoxLayout(hero)
        detail.setContentsMargins(16, 13, 16, 15)
        detail.setSpacing(9)
        self.person = _stretch(role="strong")
        self.freeze = button("锁定本轮", self.lock)
        self.freeze.setToolTip("主播揭晓前锁定整轮顺序和内容。核对后自动释放，新消息仍会接收。")
        self.arrange = button("连击安排", self.arrange_head)
        _row(detail, (self.person, 1), self.arrange, self.freeze)
        self.words = _stretch(role="guess")
        self.words.setMinimumHeight(44)
        self.quantity = label("", "live")
        _row(detail, (self.words, 1), self.quantity)
        self.evidence = _stretch()
        self.original = _stretch(role="")
        detail.addWidget(self.evidence)
        detail.addWidget(self.original)
        detail.addSpacing(3)
        self.complete = button("已完成", self.mark_done, "primary")
        self.complete.setToolTip("记录本次表演已完成，扣除一次。无需评价预测对错。")
        self.good = button("顺序和内容都对", self.confirm)
        self.other = button("其他结果…", self.judge)
        self.missed = button("记漏单", self.miss)
        for btn in (self.complete, self.good, self.other, self.missed):
            btn.setMinimumHeight(39)
        _row(detail, (self.complete, 1), self.good, self.other, self.missed)
        box.addWidget(hero)

        ledger = QFrame()
        ledger.setObjectName("ledger")
        content = QVBoxLayout(ledger)
        content.setContentsMargins(12, 9, 12, 9)
        self.count = button("待核对", lambda: self.select_list(False))
        self.checked = button("已核对", lambda: self.select_list(True))
        self.count.setCheckable(True)
        self.checked.setCheckable(True)
        self.count.setChecked(True)
        self.checked.setToolTip("本场逐次核对和完成记录。漏单、非点播和无法核实另见复盘。")
        self.volume = _stretch(role="live")
        self.volume.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.tip = label("点实际轮到的那一行核对", "muted")
        _row(content, self.count, self.checked, (self.volume, 1))
        content.addWidget(self.tip)
        self.table = table(["单号", "观众", "点播内容", "礼物", "剩余"])
        self.table.setColumnWidth(0, 45)
        self.table.setColumnWidth(1, 87)
        self.table.setColumnWidth(3, 96)
        self.table.setColumnWidth(4, 61)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.cellClicked.connect(self.pick)
        self.table.cellActivated.connect(self.activate_row)
        self.table.viewport().setCursor(Qt.PointingHandCursor)
        self.table.setMinimumHeight(75)
        content.addWidget(self.table, 1)
        self.done_table = table(["核对时间", "观众", "点播内容", "进度", "记录"])
        for col, width in ((0, 81), (1, 89), (3, 64), (4, 73)):
            self.done_table.setColumnWidth(col, width)
        self.done_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.done_table.cellClicked.connect(self.show_done)
        self.done_table.viewport().setCursor(Qt.PointingHandCursor)
        self.done_table.setMinimumHeight(75)
        content.addWidget(self.done_table, 1)
        self.empty = label("打开 LiveAIO 的看播窗口后，在这里核对点播。", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        content.addWidget(self.empty, 1)
        box.addWidget(ledger, 1)
        self.stats = label("", "strong")
        self.stats.setAlignment(Qt.AlignCenter)
        self.stats.setToolTip("正确数 / 能判断对错的次数。未猜出和未核实单独记录。")
        box.addWidget(self.stats)
        self.status = _stretch()
        self.back = button("撤销", self.undo)
        self.back.setToolTip("撤销最后一次核对  " + QKeySequence(QKeySequence.Undo).toString(QKeySequence.NativeText))
        self.history = button("复盘", self.review_history)
        _row(box, (self.status, 1), self.back, self.history)

    def request_refresh(self):
        if not self._updated.isActive():
            self._updated.start(110)

    def showEvent(self, event):
        super().showEvent(event)
        self.request_refresh()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.request_refresh()

    def pin(self, checked):
        self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
        self.show()

    def set_room(self, room):
        if room == self.room:
            return
        self.room = room
        self.rule = self.load_rule(room)
        if room:
            self.demo = False
            self.checked.setChecked(False)
            self.count.setChecked(True)
            self.engine = None
            self._notice_until = 0
        self.refresh()

    def start_round(self):
        now = time.time()
        book = Book(None if self.demo else self.root, self.room or "示例", now, self.demo)
        self.engine = Engine(book)
        self.engine.set_rule(self.rule, now)

    def process_message(self, msg):
        if not self.room or self.demo or not self.isVisible():
            return
        if isinstance(msg, GiftProgressMessage):
            msg = msg.gift
        if not isinstance(msg, (ChatMessage, GiftMessage)):
            return
        if not self.engine:
            self.start_round()
        self.engine.feed(msg.msg_id, msg, time.time())
        self.request_refresh()

    def run_demo(self):
        if self.room:
            return
        self.checked.setChecked(False)
        self.count.setChecked(True)
        if self.demo:
            self.demo = False
            self.engine = None
            self.rule = self.load_rule("")
            self.refresh()
            return
        self.demo = True
        self.rule = RuleSet((Rule(("小心心",)), Rule(("玫瑰",), mode=FIXED, program="唱歌"),
                             Rule(("玫瑰",), count=10, mode=FIXED, program="唱跳"),
                             Rule(("跑车",), mode=MIXED, program="点舞")))
        self.replay_demo()

    def replay_demo(self):
        self.start_round()
        now = time.time()
        events = [
            ChatMessage("小雨", "101", "写林欣然"), ChatMessage("小雨", "102", "写林欣然"),
            GiftMessage("小雨", "101", "小心心", 463, 1, 1), GiftMessage("山月", "103", "玫瑰", 2001, 1, 0),
            GiftMessage("清和", "104", "跑车", 4353, 1, 1), ChatMessage("清和", "104", "想点《青花瓷》"),
            ChatMessage("小雨", "101", "欣改成心，谢谢"), ChatMessage("小雨", "101", "666"),
            GiftMessage("山月", "103", "玫瑰", 2001, 10, 1),
        ]
        for index, message in enumerate(events, 1):
            self.engine.feed(str(index), message, now - 30 + 3 * index)
        self._notice_until = 0
        self.refresh()

    def settings(self):
        room = self.room
        dlg = RuleDialog(self.rule, self)
        accepted = dlg.exec() == QDialog.Accepted
        dlg.deleteLater()
        if not accepted or self.room != room:
            return
        rules = dlg.value()
        if self.demo:
            self.rule = rules
            self.replay_demo()
            return
        try:
            with config.transaction() as cfg:
                cfg[f"orderlab.rule.{room or 'default'}"] = asdict(rules)
        except OSError as exc:
            QMessageBox.warning(self, "规则未保存", str(exc))
            return
        self.rule = rules
        if self.engine and self.room:
            self.engine.set_rule(self.rule, time.time())
        self.notice("已保存，后续礼物使用新规则")

    def arrange_head(self):
        if self.displayed and self.displayed.rows:
            self.open_combo(self.displayed.rows[0].no)

    def open_combo(self, no):
        engine = self.engine
        if not engine or no not in engine.queue or engine.locked:
            return
        dlg = ComboDialog(engine.queue[no], self)
        accepted = dlg.exec() == QDialog.Accepted
        dlg.deleteLater()
        if accepted and self.engine is engine:
            rule, times = dlg.value()
            try:
                engine.arrange(no, rule, times, time.time())
            except ValueError as exc:
                QMessageBox.warning(self, "无法调整", str(exc))
                return
            self.notice(f"#{no} 已安排 {times} 次")

    def notice(self, text):
        self._notice_until = time.time() + 4
        _fit(self.status, text)
        QTimer.singleShot(4100, self.refresh)
        self.refresh()

    def lock(self):
        if self.engine:
            self.engine.toggle_lock(time.time(), self.displayed)
            self.refresh()

    def confirm(self):
        snap = self.displayed
        if not snap or not snap.rows or not snap.rows[0].text:
            return
        p = snap.rows[0]
        if not self._record(snap, p.no):
            return
        self.notice(f"#{p.no} 两项都对 · 已记录")

    def _record(self, snap, no, **values):
        try:
            self.engine.review(snap, no, time.time(), **values)
            return True
        except ValueError as exc:
            self.notice(str(exc))
            return False

    def mark_done(self):
        if not self.displayed or not self.displayed.rows:
            return
        p = self.displayed.rows[0]
        if self._record(self.displayed, p.no, result="已完成"):
            self.notice(f"#{p.no} 已完成第 {p.index} 次 · 可在已核对中查看")

    def select_list(self, done):
        self.count.setChecked(not done)
        self.checked.setChecked(done)
        self.refresh()

    def show_done(self, i, _col):
        if not 0 <= i < len(self._done_records):
            return
        record = self._done_records[i]
        p = record["target"]
        dlg = QMessageBox(self)
        dlg.setTextFormat(Qt.PlainText)
        dlg.setWindowTitle("本场已核对记录")
        dlg.setText(f"#{p['no']}  {p['name']}   ·   第 {p['index']} / {p['total']} 次")
        details = [f"送礼   {time_label(p['received'])}   {p['gift']}",
                   f"核对   {time_label(record['at'])}   {record['result']}",
                   f"点播   {p['text'] or p['program'] or '未识别'}"]
        if record["actual_text"]:
            details.append("实际   " + record["actual_text"])
        if record["result"] == "核对":
            details.append(f"顺序   {record['order']}     内容   {record['content']}")
        if record["note"]:
            details.append("备注   " + record["note"])
        dlg.setInformativeText("\n".join(details))
        dlg.exec()

    def activate_row(self, i, col):
        if self.table.hasFocus() and not self.table.viewport().underMouse():
            self.pick(i, col)

    def pick(self, i, col):
        if self.displayed and i < len(self.displayed.rows):
            p = self.displayed.rows[i]
            if p.choices and p.index == 1 and not self.displayed.locked and (p.needs_choice or col in (3, 4)):
                self.open_combo(p.no)
            else:
                self.open_review(p.no)

    def judge(self):
        self.open_review()

    def miss(self):
        self.open_review(missed=True)

    def open_review(self, no=None, missed=False):
        if not self.engine:
            self.start_round()
        engine = self.engine
        snap = self.displayed or engine.snapshot(time.time())
        dlg = ReviewDialog(self, engine, snap, no, missed)
        if dlg.exec() != QDialog.Accepted:
            return
        if self.engine is not engine:
            QMessageBox.information(self, "已换房", "房间已切换，刚才的核对没有写入新房间。")
            return
        values = dlg.values()
        if not self._record(snap, **values):
            return
        what = values["result"]
        if what == "核对":
            what = f"顺序{values['order']} · 内容{values['content']}"
        self.notice("已记录  " + what)

    def undo(self):
        if self.engine and self.engine.undo_stack:
            self.engine.undo(time.time())
            self.notice("上次核对已撤销")

    def review_history(self):
        dlg = HistoryDialog(self, self.root, self.engine.book if self.engine else None)
        dlg.exec()

    def refresh(self):
        engine = self.engine
        now = time.time()
        snap = engine.snapshot(now) if engine else None
        self.displayed = snap
        rows = snap.rows if snap else ()
        p = rows[0] if rows else None
        live = bool(self.room)
        src = "离线示例 · 不计入实测" if self.demo else f"房间 {self.room}" if live else "看播已停止" if engine else "等待看播"
        _fit(self.source, src)
        self.example.setVisible(not live)
        self.example.setText("退出示例" if self.demo else "试用示例")
        self.rules.setText("示例规则" if self.demo else "点播规则")
        _fit(self.rule_name, self.rule.label())
        locked = bool(snap and snap.locked)
        self.freeze.setEnabled(bool(p))
        self.freeze.setText("解除锁定" if locked else "锁定本轮")
        self.arrange.setVisible(bool(p and p.choices and p.index == 1))
        self.arrange.setEnabled(not locked)
        self.arrange.setToolTip("锁定后请先解除锁定" if locked else "同一组可以连续表演多次，节目不会自动升级")
        self.good.setEnabled(bool(p and p.text and not p.needs_choice))
        self.complete.setEnabled(bool(p and not p.needs_choice))
        self.other.setEnabled(bool(p))
        self.missed.setEnabled(bool(engine or live))
        self.back.setEnabled(bool(engine and engine.undo_stack))
        if p:
            ticket = engine.queue[p.no]
            self.quantity.setText("待选节目" if p.needs_choice else f"剩 {p.remaining} 次")
            _fit(self.person, f"首位  #{p.no}  {p.name}   ·   {p.gift}")
            _fit(self.words, p.display)
            note = "  ·  连击未确认" if p.pending else ""
            if locked:
                note += "  ·  已锁定 " + time_label(snap.locked)
                if ticket.view.text != p.text:
                    note += "  ·  内容有更新"
            reason = "连击待选节目" if len(p.choices) > 1 and not p.manual else p.reason
            _fit(self.evidence, f"{time_label(p.predicted)}  ·  {reason}{note}")
            lines = [line.text for line in ticket.lines if not locked or line.at <= snap.at]
            if p.mode == FIXED:
                _fit(self.original, p.matched)
            else:
                _fit(self.original, "本人原话   " + ("  /  ".join(lines[-3:]) if lines else "暂无可关联留言"))
        else:
            self.quantity.clear()
            _fit(self.person, "下一位")
            _fit(self.words, "等待符合规则的礼物" if live else "本轮已核对完" if engine else "还没有点播")
            _fit(self.evidence, "按礼物首次达到门槛的接收顺序排队" if live else "使用当前看播消息，不另开连接")
            _fit(self.original, "先锁定预测，主播揭晓后再核对" if live else "可先用示例试一次改字和插队")
        self._refresh_lists(engine, rows, locked, live)
        self.stats.setText(summary(engine.book.results if engine else []))
        if engine and engine.book.error:
            _fit(self.status, engine.book.error)
        elif now >= self._notice_until:
            if engine:
                text = f"礼物 {engine.gifts}  ·  弹幕 {engine.chats}  ·  去重 {engine.duplicates}"
            else:
                text = "等待消息" if live else "核对记录仅保存在本机"
            _fit(self.status, text)

    def _refresh_lists(self, engine, rows, locked, live):
        all_rows = [t.view for t in engine.queue.values()] if engine else []
        extra = len(all_rows) - len(rows)
        remaining = sum(p.remaining for p in all_rows)
        choosing = sum(p.needs_choice for p in all_rows)
        done = self.checked.isChecked()
        self._done_records = [r for r in reversed(engine.book.results)
                              if r["result"] in ("核对", "已完成")] if engine else []
        records = self._done_records
        self.count.setText(f"待核对 {remaining} 次" + (f" + {choosing} 待选" if choosing else ""))
        self.checked.setText(f"已核对 {len(records)} 次")
        self.volume.setText(f"本场点播 {remaining + len(records)} 次")
        self.volume.setToolTip("已核对和剩余次数之和，待选节目暂不计入。连击中按当前收到的数量估算。")
        any_rows = bool(records if done else rows)
        self.tip.setVisible(any_rows)
        self.empty.setVisible(not any_rows)
        self.table.setVisible(not done and bool(rows))
        self.done_table.setVisible(done and bool(records))
        if done:
            self.tip.setText("点一行查看原礼物、单号和表演记录，最近核对的排在最前。")
            self.empty.setText("核对或标记「已完成」后，每次表演会在这里留一条记录。")
            checked_rows = []
            for r in records:
                t = r["target"]
                text = r["actual_text"] or (t["text"] if r["content"] != "错" else "") or "未记录"
                checked_rows.append((time_label(r["at"]), t["name"], text,
                                     f"{t['index']}/{t['total']}", "已完成" if r["result"] == "已完成" else "已核对"))
            if checked_rows != self._done_rows:
                populate(self.done_table, checked_rows)
                self._done_rows = checked_rows
            return
        self.empty.setText("还没收到符合规则的点播" if live else "暂无待核对项目" if engine else "从主页正常看播，或点上方「试用示例」。")
        self.tip.setText(f"本轮已锁定 · 新增 {extra} 单，解锁后显示" if locked else
                         "请点待选行确定节目和次数，待选暂不计入总次数。" if choosing else "点实际轮到的那一行核对")
        table_rows = [(f"#{t.no}", t.name, t.display,
                       ("… " if t.pending else "") + t.gift, "待选" if t.needs_choice else f"{t.remaining} 次")
                      for t in rows]
        if table_rows != self._history_rows:
            populate(self.table, table_rows)
            self._history_rows = table_rows
