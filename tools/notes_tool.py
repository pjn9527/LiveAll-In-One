"""弹幕便签。未进房时可直接预览，进房后共用看播消息。"""
import sys
from collections import Counter, defaultdict
from html import escape
from time import monotonic

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QHeaderView, QDialog, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMenu, QPushButton, QScrollArea,
    QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from tools import register_tool
from tools.note_card import NoteCard, PaperBoard, colors, dark, symbol, _icon
from tools.note_queue import QueuePanel
from tools.tool_common import ToolSingleton
from listener.reply_session import replies
from util import theme
from util.gift_notes import GiftNotes, RANK_TTL, sample_notes
from util.models import CONTROL_STATUS_FINISH, ControlMessage, OnlineMessage
from util.note_audit import NoteAudit
from util.paths import log_dir


def _style():
    c = theme.get()
    ink = c["text"] if dark() else "#242839"
    muted = c["text_muted"] if dark() else "#686E82"
    border = c["hover"] if dark() else "#DCDFE9"
    return f"""
        QWidget {{ color:{ink}; font:14px "{theme.UI_FONT}"; }}
        QWidget#notesRoot {{ background:{c['bg']}; }}
        QFrame#bar, QDialog {{ background:{c['card']}; }}
        QFrame#bar {{ border-bottom:1px solid {border}; }}
        QLabel {{ background:transparent; }}
        QLabel#title {{ font-size:21px; font-weight:700; }}
        QLabel#sub {{ font-size:13px; color:{muted}; }}
        QPushButton#source {{ font-size:12px; font-weight:600; border-radius:5px; border:none; min-height:0;
            background:{'#484567' if dark() else '#EFECFF'}; color:{'#E3DCFF' if dark() else '#6651B3'}; padding:3px 8px; }}
        QPushButton, QLineEdit {{
            background:{c['card']}; border:1px solid {border}; border-radius:8px;
            padding:0 11px; font-size:13px; min-height:36px; }}
        QPushButton:hover, QMenu::item:selected {{ background:{c['hover']}; }}
        QPushButton:checked, QLineEdit:focus, QPushButton:focus {{ border-color:{c['active_line']}; }}
        QPushButton:checked {{ background:{c['hover']}; color:{c['active_line']}; }}
        QPushButton::menu-indicator {{ width:0; }}
        QMenu {{ background:{c['card']}; border:1px solid {border}; padding:4px; }}
        QMenu::item {{ padding:8px 18px; border-radius:5px; font-size:13px; }}
        QLineEdit {{ selection-background-color:{c['active_line']}; }}
        QCheckBox {{ color:{muted}; font-size:13px; spacing:6px; }}
        QScrollArea {{ border:none; background:{c['card']}; }}
        QScrollBar:vertical {{ background:transparent; width:9px; }}
        QScrollBar::handle:vertical {{ background:{c['active']}; min-height:30px; border-radius:4px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
    """


def _button(label, callback=None):
    widget = QPushButton(label)
    widget.setCursor(Qt.PointingHandCursor)
    if callback:
        widget.clicked.connect(callback)
    return widget


