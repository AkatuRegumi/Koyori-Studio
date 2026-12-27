from __future__ import annotations

"""Mechanism form in the existing Replay inspector; owns no cursor or store."""

from dataclasses import replace
from collections import deque
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (QGroupBox, QVBoxLayout, QHBoxLayout, QFormLayout, QPushButton, QComboBox,
    QLineEdit, QLabel, QSpinBox, QListWidget, QListWidgetItem, QCheckBox, QInputDialog, QMessageBox,
    QGraphicsRectItem, QGraphicsEllipseItem, QGraphicsItem)

from automation_studio.gameplay_mechanic_teaching import (
    GameplayMechanicTeaching, MechanicPhase, MechanicFrameReference, MechanicRecordReference,
    MechanicSpatialSample, MechanicRegionObject, MechanicRegionRole, ROLE_LABELS,
    new_id, mechanic_records, validate_mechanic_reference, role_samples, phase_transition_truth, mechanic_geometry,
)
from automation_studio.gameplay_strategy_teaching import frame_position
from automation_studio.gameplay_spatial_mask import sample_mask_labels, MAX_MECHANIC_MASK_BYTES, MAX_DOCUMENT_MASK_BYTES
from automation_studio.ui_qt.gameplay_mask_tools import MASK_TOOLS, MaskImageItem


