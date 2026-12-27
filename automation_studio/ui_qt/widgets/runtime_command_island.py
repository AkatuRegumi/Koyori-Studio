from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton

from automation_studio.ui_qt.global_hotkeys import runtime_hotkey_binding_status


RUNTIME_COMMAND_ISLAND_CONTRACT = "runtime_command_island_v0_1"
RUNTIME_ISLAND_COLLISION_AVOIDANCE_CONTRACT = "runtime_island_collision_avoidance_v0_1"
RUNTIME_ISLAND_DEFERRED_REFLOW_CONTRACT = "runtime_island_deferred_reflow_v0_1"
COMPACT_RUNTIME_HUD_CONTRACT = "compact_runtime_hud_v0_1"


class RuntimeCommandIsland(QFrame):
    """One-line Runtime HUD layered over the full-size blueprint canvas.

    V4.34.5 keeps the existing Runtime Command Island signal surface but turns
    it into a compact live HUD: state, elapsed time, current node, primary
    controls, task details and global-hotkey discovery all stay on one row.
    Runner and RuntimePlan ownership remain in MainWindow/runtime worker.
    """

    layout_changed = Signal()
    run_requested = Signal()
    vision_run_requested = Signal()
    self_check_requested = Signal()
    stop_requested = Signal()
    cancel_requested = Signal()
    pause_requested = Signal()
    resume_requested = Signal()
    monitor_requested = Signal()
    hotkey_config_requested = Signal()
    target_preview_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("RuntimeCommandIsland")
        self.setFrameShape(QFrame.StyledPanel)
        self.setProperty("contract", COMPACT_RUNTIME_HUD_CONTRACT)
        self._running = False
        self._paused = False
        self._state = "idle"
        self._label = "-"
        self._current_node = ""
        self._compact = False
        self._layout_refresh_pending = False
        self._started_monotonic: float | None = None
        self._last_elapsed_seconds = 0.0
        self._hotkey_status: dict[str, Any] = {}
        self._live_test_enabled = False

        self.status_label = QLabel("● 空闲", self)
        self.status_label.setObjectName("RuntimeIslandStatus")
        self.elapsed_label = QLabel("", self)
        self.elapsed_label.setObjectName("RuntimeHudElapsed")
        self.elapsed_label.setVisible(False)
        self.node_label = QLabel("", self)
        self.node_label.setObjectName("RuntimeIslandNode")
        self.node_label.setVisible(False)

        self.run_button = QToolButton(self)
        self.run_button.setObjectName("RuntimeIslandRunButton")
        self.run_button.setPopupMode(QToolButton.MenuButtonPopup)
        self.run_action = QAction("▶ 运行", self)
        self.run_action.triggered.connect(lambda _checked=False: self.run_requested.emit())
        self.run_button.setDefaultAction(self.run_action)
        menu = QMenu(self.run_button)
        self._add_menu_action(menu, "正式运行当前蓝图", self.run_requested)
        self._add_menu_action(menu, "识别调试运行", self.vision_run_requested)
        self._add_menu_action(menu, "后台自检", self.self_check_requested)
        menu.addSeparator()
        self._add_menu_action(menu, "打开独立运行监视器", self.monitor_requested)
        self.run_button.setMenu(menu)

        self.live_test_toggle = QToolButton(self)
        self.live_test_toggle.setObjectName("RuntimeHudLiveTestToggle")
        self.live_test_toggle.setCheckable(True)
        self.live_test_toggle.setChecked(False)
        self.live_test_toggle.setText("输入实测：关闭")
        self.live_test_toggle.setToolTip(
            "这里只控制真实鼠标/键盘输入，不控制真实截图或 GPU 识别。\n"
            "关闭：主运行仍可按 CaptureTransport 资源执行真实只读截图/识别，但绝不派发真实输入。\n"
            "开启：本进程会话授予一次本机实控许可；后续低风险常规动作不重复确认。"
            "目标、动作、后端、有限预算、目标新鲜度和终态释放仍由正式资源与运行时守卫决定。"
        )
        self.live_test_toggle.toggled.connect(self._on_live_test_toggled)
        self.target_preview_button = QToolButton(self)
        self.target_preview_button.setText("目标预览")
        self.target_preview_button.setVisible(False)
        self.target_preview_button.clicked.connect(lambda: self.target_preview_requested.emit())
        self._target_preview_title = ""

        self.pause_button = QPushButton("暂停", self)
        self.pause_button.setObjectName("RuntimeHudPauseButton")
        self.pause_button.clicked.connect(lambda _checked=False: self.pause_requested.emit())
        self.resume_button = QPushButton("继续", self)
        self.resume_button.setObjectName("RuntimeHudResumeButton")
        self.resume_button.clicked.connect(lambda _checked=False: self.resume_requested.emit())
        self.stop_button = QPushButton("停止", self)
        self.stop_button.setObjectName("RuntimeHudStopButton")
        self.stop_button.clicked.connect(lambda _checked=False: self.stop_requested.emit())
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setObjectName("RuntimeHudCancelButton")
        self.cancel_button.clicked.connect(lambda _checked=False: self.cancel_requested.emit())

        self.tasks_button = QToolButton(self)
        self.tasks_button.setObjectName("RuntimeIslandTasksButton")
        self.tasks_button.setText("0 活动任务")
        self.tasks_button.setPopupMode(QToolButton.InstantPopup)
        self._tasks_menu = QMenu(self.tasks_button)
        self.tasks_button.setMenu(self._tasks_menu)
        self._tasks_menu.aboutToShow.connect(self._refresh_tasks_menu)

        self.hotkey_button = QToolButton(self)
        self.hotkey_button.setObjectName("RuntimeHudHotkeyButton")
        self.hotkey_button.setText("⌨")
        self.hotkey_button.setToolTip("全局运行热键")
        self.hotkey_button.setPopupMode(QToolButton.InstantPopup)
        self._hotkey_menu = QMenu(self.hotkey_button)
        self.hotkey_button.setMenu(self._hotkey_menu)
        self._hotkey_menu.aboutToShow.connect(self._refresh_hotkey_menu)

        root = QHBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(6)
        root.addWidget(self.status_label, 0)
        root.addWidget(self.elapsed_label, 0)
        root.addWidget(self.node_label, 1)
        root.addWidget(self.live_test_toggle, 0)
        root.addWidget(self.target_preview_button, 0)
        root.addWidget(self.run_button, 0)
        root.addWidget(self.pause_button, 0)
        root.addWidget(self.resume_button, 0)
        root.addWidget(self.stop_button, 0)
        root.addWidget(self.cancel_button, 0)
        root.addWidget(self.tasks_button, 0)
        root.addWidget(self.hotkey_button, 0)

        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(250)
        self._elapsed_timer.timeout.connect(self._refresh_elapsed)
        self.set_runtime_state(running=False, label="-", state="idle")

    def _schedule_layout_refresh(self) -> None:
        if self._layout_refresh_pending:
            return
        self._layout_refresh_pending = True

        def _emit() -> None:
            self._layout_refresh_pending = False
            self.updateGeometry()
            self.adjustSize()
            self.layout_changed.emit()

        QTimer.singleShot(0, _emit)

    def set_compact(self, compact: bool) -> None:
        """Switch to a collision-safe condensed HUD without removing actions."""
        compact = bool(compact)
        if self._compact == compact:
            return
        self._compact = compact
        self.setProperty("compact", compact)
        self.style().unpolish(self)
        self.style().polish(self)
        self._refresh_visible_labels()
        self._schedule_layout_refresh()

    def is_compact(self) -> bool:
        return self._compact

    def set_hotkey_status(self, snapshot: dict[str, Any] | None) -> None:
        self._hotkey_status = dict(snapshot or {})
        system_count = int(self._hotkey_status.get("system_wide_count", 0) or 0)
        fallback_count = int(self._hotkey_status.get("application_fallback_count", 0) or 0)
        if system_count:
            summary = f"系统全局热键：{system_count} 个"
        elif fallback_count:
            summary = f"应用内热键：{fallback_count} 个"
        else:
            summary = "全局热键未注册"
        host_integrity = self._hotkey_status.get("host_process_integrity", {})
        host_integrity = dict(host_integrity) if isinstance(host_integrity, dict) else {}
        if bool(host_integrity.get("probe_ok", False)):
            level = str(host_integrity.get("integrity_name", "unknown") or "unknown")
            privilege = "管理员/高完整性" if bool(host_integrity.get("elevated", False)) else "普通权限"
            summary += f" · Koyori={privilege} ({level})"
        reason = self._hotkey_status.get("system_run_safety", {}).get("reason", "")
        self.hotkey_button.setToolTip(summary + ("\n" + reason if reason else ""))
        self._schedule_layout_refresh()

    def _refresh_visible_labels(self) -> None:
        state_labels = {
            "idle": "空闲",
            "queued": "排队",
            "running": "运行中",
            "paused": "暂停",
            "stopping": "停止中",
            "cancel_requested": "取消中",
            "finalizing": "执行结束，正在收尾",
            "finalizing_succeeded": "执行成功，正在收尾",
            "finalizing_failed": "执行失败，正在收尾",
            "finalizing_cancelled": "已取消，正在收尾",
            "finalizing_stopped": "已停止，正在收尾",
            "succeeded": "已完成",
            "completed": "已完成",
            "failed": "失败",
            "timeout": "超时",
            "cancelled": "已取消",
            "stopped": "已停止",
        }
        finalizing = self._state.startswith("finalizing")
        state_text = state_labels.get(self._state, self._state)
        self.setProperty("runtimeState", self._state)
        self.status_label.setProperty("runtimeState", self._state)
        self.status_label.setText("●" if self._compact else f"● {state_text}")
        self.status_label.setToolTip(f"状态：{state_text}；任务：{self._label}")
        self.run_action.setText("▶" if self._compact else "▶ 运行")
        self.tasks_button.setText(
            ("1" if self._running else "0")
            if self._compact
            else ("1 活动任务" if self._running else "0 活动任务")
        )
        self.tasks_button.setToolTip("活动任务与完整运行控制")
        node_text = self._current_node or "-"
        self.node_label.setText(f"节点 {node_text}")
        self.node_label.setToolTip(f"任务：{self._label}\n当前节点：{node_text}")
        self.node_label.setVisible(bool(not self._compact and (self._running or self._current_node)))
        button = self.target_preview_button
        button.setText(button.fontMetrics().elidedText(
            self._target_preview_title or "目标预览", Qt.ElideRight, 90 if self._compact else 180))
        self.cancel_button.setVisible(bool(self._running and not finalizing and not self._compact))
        self._refresh_elapsed()

    def set_runtime_state(
        self,
        *,
        running: bool,
        label: str,
        state: str,
        current_node: str | None = None,
    ) -> None:
        was_running = self._running
        self._running = bool(running)
        self._state = str(state or ("running" if running else "idle"))
        finalizing = self._state.startswith("finalizing")
        self._label = str(label or "-")
        if current_node is not None:
            self._current_node = str(current_node or "")
        self._paused = self._state == "paused"

        if self._running and not finalizing and not was_running:
            self._last_elapsed_seconds = 0.0
            self._started_monotonic = time.monotonic()
            self._elapsed_timer.start()
        elif (not self._running or finalizing) and was_running:
            if self._started_monotonic is not None:
                self._last_elapsed_seconds = max(0.0, time.monotonic() - self._started_monotonic)
            self._started_monotonic = None
            self._elapsed_timer.stop()
        elif not self._running and self._state == "idle" and self._label == "-":
            self._last_elapsed_seconds = 0.0
            self._started_monotonic = None
            self._elapsed_timer.stop()

        self.run_button.setEnabled(not self._running)
        self.live_test_toggle.setEnabled(not self._running)
        self.pause_button.setVisible(self._running and not finalizing and not self._paused)
        self.resume_button.setVisible(self._running and not finalizing and self._paused)
        self.stop_button.setVisible(self._running and not finalizing)
        self._refresh_visible_labels()
        self._schedule_layout_refresh()

    def _on_live_test_toggled(self, checked: bool) -> None:
        self._live_test_enabled = bool(checked)
        self.live_test_toggle.setText("输入实测：开启" if checked else "输入实测：关闭")
        self.live_test_toggle.setProperty("liveTestEnabled", bool(checked))
        self.live_test_toggle.style().unpolish(self.live_test_toggle)
        self.live_test_toggle.style().polish(self.live_test_toggle)
        self.target_preview_button.setVisible(checked)
        self._schedule_layout_refresh()

    def set_target_preview(self, label: str, detail: str) -> None:
        self._target_preview_title = label
        self.target_preview_button.setToolTip(detail)
        self._refresh_visible_labels()
        self._schedule_layout_refresh()

    def live_test_enabled(self) -> bool:
        """Return the current process-session real-input admission state.

        Real capture and read-only recognition are controlled by Saved Blueprint
        CaptureTransport resources and do not require this toggle.
        """
        return bool(self._live_test_enabled)

    def set_live_test_enabled(self, enabled: bool) -> None:
        """Set the session-only live-test state without persisting it."""
        self.live_test_toggle.setChecked(bool(enabled))

    def handle_runtime_event(self, event: dict, *, label: str = "运行") -> None:
        event_name = str(event.get("event") or "")
        state = str(event.get("state") or "")
        node_id = str(event.get("node_id") or "")
        if event_name == "run_started":
            self.set_runtime_state(running=True, label=label, state=state or "running", current_node="")
        elif event_name in {"node_enter", "node_wait", "state_transition", "state_assert"}:
            self.set_runtime_state(
                running=True,
                label=label,
                state=state or self._state or "running",
                current_node=node_id,
            )
        elif event_name == "run_finished":
            self.set_runtime_state(
                running=False,
                label=label,
                state=state or "completed",
                current_node=node_id,
            )

    @staticmethod
    def _add_menu_action(menu: QMenu, text: str, signal) -> QAction:
        action = menu.addAction(text)
        action.triggered.connect(lambda _checked=False, target=signal: target.emit())
        return action

    @staticmethod
    def _format_elapsed(seconds: float) -> str:
        seconds = max(0, int(seconds))
        minutes, second = divmod(seconds, 60)
        hours, minute = divmod(minutes, 60)
        if hours:
            return f"{hours:d}:{minute:02d}:{second:02d}"
        return f"{minute:02d}:{second:02d}"

    def _refresh_elapsed(self) -> None:
        if self._started_monotonic is None:
            elapsed = self._last_elapsed_seconds
        else:
            elapsed = max(0.0, time.monotonic() - self._started_monotonic)
        self.elapsed_label.setText(self._format_elapsed(elapsed))
        self.elapsed_label.setToolTip(f"本次运行已持续 {elapsed:.1f} 秒")
        self.elapsed_label.setVisible(bool(self._running or elapsed > 0.0))

    def _refresh_tasks_menu(self) -> None:
        self._tasks_menu.clear()
        title = self._tasks_menu.addAction(f"状态：{self._state}")
        title.setEnabled(False)
        label = self._tasks_menu.addAction(f"任务：{self._label}")
        label.setEnabled(False)
        node = self._tasks_menu.addAction(f"当前节点：{self._current_node or '-'}")
        node.setEnabled(False)
        elapsed = self._tasks_menu.addAction(f"已运行：{self.elapsed_label.text() or '00:00'}")
        elapsed.setEnabled(False)
        self._tasks_menu.addSeparator()
        if self._running:
            if self._paused:
                self._add_menu_action(self._tasks_menu, "继续", self.resume_requested)
            else:
                self._add_menu_action(self._tasks_menu, "暂停", self.pause_requested)
            self._add_menu_action(self._tasks_menu, "停止", self.stop_requested)
            self._add_menu_action(self._tasks_menu, "取消", self.cancel_requested)
            self._tasks_menu.addSeparator()
        self._add_menu_action(self._tasks_menu, "打开独立运行监视器", self.monitor_requested)

    def _refresh_hotkey_menu(self) -> None:
        self._hotkey_menu.clear()
        rows = self._hotkey_status.get("bindings", [])
        prefer_system_wide = bool(self._hotkey_status.get("prefer_system_wide", True))
        mode = "Windows 系统全局" if prefer_system_wide else "仅 Automation Studio 应用内"
        header = self._hotkey_menu.addAction(f"设置：{mode}")
        header.setEnabled(False)
        host_integrity = self._hotkey_status.get("host_process_integrity", {})
        host_integrity = dict(host_integrity) if isinstance(host_integrity, dict) else {}
        if bool(host_integrity.get("probe_ok", False)):
            level = str(host_integrity.get("integrity_name", "unknown") or "unknown")
            privilege = "管理员 / 高完整性" if bool(host_integrity.get("elevated", False)) else "普通权限"
            host_item = self._hotkey_menu.addAction(f"Koyori 权限：{privilege} ({level})")
            host_item.setEnabled(False)
        elif bool(host_integrity.get("supported", False)):
            host_item = self._hotkey_menu.addAction("Koyori 权限：无法读取")
            host_item.setEnabled(False)
        self._hotkey_menu.addSeparator()
        if not isinstance(rows, list) or not rows:
            item = self._hotkey_menu.addAction("运行热键尚未注册")
            item.setEnabled(False)
        else:
            for row in rows:
                item = self._hotkey_menu.addAction(runtime_hotkey_binding_status(row))
                item.setEnabled(False)
        reason = self._hotkey_status.get("system_run_safety", {}).get("reason", "")
        if reason:
            item = self._hotkey_menu.addAction(reason)
            item.setEnabled(False)
        if self._hotkey_status.get("release_errors"):
            item = self._hotkey_menu.addAction("旧注册释放失败：" + str(self._hotkey_status["release_errors"]))
            item.setEnabled(False)
        self._hotkey_menu.addSeparator()
        self._add_menu_action(self._hotkey_menu, "配置运行热键…", self.hotkey_config_requested)
