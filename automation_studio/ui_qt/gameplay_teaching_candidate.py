from __future__ import annotations

"""GTW3 review form inside Gameplay's existing teaching inspector, no execution."""

from dataclasses import asdict
from pathlib import Path
import uuid
import json
import threading

from PySide6.QtCore import QObject, QTimer, Signal, QEvent

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QPushButton, QLabel, QComboBox,
    QCheckBox, QSpinBox, QDoubleSpinBox, QFileDialog, QTreeWidget, QTreeWidgetItem,
    QMessageBox, QInputDialog,
)

from automation_studio.gameplay_teaching_blueprint_candidate import (
    GameplayTeachingBlueprintCandidate, TeachingCandidateBindings, STATE_LABELS, resource_choices,
)
from automation_studio.gameplay_spatial_teaching import spatial_authoring_limits

ACTION_LABELS = {"move_up": "向上移动", "move_down": "向下移动", "move_left": "向左移动",
    "move_right": "向右移动", "attack": "攻击", "interact": "交互", "dodge": "躲避",
    "open_inventory": "打开物品栏", "open_menu": "打开菜单", "use_potion": "使用补给"}


class _PracticeControlRequest(QObject):
    """Only a blocking Resident control request; owns no runtime or authority."""
    received = Signal(object)
    finished = Signal()

    def __init__(self, callback, parent):
        super().__init__(parent)
        self.callback = callback

    def start(self):
        threading.Thread(target=self.run, name="gameplay-practice-control-request", daemon=True).start()

    def run(self):
        try:
            result = self.callback()
        except Exception as exc:
            result = {"ok": False, "reason": str(exc)}
        try:
            self.received.emit(result)
            self.finished.emit()
        except RuntimeError:
            pass  # Qt closed; execution/cleanup remain owned by Resident.