class GiftDetails(QDialog):
    """只展示礼物，汇总与每笔结算的单价分开看。"""
    def __init__(self, parent, card):
        super().__init__(parent)
        self.note = card.note
        self.setWindowTitle("礼物详情 · LiveAIO")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMinimumSize(355, 355)
        self.resize(min(540, self.screen().availableGeometry().width()-50), min(560, parent.height()))
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        paper, ink, muted, _ = colors(self.note.color)
        header = QFrame()
        header.setStyleSheet(f"QFrame {{ background:{paper}; color:{ink}; }}")
        intro = QVBoxLayout(header)
        intro.setContentsMargins(20, 16, 20, 14)
        title = QLabel()
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("title")
        title.setText(title.fontMetrics().elidedText(card.name, Qt.ElideRight, 315))
        intro.addWidget(title)
        self.summary = QLabel()
        self.summary.setStyleSheet(f"color:{muted};font-size:13px;")
        intro.addWidget(self.summary)
        box.addWidget(header)

        content = QVBoxLayout()
        content.setContentsMargins(16, 14, 16, 16)
        content.setSpacing(12)
        box.addLayout(content, 1)
        buttons = QHBoxLayout()
        self.grouped = _button("按礼物汇总", lambda: self.switch(False))
        self.each = _button("逐笔明细", lambda: self.switch(True))
        for btn in (self.grouped, self.each):
            btn.setCheckable(True)
            buttons.addWidget(btn)
        buttons.addStretch()
        content.addLayout(buttons)
        self.table = QTableWidget()
        self.table.setIconSize(QSize(29, 29))
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setVerticalScrollMode(QTableWidget.ScrollPerPixel)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(43)
        c = theme.get()
        self.table.setStyleSheet(f"""
            QTableWidget {{ background:{c['card']}; border:none; font-size:13px; }}
            QTableWidget::item {{ padding:0 5px; border-bottom:1px solid {c['bg']}; }}
            QHeaderView::section {{ background:{c['bg']}; color:{c['text_muted']}; padding:6px; border:none; font-size:12px; }}
        """)
        content.addWidget(self.table, 1)
        footer = QHBoxLayout()
        self.info = QLabel()
        self.info.setObjectName("sub")
        self.info.setWordWrap(True)
        footer.addWidget(self.info, 1)
        footer.addWidget(_button("关闭", self.accept))
        content.addLayout(footer)
        self.switch(False)

    def switch(self, each):
        self.grouped.setChecked(not each)
        self.each.setChecked(each)
        self.count = -1
        self.revisions = -1
        self.refresh()
        self.table.scrollToTop()

    def refresh(self):
        n = self.note
        changed = self.revisions != n.revisions
        if not changed and self.count == len(n.history) - len(n.chats):
            return
        previous = self.count
        self.revisions = n.revisions
        self.count = len(n.history) - len(n.chats)
        units = sum(n.gifts.values())
        description = f"{len(n.gifts)} 种礼物   ·   {units} 件"
        if n.provisional_count:
            description = f"已结算 {units-n.provisional_count} 件   ·   暂记 {n.provisional_count} 件"
        self.summary.setText(f"{n.amount}   ·   {description}")
        self.each.setText(f"逐笔明细  {self.count}")
        grouped = self.grouped.isChecked()
        self.info.setText("按已知钻数从高到低" if grouped else "按收到礼物的时间倒序")
        if n.estimate or n.incomplete:
            self.info.setText("「约」含本地参考价，缺价部分未计入")
        if n.provisional_count:
            self.info.setText("暂记礼物按当前数量显示，收到结算后更新原记录。缺价部分不计钻数。")
        if grouped:
            headers = ["礼物", "数量", "笔数", "合计", "状态"]
            by_name = {}
            for line in n.history:
                if line.count:
                    by_name.setdefault(line.text, []).append(line)
            result = []
            for gift, entries in by_name.items():
                values = [e.value for e in entries if e.value is not None]
                prefix = "≥ " if len(values) < len(entries) else "约 " if any(e.estimated for e in entries) else ""
                price = f"{prefix}{sum(values):,} 钻" if values else "未知"
                pending = sum(e.count for e in entries if e.provisional)
                status = f"暂记 {pending} 件" if pending else "已结算"
                result.append((sum(values) if values else -1, (gift, str(n.gifts[gift]), str(len(entries)), price, status)))
            rows = [row for _, row in sorted(result, key=lambda item: -item[0])]
        else:
            headers = ["礼物", "时间", "数量", "单价", "合计", "状态"]
            rows = []
            for line in reversed(n.history):
                if not line.count:
                    continue
                prefix = "约 " if line.estimated else ""
                unit = "未知" if line.value is None else f"{prefix}{line.value // line.count:,} 钻"
                total = "未知" if line.value is None else f"{prefix}{line.value:,} 钻"
                state = "暂记" if line.provisional else "已结算"
                rows.append((line.text, line.clock, str(line.count), unit, total, state))
                if not changed and previous >= 0 and len(rows) == self.count-previous:
                    break

        table = self.table
        scroll = table.verticalScrollBar()
        old_position = scroll.value()
        adding = not grouped and not changed and previous >= 0
        if adding:
            # 倒序明细只插入本批新礼物，已翻到旧记录时维持阅读位置。
            table.model().insertRows(0, len(rows))
        else:
            table.setColumnCount(len(headers))
            table.setHorizontalHeaderLabels(headers)
            table.setRowCount(len(rows))
            table.horizontalHeader().setResizeContentsPrecision(80)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                item = QTableWidgetItem(value)
                if j == 0:
                    item.setIcon(QIcon(_icon(value)))
                    item.setToolTip("<qt>" + escape(value) + "</qt>")
                else:
                    item.setTextAlignment(Qt.AlignCenter)
                    if j == len(headers)-1 and value.startswith("暂记"):
                        item.setForeground(QColor("#FACD82" if dark() else "#955512"))
                table.setItem(i, j, item)
        if not grouped and previous >= 0 and old_position:
            table.doItemsLayout()
            scroll.setValue(old_position + (self.count-previous) * table.rowHeight(0))


