"""Settings and explicit one-shot input approval for a Studio scheduled run."""

from datetime import time as local_time
from datetime import datetime
from time import time

from PySide6.QtCore import QTime, QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QSpinBox, QTimeEdit, QVBoxLayout, QWidget,
)

from automation_studio.workbench_scheduled_run import (
    WorkbenchScheduledRun, delayed_run_time, next_local_run_time, scheduled_time_text,
)


class WorkbenchScheduledRunDialog(QDialog):
    def __init__(self, parent, *, blueprint_name, blueprint_path, blueprint_sha256):
        super().__init__(parent)
        self.setWindowTitle("计划定时运行")
        self.blueprint_name = blueprint_name
        self.blueprint_path = blueprint_path
        self.blueprint_sha256 = blueprint_sha256
        self.plan = None

        layout = QVBoxLayout(self)
        source = QLabel(f"{blueprint_name}\n{blueprint_path}", textFormat=Qt.PlainText)
        source.setWordWrap(True)
        layout.addWidget(source)
        form = QFormLayout()
        layout.addLayout(form)

        self.mode = QComboBox()
        self.mode.addItems(["指定本地时刻", "延迟后运行"])
        form.addRow("时间方式", self.mode)
        later = datetime.fromtimestamp(time() + 30 * 60)
        self.local_clock = QTimeEdit(QTime(later.hour, later.minute))
        self.local_clock.setDisplayFormat("HH:mm")
        form.addRow("本地时刻", self.local_clock)

        self.delay = QSpinBox()
        self.delay.setRange(1, 1440)
        self.delay.setValue(30)
        self.delay.setSuffix(" 分钟")
        self.delay_row = QWidget()
        delay_layout = QHBoxLayout(self.delay_row)
        delay_layout.setContentsMargins(0, 0, 0, 0)
        delay_layout.addWidget(self.delay)
        for label, minutes in (("10 分钟", 10), ("30 分钟", 30), ("1 小时", 60)):
            shortcut = QPushButton(label)
            shortcut.clicked.connect(lambda _checked=False, value=minutes: self.delay.setValue(value))
            delay_layout.addWidget(shortcut)
        form.addRow("延迟", self.delay_row)

        self.preview = QLabel()
        form.addRow("预计启动", self.preview)
        self.real_input = QCheckBox("允许本次计划发送真实键鼠输入")
        self.prevent_sleep = QCheckBox("等待期间阻止 Windows 自动休眠")
        self.prevent_sleep.setChecked(True)
        layout.addWidget(self.real_input)
        layout.addWidget(self.prevent_sleep)
        note = QLabel("计划仅在此 Studio 会话内生效一次。Windows 自动休眠限制在取消、到点或退出时释放。")
        note.setWordWrap(True)
        layout.addWidget(note)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("设定计划")
        self.buttons.button(QDialogButtonBox.Cancel).setText("取消")
        self.buttons.accepted.connect(self._confirm_plan)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.mode.currentIndexChanged.connect(self._refresh_preview)
        self.local_clock.timeChanged.connect(self._refresh_preview)
        self.delay.valueChanged.connect(self._refresh_preview)
        self._preview_timer = QTimer(self, interval=1000)
        self._preview_timer.timeout.connect(self._refresh_preview)
        self.finished.connect(self._preview_timer.stop)
        self._refresh_preview()
        self._preview_timer.start()

    def _target_time(self, now):
        if self.mode.currentIndex() == 1:
            return delayed_run_time(now, self.delay.value())
        at = self.local_clock.time()
        return next_local_run_time(now, local_time(at.hour(), at.minute()))

    def _refresh_preview(self):
        self.local_clock.setEnabled(self.mode.currentIndex() == 0)
        self.delay_row.setEnabled(self.mode.currentIndex() == 1)
        now = time()
        self.preview.setText(scheduled_time_text(self._target_time(now), now))

    def _confirm_plan(self):
        now = time()
        target = self._target_time(now)
        live = self.real_input.isChecked()
        if live and QMessageBox.question(
            self, "确认单次真实键鼠授权",
            f"蓝图  {self.blueprint_name}\n路径  {self.blueprint_path}\n启动  {scheduled_time_text(target, now)}"
            "\n\n此授权仅在当前 Studio 会话生效一次。等待期间可取消计划。"
            "运行开始后可使用停止、取消或现有急停热键接管，输入仍须通过正式准入。",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Yes:
            return
        self.plan = WorkbenchScheduledRun(
            self.blueprint_path, self.blueprint_sha256, target, live, self.prevent_sleep.isChecked(),
        )
        self.accept()
