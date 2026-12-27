"""Compact client of the existing Resident proposal owner; no model/runner here."""
import json
from pathlib import Path
from PySide6.QtCore import QThread, Signal, QTimer
from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QComboBox, QCheckBox, QPushButton, QPlainTextEdit, QMessageBox, QTabWidget, QFileDialog, QApplication
from automation_studio.resident_local_control import ResidentLocalControlClient, CONTROL_RESIDENT_BRAIN_PROPOSAL
from automation_studio.ui_qt.widgets.observation_status import historical_observation_summary

STATE_LABELS = {"REQUESTING": "等待模型响应", "OBSERVING": "正在只读观察", "EXECUTING": "正式执行中",
    "ACCEPTED_UNEXECUTED": "建议已接收，等待独立审核", "ACTION_RESULT": "实际执行已返回",
    "SCENE_STATE_UNAVAILABLE": "执行前观察未通过",
    "REJECTED": "建议被拒绝", "CANCELLED": "任务已取消"}


def proposal_overview(data, error=""):
    """Present detached owner facts, never infer effect or execution permission."""
    proposal = data.get("proposal", {})
    session = data.get("session") or proposal.get("task_session", {})
    local = data.get("local_readback", {})
    sample = local.get("context", {}).get("sample", {})
    environment = sample.get("environment", {})
    prepared = proposal.get("action_preparation", {})
    result = proposal.get("execution_result", {})
    handoff = proposal.get("action_handoff", {})
    scene_diagnostics = handoff.get("scene_diagnostics", {})
    recovery = proposal.get("execution_recovery", {})
    approval = proposal.get("execution_authorization", {})
    response = proposal.get("provider_result", {}).get("response") or {}
    intent = response.get("intent") or {}
    reason = proposal.get("reason") or error or "无"
    project = local.get("project", {})
    lines = ["1 · 环境与当前任务", f"Project：{project.get('project_root') or local.get('project_error') or '未选择 / 未提供'}",
        f"Resident：{sample.get('projection', {}).get('state', '未提供')} · Session：{proposal.get('session_id') or '尚未创建'}",
        f"目标：{session.get('goal_summary') or proposal.get('goal_summary') or '尚未提交'}",
        f"当前阶段：{STATE_LABELS.get(proposal.get('state'), proposal.get('state') or '尚未请求')} · {proposal.get('state', '-')} · {reason}"]
    for role, value in project.get("roles", {}).items():
        if role in {"observation_blueprint", "window_target"}:
            lines.append(f"{role}：{value.get('status', '未知')}")
    lease = environment.get("last_observation_lineage", {}).get("product_window_target_lease", {})
    lines += ["", "2 · 观察（当前周期与历史严格分开）",
        f"绑定窗口：{lease.get('current_title', '未提供名称')} · {environment.get('window_target_lineage', {}).get('status', '未提供身份状态')}",
        historical_observation_summary(environment), "", "3 · 已审阅技能"]
    registry, library = local.get("registry", {}), local.get("library", {})
    synchronized = bool(registry and library and registry.get("source_library_revision") == library.get("revision")
        and registry.get("source_library_state_hash") == library.get("state_hash") and registry.get("root") == library.get("root"))
    cards = [f for f in data.get("public_context", []) if f.get("source_schema") == "learned_capability_registry_entry_v0_1"]
    entries = [f.get("payload", {}) for f in cards] or [m["entry"] for m in local.get("catalog", {}).get("matches", [])]
    lines += [f"Library revision：{library.get('revision', '未读取')} · Registry 来源 revision：{registry.get('source_library_revision', '未读取')}",
        f"同步：{'已匹配' if synchronized else '未确认；查看详细诊断/刷新，不代表重新发布技能'}",
        f"索引：{registry.get('entry_count', '未读取')}项 · 可展示 approved 候选：{len(entries)}项 · 本次公开：{len(cards)}项（有界选择，不等于环境适用性已通过）"]
    for entry in entries:
        lines.append(f"• {entry.get('display_name') or entry.get('capability_id')} · {entry.get('admission_state')} · 执行前重新核验适用性")
    lines += ["", "4–5 · Brain 建议与审核", f"Provider / 模型：{proposal.get('provider_id', '尚未请求')} / {proposal.get('model_id', '尚未请求')}",
        f"实际意图：{intent.get('intent_kind', '尚无响应')} · {intent.get('summary') or response.get('summary') or '无'}",
        f"选定技能：{prepared.get('selected_display_name', '尚未选定')}",
        f"Admission：{proposal.get('admission', {}).get('reason', '尚未准入')}",
        f"候选原准入说明：{prepared.get('reason', '尚无候选；模型建议不会执行')}",
        f"当前可进入执行审核：{bool((proposal.get('state') == 'ACCEPTED_UNEXECUTED' and prepared.get('execution_available')) or recovery.get('available'))}（不等于已获真实输入许可）",
        "", "6–8 · 单次授权、效果与同任务回流", f"Canonical Run：{result.get('run_id', '尚未执行')}",
        f"效果：{result.get('effect_verdict', '尚未验证')}（completed 不代表 VERIFIED）"]
    if approval:
        lines.append(f"用户本次执行审批已接收：{approval.get('approved_at_ms')} · Live={approval.get('live_input')} · 再审批={approval.get('reapproval')}")
    else:
        work = next((w for w in session.get("outstanding_work", []) if w.get("work_ref") == prepared.get("work_ref")), {})
        if work.get("arguments", {}).get("user_approved_at_ms"):
            lines.append(f"原 BE4 执行审批时间：{work['arguments']['user_approved_at_ms']}；旧回执未提供独立 Live 模式记录。")
    if handoff.get("status") == "SCENE_STATE_UNAVAILABLE" and handoff.get("p2s4_outcome") is None:
        lines.extend(["执行前阻断：未进入 Canonical Runner，未派发物理输入。",
            f"阶段：{scene_diagnostics.get('failure_stage', '旧回执未细分')} · Frame={scene_diagnostics.get('fresh_frame_id', '未记录')}",
            f"Capture Idle：{scene_diagnostics.get('capture_idle', '未记录')} · Freshness：{scene_diagnostics.get('freshness', '未记录')}",
            f"Capture Health：{scene_diagnostics.get('capture_health', {}).get('status', 'UNKNOWN')}（Idle 本身不证明健康或故障）",
            f"采集 / 观察原始错误：{scene_diagnostics.get('supplier_error') or scene_diagnostics.get('supplier_reason') or '无提供'}",
            f"同任务恢复：{'可重新人工审核一次；不请求模型' if recovery.get('available') else '不可恢复或尚未确认'} · {recovery.get('reason', '旧进程未提供恢复资格')}"])
        if proposal.get("reason") == "P2S5_CAPTURE_IDLE_NO_NEW_FRAME":
            lines.append("执行前没有取得新鲜画面，未执行输入；历史 OCR 保留，但不能代替本次 Before。")
    elif scene_diagnostics.get("capture_health", {}).get("fresh_capture") is True:
        lines.append(f"执行前取得真实请求后新采样：Frame {scene_diagnostics.get('fresh_frame_id')}；像素变化 {scene_diagnostics['capture_health'].get('visual_change', 'UNKNOWN')}，内容相同也可具有新鲜采样资格。")
    evidence = result.get("local_execution_evidence", {})
    dispatches = evidence.get("dispatches", {})
    if not dispatches:
        lines.append("输入 / Before / After：执行前拒绝，没有动作回执。" if handoff.get("status") == "SCENE_STATE_UNAVAILABLE" and handoff.get("p2s4_outcome") is None
            else "输入 / Before / After：未提供详细回执，不推断已派发或效果。")
    for dispatch in dispatches.values():
        receipt = dispatch.get("dispatch_receipt") or {}
        payload = receipt.get("payload", {})
        semantic = payload.get("semantic_action_result", {})
        lines.append(f"Dispatch：{receipt.get('dispatch_id', '未提供')} · 状态 {receipt.get('status', '未提供')}")
        lines.append(f"Before / After：{semantic.get('before_value', '未提供')} → {semantic.get('after_value', '未提供')}")
        for item in payload.get("input_receipts", []):
            input_result = item.get("input_result", {})
            lifecycle = input_result.get("metadata", {}).get("output_dispatch_lifecycle", {})
            issued = lifecycle.get("issued_at_monotonic")
            lines.append(f"输入：{item.get('physical_key', '未提供键位')} · backend={input_result.get('backend', '未提供')} · "
                f"real_input={item.get('real_input', '未提供')} · dry_run={input_result.get('dry_run', '未提供')} · "
                f"phase={lifecycle.get('phase', '未提供')} · issue anchor={issued if issued is not None else '未提供；不推断物理派发'}")
    cleanup = result.get("terminal_cleanup_receipt", {})
    lines.append(f"Cleanup / Input Release：{cleanup.get('cleanup_complete', '未提供')} / {cleanup.get('terminal_input_release_confirmed', '未提供')}")
    consumed = any(f.get("kind") == "RECENT_ACTION_RESULT" for f in proposal.get("snapshot", {}).get("selected", []))
    lines.append(f"本次 Brain Turn 含 Recent Action Result：{'是' if consumed else '尚未；执行后需单独授权同任务下一次建议'}")
    if recovery.get("available"):
        step = "无需再调用付费模型。核对原技能/目标，重新独立选择本次输入模式，点击重新审核一次执行；仍须取得新的合格观察。"
    elif recovery.get("reason") == "SESSION_BUDGET_EXPIRED":
        step = "原任务已超时，不能恢复或延长预算。保留回执；需要时再明确授权新任务/云发送。"
    elif proposal.get("state") == "SCENE_STATE_UNAVAILABLE":
        step = "本次没有派发输入。查看 Fresh 阶段/来源诊断；身份变化或旧进程缺少资格时不能直接恢复，不要重复付费请求来猜原因。"
    elif proposal.get("state") in {"REQUESTING", "OBSERVING", "EXECUTING"}:
        step = "正在等待原 Owner 完成；可以取消，不要重复点击请求。"
    elif prepared.get("execution_available") and proposal.get("state") == "ACCEPTED_UNEXECUTED":
        step = "核对技能和预期效果，再独立审核一次执行；真实输入还需单独许可。"
    elif result:
        step = "先核对实际效果/清理；如需理解结果，重新授权同任务下一次建议，不自动重试动作。"
    elif "SEMANTIC_FACTS_REQUIRED" in reason:
        step = "通过现有只读观察取得语义，再刷新；历史事实不能代替执行前新观察。"
    elif "NO_ADMITTED" in reason or "REGISTRY" in reason:
        step = "核对正式 Library 审阅与 Registry 同步；不要重新发布或手工塞入候选。"
    elif "NOT_AUTHORIZED" in reason or "PERMISSION" in reason:
        step = "补齐当前所缺的独立授权；云发送、技能审核和真实输入互不替代。"
    elif "WINDOW" in reason or "SOURCE" in reason:
        step = "核对当前窗口及观察来源；保留原拒绝，不沿用旧身份执行。"
    elif "OBSERVATION_BLUEPRINT" in reason or "PROJECT_BLUEPRINT" in reason:
        step = "在运行环境与资源绑定的 Project 页登记已有观察蓝图，并核对 RESOLVED；无需重建资源。"
    elif "NO_APPLICABLE" in reason:
        step = "当前没有适用技能；核对真实环境和技能条件，不强制选择。"
    else:
        step = "先核对环境、历史观察和候选；填写目标后仅为本次云发送授权，点击请求一次建议。"
    return "\n".join(lines), step


