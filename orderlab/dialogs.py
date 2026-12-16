"""点播规则、现场核对和本场复盘。"""
from datetime import datetime
from html import escape
import re

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QHeaderView, QWidget,
    QSizePolicy, QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
)
from .book import COLUMNS, export_csv, read_book, review_values, summary, time_label
from .gift_picker import GiftPicker, gift_icon
from .rules import ALL_GIFTS, FREE, FIXED, MIXED, MODE_NAMES, Rule, RuleSet
from util.models import GiftMessage


def label(text, role=""):
    widget = QLabel()
    widget.setTextFormat(Qt.PlainText)
    widget.setText(text)
    widget.setObjectName(role)
    return widget


def button(text, action, role=""):
    widget = QPushButton(text)
    widget.setObjectName(role)
    widget.setCursor(Qt.PointingHandCursor)
    widget.clicked.connect(action)
    return widget


def buttons(dlg, layout, caption):
    row = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    row.button(QDialogButtonBox.Ok).setText(caption)
    row.button(QDialogButtonBox.Ok).setObjectName("primary")
    row.button(QDialogButtonBox.Cancel).setText("取消")
    row.accepted.connect(dlg.accept)
    row.rejected.connect(dlg.reject)
    layout.addWidget(row)


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.verticalHeader().hide()
    widget.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    widget.setEditTriggers(QTableWidget.NoEditTriggers)
    widget.setSelectionBehavior(QTableWidget.SelectRows)
    widget.setSelectionMode(QTableWidget.SingleSelection)
    widget.setShowGrid(False)
    widget.setWordWrap(False)
    widget.verticalHeader().setDefaultSectionSize(34)
    return widget


def populate(widget, rows):
    widget.setRowCount(len(rows))
    for i, cells in enumerate(rows):
        for j, value in enumerate(cells):
            item = QTableWidgetItem(str(value))
            item.setToolTip("<qt>" + escape(str(value)) + "</qt>")
            widget.setItem(i, j, item)


def gift_names(text):
    return tuple(dict.fromkeys(name.strip() for name in re.split("[，,、;；]", text) if name.strip()))


