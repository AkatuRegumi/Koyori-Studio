from __future__ import annotations

"""Explicit target/skill review in Gameplay; IPC only, no execution authority."""

import json
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTreeWidget,
    QTreeWidgetItem, QTextEdit, QMessageBox,
)
from automation_studio.ui_qt.gameplay_teaching_candidate import _PracticeControlRequest


_REASONS = {
    "SELECT_TARGET": "请选择当前目标；不会默认选择第一个检测框。",
    "NO_CURRENT_TARGET": "没有新鲜、有效的目标。请先在现有识别入口 Resume Live。",
    "NO_ADMITTED_SKILL": "没有适用于这个目标的已审核技能（NO_ADMITTED_SKILL）。请通过现有技能验证与审核入口补齐；不会把按键绑定当成技能。",
    "READY_FOR_EXPLICIT_CONFIRMATION": "请选择一个技能，检查预期效果后单独授权。预览不授权输入。",
    "TARGET_SKILL_FRESH_SCENE_REQUIRED": "观察已过期，请返回 Live 获取新鲜识别结果。",
    "TARGET_SKILL_FRESH_FRAME_REQUIRED": "画面已过期，请刷新正式观察。",
    "TARGET_SKILL_PROJECT_REQUIRED": "请先打开当前 Project，并配置窗口与识别来源。",
    "TARGET_SKILL_PROJECT_OBSERVATION_MISMATCH": "Project 与 Resident 的观察来源不同，请在现有识别来源入口重新配置。",
    "TARGET_SKILL_SAFETY_OWNER_UNAVAILABLE": "输入安全或健康 Owner 不可用，不能执行。",
    "TARGET_SKILL_DEVICE_HEALTH_REJECTED": "设备健康准入拒绝，不能执行；请读取现有健康状态。",
    "TARGET_SKILL_APPLICATION_BUSY": "已有正式运行占用执行 Owner，请先等待终态。",
    "TARGET_SKILL_PLAYER1_ACTIVE_OR_UNKNOWN": "尚未交还输入控制权，或物理输入观察状态未知。没有授权动作。",
    "TARGET_SKILL_CONFIRMATION_EXPIRED_OR_CONSUMED": "本次预览已过期或已使用，请重新预览；不会重复执行。",
    "OWNER_REQUEST_FAILED": "未取得正式 Owner 回执，请检查 Resident、当前 Project 和观察配置。不会重复提交。",
}


