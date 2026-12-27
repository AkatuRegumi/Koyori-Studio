"""Small credential/selection dialog over the existing bounded Provider Host."""
import json
from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QComboBox,
    QLineEdit, QLabel, QPushButton, QHBoxLayout, QDialogButtonBox, QPlainTextEdit)


def model_availability_label(host, provider_id, model_id):
    state = next((row["state"] for row in host.diagnostics().get("model_availability", [])
        if row["provider_id"] == provider_id and row["model_id"] == model_id), "REGISTERED_UNVERIFIED")
    return {"REGISTERED_UNVERIFIED": "已注册但未验证", "API_AVAILABLE": "API /models 返回可用",
        "API_UNAVAILABLE": "API /models 返回不可用"}[state]


class _ConnectionWorker(QObject):
    finished = Signal(object)

    def __init__(self, host, identity):
        super().__init__()
        self.host, self.identity = host, identity

    @Slot()
    def run(self):
        try:
            result = self.host.test_provider_connection(*self.identity)
        except Exception as exc:
            result = {"ok": False, "error_code": str(exc)}
        self.finished.emit(result)


class BrainProviderDialog(QDialog):
    def __init__(self, host, identity=None, parent=None, *, sensory_kind=None):
        super().__init__(parent)
        self.setWindowTitle("Brain Provider 配置")
        self.host = host
        self.thread = self.worker = None
        self.identities = [row for row in host.diagnostics()["registered_identities"]
                           if sensory_kind is None or sensory_kind in row.get("supported_sensory_kinds", ())]
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.provider = QComboBox()
        self.provider.addItems(sorted({row["provider_id"] for row in self.identities}))
        self.model = QComboBox()
        self.endpoint = QLabel()
        self.state = QLabel()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("输入新 API Key；已保存凭据不会回填")
        for label, widget in (("Provider", self.provider), ("模型", self.model),
            ("服务端点", self.endpoint), ("凭据状态", self.state), ("API Key", self.key)):
            form.addRow(label, widget)
        layout.addLayout(form)
        row = QHBoxLayout()
        self.save = QPushButton("保存 / 更新密钥")
        self.delete = QPushButton("删除已保存凭据")
        self.test = QPushButton("测试连接")
        for widget in (self.save, self.delete, self.test): row.addWidget(widget)
        layout.addLayout(row)
        can_test_connection = callable(getattr(host, "test_provider_connection", None))
        self.connection_test_description = getattr(host, "connection_test_description", "")
        self.test.setVisible(can_test_connection)
        notice = QLabel("密钥仅存 Windows Credential Manager。" + (
            (self.connection_test_description or "测试连接只请求 /models，不发送目标或蓝图。")
            if can_test_connection else ""))
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.result = QLabel()
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setReadOnly(True)
        self.diagnostics.setMaximumHeight(140)
        self.diagnostics.hide()
        layout.addWidget(self.diagnostics)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("使用所选 Provider / 模型")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.buttons = buttons
        self.provider.currentTextChanged.connect(self._models)
        self.model.currentIndexChanged.connect(self._refresh)
        self.save.clicked.connect(self._save)
        self.delete.clicked.connect(self._delete)
        self.test.clicked.connect(self._test)
        if identity: self.provider.setCurrentText(identity[0])
        self._models()
        if identity: self.model.setCurrentIndex(self.model.findData(identity[1]))

    def identity(self):
        return self.provider.currentText(), self.model.currentData()

    def _models(self):
        self.model.clear()
        for row in self.identities:
            if row["provider_id"] == self.provider.currentText():
                self.model.addItem(row["model_id"], row["model_id"])
        self._refresh()

    def _refresh(self):
        self.key.clear()
        if not self.model.currentData(): return
        for index in range(self.model.count()):
            model = self.model.itemData(index)
            self.model.setItemText(index, model + " · " + model_availability_label(self.host, self.provider.currentText(), model))
        try:
            config = self.host.provider_configuration(*self.identity())
            self.endpoint.setText(config["endpoint"])
            self.state.setText("已保存（Windows Credential Manager）" if config["credential_saved"] else
                "未保存；当前进程环境已配置" if config["environment_configured"] else
                "未配置" if config["requires_key"] else "无需密钥（本地 Provider）")
            self.key.setEnabled(config["requires_key"])
            self.save.setEnabled(config["requires_key"])
            self.delete.setEnabled(config["credential_saved"])
            self.test.setEnabled(config.get("connection_test_available", config["requires_key"]))
        except Exception as exc:
            self.result.setText(str(exc))
            for button in (self.save, self.delete, self.test): button.setEnabled(False)

    def _save(self):
        try:
            self.host.save_provider_credential(*self.identity(), self.key.text())
            self._refresh()
            self.result.setText("凭据已保存；密钥不回显、不写入项目或 JSON。")
        except Exception as exc: self.result.setText(str(exc))

    def _delete(self):
        try:
            self.host.delete_provider_credential(*self.identity())
            self._refresh()
            self.result.setText("已删除当前 Provider / 端点的已保存凭据。")
        except Exception as exc: self.result.setText(str(exc))

    def _test(self):
        if self.key.text():
            self.result.setText("请先保存新密钥，再测试连接。")
            return
        self.thread = QThread(self)
        self.worker = _ConnectionWorker(self.host, self.identity())
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.finished.connect(self._tested)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self._cleaned)
        for widget in (self.provider, self.model, self.key, self.save, self.delete, self.test, self.buttons): widget.setEnabled(False)
        self.thread.start()
        self.result.setText("正在测试连接、认证和模型来源（总预算30秒；不会自动重试）…")

    def _tested(self, result):
        code = str(result.get("error_code", ""))
        reason = {"DEEPSEEK_HTTP_401": "认证失败（HTTP 401）", "DEEPSEEK_HTTP_429": "服务限流（HTTP 429）",
            "DEEPSEEK_MODEL_UNAVAILABLE": "认证成功；API /models 未返回所选模型",
            "DEEPSEEK_NETWORK_ERROR": "网络连接错误", "DEEPSEEK_DNS_ERROR": "DNS解析错误",
            "DEEPSEEK_TLS_ERROR": "TLS连接错误", "DEEPSEEK_HTTP_TIMEOUT": "HTTPS请求或读取超时",
            "PROVIDER_CONNECTION_TIMEOUT": "Host连接测试总预算超时",
            "CONSTRAINED_GOAL_MODEL_PROVIDER_CANCELLED": "连接测试已取消"}.get(code,
                "Resident / DeviceHealth 准入拒绝，尚未发送HTTP" if code.startswith("HEALTH_") else "连接测试失败")
        success = "所选模型已响应测试请求" if self.connection_test_description else "连接及认证成功；以本次 /models 返回为准"
        self.result.setText((success if result["ok"] else reason) + ("\n" + code if code else ""))
        self.diagnostics.setPlainText(json.dumps({k: result[k] for k in
            ("request_id", "elapsed_ms", "host_budget_ms", "http_budget_ms", "detail", "diagnostics") if k in result}, ensure_ascii=False, indent=2))
        self.diagnostics.show()

    def _cleaned(self):
        self.thread.deleteLater()
        self.thread = self.worker = None
        for widget in (self.provider, self.model, self.buttons): widget.setEnabled(True)
        self._refresh()

    def reject(self):
        if self.thread is None: super().reject()

    def closeEvent(self, event):
        if self.thread is not None: event.ignore()
        else: super().closeEvent(event)
