"""Stage authoring through the existing bounded Brain provider and patch queue."""

from pathlib import Path
from threading import Event
from time import time
from uuid import uuid4

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit,
    QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from automation_studio.blueprint_live_patch import (
    canonical_blueprint_sha256, preview_blueprint_patch, preview_outline_stage_fill_patch,
)
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.brain_context_projection import create_brain_context_source_fact, project_brain_context
from automation_studio.brain_provider_host import BrainProviderHost
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskPolicy
from automation_studio.ui_qt.single_flight_read import SingleFlightRead


def create_stage_provider_host():
    from automation_studio.resident_brain_lifecycle import DEFAULT_CONFIG_RELATIVE_PATH, ResidentBrainLifecycleConfig

    root = Path(__file__).resolve().parents[3]
    config = ResidentBrainLifecycleConfig.from_file(root / DEFAULT_CONFIG_RELATIVE_PATH)
    registry = (config.resolve_registry_path(root) if config.provider_registry_path else
                root / "config/resident_brain_provider_registry.json")
    return BrainProviderHost.from_registry_file(registry, project_root=root)


def _queue_model_proposal(packet, goal, host, identity, consent, cancel, store, registry):
    path = Path(packet["blueprint_path"])
    project = load_blueprint_v2(path)
    base = packet["base_sha256"]
    if canonical_blueprint_sha256(project) != base:
        raise ValueError("磁盘版本已变化，请重新读取阶段上下文。")

    markdown = packet["context_markdown"]
    now_ms = int(time() * 1000)
    chunks = [markdown[index:index + 900] for index in range(0, len(markdown), 900)]
    facts = [
        create_brain_context_source_fact(kind="USER_CONTEXT", ref=f"stage.authoring.{index // 8 + 1}",
            source_schema="blueprint_stage_authoring_v1", freshness="NOT_APPLICABLE", observed_at_ms=now_ms,
            summary=f"阶段上下文第 {index // 8 + 1} 部分，按顺序读取片段",
            required=True, payload={"segments": chunks[index:index + 8]})
        for index in range(0, len(chunks), 8)
    ]
    constraints = (
        "Return a CANDIDATE with intent_kind RESPOND, empty capability_handle, and the requested stage JSON "
        "object in intent.arguments. Do not output the JSON in the summary. This is a proposal for human review only.",
        "Use the supplied stage ID, local graph and NodeSpec contract. Preserve other stages and shared resources.",
    )
    kernel = BrainTaskKernel()
    session = kernel.create_session(goal_ref="stage.authoring." + uuid4().hex, goal_summary=goal,
                                    constraints=constraints, policy=BrainTaskPolicy(max_turns=1, turn_ttl_ms=90_000))
    projection = project_brain_context(goal_ref=session.goal_ref, goal_summary=goal,
                                       source_facts=facts, constraints=constraints)
    request = kernel.begin_turn(session.session_id, projection)
    result = host.invoke(projection, request, provider_id=identity[0], model_id=identity[1],
                         timeout_ms=90_000, cancel_event=cancel, cloud_consent=consent)
    intent = result.response.intent if result.response else None
    if cancel.is_set():
        raise ValueError("已取消生成。")
    if intent is None or intent.intent_kind != "RESPOND" or intent.capability_handle:
        raise ValueError(result.error_code or "模型未返回可用的阶段 JSON。")
    arguments = dict(intent.arguments)
    fill = packet["recommended_mode"] == "outline_stage_fill"
    if fill:
        operations = []
        preview = preview_outline_stage_fill_patch(project, packet["scope_stage_id"], arguments,
                                                   source_path=path, registry=registry)
    else:
        operations = arguments.get("operations")
        preview = preview_blueprint_patch(project, operations, source_path=path, registry=registry,
                                          scope_group_id=packet["scope_group_id"])
    if not preview["ok"]:
        raise ValueError("\n".join(f'{issue["code"]} · {issue["message"]}' for issue in preview["issues"]))
    if cancel.is_set():
        raise ValueError("已取消生成。")
    if canonical_blueprint_sha256(load_blueprint_v2(path)) != base:
        raise ValueError("生成期间磁盘版本已变化，请重新生成。")
    return store.create_proposal(path, operations, preview, title=packet["title"], reason=goal,
                                 source=" / ".join(identity),
                                 proposal_kind="outline_stage_fill" if fill else "patch_ops",
                                 fill_payload=arguments if fill else None)


def _token_stats(text: str) -> str:
    return f"{len(text):,} 字符 · 约 {len(text.encode('utf-8')) // 4:,} tokens"


def _text_panel(parent, text, *, button_text):
    panel = QWidget(parent)
    layout = QVBoxLayout(panel)
    view = QPlainTextEdit(text, panel)
    view.setReadOnly(True)
    layout.addWidget(view, 1)
    stats = QLabel(_token_stats(text), panel)
    layout.addWidget(stats)
    copy = QPushButton(button_text, panel)
    copy.clicked.connect(lambda: QApplication.clipboard().setText(view.toPlainText()))
    layout.addWidget(copy, 0, Qt.AlignRight)
    return panel, view, stats, copy


def show_stage_context(parent, packet):
    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.setWindowTitle("阶段上下文")
    panel, *_ = _text_panel(dialog, packet["context_markdown"], button_text="复制阶段上下文")
    QVBoxLayout(dialog).addWidget(panel)
    dialog.resize(740, 540)
    dialog.show()
    return dialog