class RuleDialog(QDialog):
    def __init__(self, rules, parent):
        super().__init__(parent)
        self.setWindowTitle("点播规则 · 节目单")
        self.resize(850, 478)
        self.setMinimumSize(735, 396)
        box = QVBoxLayout(self)
        box.setSpacing(10)
        top = QHBoxLayout()
        room = getattr(parent, "room", "")
        demo = getattr(parent, "demo", False)
        scope = "示例节目单" if demo else f"房间 {room}" if room else "默认节目单"
        top.addWidget(label(scope, "strong"))
        top.addStretch()
        top.addWidget(button("＋ 添加规则", self.add_row))
        box.addLayout(top)
        self.grid = table(["礼物名称或 ID", "至少几个", "最低总钻", "点播方式", "节目或类别", ""])
        self.grid.setSelectionMode(QTableWidget.NoSelection)
        self.grid.setFocusPolicy(Qt.NoFocus)
        self.grid.verticalHeader().setDefaultSectionSize(47)
        header = self.grid.horizontalHeader()
        for i, width in {1: 85, 2: 96, 3: 114, 5: 54}.items():
            header.setSectionResizeMode(i, QHeaderView.Fixed)
            header.resizeSection(i, width)
        for i in (0, 4):
            header.setSectionResizeMode(i, QHeaderView.Stretch)
        box.addWidget(self.grid, 1)
        note = label("同一节目按礼物门槛自动计算次数，可手动调整。可点不同节目时先选节目和次数。\n"
                     "「全部礼物」只接收未单列的礼物。只想收指定礼物，请改掉或移除这一行。", "muted")
        note.setWordWrap(True)
        box.addWidget(note)
        preview = QHBoxLayout()
        preview.addWidget(label("本地试算", "strong"))
        self.sample = QLineEdit()
        self.sample.setPlaceholderText("礼物名或 ID")
        self.sample.setMaximumWidth(155)
        self.amount = QSpinBox()
        self.amount.setRange(1, 999999)
        self.amount.setSuffix(" 个")
        preview.addWidget(self.sample)
        preview.addWidget(self.amount)
        self.preview = label("", "live")
        self.preview.setWordWrap(True)
        self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        preview.addWidget(self.preview, 1)
        box.addLayout(preview)
        self.notice = label("", "warning")
        self.notice.setWordWrap(True)
        box.addWidget(self.notice)
        buttons(self, box, "重放示例" if demo else "保存规则")
        for rule in rules.rules:
            self.add_row(rule)
        self.sample.setText(next((r.gifts[0] for r in rules.rules if r.gifts), "玫瑰"))
        self.sample.textChanged.connect(self.update_preview)
        self.amount.valueChanged.connect(self.update_preview)
        self.update_preview()

    def add_row(self, rule=None):
        if not isinstance(rule, Rule):
            rule = None
        row = self.grid.rowCount()
        self.grid.insertRow(row)
        field = QWidget()
        line = QHBoxLayout(field)
        line.setContentsMargins(3, 3, 4, 3)
        line.setSpacing(4)
        names = QLineEdit(("、".join(rule.gifts) or ALL_GIFTS) if rule else "")
        names.setPlaceholderText("点左侧选图")
        names.setToolTip("可点图选择，也可输入多个名称或 ID，用逗号分开。输入「全部礼物」匹配未单列礼物。")
        choose = button("选图", lambda: self.choose(names))
        choose.setFixedWidth(51)
        choose.setIconSize(QSize(28, 28))
        choose.setToolTip("看图选择礼物，可多选")
        line.addWidget(choose)
        line.addWidget(names, 1)
        count = QSpinBox()
        count.setRange(1, 999999)
        count.setValue(rule.count if rule else 1)
        diamonds = QSpinBox()
        diamonds.setRange(0, 99999999)
        diamonds.setSpecialValueText("不限")
        diamonds.setValue(rule.diamonds if rule else 0)
        diamonds.setToolTip("按整组礼物总钻数判断。设置门槛后会跳过单价未知的礼物。")
        mode = QComboBox()
        for value, caption in MODE_NAMES.items():
            mode.addItem(caption, value)
        mode.setCurrentIndex(mode.findData(rule.mode if rule else FIXED))
        program = QLineEdit(rule.program if rule else "")
        remove = button("移除", lambda: self.remove_row(field), "flat")
        for i, widget in enumerate((field, count, diamonds, mode, program, remove)):
            self.grid.setCellWidget(row, i, widget)

        def update_gift():
            items = gift_names(names.text())
            icon = gift_icon(items[0] if items else "")
            choose.setIcon(icon)
            choose.setText("选图" if icon.isNull() else "")
            self.update_preview()

        def update_mode():
            current = mode.currentData()
            program.setEnabled(current != FREE)
            program.setPlaceholderText({FREE: "按本人弹幕", FIXED: "如 唱歌", MIXED: "如 点舞"}[current])
            self.update_preview()

        names.textChanged.connect(update_gift)
        count.valueChanged.connect(self.update_preview)
        diamonds.valueChanged.connect(self.update_preview)
        mode.currentIndexChanged.connect(update_mode)
        program.textChanged.connect(self.update_preview)
        update_gift()
        update_mode()
        if rule is None:
            self.grid.scrollToBottom()
            names.setFocus()

    def choose(self, field):
        names = tuple(n for n in gift_names(field.text()) if n != ALL_GIFTS)
        picker = GiftPicker(names, self)
        if picker.exec() == QDialog.Accepted:
            field.setText("、".join(picker.selected))
            self.sample.setText(next(iter(picker.selected)))
        picker.deleteLater()

    def remove_row(self, field):
        for row in range(self.grid.rowCount()):
            if self.grid.cellWidget(row, 0) is field:
                self.grid.removeRow(row)
                self.update_preview()
                return

    def value(self):
        rules = []
        for i in range(self.grid.rowCount()):
            field, count, diamonds, mode, program = [self.grid.cellWidget(i, col) for col in range(5)]
            names = gift_names(field.findChild(QLineEdit).text())
            if not names:
                raise ValueError(f"第 {i+1} 行请先选礼物，或填「全部礼物」")
            if ALL_GIFTS in names and len(names) > 1:
                raise ValueError(f"第 {i+1} 行不能把「全部礼物」和具体礼物放在一起")
            value = mode.currentData()
            try:
                rules.append(Rule(() if names == (ALL_GIFTS,) else names, count.value(),
                                  diamonds.value(), value, program.text().strip() if value != FREE else ""))
            except ValueError as exc:
                raise ValueError(f"第 {i+1} 行{exc}") from exc
        return RuleSet(tuple(rules))

    def update_preview(self):
        try:
            rules = self.value()
        except ValueError as exc:
            self.notice.setText(str(exc))
            self.preview.clear()
            return False
        self.notice.clear()
        raw = self.sample.text().strip()
        by_id = raw.isascii() and raw.isdigit() and len(raw) <= 20
        gift = GiftMessage(gift="" if by_id else raw, gift_id=int(raw) if by_id else 0, count=self.amount.value())
        options = rules.matches(gift) if raw else ()
        values = [f"{r.program or '自由点播'} × 1～{n}" if n > 1 else r.program or "自由点播" for r, n in options]
        text = "   或   ".join(values) if values else "不入队"
        self.preview.setToolTip("<qt>" + escape(text) + "</qt>")
        self.preview.setText(text if len(text) < 45 else text[:42] + "…")
        return True

    def accept(self):
        if self.update_preview():
            super().accept()


