"""弹幕便签的纸张、图标与弹幕滚动区。"""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication, QFrame, QLabel, QLineEdit, QListView, QMenu, QPushButton, QStyle, QStyledItemDelegate, QWidget,
)

from gift.gift_info import get_icon_path
from util import theme


# 颜色跟随观众，不随排行改变。
_PAPER = ("#FFF1B9", "#D4F3E5", "#EAE2FF", "#FFDFCC", "#DCEEFF", "#FFDFEA")
_NIGHT = ("#514734", "#294B46", "#453F62", "#5B4038", "#2E4965", "#563D51")
_INK = ("#855709", "#17614B", "#624A9B", "#944723", "#2B618C", "#984463")


def dark():
    return QColor(theme.get()["bg"]).lightness() < 128


def colors(index):
    i = index % len(_PAPER)
    if dark():
        return _NIGHT[i], "#F9F8FA", "#D7D5DF", _PAPER[i]
    return _PAPER[i], "#292C38", "#5B5D66", _INK[i]


def _font(size, bold=False):
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(size)
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return f


def _poly(*points):
    return QPolygonF([QPointF(x, y) for x, y in points])


def symbol(kind, color="#52586B"):
    """矢量图标在 Windows 高缩放下也保持清晰。"""
    pix = QPixmap(72, 72)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.scale(3, 3)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if kind == "logo":
        p.setPen(Qt.NoPen)
        p.translate(12, 12)
        p.rotate(-11)
        p.setBrush(QColor("#9990ED"))
        p.drawRoundedRect(QRectF(-10, -9, 18, 18), 3, 3)
        p.rotate(16)
        p.setBrush(QColor("#FFD15C"))
        p.drawRoundedRect(QRectF(-8, -9, 18, 19), 3, 3)
        p.setPen(QPen(QColor("#725222"), 1.45, Qt.SolidLine, Qt.RoundCap))
        for y, end in ((-3, 6), (1, 5), (5, 2)):
            p.drawLine(-4, y, end, y)
    elif kind == "search":
        p.drawEllipse(QPointF(10.5, 10.5), 6.7, 6.7)
        p.drawLine(16, 16, 21, 21)
    elif kind == "pin":
        p.translate(12, 12)
        p.rotate(35)
        p.drawPolyline(_poly((-5, -9), (5, -9), (4, -7), (4, -2), (7, 1),
                             (7, 2), (-7, 2), (-7, 1), (-4, -2), (-4, -7), (-5, -9)))
        p.drawLine(0, 2, 0, 10)
    elif kind == "check":
        p.drawPolyline(_poly((4, 12), (10, 18), (21, 6)))
    elif kind == "sort":
        p.drawLine(6, 4, 6, 20)
        p.drawPolyline(_poly((2.5, 16.5), (6, 20), (9.5, 16.5)))
        for y, end in ((5, 21), (10, 18), (15, 15)):
            p.drawLine(11, y, end, y)
    p.end()
    return QIcon(pix)


@lru_cache(maxsize=256)
def _icon(gift):
    # 直播消息只可命中随程序提供的图标文件。
    if Path(gift).name != gift or any(c in gift for c in '/\\:*?"<>|\0'):
        return QPixmap()
    path = get_icon_path(gift)
    return QPixmap(path).scaled(60, 60, Qt.KeepAspectRatio, Qt.SmoothTransformation) if path else QPixmap()


