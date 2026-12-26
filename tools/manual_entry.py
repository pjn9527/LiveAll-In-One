"""表演队列的手动补录，可独立排节目，也可明确关联送礼观众。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QPushButton, QSpinBox, QVBoxLayout,
)

from tools.note_card import dark
from util import theme
from util.gift_notes import Guest


class ManualEntryDialog(QDialog):
    def __init__(self, panel, entry=None):
        super().__init__(panel.window())
        self.panel = panel
        self.selected = None
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("修改手动记录" if entry else "手动添加")
        self.setMinimumWidth(365)
        c = theme.get()
        border = c["hover"] if dark() else "#DCDFE9"
        accent = "#C5BBFF" if dark() else "#6049C6"
        self.setStyleSheet(f"""
            QDialog {{ background:{c['card']}; }}
            QLabel {{ font-size:14px; font-weight:600; color:{c['text']}; }}
            QLabel#hint {{ font-size:12px; font-weight:400; color:{c['text_muted']}; }}
            QLineEdit, QSpinBox, QComboBox {{
                color:{c['text']};
                border:1px solid {border}; border-radius:7px; background:{c['card']};
                font-size:14px; min-height:36px; padding:0 9px; }}
            QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color:{accent}; }}
            QComboBox::drop-down {{ width:24px; border:none; }}
            QComboBox QAbstractItemView {{ background:{c['card']}; selection-background-color:{c['hover']};
                                          selection-color:{c['text']}; }}
            QSpinBox {{ padding:0; min-width:44px; }}
            QPushButton#step {{ padding:0; font-size:16px; color:{accent}; }}
            QMenu {{ menu-scrollable:1; }}
            QPushButton#pick {{ color:{accent}; border-color:{border}; }}
            QPushButton#confirm {{ font-weight:600; color:{c['card']}; background:{accent}; border:none; }}
            QPushButton#confirm:hover {{ background:{c['active_line']}; }}
            QPushButton#confirm:disabled, QPushButton#pick:disabled, QPushButton#step:disabled {{
                color:{c['text_muted']}; background:{c['bg']}; }}
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 20)
        box.setSpacing(8)
        box.addWidget(QLabel("节目或点播内容"))
        self.title = QLineEdit()
        self.title.setPlaceholderText("只填观众也能先排位")
        box.addWidget(self.title)
        box.addSpacing(6)

        box.addWidget(QLabel("观众"))
        people = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("昵称或临时称呼，可留空")
        self.name.setClearButtonEnabled(True)
        people.addWidget(self.name, 1)
        self.pick = QPushButton("选便签  ﹀")
        self.pick.setObjectName("pick")
        self.pick.setCursor(Qt.PointingHandCursor)
        self.pick.setAutoDefault(False)
        self.menu = QMenu(self.pick)
        self.menu.aboutToShow.connect(self.populate)
        self.pick.setMenu(self.menu)
        people.addWidget(self.pick)
        box.addLayout(people)
        self.hint = QLabel()
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        box.addWidget(self.hint)
        box.addSpacing(6)

        order = QGridLayout()
        order.setColumnStretch(0, 1)
        order.setHorizontalSpacing(14)
        order.addWidget(QLabel("排队位置"), 0, 0)
        self.position = QComboBox()
        self.position.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        arrow = QLabel("﹀")
        arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        indicator = QHBoxLayout(self.position)
        indicator.setContentsMargins(0, 0, 9, 0)
        indicator.addWidget(arrow, 0, Qt.AlignRight)
        pending = panel.queue.pending
        others = [item for item in pending if item is not entry]
        self.position.addItem(f"队尾  ·  第 {len(others)+1} 位", len(others))
        for i, item in enumerate(others):
            who = panel.viewer_name(item.viewer) if item.viewer.name else item.title
            prefix = f"第 {i+1} 位 · "
            metrics = self.position.fontMetrics()
            desc = metrics.elidedText(who, Qt.ElideRight, 140 - metrics.horizontalAdvance(prefix + " 前"))
            self.position.addItem(f"{prefix}{desc} 前", i)
        order.addWidget(self.position, 1, 0)
        if entry:
            self.position.setCurrentIndex(self.position.findData(pending.index(entry)))
            self.title.setText(entry.title if entry.title != "节目待定" else "")
            if isinstance(entry.viewer, Guest):
                self.name.setText(entry.viewer.name)
            else:
                self.selected = entry.viewer
                self.name.setText(panel.viewer_name(self.selected))
        else:
            order.addWidget(QLabel("连排次数"), 0, 1)
            steps = QHBoxLayout()
            steps.setSpacing(3)
            self.count = QSpinBox()
            self.count.setRange(1, 99)
            self.count.setAlignment(Qt.AlignCenter)
            self.count.setButtonSymbols(QSpinBox.NoButtons)
            less, more = QPushButton("−"), QPushButton("＋")
            for button in (less, more):
                button.setCursor(Qt.PointingHandCursor)
                button.setAutoDefault(False)
                button.setObjectName("step")
                button.setFixedWidth(32)
            less.clicked.connect(self.count.stepDown)
            more.clicked.connect(self.count.stepUp)
            less.setDisabled(True)
            self.count.valueChanged.connect(lambda n: less.setEnabled(n > self.count.minimum()))
            self.count.valueChanged.connect(lambda n: more.setEnabled(n < self.count.maximum()))
            for widget in (less, self.count, more):
                steps.addWidget(widget)
            order.addLayout(steps, 1, 1)
        box.addLayout(order)
        box.addSpacing(12)

        actions = QHBoxLayout()
        actions.addStretch()
        cancel = QPushButton("取消")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.confirm = QPushButton("保存修改" if entry else "加入队列")
        self.confirm.setObjectName("confirm")
        self.confirm.setMinimumWidth(106)
        self.confirm.setDefault(True)
        self.confirm.clicked.connect(self.accept)
        for button in (cancel, self.confirm):
            button.setCursor(Qt.PointingHandCursor)
            actions.addWidget(button)
        box.addLayout(actions)
        self.name.textChanged.connect(self.unlink)
        self.title.textChanged.connect(self.validate)
        self.sync_viewers()
        self.title.setFocus()
        self.title.selectAll()
        self.resize(max(365, min(panel.window().width()-20, 420)), self.sizeHint().height())

    def populate(self):
        self.menu.clear()
        for note, label in self.panel.labels.items():
            action = self.menu.addAction(f"{label.replace('&', '&&')}    {note.amount}")
            action.triggered.connect(lambda _, n=note: self.select(n))

    def select(self, note):
        self.name.setText(self.panel.viewer_name(note))
        self.selected = note
        self.validate()

    def unlink(self):
        self.selected = None
        self.validate()

    def sync_viewers(self):
        self.pick.setEnabled(bool(self.panel.labels))
        if self.selected is not None and self.name.text() != self.panel.viewer_name(self.selected):
            self.select(self.selected)
        self.validate()

    def validate(self):
        self.confirm.setEnabled(bool(self.name.text().strip() or self.title.text().strip()))
        if self.selected:
            self.hint.setText("已关联便签，排位和已演次数会同步更新。")
        elif self.panel.labels:
            self.hint.setText("选择便签可同步排位，手填昵称仅用于本条记录。")
        else:
            self.hint.setText("还没有送礼便签，可以直接排节目。")

    def viewer(self):
        return self.selected or Guest(self.name.text().strip())