class ComboDialog(QDialog):
    def __init__(self, ticket, parent):
        super().__init__(parent)
        self.setWindowTitle("确认连击 · 保留原排位")
        self.resize(450, 238)
        box = QVBoxLayout(self)
        p = ticket.view
        title = label(f"#{p.no}  {p.name}   ·   {p.gift}", "strong")
        title.setWordWrap(True)
        box.addWidget(title)
        form = QFormLayout()
        self.options = ticket.options
        self.program = QComboBox()
        self.program.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        for rule, capacity in self.options:
            self.program.addItem(f"{rule.program or '自由点播'}  ·  {MODE_NAMES[rule.mode]}  ·  最多 {capacity} 次")
        self.program.setCurrentIndex(next((i for i, pair in enumerate(self.options) if pair[0] == ticket.rule), 0))
        self.times = QSpinBox()
        self.times.setSuffix(" 次")
        all_times = button("选最多次数", self.use_max)
        counts = QHBoxLayout()
        counts.addWidget(self.times, 1)
        counts.addWidget(all_times)
        form.addRow("表演节目", self.program)
        form.addRow("连续表演", counts)
        box.addLayout(form)
        tip = label("只调整这组礼物的节目和次数。每核对一次，队列里就少一次，全部完成后再轮到下一位。", "muted")
        tip.setWordWrap(True)
        box.addWidget(tip)
        buttons(self, box, "确认安排")
        self.program.currentIndexChanged.connect(self.changed)
        self.changed()
        self.times.setValue(p.total)

    def changed(self):
        _, cap = self.options[self.program.currentIndex()]
        self.times.setRange(1, min(cap, 2147483647))
        self.times.setValue(1)

    def use_max(self):
        self.times.setValue(self.times.maximum())

    def value(self):
        return self.options[self.program.currentIndex()][0], self.times.value()


class ReviewDialog(QDialog):
    """打开时固定整轮候选和原话。核对期间的新消息不改写这次判断。"""
    def __init__(self, parent, engine, snapshot, no=None, missed=False):
        super().__init__(parent)
        self.setWindowTitle("核对主播实际表现")
        self.resize(450, 480)
        self.snapshot = snapshot
        self.lines = {n: [line for line in t.lines if line.at <= snapshot.at] for n, t in engine.queue.items()}
        box = QVBoxLayout(self)
        box.setSpacing(10)
        self.result = QComboBox()
        self.result.addItems(["核对", "已完成", "非点播", "无法核实", "漏单"] if snapshot.rows else ["漏单"])
        self.target = QComboBox()
        self.target.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        for p in snapshot.rows:
            self.target.addItem(f"#{p.no}  {p.name}  ·  {p.display}  ·  {p.gift}", p.no)
        if no is not None:
            self.target.setCurrentIndex(max(0, self.target.findData(no)))
        if missed:
            self.result.setCurrentText("漏单")
        self.actual_name = QLineEdit()
        self.actual_name.setPlaceholderText("选填，实际点播的人")
        self.actual_text = QLineEdit()
        self.actual_text.setPlaceholderText("选填，记录主播实际表演的内容")
        self.note = QLineEdit()
        self.note.setPlaceholderText("如主播临时提前、进房前已在排队")
        self.order = QComboBox()
        self.content = QComboBox()
        self.form = QFormLayout()
        self.form.setSpacing(10)
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setMinimumHeight(85)
        self.info.setMaximumHeight(150)
        head = snapshot.rows[0] if snapshot.rows else None
        text = f"预测首位   #{head.no} {head.name}  ·  {head.display}" if head else "当前没有待核对点播"
        top = label(text, "strong")
        top.setWordWrap(True)
        top.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        box.addWidget(top)
        fields = (("核对类型", self.result), ("实际轮到", self.target), ("观众昵称", self.actual_name),
                  ("当时的判断", self.info), ("顺序", self.order), ("内容", self.content),
                  ("实际内容", self.actual_text), ("备注", self.note))
        for name, widget in fields:
            self.form.addRow(name, widget)
        box.addLayout(self.form)
        box.addStretch()
        self.tip = label("", "muted")
        self.tip.setWordWrap(True)
        box.addWidget(self.tip)
        buttons(self, box, "记录")
        self.result.currentIndexChanged.connect(self.refresh)
        self.target.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        result = self.result.currentText()
        missed = result == "漏单"
        judge = result == "核对"
        self.form.setRowVisible(self.actual_name, missed)
        self.form.setRowVisible(self.target, not missed)
        self.form.setRowVisible(self.info, not missed)
        self.form.setRowVisible(self.order, judge)
        self.form.setRowVisible(self.content, judge)
        self.form.setRowVisible(self.actual_text, judge or missed or result == "已完成")
        self.form.labelForField(self.target).setText("实际轮到" if judge else "队列中的单")
        if missed:
            self.tip.setText("登记一条队列外的实际点播，现有队列不动。")
            return
        i = self.target.currentIndex()
        p = self.snapshot.rows[i]
        lines = self.lines.get(p.no, [])
        self.info.setPlainText("\n".join([
            f"{time_label(p.predicted)}  {p.display}  ·  {p.reason}",
            p.matched,
            *(f"{time_label(line.at)}  {line.text}" for line in lines),
        ]))
        self.order.clear()
        self.order.addItems(["错", "无法判断"] if i else ["对", "错", "无法判断"])
        self.content.clear()
        self.content.addItems(["无法判断", "对", "错"] if p.text else ["未猜出", "无法判断"])
        if result == "已完成":
            self.tip.setText("记录已表演一次，保留时间和实际内容，不计入预测对错。")
        elif not judge:
            self.tip.setText("移出整单，不计入对错。" if result == "非点播" else "略过本次表演，不计入对错。")
        elif i:
            self.tip.setText("顺序按首位判断，内容按所选观众判断。只移走实际轮到的这一单。")
        else:
            self.tip.setText("无法判断的维度不计入正确率。若这份礼物没有点播，可选「非点播」。")

    def values(self):
        kind = self.result.currentText()
        return dict(no=self.target.currentData(), result=kind, order=self.order.currentText(),
                    content=self.content.currentText(), actual_name=self.actual_name.text().strip() if kind == "漏单" else "",
                    actual_text=self.actual_text.text().strip() if kind in ("核对", "已完成", "漏单") else "",
                    note=self.note.text().strip())


