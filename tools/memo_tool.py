"""
tools/memo_tool.py — 备忘录工具

从 ToolsPage 点击打开，独立窗口。
顶部 Tab 切换：主页面 / 设置
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QScrollArea, QFrame,
    QLineEdit, QSizePolicy,
)
from PySide6.QtCore import Qt, Signal

import util.theme as _theme
import config as _cfg
from gift.gift_info import get_gift_id
from util.widgets import ThemedToggle
from util.models import GiftMessage, FollowMessage, LikeMessage, FansclubMessage, StarGuardMessage
from util.viewer_identity import masked, valid_id


# ─────────────────────────────────────────────
# 配置键前缀
# ─────────────────────────────────────────────
_K = {
    "gift_on":       "memo.gift.enabled",
    "gift_stack":    "memo.gift.stack",
    "gift_min_dia":  "memo.gift.min_diamonds",
    "follow_on":     "memo.follow.enabled",
    "guard_on":      "memo.guard.enabled",
    "like_on":       "memo.like.enabled",
    "like_stack":    "memo.like.stack",
}


# ─────────────────────────────────────────────
# 样式辅助
# ─────────────────────────────────────────────
def _C():
    return _theme.get()

def _qss():
    C = _C()
    return f"""
    QWidget {{ background: transparent; color: {C["text"]};
               font-family: "Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
               font-size: 13px; }}
    #MemoRoot  {{ background: {C["bg"]}; }}
    #TopBar    {{ background: {C["sidebar"]}; border-bottom: 1px solid {C["border"]}; }}
    #TabBtn    {{ background: transparent; border: none;
                  border-bottom: 2px solid transparent;
                  padding: 0 16px; color: {C["text_muted"]}; font-size: 13px; }}
    #TabBtn:hover {{ background: {C["hover"]}; }}
    #TabBtn[active=true] {{ color: {C["text"]}; font-weight:600;
                            border-bottom: 2px solid {C["active_line"]}; }}
    #Card {{ background: {C["card"]}; border-radius: 10px;
             border: 1px solid {C["border"]}; }}
    #SectionTitle {{ font-size: 13px; font-weight:600; color: {C["text_muted"]}; }}
    QLineEdit {{ background: {C["card"]}; color: {C["text"]};
                 border: 1px solid {C["border"]}; border-radius: 6px;
                 padding: 0 10px; font-size: 13px; }}
    QLineEdit:focus {{ border-color: {C["active_line"]}; }}
    #FollowLatest {{ color: {C["active_line"]}; border: 1px solid {C["active_line"]};
                     border-radius: 6px; padding: 0 10px; font-size: 12px; }}
    #FollowLatest:hover {{ background: {C["hover"]}; }}
    #FollowLatest:disabled {{ border: none; padding: 0; background: transparent; }}
    QScrollBar:vertical {{ background:transparent; width:7px; }}
    QScrollBar::handle:vertical {{ background:{C["border"]}; border-radius:3px; min-height:26px; }}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{ height:0; }}
    """


def _row(label_text: str, widget: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    lbl = QLabel(label_text)
    lbl.setStyleSheet("background:transparent;")
    row.addWidget(lbl)
    row.addStretch()
    row.addWidget(widget)
    return row


# ─────────────────────────────────────────────
# 列表条目
# ─────────────────────────────────────────────
class _MemoItem(QFrame):
    """单条备忘录记录，点击整行消除。"""
    dismissed = Signal(object)

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("MemoItem")
        self.setCursor(Qt.PointingHandCursor)
        self.count = 0
        self.stack_key = None
        self.used_catalog_price = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 8, 8)
        lay.setSpacing(8)

        self.label = QLabel(text)
        self.label.setTextFormat(Qt.PlainText)
        self.label.setWordWrap(True)
        self.label.setStyleSheet("background:transparent;")
        lay.addWidget(self.label, stretch=1)

        x_btn = QPushButton("×")
        x_btn.setFixedSize(24, 24)
        x_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; border: none;
                color: {_C()["text_muted"]}; font-size: 16px;
                border-radius: 4px;
            }}
            QPushButton:hover {{ background: {_C()["hover"]}; color: {_C()["text"]}; }}
        """)
        x_btn.clicked.connect(self._dismiss)
        lay.addWidget(x_btn)

        C = _C()
        self.setStyleSheet(f"""
            #MemoItem {{
                background: {C["card"]}; border-radius: 8px;
                border: 1px solid {C["border"]};
            }}
            #MemoItem:hover {{ background: {C["hover"]}; }}
        """)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dismiss()

    def _dismiss(self):
        if self.parent() is not None:
            self.dismissed.emit(self)
            self.setParent(None)
            self.deleteLater()