def _paper(p, bounds, fill, accent, index, focused):
    w, h = bounds.width(), bounds.height()
    p.translate(bounds.left(), bounds.top())
    path = QPainterPath()
    path.moveTo(9, 0)
    path.lineTo(w-9, 0)
    path.quadTo(w, 0, w, 9)
    path.lineTo(w, h-21)
    path.lineTo(w-21, h)
    path.lineTo(9, h)
    path.quadTo(0, h, 0, h-9)
    path.lineTo(0, 9)
    path.quadTo(0, 0, 9, 0)
    path.closeSubpath()
    for i in (1, 2, 3):
        p.fillPath(path.translated(0, i+1), QColor(35, 34, 55, 9 if focused else 6))
    p.fillPath(path, QColor(fill))
    p.setPen(QPen(QColor(accent) if focused else QColor(45, 41, 49, 22), 1.5 if focused else 1))
    p.drawPath(path)
    p.setPen(Qt.NoPen)
    fold = QColor(accent)
    fold.setAlpha(55)
    p.setBrush(fold)
    p.drawPolygon(_poly((w-21, h), (w-21, h-21), (w, h-21)))
    # 一小段半透明纸胶带。
    p.save()
    p.translate(w/2, 0)
    p.rotate((-4, 3, -2, 4, -3, 2)[index % 6])
    p.setBrush(QColor(255, 253, 237, 150 if not dark() else 65))
    p.setPen(QPen(QColor(116, 105, 81, 30), .7))
    p.drawRect(QRectF(-34, -7, 68, 15))
    p.setClipRect(QRectF(-34, -7, 68, 15))
    p.setPen(QPen(QColor(168, 144, 95, 30), 2))
    for x in range(-46, 40, 6):
        p.drawLine(x, 8, x+12, -8)
    p.restore()


class PaperBoard(QWidget):
    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.get()["bg"] if dark() else "#F6F7FA"))
        p.setPen(QPen(QColor(140, 146, 166, 56), 1.5, Qt.SolidLine, Qt.RoundCap))
        for y in range(10, self.height(), 20):
            if _event.rect().top()-1 <= y <= _event.rect().bottom()+1:
                for x in range(10, self.width(), 20):
                    p.drawPoint(x, y)
        p.end()


class _ChatRows(QAbstractListModel):
    def __init__(self, note, parent):
        super().__init__(parent)
        self.lines = note.chats
        self.length = 0

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.length

    def data(self, index, role):
        if index.isValid() and role == Qt.DisplayRole:
            return self.lines[index.row()].text

    def append_new(self):
        if self.length == len(self.lines):
            return
        self.beginInsertRows(QModelIndex(), self.length, len(self.lines)-1)
        self.length = len(self.lines)
        self.endInsertRows()


class _ChatDelegate(QStyledItemDelegate):
    flags = Qt.AlignLeft | Qt.AlignTop | Qt.TextWrapAnywhere

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.metrics = QFontMetrics(_font(14))
        self.width = 0
        self.heights = {}

    def sizeHint(self, option, index):
        # 保留滚动条的宽度。窗口切换时 viewport 会临时变窄，不能用它来缓存行高。
        width = max(60, self.view.width()-6)
        if self.width != width:
            self.width = width
            self.heights.clear()
        row = index.row()
        if row not in self.heights:
            bounds = self.metrics.boundingRect(QRect(0, 0, width-52, 100000), self.flags, index.data())
            self.heights[row] = max(28, bounds.height()+8)
        return QSize(width, self.heights[row])

    def paint(self, painter, option, index):
        painter.save()
        r = option.rect
        line = self.view.rows.lines[index.row()]
        _, ink, muted, accent = self.view.palette_colors
        match = self.view.query and self.view.query in line.text.casefold()
        if match or option.state & (QStyle.State_Selected | QStyle.State_MouseOver):
            bg = QColor(accent)
            bg.setAlpha(34 if match or option.state & QStyle.State_Selected else 18)
            painter.setBrush(bg)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(r, 5, 5)
        painter.setFont(_font(12))
        painter.setPen(QColor(muted))
        painter.drawText(r.adjusted(2, 5, 0, 0), Qt.AlignLeft | Qt.AlignTop, line.clock[:5])
        painter.setFont(_font(14))
        painter.setPen(QColor(ink))
        painter.drawText(r.adjusted(48, 4, -4, -2), self.flags, line.text)
        painter.restore()