class HistoryDialog(QDialog):
    def __init__(self, parent, root, book):
        super().__init__(parent)
        self.setWindowTitle("复盘 · 点播验证")
        self.resize(900, 520)
        self.book = book
        self.sessions = QComboBox()
        self.sessions.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        if book:
            self.sessions.addItem("当前记录" + (" · 示例" if not book.path else " · " + book.path.stem), book.path)
        for path in sorted(root.glob("*.jsonl"), reverse=True):
            if book and path == book.path:
                continue
            self.sessions.addItem(path.stem, path)
        self.export = button("导出核对 CSV", self.save, "primary")
        self.stats = label("", "strong")
        self.rows = []
        self.reviews = table(COLUMNS)
        self.changes = table(["记录时间", "事件", "单号", "昵称", "礼物", "当时的预测", "依据"])
        tabs = QTabWidget()
        tabs.addTab(self.reviews, "核对结果")
        tabs.addTab(self.changes, "预测变化")
        box = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(self.sessions, 1)
        row.addWidget(self.export)
        box.addLayout(row)
        box.addWidget(self.stats)
        box.addWidget(tabs)
        note = label("分数为正确数 / 能判断对错的样本数。手动安排的节目不计入内容准确率，顺序仍可核对。", "muted")
        note.setWordWrap(True)
        box.addWidget(note)
        self.sessions.currentIndexChanged.connect(self.load)
        self.load()

    def load(self):
        path = self.sessions.currentData()
        try:
            self.rows, versions = read_book(path) if path and path.is_file() else ([], [])
        except OSError as exc:
            QMessageBox.warning(self, "读取失败", str(exc))
            self.rows, versions = [], []
        if self.book and path == self.book.path:
            self.rows = list(self.book.results)
        self.export.setEnabled(bool(self.rows))
        unknown = sum(r["content"] == "未猜出" for r in self.rows)
        skipped = sum(r["result"] == "无法核实" for r in self.rows)
        manual = sum(bool(r["target"].get("manual")) for r in self.rows)
        self.stats.setText(summary(self.rows) + f"    未猜出 {unknown}    未核实 {skipped}    手动 {manual}    共 {len(self.rows)} 次记录")
        populate(self.reviews, [review_values(row) for row in reversed(self.rows)])
        names = dict(predict="预测", lock="锁定", unlock="解锁", rule="规则")
        changes = [(time_label(v["at"]), names[v["kind"]], v.get("no", ""), v.get("name", ""),
                    v.get("gift", ""), v.get("text", v.get("value", "")), v.get("reason", ""))
                   for v in reversed(versions)]
        populate(self.changes, changes)
        for widget in (self.reviews, self.changes):
            widget.resizeColumnsToContents()
            for col in range(widget.columnCount()):
                widget.setColumnWidth(col, min(280, widget.columnWidth(col) + 14))

    def save(self):
        default = f"点播核对_{datetime.now():%Y%m%d_%H%M%S}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "导出当前场次", default, "CSV (*.csv)")
        if path:
            try:
                export_csv(path, self.rows)
            except OSError as exc:
                QMessageBox.warning(self, "导出失败", str(exc))
