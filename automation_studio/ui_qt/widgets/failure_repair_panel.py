"""Compact Workbench view over existing Typed Edit and Review owners.

No Runner, runtime reconstruction, input authority or Library membership here.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import uuid

from PySide6.QtCore import QObject, QThread, Signal, Slot, QSettings
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QComboBox, QLineEdit, QPlainTextEdit, QFileDialog, QCheckBox, QDialog

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.existing_skill_iterative_edit import load_existing_saved_skill_for_brain_edit, project_existing_skill_failure_for_brain, edit_existing_saved_skill
from automation_studio.goal_model_provider_host import create_default_bounded_goal_model_provider_host, BoundedGoalModelProviderHost
from automation_studio.learned_behavior_library import create_default_learned_behavior_library_repository
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from automation_studio.nodes import default_registry
from automation_studio.run_reports import summarize_canonical_run_record
from automation_studio.ui_qt.widgets.recognition_repair_actions import RecognitionRepairActions


def _receipt_summary(receipt):
    from automation_studio.action_effect_verification import terminal_receipt_truth
    cleanup = receipt.get("terminal_cleanup_receipt") or {}
    return {"run_id": receipt["run_id"], "source": receipt["source_blueprint_path"],
        "source_sha256": receipt["source_blueprint_sha256"], "state": receipt["run_state"],
        "error": receipt["error"], "effect": terminal_receipt_truth(receipt)["effect_state"],
        "cleanup_complete": cleanup.get("cleanup_complete"),
        "input_release_confirmed": cleanup.get("terminal_input_release_confirmed")}


def _edit_lines(snapshot, patch):
    nodes = {f"existing_node_{i}": node for i, node in enumerate(snapshot.candidate["nodes"], 1)}
    def label(ref):
        key = ref.get("existing_ref") or ref.get("local_ref") or ""
        return nodes[key]["object_id"] if key in nodes else key
    lines = []
    for edit in patch["edits"]:
        if edit["op"] == "SET_PARAM":
            new = json.dumps(edit["value"], ensure_ascii=False)
            lines.append(f"SET_PARAM {label(edit['object_ref'])}.{edit['parameter']} = {new}")
        elif edit["op"] in {"ADD_CONNECTION", "REMOVE_CONNECTION"}:
            lines.append(f"{edit['op']} [{edit['kind']}] {label(edit['src_object_ref'])}.{edit['src_port']} → {label(edit['dst_object_ref'])}.{edit['dst_port']}")
        else:
            lines.append(json.dumps(edit, ensure_ascii=False))
    return lines


class _ProposalWorker(QObject):
    finished = Signal(object)

    def __init__(self, snapshot, outcome, owner, host, identity, goal, target):
        super().__init__()
        self.snapshot, self.outcome, self.owner = snapshot, outcome, owner
        self.host, self.identity, self.goal, self.target = host, identity, goal, target
        self.requests, self.responses = [], []
        self.cancelled = False

    @Slot()
    def run(self):
        result = {"artifact": None, "error": ""}
        def provider(payload):
            if self.cancelled: raise ValueError("MODEL_PROPOSAL_CANCELLED")
            self.requests.append(deepcopy(payload))
            response = self.host.resolve(*self.identity)(payload)
            self.responses.append(response.to_dict())
            return response
        try:
            result["artifact"] = edit_existing_saved_skill(self.snapshot, default_registry(), provider=provider,
                provider_id=self.identity[0], model_id=self.identity[1], locale="zh-CN", goal_text=self.goal,
                provider_timeout_ms=90_000, failure_run=self.outcome, evidence_owner=self.owner, candidate_path=self.target)
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        if self.cancelled:
            result["error"] = "MODEL_PROPOSAL_CANCELLED"
        result["proposal_evidence"] = {"provider_id": self.identity[0], "model_id": self.identity[1],
            "requests": self.requests, "responses": self.responses, "error": result["error"]}
        self.finished.emit(result)


class FailureRepairPanel(QWidget):
    test_requested = Signal(object, str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        from automation_studio.goal_model_provider_host import GOAL_MODEL_PROVIDER_REGISTRY_ENV
        self.host = (create_default_bounded_goal_model_provider_host() if os.environ.get(GOAL_MODEL_PROVIDER_REGISTRY_ENV)
            else BoundedGoalModelProviderHost.from_registry_file(Path(__file__).resolve().parents[3] / "config/s3_brain_provider_registry.json"))
        self.review_owner = ReviewedLearnedCapabilityAdmissionService(library_repository=create_default_learned_behavior_library_repository())
        self.outcome = self.snapshot = self.artifact = None
        self.review = None
        self.thread = self.worker = None
        self.source_revision = ""
        self.current_revision = lambda: ""
        self.evidence_dir = Path("runs/latest/repair_proposals")
        layout = QVBoxLayout(self)
        self.recognition_repair = RecognitionRepairActions(self)
        layout.addWidget(self.recognition_repair)
        row = QHBoxLayout()
        registry = QPushButton("Provider 注册表…")
        registry.clicked.connect(self.choose_registry)
        self.providers = QComboBox()
        row.addWidget(registry); row.addWidget(self.providers, 1)
        self.configure = QPushButton("Brain Provider 配置…")
        self.configure.clicked.connect(self.configure_provider)
        row.addWidget(self.configure)
        layout.addLayout(row)
        self.cloud_consent = QCheckBox("允许本次安全投影发送至 DeepSeek 官方 API（含目标与节点参数）")
        self.cloud_consent.setToolTip("请确认目标文字和可编辑节点参数不含私密内容。仅发送已有 Authoring 投影及失败诊断，不上传完整蓝图、Memory、源路径或窗口句柄。每次提案重新授权。")
        layout.addWidget(self.cloud_consent)
        self.providers.currentIndexChanged.connect(lambda *_: self.cloud_consent.setChecked(False))
        self.goal = QLineEdit()
        self.goal.setPlaceholderText("本次希望修订的目标；不要包含路径或秘密")
        self.goal.setText("针对原始失败提出最小修订，保持目标、资源和权限；未知效果只能作为假设，不能冒充事实。")
        layout.addWidget(self.goal)
        buttons = QHBoxLayout()
        self.propose = QPushButton("请求 Brain 修订")
        self.accept = QPushButton("接受当前候选用于干运行")
        self.reject = QPushButton("拒绝候选")
        self.test = QPushButton("重新验证（无物理输入）")
        self.cancel = QPushButton("取消提案")
        self.cancel.clicked.connect(self.cancel_proposal)
        for button in (self.propose, self.cancel, self.accept, self.reject, self.test): buttons.addWidget(button)
        layout.addLayout(buttons)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlainText("仅本会话刚完成的正式 Run 可修订。跨进程 Journal 不能恢复 Outcome；请查看原历史，不会自动重跑。")
        layout.addWidget(self.text)
        self.propose.clicked.connect(self.request_proposal)
        self.accept.clicked.connect(lambda: self.decide(True))
        self.reject.clicked.connect(lambda: self.decide(False))
        self.test.clicked.connect(self.request_test)
        self._refresh_providers()
        self._buttons()

    def _buttons(self):
        busy = self.thread is not None
        self.cancel.setEnabled(busy)
        self.propose.setEnabled(bool(self.snapshot and self.providers.count() and not busy))
        pending = bool(self.review and self.review["decision"] == "PENDING" and not busy)
        self.accept.setEnabled(pending); self.reject.setEnabled(pending)
        self.test.setEnabled(bool(self.review and self.review["decision"] == "APPROVED" and not busy))
        self.configure.setEnabled(not busy)

    def _refresh_providers(self):
        from .brain_provider_dialog import model_availability_label
        self.providers.clear()
        for item in self.host.diagnostics()["registered_identities"]:
            label = model_availability_label(self.host, item["provider_id"], item["model_id"])
            self.providers.addItem(f"{item['provider_id']} / {item['model_id']} · {label}", (item["provider_id"], item["model_id"]))
        settings = QSettings()
        identity = (settings.value("s3/brain_provider", "provider.deepseek.api"), settings.value("s3/brain_model", "deepseek-v4-pro"))
        self.select_provider(identity)

    def select_provider(self, identity):
        for index in range(self.providers.count()):
            if tuple(self.providers.itemData(index)) == tuple(identity):
                self.providers.setCurrentIndex(index)
                return

    def configure_provider(self):
        from .brain_provider_dialog import BrainProviderDialog
        identity = self.providers.currentData()
        dialog = BrainProviderDialog(self.host, identity, self)
        accepted = dialog.exec() == QDialog.Accepted
        if accepted:
            identity = dialog.identity()
            settings = QSettings()
            settings.setValue("s3/brain_provider", identity[0])
            settings.setValue("s3/brain_model", identity[1])
        self._refresh_providers()
        self.select_provider(identity)

    def load_registry(self, path):
        self.host = BoundedGoalModelProviderHost.from_registry_file(path)
        self._refresh_providers(); self._buttons()

    def choose_registry(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择已有 Typed Edit Provider 注册表", "config", "JSON (*.json)")
        if path:
            try: self.load_registry(path)
            except Exception as exc: self.text.appendPlainText(str(exc))

    def set_outcome(self, outcome, owner, source_revision, current_revision, *, proposal_store=None):
        result = outcome.result
        self.recognition_repair.set_run(summarize_canonical_run_record(
            outcome.receipt.to_dict(), {"recognition_health": result.recognition_health} if result else {},
        ), proposal_store)
        if self.artifact and Path(outcome.receipt.source_blueprint_path) == Path(self.artifact.blueprint_path):
            from automation_studio.action_effect_verification import terminal_receipt_truth
            truth = terminal_receipt_truth(outcome.receipt.to_dict())
            self.text.appendPlainText("\n新旧结果：\n" + json.dumps({"original": _receipt_summary(self.outcome.receipt.to_dict()),
                "candidate": _receipt_summary(outcome.receipt.to_dict()), "candidate_truth": truth,
                "adoption": "未批准发布；仍需既有 Live / Library 审核" if truth["verified_learning_eligible"] else
                    "执行结果见回执；尚无 VERIFIED 效果证据，不授予 Library 入库资格"}, ensure_ascii=False, indent=2))
            return
        self.outcome, self.owner = outcome, owner
        self.source_revision, self.current_revision = source_revision, current_revision
        self.snapshot = self.artifact = self.review = None
        try:
            project = load_blueprint_v2(outcome.receipt.source_blueprint_path)
            allowed = tuple(sorted({n.spec for n in project.nodes if not n.spec.startswith("resource.")}))
            resource_edges = sum(edge.kind == "resource" for edge in project.edges)
            self.snapshot = load_existing_saved_skill_for_brain_edit(outcome.receipt.source_blueprint_path,
                default_registry(), allowed_authoring_ids=allowed, allow_resource_bindings=bool(resource_edges),
                max_resource_refs=min(16, resource_edges))
            diagnostic = project_existing_skill_failure_for_brain(self.snapshot, outcome, evidence_owner=owner)
            self.text.setPlainText("原始执行摘要（完整证据见运行闭环/失败报告）：\n" + json.dumps({
                "receipt": _receipt_summary(outcome.receipt.to_dict()),
                "failed_nodes": diagnostic.evidence["failed_nodes"],
                "error_code": diagnostic.evidence["error_code"],
                "effect": diagnostic.evidence["terminal_effect"]}, ensure_ascii=False, indent=2))
        except Exception as exc:
            self.snapshot = None
            self.text.setPlainText(f"当前 Run 不可修订：{exc}\n仅接受本会话可重验的失败与既有 EBA 支持范围；不会从 Journal 伪造 Outcome。")
        self._buttons()

    def _current(self):
        if self.current_revision() != self.source_revision:
            raise ValueError("REPAIR_SOURCE_DOCUMENT_CHANGED: 原文档已变化，请勿批准旧候选")

    def request_proposal(self):
        try:
            self._current()
            if self.thread is not None: return
            identity = self.providers.currentData()
            if not self.snapshot or not identity: raise ValueError("请选择可用的 Typed Edit Provider 注册表")
            if identity[0] == "provider.deepseek.api":
                if not self.cloud_consent.isChecked():
                    raise ValueError("本次云端投影尚未授权；请确认目标及可编辑参数可发送给 DeepSeek，再勾选本次授权")
                self.cloud_consent.setChecked(False)
            self.artifact = self.review = None
            target = Path(self.snapshot.blueprint_path).with_name("repair-" + uuid.uuid4().hex + ".blueprint_v2.json")
            self.thread = QThread(self)
            self.worker = _ProposalWorker(self.snapshot, self.outcome, self.owner, self.host, identity, self.goal.text(), target)
            self.worker.moveToThread(self.thread)
            self.thread.started.connect(self.worker.run)
            self.worker.finished.connect(self._proposal_finished)
            self.worker.finished.connect(self.thread.quit)
            self.worker.finished.connect(self.worker.deleteLater)
            self.thread.finished.connect(self._proposal_cleaned)
            self.thread.start(); self._buttons()
        except Exception as exc: self.text.appendPlainText(str(exc))

    def _proposal_finished(self, result):
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        path = self.evidence_dir / ("proposal-" + uuid.uuid4().hex + ".json")
        path.write_text(json.dumps(result["proposal_evidence"], ensure_ascii=False, indent=2), encoding="utf8")
        try:
            self._current()
            if result["error"]: raise ValueError(result["error"])
            self.artifact = result["artifact"]
            self.review = self.review_owner.propose_edit_test_review(self.artifact, proposal_evidence=result["proposal_evidence"])
            self.text.appendPlainText("\n候选（编译通过不等于效果改善）：\n" + json.dumps({
                "source_sha256": self.artifact.identity_before_edit["blueprint_sha256"],
                "candidate_sha256": self.artifact.identity_after_edit["blueprint_sha256"],
                "project_uid": self.artifact.project_uid, "candidate_path": self.artifact.blueprint_path,
                "typed_edits": _edit_lines(self.snapshot, self.artifact.typed_edit.edit_patch),
                "standard_compile_ok": self.artifact.standard_compile_preview_ok,
                "review": self.review["review_id"], "model_evidence": str(path)}, ensure_ascii=False, indent=2))
        except Exception as exc: self.text.appendPlainText("提案未获测试批准：" + str(exc))

    def _proposal_cleaned(self):
        self.thread.deleteLater()
        self.thread = self.worker = None
        self._buttons()

    def decide(self, approve):
        try:
            self._current()
            self.review = self.review_owner.decide_edit_test_review(review_id=self.review["review_id"], artifact=self.artifact, approve=approve)
            self.text.appendPlainText("审阅决定：" + self.review["decision"] + "；仅干运行测试，不授予 Library 或真实输入权限")
        except Exception as exc: self.text.appendPlainText(str(exc))
        self._buttons()

    def request_test(self):
        try:
            self._current()
            self.review_owner.revalidate_edit_test_review(self.review["review_id"], self.artifact)
            self.test_requested.emit(self.artifact, self.review["review_id"], self.review_owner)
        except Exception as exc: self.text.appendPlainText(str(exc))

    def stop_proposal(self):
        if self.thread is None: return True
        self.cancel_proposal()
        self.thread.quit()
        return self.thread.wait(3000)

    def cancel_proposal(self):
        if self.worker is None: return
        self.worker.cancelled = True
        for request in self.worker.requests:
            self.host.cancel_run(str(request.get("run_id") or request["request_id"]), reason="Workbench closing proposal")