@register_tool(name="弹幕便签", desc="按送礼总钻查看弹幕，点选原话快速排节目，演完逐次勾掉。", icon="🗒", order=3)
class NotesTool(ToolSingleton, QMainWindow):
    SORTS = ("总钻从高到低", "总钻从低到高", "最近发言优先", "弹幕最多优先")

    def __init__(self, parent=None):
        if not self.guard_init(self):
            return
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("弹幕便签 · LiveAIO")
        self.setMinimumSize(370, 410)
        available = self.screen().availableGeometry()
        self.resize(min(1356, available.width()-40), min(794, available.height()-65))
        self.room = ""
        self._snapshot_at = monotonic()
        self.example_book = sample_notes(self._snapshot_at)
        self.offline_book = GiftNotes()
        self.book = self.example_book
        self.cards = []
        self._by_viewer = {}
        self.details = None
        self.sort_index = 0
        self.audit = None
        self._audit_timer = QTimer(self)
        self._audit_timer.setInterval(2000)
        self._audit_timer.timeout.connect(self._save_audit)
        self._presence_timer = QTimer(self)
        self._presence_timer.setInterval(1000)
        self._presence_timer.timeout.connect(self._refresh_presence)
        self._reply = None
        self._reply_timer = QTimer(self)
        self._reply_timer.setInterval(100)
        self._reply_timer.timeout.connect(self._poll_reply)
        self._mark_timer = QTimer(self)
        self._mark_timer.setSingleShot(True)
        self._mark_timer.timeout.connect(self._update_source)
        QApplication.instance().aboutToQuit.connect(self._finish_audit)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        self._build()
        self.restyle()
        theme.on_change(self.restyle)
        self.refresh()

    def _build(self):
        root = QWidget()
        root.setObjectName("notesRoot")
        self.setCentralWidget(root)
        box = QVBoxLayout(root)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("bar")
        box.addWidget(bar)
        self.header = QGridLayout(bar)
        self.header.setContentsMargins(24, 15, 24, 15)
        self.header.setHorizontalSpacing(15)
        self.header.setVerticalSpacing(10)
        self.brand = QWidget()
        brand = QGridLayout(self.brand)
        brand.setContentsMargins(0, 0, 0, 0)
        brand.setHorizontalSpacing(10)
        brand.setVerticalSpacing(2)
        logo = QLabel()
        logo.setPixmap(symbol("logo").pixmap(QSize(42, 42), self.devicePixelRatioF()))
        brand.addWidget(logo, 0, 0, 2, 1)
        caption = QHBoxLayout()
        caption.setSpacing(10)
        brand.addLayout(caption, 0, 1)
        title = QLabel("弹幕便签")
        title.setObjectName("title")
        caption.addWidget(title)
        self.source = _button("")
        menu = QMenu(self.source)
        menu.addAction("示例数据", lambda: self.switch_book(self.example_book))
        menu.addAction("独立手动队列", lambda: self.switch_book(self.offline_book))
        self.source.setMenu(menu)
        self.log_menu = QMenu(self.source)
        # macOS 的 ⌘M 留给系统最小化窗口。
        mark = QKeySequence("Ctrl+Shift+M" if sys.platform == "darwin" else "Ctrl+M")
        self._mark_hint = mark.toString(QKeySequence.NativeText)
        self.mark_action = self.log_menu.addAction(f"标记此刻    {self._mark_hint}", self.mark_now)
        self.log_menu.addAction("查看实测摘要", lambda: self._open_log(False))
        self.log_menu.addAction("打开日志目录", lambda: self._open_log(True))
        QShortcut(mark, self, activated=self.mark_now)
        self.source.setObjectName("source")
        self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        caption.addWidget(self.source)
        caption.addStretch()
        self.stats = QLabel()
        self.stats.setTextFormat(Qt.PlainText)
        self.stats.setObjectName("sub")
        brand.addWidget(self.stats, 1, 1)
        brand.setColumnStretch(1, 1)

        self.search = QLineEdit()
        self.search.setMinimumWidth(95)
        self.search.setMaximumWidth(255)
        self.search.setPlaceholderText("搜索昵称、礼物或弹幕")
        self.search.setClearButtonEnabled(True)
        self.search_icon = self.search.addAction(symbol("search"), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self.filter_changed)
        QShortcut(QKeySequence.Find, self, activated=self.search.setFocus)
        self.only_chats = QCheckBox("只看有弹幕")
        self.only_chats.setCursor(Qt.PointingHandCursor)
        self.only_chats.toggled.connect(self.filter_changed)
        self.sort_btn = _button(self.SORTS[0] + "  ﹀")
        self.sort_menu = QMenu(self)
        self.sort_btn.setMenu(self.sort_menu)
        for i, name in enumerate(self.SORTS):
            action = self.sort_menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(i == 0)
            action.triggered.connect(lambda _, idx=i: self.sort_by(idx))
        self.compact_filter = self.sort_menu.addAction("只看有弹幕")
        self.compact_filter.setCheckable(True)
        self.compact_filter.toggled.connect(self.only_chats.setChecked)
        self.only_chats.toggled.connect(self.compact_filter.setChecked)
        self.pin = _button("置顶", self.pin_window)
        self.pin.setCheckable(True)
        self.pin.setToolTip("让便签窗口保持在直播画面上方")
        self.compact_pin = self.sort_menu.addAction("窗口置顶")
        self.compact_pin.setCheckable(True)
        self.compact_pin.triggered.connect(self.pin.click)
        self.pin.toggled.connect(self.compact_pin.setChecked)
        self.queue_btn = _button("队列", self.show_panel)
        self.queue_btn.setCheckable(True)
        self.queue_btn.setToolTip("展开或收起表演队列")
        self._mode = self._split = None

        self.scroll = QScrollArea()
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidgetResizable(True)
        self.board = PaperBoard()
        self.scroll.setWidget(self.board)
        content = QHBoxLayout()
        content.setSpacing(0)
        box.addLayout(content, 1)
        content.addWidget(self.scroll, 1)
        self.panel = QueuePanel()
        QShortcut(self.panel.manual_key, self, activated=self.open_manual)
        self.panel.changed.connect(self.queue_status)
        self.panel.drag_started.connect(self.open_for_drag)
        self.panel.drag_finished.connect(self.close_after_drag)
        content.addWidget(self.panel)
        self._layout_header()
        self.empty = QLabel(self.board)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setObjectName("sub")
        self.empty.setWordWrap(True)
        self.scroll.viewport().installEventFilter(self)

    def _layout_header(self):
        mode = 1 if self.width() >= 1020 else 2 if self.width() >= 605 else 3
        if self.book is self.offline_book:
            mode = 0
        split = self.width() >= 690
        if self._split != split:
            self._split = split
            self.queue_btn.setChecked(split)
            self.show_panel()
        if mode == self._mode:
            return
        self._mode = mode
        grid = self.header
        margin = 24 if mode == 1 else 14
        grid.setContentsMargins(margin, 14, margin, 14)
        grid.setHorizontalSpacing(14 if mode == 1 else 8)
        while grid.count():
            grid.takeAt(0)
        if mode == 0:
            grid.addWidget(self.brand, 0, 0)
            grid.addWidget(self.pin, 0, 1, Qt.AlignRight)
        elif mode == 1:
            for col, w in enumerate((self.brand, self.search, self.only_chats, self.sort_btn, self.queue_btn, self.pin)):
                grid.addWidget(w, 0, col)
        else:
            grid.addWidget(self.brand, 0, 0, 1, 2 if mode == 3 else 1)
            grid.addWidget(self.search, 1, 0)
            if mode == 2:
                grid.addWidget(self.queue_btn, 0, 1, Qt.AlignRight)
                grid.addWidget(self.pin, 0, 2, Qt.AlignRight)
                grid.addWidget(self.only_chats, 1, 1)
                grid.addWidget(self.sort_btn, 1, 2)
            else:
                grid.addWidget(self.queue_btn, 0, 2, Qt.AlignRight)
                grid.addWidget(self.sort_btn, 1, 1, 1, 2, Qt.AlignRight)
        for widget in (self.search, self.sort_btn, self.queue_btn):
            widget.setVisible(mode != 0)
        self.only_chats.setVisible(mode in (1, 2))
        self.pin.setVisible(mode != 3)
        self.compact_pin.setVisible(mode == 3)
        self.compact_filter.setVisible(mode == 3)
        self.search.setMaximumWidth(255 if mode == 1 else 10000)

    def show_panel(self):
        manual_only = self.book is self.offline_book
        show = manual_only or self.queue_btn.isChecked()
        self.panel.setMinimumWidth(312 if self._split else 0)
        self.panel.setMaximumWidth(680 if manual_only else 312 if self._split else 10000)
        self.scroll.setVisible(not manual_only and (self._split or not show))
        self.panel.setVisible(show)
        self.queue_status()

    def open_manual(self):
        self.queue_btn.setChecked(True)
        self.show_panel()
        self.panel.open_manual()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_header()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.scroll.viewport():
            self._layout_cards()
        return super().eventFilter(obj, event)

    def _layout_cards(self):
        viewport = self.scroll.viewport()
        w = viewport.width()
        margin, gap = (18, 12) if w >= 680 else (10, 8)
        cols = max(1, (w - 2*margin + gap) // (309 + gap))
        width = (w - 2*margin + gap) // cols - gap
        height = NoteCard.HEIGHT
        rows = (len(self.cards) + cols-1) // cols
        self.board.setMinimumHeight(2*margin + rows*(height+gap) - gap)
        for i, card in enumerate(self.cards):
            row, col = divmod(i, cols)
            card.setGeometry(margin + col*(width+gap), margin + row*(height+gap), width, height)
        self.empty.setGeometry(16, 0, w-32, viewport.height())

    def restyle(self, *_):
        self.setStyleSheet(_style())
        c = theme.get()
        self.search_icon.setIcon(symbol("search", c["text_muted"]))
        self.pin.setIcon(symbol("pin", c["text"]))
        self.sort_btn.setIcon(symbol("sort", c["text"]))
        self.board.update()
        self.panel.restyle()
        for card in self._by_viewer.values():
            card.restyle()

    def pin_window(self, checked):
        self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
        self.show()

    def sort_by(self, index):
        self.sort_index = index
        for i, action in enumerate(self.sort_menu.actions()[:len(self.SORTS)]):
            action.setChecked(i == index)
        self.sort_btn.setText(self.SORTS[index] + "  ﹀")
        self.filter_changed()

    def filter_changed(self):
        self.scroll.verticalScrollBar().setValue(0)
        self.refresh()

    def set_room(self, room):
        if self.room == room:
            return
        self._finish_audit("切换房间" if room else "结束看播")
        self.room = room
        if room:
            self.example_book = self.offline_book = None
            self.source.setMenu(self.log_menu)
            self._start_audit()
            self.switch_book(GiftNotes())
        else:
            self._snapshot_at = monotonic()
            self.book.clear_ranks()
            self.panel.cancel_drag()
            self.panel.cancel_manual()
            self.refresh()

    def switch_book(self, book):
        if book is None or self.book is book:
            return
        self.panel.cancel_drag()
        self.panel.cancel_manual()
        if self.details:
            self.details.close()
        self.book = book
        for card in self._by_viewer.values():
            card.hide()
            card.deleteLater()
        self.cards.clear()
        self._by_viewer.clear()
        self.search.clear()
        self.only_chats.setChecked(False)
        self.scroll.verticalScrollBar().setValue(0)
        self._layout_header()
        self.show_panel()
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self._start_audit()
        self._refresh_presence()

    def closeEvent(self, event):
        self._finish_audit("关闭便签")
        if self.room:
            self.book.clear_ranks()
        super().closeEvent(event)

    def _start_audit(self):
        if not self.room or not self.isVisible() or self._audit_timer.isActive():
            return
        self.audit = NoteAudit(log_dir() / "notes", self.room)
        self._audit_timer.start()
        self._presence_timer.start()
        self._save_audit()
        self._update_source()

    def _finish_audit(self, reason="程序退出"):
        if self._reply:
            card, future, _ = self._reply
            future.cancel()
            self._reply = None
            self._reply_timer.stop()
            card.set_reply_result("已停止，请到网页核对")
        self._mark_timer.stop()
        self._presence_timer.stop()
        if self._audit_timer.isActive():
            self._audit_timer.stop()
            self.audit.flush(reason)

    def _save_audit(self):
        if self.audit:
            error = self.audit.error
            self.audit.flush()
            if self.audit.error != error:
                self._update_source()

    def mark_now(self):
        if self._audit_timer.isActive():
            self.audit.mark()
            self._save_audit()
            self._mark_timer.start(1600)
            self._update_source()

    def _open_log(self, folder):
        if self.audit:
            self._save_audit()
            path = self.audit.directory if folder else self.audit.summary
            if path.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def process_message(self, msg):
        if not self.room or not self.isVisible():
            return
        if isinstance(msg, ControlMessage) and msg.status == CONTROL_STATUS_FINISH:
            self.set_room("")
            return
        receipt = self.book.apply(msg)
        if isinstance(msg, OnlineMessage):
            matched = self._refresh_presence()
            if self._audit_timer.isActive():
                self.audit.record_ranks(len(msg.ranked_ids), matched, self.book.rank_at)
            return
        if receipt is None:
            return
        if receipt.note and not self._timer.isActive():
            self._timer.start(180)
        if self._audit_timer.isActive():
            self.audit.record(msg, receipt)

    def _refresh_presence(self):
        now = monotonic() if self.room else self._snapshot_at
        listed = self.book.visible_on_board(now)
        ended = not self.room and self.book is not self.example_book
        for card in self.cards:
            card.presence.sync(card.note in listed, now, ended, listed.get(card.note))
        if self.room:
            fresh = self.book.rank_at is not None and now - self.book.rank_at < RANK_TTL
            status = (f"在线榜可见 {len(listed)} / {len(self.book.notes)} 位送礼观众"
                      if fresh and self.book.board.ranked_ids else "暂无可用的在线榜")
            tip = f"房间 {self.room}\n{status}。未上榜的观众仍可能在看直播。"
            if self.stats.toolTip() != tip:
                self.stats.setToolTip(tip)
        return len(listed)

    def open_gifts(self, card):
        self.details = GiftDetails(self, card)
        self.details.finished.connect(lambda: setattr(self, "details", None))
        self.details.open()

    def enqueue(self, card):
        self.panel.enqueue(card.note, card.edit.text())
        card.edit.clear()
        card.chats.clearSelection()

    def _prepare_reply(self, card, text):
        if not self.room or not self.isVisible() or self._by_viewer.get(card.note) is not card:
            card.set_reply_result("请先用「跟随浏览器看播」进入直播间")
            return
        if self._reply:
            card.set_reply_result("请等上一条草稿处理完")
            return
        try:
            uid, name, ids, duplicate = self.book.reply_target(card.note)
            recent = card.note.history[-32:]
            future = replies.prepare(self.room, uid, name, text, ids, duplicate,
                                     chats=[line.text for line in recent if not line.count],
                                     gifts=[line.text for line in recent if line.count])
        except ValueError as error:
            card.set_reply_result(str(error))
            return
        self._reply = card, future, monotonic()
        card.set_reply_result("正在核对网页中的 @ 对象…", busy=True)
        self._reply_timer.start()

    def _poll_reply(self):
        if not self._reply:
            return
        card, future, since = self._reply
        if not future.done():
            if monotonic() - since < 6:
                return
            future.cancel()
        self._reply = None
        self._reply_timer.stop()
        result = "网页未响应，请核对或复制" if future.cancelled() else future.result()
        card.set_reply_result(result)
        if self._audit_timer.isActive():
            self.audit.record_reply(result)

    def open_for_drag(self):
        self._was_open = self.queue_btn.isChecked()
        if not self._was_open:
            self.queue_btn.setChecked(True)
            self.show_panel()
            self.centralWidget().layout().activate()

    def close_after_drag(self, placed):
        if not self._was_open and (not self._split or not placed):
            self.queue_btn.setChecked(False)
            self.show_panel()

    def locate(self, card):
        self.queue_btn.setChecked(True)
        self.show_panel()
        self.panel.locate(card.note)

    def queue_status(self):
        queue = self.book.queue
        self.queue_btn.setText("返回便签" if not self._split and self.queue_btn.isChecked()
                               else f"队列  {len(queue.pending)}")
        positions = defaultdict(list)
        for i, item in enumerate(queue.pending, 1):
            positions[item.viewer].append(i)
        performed = Counter(e.viewer for e in queue.done)
        for card in self.cards:
            card.queue_status(positions[card.note], performed[card.note])

    def _update_source(self):
        tip = "切换示例与手动队列，进入直播间后清空"
        if self.book is self.example_book:
            source = "示例数据  ﹀"
        elif self.book is self.offline_book:
            source = "手动队列  ﹀"
        else:
            active = self._audit_timer.isActive()
            self.mark_action.setEnabled(active)
            source = "记录中  ﹀" if active else "上场日志  ﹀"
            tip = f"查看本机实测摘要或按 {self._mark_hint} 标记此刻。日志不含观众原始标识、昵称或弹幕正文。"
            if self.audit and self.audit.error:
                source = "写入失败  ﹀"
                tip = f"实测日志写入失败（{self.audit.error}），请检查日志目录和剩余空间。"
            elif self._mark_timer.isActive():
                source = "已标记  ﹀"
        self.source.setText(source)
        self.source.setFixedWidth(self.source.fontMetrics().horizontalAdvance(self.source.text())+18)
        self.source.setToolTip(tip)

    def refresh(self):
        self._timer.stop()
        if self.panel.dragging:
            # 持续收消息，放手后再更新礼物排行和便签布局。
            self._timer.start(180)
            return
        if self.details:
            self.details.refresh()
        self._update_source()
        query = self.search.text().strip().casefold()
        notes = self.book.ranked(self.sort_index)
        names = Counter(n.name for n in notes)
        numbers = Counter()
        labels = {}
        for note in self.book.notes.values():
            numbers[note.name] += 1
            labels[note] = note.name if names[note.name] == 1 else f"{note.name} · {numbers[note.name]:02d}"
        self.panel.sync(self.book.queue, labels, manual_only=self.book is self.offline_book)
        visible = []
        for rank, note in enumerate(notes, 1):
            if self.only_chats.isChecked() and not note.chats:
                continue
            name = labels[note]
            if query not in name.casefold() and not note.matches(query):
                continue
            # 按观众保留控件。礼物排行改变时，输入焦点、批注和滚动位置跟着本人走。
            card = self._by_viewer.get(note)
            if card is None:
                card = self._by_viewer[note] = NoteCard(self.board, note)
                card.chats.line_pressed.connect(lambda text, point, n=note: self.panel.arm(n, text, point))
                card.gifts_requested.connect(lambda c=card: self.open_gifts(c))
                card.queue_requested.connect(lambda c=card: self.enqueue(c))
                card.reply_requested.connect(lambda text, c=card: self._prepare_reply(c, text))
                card.show_queue.connect(lambda c=card: self.locate(c))
            visible.append(card)
            card.bind(name, rank, query)
            card.show()
        for card in set(self.cards) - set(visible):
            card.hide()
        self.cards = visible
        self.queue_status()
        total = sum(len(n.chats) for n in notes)
        self.stats.setToolTip("")
        self.stats.setText(f"{len(notes)} 位送礼观众  ·  {total} 条弹幕" if len(visible) == len(notes)
                           else f"显示 {len(visible)} / {len(notes)} 张便签")
        self.empty.setText("「只看有弹幕」已隐藏未发言的送礼观众\n取消勾选即可查看所有送礼便签" if notes and self.only_chats.isChecked() and not query else
                           "没有匹配的便签，请调整搜索或筛选" if notes else
                           "等待送礼观众…\n收到礼物后，同一观众之前发过的弹幕也会显示在这里。"
                           if self.room else "本场未收到礼物")
        if self.book is self.offline_book:
            self.stats.setText("进入直播间或退出程序后清空")
        elif self.room:
            shown = str(len(notes)) if len(visible) == len(notes) else f"{len(visible)}/{len(notes)}"
            counts = f" · {shown} 人 · {total} 条弹幕"
            metrics = self.stats.fontMetrics()
            room = metrics.elidedText(f"房间 {self.room}", Qt.ElideRight, max(36, 196-metrics.horizontalAdvance(counts)))
            self.stats.setText(room + counts)
        self._refresh_presence()
        self.empty.setVisible(not visible)
        self._layout_cards()
