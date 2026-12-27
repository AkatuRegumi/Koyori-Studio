import json
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from automation_studio.learned_capability_composition import save_composed_blueprint


class ComposeCapabilitiesDialog(QDialog):
    def __init__(self, candidates, repository, launch_blueprint, directory, parent=None):
        super().__init__(parent)
        self.repository = repository
        self.launch_blueprint = launch_blueprint
        self.directory = directory
        self.saved_path = None
        self.setWindowTitle("组合为多步蓝图")
        self.resize(580, 430)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        self.destination = QLineEdit(str(directory / "capability_sequence.blueprint_v2.json"))
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.destination, 1)
        path_row.addWidget(browse)
        form.addRow("蓝图名称", self.name)
        form.addRow("保存位置", path_row)
        self.repeat_count = QSpinBox()
        self.repeat_count.setRange(1, 100)
        self.round_wait_ms = QSpinBox()
        self.round_wait_ms.setRange(0, 30_000)
        self.round_wait_ms.setEnabled(False)
        self.repeat_count.valueChanged.connect(lambda value: self.round_wait_ms.setEnabled(value > 1))
        form.addRow("重复轮数", self.repeat_count)
        form.addRow("轮间等待（ms）", self.round_wait_ms)
        layout.addLayout(form)

        candidates_row = QHBoxLayout()
        self.candidates = QComboBox()
        for identity, name in candidates:
            self.candidates.addItem(f"{name} · {identity[1][-8:]}", identity)
        self.add_button = QPushButton("添加步骤")
        self.add_button.setEnabled(bool(candidates))
        self.add_button.clicked.connect(self._add)
        candidates_row.addWidget(self.candidates, 1)
        candidates_row.addWidget(self.add_button)
        layout.addLayout(candidates_row)
        self.steps = QListWidget()
        self.steps.setAccessibleName("执行顺序")
        self.steps.currentRowChanged.connect(self._sync_buttons)
        layout.addWidget(self.steps, 1)
        order = QHBoxLayout()
        self.up = QPushButton("上移")
        self.down = QPushButton("下移")
        self.remove = QPushButton("移除")
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        self.remove.clicked.connect(self._remove)
        for button in (self.up, self.down, self.remove):
            order.addWidget(button)
        order.addStretch()
        layout.addLayout(order)

        parameters = QHBoxLayout()
        self.step_repeat = QSpinBox(minimum=1, maximum=10)
        self.step_wait = QSpinBox(maximum=30000, suffix=" ms")
        self.step_inputs = QLineEdit(placeholderText='标量输入，如 {"count": 2}')
        for control in (QLabel("选中步骤重复"), self.step_repeat, QLabel("步间等待"), self.step_wait, self.step_inputs):
            parameters.addWidget(control)
        layout.addLayout(parameters)
        self.step_repeat.valueChanged.connect(self._store_parameters)
        self.step_wait.valueChanged.connect(self._store_parameters)
        self.step_inputs.textChanged.connect(self._store_parameters)
        recovery_toggle = QCheckBox("显示恢复设置")
        layout.addWidget(recovery_toggle)
        self.recovery_settings = QWidget()
        recovery_form = QFormLayout(self.recovery_settings)
        self.recovery_budget = QSpinBox()
        self.recovery_budget.setRange(0, 5)
        self.recovery_budget.setSpecialValueText("关闭")
        recovery_form.addRow("整次运行恢复上限", self.recovery_budget)
        self.step_recovery_settings = QWidget()
        step_form = QFormLayout(self.step_recovery_settings)
        step_form.setContentsMargins(0, 0, 0, 0)
        self.max_retries = QSpinBox()
        self.max_retries.setRange(0, 3)
        self.retry_wait_ms = QSpinBox()
        self.retry_wait_ms.setRange(0, 10_000)
        self.recovery_capability = QComboBox()
        self.recovery_capability.addItem("不调用恢复能力")
        for index in range(self.candidates.count()):
            self.recovery_capability.addItem(self.candidates.itemText(index), self.candidates.itemData(index))
        step_form.addRow("所选步骤累计重试次数", self.max_retries)
        step_form.addRow("重试等待（ms）", self.retry_wait_ms)
        step_form.addRow("恢复能力", self.recovery_capability)
        recovery_form.addRow(self.step_recovery_settings)
        self.max_retries.valueChanged.connect(self._save_step_recovery)
        self.retry_wait_ms.valueChanged.connect(self._save_step_recovery)
        self.recovery_capability.currentIndexChanged.connect(self._save_step_recovery)
        self.recovery_settings.setVisible(False)
        recovery_toggle.toggled.connect(self.recovery_settings.setVisible)
        layout.addWidget(self.recovery_settings)

        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        self.save_button = buttons.addButton("保存组合蓝图", QDialogButtonBox.ActionRole)
        self.save_button.clicked.connect(self._save)
        self.open_button = buttons.addButton("在 Blueprint Studio 打开", QDialogButtonBox.ActionRole)
        self.open_button.clicked.connect(self._open)
        self.folder_button = buttons.addButton("打开所在位置", QDialogButtonBox.ActionRole)
        self.folder_button.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.saved_path.parent)),
        ))
        layout.addWidget(buttons)
        self._sync_buttons()

    def _store_parameters(self):
        self.steps.currentItem().setData(Qt.UserRole + 2, {
            "repeat_count": self.step_repeat.value(), "wait_ms": self.step_wait.value(), "inputs": self.step_inputs.text(),
        })

    def _sync_buttons(self):
        row, count = self.steps.currentRow(), self.steps.count()
        self.remove.setEnabled(row >= 0)
        self.up.setEnabled(row > 0)
        self.down.setEnabled(0 <= row < count - 1)
        self.save_button.setEnabled(count >= 2)
        self.open_button.setEnabled(self.saved_path is not None)
        self.folder_button.setEnabled(self.saved_path is not None)
        item = self.steps.currentItem()
        values = (item.data(Qt.UserRole + 2) or {}) if item else {}
        for control in (self.step_repeat, self.step_wait, self.step_inputs):
            control.setEnabled(item is not None)
        with QSignalBlocker(self.step_repeat), QSignalBlocker(self.step_wait), QSignalBlocker(self.step_inputs):
            self.step_repeat.setValue(values.get("repeat_count", 1))
            self.step_wait.setValue(values.get("wait_ms", 0))
            self.step_inputs.setText(values.get("inputs", ""))
        self.step_recovery_settings.setEnabled(item is not None)
        recovery = (item.data(Qt.UserRole + 1) or {}) if item is not None else {}
        identity = recovery.get("recovery_capability_id"), recovery.get("recovery_revision")
        choice = next((i for i in range(1, self.recovery_capability.count())
                       if tuple(self.recovery_capability.itemData(i)) == identity), 0)
        with (QSignalBlocker(self.max_retries), QSignalBlocker(self.retry_wait_ms),
              QSignalBlocker(self.recovery_capability)):
            self.max_retries.setValue(recovery.get("max_retries", 0))
            self.retry_wait_ms.setValue(recovery.get("retry_wait_ms", 0))
            self.recovery_capability.setCurrentIndex(choice)

    def _save_step_recovery(self):
        recovery = {"max_retries": self.max_retries.value(), "retry_wait_ms": self.retry_wait_ms.value()}
        if identity := self.recovery_capability.currentData():
            recovery.update(recovery_capability_id=identity[0], recovery_revision=identity[1])
        self.steps.currentItem().setData(Qt.UserRole + 1, recovery)

    def _browse(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存组合蓝图", self.destination.text(),
                                              "Saved Blueprint v2 (*.blueprint_v2.json)")
        if path:
            self.destination.setText(path)

    def _add(self):
        item = QListWidgetItem(self.candidates.currentText())
        item.setData(Qt.UserRole, self.candidates.currentData())
        self.steps.addItem(item)
        self.steps.setCurrentItem(item)

    def _move(self, delta):
        row = self.steps.currentRow()
        self.steps.insertItem(row + delta, self.steps.takeItem(row))
        self.steps.setCurrentRow(row + delta)

    def _remove(self):
        self.steps.takeItem(self.steps.currentRow())
        self._sync_buttons()

    def _save(self):
        target = Path(self.destination.text().strip()).expanduser()
        if not target.is_absolute():
            target = self.directory / target
        identities = [self.steps.item(row).data(Qt.UserRole) for row in range(self.steps.count())]
        step_recovery = [self.steps.item(row).data(Qt.UserRole + 1) or {} for row in range(self.steps.count())]
        try:
            params = [self.steps.item(i).data(Qt.UserRole + 2) or {} for i in range(self.steps.count())]
            self.saved_path = save_composed_blueprint(
                target, identities, self.name.text(), self.repository,
                step_parameters=[dict(p, inputs=json.loads(p.get("inputs") or "{}")) for p in params],
                repeat_count=self.repeat_count.value(), round_wait_ms=self.round_wait_ms.value(),
                step_recovery=step_recovery, max_recovery_attempts=self.recovery_budget.value(),
            )
        except (OSError, ValueError) as exc:
            self.status.setText(f"保存失败 · {exc}")
            return
        self.status.setText(f"已保存 · {self.saved_path}")
        self._sync_buttons()

    def _open(self):
        try:
            self.launch_blueprint(self.saved_path)
        except (OSError, ValueError) as exc:
            self.status.setText(f"无法打开 · {exc}")
