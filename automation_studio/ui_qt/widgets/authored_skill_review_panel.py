"""Same-session Workbench view of the existing source-neutral Review owner."""
import uuid

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QPushButton, QPlainTextEdit, QMessageBox, QDialog, QDialogButtonBox,
)
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.learned_behavior_library import create_default_learned_behavior_library_repository
from automation_studio.product_run_viewmodel import freeze_value, thaw_value
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService

SEMANTIC_FIELDS = ("intent_family", "intent_signature", "preconditions", "effect_signature",
                   "verification", "applicability", "side_effect_policy")


def show_authored_skill_run_review(controller, run_id, parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("真实效果验证 · 审阅发布")
    layout = QVBoxLayout(dialog)
    panel = AuthoredSkillReviewPanel(dialog, resident_controller=controller)
    panel.set_resident_run(run_id)
    layout.addWidget(panel)
    close = QDialogButtonBox(QDialogButtonBox.Close)
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.resize(760, 540)
    dialog.exec()
    dialog.deleteLater()


class AuthoredSkillReviewPanel(QWidget):
    def __init__(self, parent=None, *, resident_controller=None):
        super().__init__(parent)
        self.owner = self.outcome = self.candidate = None
        self.resident_controller = resident_controller
        self.review = (None if resident_controller else ReviewedLearnedCapabilityAdmissionService(
            library_repository=create_default_learned_behavior_library_repository()))
        layout = QVBoxLayout(self)
        self.exports = QComboBox(self)
        layout.addWidget(self.exports)
        row = QHBoxLayout()
        self.prepare = QPushButton("准备当前 Run 的技能入库候选", self)
        self.publish = QPushButton("审阅并发布至 Library…", self)
        row.addWidget(self.prepare); row.addWidget(self.publish)
        layout.addLayout(row)
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        layout.addWidget(self.text)
        self.prepare.clicked.connect(self.propose)
        self.publish.clicked.connect(self.approve)
        self.exports.currentIndexChanged.connect(self.show_export)
        self.set_outcome(None, None)

    def set_outcome(self, outcome, owner):
        self.outcome, self.owner, self.candidate = outcome, owner, None
        receipt = None
        if outcome is not None:
            try:
                receipt = owner.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt.to_dict())
            except (ValueError, OSError) as exc:
                self._show_receipt(None)
                self.text.setPlainText(f"当前 Run 不可用于审阅：{exc}")
                return
        self._show_receipt(receipt)

    def set_resident_run(self, run_id):
        try:
            snapshot = self.resident_controller.run_snapshot(run_id=run_id)
            if not snapshot["found"]:
                raise ValueError("Resident 未找到此 Run")
            self._show_receipt(thaw_value(freeze_value(snapshot["run"].get("receipt_summary", []))))
        except (RuntimeError, ValueError, OSError) as exc:
            self._show_receipt(None)
            self.text.setPlainText(f"当前 Run 不可用于审阅：{exc}")

    def _show_receipt(self, receipt):
        self.receipt = receipt
        self.candidate = None
        self.prepare.setEnabled(False); self.publish.setEnabled(False)
        self.exports.clear()
        if not receipt:
            self.text.setPlainText("先通过普通 Canonical 运行获得本会话真实回执。历史 JSON 和 DRY_RUN_TEST_ONLY 不能替代入库资格。")
            return
        try:
            project = load_blueprint_v2(receipt["source_blueprint_path"])
            for export in project.project_capability_exports:
                if export.enabled and (export.metadata.get("computer_use_review_goal")
                                       or all(key in export.metadata for key in SEMANTIC_FIELDS)):
                    self.exports.addItem(export.display_name or export.capability_id, export)
            if not self.exports.count():
                self.text.setPlainText("当前 Saved Blueprint 未声明可审阅的 Capability Export/正式语义。请使用已作者化的技能配置；不会从结果猜测技能。")
                return
            self.prepare.setEnabled(True)
            self.show_export()
        except (ValueError, OSError) as exc:
            self.text.setPlainText(f"当前 Run 不可用于审阅：{exc}")

    def show_export(self):
        self.candidate = None
        self.publish.setEnabled(False)
        export = self.exports.currentData()
        if export is None or not self.receipt:
            return
        receipt = self.receipt
        cleanup = receipt.get("terminal_cleanup_receipt") or {}
        self.text.setPlainText(
            f"技能：{export.display_name} / {export.capability_id}\n{export.description}\n"
            f"Run：{receipt['run_id']}\n文件：{receipt['source_blueprint_path']}\nSHA：{receipt['source_blueprint_sha256']}\n"
            f"终态：{receipt.get('run_state')} / 效果：{receipt.get('semantic_verification', {}).get('state')}\n"
            f"Cleanup：{cleanup.get('cleanup_complete')} / Release：{cleanup.get('terminal_input_release_confirmed')}\n"
            f"人工准备：{export.metadata.get('operator_preparation', '按声明准备，不推断未观察事实。')}\n"
            f"前提：{export.metadata.get('preconditions', [])}\n效果：{export.metadata.get('effect_signature', receipt.get('semantic_verification', {}).get('source', ''))}\n"
            "资格流程：已执行记录 → 候选导出 → 已保存蓝图 → 真实效果验证并人工发布。"
            "\n识别回放需在蓝图中声明效果验证节点并成功实跑。")

    def propose(self):
        try:
            export = self.exports.currentData()
            receipt = self.receipt
            if self.resident_controller is not None:
                self.candidate = self.resident_controller.prepare_saved_run_review(
                    run_id=receipt["run_id"], capability_id=export.capability_id)
            else:
                self.candidate = self.review.propose_saved_run(
                    run_ref=receipt["run_id"], capability_id=export.capability_id, evidence_owner=self.owner)
            self.text.appendPlainText(f"\n候选：{self.candidate['candidate_id']}\nHash：{self.candidate['candidate_hash']}\n资格：{self.candidate['execution_qualification']}")
            settings = receipt.get("execution_settings", {})
            live = settings.get("self_check") is False and (
                (settings.get("real_input") is True and settings.get("dry_run") is False)
                or settings.get("real_perception") is True or settings.get("approved_target_preparation") is True)
            self.publish.setEnabled(bool(self.candidate["execution_qualification"]["verified_learning_eligible"] and live))
            if not live:
                self.text.appendPlainText("缺少正式 Live 输入/观察资格；候选可保留，不能发布。")
        except (RuntimeError, ValueError, OSError) as exc:
            self.text.appendPlainText(f"候选未接受：{exc}")

    def approve(self):
        candidate = self.candidate
        if candidate is None:
            return
        answer = QMessageBox.question(self, "独立审阅技能发布", self.text.toPlainText()
            + "\n\n确认发布这个精确候选到 Library？不执行技能、不授予输入、不改原文件。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            self.text.appendPlainText("本次未批准发布；Library 未改变。")
            return
        try:
            review = dict(candidate_id=candidate["candidate_id"],
                expected_candidate_hash=candidate["candidate_hash"], human_review_confirmed=True,
                review_ref="workbench.library." + uuid.uuid4().hex)
            result = (self.resident_controller.approve_saved_run_review(**review)
                      if self.resident_controller is not None else
                      self.review.approve_authored_candidate(**review, evidence_owner=self.owner))
            self.publish.setEnabled(False)
            self.text.appendPlainText(f"发布结果：{result}")
        except (RuntimeError, ValueError, OSError) as exc:
            self.text.appendPlainText(f"发布被正式 Owner 拒绝：{exc}")
