"""Dialogs for editing a Blueprint outline and exchanging its AI fill."""

from copy import deepcopy
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from automation_studio.task_outline_authoring import OUTLINE_SCHEMA, TERMINALS


class TaskOutlineStageDialog(QDialog):
    def __init__(self, outline, stage_id="", parent=None, *, materialize):
        super().__init__(parent)
        self._materialize = materialize
        self.candidate = None
        self.setWindowTitle("编辑大纲步骤" if stage_id else "添加大纲步骤")
        self.resize(630, 470)
        self.outline = deepcopy(outline) if outline else {
            "schema": OUTLINE_SCHEMA, "entry_stage_id": "", "loop_mode": "finite", "stages": [],
        }
        stages = self.outline["stages"]
        stage = next((row for row in stages if row["stage_id"] == stage_id), None)
        order = max((row["order"] for row in stages), default=0) + 1
        self.stage = stage if stage is not None else {
            "stage_id": f"stage_{order:02d}", "order": order, "title": "", "goal": "", "hold_keys": [],
            "group_id": f"outline_group_stage_{order:02d}",
            "position": {"x": 0.0, "y": (order - 1) * 1800.0}, "filled": False,
            "exits": {
                "ok": {"label": "继续", "target_stage_id": "__done__"},
                "failure": {"label": "失败", "target_stage_id": "__failed__"},
            },
        }
        if stage is None:
            stages.append(self.stage)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.title_edit = QLineEdit(self.stage["title"])
        self.goal_edit = QPlainTextEdit(self.stage["goal"])
        self.goal_edit.setMaximumHeight(80)
        self.keys_edit = QLineEdit(", ".join(self.stage["hold_keys"]))
        self.keys_edit.setPlaceholderText("可选，例如 x 或 x, shiftleft")
        self.keys_edit.setEnabled(not self.stage["filled"])
        self.entry_check = QCheckBox("从此步骤开始")
        self.entry_check.setChecked(not self.outline["entry_stage_id"]
                                    or self.outline["entry_stage_id"] == self.stage["stage_id"])
        self.entry_check.setEnabled(not self.entry_check.isChecked())
        self.loop_combo = QComboBox()
        self.loop_combo.addItem("有限运行", "finite")
        self.loop_combo.addItem("持续运行（允许回到主循环）", "continuous")
        self.loop_combo.setCurrentIndex(self.loop_combo.findData(self.outline["loop_mode"]))
        for label, widget in (("标题", self.title_edit), ("目的", self.goal_edit), ("持续持键", self.keys_edit),
                              ("入口", self.entry_check), ("运行方式", self.loop_combo)):
            form.addRow(label, widget)
        layout.addLayout(form)
        self.exit_table = QTableWidget(0, 3, self)
        self.exit_table.setHorizontalHeaderLabels(["出口 ID", "显示名称", "跳转目标"])
        self.exit_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.exit_table)
        for name, exit_ in self.stage["exits"].items():
            self._add_exit(name, exit_["label"], exit_["target_stage_id"])

        self.error = QLabel()
        self.error.setTextFormat(Qt.PlainText)
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        add = buttons.addButton("添加出口", QDialogButtonBox.ActionRole)
        remove = buttons.addButton("删除选中出口", QDialogButtonBox.ActionRole)
        add.setEnabled(not self.stage["filled"])
        remove.setEnabled(not self.stage["filled"])
        add.clicked.connect(lambda: self._add_exit("", "", "__done__"))
        remove.clicked.connect(self._remove_exit)
        buttons.accepted.connect(self._accept_stage)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_exit(self, name, label, target):
        row = self.exit_table.rowCount()
        self.exit_table.insertRow(row)
        item = QTableWidgetItem(name)
        if self.stage["filled"]:
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        self.exit_table.setItem(row, 0, item)
        self.exit_table.setItem(row, 1, QTableWidgetItem(label))
        combo = QComboBox()
        for stage in self.outline["stages"]:
            combo.addItem(stage["title"] or "当前步骤", stage["stage_id"])
        for dest, text in TERMINALS.items():
            combo.addItem(text, dest)
        combo.setCurrentIndex(combo.findData(target))
        self.exit_table.setCellWidget(row, 2, combo)

    def _remove_exit(self):
        row = self.exit_table.currentRow()
        if row >= 0:
            self.exit_table.removeRow(row)

    def _accept_stage(self):
        title = self.title_edit.text().strip()
        goal = self.goal_edit.toPlainText().strip()
        if not title or not goal:
            self.error.setText("请填写标题和目的。")
            return
        exits = {}
        for row in range(self.exit_table.rowCount()):
            name, label = (self.exit_table.item(row, col).text().strip() for col in (0, 1))
            target = self.exit_table.cellWidget(row, 2).currentData()
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) or name in exits or not label or not target:
                self.error.setText(f"第 {row + 1} 行需要唯一的英文出口 ID、显示名称和跳转目标。")
                return
            exits[name] = {"label": label, "target_stage_id": target}
        if not exits:
            self.error.setText("请至少保留一个命名出口。")
            return
        self.stage.update(title=title, goal=goal, exits=exits,
                          hold_keys=self.keys_edit.text().replace("，", " ").replace(",", " ").split())
        self.outline["loop_mode"] = self.loop_combo.currentData()
        if self.entry_check.isChecked():
            self.outline["entry_stage_id"] = self.stage["stage_id"]
        try:
            self.candidate = self._materialize(self.outline)
        except ValueError as exc:
            self.error.setText(str(exc))
            return
        self.accept()