class ChatList(QListView):
    """一张便签一个独立滚动区。只追加新行，保留正在阅读的位置。"""
    line_pressed = Signal(str, QPoint)

    def __init__(self, card):
        super().__init__(card)
        self.card = card
        self.rows = _ChatRows(card.note, self)
        self.setModel(self.rows)
        self.setItemDelegate(_ChatDelegate(self))
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.setAutoScroll(False)
        self.setResizeMode(QListView.Adjust)
        self.setMouseTracking(True)
        self.viewport().setCursor(Qt.OpenHandCursor)
        self.setAccessibleName("观众弹幕，拖到表演队列排队，点击带入批注")
        self.setToolTip("拖到表演队列直接排队，单击带入批注")
        self.clicked.connect(self.choose)
        self.activated.connect(self.choose)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.copy_menu)
        QShortcut(QKeySequence.Copy, self, activated=self.copy_selected)
        self.query = ""
        self.follow = True
        self.unread = 0
        self.adjusting = False
        self.verticalScrollBar().valueChanged.connect(self.position_changed)
        self.verticalScrollBar().rangeChanged.connect(self.range_changed)

    def showEvent(self, event):
        super().showEvent(event)
        self.scheduleDelayedItemsLayout()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        index = self.indexAt(event.position().toPoint())
        if event.button() == Qt.LeftButton and index.isValid():
            # 按下时就记住原话，避免移动期间新弹幕改变鼠标指向的行。
            self.line_pressed.emit(self.rows.lines[index.row()].text, event.globalPosition().toPoint())

    def choose(self, index):
        if self.card.replying:
            self.card.reply_edit.setFocus()
            return
        if index.isValid():
            self.card.edit.selectAll()
            self.card.edit.insert(index.data())
            self.card.edit.setFocus()

    def copy_selected(self):
        if self.currentIndex().isValid():
            QApplication.clipboard().setText(self.currentIndex().data())

    def copy_menu(self, pos):
        menu = QMenu(self)
        index = self.indexAt(pos)
        if index.isValid():
            text = index.data()
            menu.addAction("复制这条弹幕", lambda: QApplication.clipboard().setText(text))
        menu.addAction("复制全部弹幕", lambda: QApplication.clipboard().setText(
            "\n".join(f"{line.clock}  {line.text}" for line in self.rows.lines)))
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(self.viewport().mapToGlobal(pos))

    def range_changed(self, low, high):
        if self.follow and not self.adjusting:
            self.verticalScrollBar().setValue(high)

    def position_changed(self, value):
        if not self.adjusting:
            self.follow = value >= self.verticalScrollBar().maximum()-1
            if self.follow:
                self.unread = 0
            self.update_count()

    def update_count(self):
        if self.follow:
            text = f"{self.rows.length} 条弹幕"
        elif self.unread:
            text = f"↓ {self.unread} 条新弹幕"
        else:
            text = "↓ 回到最新"
        self.card.latest.setText(text)
        self.card.latest.setEnabled(not self.follow)

    def latest(self):
        self.scrollToBottom()
        self.position_changed(self.verticalScrollBar().value())

    def sync(self, query):
        added = len(self.rows.lines) - self.rows.length
        if not added and self.query == query:
            return
        bar = self.verticalScrollBar()
        previous = bar.value()
        self.adjusting = True
        self.rows.append_new()
        self.doItemsLayout()
        if query != self.query:
            self.query = query
            self.unread = 0
            match = next((i for i in range(self.rows.length-1, -1, -1)
                          if query and query in self.rows.lines[i].text.casefold()), None)
            if match is None:
                self.scrollToBottom()
            else:
                self.scrollTo(self.rows.index(match, 0), QListView.ScrollHint.PositionAtCenter)
            self.viewport().update()
        elif self.follow:
            self.scrollToBottom()
        else:
            self.unread += added
            bar.setValue(previous)
        self.adjusting = False
        self.position_changed(bar.value())