# ─────────────────────────────────────────────
# 设置页
# ─────────────────────────────────────────────
class _SettingsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._build()

    def _build(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea{border:none;background:transparent;}")

        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        # ── 礼物 ──
        lay.addWidget(self._section(
            "礼物",
            [
                ("启用", ThemedToggle(_K["gift_on"])),
                ("叠加", ThemedToggle(_K["gift_stack"])),
                ("最低单价（钻石）", self._make_diamond_input()),
            ]
        ))

        # ── 关注 ──
        lay.addWidget(self._section("关注与守护", [
            ("关注、加入粉丝团", ThemedToggle(_K["follow_on"])),
            ("星守护开通与续费", ThemedToggle(_K["guard_on"], True)),
        ]))

        # ── 点赞 ──
        lay.addWidget(self._section("点赞", [
            ("启用", ThemedToggle(_K["like_on"])),
            ("叠加", ThemedToggle(_K["like_stack"])),
        ]))

        # ── 自定义 ──
        custom_card = QFrame()
        custom_card.setObjectName("Card")
        c_lay = QVBoxLayout(custom_card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)
        title = QLabel("自定义")
        title.setObjectName("SectionTitle")
        c_lay.addWidget(title)
        row = QHBoxLayout()
        self._custom_input = QLineEdit()
        self._custom_input.setFixedHeight(34)
        self._custom_input.setPlaceholderText("输入备忘内容...")
        self._custom_input.returnPressed.connect(self._add_custom)
        add_btn = QPushButton("添加")
        add_btn.setFixedHeight(34)
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.clicked.connect(self._add_custom)
        add_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {_C()["active_line"]};
                border: 1.5px solid {_C()["active_line"]}; border-radius: 6px;
                font-size: 13px; font-weight:600; padding: 0 14px;
            }}
            QPushButton:hover {{ background: {_C()["hover"]}; }}
        """)
        row.addWidget(self._custom_input)
        row.addWidget(add_btn)
        c_lay.addLayout(row)
        lay.addWidget(custom_card)
        lay.addStretch()

        scroll.setWidget(inner)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

    # ── 辅助 ──────────────────────────────────
    def _section(self, title: str, rows: list) -> QFrame:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        t = QLabel(title)
        t.setObjectName("SectionTitle")
        lay.addWidget(t)
        for label, widget in rows:
            lay.addLayout(_row(label, widget))
        return card

    def _make_diamond_input(self) -> QWidget:
        from PySide6.QtWidgets import QHBoxLayout
        wrap = QWidget()
        wrap.setStyleSheet("background:transparent;")
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        inp = QLineEdit(str(_cfg.get(_K["gift_min_dia"], 0)))
        inp.setFixedSize(80, 30)
        inp.setAlignment(Qt.AlignCenter)
        inp.setPlaceholderText("0")

        hint = QLabel("0 = 不过滤")
        hint.setStyleSheet(f"background:transparent; color:{_C()['text_muted']}; font-size:11px;")

        def _save():
            try:
                val = int(inp.text().strip())
                val = max(0, val)
            except ValueError:
                val = 0
            inp.setText(str(val))
            _cfg.set(_K["gift_min_dia"], val)

        inp.editingFinished.connect(_save)
        row.addWidget(inp)
        row.addWidget(hint)
        row.addStretch()
        return wrap

    def _spin(self, attr: str, default: int) -> QLineEdit:
        w = QLineEdit(str(default))
        w.setFixedSize(72, 34)
        w.setAlignment(Qt.AlignCenter)
        setattr(self, f"_{attr}", w)
        return w

    def _add_custom(self):
        text = self._custom_input.text().strip()
        if not text:
            return
        # 把自定义文字传给主窗口
        win = self.window()
        if hasattr(win, "_add_item"):
            win._add_item(text)
        self._custom_input.clear()




# ─────────────────────────────────────────────
# 主页面（备忘录列表）
# ─────────────────────────────────────────────
class _MainTab(QWidget):
    cleared = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._following = True
        # 上翻时原地刷新数字，恢复跟随后再按最后更新时间调整行序。
        self._pending: dict[_MemoItem, None] = {}
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(8)

        # 顶部操作栏
        top = QHBoxLayout()
        self._latest = QPushButton()
        self._latest.setObjectName("FollowLatest")
        self._latest.setFixedHeight(30)
        self._latest.setCursor(Qt.PointingHandCursor)
        self._latest.clicked.connect(self._resume)
        self._update_status()
        top.addWidget(self._latest)
        clear_btn = QPushButton("清空全部")
        clear_btn.setFixedHeight(30)
        clear_btn.setCursor(Qt.PointingHandCursor)
        clear_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {_C()["text_muted"]};
                border: 1px solid {_C()["border"]}; border-radius: 6px;
                font-size: 12px; padding: 0 12px;
            }}
            QPushButton:hover {{ color: #D20F39; border-color: #D20F39; }}
        """)
        clear_btn.clicked.connect(self.clear_all)
        top.addStretch()
        top.addWidget(clear_btn)
        lay.addLayout(top)

        # 列表区
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea{border:none;background:transparent;}")

        self._container = QWidget()
        self._list_lay  = QVBoxLayout(self._container)
        self._list_lay.setContentsMargins(0, 0, 0, 0)
        self._list_lay.setSpacing(6)
        self._list_lay.addStretch()

        self._scroll.setWidget(self._container)
        lay.addWidget(self._scroll)
        bar = self._scroll.verticalScrollBar()
        # 换行、窗口缩放和新增行都可能在下一轮布局后才改变实际滚动范围。
        bar.rangeChanged.connect(self._on_range_changed)
        bar.valueChanged.connect(self._on_scroll)

    def _on_range_changed(self, minimum, maximum):
        if self._following:
            self._scroll.verticalScrollBar().setValue(maximum)

    def _on_scroll(self, value):
        at_bottom = value == self._scroll.verticalScrollBar().maximum()
        if at_bottom and not self._following:
            self._resume()
        elif not at_bottom and self._following:
            self._following = False
            self._update_status()

    def _update_status(self):
        self._latest.setEnabled(not self._following)
        if self._following:
            self._latest.setText("●  跟随最新")
            self._latest.setToolTip("向上滚动可查看历史，消息仍会刷新")
        else:
            suffix = f" · {len(self._pending)} 项更新" if self._pending else ""
            self._latest.setText("↓  回到最新" + suffix)
            self._latest.setToolTip("回到底部并恢复自动跟随")

    def _resume(self):
        self._following = True
        # 从末尾开始定位，已按顺序追加的新行无需再次移出和插入。
        for offset, item in enumerate(reversed(self._pending)):
            self._move_to_end(item, offset)
        self._pending.clear()
        self._update_status()
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _move_to_end(self, item, offset=0):
        index = self._list_lay.count() - 2 - offset  # 跳过末尾 stretch
        if self._list_lay.itemAt(index).widget() is not item:
            self._list_lay.removeWidget(item)
            self._list_lay.insertWidget(index, item)

    def _on_dismiss(self, item):
        if item in self._pending:
            del self._pending[item]
            self._update_status()

    def add_item(self, item: _MemoItem):
        """新记录追加到底部，叠加记录复用原行。"""
        if item.parent() is None:
            item.dismissed.connect(self._on_dismiss)
            self._list_lay.insertWidget(self._list_lay.count() - 1, item)
        elif self._following:
            self._move_to_end(item)
        if not self._following:
            self._pending.pop(item, None)
            self._pending[item] = None
            self._update_status()

    def clear_all(self):
        self._pending.clear()
        self._following = True
        self._update_status()
        while self._list_lay.count() > 1:   # 保留最后的 stretch
            item = self._list_lay.takeAt(0)
            if w := item.widget():
                w.deleteLater()
        self.cleared.emit()