class GameplayTargetSkillDialog(QDialog):
    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("gameplayTargetSkillDialog")
        self.setWindowTitle("当前目标 · 技能预览与单次验证")
        self.resize(760, 660)
        self.preview = {}
        self.busy = False
        self.sequence = 0
        self.requests = set()
        self.run_id = ""
        self.invocation_ref = ""
        self.poll_busy = False
        layout = QVBoxLayout(self)
        self.status = QLabel("读取当前已发布的观察；不抓屏，不运行技能。", self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.targets = QTreeWidget(self)
        self.targets.setObjectName("gameplayTargetSkillTargets")
        self.targets.setHeaderLabels(["当前目标／类别", "位置", "证据帧"])
        self.targets.currentItemChanged.connect(self._target_selected)
        layout.addWidget(self.targets)
        self.skills = QTreeWidget(self)
        self.skills.setObjectName("gameplayTargetSkillCandidates")
        self.skills.setHeaderLabels(["已审核技能", "版本", "审核状态"])
        self.skills.currentItemChanged.connect(self._skill_selected)
        layout.addWidget(self.skills)
        self.effect = QLabel("预期效果：尚未选择技能。", self)
        self.effect.setWordWrap(True)
        layout.addWidget(self.effect)
        row = QHBoxLayout()
        self.refresh_button = QPushButton("刷新目标预览", self)
        self.refresh_button.setObjectName("gameplayTargetSkillRefresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.execute_button = QPushButton("执行一次并验证…", self)
        self.execute_button.setObjectName("gameplayTargetSkillExecute")
        self.execute_button.setEnabled(False)
        self.execute_button.clicked.connect(self.execute_once)
        self.stop_button = QPushButton("停止本次运行", self)
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_run)
        self.cancel_button = QPushButton("取消本次授权／运行", self)
        self.cancel_button.clicked.connect(self.cancel)
        for widget in (self.refresh_button, self.execute_button, self.stop_button, self.cancel_button):
            row.addWidget(widget)
        layout.addLayout(row)
        self.evidence = QTextEdit(self)
        self.evidence.setObjectName("gameplayTargetSkillEvidence")
        self.evidence.setReadOnly(True)
        self.evidence.setPlaceholderText("正式结果与技术证据；APPLIED／执行完成不代表效果已验证。")
        layout.addWidget(self.evidence)
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(500)
        self.poll_timer.timeout.connect(self.poll)
        self.refresh()

    def _request(self, callback, receive):
        def bounded_request():
            try:
                return callback()
            except (ValueError, RuntimeError, OSError) as exc:
                code = next((code for code in _REASONS if code in str(exc)), "OWNER_REQUEST_FAILED")
                return {"ok": False, "reason": code, "error_type": type(exc).__name__}
        worker = _PracticeControlRequest(bounded_request, self)
        self.requests.add(worker)
        worker.received.connect(receive)
        worker.finished.connect(lambda: self.requests.discard(worker))
        worker.start()

    def refresh(self):
        if self.busy:
            return
        self.sequence += 1
        sequence = self.sequence
        self.invocation_ref = ""
        self.preview = {}
        self.execute_button.setEnabled(False)
        self.skills.clear()
        self._request(lambda: self.controller.preview_gameplay_target_skills(),
            lambda value: self._receive_preview(value, sequence, populate=True))

    def _receive_preview(self, value, sequence, *, populate=False):
        if sequence != self.sequence or self.busy:
            return
        self.preview = value
        reason = str(value.get("reason", "UNKNOWN"))
        self.status.setText(_REASONS.get(reason, "当前不能执行：" + reason))
        self.evidence.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
        if populate:
            self.targets.blockSignals(True)
            self.targets.clear()
            for target in value.get("targets", []):
                item = QTreeWidgetItem([target["display_name"], str(target["position"]), str(target["frame_id"])])
                item.setData(0, Qt.ItemDataRole.UserRole, target["target_ref"])
                self.targets.addTopLevelItem(item)
            self.targets.setCurrentItem(None)
            self.targets.blockSignals(False)
        self.skills.clear()
        for skill in value.get("skills", []):
            item = QTreeWidgetItem([skill["display_name"], skill["revision"], skill["admission_state"]])
            item.setData(0, Qt.ItemDataRole.UserRole, skill)
            self.skills.addTopLevelItem(item)
        self.skills.setCurrentItem(None)
        self.execute_button.setEnabled(False)

    def _target_selected(self, item, _previous=None):
        if self.busy or item is None:
            return
        self.sequence += 1
        sequence = self.sequence
        target_ref = item.data(0, Qt.ItemDataRole.UserRole)
        self.preview = {}
        self.skills.clear()
        self.execute_button.setEnabled(False)
        self._request(lambda: self.controller.preview_gameplay_target_skills(target_ref=target_ref),
            lambda value: self._receive_preview(value, sequence))

    def _skill_selected(self, item, _previous=None):
        skill = item.data(0, Qt.ItemDataRole.UserRole) if item else {}
        direction = skill.get("control_semantics", {}).get("description", "尚未证明动作具备目标定向能力。")
        self.effect.setText("预期效果：" + json.dumps(skill.get("expected_effect", {}), ensure_ascii=False)
                            + "\n" + direction + "选中目标本身不授予瞄准能力，也不证明命中或整体任务完成。")
        self.execute_button.setEnabled(bool(skill and self.preview.get("ready") and not self.busy))

    def execute_once(self):
        item = self.skills.currentItem()
        if self.busy or not item or not self.preview.get("ready"):
            return
        skill = item.data(0, Qt.ItemDataRole.UserRole)
        preview_ref = self.preview["preview_ref"]
        question = (f"目标：{self.preview['selected_target']['display_name']}\n技能：{skill['display_name']}\n"
            f"预期效果：{json.dumps(skill['expected_effect'], ensure_ascii=False)}\n"
            + skill.get("control_semantics", {}).get("description", "未证明动作具备目标定向能力。") + "\n"
            "只授权这一次真实输入，最长 5 秒，可能激活当前精确绑定窗口。请在确认后交还键鼠控制；不会自动重试、继续下一技能或写入记忆。")
        if QMessageBox.question(self, "授权执行一次并验证", question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.busy = True
        self.invocation_ref = preview_ref
        self.run_id = ""
        self.execute_button.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self.targets.setEnabled(False)
        self.skills.setEnabled(False)
        self.status.setText("本次授权已发送；等待 Player-1 交还控制与正式准入。尚不表示执行或效果成功。")
        self.poll_timer.start()
        self._request(lambda: self.controller.invoke_gameplay_target_skill_once(preview_ref=preview_ref,
            skill_ref=skill["skill_ref"], operator_confirmed_real_input=True),
            lambda result: self._completed(result, preview_ref))

    def poll(self):
        if self.poll_busy or not self.busy:
            return
        self.poll_busy = True
        invocation_ref = self.invocation_ref
        def receive(value):
            self.poll_busy = False
            if invocation_ref != self.invocation_ref:
                return
            result = value.get("result", {})
            self.run_id = result.get("run_id", "")
            self.stop_button.setEnabled(bool(self.run_id and not value.get("finished")))
            if value.get("finished"):
                self._completed(result, invocation_ref)
            elif value.get("expired") and not value.get("claimed"):
                self._completed({"status": "NOT_EXECUTED", "reason": "TARGET_SKILL_CONFIRMATION_EXPIRED_OR_CONSUMED"}, invocation_ref)
        self._request(lambda: self.controller.gameplay_target_skill_status(preview_ref=invocation_ref), receive)

    def _completed(self, result, invocation_ref):
        if invocation_ref != self.invocation_ref:
            return
        if result.get("reason") == "OWNER_REQUEST_FAILED" and self.busy:
            self.status.setText("未取得调用回执，继续读取同一次请求的 Owner 状态；不会重新提交。可以取消本次授权。")
            return
        if result.get("submitted") and not result.get("run") and self.busy:
            self.status.setText("等待这次运行的正式终态与输入释放回执；仍可停止／取消，不会重复提交。")
            return
        self.poll_timer.stop()
        self.busy = False
        self.run_id = result.get("run_id", "")
        self.stop_button.setEnabled(False)
        self.refresh_button.setEnabled(True)
        self.targets.setEnabled(True)
        self.skills.setEnabled(True)
        self.execute_button.setEnabled(False)
        self.preview["ready"] = False
        input_text = "输入已发出" if result.get("executed") else "未证明输入已发出"
        instance_text = ("选定实例效果已确认" if result.get("selected_instance_effect", {}).get("state") == "CONFIRMED"
                         else "选定实例效果未确认")
        self.status.setText(input_text + "；" + instance_text + "；整体任务未在此评估。\n" +
            str(result.get("status", "EFFECT_UNKNOWN")) + " · " +
            _REASONS.get(result.get("reason"), str(result.get("reason", "回执未取得，请读取正式运行状态，勿重复授权。"))))
        self.evidence.setPlainText(json.dumps(result, ensure_ascii=False, indent=2))

    def stop_run(self):
        if self.run_id:
            self._request(lambda: self.controller.command_application_run(run_id=self.run_id,
                command="stop", reason="explicit target skill Stop"),
                lambda result: self.status.setText("Stop 请求已发送，等待正式终态和释放回执。"))

    def cancel(self):
        ref = self.preview.get("preview_ref")
        self.execute_button.setEnabled(False)
        self.preview["ready"] = False
        if ref:
            self._request(lambda: self.controller.cancel_gameplay_target_skill(preview_ref=ref),
                lambda result: self.status.setText("取消请求已发送；正式清单与终态以 Owner 回执为准。"))

    def closeEvent(self, event):
        self.poll_timer.stop()
        self.cancel()
        super().closeEvent(event)