class PresenceRow(QWidget):
    """只重绘这一行，计时不刷新弹幕列表或批注输入框。"""
    def __init__(self, card):
        super().__init__(card)
        self.note = card.note
        self.listed = False
        self.label = self.elapsed = ""

    def sync(self, listed, now, ended=False, position=None):
        label = "看播结束" if ended else "在线榜可见" if listed else "状态未知"
        elapsed = self.note.activity_text(now)
        if self.note.unidentified:
            tip = "这笔礼物没有可用的观众标识，无法核对在线榜。"
        elif ended:
            tip = "本场已结束，时间停留在结束看播时。"
        elif listed:
            tip = "这位观众出现在最新一批在线榜里。榜单只覆盖部分观众。"
            if position:
                label += f" · {position.label}"
                tip = (f"在线榜第 {position.rank} 位。左上角数字是便签排序。" if position.rank else
                       f"本批榜单的第 {position.row} 条。消息没有提供全榜名次。")
        else:
            tip = "最新榜单中未匹配到这位观众，或榜单尚未更新。观众仍可能在看直播。"
        if self.note.last_action:
            tip += f"\n最近收到的互动是{self.note.last_action}。"
        if self.toolTip() != tip:
            self.setToolTip(tip)
        if (self.label, self.elapsed) != (label, elapsed):
            self.listed, self.label, self.elapsed = listed, label, elapsed
            self.setAccessibleName(f"{label}，{elapsed}")
            self.update()

    def paintEvent(self, _event):
        muted = colors(self.note.color)[2]
        dot = QColor(("#83E7BB" if dark() else "#078358") if self.listed else muted)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cy = self.height() / 2
        p.setPen(Qt.NoPen)
        if self.listed:
            halo = QColor(dot)
            halo.setAlpha(35)
            p.setBrush(halo)
            p.drawEllipse(QPointF(7, cy), 7, 7)
        else:
            dot.setAlpha(145)
        p.setBrush(dot)
        p.drawEllipse(QPointF(7, cy), 4, 4)
        elapsed_font = _font(13)
        room = self.width() - QFontMetrics(elapsed_font).horizontalAdvance(self.elapsed) - 27
        p.setFont(_font(13, self.listed))
        label = self.label
        if p.fontMetrics().horizontalAdvance(label) > room:
            label = label.replace("在线榜可见 · ", "在线榜 ")
        if p.fontMetrics().horizontalAdvance(label) > room:
            label = label.removeprefix("在线榜 ")
        if p.fontMetrics().horizontalAdvance(label) > room:
            p.setFont(_font(11, self.listed))
        p.setPen(QColor("#96F0C7" if dark() else "#086445") if self.listed else QColor(muted))
        p.drawText(QRect(19, 0, room, self.height()), Qt.AlignLeft | Qt.AlignVCenter, label)
        p.setFont(elapsed_font)
        p.setPen(QColor(muted))
        p.drawText(self.rect(), Qt.AlignRight | Qt.AlignVCenter, self.elapsed)
        p.end()