class GameplayTeachingCandidateWidget(QWidget):
    def __init__(self, inspector):
        super().__init__(inspector)
        self.inspector = inspector
        self.candidate = None
        self.target_path = None
        self.setObjectName("gameplayTeachingCandidate")
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.create_button = QPushButton("根据这段教学创建技能候选", self)
        self.create_button.setObjectName("gameplayTeachingCreateCandidate")
        self.create_button.clicked.connect(self.create_from_saved)
        self.open_button = QPushButton("重新打开候选…", self)
        self.open_button.clicked.connect(self.open_candidate)
        row.addWidget(self.create_button); row.addWidget(self.open_button); layout.addLayout(row)
        self.status = QLabel("教学文字不是按键事实；编译后须明确授权试跑、后验验证及人工审核入库。", self)
        self.status.setWordWrap(True); layout.addWidget(self.status)
        self.evidence_tree = QTreeWidget(self)
        self.evidence_tree.setHeaderLabels(["教学／绑定／编译", "正式来源与限制"])
        self.evidence_tree.setMaximumHeight(240)
        layout.addWidget(self.evidence_tree)
        self.resources_button = QPushButton("选择正式资源蓝图…", self)
        self.resources_button.setToolTip("复用标准 Blueprint 的资源配置；不自动制造识别器或按键映射。")
        self.resources_button.clicked.connect(self.select_resources)
        layout.addWidget(self.resources_button)
        self.resource_editor_button = QPushButton("在现有 Blueprint Studio 补充正式资源…", self)
        self.resource_editor_button.setEnabled(callable(inspector.host.open_blueprint))
        self.resource_editor_button.clicked.connect(lambda: self._open_blueprint(None))
        layout.addWidget(self.resource_editor_button)
        form = QFormLayout()
        self.mechanic = QComboBox(self)
        form.addRow("作者化范围", self.mechanic)
        self.record_boxes = []
        for label in ("触发教学", "动作教学", "结果教学"):
            combo = QComboBox(self); self.record_boxes.append(combo); form.addRow(label, combo)
        self.trigger = QComboBox(self); self.result = QComboBox(self); self.action = QComboBox(self)
        self.trigger.setObjectName("gameplayCandidateTrigger")
        self.result.setObjectName("gameplayCandidateResult")
        self.action.setObjectName("gameplayCandidateAction")
        self.trigger_op, self.result_op = QComboBox(self), QComboBox(self)
        from automation_studio.nodes.builtin import default_registry
        registry = default_registry()
        labels = {"eq": "等于", "==": "等于", "ne": "不等于", "!=": "不等于", "gt": "大于", ">": "大于",
            "gte": "大于等于", ">=": "大于等于", "lt": "小于", "<": "小于", "lte": "小于等于", "<=": "小于等于",
            "changed": "发生变化", "truthy": "为真", "falsy": "为假", "contains": "包含"}
        for combo, spec_id, parameter in ((self.trigger_op, "logic.scene_state_path_condition", "operator"),
                (self.result_op, "controller.bounded_verified_action_task", "verification_operator")):
            for value in next(p for p in registry.get(spec_id).params if p.name == parameter).choices:
                combo.addItem(labels.get(value, value), value)
        self.trigger_bool, self.result_bool = QComboBox(self), QComboBox(self)
        for combo in (self.trigger_bool, self.result_bool): combo.addItem("是／存在", True); combo.addItem("否／不存在", False)
        self.trigger_number, self.result_number = QDoubleSpinBox(self), QDoubleSpinBox(self)
        for spin in (self.trigger_number, self.result_number): spin.setRange(-1e9, 1e9); spin.setDecimals(4)
        for label, path, op, boolean, number in (("感知前置条件", self.trigger, self.trigger_op, self.trigger_bool, self.trigger_number),
                ("后验观察条件", self.result, self.result_op, self.result_bool, self.result_number)):
            form.addRow(label, path)
            row = QHBoxLayout(); row.addWidget(op); row.addWidget(boolean); row.addWidget(number); form.addRow("期望", row)
            path.currentIndexChanged.connect(self._field_changed)
        form.addRow("已配置的语义动作", self.action)
        self.targetless = QCheckBox("该动作不使用屏幕坐标；录像框选仅作证据", self)
        form.addRow(self.targetless)
        self.timing = QComboBox(self)
        for label, value in (("请选择时机；录像不提供实际按键时机", ""), ("立即重新观察并判断触发", "immediate"),
                ("等待后重新观察，再判断触发", "wait_reobserve")): self.timing.addItem(label, value)
        form.addRow("时序约束", self.timing)
        self.wait_ms, self.press_ms, self.timeout_ms = QSpinBox(self), QSpinBox(self), QSpinBox(self)
        self.wait_ms.setRange(0, 10000); self.press_ms.setRange(1, 10000); self.press_ms.setValue(60)
        self.timeout_ms.setRange(1, 120000); self.timeout_ms.setValue(3000)
        for label, spin in (("等待毫秒", self.wait_ms), ("动作持续毫秒", self.press_ms), ("验证总时限毫秒", self.timeout_ms)): form.addRow(label, spin)
        self.confirm = QCheckBox("我确认教学与以上正式条件、动作及验证契约的对应关系", self)
        self.confirm.setObjectName("gameplayCandidateHumanConfirm")
        form.addRow(self.confirm); layout.addLayout(form)
        self.compile_button = QPushButton("审核并生成／重新编译候选", self)
        self.compile_button.setObjectName("gameplayCandidateCompile")
        self.compile_button.clicked.connect(self.build_candidate)
        self.save_button = QPushButton("保存 Blueprint v2 候选…", self)
        self.save_button.setObjectName("gameplayCandidateSave")
        self.save_button.clicked.connect(self.save_candidate)
        row = QHBoxLayout(); row.addWidget(self.compile_button); row.addWidget(self.save_button); layout.addLayout(row)
        self.blueprint_button = QPushButton("在现有 Blueprint Studio 查看已保存候选…", self)
        self.blueprint_button.clicked.connect(lambda: self._open_blueprint(self.target_path))
        self.blueprint_button.setEnabled(False)
        layout.addWidget(self.blueprint_button)
        self.practice_controller = getattr(inspector.host, "practice_controller", None)
        self.practice_result, self.practice_run_id, self._practice_worker = None, "", None
        self.export_button = QPushButton("保存可验证的技能蓝图…", self)
        self.export_button.setObjectName("gameplayCandidatePracticeExport")
        self.export_button.clicked.connect(self.export_for_practice)
        self.verify_button = QPushButton("验证此技能 · 明确授权试跑…", self)
        self.verify_button.setObjectName("gameplayCandidateVerify")
        self.verify_button.clicked.connect(self.verify_candidate)
        self.observe_button = QPushButton("使用此技能的观察配置 · 只读", self)
        self.observe_button.clicked.connect(self.configure_practice_observation)
        self.cancel_button = QPushButton("取消本次正式运行", self)
        self.cancel_button.clicked.connect(self.cancel_practice)
        self.admit_button = QPushButton("人工审核并入库…", self)
        self.admit_button.setObjectName("gameplayCandidateAdmit")
        self.admit_button.clicked.connect(self.approve_practice)
        for button in (self.export_button, self.observe_button, self.verify_button, self.cancel_button, self.admit_button):
            layout.addWidget(button); button.setEnabled(False)
        self.practice_status = QLabel("未试跑；录像与编译不证明动作成功。", self)
        self.practice_status.setWordWrap(True); layout.addWidget(self.practice_status)
        self._practice_timer = QTimer(self)
        self._practice_timer.setInterval(400)
        self._practice_timer.timeout.connect(self._poll_practice)
        self._filling = False
        self._form_widgets = [self.mechanic, *self.record_boxes, self.trigger, self.result, self.action, self.trigger_op, self.result_op,
            self.trigger_bool, self.result_bool, self.trigger_number, self.result_number, self.targetless,
            self.timing, self.wait_ms, self.press_ms, self.timeout_ms, self.confirm]
        for widget in self._form_widgets:
            signal = (widget.currentIndexChanged if isinstance(widget, QComboBox) else
                widget.stateChanged if isinstance(widget, QCheckBox) else widget.valueChanged)
            signal.connect(self._modified)
        self.retire()

    def retire(self):
        if self._practice_worker: self.cancel_practice()
        self.candidate, self.target_path = None, None
        self.evidence_tree.clear()
        self.blueprint_button.setEnabled(False)
        for widget in [*self._form_widgets, self.resources_button, self.compile_button, self.save_button]: widget.setEnabled(False)
        self.export_button.setEnabled(False); self.verify_button.setEnabled(False)
        self.observe_button.setEnabled(False)
        self.admit_button.setEnabled(False)

    def create_from_saved(self):
        inspector, host = self.inspector, self.inspector.host
        if inspector._dirty or inspector.mechanic_editor._dirty:
            self.status.setText("有未保存的教学修改；请先保存或重载。候选不会读取临时文本。")
            return
        try:
            if host.session is None or not host._active_sequence_id: raise ValueError("请明确选择一段已保存的录像")
            self.candidate = GameplayTeachingBlueprintCandidate(host.session.store.root,
                host.session.project.project_id, host._active_sequence_id)
            self.target_path = None
            self._fill()
        except Exception as exc: self.retire(); self.status.setText(str(exc))

    def _fill(self):
        self._filling = True
        for widget in [*self._form_widgets, self.resources_button, self.compile_button]: widget.setEnabled(True)
        self.save_button.setEnabled(self.candidate.project is not None and self.candidate.state != "STALE")
        self.blueprint_button.setEnabled(bool(self.target_path and callable(self.inspector.host.open_blueprint)))
        b = self.candidate.bindings
        self.mechanic.clear(); self.mechanic.addItem("独立三轨单技能（不表示完整机制）", "")
        for item in self.candidate.evidence.get("mechanics", []):
            m = item["mechanic"]
            self.mechanic.addItem(f"{m['name']} · 完整 {len(m['phases'])} 阶段", m["mechanic_id"])
        self.mechanic.setCurrentIndex(max(0, self.mechanic.findData(b.mechanic_id)))
        for combo, kind, rid in zip(self.record_boxes, ("observation", "danger_action", "result_verification"),
                (b.observation_record, b.action_record, b.result_record)):
            combo.clear(); combo.addItem("请选择已保存教学", "")
            for item in self.candidate.evidence["records"]:
                record = item["record"]
                if record["kind"] == kind: combo.addItem(record["description"] + " · " + record["review_status"], record["record_id"])
            combo.setCurrentIndex(max(0, combo.findData(rid)))
        self._populate_resources(resource_choices(self.candidate.seed_path) if self.candidate.seed_path else None)
        for widget, value in ((self.trigger, b.trigger_path), (self.result, b.verification_path), (self.action, b.semantic_action),
                (self.trigger_op, b.trigger_operator), (self.result_op, b.verification_operator), (self.timing, b.timing)):
            widget.setCurrentIndex(max(0, widget.findData(value)))
        for boolean, number, value in ((self.trigger_bool, self.trigger_number, b.trigger_expected),
                (self.result_bool, self.result_number, b.verification_expected)):
            if type(value) is bool: boolean.setCurrentIndex(boolean.findData(value))
            else: number.setValue(value)
        self.wait_ms.setValue(b.wait_ms); self.press_ms.setValue(b.press_ms); self.timeout_ms.setValue(b.timeout_ms)
        self.targetless.setChecked(b.targetless_confirmed); self.confirm.setChecked(b.human_confirmed)
        self._filling = False
        self._field_changed(); self._show_evidence()

    def _populate_resources(self, choices):
        for combo in (self.trigger, self.result, self.action): combo.clear(); combo.addItem("未绑定", "")
        if choices:
            for item in choices["paths"]:
                for combo in (self.trigger, self.result):
                    combo.addItem(item["label"] + " · " + ("存在判定" if item["kind"] == "presence_flag" else "数值测量"), item["path"])
                    combo.setItemData(combo.count() - 1, item["kind"], 257)
            for item in choices["actions"]:
                self.action.addItem(ACTION_LABELS.get(item["semantic_action"], item["semantic_action"]) +
                    " → " + item["binding"] + " / " + item["action_mode"], item["semantic_action"])

    def select_resources(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择正式资源蓝图（仅资源配置）", "", "Blueprint v2 (*.json)")
        if not path: return
        try:
            choices = self.candidate.select_resources(path)
            self._filling = True; self._populate_resources(choices); self.confirm.setChecked(False); self._filling = False
            self._modified(); self._field_changed(); self._show_evidence()
        except Exception as exc: self.status.setText("正式资源不可用：" + str(exc))

    def _field_changed(self, *_args):
        for path, boolean, number in ((self.trigger, self.trigger_bool, self.trigger_number), (self.result, self.result_bool, self.result_number)):
            numeric = path.currentData(257) == "scalar_measurement"
            boolean.setVisible(not numeric); number.setVisible(numeric)

    def _modified(self, *_args):
        if self._filling or self.candidate is None: return
        self.candidate.compile_result = None
        self.candidate.state = "BINDINGS_MISSING"
        self.save_button.setEnabled(False)
        self.export_button.setEnabled(False); self.verify_button.setEnabled(False); self.admit_button.setEnabled(False)
        self.observe_button.setEnabled(False)
        self.practice_result = None
        self.status.setText("绑定已编辑；旧编译资格已撤销，请重新审核并编译。")

    def _bindings(self):
        expected = lambda path, boolean, number: number.value() if path.currentData(257) == "scalar_measurement" else boolean.currentData()
        return TeachingCandidateBindings(*(combo.currentData() or "" for combo in self.record_boxes),
            trigger_path=self.trigger.currentData() or "", trigger_operator=self.trigger_op.currentData(),
            trigger_expected=expected(self.trigger, self.trigger_bool, self.trigger_number), semantic_action=self.action.currentData() or "",
            verification_path=self.result.currentData() or "", verification_operator=self.result_op.currentData(),
            verification_expected=expected(self.result, self.result_bool, self.result_number), timing=self.timing.currentData(),
            wait_ms=self.wait_ms.value(), press_ms=self.press_ms.value(), timeout_ms=self.timeout_ms.value(),
            targetless_confirmed=self.targetless.isChecked(), human_confirmed=self.confirm.isChecked(),
            mechanic_id=self.mechanic.currentData() or "")

    def build_candidate(self):
        if self.candidate is None: return
        if self.inspector._dirty or self.inspector.mechanic_editor._dirty:
            self.status.setText("有未保存教学修改；请先保存或重载，再重新创建候选。")
            self.save_button.setEnabled(False)
            return
        try:
            target = self.target_path or (self.candidate.seed_path.parent if self.candidate.seed_path else self.candidate.dataset_root.parent) / "teaching_candidate.blueprint_v2.json"
            self.candidate.build(self._bindings(), target_path=target)
            self.save_button.setEnabled(self.candidate.project is not None)
            self._show_evidence()
        except Exception as exc:
            self.candidate.state, self.candidate.compile_result = "STALE", None
            self.candidate.gaps = [str(exc)]; self.save_button.setEnabled(False); self._show_evidence()

    def _show_evidence(self):
        c = self.candidate
        self.evidence_tree.clear()
        source = QTreeWidgetItem(self.evidence_tree, ["教学证据", f"Dataset {c.evidence['dataset_project_id']} · rev {c.evidence['dataset_revision']}"])
        QTreeWidgetItem(source, ["录制段", c.evidence["sequence_id"]])
        from automation_studio.gameplay_mechanic_teaching import GameplayMechanicTeaching, mechanic_authoring_gaps
        for item in c.evidence.get("mechanics", []):
            mechanic = GameplayMechanicTeaching.from_dict(item["mechanic"])
            node = QTreeWidgetItem(source, [mechanic.name, f"完整 {len(mechanic.phases)} 阶段 · rev {mechanic.revision} · 人工证据"])
            for index, phase in enumerate(mechanic.phases, 1):
                row = QTreeWidgetItem(node, [f"阶段 {index} · {phase.name}", phase.review_status + " / " + phase.evidence_state])
                QTreeWidgetItem(row, ["Frame／PTS", f"{phase.start.frame_id} ({phase.start.pts_us}) → {phase.end.frame_id} ({phase.end.pts_us})"])
                QTreeWidgetItem(row, ["承接", mechanic.phases[index-2].name if index > 1 else "起始阶段；不凭顺序批准进入"])
                for label, text in (("进入", phase.entry_note), ("建议动作", phase.action_note), ("转场", phase.transition_note),
                        ("成功说明", phase.success_note), ("未知", phase.uncertainty_note), ("预警", phase.warning_status)):
                    QTreeWidgetItem(row, [label, text])
                for ref in phase.records: QTreeWidgetItem(row, ["教学引用 · " + ref.kind, ref.record_id + f" / rev {ref.revision}"])
                for ref in phase.transition_frames: QTreeWidgetItem(row, ["转场帧", f"{ref.frame_id} / PTS {ref.pts_us}µs"])
                if phase.action_target_object_id:
                    obj = next(o for o in mechanic.objects if o.object_id == phase.action_target_object_id)
                    QTreeWidgetItem(row,["建议动作目标",obj.name+"（历史对象，不是实时 ActionTarget）"])
                for region in phase.regions:
                    obj = next(o for o in mechanic.objects if o.object_id == region.object_id)
                    QTreeWidgetItem(row, ["区域 · " + obj.name, region.role + " / " + str(len(region.frame_ids)) + " 个真实帧；不是实时目标"])
                    for sample in obj.samples:
                        if sample.frame_id not in region.frame_ids or sample.mask is None: continue
                        stats = sample.mask.summary()
                        mask_row = QTreeWidgetItem(row,[obj.name+" · Mask",f"{sample.frame_id} / PTS {sample.pts_us}µs / {sample.review}"])
                        QTreeWidgetItem(mask_row,["覆盖",f"人工标注 {stats['marked_pixels']}px / 推断 {stats['inferred_pixels']}px / 未知 {stats['unknown_pixels']}px"])
                        QTreeWidgetItem(mask_row,["完整性",sample.mask.sha256+f" / 压缩 {stats['compressed_bytes']}B"])
                        QTreeWidgetItem(mask_row,["安全限制","屏幕外与未涂抹均 UNKNOWN；推断不等于观察；离线 Mask 不是实时 ActionTarget 或已验证安全区"])
                QTreeWidgetItem(row, ["正式资源绑定", "尚无此阶段的独立实时条件／语义动作／转场后验绑定；全局单技能绑定不能替代阶段"])
            for gap in mechanic_authoring_gaps(mechanic): QTreeWidgetItem(node, ["作者化缺口", gap])
        for item in c.evidence["records"]:
            r = item["record"]
            row = QTreeWidgetItem(source, [r["description"], f"{r['record_id']} · rev {r['revision']} · {r['review_status']}"])
            QTreeWidgetItem(row, ["帧／PTS", f"{r['start_frame_id']} → {r['end_frame_id']} / {item['start_pts_us']} → {item['end_pts_us']} µs"])
            for label, edge in (("起始来源", "start"), ("结束来源", "end")):
                frame = item["source_" + edge + "_frame"]
                provenance = QTreeWidgetItem(row, [label, frame["source_kind"] + " · " + frame["content_sha256"]])
                capture = item["video_" + edge + "_capture"]
                if capture:
                    QTreeWidgetItem(provenance, ["原始采集 Frame ID／发布序列", f"{capture[2]} / {capture[3]}"])
                QTreeWidgetItem(provenance, ["采集时间", str(item["capture_" + edge]) + "（历史证据，不代表当前 freshness）"])
            QTreeWidgetItem(row, ["人工建议／成功说明", r["suggestion"] + " / " + r["success_note"]])
            QTreeWidgetItem(row, ["空间证据", str(r["region"]) + "（不会自动作为实时动作坐标）"])
            spatial = QTreeWidgetItem(row, ["空间关键帧", str(len(r.get("spatial_keyframes", []))) + " 个；仅历史屏幕坐标"])
            for index, key in enumerate(r.get("spatial_keyframes", [])):
                node = QTreeWidgetItem(spatial, [key["frame_id"],
                    f"PTS {key['pts_us']}µs · {key['role']} / {key['shape']} · {key['origin']} / {key['review']} · {key['region']}"])
                captures = item.get("spatial_source_frames", [])
                if captures and captures[index]["video_capture"]:
                    capture = captures[index]["video_capture"]
                    QTreeWidgetItem(node, ["原始采集身份／时间", f"{capture[2]} / publication {capture[3]} / timestamp {capture[1]}"])
            for limit in spatial_authoring_limits(r): QTreeWidgetItem(spatial, ["空间能力缺口", limit])
        QTreeWidgetItem(self.evidence_tree, ["正式资源", str(c.seed_path or "尚未选择")])
        binding = QTreeWidgetItem(self.evidence_tree, ["前置条件 → 动作 → 验证", "人工选择；不从教学文字推断"])
        for key, value in asdict(c.bindings).items(): QTreeWidgetItem(binding, [key, str(value)])
        result = QTreeWidgetItem(self.evidence_tree, ["编译结果", STATE_LABELS[c.state]])
        for gap in c.gaps: QTreeWidgetItem(result, ["缺口", gap])
        if c.compile_result is not None: QTreeWidgetItem(result, ["RuntimePlan", f"{len(c.compile_result.nodes)} 个正式节点；未运行"])
        practice = self.practice_result or {}
        run = practice.get("run") or {}
        if run:
            runtime = QTreeWidgetItem(self.evidence_tree, ["正式试跑证据", str(run.get("run_id", ""))])
            receipt = run.get("canonical_owner_receipt") or {}
            verification = practice.get("postcondition_verification") or {}
            proof = verification.get("causal_verification") or {}
            cleanup = receipt.get("terminal_cleanup_receipt") or {}
            for label, value in (("正式终态", run.get("lifecycle_state")), ("终止原因", run.get("terminal_reason")),
                    ("正式输入记录数", (run.get("actuation") or {}).get("receipt_count", 0)),
                    ("后验观察／来源运行", verification.get("outcome", "EFFECT_UNKNOWN") + " / " + str(verification.get("source_run_id", ""))),
                    ("因果边界", proof.get("reason", "未确认")),
                    ("exact cleanup / 物理释放", str(cleanup.get("run_id", "")) + " / " + str(cleanup.get("terminal_input_release_confirmed", "未确认")))):
                QTreeWidgetItem(runtime, [label, str(value)])
        self.status.setText(STATE_LABELS[c.state] + ("\n" + "\n".join(c.gaps) if c.gaps else ""))
        ready = bool(self.target_path and c.state == "COMPILE_OK" and not self._practice_worker)
        self.export_button.setEnabled(ready)
        self.verify_button.setEnabled(ready and self.practice_controller is not None)
        self.observe_button.setEnabled(ready and self.practice_controller is not None)

    def configure_practice_observation(self):
        if self._practice_worker or self.inspector._dirty or self.inspector.mechanic_editor._dirty or not self.target_path: return
        try:
            c = GameplayTeachingBlueprintCandidate.open(self.target_path)
            if self.candidate is None or c.saved_sha256 != self.candidate.saved_sha256:
                raise ValueError("已保存蓝图发生变化，请重新打开审核；不会沿用旧确认。")
            c.practice_facts()
            if QMessageBox.question(self, "切换正式只读观察配置",
                    "将 Resident 观察源切换到此技能的正式观察资源，并清除旧观察层。\n请先停止录像。此操作不发送输入，是否继续？",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
            self.practice_controller.configure_observation(source_blueprint_path=self.target_path,
                mode="ON_DEMAND", observation_layer_paths=[])
            self.practice_result = None; self.admit_button.setEnabled(False)
            self.practice_status.setText("已选择正式观察配置；试跑时仍重新核验来源、freshness 与租约。")
        except Exception as exc: self.practice_status.setText("观察配置未确认：" + str(exc))

    def export_for_practice(self):
        if not self.candidate or self.inspector._dirty or self.inspector.mechanic_editor._dirty: return
        name, ok = QInputDialog.getText(self, "技能名称", "请输入技能名称（不会从文字推断按键）：")
        if not ok or not name.strip(): return
        path, _ = QFileDialog.getSaveFileName(self, "明确选择技能蓝图保存位置", str(self.target_path.parent / "reviewed_skill.blueprint_v2.json"), "Blueprint v2 (*.json)")
        if not path: return
        try:
            capability = "capability.gameplay.teaching." + uuid.uuid4().hex
            self.candidate = self.candidate.save_for_practice(path, capability_id=capability, display_name=name)
            self.target_path = self.candidate.saved_path
            self.practice_result = None; self.admit_button.setEnabled(False)
            self._fill()
        except Exception as exc: self.practice_status.setText("未保存试跑蓝图：" + str(exc))

    def verify_candidate(self):
        if self._practice_worker or self.inspector._dirty or self.inspector.mechanic_editor._dirty or not self.target_path: return
        try:
            c = GameplayTeachingBlueprintCandidate.open(self.target_path)
            if self.candidate is None or c.saved_sha256 != self.candidate.saved_sha256:
                raise ValueError("已保存蓝图发生变化，请重新打开审核；不会沿用旧确认。")
            facts = c.practice_facts()
            target = self.practice_controller.window_target_status()
            if target.get("status") != "BOUND_RESOLVED" or not target.get("runtime_lease"):
                raise ValueError("请先在 Home 明确绑定当前窗口；当前目标未授权／租约不可用。")
            policy = facts['input_policy']
            budget = (f"最多 {policy.get('max_dispatches', policy.get('max_actions', '?'))} 次动作，"
                f"累计 {policy.get('max_total_duration_ms', 0) / 1000:g} 秒；本次验证总时限 {facts['run_timeout_ms'] / 1000:g} 秒")
            message = (f"技能：{facts['display_name']}\n当前窗口：{target.get('active_profile', {}).get('display_name', '')}\n"
                f"正式控制：{ACTION_LABELS.get(facts['semantic_action'], facts['semantic_action'])} → {facts['physical_control']}\n"
                f"输入方式：{facts['output_backend_id']}\n执行预算：{budget}\n"
                f"后验要求：{self.result.currentText()} · {self.result_op.currentText()} {json.dumps(facts['postcondition']['expected'], ensure_ascii=False)}，须可信新观察。\n"
                "本次会发送真实输入。可取消；取消、未知或释放未确认不会入库。是否明确授权本次试跑？")
            if QMessageBox.question(self, "明确授权验证此技能", message, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
            self.candidate = c
            self.window().installEventFilter(self)
            self.practice_run_id = "gameplay.teaching.practice." + uuid.uuid4().hex
            self.practice_result = None; self.admit_button.setEnabled(False)
            path, run_id, controller = self.target_path, self.practice_run_id, self.practice_controller
            self._start_request(lambda: controller.verify_gameplay_teaching_candidate(
                blueprint_path=path, expected_blueprint_sha256=facts['blueprint_sha256'],
                expected_target=target, requested_run_id=run_id, operator_confirmed_real_input=True), self._verification_finished)
            self._practice_timer.start()
            self.practice_status.setText("已明确授权；等待同一 Resident 的正式准入与运行。")
        except Exception as exc: self.practice_status.setText("未启动试跑：" + str(exc))

    def _start_request(self, callback, receiver):
        worker = _PracticeControlRequest(callback, self)
        self._practice_worker = worker
        for button in (self.verify_button, self.observe_button, self.export_button, self.save_button, self.compile_button,
                self.create_button, self.open_button, self.resources_button, self.admit_button): button.setEnabled(False)
        for widget in self._form_widgets: widget.setEnabled(False)
        worker.received.connect(receiver)
        worker.finished.connect(self._request_finished)
        worker.start()

    def _request_finished(self):
        worker = self._practice_worker
        self._practice_worker = None
        if worker: worker.deleteLater()
        self.create_button.setEnabled(True); self.open_button.setEnabled(True)
        if self.candidate is not None: self._fill()

    def _poll_practice(self):
        try:
            result = self.practice_controller.run_snapshot(run_id=self.practice_run_id)
            view = result.get("run", {})
            if view.get("run_id") != self.practice_run_id: return
            self.cancel_button.setEnabled(not view.get("terminal", False))
            self.practice_status.setText("正式运行：" + str(view.get("lifecycle_state", "")) +
                "\n" + str(view.get("terminal_reason", "")))
        except Exception: pass  # Before admission there is no canonical run yet.

    def cancel_practice(self):
        if not self.practice_run_id: return
        try:
            result = self.practice_controller.command_application_run(run_id=self.practice_run_id, command="cancel")
            self.practice_status.setText("取消请求：" + str(result) + "；等待正式终态及输入清理。")
        except Exception as exc: self.practice_status.setText("取消未被接受：" + str(exc))

    def _verification_finished(self, result):
        self._practice_timer.stop(); self.cancel_button.setEnabled(False)
        self.practice_result = result
        candidate = result.get("candidate") or {}
        run = result.get("run") or {}
        receipt = candidate.get("canonical_owner_receipt") or run.get("canonical_owner_receipt") or {}
        cleanup = receipt.get("terminal_cleanup_receipt") or {}
        verification = result.get("postcondition_verification") or {}
        self.practice_status.setText("正式运行：" + str((result.get("run") or {}).get("lifecycle_state", "未确认")) +
            "\n后验：" + str(verification.get("outcome", "EFFECT_UNKNOWN")) +
            "\n正式输入记录：" + str((run.get("actuation") or {}).get("receipt_count", 0)) +
            "\n物理输入释放：" + ("已确认" if cleanup.get("terminal_input_release_confirmed") is True else "未确认") +
            "\n终止／后验原因：" + str(run.get("terminal_reason", "")) + " / " + str(verification.get("reason", "")) +
            "\n" + ("已验证，等待人工审核；尚未入库。" if result.get("ok") is True else str(result.get("reason", "未验证，不可入库"))))
        same_candidate = bool(self.candidate and self.candidate.saved_sha256 == candidate.get("capability_blueprint_sha256"))
        self.admit_button.setEnabled(result.get("ok") is True and bool(candidate) and same_candidate)
        if result.get("ok") is True and not same_candidate:
            self.practice_status.setText(self.practice_status.text() + "\n当前教学视图已变化；请从已有已验证技能审核入口查看这次完整来源。")

    def approve_practice(self):
        result = self.practice_result or {}
        candidate = result.get("candidate") or {}
        if result.get("ok") is not True or not candidate or self._practice_worker or self.inspector._dirty or self.inspector.mechanic_editor._dirty: return
        if QMessageBox.question(self, "审核入库", "确认教学来源、实际动作和可信后验符合预期？\n批准后加入正式 LearnedCapability Library。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
        self._start_request(lambda: self.practice_controller.approve_verified_gameplay_skill(
            candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"],
            human_notes="用户在 Gameplay 教学候选审核界面明确批准"), self._admission_finished)

    def _admission_finished(self, result):
        admission = result.get("admission") or {}
        self.practice_status.setText("已加入正式技能库，可在 Gameplay 已安装技能中刷新选择。" if
            result.get("ok") is True and admission.get("learned_capability_admitted") is True else
            "未确认入库：" + str(result.get("reason", result)))
        self.admit_button.setEnabled(False)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Close and self._practice_worker:
            self.cancel_practice()
            self.practice_status.setText(self.practice_status.text() + "\n等待正式准入／终态与清理完成后可关闭；取消请求不等于终态已确认。")
            return True
        return super().eventFilter(obj, event)

    def save_candidate(self):
        if self.candidate is None: return
        path, _ = QFileDialog.getSaveFileName(self, "明确选择 Blueprint v2 候选保存位置", str(self.target_path or ""), "Blueprint v2 (*.json)")
        if not path: return
        try:
            self.target_path = self.candidate.save(path)
            self.blueprint_button.setEnabled(callable(self.inspector.host.open_blueprint))
            self._show_evidence(); self.status.setText(self.status.text() + "\n已保存：" + str(self.target_path))
        except Exception as exc: self.status.setText("候选未保存：" + str(exc))

    def open_candidate(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开教学 Blueprint v2 候选", "", "Blueprint v2 (*.json)")
        if not path: return
        try:
            self.candidate = GameplayTeachingBlueprintCandidate.open(path)
            self.target_path = Path(path).resolve()
            self._fill()
        except Exception as exc: self.retire(); self.status.setText("候选不可用：" + str(exc))

    def _open_blueprint(self, path):
        if not callable(self.inspector.host.open_blueprint): return
        try: self.inspector.host.open_blueprint(path)
        except Exception as exc: self.status.setText("Blueprint Studio 未打开：" + str(exc))
