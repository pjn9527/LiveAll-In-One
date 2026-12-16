"""直接使用随看播版分发的礼物表和本地图标。"""
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QRect
from PySide6.QtGui import QColor, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout,
)

from gift.gift_info import all_gifts, get_gift_name, get_icon_path, parse_diamonds
from util import theme


def gift_icon(name):
    if name.isascii() and name.isdigit() and len(name) <= 20:
        name = get_gift_name(int(name)) or name
    path = get_icon_path(name) if name and Path(name).name == name else None
    return QIcon(path) if path else QIcon()


class _GiftTile(QStyledItemDelegate):
    """把图、名称和单价分别绘制，避免系统图标视图裁掉两行文字。"""
    def __init__(self, grid):
        super().__init__(grid)
        self.line = max(21, grid.fontMetrics().height() + 3)
        self.cell = QSize(max(124, grid.fontMetrics().horizontalAdvance("金") * 7 + 20), 92 + self.line * 2)
        self.colors = theme.get()

    def sizeHint(self, option, index):
        return self.cell

    def paint(self, painter, option, index):
        c = self.colors
        rect = option.rect.adjusted(4, 4, -4, -4)
        selected = bool(option.state & QStyle.State_Selected)
        over = bool(option.state & QStyle.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(c["sidebar" if selected else "hover" if over else "card"]))
        painter.setPen(QPen(QColor(c["active_line" if selected else "border"]), 2 if selected else 1))
        painter.drawRoundedRect(rect, 8, 8)
        icon = index.data(Qt.DecorationRole)
        area = QRect(rect.center().x() - 33, rect.top() + 7, 66, 66)
        if icon and not icon.isNull():
            icon.paint(painter, area, Qt.AlignCenter, QIcon.Normal)
        else:
            painter.setPen(QColor(c["text_muted"]))
            painter.drawText(area, Qt.AlignCenter, "暂无图片")
        if selected:
            painter.setPen(QColor(c["active_line"]))
            painter.drawText(rect.adjusted(0, 5, -8, 0), Qt.AlignTop | Qt.AlignRight, "✓")
        name, detail = index.data(Qt.DisplayRole).rsplit("\n", 1)
        text = QRect(rect.left()+4, rect.top()+75, rect.width()-8, self.line)
        painter.setFont(option.font)
        painter.setPen(QColor(c["text"]))
        painter.drawText(text, Qt.AlignCenter, option.fontMetrics.elidedText(name, Qt.ElideRight, text.width()))
        painter.setPen(QColor(c["active_line" if selected else "text_muted"]))
        painter.drawText(text.translated(0, self.line), Qt.AlignCenter, detail)
        painter.restore()


class GiftPicker(QDialog):
    def __init__(self, selected, parent):
        super().__init__(parent)
        self.setWindowTitle("按图片选择礼物")
        self.setMinimumSize(444, 360)
        self.selected = dict.fromkeys(selected)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜礼物名称或 ID，点图可多选")
        self.sort = QComboBox()
        self.sort.addItems(["默认顺序", "钻数从低到高", "钻数从高到低"])
        self.sort.setAccessibleName("按礼物单价排序")
        self.sort.setMinimumWidth(148)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.sort)
        layout.addLayout(top)
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setSelectionMode(QListWidget.MultiSelection)
        self.grid.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.grid.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid.setMouseTracking(True)
        self.grid.setIconSize(QSize(66, 66))
        self.grid.setUniformItemSizes(True)
        self.grid.setWordWrap(False)
        self.grid.viewport().setCursor(Qt.PointingHandCursor)
        c = theme.get()
        self.grid.setStyleSheet(f"""
          QListWidget {{ padding: 2px; background: {c['bg']}; font-size: 14px; border: none; }}
        """)
        self.grid.ensurePolished()
        self.tiles = _GiftTile(self.grid)
        self.grid.setItemDelegate(self.tiles)
        self.grid.setGridSize(self.tiles.cell)
        self.resize(816, min(4 * self.tiles.cell.height() + 114, self.screen().availableGeometry().height() - 65))
        self.entries = []
        catalog = all_gifts()
        for key, data in catalog.items():
            actual = data.get("name") or key
            code = str(data.get("gift_id") or "")
            price = parse_diamonds(data.get("price"))
            # 同名礼物以数字 ID 区分；已有的 ID 规则保留原写法。
            token = code if code and (code in self.selected or key != actual) else actual
            detail = f"{price} 钻" if price is not None else "价格未知"
            item = QListWidgetItem(gift_icon(actual), f"{actual}\n{detail}", self.grid)
            item.setToolTip(f"<qt>{escape(actual)} · ID {escape(code)} · {detail}</qt>")
            item.setTextAlignment(Qt.AlignCenter)
            item.setData(Qt.UserRole, token)
            item.setData(Qt.UserRole + 1, price)
            item.setSelected(token in self.selected)
            self.entries.append((item, f"{actual} {code}".casefold()))
        layout.addWidget(self.grid, 1)
        bottom = QHBoxLayout()
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bottom.addWidget(self.status, 1)
        clear = QPushButton("清空选择")
        clear.clicked.connect(self.clear)
        bottom.addWidget(clear)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setObjectName("primary")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)
        self.search.textChanged.connect(self.filter)
        self.sort.currentIndexChanged.connect(self.reorder)
        self.grid.itemSelectionChanged.connect(self.sync)
        self.sync()

    def reorder(self, mode):
        def by_price(pair):
            price = pair[0].data(Qt.UserRole + 1)
            return (price is None, (price or 0) * (-1 if mode == 2 else 1))

        # entries 保留礼物表原顺序。重新排序后按稳定标识恢复筛选和勾选。
        ordered = sorted(self.entries, key=by_price) if mode else self.entries
        self.grid.setUpdatesEnabled(False)
        self.grid.blockSignals(True)
        try:
            while self.grid.count():
                self.grid.takeItem(self.grid.count() - 1)
            for item, _ in ordered:
                self.grid.addItem(item)
            self.filter(self.search.text())
        finally:
            self.grid.blockSignals(False)
            self.grid.setUpdatesEnabled(True)

    def filter(self, text):
        term = text.strip().casefold()
        self.grid.blockSignals(True)
        for item, keywords in self.entries:
            item.setHidden(term not in keywords)
            if not item.isHidden():
                item.setSelected(item.data(Qt.UserRole) in self.selected)
        self.grid.blockSignals(False)
        self.grid.scrollToTop()
        self.sync()

    def clear(self):
        self.selected.clear()
        self.grid.clearSelection()
        self.sync()

    def sync(self):
        visible = 0
        for item, _ in self.entries:
            if not item.isHidden():
                visible += 1
                token = item.data(Qt.UserRole)
                if item.isSelected():
                    self.selected[token] = None
                else:
                    self.selected.pop(token, None)
        labels = "、".join(self.selected)
        self.status.setText((f"共 {visible} 种" if visible else "没有匹配的礼物") + ("  ·  " + labels if labels else ""))
        self.status.setToolTip("<qt>" + escape(labels) + "</qt>")
        self.ok.setText(f"选好 {len(self.selected)} 个")
        self.ok.setEnabled(bool(self.selected))