class NoteCard(QWidget):
    HEIGHT = 332
    gifts_requested = Signal()
    queue_requested = Signal()
    reply_requested = Signal(str)
    show_queue = Signal()

    def __init__(self, parent, note):
        super().__init__(parent)
        self.note = note
        self.rank = 0
        self.name = note.name
        self.presence = PresenceRow(self)
        self.gift_button = QPushButton("礼物详情  ›", self)
        self.gift_button.setObjectName("gifts")
        self.gift_button.clicked.connect(self.gifts_requested)
        self.latest = QPushButton("0 条弹幕", self)
        self.latest.setObjectName("latest")
        self.latest.setEnabled(False)
        self.status = QPushButton(self)
        self.status.setObjectName("status")
        self.status.clicked.connect(self.show_queue)
        self._queue_text = self._queue_short = ""
        self.chats = ChatList(self)
        self.latest.clicked.connect(self.chats.latest)
        self.edit = QLineEdit(note.remark, self)
        self.edit.setPlaceholderText("拖弹幕排队，或单击写批注")
        self.edit.setToolTip("批注自动保留在本场便签，按回车加入表演队列")
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(lambda text: setattr(note, "remark", text))
        self.edit.returnPressed.connect(self.queue_requested)
        self.add = QPushButton("＋ 排队", self)
        self.add.setObjectName("enqueue")
        self.add.setToolTip("将批注排到队尾。留空时先排人，节目可稍后填写。")
        self.add.clicked.connect(self.queue_requested)
        self.replying = False
        self.reply_btn = QPushButton("@ 回复", self)
        self.reply_btn.setObjectName("reply")
        self.reply_btn.setToolTip("在抖音网页中通过观众资料卡选择 @ 对象，发送前请核对")
        self.reply_btn.clicked.connect(self.begin_reply)
        self.reply_target = QLabel(self)
        self.reply_target.setObjectName("replyTarget")
        self.reply_result = QLabel(self)
        self.reply_result.setObjectName("replyResult")
        self._reply_message = ""
        for label in (self.reply_target, self.reply_result):
            label.setTextFormat(Qt.PlainText)
        self.reply_cancel = QPushButton("返回", self)
        self.reply_cancel.setToolTip("返回批注和排队，保留这张便签的回复草稿")
        self.reply_cancel.clicked.connect(self.cancel_reply)
        self.reply_copy = QPushButton("复制", self)
        self.reply_copy.setToolTip("仅复制回复正文。请先在网页资料卡点 @，再粘贴正文。")
        self.reply_copy.clicked.connect(self.copy_reply)
        self.reply_edit = QLineEdit(self)
        self.reply_edit.setPlaceholderText("写回复，只测 @ 可留空")
        self.reply_edit.setClearButtonEnabled(True)
        self.reply_edit.setToolTip("自动回查近期公屏并选择观众，核对账号后填入正文。发送前请在网页确认。")
        self.reply_edit.textEdited.connect(self._draft_changed)
        QShortcut(QKeySequence("Esc"), self.reply_edit, activated=self.cancel_reply, context=Qt.WidgetShortcut)
        self.reply_submit = QPushButton("带到网页", self)
        self.reply_submit.setObjectName("replySubmit")
        self.reply_submit.setToolTip(self.reply_edit.toolTip())
        self.reply_submit.clicked.connect(self._request_reply)
        self._reply_controls = (self.reply_target, self.reply_result, self.reply_cancel, self.reply_copy,
                                self.reply_edit, self.reply_submit)
        for control in self._reply_controls:
            control.hide()
        for btn in (self.gift_button, self.latest, self.status, self.add,
                    self.reply_btn, self.reply_cancel, self.reply_copy, self.reply_submit):
            btn.setAutoDefault(False)
            btn.setCursor(Qt.PointingHandCursor)
        self.restyle()

    def restyle(self):
        paper, ink, muted, accent = colors(self.note.color)
        self.chats.palette_colors = colors(self.note.color)
        thumb = QColor(accent)
        reply_fg, reply_bg = ("#9FF4D6", "#134F42") if dark() else ("#095444", "#DAFAED")
        self.setStyleSheet(f"""
            QListView, QListView::item {{ background:transparent; border:none; outline:none; padding:0; }}
            QScrollBar:vertical {{ background:transparent; width:6px; }}
            QScrollBar::handle:vertical {{ background:rgba({thumb.red()},{thumb.green()},{thumb.blue()},86); min-height:20px; border-radius:3px; }}
            QPushButton {{ background:transparent; border:none; color:{accent}; padding:0;
                            font-size:12px; font-weight:600; min-height:0; border-radius:5px; }}
            QPushButton:hover {{ background:rgba(110,105,105,22); }}
            QPushButton#gifts, QPushButton#status {{ text-align:right; padding-right:2px; }}
            QPushButton#latest {{ text-align:left; }}
            QPushButton#latest:disabled {{ color:{muted}; font-weight:400; }}
            QLineEdit {{ min-height:0; padding:0 8px; border:1px solid rgba(105,105,105,48); border-radius:6px;
                         background:rgba(255,255,255,{20 if dark() else 118}); color:{ink};
                         placeholder-text-color:{muted}; font-size:13px; }}
            QLineEdit:focus {{ border:1px solid {accent}; }}
            QPushButton#enqueue {{ color:{paper}; background:{accent}; font-size:13px; border-radius:6px; }}
            QPushButton#enqueue:hover {{ background:{ink}; }}
            QPushButton#reply, QLabel#replyTarget {{ color:{reply_fg}; font-weight:600; font-size:13px; }}
            QPushButton#reply {{ background:{reply_bg}; border:1px solid rgba(20,130,99,95); }}
            QPushButton#reply:hover {{ color:white; background:#176B58; }}
            QLabel#replyResult {{ color:{ink}; font-size:12px; }}
            QPushButton#replySubmit {{ color:white; background:#176B58; font-size:13px; border-radius:6px; }}
            QPushButton#replySubmit:hover {{ background:#0B5443; }}
            QPushButton#replySubmit:disabled {{ color:{muted}; background:rgba(125,125,125,25); }}
        """)
        self.update()
        self.presence.update()
        self.chats.viewport().update()

    def bind(self, name, rank, query):
        self.name, self.rank = name, rank
        self.reply_btn.setAccessibleName(f"@ 回复 {name}")
        if self.replying:
            self._layout_reply()
        pending = self.note.provisional_count
        self.gift_button.setToolTip(f"含 {pending} 件暂记礼物，点击查看逐笔明细" if pending else "查看礼物明细")
        self.gift_button.setAccessibleName(f"{name}，{self.note.amount}，礼物详情")
        self.chats.setVisible(bool(self.note.chats))
        self.chats.sync(query)
        self.update()

    def queue_status(self, positions, done):
        status = []
        if positions:
            status.append(f"排第 {positions[0]} 位" if len(positions) == 1 else f"第 {positions[0]} 位起 · 待演 {len(positions)} 次")
        if done:
            status.append(f"已演完 {done} 次")
        if len(positions) == 1 and done:
            status[0] = f"第 {positions[0]} 位"
        self._queue_text = "  ".join(status)
        self._queue_short = " · ".join(s for s in (
            f"第{positions[0]}位" if positions else "",
            f"待{len(positions)}" if len(positions) > 1 else "", f"已演{done}" if done else "") if s)
        self._layout_queue()

    def _layout_queue(self):
        self.status.setVisible(bool(self._queue_text) and not self.replying)
        metrics = self.status.fontMetrics()
        space = max(0, self.status.width()-4)
        label = self._queue_text if metrics.horizontalAdvance(self._queue_text) <= space else self._queue_short
        self.status.setText(metrics.elidedText(label, Qt.ElideRight, space))
        self.status.setToolTip(self._queue_text + "\n查看本人的表演记录")

    def begin_reply(self):
        if self.replying:
            self.reply_edit.setFocus()
            return
        self.replying = True
        for control in (self.edit, self.add, self.latest, self.status, self.reply_btn):
            control.hide()
        for control in self._reply_controls:
            control.show()
        self.chats.setToolTip("拖弹幕排队，单击不会覆盖批注或回复草稿")
        self.set_reply_result("缺少观众标识，无法核对 @ 对象" if self.note.unidentified else "")
        self.reply_edit.setFocus()

    def cancel_reply(self):
        if not self.reply_cancel.isEnabled():
            return
        self.replying = False
        for control in self._reply_controls:
            control.hide()
        for control in (self.edit, self.add, self.latest, self.reply_btn):
            control.show()
        self._layout_queue()
        self.chats.setToolTip("拖到表演队列直接排队，单击带入批注")
        self.reply_btn.setFocus()

    def _draft_changed(self):
        if not self.note.unidentified and self._reply_message:
            self.set_reply_result("")

    def copy_reply(self):
        body = self.reply_edit.text().strip()
        if not body:
            self.set_reply_result("请先填写回复正文")
            return
        QApplication.clipboard().setText(body)
        self.set_reply_result("已复制正文，请先在网页选中 @ 对象")

    def _request_reply(self):
        if self.replying and self.reply_submit.isEnabled():
            self.reply_requested.emit(self.reply_edit.text().strip())

    def set_reply_result(self, text, busy=False):
        self._reply_message = text
        self.reply_result.setToolTip(text)
        self.reply_result.setAccessibleName(text)
        self.reply_edit.setReadOnly(busy)
        self.reply_submit.setEnabled(not busy and not self.note.unidentified)
        self.reply_copy.setEnabled(not busy)
        self.reply_cancel.setEnabled(not busy)
        self._layout_reply()

    def _layout_reply(self):
        target = f"回复  @{self.name}"
        message = self._reply_message
        space = self.width()-136
        self.reply_target.setGeometry(20, 236 if message else 239, space, 17 if message else 26)
        self.reply_target.setText(self.reply_target.fontMetrics().elidedText(target, Qt.ElideRight, space))
        self.reply_target.setToolTip(target)
        self.reply_edit.setAccessibleName(target)
        self.reply_result.setGeometry(20, 254, self.width()-40, 17)
        self.reply_result.setText(self.reply_result.fontMetrics().elidedText(message, Qt.ElideRight, self.width()-40))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.width()
        self.presence.setGeometry(20, 55, w-40, 24)
        self.gift_button.setGeometry(18, 79, w-36, 33)
        self.chats.setGeometry(18, 121, w-35, 116)
        count_width = min(98, max(85, w-240))
        self.latest.setGeometry(20, 239, count_width, 26)
        self.reply_btn.setGeometry(22+count_width, 239, 62, 26)
        self.status.setGeometry(88+count_width, 239, w-106-count_width, 26)
        self._layout_queue()
        self.edit.setGeometry(19, 272, w-117, 34)
        self.add.setGeometry(w-91, 272, 69, 34)
        self.reply_cancel.setGeometry(w-64, 235, 45, 19)
        self.reply_copy.setGeometry(w-111, 235, 45, 19)
        self.reply_edit.setGeometry(19, 272, w-137, 34)
        self.reply_submit.setGeometry(w-110, 272, 88, 34)
        self._layout_reply()

    def paintEvent(self, event):
        n = self.note
        paper, ink, muted, accent = colors(n.color)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        focus = self.edit.hasFocus() or self.reply_edit.hasFocus()
        area = QRectF(3, 13, self.width()-6, self.height()-20)
        _paper(p, area, paper, accent, n.color, focus)
        w = area.width()
        left, right = 17, w-17

        def text(x, y, width, s, size=14, color=ink, bold=False, align=Qt.AlignLeft):
            p.setFont(_font(size, bold))
            p.setPen(QColor(color))
            s = p.fontMetrics().elidedText(s.replace("\n", " "), Qt.ElideRight, max(1, int(width)))
            p.drawText(QRectF(x, y, width, 26), Qt.AlignVCenter | align | Qt.TextSingleLine, s)

        # 左上角是当前排名。右侧钻数始终给昵称留出空间。
        p.setPen(Qt.NoPen)
        tint = QColor(accent)
        tint.setAlpha(28)
        p.setBrush(tint)
        p.drawRoundedRect(QRectF(left, 19, 27, 24), 6, 6)
        text(left, 18, 27, f"{self.rank:02d}", 13, accent, True, Qt.AlignHCenter)
        p.setFont(_font(15, True))
        amount = min(w * .43, p.fontMetrics().horizontalAdvance(n.amount) + 2)
        text(right-amount, 18, amount, n.amount, 15, accent, True, Qt.AlignRight)
        p.save()
        p.translate(right-amount-20, 24)
        p.setPen(QPen(QColor(accent), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolygon(_poly((.5, 5), (4, 1), (12, 1), (15.5, 5), (8, 14)))
        p.drawLine(1, 5, 15, 5)
        p.drawPolyline(_poly((6, 2), (5, 5), (8, 13), (11, 5), (10, 2)))
        p.restore()
        text(left+35, 18, right-amount-left-59, self.name, 17, ink, True)

        p.translate(0, 19)
        right -= 72
        x = left
        for i, (gift, count) in enumerate(n.gifts.items()):
            icon = _icon(gift)
            compact = len(n.gifts) >= 3 or (len(n.gifts) > 1 and i > 0)
            label = f"×{count}" if compact and not icon.isNull() else f"{gift} × {count}"
            p.setFont(_font(13))
            width = p.fontMetrics().horizontalAdvance(label) + 2
            pad = 0 if icon.isNull() else 29
            if i and x + width + pad + (34 if i+1 < len(n.gifts) else 0) > right:
                text(x, 51, right-x, f"+{len(n.gifts)-i}种", 12, muted)
                break
            if pad:
                p.drawPixmap(QRectF(x-1, 51, 26, 26), icon, QRectF(icon.rect()))
                x += pad
            width = min(width, right-x-(48 if i+1 < len(n.gifts) else 0))
            text(x, 51, width, label, 13, muted)
            x += width + 10
        right += 72
        p.setPen(QPen(QColor(127, 122, 127, 88), 1, Qt.DashLine))
        p.drawLine(QPointF(left, 86), QPointF(right, 86))
        if not n.chats:
            message = "缺少观众标识，无法关联弹幕" if n.unidentified else "已收到礼物，暂未收到弹幕"
            text(left, 134, right-left, message, 14, muted, False, Qt.AlignHCenter)
        p.end()
