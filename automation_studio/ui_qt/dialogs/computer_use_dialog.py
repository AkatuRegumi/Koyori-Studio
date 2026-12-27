"""Workbench controls over the existing Computer Use and canonical owners."""
from pathlib import Path, PureWindowsPath
from math import hypot
import os
from uuid import uuid4

from PySide6.QtCore import QPointF, QRectF, QSize, QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from automation_studio.computer_use_action import ComputerUsePolicy, WindowRule
from automation_studio.computer_use_brain_loop import ComputerUseBrainLoop
from automation_studio.computer_use_capability_retention import retain_computer_use_blueprint
from automation_studio.external_integration_host import create_default_bounded_external_integration_host
from automation_studio.learned_capability_registry import create_default_learned_capability_registry_repository
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.provider_credentials import DEEPSEEK_PROVIDER
from automation_studio.run_storage_settings import resolve_runs_root
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
from automation_studio.services.window_service import WindowService
from automation_studio.ui_qt.dialogs.mcp_registry_dialog import McpRegistryDialog
from automation_studio.ui_qt.widgets.brain_provider_dialog import BrainProviderDialog


def _confirmation_thumbnail(proposal):
    reader = QImageReader(str(proposal.screenshot_path))
    reader.setScaledSize(reader.size().scaled(QSize(520, 220), Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        return QPixmap()
    left, top, width, height = proposal.observation.region
    sx, sy = image.width() / width, image.height() / height
    painter = QPainter(image)
    try:
        window = proposal.action.window
        if window and window.client_rect:
            x, y, w, h = window.client_rect.to_xywh()
            painter.setPen(QPen(QColor("#35e5ff"), 2))
            painter.drawRect(QRectF((x - left) * sx, (y - top) * sy, w * sx, h * sy))
        points = [QPointF((x - left + .5) * sx, (y - top + .5) * sy) for x, y in proposal.action.points]
        painter.setPen(QPen(QColor("#ff3131"), 2))
        if len(points) == 2:
            start, end = points
            painter.drawLine(start, end)
            delta = end - start
            distance = hypot(delta.x(), delta.y())
            if distance:
                along = delta / distance
                side = QPointF(-along.y(), along.x())
                for sign in (-1, 1):
                    painter.drawLine(end, end - along * 11 + side * (sign * 5))
        for point in points:
            painter.drawLine(point - QPointF(7, 0), point + QPointF(7, 0))
            painter.drawLine(point - QPointF(0, 7), point + QPointF(0, 7))
    finally:
        painter.end()
    return QPixmap.fromImage(image)


class _ComputerUseWorker(QThread):
    failed = Signal(str)

    def __init__(self, parent, loop, before_run=None):
        super().__init__(parent)
        self.loop, self.before_run = loop, before_run

    def run(self):
        try:
            if self.before_run is not None:
                self.before_run()
            self.loop.run()
        except (OSError, RuntimeError, ValueError) as exc:
            self.loop.cancel()
            self.failed.emit(str(exc))


class ComputerUseDialog(QDialog):
    def __init__(self, parent, *, application, provider_host, device_health_service=None):
        super().__init__(parent)
        self.setWindowTitle("Computer Use")
        self.resize(680, 570)
        self.application, self.provider_host = application, provider_host
        self.device_health_service = device_health_service
        self.windows = WindowService()
        self.capture = ScreenMssHeadlessCaptureProvider()
        self.capability_registry = create_default_learned_capability_registry_repository()
        self.loop = self.worker = None
        self._shown_steps = 0
        self._shown_provider_detail = ""
        self._shown_cognition_steps = 0
        self._preview_digest = None
        self._offer_mini_bar = False

        layout = QVBoxLayout(self)
        self.setup = QWidget()
        form = QFormLayout(self.setup)
        self.goal = QLineEdit()
        form.addRow("任务目标", self.goal)
        self.providers = QComboBox()
        self.refresh_providers()
        form.addRow("视觉模型", self.providers)
        self.provider_settings = QPushButton("配置 Provider / 密钥…")
        self.provider_settings.clicked.connect(self.configure_provider)
        form.addRow(self.provider_settings)
        self.scope = QComboBox()
        self.scope.addItem("DESKTOP · 整个桌面", 0)
        self.any_window = QCheckBox("允许所选范围内的任意可见窗口")
        self.window_list = QListWidget()
        self.window_list.setMaximumHeight(125)
        self.refresh = QPushButton("刷新显示器和窗口")
        self.refresh.clicked.connect(self.refresh_targets)
        form.addRow("作用域", self.scope)
        form.addRow(self.any_window)
        form.addRow("窗口白名单", self.window_list)
        form.addRow(self.refresh)
        self.mcp_tools = QListWidget()
        self.mcp_tools.setMaximumHeight(100)
        form.addRow("允许本次任务调用的 MCP 工具", self.mcp_tools)
        self.mcp_settings = QPushButton("配置 MCP 工具…")
        self.mcp_settings.clicked.connect(self.configure_mcp_tools)
        form.addRow(self.mcp_settings)
        self.refresh_mcp_tools()
        self.launch_apps = QCheckBox("允许提议启动计算器或记事本（仅整桌面，每次须批准）")
        form.addRow(self.launch_apps)
        self.launch_apps.setVisible(bool(application.approved_application_ids))
        self.scope.currentIndexChanged.connect(lambda: self.launch_apps.setEnabled(self.scope.currentData() == 0))
        self.inputs = QCheckBox("授权受监督的真实操作（键鼠或已选 MCP 工具）")
        self.cloud = QCheckBox("允许向所选云端 Provider 上传该范围的截图")
        self.coordinate_grid = QCheckBox("给模型截图叠加坐标标尺")
        self.deepseek_thinking = QCheckBox("复杂任务启用深度思考 (thinking)")
        self.collapse_on_run = QCheckBox("运行时收起为悬浮条")
        self.collapse_on_run.setChecked(True)
        self.prefer_retained = QCheckBox("优先 0 Token 能力库检索 (D3)")
        self.prefer_retained.setChecked(True)
        self.prefer_retained.toggled.connect(self.render_session)
        self.escalate_retained_failure = QCheckBox("0 Token 复用失败时升维视觉模型 (D4)")
        form.addRow(self.inputs)
        form.addRow(self.cloud)
        form.addRow(self.coordinate_grid)
        form.addRow(self.deepseek_thinking)
        form.addRow(self.collapse_on_run)
        form.addRow(self.prefer_retained)
        form.addRow(self.escalate_retained_failure)
        layout.addWidget(self.setup)

        controls = QHBoxLayout()
        self.start = QPushButton("开始")
        self.start.clicked.connect(self.start_session)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.clicked.connect(self.cancel_active)
        self.evidence = QPushButton("查看证据目录")
        self.evidence.clicked.connect(self._open_evidence_directory)
        self.export = QPushButton("导出为蓝图并打开")
        self.export.clicked.connect(self.export_blueprint)
        self.retain = QPushButton("收入能力库 (0 Token 复用)")
        self.retain.clicked.connect(self.retain_blueprint)
        self.recovery = QPushButton("人工安全恢复…")
        self.recovery.clicked.connect(
            parent.open_safety_recovery_dialog if parent is not None else self._open_standalone_safety_recovery
        )
        for widget in (self.start, self.cancel_button, self.evidence, self.export, self.retain, self.recovery):
            controls.addWidget(widget)
        layout.addLayout(controls)
        self.status = QLabel(textFormat=Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.reply = QLineEdit()
        self.reply.setPlaceholderText("回答当前问题")
        self.reply.returnPressed.connect(self.send_reply)
        self.send = QPushButton("发送回答")
        self.send.clicked.connect(self.send_reply)
        self.resume_button = QPushButton("继续 / 重试本步")
        self.resume_button.clicked.connect(self.resume_paused)
        self.approve = QPushButton("批准这一次")
        self.approve.clicked.connect(self.approve_once)
        response = QHBoxLayout()
        for widget in (self.reply, self.send, self.approve, self.resume_button):
            response.addWidget(widget)
        layout.addLayout(response)
        self.confirmation_preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.confirmation_preview.hide()
        layout.addWidget(self.confirmation_preview)
        self.trace = QPlainTextEdit(readOnly=True)
        layout.addWidget(QLabel("认知轨迹"))
        self.cognition = QPlainTextEdit(readOnly=True)
        self.cognition.setMaximumHeight(115)
        layout.addWidget(self.cognition)
        layout.addWidget(self.trace)
        self.mini_bar = QWidget(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                                | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.mini_bar.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        mini_layout = QHBoxLayout(self.mini_bar)
        self.mini_status = QLabel("Computer Use · 处理中", textFormat=Qt.TextFormat.PlainText)
        self.mini_status.setWordWrap(True)
        self.mini_status.setFixedWidth(220)
        self.expand_button = QPushButton("展开")
        self.expand_button.clicked.connect(self.expand_mini_bar)
        self.mini_stop_button = QPushButton("停止")
        self.mini_stop_button.clicked.connect(self.cancel_active)
        for widget in (self.mini_status, self.expand_button, self.mini_stop_button):
            mini_layout.addWidget(widget)
        self.destroyed.connect(self.mini_bar.deleteLater)
        self.timer = QTimer(self, interval=150)
        self.timer.timeout.connect(self.render_session)
        self.any_window.toggled.connect(self.window_list.setDisabled)
        self.providers.currentIndexChanged.connect(self.reset_cloud_consent)
        self.scope.currentIndexChanged.connect(self.reset_cloud_consent)
        self.reset_cloud_consent()
        self.refresh_targets()
        self.render_session()

    def reset_cloud_consent(self):
        identity = self.providers.currentData()
        self.cloud.setVisible(bool(identity and self.provider_host.resolve(*identity).network_scope == "OFFICIAL_HTTPS"))
        self.cloud.setChecked(False)
        self.deepseek_thinking.setVisible(bool(identity and identity[0] == DEEPSEEK_PROVIDER))

    def refresh_providers(self, selected=None):
        self.providers.clear()
        for row in self.provider_host.diagnostics()["registered_identities"]:
            identity = (row["provider_id"], row["model_id"])
            if "IMAGE_FRAME" in row["supported_sensory_kinds"]:
                self.providers.addItem(" / ".join(identity), identity)
                if identity == selected:
                    self.providers.setCurrentIndex(self.providers.count() - 1)

    def configure_provider(self):
        identity = self.providers.currentData()
        dialog = BrainProviderDialog(self.provider_host, identity, self, sensory_kind="IMAGE_FRAME")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            identity = dialog.identity()
        dialog.deleteLater()
        self.refresh_providers(identity)
        self.render_session()

    def refresh_mcp_tools(self):
        self.external_integration_host = create_default_bounded_external_integration_host()
        self.mcp_tools.clear()
        for provider in self.external_integration_host.provider_policy_catalog()["providers"]:
            if provider["adapter_id"] != "mcp_v2_bridge":
                continue
            for rule in provider["capabilities"]:
                if rule["allow_invoke"]:
                    pair = provider["provider_id"], rule["capability_id"]
                    item = QListWidgetItem(f"{' / '.join(pair)} · {rule['side_effect_class']}")
                    item.setData(Qt.ItemDataRole.UserRole, pair)
                    item.setCheckState(Qt.CheckState.Unchecked)
                    self.mcp_tools.addItem(item)

    def configure_mcp_tools(self):
        dialog = McpRegistryDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.refresh_mcp_tools()
        dialog.deleteLater()

    def export_blueprint(self):
        try:
            path = self.loop.export_verified_blueprint()
            parent = self.parentWidget()
            if parent is None:
                from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController

                KoyoriDesktopShellController(project_root=Path(__file__).resolve().parents[3]).launch_blueprint_studio(path)
                self.accept()
            elif parent.load_project(path) is not None:
                self.hide()
        except (RuntimeError, ValueError, OSError) as exc:
            self.status.setText(str(exc))

    def _open_evidence_directory(self):
        path = self.loop.output_dir
        parent = self.parentWidget()
        if parent is not None:
            parent._open_local_path_for_resource_surface(path)
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            self.status.setText(f"无法打开证据目录 · {path}")

    def _open_standalone_safety_recovery(self):
        from automation_studio.ui_qt.widgets.safety_recovery_dialog import create_canonical_safety_recovery_dialog

        dialog = create_canonical_safety_recovery_dialog(self, self.application)
        dialog.exec()
        dialog.deleteLater()
        self.render_session()

    def refresh_targets(self):
        selected = self.scope.currentData()
        checked = {self.window_list.item(i).data(Qt.ItemDataRole.UserRole).hwnd
                   for i in range(self.window_list.count()) if self.window_list.item(i).checkState() == Qt.CheckState.Checked}
        self.scope.clear()
        self.scope.addItem("DESKTOP · 整个桌面", 0)
        self.window_list.clear()
        try:
            displays = self.capture.scope_geometry(0)["displays"]
            for i, display in enumerate(displays, 1):
                self.scope.addItem(f"DISPLAY {i} · {display['region']}", i)
            self.scope.setCurrentIndex(max(0, self.scope.findData(selected)))
            for window in self.windows.list_windows():
                if window.process_id == os.getpid() or not window.process_executable or self.windows.is_window_minimized(window.hwnd):
                    continue
                item = QListWidgetItem(f"{window.title} · {PureWindowsPath(window.process_executable).name}")
                item.setData(Qt.ItemDataRole.UserRole, window)
                item.setCheckState(Qt.CheckState.Checked if window.hwnd in checked else Qt.CheckState.Unchecked)
                self.window_list.addItem(item)
        except (OSError, RuntimeError) as exc:
            self.status.setText(str(exc))

    def retain_blueprint(self):
        if self.loop is None or self.worker is not None or not self.loop.can_retain():
            return
        review = QDialog(self)
        review.setWindowTitle("收入能力库")
        layout = QFormLayout(review)
        goal = self.loop.session.goal_summary
        name = QLineEdit(goal)
        tags = QLineEdit()
        tags.setPlaceholderText("可用逗号添加其他完整触发词")
        layout.addRow("原任务", QLabel(goal, textFormat=Qt.TextFormat.PlainText, wordWrap=True))
        layout.addRow("能力名称", name)
        layout.addRow("触发词", tags)
        confirm = QPushButton("确认收入能力库")
        confirm.clicked.connect(review.accept)
        cancel = QPushButton("取消")
        cancel.clicked.connect(review.reject)
        layout.addRow(cancel, confirm)
        if not review.exec():
            return
        try:
            manifest = retain_computer_use_blueprint(
                self.loop, confirmed=True, display_name=name.text(),
                semantic_tags=tags.text().replace("，", ",").split(","), registry=self.capability_registry,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.setText(str(exc))
        else:
            self.status.setText(f"已收入能力库 · {manifest.capability_id} · {manifest.revision}")

    def start_session(self):
        identity = self.providers.currentData()
        local_reuse = self.prefer_retained.isChecked() and self.capability_registry.path.is_file()
        if (not identity and not local_reuse) or not self.goal.text().strip() or not self.inputs.isChecked():
            self.status.setText("填写目标、选择可用能力或视觉模型，并授权真实操作后开始。")
            return
        spec = self.provider_host.resolve(*identity) if identity else None
        cloud_blocked = spec is not None and spec.network_scope == "OFFICIAL_HTTPS" and not self.cloud.isChecked()
        if cloud_blocked and not local_reuse:
            self.status.setText("请先确认向云端上传所选范围的截图。")
            return
        rules = []
        for index in range(self.window_list.count()):
            item = self.window_list.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                window = item.data(Qt.ItemDataRole.UserRole)
                rules.append(WindowRule(PureWindowsPath(window.process_executable).name, hwnd=window.hwnd))
        try:
            tools = tuple(tuple(item.data(Qt.ItemDataRole.UserRole)) for index in range(self.mcp_tools.count())
                          if (item := self.mcp_tools.item(index)).checkState() == Qt.CheckState.Checked)
            policy = ComputerUsePolicy(tuple(rules), monitor_index=self.scope.currentData(),
                any_visible_window=self.any_window.isChecked(), confirmed_real_input=True,
                coordinate_grid_overlay=self.coordinate_grid.isChecked(),
                deepseek_thinking=bool(spec and spec.provider_id == DEEPSEEK_PROVIDER and self.deepseek_thinking.isChecked()),
                approved_external_capabilities=tools,
                approved_application_ids=self.application.approved_application_ids
                if self.launch_apps.isChecked() and self.scope.currentData() == 0 else ())
            self.loop = ComputerUseBrainLoop(goal=self.goal.text().strip(), policy=policy,
                 provider_spec=None if cloud_blocked else spec,
                output_dir=resolve_runs_root() / f"b3_{uuid4().hex[:12]}", cloud_consent=self.cloud.isChecked(),
                application=self.application, provider_host=self.provider_host, capture=self.capture, windows=self.windows,
                 device_health_service=self.device_health_service, activity_factory=Player1PhysicalActivityService,
                 external_integration_host=self.external_integration_host,
                 prefer_retained=self.prefer_retained.isChecked(),
                 escalate_retained_failure=self.escalate_retained_failure.isChecked(),
                 capability_registry=self.capability_registry)
        except (ValueError, OSError) as exc:
            self.status.setText(f"请检查任务、窗口白名单或 MCP 工具。{exc}")
            return
        self._shown_steps = 0
        self._shown_provider_detail = ""
        self._shown_cognition_steps = 0
        self._offer_mini_bar = self.collapse_on_run.isChecked()
        self.trace.clear()
        self.cognition.clear()
        self.advance()

    def advance(self, before_run=None):
        self.worker = _ComputerUseWorker(self, self.loop, before_run)
        self.worker.failed.connect(self.show_error)
        self.worker.finished.connect(self.worker_finished)
        self.timer.start()
        self.render_session()
        self.worker.start()

    def show_error(self, message):
        self.trace.appendPlainText(message)

    def worker_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.timer.stop()
        self.render_session()

    def cancel_active(self):
        if self.loop is None or (self.worker is None and self.loop.session.status != "PAUSED"):
            return False
        self.loop.cancel()
        self.render_session()
        return True

    def awaiting_reply(self):
        return self.loop.interaction.snapshot()["pending_user_query"] if self.loop and self.loop.session.status == "PAUSED" else {}

    def resume_paused(self):
        if self.worker is None and self.loop and self.loop.session.status == "PAUSED" and not (
            self.awaiting_reply() or self.loop.pending
        ):
            self.advance(self.loop.resume_paused)

    def expand_mini_bar(self):
        self._offer_mini_bar = False
        self.mini_bar.hide()
        self.show()

    def _render_mini_bar(self, automatic):
        if self._offer_mini_bar and automatic:
            takeover = self.loop.policy.confirmed_real_input and self.loop.activity_factory is not None
            self.expand_button.setVisible(not takeover)
            self.mini_stop_button.setVisible(not takeover)
            if takeover:
                self.mini_status.setText("Computer Use · 运行中 · 动键鼠可随时接管停止")
            elif self.loop.results:
                row = self.loop.results[-1]
                recent = row.get("error_code") or row.get("status") or ("成功" if row["ok"] else "失败")
                self.mini_status.setText(f"{row['action_kind']} · {recent}"[:100])
            else:
                self.mini_status.setText("Computer Use · 处理中")
            if not self.mini_bar.isVisible():
                bounds = self.screen().availableGeometry()
                self.mini_bar.adjustSize()
                self.mini_bar.move(bounds.right() - self.mini_bar.width() - 11, bounds.top() + 12)
                self.hide()
                self.mini_bar.show()
        elif self.mini_bar.isVisible():
            self.mini_bar.hide()
            self.show()

    def send_reply(self):
        event = self.awaiting_reply()
        answer = self.reply.text().strip()
        if self.worker is None and event and answer:
            self.reply.clear()
            self.advance(lambda: self.loop.submit_user_reply(session_id=event["session_id"], work_ref=event["work_ref"],
                                                             event_id=event["event_id"], reply_text=answer))

    def approve_once(self):
        if self.worker is None and self.loop is not None and self.loop.pending is not None:
            digest = self.loop.pending.digest
            foreground = self.windows.foreground_window()
            approval_windows = {int(self.winId())}
            if (parent := self.parentWidget()) is not None:
                approval_windows.add(int(parent.winId()))
            approval_hwnd = foreground.hwnd if foreground and foreground.hwnd in approval_windows else 0
            self.advance(lambda: self.loop.confirm(digest, approval_window_hwnd=approval_hwnd))

    def render_session(self):
        query = self.awaiting_reply()
        proposal = self.loop.pending if self.loop else None
        paused = self.loop is not None and self.loop.session.status == "PAUSED"
        active = self.worker is not None or paused
        self.setup.setEnabled(not active)
        self.start.setEnabled(not active and (self.providers.count() > 0
            or (self.prefer_retained.isChecked() and self.capability_registry.path.is_file())))
        self.cancel_button.setEnabled(active)
        self.evidence.setEnabled(self.loop is not None)
        self.export.setEnabled(not active and self.loop is not None and self.loop.can_export())
        self.retain.setEnabled(not active and self.loop is not None and self.loop.can_retain())
        self.recovery.setVisible(self.application.application_safety_snapshot()["quarantined"])
        for widget in (self.reply, self.send):
            widget.setVisible(bool(query) and self.worker is None)
        confirming = proposal is not None and self.worker is None
        self.approve.setVisible(confirming)
        self.resume_button.setVisible(paused and self.loop.spec is not None
                                      and self.worker is None and not (query or proposal))
        self.resume_button.setText("切入视觉模型 (D4)" if paused and self.loop.paused_after_retained_failure
                                   else "继续 / 重试本步")
        if confirming and self._preview_digest != proposal.digest:
            thumbnail = _confirmation_thumbnail(proposal)
            self.confirmation_preview.setPixmap(thumbnail)
            self.confirmation_preview.setVisible(not thumbnail.isNull())
            self._preview_digest = proposal.digest
        elif not confirming and self._preview_digest is not None:
            self.confirmation_preview.clear()
            self.confirmation_preview.hide()
            self._preview_digest = None
        if not self.loop:
            return
        for message in self.loop.cognition_trace[self._shown_cognition_steps:]:
            self.cognition.appendPlainText(message)
        self._shown_cognition_steps = len(self.loop.cognition_trace)
        rows = self.loop.results[self._shown_steps:]
        self._shown_steps += len(rows)
        for row in rows:
            self.trace.appendPlainText(f"{row['action_kind']} · {row.get('run_id') or '—'} · "
                f"{row['error_code'] or row.get('status', '')} · 输入净空 {row.get('ownership_clean', '—')}")
        detail = getattr(self.loop, "last_provider_detail", "")
        if detail and detail != self._shown_provider_detail:
            self._shown_provider_detail = detail
            self.trace.appendPlainText(f"provider_detail · {detail}")
        if self.worker is not None:
            self.status.setText("正在取消…" if self.loop.session.status == "CANCELLED" else "处理中…")
        elif proposal:
            window = proposal.action.window
            target = f"{window.title} · {PureWindowsPath(window.process_executable).name}" if window else "—"
            self.status.setText(f"待确认 · {target} · {proposal.action.kind} {proposal.action.params}\n{proposal.digest}")
        elif query:
            self.status.setText(query["text"])
        else:
            self.status.setText(f"{self.loop.session.status} · {self.loop.last_message}")
        self._render_mini_bar(self.worker is not None and self.loop.session.status == "RUNNING" and not (query or proposal))

    def reject(self):
        if not self.cancel_active():
            super().reject()