# ─────────────────────────────────────────────
# 主窗口
# ─────────────────────────────────────────────
from tools import register_tool


from tools.tool_common import ToolSingleton


@register_tool(name="备忘录", desc="查看礼物数量和钻石价值，记录星守护、关注与点赞",
               icon="📋", order=0)
class MemoTool(ToolSingleton, QMainWindow):
    """
    备忘录工具窗口。
    外部调用 process_message(msg) 传入直播消息。
    """

    def __init__(self, parent=None):
        if not ToolSingleton.guard_init(self):
            return
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("备忘录")
        self.setMinimumSize(380, 560)
        self.resize(420, 620)

        # key → _MemoItem，用于叠加查找
        self._item_map: dict[tuple, _MemoItem] = {}
        self._guard_ids = {}
        self._room = ""

        self._build()
        self.setStyleSheet(_qss())
        _theme.on_change(lambda _: self.setStyleSheet(_qss()))

    # ── UI 构建 ───────────────────────────────
    def _build(self):
        root = QWidget()
        root.setObjectName("MemoRoot")
        self.setCentralWidget(root)

        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # 顶部 Tab 栏
        topbar = QWidget()
        topbar.setObjectName("TopBar")
        topbar.setFixedHeight(44)
        tb = QHBoxLayout(topbar)
        tb.setContentsMargins(8, 0, 8, 0)
        tb.setSpacing(0)

        self._tabs = []
        for i, name in enumerate(["主页面", "设置"]):
            btn = QPushButton(name)
            btn.setObjectName("TabBtn")
            btn.setFixedHeight(44)
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _, idx=i: self._switch(idx))
            self._tabs.append(btn)
            tb.addWidget(btn)
        tb.addStretch()
        lay.addWidget(topbar)

        # 内容区
        from PySide6.QtWidgets import QStackedWidget
        self._stack = QStackedWidget()
        self._main_tab     = _MainTab()
        self._settings_tab = _SettingsTab()
        self._main_tab.cleared.connect(self._item_map.clear)
        self._stack.addWidget(self._main_tab)
        self._stack.addWidget(self._settings_tab)
        lay.addWidget(self._stack)

        self._switch(0)

    def _switch(self, idx: int):
        self._stack.setCurrentIndex(idx)
        for i, btn in enumerate(self._tabs):
            btn.setProperty("active", i == idx)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    # ── 消息处理 ──────────────────────────────
    def set_room(self, room):
        if self._room != room:
            self._room = room
            self._item_map.clear()
            self._guard_ids.clear()

    @staticmethod
    def _identity(msg):
        if uid := valid_id(msg.user_id):
            return ("id", uid)
        # 兼容只有普通昵称的旧消息，星号等匿名占位符绝不作为叠加键。
        return None if masked(msg.user) else ("name", msg.user)

    def process_message(self, msg):
        if isinstance(msg, GiftMessage):
            self._handle_gift(msg)
        elif isinstance(msg, FollowMessage):
            self._handle_follow(msg)
        elif isinstance(msg, LikeMessage):
            self._handle_like(msg)
        elif isinstance(msg, FansclubMessage):
            self._handle_fansclub(msg)
        elif isinstance(msg, StarGuardMessage) and _cfg.get(_K["guard_on"], True):
            if msg.msg_id and msg.msg_id != "0":
                if msg.msg_id in self._guard_ids:
                    return
                self._guard_ids[msg.msg_id] = None
                if len(self._guard_ids) > 512:
                    del self._guard_ids[next(iter(self._guard_ids))]
            self._main_tab.add_item(_MemoItem(f"[{msg.user}] {msg.action}"))

    def _handle_gift(self, msg: GiftMessage):
        if not _cfg.get(_K["gift_on"], True) or msg.count <= 0:
            return

        price = msg.unit_diamonds
        min_dia = _cfg.get(_K["gift_min_dia"], 0)
        if price is not None and price < min_dia:
            return

        gift_key = msg.gift_id or get_gift_id(msg.gift) or msg.gift
        identity = self._identity(msg)
        key = ("gift", identity, gift_key, price)
        item = self._counted_item(key, msg.count, identity is not None and _cfg.get(_K["gift_stack"], True))
        value = "价值未知"
        if price is not None:
            item.used_catalog_price |= msg.reported_unit_diamonds is None
            value = f"单价 {price} 钻 · 合计 {price * item.count} 钻"
            if item.used_catalog_price:
                value += "（本地参考价）"
        item.label.setText(f"[{msg.user}] 送了 {item.count} 个 {msg.display_name}\n{value}")

    def _handle_follow(self, msg):
        if not _cfg.get(_K["follow_on"], True):
            return
        text = f"[{msg.user}] 关注了"
        self._main_tab.add_item(_MemoItem(text))

    def _handle_fansclub(self, msg):
        if not _cfg.get(_K["follow_on"], True):   # 和关注共用同一开关
            return
        text = f"[{msg.user}] 加入了粉丝团"
        self._main_tab.add_item(_MemoItem(text))

    def _handle_like(self, msg):
        if not _cfg.get(_K["like_on"], True):
            return
        identity = self._identity(msg)
        key = ("like", identity)
        item = self._counted_item(key, msg.count, identity is not None and _cfg.get(_K["like_stack"], True))
        item.label.setText(f"[{msg.user}] 点了 {item.count} 个赞")

    def _counted_item(self, key: tuple, count: int, stack: bool) -> _MemoItem:
        item = self._item_map.get(key) if stack else None
        if item is None:
            item = _MemoItem()
            if stack:
                item.stack_key = key
                item.dismissed.connect(self._forget_item)
                self._item_map[key] = item
            else:
                self._item_map.pop(key, None)
        item.count += count
        self._main_tab.add_item(item)
        return item

    def _forget_item(self, item: _MemoItem):
        if self._item_map.get(item.stack_key) is item:
            del self._item_map[item.stack_key]

    def _add_item(self, text: str):
        """自定义条目（由 _SettingsTab 调用）。"""
        self._main_tab.add_item(_MemoItem(text))
        # 自动切换到主页面
        self._switch(0)
