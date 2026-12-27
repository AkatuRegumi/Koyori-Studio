"""User-owned MCP registry, discovery and read-only test invocation."""
from dataclasses import replace
import json
import os
from pathlib import Path, PureWindowsPath
import time
from uuid import uuid4

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from automation_studio.computer_use_action import WindowRule
from automation_studio.external_computer_use_grant import (
    DEFAULT_NEW_GRANT_POINTER_MODE,
    MAX_MAX_TURNS, MAX_TTL_MINUTES, MIN_MAX_TURNS, MIN_TTL_MINUTES,
    create_external_computer_use_grant, load_active_external_computer_use_grant,
    revoke_external_computer_use_grant, save_external_computer_use_grant,
)
from automation_studio.external_integration import (
    EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE, ExternalInvocationRequest,
)
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost, ExternalCapabilityPolicyRule, ExternalIntegrationHostError,
    ExternalIntegrationWorkerSpec, external_integration_registry_path, parse_standard_mcp_servers_json,
    save_external_integration_registry,
)
from automation_studio.resident_product_process import default_resident_state_dir
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
from automation_studio.services.window_service import WindowService


class _McpOperation(QThread):
    completed = Signal(object, str)

    def __init__(self, parent, operation):
        super().__init__(parent)
        self.operation = operation

    def run(self):
        try:
            self.completed.emit(self.operation(), "")
        except (OSError, RuntimeError, ValueError) as exc:
            self.completed.emit(None, str(exc))