class TaskOutlinePromptDialog(QDialog):
    def __init__(self, whole, selected=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("导出 AI 提示词")
        self.resize(760, 540)
        layout = QVBoxLayout(self)
        self.scope = QComboBox()
        self.scope.addItem("整张大纲", whole)
        if selected is not None:
            self.scope.addItem("当前选中步骤", selected)
            self.scope.setCurrentIndex(1)
        layout.addWidget(self.scope)
        self.preview = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.preview)
        self.status = QLabel()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        copy = buttons.addButton("复制提示词", QDialogButtonBox.ActionRole)
        copy.clicked.connect(self._copy)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.scope.currentIndexChanged.connect(self._preview)
        self._preview()

    def _preview(self):
        text = self.scope.currentData()
        self.preview.setPlainText(text)
        self.status.setText(f"{len(text):,} 字符 · 约 {len(text.encode('utf-8')) // 4:,} tokens")

    def _copy(self):
        text = self.preview.toPlainText()
        QApplication.clipboard().setText(text)
        self.status.setText(f"已复制到剪贴板 · {len(text):,} 字符 · 约 {len(text.encode('utf-8')) // 4:,} tokens")


class TaskOutlineFillDialog(QDialog):
    def __init__(self, assemble, parent=None):
        super().__init__(parent)
        self.setWindowTitle("粘贴导入 AI 填充")
        self.resize(760, 540)
        self._assemble_candidate = assemble
        self.candidate = None
        layout = QVBoxLayout(self)
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("粘贴 JSON 或单个 Markdown JSON 代码块。再次填充会替换所选阶段的内部实现。")
        layout.addWidget(self.editor)
        self.error = QPlainTextEdit(readOnly=True)
        self.error.setMaximumHeight(130)
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        convert = buttons.addButton("校验并组装", QDialogButtonBox.AcceptRole)
        self.copy_error = buttons.addButton("复制错误给 AI 修正", QDialogButtonBox.ActionRole)
        self.copy_error.setEnabled(False)
        self.copy_error.clicked.connect(lambda: QApplication.clipboard().setText(self.error.toPlainText()))
        convert.clicked.connect(self._assemble)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _assemble(self):
        try:
            self.candidate = self._assemble_candidate(self.editor.toPlainText())
        except ValueError as exc:
            self.error.setPlainText(str(exc))
            self.error.show()
            self.copy_error.setEnabled(True)
            return
        self.accept()
