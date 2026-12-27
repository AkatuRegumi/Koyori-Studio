from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.ui_qt.global_hotkeys import runtime_hotkey_binding_status

RUN_MONITOR_WINDOW_CONTRACT = "independent_run_monitor_window_v0_1"


class RunMonitorWindow(QWidget):
    """Small independent top-level monitor that survives editor hiding.

    It is deliberately not a QDockWidget and is created without a parent.  The
    window only mirrors UI state and emits control requests; Runner and
    RuntimePlan semantics remain owned by the main workbench/runtime worker.
    """

    restore_main_requested = Signal()
    stop_requested = Signal()
    cancel_requested = Signal()
    pause_requested = Signal()
    resume_requested = Signal()

    def __init__(self) -> None:
        super().__init__(None, Qt.Window | Qt.Tool)
        self.setObjectName("IndependentRunMonitorWindow")
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} - 运行监视器")
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.resize(460, 300)
        self._started_monotonic: float | None = None
        self._running = False
        self._last_elapsed_seconds = 0.0
        self._main_window_hidden = False

        root = QVBoxLayout(self)
        header = QGridLayout()
        self.project_value = QLabel("-")
        self.project_value.setObjectName("RunMonitorProjectLabel")
        self.state_value = QLabel("idle")
        self.state_value.setObjectName("RunMonitorStateLabel")
        self.node_value = QLabel("-")
        self.node_value.setObjectName("RunMonitorCurrentNodeLabel")
        self.document_value = QLabel("-")
        self.document_value.setObjectName("RunMonitorCurrentDocumentLabel")
        self.call_depth_value = QLabel("0")
        self.call_depth_value.setObjectName("RunMonitorCallDepthLabel")
        self.elapsed_value = QLabel("0.0 s")
        self.elapsed_value.setObjectName("RunMonitorElapsedLabel")
        header.addWidget(QLabel("蓝图"), 0, 0)
        header.addWidget(self.project_value, 0, 1)
        header.addWidget(QLabel("状态"), 1, 0)
        header.addWidget(self.state_value, 1, 1)
        header.addWidget(QLabel("当前节点"), 2, 0)
        header.addWidget(self.node_value, 2, 1)
        header.addWidget(QLabel("当前文档"), 3, 0)
        header.addWidget(self.document_value, 3, 1)
        header.addWidget(QLabel("调用深度"), 4, 0)
        header.addWidget(self.call_depth_value, 4, 1)
        header.addWidget(QLabel("已运行"), 5, 0)
        header.addWidget(self.elapsed_value, 5, 1)
        self.hotkey_value = QLabel("全局热键：未注册")
        self.hotkey_value.setObjectName("RunMonitorHotkeyStatus")
        self.hotkey_value.setWordWrap(True)
        header.addWidget(QLabel("运行热键"), 6, 0)
        header.addWidget(self.hotkey_value, 6, 1)
        root.addLayout(header)

        controls = QHBoxLayout()
        self.restore_button = QPushButton("恢复主窗口")
        self.restore_button.setObjectName("RunMonitorRestoreMainButton")
        self.pause_button = QPushButton("暂停")
        self.pause_button.setObjectName("RunMonitorPauseButton")
        self.resume_button = QPushButton("继续")
        self.resume_button.setObjectName("RunMonitorResumeButton")
        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("RunMonitorStopButton")
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("RunMonitorCancelButton")
        controls.addWidget(self.restore_button)
        controls.addStretch(1)
        controls.addWidget(self.pause_button)
        controls.addWidget(self.resume_button)
        controls.addWidget(self.stop_button)
        controls.addWidget(self.cancel_button)
        root.addLayout(controls)

        self.always_on_top = QCheckBox("保持置顶")
        self.always_on_top.setObjectName("RunMonitorAlwaysOnTopCheck")
        root.addWidget(self.always_on_top)

        self.event_log = QPlainTextEdit()
        self.event_log.setObjectName("RunMonitorEventLog")
        self.event_log.setReadOnly(True)
        self.event_log.document().setMaximumBlockCount(200)
        root.addWidget(self.event_log, 1)

        self.restore_button.clicked.connect(self.restore_main_requested.emit)
        self.pause_button.clicked.connect(self.pause_requested.emit)
        self.resume_button.clicked.connect(self.resume_requested.emit)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        self.cancel_button.clicked.connect(self.cancel_requested.emit)
        self.always_on_top.toggled.connect(self._set_always_on_top)

        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(250)
        self._elapsed_timer.timeout.connect(self._refresh_elapsed)
        self.set_runtime_state(running=False, label="-", state="idle")

    def set_project_context(self, project_name: str, project_path: str = "") -> None:
        suffix = f" — {project_path}" if project_path else ""
        self.project_value.setText(f"{project_name or '-'}{suffix}")

    def set_hotkey_status(self, snapshot: dict[str, Any] | None) -> None:
        status = dict(snapshot or {})
        rows = status.get("bindings", [])
        system_count = int(status.get("system_wide_count", 0) or 0)
        fallback_count = int(status.get("application_fallback_count", 0) or 0)
        if system_count:
            summary = f"Windows 系统全局 {system_count} 个"
        elif fallback_count:
            summary = f"Automation Studio 应用内 {fallback_count} 个"
        else:
            summary = "未注册"
        tooltip_lines = [summary]
        if isinstance(rows, list):
            for row in rows:
                tooltip_lines.append(runtime_hotkey_binding_status(row))
        reason = status.get("system_run_safety", {}).get("reason", "")
        if reason:
            tooltip_lines.append(reason)
        self.hotkey_value.setText(summary)
        self.hotkey_value.setToolTip("\n".join(tooltip_lines))

    def set_main_window_hidden(self, hidden: bool) -> None:
        self._main_window_hidden = bool(hidden)
        self.restore_button.setEnabled(bool(hidden))

    def set_runtime_state(
        self,
        *,
        running: bool,
        label: str,
        state: str,
        current_node: str = "",
        run_id: str = "",
        detail: str = "",
    ) -> None:
        self._running = bool(running)
        state_text = str(state or ("running" if running else "idle"))
        finalizing = state_text.startswith("finalizing")
        finalizing_labels = {
            "finalizing": "执行结束，正在收尾",
            "finalizing_succeeded": "执行成功，正在收尾",
            "finalizing_failed": "执行失败，正在收尾",
            "finalizing_cancelled": "已取消，正在收尾",
            "finalizing_stopped": "已停止，正在收尾",
        }
        display_state = finalizing_labels.get(state_text, state_text)
        label_text = str(label or "-")
        run_text = f" run_id={run_id}" if run_id else ""
        self.state_value.setText(f"{label_text}: {display_state}{run_text}")
        if current_node:
            self.node_value.setText(str(current_node))
        elif not running:
            self.node_value.setText("-")
            self.document_value.setText("-")
            self.call_depth_value.setText("0")
        if running and not finalizing and self._started_monotonic is None:
            self._last_elapsed_seconds = 0.0
            self._started_monotonic = time.monotonic()
            self._elapsed_timer.start()
        elif not running or finalizing:
            if self._started_monotonic is not None:
                self._last_elapsed_seconds = max(0.0, time.monotonic() - self._started_monotonic)
            self._elapsed_timer.stop()
            self._started_monotonic = None
        self.pause_button.setEnabled(bool(running and not finalizing and state_text not in {"paused", "stopped", "cancelled", "failed", "completed"}))
        self.resume_button.setEnabled(bool(running and not finalizing and state_text == "paused"))
        self.stop_button.setEnabled(bool(running and not finalizing))
        self.cancel_button.setEnabled(bool(running and not finalizing))
        if detail:
            self.append_event(detail)
        self._refresh_elapsed()

    def handle_runtime_event(self, event: dict[str, Any], label: str = "运行") -> None:
        event_name = str((event or {}).get("event", "") or "")
        node_id = str((event or {}).get("node_id", "") or "")
        run_id = str((event or {}).get("run_id", "") or "")
        state = str((event or {}).get("state", "") or "")
        detail = str((event or {}).get("detail", "") or "")
        if event_name == "run_started":
            self.set_runtime_state(running=True, label=label, state=state or "running", run_id=run_id)
        elif event_name in {"node_enter", "node_wait"}:
            self.set_runtime_state(running=True, label=label, state=state or "running", current_node=node_id, run_id=run_id)
        elif event_name == "subblueprint_call_push":
            child_project = str((event or {}).get("child_project", "") or "")
            depth = int((event or {}).get("depth", 0) or 0) + 1
            self.document_value.setText(child_project or "-")
            self.call_depth_value.setText(str(depth))
            self.set_runtime_state(running=True, label=label, state=state or "running", current_node=node_id, run_id=run_id)
        elif event_name == "subblueprint_nested_stack_event":
            stack_event = str((event or {}).get("stack_event", "") or "")
            child_project = str((event or {}).get("child_project", "") or "")
            parent_project = str((event or {}).get("parent_project", "") or "")
            depth = int((event or {}).get("depth", 0) or 0)
            if stack_event == "push":
                self.document_value.setText(child_project or parent_project or "-")
                self.call_depth_value.setText(str(depth + 1))
            elif stack_event in {"return", "unwind", "pop"}:
                self.document_value.setText(parent_project or "-")
                self.call_depth_value.setText(str(max(0, depth)))
        elif event_name in {"subblueprint_call_return", "subblueprint_call_unwind", "subblueprint_call_interrupt", "subblueprint_call_pop"}:
            parent_project = str((event or {}).get("parent_project", "") or "")
            depth = int((event or {}).get("depth", 0) or 0)
            self.document_value.setText(parent_project or "-")
            self.call_depth_value.setText(str(max(0, depth)))
        elif event_name == "run_finished":
            self.set_runtime_state(running=False, label=label, state=state or "completed", run_id=run_id)
        message = " ".join(part for part in [event_name, node_id, detail] if part)
        if message:
            self.append_event(message)

    def append_event(self, message: str) -> None:
        text = str(message or "").strip()
        if text:
            self.event_log.appendPlainText(text)

    def _refresh_elapsed(self) -> None:
        if self._started_monotonic is None:
            self.elapsed_value.setText(f"{self._last_elapsed_seconds:.1f} s")
            return
        self.elapsed_value.setText(f"{max(0.0, time.monotonic() - self._started_monotonic):.1f} s")

    def _set_always_on_top(self, enabled: bool) -> None:
        flags = self.windowFlags()
        if enabled:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        visible = self.isVisible()
        self.setWindowFlags(flags)
        if visible:
            self.show()
            self.raise_()

    def closeEvent(self, event) -> None:  # noqa: N802
        # Closing the only recovery surface while the editor is hidden would
        # strand the user.  Restore the editor instead of destroying the tool.
        if self._main_window_hidden:
            self.restore_main_requested.emit()
        self.hide()
        event.ignore()
