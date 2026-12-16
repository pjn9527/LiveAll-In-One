"""手动开始、单房间有效的气氛组工具。"""
import math
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout,
                               QMainWindow, QProgressBar, QSpinBox, QVBoxLayout, QWidget)

from listener.like_session import likes
from orderlab.dialogs import button, label
from tools import register_tool
from tools.tool_common import ToolSingleton
from util import theme


@register_tool(name="气氛组", desc="自动点赞 · 仅当前 Edge 直播间，手动开始，可设次数上限和间隔", icon="♡", order=2)
class LikeTool(ToolSingleton, QMainWindow):
    def __init__(self, parent=None):
        if not self.guard_init(self):
            return
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("气氛组 · LiveAIO")
        self.resize(415, 430)
        self.setMinimumWidth(395)
        self.room = ""
        self._visible_room = ""
        root = QWidget()
        root.setObjectName("desk")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        self.title = label("自动点赞", "strong")
        self.target = label("", "live")
        layout.addWidget(self.title)
        layout.addWidget(self.target)
        card = QFrame()
        card.setObjectName("hero")
        form = QFormLayout(card)
        form.setSpacing(10)
        form.setContentsMargins(14, 14, 14, 14)
        self.mode = QComboBox()
        self.mode.addItem("点击页面上的点赞按钮", "button")
        self.mode.addItem("双击直播画面", "video")
        form.addRow("操作方式", self.mode)
        self.limit = QSpinBox()
        self.limit.setRange(1, 99999)
        self.limit.setSuffix(" 次")
        self.limit.setValue(10)
        form.addRow("本次上限", self.limit)
        interval = QHBoxLayout()
        self.low, self.high = QDoubleSpinBox(), QDoubleSpinBox()
        for field, default in ((self.low, 3), (self.high, 6)):
            field.setRange(1, 3600)
            field.setDecimals(1)
            field.setSingleStep(0.5)
            field.setSuffix(" 秒")
            field.setValue(default)
            if field is self.high:
                interval.addWidget(label("至"))
            interval.addWidget(field, 1)
        form.addRow("随机间隔", interval)
        layout.addWidget(card)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        self.status = label("")
        self.status.setWordWrap(True)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        layout.addStretch()
        hint = label("只对当前房间生效。换房、切换看播标签页或关闭本工具会停止。计数为尝试次数，以平台实际显示为准。", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        caution = label("未经平台允许自动点赞有账号风险。随机间隔不能消除风险。", "warning")
        caution.setWordWrap(True)
        layout.addWidget(caution)
        row = QHBoxLayout()
        self.start_btn = button("开始本次点赞", self.begin, "primary")
        self.stop_btn = button("停止", self.stop)
        row.addWidget(self.start_btn, 1)
        row.addWidget(self.stop_btn, 1)
        layout.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.refresh)
        self._apply_theme()
        theme.on_change(self._apply_theme)
        self.refresh()

    def _apply_theme(self, *_):
        from tools.order_tool import _style
        c = theme.get()
        self.setStyleSheet(_style() + f"""
            QDoubleSpinBox {{ padding: 6px; background: {c['card']}; border-radius: 5px; border: 1px solid {c['border']}; }}
            QProgressBar {{ border: none; background: {c['border']}; border-radius: 3px; }}
            QProgressBar::chunk {{ background: {c['active_line']}; border-radius: 3px; }}
        """)

    def set_room(self, room):
        self.room = room
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def closeEvent(self, event):
        self._timer.stop()
        likes.stop("工具已关闭，已停止")
        super().closeEvent(event)

    def begin(self):
        try:
            likes.start(self._visible_room, self.limit.value(), self.low.value(),
                        self.high.value(), self.mode.currentData())
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.refresh()

    def stop(self):
        likes.stop()
        self.refresh()

    def refresh(self):
        state = likes.status()
        self._visible_room = self.room if self.room == state.room else ""
        self.target.setText(f"当前房间  {self.room}" if self._visible_room else "请从「跟随 Edge 看播」进入直播间")
        valid = self.low.value() <= self.high.value()
        self.start_btn.setEnabled(bool(self._visible_room and valid and not state.running))
        self.stop_btn.setEnabled(state.running)
        for field in (self.limit, self.low, self.high, self.mode):
            field.setEnabled(not state.running)
        self.progress.setRange(0, state.limit or self.limit.value())
        self.progress.setValue(state.sent)
        prefix = f"已尝试 {state.sent}/{state.limit} 次   ·   " if state.limit else ""
        message = state.message if valid else "最短间隔不能大于最长间隔"
        if state.running and math.isfinite(state.due):
            message = f"距下次 {max(0, math.ceil(state.due - time.monotonic()))} 秒"
        self.status.setText(prefix + message)