class McpRegistryDialog(QDialog):
    def __init__(self, parent=None, *, path=None):
        super().__init__(parent)
        self.setWindowTitle("MCP 服务器与工具管理")
        self.resize(920, 660)
        self.path = Path(path) if path is not None else external_integration_registry_path()
        self._worker = None
        self._current = -1
        self._load_error = ""
        self._specs = []
        self._other_specs = []
        self._discovered = {}
        try:
            if self.path.exists():
                for spec in BoundedExternalIntegrationHost.from_registry_file(self.path).worker_specs():
                    (self._specs if spec.adapter_id == "mcp_v2_bridge" else self._other_specs).append(spec)
        except (OSError, ValueError) as exc:
            self._load_error = str(exc)

        layout = QVBoxLayout(self)
        panes = QSplitter()
        layout.addWidget(panes)
        server_pane = QWidget()
        left = QVBoxLayout(server_pane)
        self.servers = QListWidget()
        left.addWidget(self.servers)
        for label, handler in (("新增", self.add_server), ("从 mcpServers JSON 导入…", self.import_servers),
                               ("删除", self.remove_server)):
            button = QPushButton(label)
            button.clicked.connect(handler)
            left.addWidget(button)
        panes.addWidget(server_pane)

        self.configuration = QWidget()
        right = QVBoxLayout(self.configuration)
        form = QFormLayout()
        self.provider_id = QLineEdit()
        self.transport = QComboBox()
        self.transport.addItems(["stdio", "streamable_http"])
        self.command, self.args, self.cwd, self.url, self.env_allowlist = (QLineEdit() for _ in range(5))
        for label, widget in (
            ("Provider ID", self.provider_id), ("传输方式", self.transport), ("命令", self.command),
            ("参数（JSON 数组）", self.args), ("工作目录", self.cwd), ("URL", self.url),
            ("继承环境变量（逗号分隔）", self.env_allowlist),
        ):
            form.addRow(label, widget)
        right.addLayout(form)
        self.transport.currentTextChanged.connect(self._update_transport)
        self.discover_button = QPushButton("发现工具 (DISCOVER)")
        self.discover_button.clicked.connect(self.discover)
        right.addWidget(self.discover_button)
        self.tools = QTableWidget(0, 4)
        self.tools.setHorizontalHeaderLabels(["放行", "工具名称", "权限", "描述"])
        self.tools.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.tools.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tools.currentCellChanged.connect(self._show_schema)
        right.addWidget(self.tools)
        self.schema = QPlainTextEdit(readOnly=True)
        self.schema.setPlaceholderText("选中工具查看输入 JSON Schema")
        self.schema.setMaximumHeight(100)
        right.addWidget(self.schema)
        call = QHBoxLayout()
        self.arguments = QLineEdit("{}")
        self.arguments.setPlaceholderText("试调用参数（JSON 对象）")
        self.invoke_button = QPushButton("试调用（仅已放行只读工具）")
        self.invoke_button.clicked.connect(self.invoke_read_only)
        call.addWidget(self.arguments)
        call.addWidget(self.invoke_button)
        right.addLayout(call)
        self.result_view = QPlainTextEdit(readOnly=True)
        self.result_view.setMaximumHeight(130)
        right.addWidget(self.result_view)
        panes.addWidget(self.configuration)
        panes.setSizes([205, 715])
        self.status = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        layout.addWidget(self.status)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.copy_server_config = self.buttons.addButton("复制 Koyori MCP Server 配置", QDialogButtonBox.ButtonRole.ActionRole)
        self.copy_server_config.clicked.connect(self.copy_koyori_config)
        self.external_body_grant = self.buttons.addButton("外部 Agent 身体授权…", QDialogButtonBox.ButtonRole.ActionRole)
        self.external_body_grant.clicked.connect(self.configure_external_computer_use_grant)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.servers.currentRowChanged.connect(self._select_server)
        self._show_servers(0)
        if self._load_error:
            server_pane.setEnabled(False)
            self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
            self.status.setText(f"读取注册表失败 · {self._load_error}")
        else:
            self.status.setText(str(self.path))

    def copy_koyori_config(self):
        from automation_studio.koyori_mcp_gateway import koyori_mcp_server_client_config

        config = koyori_mcp_server_client_config()
        QApplication.clipboard().setText(json.dumps(config, ensure_ascii=False, indent=2))
        self.status.setText("已复制 mcpServers 配置，可粘贴到外部 AI 客户端或由另一台 Koyori 导入。")

    def configure_external_computer_use_grant(self):
        dialog = ExternalComputerUseGrantDialog(self)
        dialog.exec()
        self.status.setText(dialog.grant_status.text())
        dialog.deleteLater()

    def _show_servers(self, selected):
        self.servers.blockSignals(True)
        self.servers.clear()
        self.servers.addItems([spec.provider_id or "新建服务器" for spec in self._specs])
        self.servers.setCurrentRow(selected if selected < len(self._specs) else -1)
        self.servers.blockSignals(False)
        self._load_server(self.servers.currentRow())

    def _load_server(self, row):
        self._current = row
        self.configuration.setEnabled(row >= 0)
        self.tools.setRowCount(0)
        self.schema.clear()
        self.result_view.clear()
        if row >= 0:
            spec = self._specs[row]
            settings = spec.settings
            self.provider_id.setText(spec.provider_id)
            self.transport.setCurrentText(settings.get("transport", "stdio"))
            self.command.setText(settings.get("command", ""))
            self.args.setText(json.dumps(settings.get("args", []), ensure_ascii=False))
            self.cwd.setText(settings.get("cwd", ""))
            self.url.setText(settings.get("url", ""))
            self.env_allowlist.setText(", ".join(spec.env_allowlist))
            self._populate_tools(spec)
        self._update_transport()

    def _update_transport(self):
        stdio = self.transport.currentText() == "stdio"
        for field in (self.command, self.args, self.cwd):
            field.setEnabled(stdio)
        self.url.setEnabled(not stdio)

    def _select_server(self, row):
        if self._remember_server():
            self._load_server(row)
        else:
            self.servers.blockSignals(True)
            self.servers.setCurrentRow(self._current)
            self.servers.blockSignals(False)

    def _remember_server(self):
        if self._current < 0:
            return True
        try:
            old = self._specs[self._current]
            name = self.provider_id.text().strip()
            if any(spec.provider_id == name for spec in self._other_specs +
                   self._specs[:self._current] + self._specs[self._current + 1:]):
                raise ExternalIntegrationHostError(f"服务器 ID 已存在 · {name}")
            entry = ({"command": self.command.text().strip(), "args": json.loads(self.args.text() or "[]"),
                      "cwd": self.cwd.text(), "env": old.settings.get("env", {})}
                     if self.transport.currentText() == "stdio" else {"url": self.url.text().strip()})
            parsed, = parse_standard_mcp_servers_json(json.dumps({"mcpServers": {name: entry}}))
            env = tuple(value.strip() for value in self.env_allowlist.text().split(",") if value.strip())
            defaults = {"args": [], "env": {}, "cwd": ""}
            changed = (old.provider_id != name or old.env_allowlist != env
                       or any(old.settings.get(key, defaults.get(key)) != value for key, value in parsed.settings.items()))
            proposed = replace(old, provider_id=name, endpoint_identity=parsed.endpoint_identity if changed else old.endpoint_identity,
                               settings=parsed.settings if changed else old.settings, env_allowlist=env,
                               capability_policy=() if changed else self._tool_rules(),
                               reuse_read_only_worker=old.reuse_read_only_worker if not changed else False)
            spec = ExternalIntegrationWorkerSpec.from_dict(proposed.to_dict())
            self._specs[self._current] = spec
            self.servers.item(self._current).setText(name)
            if changed:
                self._discovered.pop(old.provider_id, None)
                self._populate_tools(spec)
                self.status.setText("已更新服务器设置。请重新发现并审核该服务器的工具。")
        except (TypeError, ValueError) as exc:
            self.status.setText(str(exc))
            return False
        return True

    def add_server(self):
        if self._remember_server():
            self._specs.append(ExternalIntegrationWorkerSpec(
                "", "mcp_v2_bridge", ("{python}", "{project_root}/integration_workers/mcp_bridge_worker.py"),
            ))
            self._show_servers(len(self._specs) - 1)
            self.provider_id.setFocus()

    def import_servers_json(self, raw_json):
        if not raw_json.strip() or not self._remember_server():
            return False
        try:
            imported = parse_standard_mcp_servers_json(raw_json)
            existing = {spec.provider_id for spec in self._specs + self._other_specs}
            duplicates = existing.intersection(spec.provider_id for spec in imported)
            if duplicates:
                raise ExternalIntegrationHostError("服务器 ID 已存在 · " + ", ".join(sorted(duplicates)))
            self._specs.extend(imported)
            self._show_servers(len(self._specs) - 1)
            self.status.setText(f"已导入 {len(imported)} 个服务器，请发现并审核工具后保存。")
            return True
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return False

    def import_servers(self):
        prompt = QDialog(self)
        prompt.setWindowTitle("导入 mcpServers JSON")
        prompt.resize(580, 380)
        layout = QVBoxLayout(prompt)
        actions = QHBoxLayout()
        paste_button = QPushButton("从剪贴板粘贴")
        file_button = QPushButton("从 JSON 文件读取…")
        actions.addWidget(paste_button)
        actions.addWidget(file_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        editor = QPlainTextEdit()
        editor.setPlaceholderText('直接粘贴 {"mcpServers": {...}} JSON，或点击上方从文件读取…')
        layout.addWidget(editor)
        error_label = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        layout.addWidget(error_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("导入")
        layout.addWidget(buttons)

        def load_file():
            filename, _ = QFileDialog.getOpenFileName(prompt, "导入 MCP 服务器", filter="JSON (*.json)")
            if filename:
                try:
                    editor.setPlainText(Path(filename).read_text(encoding="utf-8-sig"))
                    error_label.clear()
                except OSError as exc:
                    error_label.setText(str(exc))

        def accept_import():
            if self.import_servers_json(editor.toPlainText()):
                prompt.accept()
            else:
                error_label.setText(self.status.text() or "请输入有效的 mcpServers JSON。")

        paste_button.clicked.connect(lambda: editor.setPlainText(QApplication.clipboard().text()))
        file_button.clicked.connect(load_file)
        buttons.accepted.connect(accept_import)
        buttons.rejected.connect(prompt.reject)
        prompt.exec()
        prompt.deleteLater()

    def remove_server(self):
        if self._current >= 0:
            self._discovered.pop(self._specs.pop(self._current).provider_id, None)
            self._show_servers(min(self._current, len(self._specs) - 1))
            self.status.setText("已移除服务器。点击保存后生效。")

    def _populate_tools(self, spec):
        rules = spec.policy_by_external_name()
        discovered = self._discovered.get(spec.provider_id, {})
        self.tools.setRowCount(0)
        for name in sorted(rules.keys() | discovered.keys()):
            rule, descriptor = rules.get(name), discovered.get(name)
            description = descriptor.description if descriptor else rule.description
            schema = descriptor.input_schema if descriptor else rule.input_schema
            row = self.tools.rowCount()
            self.tools.insertRow(row)
            allowed = QCheckBox()
            allowed.setChecked(bool(rule and rule.allow_invoke))
            self.tools.setCellWidget(row, 0, allowed)
            identity = QTableWidgetItem(name)
            identity.setFlags(identity.flags() & ~Qt.ItemFlag.ItemIsEditable)
            identity.setData(Qt.ItemDataRole.UserRole, (rule.capability_id if rule else name, description, schema))
            self.tools.setItem(row, 1, identity)
            level = QComboBox()
            for choice in dict.fromkeys(["OBSERVE", "CONTROLLED_SIDE_EFFECT", rule.side_effect_class if rule else "CONTROLLED_SIDE_EFFECT"]):
                level.addItem(choice)
            level.setCurrentText(rule.side_effect_class if rule else "CONTROLLED_SIDE_EFFECT")
            self.tools.setCellWidget(row, 2, level)
            details = QTableWidgetItem(description)
            details.setFlags(details.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.tools.setItem(row, 3, details)
        self._show_schema(self.tools.currentRow())

    def _tool_rules(self):
        rules = []
        for row in range(self.tools.rowCount()):
            item = self.tools.item(row, 1)
            capability_id, description, schema = item.data(Qt.ItemDataRole.UserRole)
            rules.append(ExternalCapabilityPolicyRule(
                capability_id, item.text(), self.tools.cellWidget(row, 2).currentText(),
                self.tools.cellWidget(row, 0).isChecked(), description, schema,
            ))
        return tuple(rules)

    def _show_schema(self, row, *_args):
        item = self.tools.item(row, 1) if row >= 0 else None
        self.schema.setPlainText(json.dumps(item.data(Qt.ItemDataRole.UserRole)[2], ensure_ascii=False, indent=2) if item else "")

    def _start(self, operation, project_result):
        self.setEnabled(False)
        self._worker = _McpOperation(self, operation)
        self._worker.completed.connect(project_result)
        self._worker.finished.connect(self._operation_finished)
        self._worker.start()

    def _operation_finished(self):
        self._worker.deleteLater()
        self._worker = None
        self.setEnabled(True)

    def discover(self):
        if not self._remember_server() or self._current < 0:
            return
        spec = self._specs[self._current]
        host = BoundedExternalIntegrationHost([spec])
        self.status.setText("正在发现工具…")
        self._start(lambda: host.discover(spec.provider_id, request_id=uuid4().hex, timeout_ms=30000),
                    self._show_discovery)

    def _show_discovery(self, result, error):
        if error or not result.ok:
            self.status.setText(error or f"{result.error_code} · {result.detail}")
            return
        spec = self._specs[self._current]
        self._discovered[spec.provider_id] = {item.external_name: item for item in result.capabilities}
        self._populate_tools(spec)
        self.status.setText(f"发现 {len(result.capabilities)} 个工具。勾选后点击保存以放行。")

    def invoke_read_only(self):
        row = self.tools.currentRow()
        if row < 0 or not self._remember_server():
            self.status.setText("请先选择一项已放行的只读工具。")
            return
        spec = self._specs[self._current]
        if row >= len(spec.capability_policy):
            return
        rule = spec.capability_policy[row]
        if not rule.allow_invoke or rule.side_effect_class != "OBSERVE":
            self.status.setText("试调用仅支持已放行的 OBSERVE 工具。副作用工具须通过蓝图或 Computer Use 授权执行。")
            return
        try:
            arguments = json.loads(self.arguments.text())
            if not isinstance(arguments, dict):
                raise ValueError("调用参数须为 JSON 对象。")
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        host = BoundedExternalIntegrationHost([spec])
        request = ExternalInvocationRequest(uuid4().hex, "", spec.provider_id, rule.capability_id,
                                            EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE, arguments, 30000)
        self.status.setText("正在调用只读工具…")
        self._start(lambda: host.invoke(request), self._show_invocation)

    def _show_invocation(self, result, error):
        self.result_view.setPlainText(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) if result else "")
        self.status.setText(error or result.status)

    def save(self):
        if self._load_error or not self._remember_server():
            return
        try:
            save_external_integration_registry(self.path, [*self._other_specs, *self._specs])
        except (OSError, ValueError) as exc:
            self.status.setText(f"保存失败 · {exc}")
            return
        self.accept()

    def reject(self):
        if self._worker is None:
            super().reject()

    def closeEvent(self, event):
        if self._worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)


class ExternalComputerUseGrantDialog(QDialog):
    """Local user-only authorization dialog for External Computer Use via Koyori MCP."""

    def __init__(self, parent=None, *, state_dir=None, capture=None, windows=None):
        super().__init__(parent)
        self.setWindowTitle("外部 Agent 身体授权（External Computer Use）")
        self.resize(560, 480)
        self.state_dir = Path(state_dir).resolve() if state_dir is not None else default_resident_state_dir()
        self.capture = capture or ScreenMssHeadlessCaptureProvider()
        self.windows = windows or WindowService()

        layout = QVBoxLayout(self)
        self.grant_status = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        layout.addWidget(self.grant_status)

        form = QFormLayout()
        self.scope = QComboBox()
        self.scope.addItem("DESKTOP · 整个桌面", 0)
        form.addRow("感知作用域", self.scope)
        self.use_bound_window = QCheckBox("使用 Koyori Home 当前已绑定的窗口")
        self.any_window = QCheckBox("允许所选范围内的任意可见窗口")
        form.addRow(self.use_bound_window)
        form.addRow(self.any_window)
        self.window_list = QListWidget()
        self.window_list.setMaximumHeight(135)
        form.addRow("窗口白名单", self.window_list)
        self.refresh_button = QPushButton("刷新显示器与窗口")
        self.refresh_button.clicked.connect(self.refresh_targets)
        form.addRow(self.refresh_button)
        self.confirm_real_input = QCheckBox("授权受监督的真实键鼠操作（经唯一 Runner；动键鼠即人工接管）")
        self.coordinate_grid = QCheckBox("截图叠加 0.1~0.9 坐标标尺（推荐，提升点击精度）")
        self.coordinate_grid.setChecked(True)
        form.addRow(self.confirm_real_input)
        form.addRow(self.coordinate_grid)
        self.pointer_mode = QComboBox()
        self.pointer_mode.addItem("直接定位（SetPhysicalCursorPos）", "set_cursor_pos")
        if DEFAULT_NEW_GRANT_POINTER_MODE == "win32_sendinput":
            self.pointer_mode.addItem("SendInput · 虚拟桌面绝对坐标", "win32_sendinput")
            self.pointer_mode.addItem("SendInput · 相对位移", "win32_sendinput_relative")
        self.pointer_mode.setCurrentIndex(self.pointer_mode.findData(DEFAULT_NEW_GRANT_POINTER_MODE))
        form.addRow("指针派发模式", self.pointer_mode)
        if DEFAULT_NEW_GRANT_POINTER_MODE == "win32_sendinput":
            form.addRow(QLabel("Windows 真实输入授权涵盖有界组合按住和相对视角移动。", wordWrap=True))
        self.ttl_minutes = QSpinBox()
        self.ttl_minutes.setRange(MIN_TTL_MINUTES, MAX_TTL_MINUTES)
        self.ttl_minutes.setValue(30)
        self.ttl_minutes.setSuffix(" 分钟")
        self.max_turns = QSpinBox()
        self.max_turns.setRange(MIN_MAX_TURNS, MAX_MAX_TURNS)
        self.max_turns.setValue(60)
        self.max_turns.setSuffix(" 步")
        form.addRow("授权有效期", self.ttl_minutes)
        form.addRow("单会话最大步数", self.max_turns)
        layout.addLayout(form)

        actions = QHBoxLayout()
        self.grant_button = QPushButton("开始 / 更新授权")
        self.grant_button.clicked.connect(self.apply_grant)
        self.revoke_button = QPushButton("立即停止并撤销授权")
        self.revoke_button.clicked.connect(self.revoke_grant)
        self.recovery_button = QPushButton("人工安全恢复…")
        self.recovery_button.clicked.connect(self.open_safety_recovery)
        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.accept)
        actions.addWidget(self.grant_button)
        actions.addWidget(self.revoke_button)
        actions.addWidget(self.recovery_button)
        actions.addStretch(1)
        actions.addWidget(close_button)
        layout.addLayout(actions)

        self.any_window.toggled.connect(self.window_list.setDisabled)
        self.refresh_targets()
        grant = self.refresh_status()
        self._authorized_window_rules = tuple(WindowRule(**item) for item in grant.window_rules) if grant else ()
        if grant is not None:
            self.select_scope(grant.monitor_index)
            self.use_bound_window.setChecked(grant.use_resident_bound_window)
            self.any_window.setChecked(grant.any_visible_window)
            self.confirm_real_input.setChecked(grant.confirmed_real_input)
            self.coordinate_grid.setChecked(grant.coordinate_grid_overlay)
            self.pointer_mode.setCurrentIndex(self.pointer_mode.findData(grant.pointer_mode))
            self.ttl_minutes.setValue(self.remaining_minutes(grant))
            self.max_turns.setValue(grant.max_turns)
            for index in range(self.window_list.count()):
                item = self.window_list.item(index)
                window = item.data(Qt.ItemDataRole.UserRole)
                if any(rule.matches(window) for rule in self._authorized_window_rules):
                    item.setCheckState(Qt.CheckState.Checked)

    def select_scope(self, monitor_index):
        index = self.scope.findData(monitor_index)
        if index < 0:
            self.scope.addItem(f"DISPLAY {monitor_index} · 当前不可用", monitor_index)
            index = self.scope.count() - 1
        self.scope.setCurrentIndex(index)

    def refresh_targets(self):
        selected = self.scope.currentData()
        checked = {
            self.window_list.item(i).data(Qt.ItemDataRole.UserRole).hwnd
            for i in range(self.window_list.count())
            if self.window_list.item(i).checkState() == Qt.CheckState.Checked
        }
        self.scope.clear()
        self.scope.addItem("DESKTOP · 整个桌面", 0)
        self.window_list.clear()
        try:
            for idx, display in enumerate(self.capture.scope_geometry(0)["displays"], 1):
                self.scope.addItem(f"DISPLAY {idx} · {display['region']}", idx)
            self.select_scope(selected)
            for window in self.windows.list_windows():
                if window.process_id == os.getpid() or not window.process_executable or self.windows.is_window_minimized(window.hwnd):
                    continue
                item = QListWidgetItem(f"{window.title} · {PureWindowsPath(window.process_executable).name}")
                item.setData(Qt.ItemDataRole.UserRole, window)
                item.setCheckState(Qt.CheckState.Checked if window.hwnd in checked else Qt.CheckState.Unchecked)
                self.window_list.addItem(item)
        except (OSError, RuntimeError) as exc:
            self.grant_status.setText(f"读取窗口失败 · {exc}")

    @staticmethod
    def remaining_minutes(grant):
        return (grant.expires_at_ms - int(time.time() * 1000) + 59_999) // 60_000

    def refresh_status(self):
        grant, reason = load_active_external_computer_use_grant(self.state_dir)
        if grant is None:
            self.grant_status.setText(f"当前状态：未授权（{reason}）。外部 MCP 无法实时截屏或操作键鼠。")
            self.revoke_button.setEnabled(False)
            return
        remaining_min = max(1, self.remaining_minutes(grant))
        mode = "允许真实键鼠操作" if grant.confirmed_real_input else "仅实时截图观察"
        if grant.confirmed_real_input and "mouse_move_relative" in grant.allowed_actions:
            mode += "（含相对视角移动）"
        self.grant_status.setText(
            f"当前状态：已授权 · {mode} · 剩余约 {remaining_min} 分钟 · 上限 {grant.max_turns} 步"
        )
        self.revoke_button.setEnabled(True)
        return grant

    def apply_grant(self):
        rules = []
        if not self.any_window.isChecked():
            for i in range(self.window_list.count()):
                item = self.window_list.item(i)
                if item.checkState() == Qt.CheckState.Checked:
                    window = item.data(Qt.ItemDataRole.UserRole)
                    rules.append({
                        "process": PureWindowsPath(window.process_executable).name,
                        "title_contains": window.title[:80],
                        "hwnd": window.hwnd,
                        "sensitive": any(rule.sensitive and rule.matches(window)
                                         for rule in self._authorized_window_rules),
                    })
        try:
            grant = create_external_computer_use_grant(
                confirmed_real_input=self.confirm_real_input.isChecked(),
                ttl_minutes=self.ttl_minutes.value(),
                monitor_index=int(self.scope.currentData() or 0),
                window_rules=rules,
                any_visible_window=self.any_window.isChecked(),
                use_resident_bound_window=self.use_bound_window.isChecked(),
                coordinate_grid_overlay=self.coordinate_grid.isChecked(),
                pointer_mode=self.pointer_mode.currentData(),
                max_turns=self.max_turns.value(),
            )
            save_external_computer_use_grant(self.state_dir, grant)
        except (OSError, ValueError) as exc:
            self.grant_status.setText(f"授权失败 · {exc}")
            return
        self.refresh_status()

    def revoke_grant(self):
        revoke_external_computer_use_grant(self.state_dir)
        self.refresh_status()

    def open_safety_recovery(self):
        from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
        from automation_studio.product_run_process_admission import ProductRunProcessAdmission
        from automation_studio.ui_qt.widgets.safety_recovery_dialog import create_canonical_safety_recovery_dialog

        admission = ProductRunProcessAdmission(self.state_dir / "canonical_product_run.admission.lock")
        application = CanonicalApplicationRunService(
            completed_retention=2,
            process_admission=admission,
            journal_path=self.state_dir / "qt_run_journal.json",
        )
        try:
            dialog = create_canonical_safety_recovery_dialog(self, application)
            dialog.exec()
            dialog.deleteLater()
        finally:
            application.close_task_journal()
        self.refresh_status()
