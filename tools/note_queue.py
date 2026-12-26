"""便签旁的手动表演队列。只在排位、状态或关联昵称发生变化时更新。"""
from html import escape

from PySide6.QtCore import QEvent, QPoint, Qt, Signal, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QInputDialog, QLabel, QMenu, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from tools.manual_entry import ManualEntryDialog
from tools.note_card import colors, dark, symbol
from util import theme

_DROP_TIP = "拖入弹幕排队  ·  拖动序号调位"


class _Number(QLabel):
    """仅待演队列的序号可拖动，以免误触演完按钮。"""
    picked = Signal(QPoint)

    def __init__(self, text):
        super().__init__(text)
        self.setObjectName("pos")
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("按住序号，拖到新位置")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            event.accept()
            self.picked.emit(event.globalPosition().toPoint())


def _action(text, callback=None, tip=""):
    button = QPushButton(text)
    button.setCursor(Qt.PointingHandCursor)
    if callback:
        button.clicked.connect(callback)
    if tip:
        button.setToolTip(tip)
        button.setAccessibleName(tip)
    return button


def _label(text, role):
    label = QLabel()
    label.setObjectName(role)
    label.setTextFormat(Qt.PlainText)
    label.setText(text)
    return label


class QueuePanel(QFrame):
    changed = Signal()
    drag_started = Signal()
    drag_finished = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setObjectName("queue")
        self.queue = None
        self.manual_only = False
        self.manual_dialog = None
        self.labels = {}
        self.widgets = {}
        self._press = None
        self.dragging = False
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(40)
        self._scroll_timer.timeout.connect(self._scroll_drag)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(16, 18, 16, 16)
        self._layout.setSpacing(14)
        heading = QHBoxLayout()
        heading.addWidget(_label("表演队列", "heading"))
        heading.addStretch()
        self.pending = _action("", lambda: self.render(False))
        self.done = _action("", lambda: self.render(True))
        for b in (self.pending, self.done):
            b.setCheckable(True)
            b.setObjectName("tab")
            heading.addWidget(b)
        self._layout.addLayout(heading)
        self.manual_key = QKeySequence(QKeySequence.New)
        self._manual_hint = self.manual_key.toString(QKeySequence.NativeText)
        self.manual = _action("＋  手动添加", lambda: self.open_manual(), f"手动添加节目 ({self._manual_hint})")
        self.manual.setObjectName("manual")
        self._layout.addWidget(self.manual)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._layout.addWidget(self.scroll, 1)
        self.marker = QFrame(self.scroll.viewport())
        self.marker.setObjectName("insertLine")
        self.marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.marker.hide()
        self.drop_tip = _label(_DROP_TIP, "dropTip")
        self.drop_tip.setAlignment(Qt.AlignCenter)
        self.drop_tip.setFixedHeight(40)
        self.drop_tip.setToolTip("拖到节目之间可插入，拖到这里排到队尾。按 Esc 取消。")
        self._layout.addWidget(self.drop_tip)
        self.footer = QFrame()
        self.footer.setObjectName("footer")
        last = QHBoxLayout(self.footer)
        last.setContentsMargins(0, 13, 0, 0)
        label_box = QVBoxLayout()
        label_box.addWidget(_label("最近已演完", "hint"))
        self.recent = _label("", "finished")
        self.recent.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        label_box.addWidget(self.recent)
        last.addLayout(label_box, 1)
        self.undo = _action("撤销", self.restore_last, "撤销最近一次演完")
        last.addWidget(self.undo)
        self._layout.addWidget(self.footer)
        self.restyle()

    def restyle(self):
        c = theme.get()
        violet = "#C5BBFF" if dark() else "#6049C6"
        pale = "#494269" if dark() else "#F0EDFF"
        border = c["hover"] if dark() else "#E1E3EC"
        self.setStyleSheet(f"""
            QFrame#queue {{ background:{c['card']}; border-left:1px solid {border}; }}
            QWidget#entries, QScrollArea {{ background:{c['card']}; border:none; }}
            QLabel#heading {{ font-size:17px; font-weight:700; }}
            QLabel#viewer {{ font-size:14px; font-weight:600; }}
            QLabel#program {{ font-size:15px; }}
            QLabel#hint, QLabel#finished {{ font-size:13px; color:{c['text_muted']}; }}
            QFrame#entry {{ border:1px solid {border}; border-radius:10px; }}
            QFrame#first {{ background:{'#3D3958' if dark() else '#F8F7FF'}; border:1px solid {violet}; border-radius:10px; }}
            QFrame#footer {{ border-top:1px solid {border}; }}
            QFrame#insertLine {{ background:{violet}; border-radius:2px; }}
            QLabel#dropTip {{ border:1px dashed {violet}; border-radius:8px; color:{violet}; font-size:13px; }}
            QLabel#dropTip[active="true"] {{ background:{pale}; font-weight:600; border-style:solid; }}
            QPushButton {{ font-size:13px; min-height:26px; border-radius:6px; padding:0 8px;
                           color:{c['text']}; background:transparent; border:none; }}
            QPushButton:hover {{ background:{c['hover']}; }}
            QPushButton:disabled {{ color:{c['active']}; }}
            QPushButton#tab:checked, QPushButton#finish {{ color:{violet}; background:{pale}; font-weight:600; }}
            QPushButton#primary, QPushButton#finish:hover {{ background:{violet}; color:{c['card']}; font-weight:600; }}
            QPushButton#primary:hover {{ background:{c['active_line']}; }}
            QPushButton#move {{ font-size:16px; padding:0; }}
            QPushButton#manual {{ background:{pale}; color:{violet}; font-size:14px;
                                  font-weight:600; min-height:34px; border-radius:8px; }}
            QPushButton#manual:hover {{ border:1px solid {violet}; }}
        """)
        if self.queue:
            self.render()

    def sync(self, queue, labels, *, manual_only=False):
        new_room = queue is not self.queue
        if new_room:
            self.cancel_manual()
        redraw = new_room or any(self.labels.get(e.viewer) != labels.get(e.viewer)
                                 for e in (*queue.pending, *queue.done))
        self.queue, self.labels, self.manual_only = queue, labels, manual_only
        if self.manual_dialog:
            self.manual_dialog.sync_viewers()
        if redraw:
            self.render(False if new_room else None)

    def viewer_name(self, viewer):
        return self.labels.get(viewer, viewer.name) or "未填观众"

    def cancel_manual(self):
        if self.manual_dialog:
            self.manual_dialog.reject()

    def open_manual(self, entry=None):
        if self.manual_dialog or self._press is not None:
            return
        dialog = self.manual_dialog = ManualEntryDialog(self, entry)
        dialog.finished.connect(lambda result: self._manual_finished(dialog, entry, result))
        dialog.open()

    def _manual_finished(self, dialog, entry, result):
        if self.manual_dialog is not dialog:
            return
        self.manual_dialog = None
        if not result or not dialog.confirm.isEnabled():
            return
        viewer = dialog.viewer()
        title = dialog.title.text().strip() or "节目待定"
        index = dialog.position.currentData()
        if entry is None:
            for offset in range(dialog.count.value()):
                added = self.queue.add(viewer, title, index + offset, manual=True)
                if offset == 0:
                    entry = added
        elif entry in self.queue.pending:
            entry.viewer, entry.title = viewer, title
            self.queue.move(entry, index)
        else:
            return
        self.render(False, target=entry)
        self.changed.emit()

    def _row(self, entry, i, done):
        frame = QFrame()
        frame.setObjectName("entry" if done or i else "first")
        box = QVBoxLayout(frame)
        box.setContentsMargins(12, 10, 12, 11)
        box.setSpacing(7)
        head = QHBoxLayout()
        head.setSpacing(6)
        paper, _, _, ink = colors(entry.viewer.color)
        number = _label("", "pos") if done else _Number(f"{i+1:02d}")
        if done:
            number.setPixmap(symbol("check", ink).pixmap(16, 16))
        else:
            number.picked.connect(lambda point: self.arm(entry.viewer, entry.title, point, entry))
        number.setFixedSize(26, 23)
        number.setAlignment(Qt.AlignCenter)
        number.setStyleSheet(f"background:{paper}; color:{ink}; border-radius:5px; font-size:13px; font-weight:600;")
        head.addWidget(number)
        name = _label(self.viewer_name(entry.viewer), "viewer")
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        name.setToolTip("<qt>" + escape(name.text()) + "</qt>")
        head.addWidget(name, 1)
        if not done:
            for label, delta, tip in (("↑", -1, "上移一位"), ("↓", 1, "下移一位")):
                move = _action(label, lambda _, index=i+delta: self.move(entry, index), tip)
                move.setObjectName("move")
                move.setFixedWidth(24)
                move.setEnabled(0 <= i+delta < len(self.queue.pending))
                head.addWidget(move)
            more = _action("•••", tip="修改节目或指定排位")
            more.setFixedWidth(34)
            more.clicked.connect(lambda: self.menu(more, entry))
            head.addWidget(more)
        box.addLayout(head)
        title = _label(entry.title, "finished" if done else "program")
        title.setToolTip("<qt>" + escape(entry.title) + "</qt>")
        title.setWordWrap(True)
        title.setMinimumWidth(1)
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        if done:
            font = title.font()
            font.setStrikeOut(True)
            title.setFont(font)
        box.addWidget(title)
        bottom = QHBoxLayout()
        status = "已演完" if done else "当前节目" if i == 0 else f"排第 {i+1} 位"
        bottom.addWidget(_label(status + ("  ·  手动" if entry.manual else ""), "hint"))
        bottom.addStretch()
        action = _action("撤销" if done else "演完", lambda: self.change_state(entry, done))
        if not done:
            action.setIcon(symbol("check", theme.get()["card"] if i == 0 else
                                  "#C5BBFF" if dark() else "#6049C6"))
        action.setObjectName("finish" if done or i else "primary")
        bottom.addWidget(action)
        box.addLayout(bottom)
        return frame

    def arm(self, note, title, point, moving=None):
        """按下时固定观众和原话，移动超过系统阈值才从单击切为拖动。"""
        if self._press is not None:
            self.cancel_drag()
        self._press = point
        self._note = note
        self._title = title
        self._moving = moving
        # 仅在本次手势内接收本程序的 Qt 事件，跨控件时也能收到松手。
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, obj, event):
        if self._press is None:
            return False
        kind = event.type()
        if obj is self.window() and kind in (QEvent.WindowDeactivate, QEvent.Close, QEvent.Hide):
            self.cancel_drag()
            return False
        if not isinstance(obj, QWidget):
            return False
        if kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.cancel_drag()
            return True
        if kind not in (QEvent.MouseMove, QEvent.MouseButtonRelease):
            return False
        release = kind == QEvent.MouseButtonRelease
        if release and event.button() != Qt.LeftButton:
            return False
        point = event.globalPosition().toPoint()
        if not self.dragging:
            if (point-self._press).manhattanLength() < QApplication.startDragDistance():
                if release:
                    self.cancel_drag()
                return False
            if not release and not (event.buttons() & Qt.LeftButton):
                self.cancel_drag()
                return False
            self._begin_drag()
        slot = self._target(self.mapFromGlobal(point))
        if release:
            self._end_drag(slot)
        else:
            cursor = self.window().mapFromGlobal(point)
            self.ghost.move(max(0, min(cursor.x()-12, self.window().width()-self.ghost.width())),
                            max(0, cursor.y()-self.ghost.height()-8))
        return True

    def _begin_drag(self):
        self.dragging = True
        self._was_done = self.done.isChecked()
        self.drag_started.emit()
        if self._was_done:
            self.render(False)
        self._origin = self.queue.pending.index(self._moving) if self._moving else None
        paper, ink, _, accent = colors(self._note.color)
        self.ghost = QLabel(self.window())
        self.ghost.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.ghost.setTextFormat(Qt.PlainText)
        self.ghost.setStyleSheet(f"background:{paper}; color:{ink}; border:1px solid {accent};"
                                 f"border-radius:8px; padding:8px 12px; font:14px '{theme.UI_FONT}';")
        elide = self.ghost.fontMetrics().elidedText
        self.ghost.setText(elide(self.viewer_name(self._note), Qt.ElideRight, 214) + "\n"
                           + elide(self._title.replace("\n", " "), Qt.ElideRight, 214))
        self.ghost.adjustSize()
        self.ghost.show()
        self.ghost.raise_()
        self.grabMouse(Qt.ClosedHandCursor)

    def cancel_drag(self):
        if self._press is not None:
            self._end_drag(None)

    def _end_drag(self, slot):
        QApplication.instance().removeEventFilter(self)
        self._press = None
        note, title, moving = self._note, self._title, self._moving
        self._note = self._title = self._moving = None
        if not self.dragging:
            return
        self.dragging = False
        self.releaseMouse()
        self.ghost.hide()
        self.ghost.deleteLater()
        self._clear_target()
        if slot is not None:
            if moving is None:
                self.enqueue(note, title, slot)
            elif slot != self._origin:
                self.move(moving, slot)
        elif self._was_done:
            self.render(True)
        self.drag_finished.emit(slot is not None)

    def _clear_target(self):
        self._scroll_timer.stop()
        self.marker.hide()
        self._set_hint(False, "拖到节目之间插入，或拖到这里排到队尾" if self.dragging else self.drop_text())

    def drop_text(self):
        return f"拖动序号调位  ·  {self._manual_hint} 添加节目" if self.manual_only else _DROP_TIP

    def _set_hint(self, active, text):
        if self.drop_tip.property("active") != active:
            self.drop_tip.setProperty("active", active)
            self.drop_tip.style().unpolish(self.drop_tip)
            self.drop_tip.style().polish(self.drop_tip)
        self.drop_tip.setText(text)

    def _target(self, point):
        """用行中点区分前后，换算为移走原节目后的目标下标。"""
        viewport = self.scroll.viewport()
        pos = viewport.mapFrom(self, point)
        tail = self.drop_tip.geometry().contains(point)
        if not tail and not viewport.rect().contains(pos):
            self._clear_target()
            return None
        self._point = point
        self._step = 0
        rows = list(self.widgets.values())
        slot = len(rows)
        if tail:
            self.marker.hide()
        else:
            y = self.scroll.widget().mapFrom(viewport, pos).y()
            slot = next((i for i, row in enumerate(rows) if y < row.geometry().center().y()), len(rows))
            if rows:
                gap = rows[slot].y()-6 if slot < len(rows) else rows[-1].geometry().bottom()+6
                line_y = self.scroll.widget().mapTo(viewport, QPoint(0, gap)).y()
                self.marker.setGeometry(0, max(0, min(viewport.height()-4, line_y-2)), viewport.width()-3, 4)
                self.marker.raise_()
                self.marker.show()
            if pos.y() < 30:
                self._step = -14
            elif pos.y() > viewport.height()-30:
                self._step = 14
        if self._step and not self._scroll_timer.isActive():
            self._scroll_timer.start()
        if not self._step:
            self._scroll_timer.stop()
        if self._origin is not None and slot > self._origin:
            slot -= 1
        self._set_hint(True, f"松开排到第 {slot+1} 位" if slot != self._origin else "位置不变")
        return slot

    def _scroll_drag(self):
        bar = self.scroll.verticalScrollBar()
        old = bar.value()
        bar.setValue(old + self._step)
        if old == bar.value():
            self._scroll_timer.stop()
        else:
            self._target(self._point)

    def menu(self, button, entry):
        menu = QMenu(button)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.addAction("修改手动记录…" if entry.manual else "修改节目…", lambda: self.edit(entry))
        menu.addAction("排到第一位", lambda: self.move(entry, 0))
        menu.addAction("设置排位…", lambda: self.set_position(entry))
        menu.addAction("再排一次", lambda: self.repeat(entry))
        menu.addSeparator()
        menu.addAction("移出队列", lambda: self.remove(entry))
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def edit(self, entry):
        if entry.manual:
            self.open_manual(entry)
            return
        text, ok = QInputDialog.getText(self, "修改节目", self.viewer_name(entry.viewer), text=entry.title)
        if ok and text.strip() and entry in self.queue.pending:
            entry.title = text.strip()
            self.render(target=entry)

    def set_position(self, entry):
        pos, ok = QInputDialog.getInt(self, "设置排位", "排到第几位", self.queue.pending.index(entry)+1,
                                      1, len(self.queue.pending))
        if ok and entry in self.queue.pending:
            self.move(entry, pos-1)

    def move(self, entry, index):
        self.queue.move(entry, index)
        self.render(False, target=entry)
        self.changed.emit()

    def repeat(self, entry):
        self.enqueue(entry.viewer, entry.title, manual=entry.manual)

    def enqueue(self, note, text, index=None, *, manual=False):
        entry = self.queue.add(note, text, index, manual=manual)
        self.render(False, target=entry)
        self.changed.emit()

    def remove(self, entry):
        self.queue.pending.remove(entry)
        self.render(False)
        self.changed.emit()

    def change_state(self, entry, restore):
        if restore:
            self.queue.restore(entry)
        else:
            self.queue.finish(entry)
        self.render(False if restore or self.queue.pending else True, target=entry if restore else None)
        self.changed.emit()

    def restore_last(self):
        if self.queue.done:
            self.change_state(self.queue.done[0], True)

    def locate(self, note):
        for entries in (self.queue.pending, self.queue.done):
            for entry in entries:
                if entry.viewer is note:
                    self.render(entries is self.queue.done, entry)
                    return

    def render(self, done=None, target=None):
        done = self.done.isChecked() if done is None else done
        entries = self.queue.done if done else self.queue.pending
        self.pending.setText(f"待演 {len(self.queue.pending)}")
        self.done.setText(f"已演 {len(self.queue.done)}")
        self.pending.setChecked(not done)
        self.done.setChecked(done)
        self.drop_tip.setText(self.drop_text())
        self.drop_tip.setVisible(not done)
        self.footer.setVisible(not done and bool(self.queue.done))
        if self.queue.done:
            last = self.queue.done[0]
            text = f"{self.viewer_name(last.viewer)}  ·  {last.title}"
            self.recent.setText(self.recent.fontMetrics().elidedText(text, Qt.ElideRight, 187))
            self.recent.setToolTip("<qt>" + escape(text) + "</qt>")
            font = self.recent.font()
            font.setStrikeOut(True)
            self.recent.setFont(font)
        body = QWidget()
        body.setObjectName("entries")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 3, 0)
        layout.setSpacing(11)
        self.widgets = {}
        for i, entry in enumerate(entries):
            row = self._row(entry, i, done)
            self.widgets[entry] = row
            layout.addWidget(row)
        if not entries:
            empty = _label("还没有演完的节目" if done else
                           "点击上方「手动添加」开始排队\n只填节目或观众即可" if self.manual_only else
                           f"拖入弹幕或手动添加节目\n{self._manual_hint} 快速排队", "hint")
            empty.setAlignment(Qt.AlignCenter)
            layout.addStretch()
            layout.addWidget(empty)
        layout.addStretch()
        old = self.scroll.takeWidget()
        if old:
            old.deleteLater()
        self.scroll.setWidget(body)
        if target is not None:
            QTimer.singleShot(0, self, lambda: self.reveal(target))

    def reveal(self, target):
        if target in self.widgets:
            self.scroll.ensureWidgetVisible(self.widgets[target], 0, 8)