class _Request(QThread):
    done = Signal(object)

    def __init__(self, client, payload, parent):
        super().__init__(parent)
        self.client, self.payload = client, payload
        self.state_dir = parent.state_dir

    def run(self):
        try:
            envelope = self.client.request(CONTROL_RESIDENT_BRAIN_PROPOSAL, self.payload)
            if self.payload.get("action") == "snapshot" and envelope.get("ok"):
                from automation_studio.koyori_project_home import KoyoriProjectHomeStore
                from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
                local = envelope["result"].setdefault("local_readback", {})
                home = KoyoriProjectHomeStore(self.state_dir)
                try:
                    if home.path.is_file():
                        state = home.load()
                        entry = next((e for e in state.entries if e.project_id == state.active_project_id), None)
                        if entry is not None:
                            local["project"] = load_koyori_project_workbench_context(entry.manifest_path).to_dict()
                except (ValueError, OSError) as exc:
                    local["project_error"] = str(exc)
            self.done.emit(envelope)
        except (RuntimeError, OSError, ValueError) as exc:
            self.done.emit({"ok": False, "error": str(exc)})


class BrainProposalDialog(QDialog):
    def __init__(self, state_dir, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Resident 高层建议与技能执行")
        self.resize(860, 650)
        self.client = ResidentLocalControlClient(state_dir)
        self.state_dir = state_dir
        self.worker = None
        self.session_id = ""
        self.pending = False
        self.current_proposal = {}
        self.queued_cancel = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("每次仅请求一个 BE0 Turn，模型建议本身不执行。选定技能须另行审核并批准一次正式运行。\nDeepSeek 沿用 Workbench 凭据；同任务下一次沿用原目标，更换目标先取消当前任务。"))
        self.goal = QLineEdit()
        self.goal.setPlaceholderText("输入本次高层目标；不要包含路径、凭据或私人内容")
        layout.addWidget(self.goal)
        self.providers = QComboBox()
        layout.addWidget(self.providers)
        self.scene = QCheckBox("依赖新鲜帧/SceneState（过期或换版本拒绝）；未勾选的观察结果仅作历史记录")
        layout.addWidget(self.scene)
        self.observation = QCheckBox("允许本任务使用已配置的只读观察；默认将结果作为历史记录，不发送像素或路径")
        self.observation.toggled.connect(lambda *_: self.consent.setChecked(False))
        layout.addWidget(self.observation)
        self.prepare_action = QCheckBox("选择已审阅技能：公开标记为历史的 Observer 事实；模型建议不执行")
        layout.addWidget(self.prepare_action)
        self.consent = QCheckBox("允许本次目标与所选公开上下文发送至 DeepSeek 官方 API")
        self.providers.currentIndexChanged.connect(lambda *_: self.consent.setChecked(False))
        self.scene.toggled.connect(lambda *_: self.consent.setChecked(False))
        self.prepare_action.toggled.connect(self._action_mode_changed)
        layout.addWidget(self.consent)
        self.live_input = QCheckBox("独立授权本次真实输入（默认关闭；还需 Home 的本轮第二玩家许可）")
        layout.addWidget(self.live_input)
        buttons = QHBoxLayout()
        self.submit = QPushButton("请求一次建议（不执行）")
        self.cancel = QPushButton("取消当前提案")
        self.refresh = QPushButton("刷新公开快照 / 结果")
        self.next_turn = QPushButton("同任务下一次建议")
        self.execute = QPushButton("审阅并执行一次选定技能")
        self.execute.setEnabled(False)
        self.execute.clicked.connect(self._execute)
        for b in (self.submit, self.next_turn, self.execute, self.cancel, self.refresh): buttons.addWidget(b)
        layout.addLayout(buttons)
        self.summary = QLabel("正在读取 Resident 提案状态…")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.views = QTabWidget(self)
        self.overview = QPlainTextEdit(self)
        self.overview.setReadOnly(True)
        self.views.addTab(self.overview, "概览 / 下一步")
        self.diagnostics = QPlainTextEdit(self)
        self.diagnostics.setReadOnly(True)
        self.views.addTab(self.diagnostics, "详细诊断")
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.views.addTab(self.text, "高级 · 完整原始回执")
        layout.addWidget(self.views)
        exports = QHBoxLayout()
        copy = QPushButton("复制完整回执")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        save = QPushButton("保存完整回执…")
        save.clicked.connect(self._save_receipt)
        exports.addWidget(copy); exports.addWidget(save)
        layout.addLayout(exports)
        self.submit.clicked.connect(self._submit)
        self.next_turn.clicked.connect(lambda: self._submit(continuation=True))
        self.cancel.clicked.connect(lambda: self._call({"action": "cancel", "session_id": self.session_id}))
        self.refresh.clicked.connect(lambda: self._call({"action": "snapshot"}))
        self.timer = QTimer(self)
        self.timer.setInterval(750)
        self.timer.timeout.connect(lambda: self._call({"action": "snapshot"}))
        self._call({"action": "snapshot"})

    def _submit(self, *, continuation=False):
        identity = self.providers.currentData()
        if not identity or not self.goal.text().strip(): return
        if identity["network_scope"] == "OFFICIAL_HTTPS" and not self.consent.isChecked():
            self.text.appendPlainText("本次云发送尚未授权。")
            return
        self._call({"action": "continue" if continuation else "submit", "goal_summary": self.goal.text(),
            "provider_id": identity["provider_id"], "model_id": identity["model_id"],
            "cloud_consent": self.consent.isChecked(), "include_scene": self.scene.isChecked(),
            "allow_observation": self.observation.isChecked(), "session_id": self.session_id,
            "prepare_action": self.prepare_action.isChecked()})
        self.consent.setChecked(False)

    def _action_mode_changed(self, checked):
        self.consent.setChecked(False)
        self.scene.setText("公开历史观察背景（保留原时间/TTL；执行前由 P2S9 新观察）" if checked else "依赖新鲜帧/SceneState（过期或换版本拒绝）；未勾选的观察结果仅作历史记录")
        if checked:
            self.scene.setChecked(True)
        self.scene.setEnabled(not checked and not self.pending)

    def _execute(self):
        proposal = self.current_proposal
        prepared = proposal.get("action_preparation", {})
        live = self.live_input.isChecked()
        answer = QMessageBox.question(self, "审核一次正式执行",
            ("重新人工批准原任务的一次新观察及执行尝试，不重新请求模型；旧输入授权不继承。\n"
                if proposal.get("execution_recovery", {}).get("available") else "") +
            f"技能：{prepared.get('selected_display_name', '-')}\n"
            f"Registry：{prepared.get('registry_identity', {}).get('entry_key', '-')}\n"
            f"Blueprint：{prepared.get('blueprint_path', '-')}\nSHA：{prepared.get('blueprint_sha256', '-')}\n"
            f"效果／验证：{json.dumps(prepared.get('effect_signature', {}), ensure_ascii=False)}\n"
            f"执行对象：该 Blueprint 绑定的 WindowTarget；执行前会重新观察并确认身份。\n"
            f"本次模式：{'真实输入' if live else '干运行，不发物理输入'}。只执行一次，不自动重试。\n"
            "云发送同意和候选审阅都不代替本次执行授权。继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        self.live_input.setChecked(False)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._call({"action": "execute", "session_id": proposal.get("session_id", ""),
            "request_id": proposal.get("request_id", ""), "blueprint_sha256": prepared.get("blueprint_sha256", ""),
            "execution_approved": True, "live_input": live})

    def _call(self, payload):
        if payload.get("action") == "snapshot":
            payload = {**payload, "include_scene": self.scene.isChecked(), "allow_observation": self.observation.isChecked(),
                "prepare_action": self.prepare_action.isChecked()}
        if self.worker is not None:
            if payload.get("action") == "cancel": self.queued_cancel = payload
            return
        worker = _Request(self.client, payload, self)
        self.worker = worker
        worker.done.connect(self._result)
        worker.finished.connect(self._finished)
        worker.start()

    def _result(self, envelope):
        data = envelope.get("result", envelope)
        self.text.setPlainText(json.dumps(envelope, ensure_ascii=False, indent=2))
        if envelope.get("ok") is False:
            # Transport loss is not a terminal execution receipt. Keep the
            # last successful proposal as explicitly historical UI context.
            historical, _ = proposal_overview({"proposal": self.current_proposal})
            message = "Resident 控制回读失败；当前进程/任务须由 Home 重新核对。Canonical Run、是否派发输入与效果均 UNKNOWN，不能把断线当作零输入、模型拒绝或执行成功。"
            self.summary.setText(message)
            self.overview.setPlainText(message + "\n" + str(envelope.get("error") or envelope.get("reason") or "")[:1024]
                + "\n\n以下仅为最近成功回读的历史，不代表当前状态或执行授权：\n" + historical)
            self.execute.setEnabled(False)
            self.next_turn.setEnabled(False)
            self.submit.setEnabled(False)
            self.live_input.setChecked(False)
            self.consent.setChecked(False)
            self.timer.stop()
            return
        overview, step = proposal_overview(data, envelope.get("reason") or envelope.get("error") or "")
        self.overview.setPlainText(overview)
        self.diagnostics.setPlainText(json.dumps({"context_validation": data.get("proposal", {}).get("context_validation"),
            "local_readback": data.get("local_readback"), "admission": data.get("proposal", {}).get("admission"),
            "action_preparation": data.get("proposal", {}).get("action_preparation")}, ensure_ascii=False, indent=2))
        if not self.providers.count():
            for p in data.get("providers", []):
                self.providers.addItem(f"{p['provider_id']} / {p['model_id']} · 已注册未验证", p)
        proposal = data.get("proposal", {})
        previous_session = self.session_id
        self.current_proposal = proposal
        response = proposal.get("provider_result", {}).get("response") or {}
        intent = response.get("intent") or {}
        observed = proposal.get("observation_result") or {}
        prepared = proposal.get("action_preparation") or {}
        result = proposal.get("execution_result") or {}
        reason = proposal.get("reason") or envelope.get("error") or "尚无结果"
        self.summary.setText(f"状态：{STATE_LABELS.get(proposal.get('state'), proposal.get('state') or '尚未请求')} · {proposal.get('state', '-')} · {reason}\n下一步：{step}")
        self.session_id = proposal.get("session_id", "") if envelope.get("ok") else previous_session
        if previous_session and not self.session_id and envelope.get("ok"):
            lost = "Resident 已不持有原 Process-local Session；进程重启/任务退役后不可从 JSON 恢复，原提案仅作历史证据。"
            self.overview.appendPlainText("\n" + lost)
            self.summary.setText(lost)
        self.pending = proposal.get("state") in {"REQUESTING", "OBSERVING", "EXECUTING"}
        session = data.get("session") or proposal.get("task_session", {})
        ongoing = bool((proposal.get("observation_enabled") or proposal.get("action_preparation_enabled")) and session.get("status") in {"RUNNING", "PAUSED"})
        if not previous_session and ongoing:
            self.prepare_action.setChecked(proposal.get("action_preparation_enabled") is True)
            self.observation.setChecked(proposal.get("observation_enabled") is True)
            for index in range(self.providers.count()):
                identity = self.providers.itemData(index)
                if identity["provider_id"] == proposal.get("provider_id") and identity["model_id"] == proposal.get("model_id"):
                    self.providers.setCurrentIndex(index)
                    break
        available = data.get("observation_availability", {}).get("available", self.observation.isEnabled())
        self.goal.setEnabled(not self.pending)
        self.goal.setReadOnly(ongoing)
        self.providers.setEnabled(not self.pending)
        self.scene.setEnabled(not self.pending and not self.prepare_action.isChecked())
        self.prepare_action.setEnabled(not self.pending and not ongoing)
        self.observation.setEnabled(not self.pending and not ongoing and available)
        self.next_turn.setEnabled(not self.pending and ongoing and session.get("status") == "PAUSED")
        self.submit.setEnabled(not self.pending)
        self.cancel.setEnabled(self.pending or ongoing)
        recoverable = proposal.get("execution_recovery", {}).get("available") is True
        self.execute.setText("重新审核一次执行（不请求模型）" if recoverable else "审阅并执行一次选定技能")
        self.execute.setEnabled(not self.pending and ((proposal.get("state") == "ACCEPTED_UNEXECUTED" and prepared.get("execution_available") is True)
            or (proposal.get("state") == "SCENE_STATE_UNAVAILABLE" and recoverable)))
        if "live_input_session_permission" in data:
            self.live_input.setEnabled(not self.pending and data["live_input_session_permission"] is True)
            if not data["live_input_session_permission"]:
                self.live_input.setChecked(False)
        if self.pending: self.timer.start()
        else: self.timer.stop()

    def _finished(self):
        self.worker.deleteLater()
        self.worker = None
        if self.queued_cancel is not None:
            payload, self.queued_cancel = self.queued_cancel, None
            self._call(payload)

    def _save_receipt(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存完整原始回执", "resident-brain-receipt.json", "JSON (*.json)")
        if path:
            try:
                Path(path).write_text(self.text.toPlainText(), encoding="utf-8")
            except OSError as exc:
                QMessageBox.warning(self, "保存未完成", str(exc))

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
            return
        if self.pending:
            self._call({"action": "cancel", "session_id": self.session_id})
            event.ignore()
            return
        self.timer.stop()
        event.accept()
