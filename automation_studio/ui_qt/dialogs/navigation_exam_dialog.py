"""Home navigation exam. The examiner report is read only after Resident stops."""
from functools import partial
import json
from pathlib import Path
import time

from PySide6.QtCore import QTimer, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QPushButton, QVBoxLayout,
)

from automation_studio.blueprint_live_patch import canonical_blueprint_sha256
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.continuous_navigation_authoring import propose_navigation_goal
from automation_studio.product_run_viewmodel import TERMINAL_LIFECYCLE_STATES
from automation_studio.ui_qt.single_flight_read import SingleFlightRead
from automation_studio.ui_qt.widgets.blueprint_patch_review import show_blueprint_patch_diff


class NavigationExamDialog(QDialog):
    bound = Signal(dict)

    def __init__(self, controller, windows, store, parent=None):
        super().__init__(parent)
        self.controller, self.windows, self.store = controller, windows, store
        self.setWindowTitle("自主导航考场 · UX1")
        self.resize(640, 375)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("启动会将 Resident 全局窗口绑定切换到新考场。运行时保持考场可见，使用 WGC 采集。"))
        self.variable = QCheckBox("改变门的位置")
        layout.addWidget(self.variable)
        self.goal = QLineEdit("到达终点并收集所有掉落物")
        layout.addWidget(self.goal)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.launch = QPushButton("① 启动并绑定")
        self.plan = QPushButton("② 生成并审阅")
        self.start = QPushButton("③ 确认实跑")
        self.stop = QPushButton("停止")
        self.files = QPushButton("打开考场目录")
        for button in (self.launch, self.plan, self.start, self.stop, self.files):
            row.addWidget(button)
            button.setEnabled(button is self.launch)
            button.setAutoDefault(False)
        self.log = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.log)
        self.launch.clicked.connect(self._launch)
        self.plan.clicked.connect(self._plan)
        self.start.clicked.connect(self._confirm)
        self.stop.clicked.connect(self._stop)
        self.files.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))))
        self.timer = QTimer(self, interval=300)
        self.timer.timeout.connect(self._tick)
        self.reader = SingleFlightRead(self)
        self.reader.ready.connect(self._snapshot)
        self.reader.failed.connect(self._error)
        self.run_id = ""
        self.target = None
        self.finished.connect(self._close)

    def _close(self):
        self.timer.stop()
        self.reader.close()
        if self.run_id and self.stop.isEnabled():
            self._stop()

    def _error(self, error):
        self.timer.stop()
        self.log.appendPlainText(str(error))
        if self.run_id:
            self.log.appendPlainText("运行状态未知，请通过「运行记录与实时控制」核验。")

    def _launch(self):
        try:
            self.folder, self.process = self.controller.launch_navigation_exam(variable_doors=self.variable.isChecked())
        except OSError as exc:
            self._error(exc)
            return
        self.launch.setEnabled(False)
        self.variable.setEnabled(False)
        self.log.appendPlainText("正在启动独立考场…")
        self.deadline = time.monotonic() + 30
        self.timer.start()

    def _check_target(self, window):
        if (not window or window.hwnd != self.target["hwnd"] or window.process_id != self.target["pid"]
                or window.title != self.target["title"]):
            raise ValueError("考场窗口身份已变化，未提交。")

    def _check_lease(self, snapshot):
        lease = snapshot.get("runtime_lease") or {}
        if (lease.get("runtime_hwnd"), lease.get("runtime_pid")) != (self.target["hwnd"], self.target["pid"]):
            raise ValueError("Resident 未绑定到本场窗口，请检查窗口绑定。")

    def _tick(self):
        if self.run_id:
            self.reader.request(partial(self.controller.run_snapshot, run_id=self.run_id, summary_only=True))
            return
        try:
            if self.process.poll() is not None or time.monotonic() >= self.deadline:
                raise ValueError("考场已关闭或等待超时，未提交运行。")
            if self.target is None:
                ready = self.folder / "ready.json"
                if not ready.exists():
                    return
                self.timer.stop()
                self.target = json.loads(ready.read_text(encoding="utf-8"))
                hwnd = self.target["hwnd"]
                self._check_target(self.windows.window_info(hwnd))
                snapshot = self.controller.bind_window_target_selected(hwnd=hwnd, display_name=self.target["title"])
                self._check_lease(snapshot)
                self.bound.emit(snapshot)
                self.log.appendPlainText("已绑定 " + self.target["title"] + "。确认目标后生成待审方案。")
                self.plan.setEnabled(True)
                self.files.setEnabled(True)
                return
            window = self.windows.foreground_window()
            if not window or window.hwnd != self.target["hwnd"]:
                return
            self._check_target(window)
            self.timer.stop()
            self.stop.setEnabled(False)
            self._check_lease(self.controller.window_target_status())
            path = Path(self.record["blueprint_path"])
            if canonical_blueprint_sha256(load_blueprint_v2(path)) != self.record["candidate_sha256"]:
                raise ValueError("蓝图与审阅版本不一致，未提交。")
            response = self.controller.submit_saved_blueprint(project_path=path, approved_real_input=True)
            if not response["accepted"]:
                raise ValueError(response["reason"])
            self.run_id = response["run_id"]
            self.log.appendPlainText("Resident 已接收 " + self.run_id)
            self.stop.setEnabled(True)
            self.timer.start()
        except (OSError, ValueError, RuntimeError) as exc:
            self._error(exc)

    def _plan(self):
        if self.goal.isReadOnly():
            self._review()
            return
        try:
            self.record = propose_navigation_goal(
                self.folder / "inventory.blueprint_v2.json", self.store,
                goal_text=self.goal.text(), suggest_prerequisite=True,
            )
        except (ValueError, OSError) as exc:
            self._error(exc)
            return
        self.goal.setReadOnly(True)
        self._review()

    def _review(self):
        self.plan.setEnabled(False)
        review = show_blueprint_patch_diff(
            self, self.record, apply=partial(self._resolve, "applied"), reject=partial(self._resolve, "rejected"),
        )
        review.finished.connect(lambda: self.plan.setEnabled(not self.start.isEnabled()))

    def _resolve(self, status):
        try:
            self.store.mark_status(
                self.record["proposal_id"], status, reviewed_path=self.record["blueprint_path"],
            )
        except (ValueError, OSError) as exc:
            self._error(exc)
            return False
        if status == "applied":
            self.log.appendPlainText("已保存 " + self.record["blueprint_path"])
            self.start.setEnabled(True)
        else:
            self.plan.setEnabled(True)
            self.goal.setReadOnly(False)
        return True

    def _confirm(self):
        if QMessageBox.question(
            self, "仅授权本场真实输入",
            f"{self.goal.text()}\n{self.target['title']}\n{self.record['blueprint_path']}\n"
            "确认后请在 20 秒内切回考场并松开按键。开始后人工接管或急停可中止。关闭本面板将请求停止。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        self.start.setEnabled(False)
        self.stop.setEnabled(True)
        self.log.appendPlainText("请切回考场。等待前台确认中…")
        self.deadline = time.monotonic() + 20
        self.timer.start()

    def _stop(self):
        if not self.run_id:
            self.timer.stop()
            self.stop.setEnabled(False)
            self.start.setEnabled(True)
            self.log.appendPlainText("已取消本次授权。")
            return
        try:
            result = self.controller.command_application_run(run_id=self.run_id, command="stop", reason="Home 导航考场")
            self.stop.setEnabled(not result["accepted"])
            self.log.appendPlainText("停止请求已接收" if result["accepted"] else result["reason"])
        except (OSError, RuntimeError) as exc:
            self._error(exc)

    def _snapshot(self, payload):
        if not payload["found"]:
            self._error("Resident 未找到该次运行。")
            return
        run = payload["run"]
        if run["lifecycle_state"] not in TERMINAL_LIFECYCLE_STATES:
            return
        self.timer.stop()
        self.stop.setEnabled(False)
        self.run_id = ""
        row = run["summary"]
        self.log.appendPlainText(
            f"执行 {row['run_state']} · 效果 {row['effect_state']} · 清理 {row['cleanup_complete']} · "
            f"释键 {row['terminal_input_release_confirmed']}\n{row['error'] or row['terminal_reason']}")
        score = self.folder / "round-001.json"
        if not score.exists():
            self.log.appendPlainText("考官尚未出具通关记录。关闭考场窗口后可在考场目录查看本轮记录。")
            return
        report = json.loads(score.read_text(encoding="utf-8"))
        self.log.appendPlainText(f"独立考官 · 到达并通关 {report['clear']} · 拾取 {len(report['loot_pickups'])} 次")