class StageAIDialog(QDialog):
    proposal_queued = Signal()

    def __init__(self, parent, packet, aligned, store, registry, *, host_factory):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("交给外部 AI 修改")
        self.packet, self.store, self.registry = packet, store, registry
        self.cancel_event = Event()
        self.reader = SingleFlightRead(self)
        self.reader.ready.connect(self._queued)
        self.reader.failed.connect(self._failed)
        self.finished.connect(self._cancel)
        self.destroyed.connect(lambda *_args, cancel=self.cancel_event: cancel.set())
        root = QVBoxLayout(self)
        if not aligned:
            root.addWidget(QLabel("请先 Ctrl+S 保存当前蓝图，再打开此窗口获取与磁盘一致的指纹。", self))
        root.addWidget(QLabel("本次修改目的（会随 MCP 指令一起复制，也会发送给内置模型）：", self))
        self.goal = QPlainTextEdit(self)
        self.goal.setPlaceholderText("描述本阶段需要实现或修改的行为，例如：把等待缩短到 0.5 秒并补一条超时日志")
        self.goal.setFixedHeight(84)
        root.addWidget(self.goal)
        tabs = QTabWidget(self)
        root.addWidget(tabs, 1)
        mcp, self._mcp_view, self._mcp_stats, self._mcp_copy = _text_panel(
            tabs, packet.get("mcp_compact_prompt") or packet["mcp_handoff_prompt"], button_text="复制 MCP 指令"
        )
        self.compact_mcp = QCheckBox(
            "精简 MCP 指令（推荐：由外部 AI 按需调用 koyori_read_stage_context 读取，取消勾选则附带完整离线上下文）",
            mcp,
        )
        self.compact_mcp.setChecked(True)
        self.compact_mcp.toggled.connect(self._refresh_mcp_prompt)
        mcp.layout().insertWidget(0, self.compact_mcp)
        self._mcp_copy.setEnabled(aligned)
        self._mcp_copy.clicked.connect(self._on_mcp_copied)
        self.goal.textChanged.connect(self._refresh_mcp_prompt)
        self._refresh_mcp_prompt()
        tabs.addTab(mcp, "外部 MCP Agent · 无需 API Key")
        model = QWidget(tabs)
        tabs.addTab(model, "内置已配置模型一键生成")
        layout = QVBoxLayout(model)
        self.models = QComboBox(model)
        layout.addWidget(self.models)
        self.consent = QCheckBox("允许向所选云端 Provider 发送本次阶段上下文和指令", model)
        layout.addWidget(self.consent)
        self.status = QLabel(model)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch(1)
        self.generate = QPushButton("生成待审提案", model)
        layout.addWidget(self.generate, 0, Qt.AlignRight)
        self.generate.clicked.connect(self._start)
        self.models.currentIndexChanged.connect(self._update_consent)
        try:
            self.host = host_factory()
            for row in self.host.diagnostics()["registered_identities"]:
                identity = (row["provider_id"], row["model_id"])
                spec = self.host.resolve(*identity)
                if any(Path(arg).name == "openai_brain_provider_worker.py" for arg in spec.worker_argv):
                    continue  # This registered worker requires a Computer Use image.
                config = self.host.provider_configuration(*identity)
                if not config["requires_key"] or config["credential_saved"] or config["environment_configured"]:
                    self.models.addItem(" / ".join(identity), identity)
        except (OSError, ValueError) as exc:
            self.status.setText(f"无法读取已配置的模型 · {exc}")
        if not self.models.count() and not self.status.text():
            self.status.setText("暂无已配置的文本模型。可直接使用外部 MCP Agent。")
        self._update_consent()
        self.generate.setEnabled(aligned and bool(self.models.count()))
        buttons = QDialogButtonBox(QDialogButtonBox.Close, parent=self)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.resize(760, 620)

    def _mcp_prompt_text(self) -> str:
        goal = self.goal.toPlainText().strip()
        if self.compact_mcp.isChecked() and self.packet.get("mcp_compact_prompt"):
            base = self.packet["mcp_compact_prompt"]
        else:
            base = self.packet["mcp_handoff_prompt"]
        if not goal:
            return base
        return f"## 本次修改目的\n{goal}\n\n{base}"

    def _refresh_mcp_prompt(self) -> None:
        text = self._mcp_prompt_text()
        self._mcp_view.setPlainText(text)
        self._mcp_stats.setText(_token_stats(text))

    def _on_mcp_copied(self) -> None:
        self._mcp_stats.setText(f"已复制到剪贴板 · {_token_stats(self._mcp_view.toPlainText())}")

    def _update_consent(self):
        identity = self.models.currentData()
        self.consent.setChecked(False)
        self.consent.setVisible(bool(identity and self.host.resolve(*identity).network_scope == "OFFICIAL_HTTPS"))

    def _start(self):
        identity = self.models.currentData()
        goal = self.goal.toPlainText().strip()
        if not goal:
            self.status.setText("请填写阶段修改指令。")
            return
        consent = self.consent.isChecked()
        self.consent.setChecked(False)
        if self.host.resolve(*identity).network_scope == "OFFICIAL_HTTPS" and not consent:
            self.status.setText("本次云端发送尚未授权。")
            return
        args = (self.packet, goal, self.host, identity, consent, self.cancel_event, self.store, self.registry)
        if self.reader.request(lambda: _queue_model_proposal(*args)):
            self.generate.setEnabled(False)
            self.status.setText("模型正在生成。可以关闭窗口取消。")

    def _queued(self, proposal):
        self.status.setText(f"已进入待审队列 · {proposal['proposal_id']}")
        self.proposal_queued.emit()

    def _failed(self, exc):
        self.status.setText(str(exc))
        self.generate.setEnabled(True)

    def _cancel(self):
        self.cancel_event.set()
        self.reader.close()