class GameplayMechanicEditor(QGroupBox):
    def __init__(self, inspector):
        super().__init__("多阶段机制教学 · 历史证据，不是自动攻略", inspector)
        self.inspector, self.host = inspector, inspector.host
        self._context = self._base = self._saved = self._draft = self._snapshot = None
        self._dirty = self._loading = self._invalid = False
        self._frames = (); self._records = (); self._mechanics = ()
        self._valid_mechanic_ids = frozenset()
        self._mask_undo = deque(); self._mask_undo_bytes = 0
        self._document_mask_bytes = 0
        self._phase_index = -1
        layout = QVBoxLayout(self)
        self.status = QLabel("先保存三轨教学；阶段转场可以保持 UNKNOWN。", self)
        self.status.setWordWrap(True); layout.addWidget(self.status)
        self.mechanic_combo = QComboBox(self); self.mechanic_combo.currentIndexChanged.connect(self._select_mechanic)
        layout.addWidget(self.mechanic_combo)
        row = QHBoxLayout()
        self.new_button = QPushButton("新建机制教学", self); self.new_button.clicked.connect(self.new_mechanic)
        self.delete_button = QPushButton("删除机制", self); self.delete_button.clicked.connect(self.delete_mechanic)
        row.addWidget(self.new_button); row.addWidget(self.delete_button); layout.addLayout(row)
        self.name = QLineEdit(self); self.name.setPlaceholderText("机制名称（人工解释）"); layout.addWidget(self.name)
        self.phases = QListWidget(self); self.phases.setMaximumHeight(120)
        self.phases.currentRowChanged.connect(self._select_phase); layout.addWidget(self.phases)
        row = QHBoxLayout()
        for label, callback in (("添加阶段", self.add_phase), ("删除阶段", self.remove_phase),
                ("上移", lambda: self.move_phase(-1)), ("下移", lambda: self.move_phase(1))):
            button = QPushButton(label, self); button.clicked.connect(callback); row.addWidget(button)
        layout.addLayout(row)
        form = QFormLayout()
        self.phase_name = QLineEdit(self); form.addRow("阶段名称", self.phase_name)
        self.phase_pts = QLabel(self); self.phase_pts.setWordWrap(True); form.addRow("真实时间证据",self.phase_pts)
        self.start, self.end = QSpinBox(self), QSpinBox(self)
        for title, spin in (("起始帧", self.start), ("结束帧", self.end)):
            row = QHBoxLayout(); row.addWidget(spin)
            button = QPushButton("当前帧", self); button.clicked.connect(lambda _=False, s=spin: s.setValue(self.host.timeline_slider.value()+1))
            row.addWidget(button); form.addRow(title, row)
        self.record_boxes = []
        for title in ("引用已保存触发教学", "引用已保存动作教学", "引用已保存结果教学"):
            combo = QComboBox(self); self.record_boxes.append(combo); form.addRow(title, combo)
        self.notes = {}
        for key, label in (("entry_note", "进入条件"), ("action_note", "动作建议（不是按键）"),
                ("transition_note", "转场观察解释"), ("success_note", "成功判断说明"), ("uncertainty_note", "缺失／未知证据")):
            edit = QLineEdit(self); self.notes[key] = edit; form.addRow(label, edit)
        self.warning = QComboBox(self)
        for label, value in (("预警未知", "unknown"), ("观察到预警", "observed"), ("没有新预警（人工解释）", "no_new_warning")):
            self.warning.addItem(label, value)
        form.addRow("视觉预警", self.warning)
        self.review, self.evidence = QComboBox(self), QComboBox(self)
        for label, value in (("待人工复核", "draft"), ("人工已复核（不等于动作验证）", "human_reviewed"), ("已拒绝", "rejected")):
            self.review.addItem(label, value)
        self.evidence.addItem("UNKNOWN · 不凭时间自动转场", "UNKNOWN")
        self.evidence.addItem("有人工作出的转场观察（须选证据帧）", "HUMAN_OBSERVED")
        form.addRow("阶段复核", self.review); form.addRow("转场证据", self.evidence)
        layout.addLayout(form)
        self.transitions = QListWidget(self); self.transitions.setMaximumHeight(75)
        self.transitions.currentItemChanged.connect(self._transition_selected); layout.addWidget(self.transitions)
        row = QHBoxLayout()
        for label, callback in (("加入当前转场证据帧", self.add_transition), ("删除选中证据帧", self.remove_transition)):
            button = QPushButton(label, self); button.clicked.connect(callback); row.addWidget(button)
        layout.addLayout(row)
        self.edit_regions = QCheckBox("区域编辑写入机制（不修改单条教学／YOLO）", self)
        self.edit_regions.toggled.connect(lambda: self.host._render_current() if self.host.session else None)
        layout.addWidget(self.edit_regions)
        row = QHBoxLayout(); self.objects = QComboBox(self); self.objects.currentIndexChanged.connect(self._object_changed)
        row.addWidget(self.objects)
        button = QPushButton("新区域对象…", self); button.clicked.connect(self.new_object); row.addWidget(button); layout.addLayout(row)
        self.role, self.shape = QComboBox(self), QComboBox(self)
        for code, label in ROLE_LABELS.items(): self.role.addItem(label, code)
        for code, label in (("rectangle", "矩形"), ("ellipse", "椭圆"), ("free_lasso","自由套索"),
                ("polygon_lasso","多边形套索（回车／双击完成）"), ("brush","画笔"), ("eraser","橡皮擦 → 未知")):
            self.shape.addItem(label,code)
        self.role.currentIndexChanged.connect(self._role_changed)
        row = QHBoxLayout(); row.addWidget(self.role); row.addWidget(self.shape); layout.addLayout(row)
        self.brush_size = QSpinBox(self); self.brush_size.setRange(1,256); self.brush_size.setValue(30)
        self.mask_layer = QComboBox(self)
        self.mask_layer.addItem("人工标注（橙色）",1); self.mask_layer.addItem("推断提议（紫色，非观察事实）",2)
        form = QFormLayout(); form.addRow("画笔／橡皮直径 · 源像素",self.brush_size); form.addRow("Mask 证据层",self.mask_layer)
        layout.addLayout(form)
        self.mask_undo_button = QPushButton("撤销本帧区域编辑",self); self.mask_undo_button.clicked.connect(self.undo_mask)
        layout.addWidget(self.mask_undo_button)
        self.mask_status = QLabel("未涂抹、擦除、遮挡和屏幕外均为 UNKNOWN；不拟合完整形状，不自动判安全。",self)
        self.mask_status.setWordWrap(True); layout.addWidget(self.mask_status)
        for signal in (self.shape.currentIndexChanged,self.brush_size.valueChanged,self.mask_layer.currentIndexChanged):
            signal.connect(self._mask_tool_changed)
        self.action_target = QComboBox(self)
        self.action_target.currentIndexChanged.connect(self._changed)
        form = QFormLayout(); form.addRow("建议动作目标（仅对象引用）", self.action_target); layout.addLayout(form)
        self.samples = QListWidget(self); self.samples.setMaximumHeight(100)
        self.samples.currentItemChanged.connect(self._sample_selected); layout.addWidget(self.samples)
        row = QHBoxLayout()
        for label, callback in (("复核当前区域", self.review_sample), ("删除当前区域帧", self.remove_sample),
                ("引用已保存跟踪／区域", self.import_samples)):
            button = QPushButton(label, self); button.clicked.connect(callback); row.addWidget(button)
        layout.addLayout(row)
        self.region_status = QLabel("同一对象可在阶段间改变角色；只显示当前阶段、当前真实帧的区域。", self)
        self.region_status.setWordWrap(True); layout.addWidget(self.region_status)
        self.save_button = QPushButton("保存机制教学", self); self.save_button.clicked.connect(self.save)
        layout.addWidget(self.save_button)
        button = QPushButton("重新校验机制引用（不批准成功）", self); button.clicked.connect(self.recheck)
        layout.addWidget(button)
        for signal in (self.name.textChanged, self.phase_name.textChanged, self.start.valueChanged, self.end.valueChanged,
                self.warning.currentIndexChanged, *(e.textChanged for e in self.notes.values()),
                *(c.currentIndexChanged for c in self.record_boxes)):
            signal.connect(self._changed)
        self.review.currentIndexChanged.connect(lambda: self._changed(review_only=True))
        self.evidence.currentIndexChanged.connect(lambda: self._changed(review_only=True))

    def retire(self):
        self._loading = True
        self.host.canvas.mask_editor.configure(); self.host.canvas.mask_overlays.clear()
        self._mask_undo.clear(); self._mask_undo_bytes = 0
        self._document_mask_bytes = 0
        self._context = self._base = self._saved = self._draft = self._snapshot = None
        self._dirty = self._invalid = False; self._phase_index = -1
        self._frames = self._records = self._mechanics = ()
        self._valid_mechanic_ids = frozenset()
        for w in (self.mechanic_combo, self.phases, self.objects, self.samples, self.transitions): w.clear()
        self.name.clear(); self.edit_regions.setChecked(False)
        self._loading = False

    def _discard(self):
        return not self._dirty or QMessageBox.question(self, "放弃未保存机制？", "继续会放弃机制草稿。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def refresh(self, context, frames, records):
        session = self.host.session
        if self._context != context:
            self.retire(); self._context = context
        self._frames, self._records = frames, records
        snapshot = (context, session.project.project_hash)
        if self._snapshot != snapshot:
            self.host.canvas.mask_editor.cancel(); self.host.canvas.mask_overlays.clear()
            self._mask_undo.clear(); self._mask_undo_bytes = 0
            all_mechanics = mechanic_records(session.project)
            self._document_mask_bytes = sum(s.mask.compressed_bytes for m in all_mechanics for o in m.objects for s in o.samples if s.mask)
            self._mechanics = tuple(m for m in all_mechanics if m.sequence_id == self.host._active_sequence_id)
            valid = set()
            for m in self._mechanics:
                try:
                    validate_mechanic_reference(session.project,m,root=session.store.root)
                    valid.add(m.mechanic_id)
                except Exception: pass  # Present invalid record for explicit repair/deletion; never overlay it.
            self._valid_mechanic_ids = frozenset(valid)
            self._loading = True; self.mechanic_combo.clear(); self.mechanic_combo.addItem("选择已保存机制", "")
            for m in self._mechanics:
                label = "" if m.mechanic_id in valid else " · 引用失效，须复核"
                self.mechanic_combo.addItem(f"{m.name} · {len(m.phases)} 阶段 · rev {m.revision}"+label,m.mechanic_id)
            if self._draft:
                self.mechanic_combo.setCurrentIndex(max(0, self.mechanic_combo.findData(self._draft.mechanic_id)))
            self._loading = False
            if self._draft is not None and not self._dirty:
                self._draft = next((m for m in self._mechanics if m.mechanic_id == self._draft.mechanic_id), self._draft)
                self._saved = next((m for m in self._mechanics if m.mechanic_id == self._draft.mechanic_id), None)
                self._base = (session.project.revision, session.project.project_hash)
                self._invalid = self._saved is not None and self._saved.mechanic_id not in valid
                self._load_draft()
            self._snapshot = snapshot
        self._controls()

    def _controls(self):
        current = self.host.session
        conflict = current is None or self._base != (current.project.revision, current.project.project_hash)
        self.save_button.setEnabled(bool(self._draft and self._draft.phases and not conflict and not self._invalid))
        self.delete_button.setEnabled(bool(self._saved and not conflict))
        if self._draft and conflict: self.status.setText("资源 revision/hash 已变化；草稿保留，须重新选择机制并复核引用。")
        phase = self._phase()
        if phase: self.phase_pts.setText(f"PTS {phase.start.pts_us} → {phase.end.pts_us}µs（历史区间，不是运行时等待或转场证明）")
        self.mask_undo_button.setEnabled(bool(self._mask_undo and self._confirmed_frame() and
            self._mask_undo[-1][0] == self._mask_scope()))

    def timeline_mechanics(self):
        # Draft boundaries are presentation only; invalid sources never render.
        return tuple(m for m in self._mechanics if m != self._saved and m.mechanic_id in self._valid_mechanic_ids) + \
            ((self._draft,) if self._draft and not self._invalid else ())

    def select_timeline_phase(self, mechanic_id, phase_id, frame_id):
        if not self._draft or self._draft.mechanic_id != mechanic_id:
            if not self._discard(): return False
            self.mechanic_combo.blockSignals(True)
            self.mechanic_combo.setCurrentIndex(self.mechanic_combo.findData(mechanic_id))
            self.mechanic_combo.blockSignals(False)
            self._select_mechanic(ask=False)
        if not self._draft: return False
        i = next((i for i,p in enumerate(self._draft.phases) if p.phase_id == phase_id), -1)
        if i < 0: return False
        self.phases.setCurrentRow(i)
        self.host.timeline_slider.setValue(frame_position(self._frames,frame_id))
        self.host._render_current()
        return True

    def recheck(self):
        if not self._draft: return
        try:
            self._flush_phase(); self.host.refresh_source()
            if self._base != (self.host.session.project.revision,self.host.session.project.project_hash):
                raise ValueError("请重新选择已保存机制后确认新 revision/hash；未保存草稿不能覆盖。")
            validated = GameplayMechanicTeaching.from_dict(self._draft.to_dict())
            validate_mechanic_reference(self.host.session.project,validated,root=self.host.session.store.root)
            self._invalid = False; self._controls(); self.status.setText("引用校验通过；仍是人工历史证据，不授予输入或转场验证。")
        except Exception as exc:
            self._invalid = True; self._controls(); self.status.setText("机制引用未通过："+str(exc))

    def _frame_ref(self, index):
        fid = self._frames[index].frame_id
        return MechanicFrameReference(fid, self.host.session.video_pts_for_frame(fid))

    def new_mechanic(self):
        if not self._frames or not self._discard(): return
        p = self.host.session.project
        self._draft = GameplayMechanicTeaching(new_id("mechanic"), p.project_id, self.host._active_sequence_id,
            self._context[3], "新机制教学")
        self._saved = None; self._base = (p.revision, p.project_hash); self._invalid = False; self._dirty = True
        self.add_phase(); self.edit_regions.setChecked(True)

    def _select_mechanic(self, *_args, ask=True):
        if self._loading: return
        if ask and not self._discard():
            self.mechanic_combo.blockSignals(True)
            self.mechanic_combo.setCurrentIndex(max(0,self.mechanic_combo.findData(self._draft.mechanic_id if self._draft else "")))
            self.mechanic_combo.blockSignals(False)
            return
        self._draft = next((m for m in self._mechanics if m.mechanic_id == self.mechanic_combo.currentData()), None)
        self._saved = self._draft; self._dirty = False; self._invalid = False
        if self._draft:
            self._base = (self.host.session.project.revision, self.host.session.project.project_hash)
            try: validate_mechanic_reference(self.host.session.project, self._draft, root=self.host.session.store.root)
            except Exception as exc:
                # Allow explicit reference corrections, never apply stale overlay.
                self.status.setText("来源需重新复核：" + str(exc)); self._invalid = True
        self._phase_index = 0; self._load_draft()
        if self.host.session: self.host._render_current()

    def _load_draft(self):
        self._loading = True
        selected_object = self.objects.currentData()
        self.name.setText(self._draft.name if self._draft else "")
        self.phases.clear(); self.objects.clear(); self.action_target.clear()
        self.action_target.addItem("未指定目标／无坐标建议", "")
        if self._draft:
            for i, p in enumerate(self._draft.phases): self.phases.addItem(f"{i+1}. {p.name} · {phase_transition_truth(p)}")
            for obj in self._draft.objects:
                self.objects.addItem(obj.name, obj.object_id); self.action_target.addItem(obj.name, obj.object_id)
            self.objects.setCurrentIndex(max(0,self.objects.findData(selected_object)))
        self._phase_index = min(max(0, self._phase_index), self.phases.count()-1)
        self.phases.setCurrentRow(self._phase_index)
        self._loading = False; self._select_phase(self._phase_index)

    def _phase(self):
        return self._draft.phases[self._phase_index] if self._draft and 0 <= self._phase_index < len(self._draft.phases) else None

    def _set_phase(self, phase):
        phases = list(self._draft.phases); phases[self._phase_index] = phase
        self._draft = replace(self._draft, phases=tuple(phases), review_status="draft")
        self._dirty = True

    def _flush_phase(self):
        phase = self._phase()
        if not phase: return
        refs = tuple(MechanicRecordReference(r.kind, r.record_id, r.revision) for combo in self.record_boxes
            for r in self._records if r.record_id == combo.currentData())
        self._set_phase(replace(phase, name=self.phase_name.text(), start=self._frame_ref(self.start.value()-1),
            end=self._frame_ref(self.end.value()-1), records=refs, **{k: e.text() for k, e in self.notes.items()},
            action_target_object_id=self.action_target.currentData() or "",
            warning_status=self.warning.currentData(), review_status=self.review.currentData(), evidence_state=self.evidence.currentData()))
        self._draft = replace(self._draft, name=self.name.text())

    def _changed(self, *args, review_only=False):
        if self._loading or not self._phase(): return
        if not review_only:
            for combo in (self.review, self.evidence): combo.blockSignals(True); combo.setCurrentIndex(0); combo.blockSignals(False)
        self._flush_phase(); self._controls()
        item = self.phases.item(self._phase_index)
        if item: item.setText(f"{self._phase_index+1}. {self._phase().name} · {phase_transition_truth(self._phase())}")

    def _select_phase(self, row):
        if self._loading: return
        self._phase_index = row; phase = self._phase()
        if phase is None: return
        self._loading = True
        self.phase_name.setText(phase.name)
        for spin, ref in ((self.start, phase.start), (self.end, phase.end)):
            spin.setRange(1, len(self._frames)); spin.setValue(frame_position(self._frames, ref.frame_id)+1)
        for combo, kind in zip(self.record_boxes, ("observation", "danger_action", "result_verification")):
            combo.clear(); combo.addItem("未关联 · 保持缺口", "")
            for r in self._records:
                if r.kind == kind: combo.addItem(f"{r.description} · rev {r.revision}", r.record_id)
            ref = next((r for r in phase.records if r.kind == kind), None)
            combo.setCurrentIndex(max(0, combo.findData(ref.record_id if ref else "")))
        for key, edit in self.notes.items(): edit.setText(getattr(phase, key))
        for combo, val in ((self.warning, phase.warning_status), (self.review, phase.review_status), (self.evidence, phase.evidence_state)):
            combo.setCurrentIndex(combo.findData(val))
        self.action_target.setCurrentIndex(max(0,self.action_target.findData(phase.action_target_object_id)))
        self._loading = False
        self._refresh_transitions(); self._object_changed(); self._controls()

    def add_phase(self):
        if self._draft is None or len(self._draft.phases) >= 32: return
        ref = self._frame_ref(self.host.timeline_slider.value())
        self._draft = replace(self._draft, phases=self._draft.phases+(MechanicPhase(new_id("phase"), f"阶段 {len(self._draft.phases)+1}", ref, ref),))
        self._phase_index = len(self._draft.phases)-1; self._dirty = True; self._load_draft()

    def remove_phase(self):
        phase = self._phase()
        if not phase: return
        self._draft = replace(self._draft, phases=tuple(p for p in self._draft.phases if p != phase), review_status="draft")
        self._dirty = True; self._load_draft()

    def move_phase(self, delta):
        if not self._phase(): return
        i, j = self._phase_index, self._phase_index+delta
        if not 0 <= j < len(self._draft.phases): return
        phases = list(self._draft.phases); phases[i], phases[j] = phases[j], phases[i]
        self._draft = replace(self._draft, phases=tuple(phases), review_status="draft")
        self._phase_index = j; self._dirty = True; self._load_draft()
        self.status.setText("顺序已修改；保存时检查真实帧顺序，时间顺序错误不会自动修正。")

    def _confirmed_frame(self):
        return self.host.session is not None and self.host._displayed_frame_id == self.host.session.current_frame_id and \
            self._base == (self.host.session.project.revision, self.host.session.project.project_hash) and not self._invalid

    def add_transition(self):
        if not self._phase() or not self._confirmed_frame(): return
        ref = self._frame_ref(self.host.timeline_slider.value()); p = self._phase()
        self._set_phase(replace(p, transition_frames=tuple(f for f in p.transition_frames if f.frame_id != ref.frame_id)+(ref,)))
        self._changed(); self._refresh_transitions()

    def remove_transition(self):
        item = self.transitions.currentItem()
        if not self._phase() or item is None: return
        self._set_phase(replace(self._phase(), transition_frames=tuple(f for f in self._phase().transition_frames if f.frame_id != item.data(Qt.UserRole))))
        self._changed(); self._refresh_transitions()

    def _refresh_transitions(self):
        self.transitions.clear()
        for f in self._phase().transition_frames if self._phase() else ():
            item = QListWidgetItem(f"转场证据 · 第 {frame_position(self._frames,f.frame_id)+1} 帧 · PTS {f.pts_us}µs")
            item.setData(Qt.UserRole, f.frame_id); self.transitions.addItem(item)

    def _transition_selected(self, item, _old):
        if item and not self._loading: self.host.timeline_slider.setValue(frame_position(self._frames, item.data(Qt.UserRole)))

    def new_object(self):
        if not self._phase(): return
        name, ok = QInputDialog.getText(self, "新区域对象", "对象名称；同一对象可跨阶段复用：")
        if not ok or not name.strip(): return
        obj = MechanicRegionObject(new_id("zone"), name.strip())
        self._draft = replace(self._draft, objects=self._draft.objects+(obj,))
        self._dirty = True
        self.objects.addItem(obj.name, obj.object_id); self.objects.setCurrentIndex(self.objects.count()-1)
        self.action_target.addItem(obj.name, obj.object_id)
        self._role_changed()

    def _object(self):
        return next((o for o in self._draft.objects if o.object_id == self.objects.currentData()), None) if self._draft else None

    def _object_changed(self):
        if self._loading: return
        self.host.canvas.mask_editor.cancel()
        obj, phase = self._object(), self._phase()
        meaning = next((r for r in phase.regions if obj and r.object_id == obj.object_id), None) if phase else None
        self.role.blockSignals(True); self.role.setCurrentIndex(self.role.findData(meaning.role if meaning else "danger")); self.role.blockSignals(False)
        self._refresh_samples(); self._controls()

    def _role_changed(self):
        obj, phase = self._object(), self._phase()
        if self._loading or not obj or not phase: return
        prior = next((r for r in phase.regions if r.object_id == obj.object_id), None)
        role = MechanicRegionRole(obj.object_id, self.role.currentData(), prior.frame_ids if prior else ())
        self._set_phase(replace(phase, regions=tuple(r for r in phase.regions if r.object_id != obj.object_id)+(role,)))
        self._changed(); self.host._render_current()

    def box_drawn(self, box):
        obj, phase = self._object(), self._phase()
        if not obj or not phase or not self._confirmed_frame(): return
        if self.shape.currentData() in MASK_TOOLS: return
        ref = self._frame_ref(self.host.timeline_slider.value())
        sample = MechanicSpatialSample(ref.frame_id, ref.pts_us, self.shape.currentData(), box)
        self._replace_sample(obj, sample)
        prior = next((r for r in phase.regions if r.object_id == obj.object_id), None)
        meaning = MechanicRegionRole(obj.object_id, self.role.currentData(), tuple(dict.fromkeys((prior.frame_ids if prior else ())+(ref.frame_id,))))
        self._set_phase(replace(self._phase(), regions=tuple(r for r in phase.regions if r.object_id != obj.object_id)+(meaning,)))
        self._changed(); self._refresh_samples(); self.host._render_current()

    def _replace_sample(self, obj, sample):
        samples = tuple(sorted(tuple(s for s in obj.samples if s.frame_id != sample.frame_id)+(sample,),
            key=lambda s: frame_position(self._frames, s.frame_id)))
        self._draft = replace(self._draft, objects=tuple(replace(o, samples=samples) if o == obj else o for o in self._draft.objects),
            phases=tuple(replace(p,review_status="draft",evidence_state="UNKNOWN") if any(
                r.object_id == obj.object_id and sample.frame_id in r.frame_ids for r in p.regions) else p for p in self._draft.phases),
            review_status="draft")

    def _mask_scope(self):
        if not self._draft or not self._object() or not self.host.session: return None
        return (self._context,self._base,self._draft.mechanic_id,self._object().object_id,self.host.session.current_frame_id)

    def _mask_tool_changed(self,*args):
        if not self._loading and self.host.session: self.host._render_current()

    def _mask_error(self,message):
        self.mask_status.setText("区域编辑未提交："+message)

    def _begin_mask(self):
        if (not self._object() or not self._phase() or not self._confirmed_frame() or
                not self.host.teaching_button.isChecked() or not self.edit_regions.isChecked()):
            self.mask_status.setText("请选择机制、阶段和区域对象，并等待对应真实帧显示。")
            return None
        obj = self._object(); fid = self.host.session.current_frame_id
        sample = next((s for s in obj.samples if s.frame_id == fid),None)
        if sample is not None and sample.record_id and sample.review != "human_reviewed":
            self.mask_status.setText("本帧引用尚未人工复核；请先在原三轨记录复核并保存，或移除本帧引用后重新人工绘制。不会将跟踪建议转成标注事实。")
            return None
        frame = self._frames[frame_position(self._frames,fid)]
        # The draft identity also fences note/role/phase changes during a stroke.
        token = (self._mask_scope(),self._draft,self._phase().phase_id)
        labels = sample_mask_labels(sample,frame.width,frame.height)
        return token,labels,"teaching:mechanic:"+obj.object_id

    def _commit_mask(self,token,mask):
        if (not self._confirmed_frame() or token[0] != self._mask_scope() or token[1] is not self._draft
                or not self._phase() or token[2] != self._phase().phase_id or not self.edit_regions.isChecked()):
            self.mask_status.setText("编辑期间帧、对象或来源变化；已取消这笔，未保存。")
            return
        obj,phase = self._object(),self._phase(); fid = self.host.session.current_frame_id
        frame = self._frames[frame_position(self._frames,fid)]
        if (mask.width,mask.height) != (frame.width,frame.height): raise ValueError("Mask 与真实帧尺寸不一致")
        prior = next((s for s in obj.samples if s.frame_id == fid),None)
        current_bytes = sum(s.mask.compressed_bytes for o in self._draft.objects for s in o.samples if s.mask)
        proposed_bytes = current_bytes-(prior.mask.compressed_bytes if prior and prior.mask else 0)+mask.compressed_bytes
        saved_bytes = sum(s.mask.compressed_bytes for o in self._saved.objects for s in o.samples if s.mask) if self._saved else 0
        if (proposed_bytes > MAX_MECHANIC_MASK_BYTES or self._document_mask_bytes-saved_bytes+proposed_bytes > MAX_DOCUMENT_MASK_BYTES
                or prior is None and sum(len(o.samples) for o in self._draft.objects) >= 1000):
            raise ValueError("Mask／关键帧已达到有界预算；本笔未应用，请减少标记或选择另一教学资产")
        memberships = {p.phase_id:any(r.object_id == obj.object_id and fid in r.frame_ids for r in p.regions)
            for p in self._draft.phases}
        cost = 1024+(prior.mask.compressed_bytes*2 if prior and prior.mask else 0)
        self._mask_undo.append((self._mask_scope(),prior,memberships,cost)); self._mask_undo_bytes += cost
        while len(self._mask_undo) > 32 or self._mask_undo_bytes > 32*1024*1024:
            self._mask_undo_bytes -= self._mask_undo.popleft()[3]
        ref = self._frame_ref(self.host.timeline_slider.value())
        self._replace_sample(obj,MechanicSpatialSample(fid,ref.pts_us,"mask",mask.bounds,mask=mask))
        meaning = next((r for r in phase.regions if r.object_id == obj.object_id),None)
        role = MechanicRegionRole(obj.object_id,self.role.currentData(),tuple(dict.fromkeys((meaning.frame_ids if meaning else ())+(fid,))))
        self._set_phase(replace(self._phase(),regions=tuple(r for r in self._phase().regions if r.object_id != obj.object_id)+(role,)))
        self._changed(); self._refresh_samples(); self.host._render_current()
        self.mask_status.setText("Mask 编辑完成，须重新人工复核；"+self._mask_summary(mask))

    @staticmethod
    def _mask_summary(mask):
        stats = mask.summary()
        return f"标注 {stats['marked_pixels']}px · 推断 {stats['inferred_pixels']}px · 未知 {stats['unknown_pixels']}px · 压缩 {stats['compressed_bytes']}B；屏幕外 UNKNOWN"

    def undo_mask(self):
        if not self._confirmed_frame() or not self._mask_undo or self._mask_undo[-1][0] != self._mask_scope(): return
        _,prior,memberships,cost = self._mask_undo.pop(); self._mask_undo_bytes -= cost
        obj,fid = self._object(),self.host.session.current_frame_id
        if prior:
            self._replace_sample(obj,replace(prior,review="pending") if not prior.record_id else prior)
        else:
            self._draft = replace(self._draft,objects=tuple(replace(o,samples=tuple(s for s in o.samples if s.frame_id != fid))
                if o == obj else o for o in self._draft.objects))
        phases = []
        for p in self._draft.phases:
            regions = []
            for r in p.regions:
                if r.object_id == obj.object_id:
                    ids = tuple(f for f in r.frame_ids if f != fid)
                    in_range = frame_position(self._frames,p.start.frame_id) <= frame_position(self._frames,fid) <= frame_position(self._frames,p.end.frame_id)
                    if prior and memberships.get(p.phase_id) and in_range: ids += (fid,)
                    r = replace(r,frame_ids=ids)
                regions.append(r)
            phases.append(replace(p,regions=tuple(regions),review_status="draft",evidence_state="UNKNOWN"))
        self._draft = replace(self._draft,phases=tuple(phases),review_status="draft")
        self._changed(); self._refresh_samples(); self.host._render_current()
        self.mask_status.setText("已撤销本帧编辑；仍须人工复核，未知像素不会自动转为安全。")

    def _refresh_samples(self):
        self.samples.blockSignals(True); self.samples.clear(); obj = self._object()
        for s in obj.samples if obj else ():
            item = QListWidgetItem(f"第 {frame_position(self._frames,s.frame_id)+1} 帧 · {s.shape} · {s.review} · PTS {s.pts_us}µs")
            item.setData(Qt.UserRole, s.frame_id); self.samples.addItem(item)
        self.samples.blockSignals(False)

    def _sample_selected(self, item, _old):
        if item and not self._loading: self.host.timeline_slider.setValue(frame_position(self._frames, item.data(Qt.UserRole)))

    def review_sample(self):
        obj = self._object()
        if not obj or not self._confirmed_frame(): return
        sample = next((s for s in obj.samples if s.frame_id == self.host.session.current_frame_id), None)
        if not sample: return
        if sample.record_id:
            self.status.setText("引用的区域须在原三轨教学中逐帧复核并保存，再重新引用；这里不能提升跟踪建议。")
            return
        self._replace_sample(obj, replace(sample, review="human_reviewed")); self._changed(); self._refresh_samples(); self.host._render_current()

    def remove_sample(self):
        obj = self._object()
        if not obj or not self._confirmed_frame(): return
        fid = self.host.session.current_frame_id
        self._draft = replace(self._draft, objects=tuple(replace(o, samples=tuple(s for s in o.samples if s.frame_id != fid)) if o == obj else o
            for o in self._draft.objects), phases=tuple(replace(p, regions=tuple(replace(r, frame_ids=tuple(f for f in r.frame_ids if f != fid))
                if r.object_id == obj.object_id else r for r in p.regions), review_status="draft", evidence_state="UNKNOWN") for p in self._draft.phases))
        self._changed(); self._refresh_samples(); self.host._render_current()

    def import_samples(self):
        obj, phase = self._object(), self._phase()
        if not obj or not phase: return
        records = [r for r in self._records if r.spatial_keyframes]
        labels = [f"{i+1}. {r.description} · rev {r.revision}" for i, r in enumerate(records)]
        if not labels: self.status.setText("先在三轨教学中保存有界跟踪建议或人工区域，再引用。共享同一 Replay 解码缓存。"); return
        label, ok = QInputDialog.getItem(self, "引用空间教学", "选择已保存记录（保留原复核状态）：", labels, 0, False)
        if not ok: return
        record = records[labels.index(label)]
        lo, hi = frame_position(self._frames, phase.start.frame_id), frame_position(self._frames, phase.end.frame_id)
        keys = [k for k in record.spatial_keyframes if lo <= frame_position(self._frames, k.frame_id) <= hi]
        # A record may have player and danger at one frame: user selects which
        # original object to link, rather than overwrite one with the other.
        roles = list(dict.fromkeys(k.role for k in keys))
        if not roles: return
        role, ok = QInputDialog.getItem(self, "原空间角色", "原记录中的对象：", roles, 0, False)
        if not ok: return
        for k in keys:
            if k.role == role:
                self._replace_sample(self._object(), MechanicSpatialSample(k.frame_id,k.pts_us,k.shape,k.region,k.review,
                    record.record_id,record.revision,k.role))
        current = next((r for r in phase.regions if r.object_id == obj.object_id), None)
        ids = tuple(dict.fromkeys((current.frame_ids if current else ())+tuple(k.frame_id for k in keys if k.role == role)))
        meaning = MechanicRegionRole(obj.object_id, self.role.currentData(), ids)
        self._set_phase(replace(phase, regions=tuple(r for r in phase.regions if r.object_id != obj.object_id)+(meaning,)))
        self._changed(); self._refresh_samples(); self.host._render_current()

    def render_overlay(self):
        ready = bool(self._draft and self._confirmed_frame() and self.host.teaching_button.isChecked())
        self.host.canvas.mask_editor.configure(self.shape.currentData() if ready and self.edit_regions.isChecked() else None,
            self.brush_size.value(),self.mask_layer.currentData(),self._begin_mask,self._commit_mask,
            self._mask_error)
        if not ready: return
        self.host.canvas.mask_overlays.for_source((self._context,self._base))
        current = self.host.session.current_frame_id
        index = frame_position(self._frames,current)
        # Selecting a recorded interval for display does not assert runtime
        # phase entry. The editing form stays on the user's selected phase.
        phases = [p for p in self._draft.phases if frame_position(self._frames,p.start.frame_id) <= index <=
            frame_position(self._frames,p.end.frame_id)]
        colors = {"danger":"#ffb368", "safe":"#9ad997", "player":"#65c8e8", "timing_indicator":"#ddbcff", "action_target":"#e8ecf1"}
        scene = self.host.canvas.scene(); details = []
        for phase in phases:
            details.append(f"录像阶段范围 · {phase.name} · 转场 {phase_transition_truth(phase)}")
            for obj, meaning, sample in role_samples(self._draft,phase,current):
                b = sample.region
                if sample.mask:
                    image = self.host.canvas.mask_overlays.image(sample.mask,(current,obj.object_id))
                    details.append(obj.name+" · "+self._mask_summary(sample.mask)+"；推断不参与已观察几何或成功后验")
                    if image is None: continue
                    item = MaskImageItem(image,b.x,b.y)
                else:
                    item = (QGraphicsEllipseItem if sample.shape == "ellipse" else QGraphicsRectItem)(QRectF(b.x,b.y,b.width,b.height))
                item.setData(0,"teaching:mechanic:"+obj.object_id)
                if not sample.mask: item.setPen(QPen(QColor(colors[meaning.role]),2,Qt.SolidLine if sample.review == "human_reviewed" else Qt.DashLine))
                item.setZValue(7); scene.addItem(item)
                label = f"{phase.name} · {obj.name} · {ROLE_LABELS[meaning.role]} · {'人工已复核' if sample.review == 'human_reviewed' else '待复核'}"
                text = scene.addSimpleText(label); text.setFlag(QGraphicsItem.ItemIgnoresTransformations)
                text.setBrush(QColor(colors[meaning.role])); text.setPos(b.x,b.y); text.setZValue(8); text.setData(0,"teaching:mechanic-label")
                text.setData(1,"teaching:mechanic:"+obj.object_id)
            details.extend(f"人工 {f['human_region_role']} 区：玩家中心在区域内={f['player_center_inside_region']}；重叠={f['overlap']}（仅屏幕几何）"
                for f in mechanic_geometry(self._draft,phase,current))
        self.region_status.setText("仅精确帧空间证据；时机指示不证明伤害或成功。\n"+"\n".join(details))

    def save(self):
        if not self.save_button.isEnabled(): return
        try:
            self._flush_phase(); self.host.refresh_source()
            session = self.host.session
            if self._base != (session.project.revision,session.project.project_hash): raise ValueError("资源发生变化；草稿保留，请重载复核。")
            mechanic = GameplayMechanicTeaching.from_dict(self._draft.to_dict())
            session.store.save_gameplay_mechanic(mechanic, expected_revision=self._base[0],expected_project_hash=self._base[1],
                expected_mechanic_revision=self._saved.revision if self._saved else None)
            session.reload()
            self._draft = next(m for m in mechanic_records(session.project) if m.mechanic_id == mechanic.mechanic_id)
            self._saved = self._draft; self._dirty = self._invalid = False; self._base = (session.project.revision,session.project.project_hash)
            self._mask_undo.clear(); self._mask_undo_bytes = 0
            self.host._render_current(); self.status.setText("机制已保存；所有阶段保留。GTW3 仍须正式资源与转场绑定，不自动执行。")
        except Exception as exc: self.status.setText("未保存；草稿保留："+str(exc))

    def delete_mechanic(self):
        if not self._saved or not self.delete_button.isEnabled(): return
        if QMessageBox.question(self,"删除机制教学？","只删除此机制，不删除录像或三轨教学。",QMessageBox.Yes|QMessageBox.No,QMessageBox.No) != QMessageBox.Yes: return
        try:
            self.host.session.store.delete_gameplay_mechanic(self._saved.mechanic_id,expected_revision=self._base[0],
                expected_project_hash=self._base[1],expected_mechanic_revision=self._saved.revision)
            self.host.session.reload(); self.retire(); self.host._render_current()
        except Exception as exc: self.status.setText("未删除："+str(exc))
