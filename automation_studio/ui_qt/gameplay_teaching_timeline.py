from __future__ import annotations

"""Replay presentation/editor only; the host's one Replay cursor owns navigation.

The three-track graphics view has no clock, scheduler, source or persistent
state. The inspector delegates every durable edit to ReplayReviewSession.
"""

from dataclasses import replace
from copy import deepcopy
import json
from pathlib import Path
import threading

from PySide6.QtCore import QRectF, Qt, QObject, Signal, QSaveFile, QIODevice, QEvent
from PySide6.QtGui import QColor, QBrush, QPen
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGraphicsRectItem, QGraphicsEllipseItem, QGraphicsScene, QGraphicsItem,
    QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget, QFileDialog, QCheckBox,
)

from automation_studio.gameplay_strategy_teaching import (
    GameplayTeachingRecord, make_teaching_record, sequence_fingerprint, sequence_frames,
    teaching_records, validate_teaching_reference,
    frame_position,
)
from automation_studio.training_dataset_project import TrainingDatasetProjectError
from automation_studio.gameplay_spatial_teaching import (
    SpatialTeachingKeyframe, regions_at_frame, relative_geometry, propose_spatial_keyframes,
    tracking_baseline_report, TRACKING_REVIEW_LABELS,
    tracking_baseline_fingerprint, tracking_candidate_fingerprint, review_tracking_baseline_range,
)

TRACKS = (("observation", "观察／触发", "#65c8e8"),
    ("danger_action", "危险／动作", "#ffb368"),
    ("result_verification", "结果／验证", "#9ad997"))
REVIEW_LABELS = {"draft": "待人工复核", "human_reviewed": "人工已复核", "rejected": "人工已拒绝"}
ROLE_LABELS = {"danger": "危险区域", "player": "玩家区域"}


class _SpatialProposalRequest(QObject):
    completed = Signal(object)

    def __init__(self, callback, parent):
        super().__init__(parent)
        self.cancelled = threading.Event()
        self.callback = callback

    def start(self):
        threading.Thread(target=self.run, name="teaching-evidence-proposals", daemon=True).start()

    def run(self):
        try: result = self.callback(self.cancelled.is_set)
        except Exception as exc: result = exc
        try: self.completed.emit(result)
        except RuntimeError: pass  # Inspector closed: no durable edit.


class TeachingTimelineView(QGraphicsView):
    def __init__(self, on_selected, parent):
        super().__init__(parent)
        self.setObjectName("gameplayTeachingTimeline")
        self.setScene(QGraphicsScene(self))
        self.setFixedHeight(110)
        self._selected = on_selected
        self._layout_key = None
        self._cursor = None

    def set_records(self, records, frames, current, selected_id, context, pts_for_frame=None, mechanics=()):
        width = max(260, self.viewport().width())
        left, span = 85, width - 100
        count = max(1, len(frames))
        last_pts = pts_for_frame(frames[-1].frame_id) if pts_for_frame and frames else None
        def position(index):
            pts = pts_for_frame(frames[index].frame_id) if last_pts is not None else None
            return pts / max(1, last_pts) if pts is not None else index / count
        layout_key = (records, selected_id, context, width, count, last_pts, mechanics)
        if self._layout_key == layout_key and self._cursor is not None:
            x = left + span * position(current)
            self._cursor.setLine(x, 0, x, 90)
            return
        self.scene().clear()
        self._layout_key = layout_key
        for row, (kind, label, color) in enumerate(TRACKS):
            text = self.scene().addText(label)
            text.setDefaultTextColor(QColor(color)); text.setPos(0, row * 30)
            self.scene().addLine(left, row * 30 + 25, width, row * 30 + 25, QPen(QColor("#354253")))
            for offset, record in enumerate(r for r in records if r.kind == kind):
                start, end = frame_position(frames, record.start_frame_id), frame_position(frames, record.end_frame_id)
                rect = QRectF(left + span * position(start), row * 30 + 3 + (offset % 2) * 9,
                    max(7, span * (position(end) - position(start)) if last_pts is not None else span * (end - start + 1) / count), 12)
                item = QGraphicsRectItem(rect)
                item.setData(0, record.record_id); item.setData(1, context)
                item.setBrush(QBrush(QColor(color)))
                item.setPen(QPen(QColor("#ffffff") if record.record_id == selected_id else QColor(color), 2))
                item.setToolTip(f"第 {start + 1}–{end + 1} 帧 · {record.description}\n人工教学 · {REVIEW_LABELS[record.review_status]}")
                self.scene().addItem(item)
                for key in record.spatial_keyframes:
                    pos = frame_position(frames, key.frame_id)
                    marker = QGraphicsEllipseItem(QRectF(left + span * position(pos) - 2, row * 30 + 20, 5, 5))
                    marker.setBrush(QColor("#65c8e8" if key.role == "player" else "#ffb368"))
                    marker.setPen(QPen(QColor("#ffffff"), 1, Qt.SolidLine if key.review == "human_reviewed" else Qt.DashLine))
                    marker.setData(0, record.record_id); marker.setData(1, context); marker.setData(2, key.frame_id)
                    marker.setToolTip(f"第 {pos + 1} 帧 · {ROLE_LABELS[key.role]} · {key.review}")
                    self.scene().addItem(marker)
        for mechanic in mechanics:
            for index, phase in enumerate(mechanic.phases):
                for ref in (phase.start, phase.end):
                    x = left + span * position(frame_position(frames, ref.frame_id))
                    boundary = self.scene().addLine(x, 0, x, 90, QPen(QColor("#ddbcff"), 1, Qt.DotLine))
                    boundary.setData(0, "phase:" + mechanic.mechanic_id + ":" + phase.phase_id)
                    boundary.setData(1, context); boundary.setData(2, phase.start.frame_id)
                    boundary.setToolTip(f"{mechanic.name} · 阶段 {index+1}: {phase.name} · {phase.evidence_state}（人工教学）")
        x = left + span * position(current)
        self._cursor = self.scene().addLine(x, 0, x, 90, QPen(QColor("#e8ecf1"), 1, Qt.DashLine))
        self.scene().setSceneRect(0, 0, width, 90)

    def mousePressEvent(self, event):  # noqa: N802
        item = next((i for i in self.items(event.position().toPoint()) if i.data(0)), None)
        if item is not None:
            self._selected(item.data(0), item.data(1), item.data(2))
            event.accept()
            return
        super().mousePressEvent(event)


class GameplayTeachingInspector(QWidget):
    """Disposable form/draft with explicit snapshot CAS, not another session."""

    def __init__(self, host):
        super().__init__(host)
        self.setObjectName("gameplayTeachingInspector")
        self.host = host
        self.timeline = TeachingTimelineView(self._select_record, host)
        self._context = None
        self._base = None
        self._record = None
        self._region = None
        self._region_frame_id = ""
        self._loading = self._dirty = self._invalid = False
        self._suspended = False; self._suspend_reason = ''; self._guard_window = None
        self._records = ()
        self._valid = ()
        self._frames = ()
        self._spatial = (); self._proposal_worker = None
        self._baseline = None; self._baseline_reviews = {}; self._baseline_cursor = None
        self._baseline_identity = ""; self._baseline_viewed = {}
        self._baseline_undo = []; self._baseline_redo = []; self._baseline_range_key = None
        self._snapshot_key = self._spatial_list_key = None
        layout = QVBoxLayout(self)
        self.location_label = QLabel(self)
        self.location_label.setWordWrap(True); layout.addWidget(self.location_label)
        self.video_range_label = QLabel(self)
        layout.addWidget(self.video_range_label)
        self.status = QLabel("人工教学建议，不是已验证技能；录像不提供真实按键事实。", self)
        self.status.setWordWrap(True); layout.addWidget(self.status)
        self.persistence_label = QLabel(self); self.persistence_label.setWordWrap(True)
        self.persistence_label.setObjectName('gameplayTeachingPersistence');layout.addWidget(self.persistence_label)
        buttons = QHBoxLayout()
        self.new_button = QPushButton("新教学", self)
        self.new_button.setObjectName("gameplayTeachingNew")
        self.new_button.clicked.connect(lambda: self._new_record())
        self.reload_button = QPushButton("重载教学", self)
        self.reload_button.clicked.connect(self._reload)
        buttons.addWidget(self.new_button); buttons.addWidget(self.reload_button)
        layout.addLayout(buttons)
        self.records_list = QListWidget(self)
        self.records_list.setObjectName("gameplayTeachingRecords")
        self.records_list.setMaximumHeight(150)
        self.records_list.currentItemChanged.connect(self._list_selected)
        layout.addWidget(self.records_list)
        self.kind = QComboBox(self)
        self.kind.setObjectName("gameplayTeachingKind")
        for code, label, _color in TRACKS: self.kind.addItem(label, code)
        layout.addWidget(self.kind)
        form = QFormLayout()
        self.start_frame, self.end_frame = QSpinBox(self), QSpinBox(self)
        self.start_frame.setObjectName("gameplayTeachingStartFrame")
        self.end_frame.setObjectName("gameplayTeachingEndFrame")
        for label, spin, is_end in (("起始帧", self.start_frame, False), ("结束帧", self.end_frame, True)):
            row = QHBoxLayout(); row.addWidget(spin)
            button = QPushButton("用当前帧", self)
            button.setObjectName("gameplayTeachingSetEnd" if is_end else "gameplayTeachingSetStart")
            button.clicked.connect(lambda _checked=False, target=spin: target.setValue(self.host.timeline_slider.value() + 1))
            row.addWidget(button); form.addRow(label, row)
        layout.addLayout(form)
        self.description = QPlainTextEdit(self)
        self.description.setObjectName("gameplayTeachingDescription")
        self.description.setPlaceholderText("描述这个画面或阶段：出现什么、为何危险、怎样判断成功…")
        self.description.setMaximumHeight(80)
        layout.addWidget(self.description)
        self.suggestion = QLineEdit(self)
        self.suggestion.setObjectName("gameplayTeachingSuggestion")
        self.suggestion.setPlaceholderText("可选：建议采取什么动作（不会执行）")
        self.success_note = QLineEdit(self)
        self.success_note.setObjectName("gameplayTeachingSuccessNote")
        self.success_note.setPlaceholderText("可选：怎样才算成功（人工说明）")
        layout.addWidget(self.suggestion); layout.addWidget(self.success_note)
        self.region_label = QLabel("可在画面拖框；框仅关联所选帧，不自动追踪。", self)
        self.region_label.setWordWrap(True); layout.addWidget(self.region_label)
        self.clear_region = QPushButton("移除全部区域", self)
        self.clear_region.clicked.connect(self._remove_region)
        layout.addWidget(self.clear_region)
        spatial_form = QFormLayout()
        self.spatial_role, self.spatial_shape = QComboBox(self), QComboBox(self)
        for role, label in ROLE_LABELS.items(): self.spatial_role.addItem(label, role)
        for shape, label in (("rectangle", "矩形"), ("ellipse", "椭圆（拖动外接框）")):
            self.spatial_shape.addItem(label, shape)
        spatial_form.addRow("当前帧区域角色", self.spatial_role)
        spatial_form.addRow("区域形状", self.spatial_shape)
        layout.addLayout(spatial_form)
        self.spatial_list = QListWidget(self)
        self.spatial_list.setMaximumHeight(130)
        self.spatial_list.currentItemChanged.connect(self._spatial_selected)
        layout.addWidget(self.spatial_list)
        row = QHBoxLayout()
        self.review_region_button = QPushButton("复核当前帧区域", self)
        self.reject_region_button = QPushButton("拒绝当前帧区域", self)
        self.remove_key_button = QPushButton("删除当前帧区域", self)
        self.review_region_button.clicked.connect(lambda: self._review_spatial("human_reviewed"))
        self.reject_region_button.clicked.connect(lambda: self._review_spatial("rejected"))
        self.remove_key_button.clicked.connect(self._remove_spatial)
        for button in (self.review_region_button, self.reject_region_button, self.remove_key_button): row.addWidget(button)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.track_frames = QSpinBox(self); self.track_frames.setRange(1, 300); self.track_frames.setValue(30)
        self.track_button = QPushButton("跟踪建议 · 当前复核帧", self)
        self.track_button.setToolTip("先将教学结束帧设到待评测区间末尾；从当前人工复核框前推最多300帧。每个结果仍须人工复核。")
        self.track_button.clicked.connect(self._propose_spatial)
        self.cancel_track_button = QPushButton("取消建议", self)
        self.cancel_track_button.clicked.connect(self._cancel_proposals)
        row.addWidget(self.track_frames); row.addWidget(self.track_button); row.addWidget(self.cancel_track_button)
        layout.addLayout(row)
        self.spatial_status = QLabel("离线屏幕区域；建议须逐帧复核，插值仅作预览。", self)
        self.spatial_status.setWordWrap(True); layout.addWidget(self.spatial_status)
        self.geometry_label = QLabel(self); self.geometry_label.setWordWrap(True); layout.addWidget(self.geometry_label)
        self.baseline_status = QLabel("跟踪基线：先人工确认首帧身份，再生成建议。相似度不代表身份概率。", self)
        self.baseline_status.setWordWrap(True); layout.addWidget(self.baseline_status)
        self.baseline_verdict = QComboBox(self)
        for code, label in TRACKING_REVIEW_LABELS.items(): self.baseline_verdict.addItem(label, code)
        layout.addWidget(self.baseline_verdict)
        row = QHBoxLayout()
        self.baseline_review_button = QPushButton("记录本帧基线判读", self)
        self.baseline_review_button.setToolTip("首帧已确认，请从下一帧开始。只评判原候选，不接受标注、不写 Dataset。未查看帧保持 UNKNOWN。")
        self.baseline_review_button.clicked.connect(self._review_baseline_frame)
        self.baseline_stop_button = QPushButton("查看停止帧", self)
        self.baseline_stop_button.clicked.connect(self._seek_baseline_stop)
        row.addWidget(self.baseline_review_button); row.addWidget(self.baseline_stop_button); layout.addLayout(row)
        row = QHBoxLayout()
        self.baseline_range_start, self.baseline_range_end = QSpinBox(self), QSpinBox(self)
        for label, spin in (("判读起始帧", self.baseline_range_start), ("结束帧", self.baseline_range_end)):
            spin.setRange(1, 1); spin.setKeyboardTracking(False)
            row.addWidget(QLabel(label, self)); row.addWidget(spin)
            spin.valueChanged.connect(self._baseline_range_changed)
        layout.addLayout(row)
        self.baseline_range_verdict = QComboBox(self)
        for code in ("correct", "incorrect", "wrong_position", "wrong_identity", "unknown"):
            self.baseline_range_verdict.addItem(TRACKING_REVIEW_LABELS[code], code)
        self.baseline_range_verdict.currentIndexChanged.connect(self._baseline_range_changed)
        layout.addWidget(self.baseline_range_verdict)
        self.baseline_range_inspected = QCheckBox("我已逐帧目视检查所选区间内的候选", self)
        self.baseline_range_inspected.setToolTip("显示过不等于人工已检查。未显示、缺候选、停止边界和人工参考框会跳过。")
        self.baseline_range_inspected.toggled.connect(self._controls)
        layout.addWidget(self.baseline_range_inspected)
        self.baseline_range_button = QPushButton("批量记录已检查区间…", self)
        self.baseline_range_button.clicked.connect(self._review_baseline_range)
        layout.addWidget(self.baseline_range_button)
        row = QHBoxLayout()
        self.baseline_undo_button = QPushButton("撤销基线判读", self)
        self.baseline_redo_button = QPushButton("重做基线判读", self)
        self.baseline_undo_button.clicked.connect(lambda: self._restore_baseline_reviews())
        self.baseline_redo_button.clicked.connect(lambda: self._restore_baseline_reviews(redo=True))
        row.addWidget(self.baseline_undo_button); row.addWidget(self.baseline_redo_button); layout.addLayout(row)
        self.baseline_export_button = QPushButton("导出跟踪基线报告…", self)
        self.baseline_export_button.setToolTip("导出后再保存教学或重新框选首帧；本次候选与判读仅在当前面板暂存。")
        self.baseline_export_button.clicked.connect(self._export_baseline)
        layout.addWidget(self.baseline_export_button)
        layout.addWidget(QLabel("人工复核状态（仅教学说明）", self))
        self.review_status = QComboBox(self)
        self.review_status.setObjectName("gameplayTeachingReviewStatus")
        for code, label in REVIEW_LABELS.items(): self.review_status.addItem(label, code)
        layout.addWidget(self.review_status)
        row = QHBoxLayout()
        self.save_button = QPushButton("保存教学", self)
        self.save_button.setObjectName("gameplayTeachingSave")
        self.save_button.setToolTip('填写说明，并让起止帧覆盖全部空间关键帧。只有保存成功并出现在教学列表中才已持久化；失败时草稿保留。')
        self.save_button.clicked.connect(self._save)
        self.delete_button = QPushButton("删除教学", self)
        self.delete_button.setObjectName("gameplayTeachingDelete")
        self.delete_button.clicked.connect(self._delete)
        row.addWidget(self.save_button); row.addWidget(self.delete_button); layout.addLayout(row)
        from automation_studio.ui_qt.gameplay_mechanic_teaching import GameplayMechanicEditor
        self.mechanic_editor = GameplayMechanicEditor(self)
        layout.addWidget(self.mechanic_editor)
        from automation_studio.ui_qt.gameplay_teaching_candidate import GameplayTeachingCandidateWidget
        self.candidate_editor = GameplayTeachingCandidateWidget(self)
        layout.addWidget(self.candidate_editor)
        layout.addStretch(1)
        for signal in (self.description.textChanged, self.suggestion.textChanged, self.success_note.textChanged,
                self.kind.currentIndexChanged, self.start_frame.valueChanged, self.end_frame.valueChanged):
            signal.connect(self._modified)
        self.review_status.currentIndexChanged.connect(self._review_changed)
        self.spatial_role.currentIndexChanged.connect(self._spatial_role_changed)
        self.retire()

    def _clear_baseline(self):
        self._baseline = None; self._baseline_reviews = {}; self._baseline_cursor = None
        self._baseline_identity = ""; self._baseline_viewed = {}
        self._baseline_undo = []; self._baseline_redo = []; self._baseline_range_key = None
        self.baseline_range_inspected.setChecked(False)

    def has_unsaved_edits(self):
        return self._dirty or getattr(self.mechanic_editor,'_dirty',False)

    def showEvent(self,event):
        window=self.window()
        if self._guard_window is not window:
            if self._guard_window is not None:
                try:self._guard_window.removeEventFilter(self)
                except RuntimeError:pass
            self._guard_window=window;window.installEventFilter(self)
        super().showEvent(event)

    def eventFilter(self,watched,event):
        closing=event.type()==QEvent.Close or (event.type()==QEvent.KeyPress and event.key()==Qt.Key_Escape)
        if watched is self._guard_window and closing and self.has_unsaved_edits():
            if not self.confirm_discard():event.ignore();return True
        return super().eventFilter(watched,event)

    def _persistence_status(self):
        saved=len(self._record.spatial_keyframes) if self._record else 0
        text=(f'未保存草稿：{len(self._spatial)} 个空间关键帧，尚未写入 Dataset；载入时正式记录 {saved} 个。请填写说明并点击「保存教学」。'
            if self.has_unsaved_edits() else f'载入的正式记录：{saved} 个空间关键帧。新教学在「保存教学」成功前仅为草稿。')
        self.persistence_label.setText(text)

    def _suspend(self,reason):
        self._cancel_proposals();self._suspended=True;self._suspend_reason=reason;self._invalid=True
        self.host.canvas._on_box_drawn=None
        self.host.canvas.mask_editor.configure();self.host.canvas.mask_overlays.clear()
        for item in self.host.canvas.scene().items():
            if str(item.data(0) or '').startswith(('teaching:','mechanic:')):self.host.canvas.scene().removeItem(item)
        self.timeline.scene().clear();self.timeline._layout_key=self.timeline._cursor=None
        self.setEnabled(True)
        for child in self.children():
            if isinstance(child,QWidget):child.setEnabled(False)
        for child in (self.status,self.persistence_label,self.location_label,self.new_button,self.reload_button):child.setEnabled(True)
        self.status.setText('来源或画面暂不可用；未保存内容仍保留，禁止用于当前画面。\n'+reason+
            '\n恢复原来源后可继续；新建／重载会先确认放弃。')
        self._persistence_status()

    def retire(self,*,discard=False,reason='Replay 来源或显示上下文已撤销'):
        if not discard and self.has_unsaved_edits():
            self._suspend(reason);return
        self._suspended=False;self._suspend_reason=''
        for child in self.children():
            if isinstance(child,QWidget):child.setEnabled(True)
        self._cancel_proposals()
        self._clear_baseline()
        self.mechanic_editor.retire()
        self.candidate_editor.retire()
        self._loading = True
        self._context = self._base = self._record = self._region = None
        self._region_frame_id = ""
        self._records = self._valid = self._frames = ()
        self._spatial = (); self.spatial_list.clear(); self.geometry_label.clear()
        self._snapshot_key = self._spatial_list_key = None
        self.timeline._layout_key = self.timeline._cursor = None
        self._dirty = self._invalid = False
        self._loading = True
        self.description.clear(); self.suggestion.clear(); self.success_note.clear(); self.review_status.setCurrentIndex(0)
        self.records_list.clear(); self.timeline.scene().clear()
        self.location_label.setText("请先选择一段录像；教学保存至所选录像的正式资源。")
        self.video_range_label.clear()
        self.region_label.setText("可在画面拖框；框仅关联所选帧，不自动追踪。")
        self._loading = False
        self._persistence_status()
        self.setEnabled(False)

    def _discard_allowed(self):
        return not self.has_unsaved_edits() or QMessageBox.question(self, "放弃未保存教学？",
            f"继续会放弃尚未保存的修改，包含 {len(self._spatial)} 个草稿空间关键帧。尚未写入 Dataset，放弃后无法恢复。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def confirm_discard(self):
        if not self._discard_allowed():return False
        self.retire(discard=True);return True

    def _new_record(self, *, ask=True):
        if ask:
            if not self.confirm_discard():return
            self.refresh()
        elif self.has_unsaved_edits():
            self._suspend('内部刷新不能自动新建教学并覆盖未保存内容');return
        if not self._frames or self._suspended:return
        self._cancel_proposals()
        self._clear_baseline()
        self._loading = True
        self._record = self._region = None; self._region_frame_id = ""
        self._spatial = ()
        self._base = (self.host.session.project.revision, self.host.session.project.project_hash)
        self._dirty = self._invalid = False
        self.description.clear(); self.suggestion.clear(); self.success_note.clear()
        self.review_status.setCurrentIndex(0)
        local = self.host.timeline_slider.value() + 1
        self.start_frame.setRange(1, len(self._frames)); self.end_frame.setRange(1, len(self._frames))
        self.start_frame.setValue(local); self.end_frame.setValue(local)
        self.records_list.clearSelection()
        self.records_list.setCurrentItem(None)
        self._loading = False
        self.status.setText("新人工教学；选择帧区间、拖框并写一句说明，再保存。")
        self._controls()

    def _reload(self):
        if not self.confirm_discard(): return
        self.host.refresh_source(force=True)
        if self.host.session is not None: self._new_record(ask=False)
        self.host._render_current() if self.host.session is not None else None

    def _modified(self, *_args):
        if self._loading: return
        self._dirty = True
        self.review_status.blockSignals(True); self.review_status.setCurrentIndex(0); self.review_status.blockSignals(False)
        self._controls()

    def _review_changed(self, *_args):
        if not self._loading: self._dirty = True; self._controls()

    def _controls(self):
        self._persistence_status()
        if self._suspended:
            self.save_button.setEnabled(False);self.delete_button.setEnabled(False);return
        current = self.host.session.project if self.host.session is not None else None
        conflict = bool(current and self._base != (current.revision, current.project_hash))
        if conflict:
            self.status.setText("录像资源已被其他编辑器修改；未保存内容仍保留。请重载教学并重新确认。")
        self.save_button.setEnabled(bool(current and self._base and not conflict and not self._invalid and self.description.toPlainText().strip()))
        self.delete_button.setEnabled(bool(current and self._record and not conflict))
        self.clear_region.setEnabled(self._region is not None or bool(self._spatial))
        key = self._current_spatial()
        visible = current is not None and self.host._displayed_frame_id == self.host.session.current_frame_id
        for button in (self.review_region_button, self.reject_region_button, self.remove_key_button):
            button.setEnabled(key is not None and visible and not conflict and not self._invalid)
        self.track_button.setEnabled(key is not None and key.origin == "manual" and key.review == "human_reviewed"
            and visible and self._proposal_worker is None and not conflict and not self._invalid)
        self.cancel_track_button.setEnabled(self._proposal_worker is not None)
        baseline_valid = bool(self._baseline and current and current.project_hash == self._baseline["project_hash"]
            and self._baseline["seed"]["role"] == self.spatial_role.currentData())
        fid = self.host.session.current_frame_id if current else ""
        reviewable = baseline_valid and fid in {f["frame_id"] for f in self._baseline["frames"][1:]}
        self.baseline_review_button.setEnabled(bool(reviewable and visible and not conflict and not self._invalid))
        self.baseline_export_button.setEnabled(baseline_valid)
        self.baseline_stop_button.setEnabled(bool(baseline_valid and self._baseline["stopped_frame_id"]))
        range_key = id(self._baseline) if baseline_valid else None
        if range_key != self._baseline_range_key:
            self._baseline_range_key = range_key
            if baseline_valid:
                frames = self._baseline["frames"]
                first = frame_position(self._frames, frames[min(1, len(frames) - 1)]["frame_id"]) + 1
                last = frame_position(self._frames, frames[-1]["frame_id"]) + 1
                for spin, value in ((self.baseline_range_start, first), (self.baseline_range_end, last)):
                    spin.blockSignals(True); spin.setRange(first, last); spin.setValue(value); spin.blockSignals(False)
            self.baseline_range_inspected.setChecked(False)
        range_valid = bool(baseline_valid and not conflict and not self._invalid and self._proposal_worker is None)
        for widget in (self.baseline_range_start, self.baseline_range_end, self.baseline_range_verdict, self.baseline_range_inspected):
            widget.setEnabled(range_valid)
        self.baseline_range_button.setEnabled(bool(range_valid and self._baseline["proposals"]
            and self.baseline_range_inspected.isChecked()))
        self.baseline_undo_button.setEnabled(bool(range_valid and self._baseline_undo))
        self.baseline_redo_button.setEnabled(bool(range_valid and self._baseline_redo))
        cursor = (id(self._baseline), fid)
        if cursor != self._baseline_cursor:
            verdict = self._baseline_reviews.get(fid, {}).get("verdict", "unknown")
            self.baseline_verdict.setCurrentIndex(self.baseline_verdict.findData(verdict))
            self._baseline_cursor = cursor
        if self._baseline:
            count = sum(r["verdict"] != "unknown" for r in self._baseline_reviews.values())
            total = len(self._baseline["frames"]) - 1
            self.baseline_status.setText(f"原始候选 {len(self._baseline['proposals'])}；人工判读 {count}/{total}，其余 UNKNOWN。"
                + f"已显示候选 {len(self._baseline_viewed)}（不等于已审核）。"
                + ("紫色点线是原候选；导出后再保存教学／开始新批次。重画不改写原候选。" if baseline_valid
                    else "来源或区域角色已变化，本报告不可继续判读／导出。"))
        else:
            self.baseline_status.setText("跟踪基线：先人工确认首帧身份，再生成建议。相似度不代表身份概率。")
        if self._frames and self.host.session is not None:
            start = self.host.session.video_pts_for_frame(self._frames[self.start_frame.value() - 1].frame_id)
            end = self.host.session.video_pts_for_frame(self._frames[self.end_frame.value() - 1].frame_id)
            self.video_range_label.setText(f"视频范围 PTS：{start / 1e6:.6f}–{end / 1e6:.6f}s"
                if start is not None and end is not None else "")

    def refresh(self):
        session = self.host.session
        if session is None or not self.host._active_sequence_id:
            self.retire(reason='请选择原录制段；不能跨录制段应用草稿。')
            if not self._suspended:self.status.setText("请选择一段录制；不能跨录制段建立教学事件。")
            return
        try:
            snapshot = (self.host._source_key, session.project.project_hash, self.host._active_sequence_id)
            rebuild = snapshot != self._snapshot_key
            frames = sequence_frames(session.project, self.host._active_sequence_id) if rebuild else self._frames
            context = (self.host._source_key, session.project.project_id, self.host._active_sequence_id,
                sequence_fingerprint(session.project, self.host._active_sequence_id)) if rebuild else self._context
            changed = self._context is not None and context != self._context
            if self._context != context:
                if self.has_unsaved_edits():
                    self._suspend('录像／录制段身份已变化；草稿仍绑定原来源，未自动移交。');return
                self.retire(discard=True); self._context = context; self._frames = frames
                self._new_record(ask=False)
                if changed: self.status.setText("录像／录制段已变化，旧编辑引用已撤销；请重新选择教学范围。")
            elif self._suspended:
                self._suspended=False;self._invalid=False;rebuild=True;self._snapshot_key=None
                if self._record is not None:
                    try:validate_teaching_reference(session.project,self._record,root=session.store.root)
                    except Exception:self._invalid=True
                for child in self.children():
                    if isinstance(child,QWidget):child.setEnabled(True)
                self.status.setText('已恢复相同来源；原未保存草稿仍保留。上次暂停：'+self._suspend_reason)
            self.setEnabled(True)
            self._frames = frames
            self.location_label.setText(f"保存到：{session.store.path}\n人工教学证据；不写入训练标签或已安装技能。")
            if rebuild:
                self._records = tuple(r for r in teaching_records(session.project) if r.sequence_id == self.host._active_sequence_id)
                valid = []
                self.records_list.blockSignals(True)
                self.records_list.clear()
                for record in self._records:
                    try:
                        start, end = validate_teaching_reference(session.project, record, root=session.store.root)
                        valid.append(record)
                        label = f"{dict((c, l) for c, l, _ in TRACKS)[record.kind]} · 第 {start + 1}–{end + 1} 帧"
                    except Exception:
                        label = "来源已失效 · 不应用到当前画面"
                    item = QListWidgetItem(label + "\n" + record.description[:100])
                    item.setData(Qt.UserRole, (record.record_id, repr(context)))
                    item.setToolTip(f"{record.description}\n{REVIEW_LABELS[record.review_status]} · 修订 {record.revision}")
                    self.records_list.addItem(item)
                    if self._record and record.record_id == self._record.record_id: self.records_list.setCurrentItem(item)
                self.records_list.blockSignals(False)
                self._valid = tuple(valid)
                self._snapshot_key = snapshot
            current = frame_position(frames, session.current_frame_id)
            self.mechanic_editor.refresh(context, frames, self._valid)
            self.timeline.set_records(self._valid, frames, current, self._record.record_id if self._record else "", repr(context),
                session.video_pts_for_frame, self.mechanic_editor.timeline_mechanics())
            self._controls()
            self._overlay()
        except Exception as exc:
            reason=f'{type(exc).__name__}: {exc}'
            self.retire(reason=reason)
            if not self._suspended:self.status.setText('攻略教学来源不可用；不会使用旧标记。\n'+reason)

    def _list_selected(self, item, _previous):
        if item is None or self._loading: return
        old_id = self._record.record_id if self._record else ""
        if not self._select_record(*item.data(Qt.UserRole)):
            self.records_list.blockSignals(True)
            wanted = next((self.records_list.item(i) for i in range(self.records_list.count())
                if self.records_list.item(i).data(Qt.UserRole)[0] == old_id), None)
            self.records_list.setCurrentItem(wanted)
            self.records_list.blockSignals(False)

    def _select_record(self, record_id, expected_context, frame_id=None):
        if record_id.startswith("phase:"):
            if expected_context != repr(self._context): return False
            _, mechanic_id, phase_id = record_id.split(":")
            return self.mechanic_editor.select_timeline_phase(mechanic_id, phase_id, frame_id)
        if self._suspended or expected_context!=repr(self._context):return False
        if not self._discard_allowed(): return False
        self._dirty=False
        self.mechanic_editor.retire()  # explicit confirmation includes the nested unsaved form
        self.host.refresh_source()
        if self.host.session is None or expected_context != repr(self._context): return False
        record = next((r for r in self._records if r.record_id == record_id), None)
        if record is None: return False
        self._clear_baseline()
        self._cancel_proposals()
        self._loading = True
        self._record = record; self._base = (self.host.session.project.revision, self.host.session.project.project_hash)
        self._dirty = False; self._invalid = record not in self._valid
        self.description.setPlainText(record.description); self.suggestion.setText(record.suggestion)
        self.success_note.setText(record.success_note); self.kind.setCurrentIndex(self.kind.findData(record.kind))
        self.review_status.setCurrentIndex(self.review_status.findData(record.review_status))
        self._region, self._region_frame_id = record.region, record.region_frame_id
        self._spatial = record.spatial_keyframes
        if not self._invalid:
            start, end = validate_teaching_reference(self.host.session.project, record)
            self.start_frame.setValue(start + 1); self.end_frame.setValue(end + 1)
        self._loading = False
        self.status.setText("人工复核只确认教学说明，不等于动作验证成功。" if not self._invalid
            else "原教学与当前录像不匹配，禁止应用或保存；可以显式删除这条失效记录。")
        if not self._invalid:
            self.host.timeline_slider.setValue(frame_position(self._frames, frame_id) if frame_id else start)
        self.host._render_current()
        return True

    def box_drawn(self, box):
        if not self.isEnabled() or self.host.session is None or not self.host.teaching_button.isChecked(): return
        if self.mechanic_editor.edit_regions.isChecked():
            self.mechanic_editor.box_drawn(box)
            return
        if self._invalid: return
        if self._base != (self.host.session.project.revision, self.host.session.project.project_hash): return
        if self.host._displayed_frame_id != self.host.session.current_frame_id: return
        self._region, self._region_frame_id = box, self.host.session.current_frame_id
        key = SpatialTeachingKeyframe(self._region_frame_id, self.host.session.current_video_time_us(),
            self.spatial_role.currentData(), self.spatial_shape.currentData(), box)
        self._drop_following_pending(key)
        # Repainting an anchor invalidates every suggestion derived from it.
        self._spatial = tuple(k for k in self._spatial if not (k.role == key.role
            and (k.frame_id == key.frame_id or k.seed_frame_id == key.frame_id))) + (key,)
        self._sort_spatial()
        self._modified(); self.host._render_current()

    def _remove_region(self):
        if len(self._spatial)>1 and QMessageBox.question(self,'移除全部草稿区域？',
                f'将从当前编辑中移除 {len(self._spatial)} 个空间关键帧；保存后才会修改正式记录。',
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        self._cancel_proposals()
        self._region = None; self._region_frame_id = ""
        self._spatial = ()
        self._modified(); self.host._render_current()

    def _overlay(self):
        if not self.host.teaching_button.isChecked(): return
        from PySide6.QtWidgets import QGraphicsRectItem
        canvas = self.host.canvas
        # Parent host has just repainted verified pixels/YOLO boxes. Strategy
        # overlays are visually distinct and never become annotation records.
        for record in self._valid:
            if record.spatial_keyframes:
                if not self._record or record.record_id != self._record.record_id:
                    self._draw_spatial(record)
                continue
            if record.region is not None and record.region_frame_id == self.host.session.current_frame_id:
                if self._record and record.record_id == self._record.record_id: continue
                b = record.region
                item = QGraphicsRectItem(QRectF(b.x, b.y, b.width, b.height))
                item.setData(0, "teaching:" + record.record_id)
                item.setPen(QPen(QColor("#ffb368"), 2, Qt.DashLine)); item.setZValue(4)
                item.setToolTip(record.description); canvas.scene().addItem(item)
        if self._region is not None and not self._spatial and self._region_frame_id == self.host.session.current_frame_id and not self._invalid:
            b = self._region
            item = QGraphicsRectItem(QRectF(b.x, b.y, b.width, b.height))
            item.setData(0, "teaching:draft")
            item.setPen(QPen(QColor("#ffffff"), 2, Qt.DashLine)); item.setZValue(5)
            canvas.scene().addItem(item)
        if self._region is not None:
            try: pos = frame_position(self._frames, self._region_frame_id) + 1
            except TrainingDatasetProjectError: pos = "来源失效"
            b = self._region
            self.region_label.setText(f"框选属于第 {pos} 帧 · 源像素 ({b.x:g}, {b.y:g}) {b.width:g}×{b.height:g}\n不会自动追踪或生成 YOLO 标签。")
        else:
            self.region_label.setText("可在画面拖框；框仅关联所选帧，不自动追踪。")
        self._refresh_spatial_list()
        if self._spatial and not self._invalid:
            self._draw_spatial(self._draft_record())
            state='未保存草稿' if self._dirty else '已保存正式记录'
            self.region_label.setText(f"{state}中 {len(self._spatial)} 个空间关键帧；拖框只修改当前帧和所选角色。\n"
                "其他位置仅显示该帧建议或明确标记的插值预览，不重复首帧静态框。")
        if self._baseline and self._baseline["project_hash"] == self.host.session.project.project_hash:
            original = next((p for p in self._baseline["proposals"]
                if p["frame_id"] == self.host.session.current_frame_id), None)
            if original:
                b = original["region"]
                item_type = QGraphicsEllipseItem if original["shape"] == "ellipse" else QGraphicsRectItem
                item = item_type(QRectF(b["x"], b["y"], b["width"], b["height"]))
                item.setData(0, "teaching:tracking-baseline")
                item.setPen(QPen(QColor("#ef90e8"), 2, Qt.DotLine)); item.setZValue(6)
                item.setToolTip(f"本次原始 Tracker 候选（非真值）· 相似度 {original['confidence']:.3f}，不是身份概率")
                canvas.scene().addItem(item)
                if (self.host._displayed_frame_id == original["frame_id"]
                        and self.spatial_role.currentData() == self._baseline["seed"]["role"]):
                    self._baseline_viewed[original["frame_id"]] = tracking_candidate_fingerprint(self._baseline_identity, original)
                    self._controls()
        facts = None if self._invalid else relative_geometry([
            k for k in self._spatial if k.frame_id == self.host.session.current_frame_id])
        if facts:
            position = frame_position(self._frames, self.host.session.current_frame_id)
            prior_ids = {k.frame_id for k in self._spatial if frame_position(self._frames, k.frame_id) < position}
            prior = next((f for f in (relative_geometry([k for k in self._spatial if k.frame_id == fid])
                for fid in sorted(prior_ids, key=lambda fid: frame_position(self._frames, fid), reverse=True)) if f), None)
            delta = ""
            if prior:
                dx, dy = (a - b for a, b in zip(facts["center_delta"], prior["center_delta"]))
                delta = f"；相对偏移变化 ({dx:g}, {dy:g})px"
            self.geometry_label.setText(f"同帧人工复核：玩家中心在危险区内={facts['player_center_inside_danger']}；"
                f"区域重叠={facts['overlap']}；交集面积 {facts['intersection_area_px2']:.1f}px²"
                + ("（椭圆为128边内接多边形估计）" if facts["area_method"] != "exact_rectangle" else "")
                + delta + "。仅屏幕几何，不证明世界移动或动作成功。")
        else: self.geometry_label.setText("需在同帧分别复核玩家和危险区域，才能显示相对几何；插值不参与事实计算。")
        self.mechanic_editor.render_overlay()

    def _draft_record(self):
        fields = dict(start_frame_id=self._frames[self.start_frame.value() - 1].frame_id,
            end_frame_id=self._frames[self.end_frame.value() - 1].frame_id,
            kind=self.kind.currentData(), description=self.description.toPlainText() or "未保存空间教学",
            suggestion=self.suggestion.text(), success_note=self.success_note.text(),
            region=self._region, region_frame_id=self._region_frame_id,
            spatial_keyframes=self._spatial, review_status=self.review_status.currentData())
        if self._record: return replace(self._record, **fields)
        return GameplayTeachingRecord("teaching." + "0" * 32, self.host.session.project.project_id,
            self.host._active_sequence_id, self._context[3], **fields)

    def _sort_spatial(self):
        self._spatial = tuple(sorted(self._spatial, key=lambda k: (frame_position(self._frames, k.frame_id), k.role)))

    def _drop_following_pending(self, key):
        position = frame_position(self._frames, key.frame_id)
        self._spatial = tuple(k for k in self._spatial if not (k.role == key.role and k.origin == "tracker"
            and k.review == "pending" and frame_position(self._frames, k.frame_id) > position
            and frame_position(self._frames, k.seed_frame_id) <= position))

    def _current_spatial(self):
        if self.host.session is None: return None
        return next((k for k in self._spatial if k.frame_id == self.host.session.current_frame_id
            and k.role == self.spatial_role.currentData()), None)

    def _spatial_role_changed(self):
        if not self._loading and self.host.session is not None:
            self._controls()

    def _refresh_spatial_list(self):
        self.spatial_list.blockSignals(True)
        rebuild = self._spatial_list_key != self._spatial
        if not rebuild:
            row = self._spatial_rows.get((self.host.session.current_frame_id, self.spatial_role.currentData()), -1)
            self.spatial_list.setCurrentRow(row)
            self.spatial_list.blockSignals(False)
            return
        if rebuild: self.spatial_list.clear()
        self._spatial_rows = {}
        for index, k in enumerate(self._spatial):
            pts = f" · PTS {k.pts_us / 1e6:.6f}s" if k.pts_us is not None else " · 无视频 PTS"
            review = {"pending": "待逐帧复核", "human_reviewed": "人工已复核", "rejected": "已拒绝"}[k.review]
            if rebuild:
                item = QListWidgetItem(f"第 {frame_position(self._frames, k.frame_id) + 1} 帧 · {ROLE_LABELS[k.role]} · "
                    + ("椭圆" if k.shape == "ellipse" else "矩形") + pts + "\n"
                    + ("人工框选" if k.origin == "manual" else f"跟踪建议 {k.confidence:.2f}") + " · " + review)
                item.setData(Qt.UserRole, (k.frame_id, k.role))
                self.spatial_list.addItem(item)
                self._spatial_rows[(k.frame_id, k.role)] = index
            else: item = self.spatial_list.item(index)
            if self.host.session.current_frame_id == k.frame_id and self.spatial_role.currentData() == k.role:
                self.spatial_list.setCurrentItem(item)
        self.spatial_list.blockSignals(False)
        self._spatial_list_key = self._spatial

    def _spatial_selected(self, item, _previous):
        if item is None or self._loading or self.host.session is None: return
        frame_id, role = item.data(Qt.UserRole)
        if not any(k.frame_id == frame_id and k.role == role for k in self._spatial): return
        self.spatial_role.setCurrentIndex(self.spatial_role.findData(role))
        self.host.timeline_slider.setValue(frame_position(self._frames, frame_id))
        key = self._current_spatial()
        if key: self.spatial_shape.setCurrentIndex(self.spatial_shape.findData(key.shape))
        self._controls()

    def _review_spatial(self, review):
        key = self._current_spatial()
        if key is None or self._invalid: return
        # The current Replay pixels must be successfully revalidated/displayed
        # before an explicit human review can confer observation status.
        try:
            self.host.refresh_source()
            if key not in self._spatial or self._base != (self.host.session.project.revision, self.host.session.project.project_hash):
                return
            self.host._render_current()
            if self.host._displayed_frame_id != key.frame_id:
                self.spatial_status.setText("请等待对应真实帧显示后再复核。")
                return
            self._spatial = tuple(replace(k, review=review) if k == key else k for k in self._spatial)
            if review == "rejected":
                self._drop_following_pending(key)
                self._spatial = tuple(k for k in self._spatial if not (k.role == key.role and k.seed_frame_id == key.frame_id))
            self._modified(); self.host._render_current()
        except Exception as exc:
            self.spatial_status.setText("未复核；无法确认当前真实帧：" + str(exc))

    def _remove_spatial(self):
        key = self._current_spatial()
        if key is None: return
        self._drop_following_pending(key)
        self._spatial = tuple(k for k in self._spatial if k != key and not (
            k.role == key.role and k.seed_frame_id == key.frame_id))
        if self._region_frame_id == key.frame_id:
            self._region = None; self._region_frame_id = ""
        self._modified(); self.host._render_current()

    def _cancel_proposals(self):
        if self._proposal_worker is not None:
            self._proposal_worker.cancelled.set()
            self.spatial_status.setText("已取消；尚未接受的计算结果不会进入教学。")

    def _propose_spatial(self):
        if not self.track_button.isEnabled(): return
        if self._baseline_reviews and QMessageBox.question(self, "替换本次基线候选？",
                "本次原始候选和判读仅在面板暂存；请先导出报告。继续将开始独立的新批次。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
        try:
            self.host.refresh_source()
            record, seed = self._draft_record(), self._current_spatial()
            validate_teaching_reference(self.host.session.project, record, root=self.host.session.store.root)
            context, base, snapshot = self._context, self._base, record.to_dict()
            reader = self.host.session
            root, count = reader.store.root, self.track_frames.value()
            diagnostics = {}
            worker = _SpatialProposalRequest(lambda cancel: propose_spatial_keyframes(root, record, seed,
                max_frames=count, cancelled=cancel, reader=reader, diagnostics=diagnostics), self)
            self._proposal_worker = worker
            def finish(result):
                if self._proposal_worker is not worker: return
                self._proposal_worker = None
                try:
                    if worker.cancelled.is_set(): return
                    self.host.refresh_source()
                    if self._context != context or self._base != base or self.host.session is None:
                        return
                    if self._draft_record().to_dict() != snapshot or base != (
                            self.host.session.project.revision, self.host.session.project.project_hash):
                        self.spatial_status.setText("计算期间教学或来源变化；已撤销这批建议，请重新检查。")
                        return
                    if isinstance(result, Exception): raise result
                    proposals, reason, stop_frame = result
                    self._clear_baseline()
                    self._baseline = diagnostics
                    self._baseline_identity = tracking_baseline_fingerprint(diagnostics)
                    # Preserve every explicit human edit/review. Suggestions can
                    # replace only prior unreviewed proposals from this seed.
                    proposed_ids = {(k.frame_id, k.role) for k in proposals}
                    retained = tuple(k for k in self._spatial if not (k.origin == "tracker" and k.review == "pending"
                        and k.role == seed.role and (k.seed_frame_id == seed.frame_id or (k.frame_id, k.role) in proposed_ids)))
                    identities = {(k.frame_id, k.role) for k in retained}
                    additions = tuple(k for k in proposals if (k.frame_id, k.role) not in identities)
                    merged = retained + additions
                    from automation_studio.gameplay_spatial_teaching import MAX_SPATIAL_KEYFRAMES
                    if len(merged) > MAX_SPATIAL_KEYFRAMES:
                        raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_BUDGET_INVALID")
                    self._spatial = merged
                    self._sort_spatial(); self._modified(); self.host._render_current()
                    messages = {"LOW_CONFIDENCE": "画面不再可靠匹配（可能遮挡或目标消失），已停止建议，请人工补关键帧",
                        "CENTER_JUMP": "位置突变，已停止建议，请人工复核镜头或目标变化",
                        "TOUCHES_FRAME_EDGE": "区域触及画面边缘，已停止建议，请人工复核",
                        "TEMPLATE_UNINFORMATIVE": "区域纹理不足，无法可靠跟踪，请人工补关键帧",
                        "FRAME_DIMENSIONS_CHANGED": "画面尺寸改变，已停止建议"}
                    stopped = f" · 第 {frame_position(self._frames, stop_frame) + 1} 帧" if stop_frame else ""
                    self.spatial_status.setText(f"新增 {len(additions)} 个待审核建议；"
                        + messages.get(reason, "到达区间或本次帧数预算") + stopped + f" [{reason}]。不会生成 YOLO 标签。")
                except Exception as exc: self.spatial_status.setText("未应用跟踪建议：" + str(exc))
                finally:
                    worker.deleteLater()
                    if self.host.session is not None: self._controls()
            worker.completed.connect(finish)
            self.spatial_status.setText("正在按需解码并计算有界跟踪建议，可继续浏览或取消…")
            self._controls(); worker.start()
        except Exception as exc: self.spatial_status.setText("无法提出建议：" + str(exc))

    def _seek_baseline_stop(self):
        if self._baseline and self.baseline_stop_button.isEnabled():
            self.host.timeline_slider.setValue(frame_position(self._frames, self._baseline["stopped_frame_id"]))

    def _review_baseline_frame(self):
        if not self.baseline_review_button.isEnabled(): return
        baseline = self._baseline
        try:
            self.host.refresh_source()
            if baseline is not self._baseline or self.host.session is None:
                raise TrainingDatasetProjectError("TRACKING_BASELINE_SOURCE_CHANGED")
            fid = self.host.session.current_frame_id
            self.host._render_current()
            if self.host._displayed_frame_id != fid:
                raise TrainingDatasetProjectError("TRACKING_BASELINE_WAIT_FOR_REAL_FRAME")
            review = {"verdict": self.baseline_verdict.currentData()}
            key = self._current_spatial()
            if key and key.origin == "manual" and key.review == "human_reviewed" and review["verdict"] not in {"unknown", "not_visible"}:
                review["reference_bbox"] = key.region.to_dict()
            proposed = {**self._baseline_reviews, fid: review}
            self._commit_baseline_reviews(proposed, "单帧人工判读", verify_files=False)
        except Exception as exc:
            self.spatial_status.setText(f"未记录基线判读：{type(exc).__name__}: {exc}")

    def _baseline_range_changed(self, *_args):
        self.baseline_range_inspected.setChecked(False)
        self._controls()

    def _require_baseline_identity(self, baseline):
        if (baseline is None or baseline is not self._baseline or self.host.session is None
                or self.host._active_sequence_id != baseline["record"]["sequence_id"]
                or self.spatial_role.currentData() != baseline["seed"]["role"]
                or tracking_baseline_fingerprint(baseline) != self._baseline_identity):
            raise TrainingDatasetProjectError("TRACKING_BASELINE_IDENTITY_CHANGED")
        current = self.host.session.project
        if current.project_id != baseline["project_id"] or current.project_hash != baseline["project_hash"]:
            raise TrainingDatasetProjectError("TRACKING_BASELINE_SOURCE_CHANGED")

    def _commit_baseline_reviews(self, proposed, label, *, verify_files=True):
        self._require_baseline_identity(self._baseline)
        tracking_baseline_report(self.host.session, self._baseline, proposed, verify_files=verify_files)
        if proposed == self._baseline_reviews: return
        # Same bounded snapshot history pattern as the existing document editor;
        # only disposable verdicts, never pixels or AnnotationProject state.
        self._baseline_undo.append((self._baseline_identity, label, deepcopy(self._baseline_reviews), deepcopy(proposed)))
        del self._baseline_undo[:-50]
        self._baseline_redo.clear()
        self._baseline_reviews = deepcopy(proposed); self._baseline_cursor = None
        self.baseline_range_inspected.setChecked(False)
        self._controls()

    def _restore_baseline_reviews(self, *, redo=False):
        history = self._baseline_redo if redo else self._baseline_undo
        if not history: return
        baseline = self._baseline
        try:
            self.host.refresh_source()
            self._require_baseline_identity(baseline)
            fingerprint, label, before, after = history[-1]
            expected, restored = (before, after) if redo else (after, before)
            if fingerprint != self._baseline_identity or self._baseline_reviews != expected:
                raise TrainingDatasetProjectError("TRACKING_BASELINE_HISTORY_CHANGED")
            tracking_baseline_report(self.host.session, baseline, restored)
            history.pop()
            (self._baseline_undo if redo else self._baseline_redo).append((fingerprint, label, before, after))
            self._baseline_reviews = deepcopy(restored); self._baseline_cursor = None
            self.baseline_range_inspected.setChecked(False)
            self._controls()
            self.spatial_status.setText(("已重做：" if redo else "已撤销：") + label + "；原候选、空间框和 Dataset 不变。")
        except Exception as exc:
            self.spatial_status.setText(f"未恢复判读：{type(exc).__name__}: {exc}")

    def _review_baseline_range(self):
        if not self.baseline_range_button.isEnabled(): return
        baseline = self._baseline
        try:
            self.host._pause_playback()
            first, last = self.baseline_range_start.value(), self.baseline_range_end.value()
            verdict = self.baseline_range_verdict.currentData()
            confirmed = self.baseline_range_inspected.isChecked()
            before, inspected = deepcopy(self._baseline_reviews), dict(self._baseline_viewed)
            self.host.refresh_source()
            self._require_baseline_identity(baseline)
            kwargs = dict(start_frame_id=self._frames[first - 1].frame_id, end_frame_id=self._frames[last - 1].frame_id,
                verdict=verdict, inspected_candidates=inspected, inspection_confirmed=confirmed,
                expected_fingerprint=self._baseline_identity)
            _, summary = review_tracking_baseline_range(self.host.session, baseline, before, **kwargs, verify_files=False)
            count = len(summary["changed_frame_ids"])
            skipped = summary["skipped"]
            detail = (f"第 {first}–{last} 帧 → {TRACKING_REVIEW_LABELS[verdict]}\n拟更新 {count} 个候选。\n"
                f"跳过：缺候选 {skipped['no_candidate']}，停止边界 {skipped['stop_frame']}，未显示 {skipped['not_viewed']}，"
                f"身份变化 {skipped['identity_changed']}，已有人工参考框 {skipped['corrected_reference']}。")
            if not count:
                self.spatial_status.setText("没有可更新的候选；原判读不变。\n" + detail)
                return
            if QMessageBox.question(self, "确认已目视检查区间", detail
                    + "\n仅对已显示且来源/种子/候选身份一致的对象记录人工结论。已有判读可能更新，可撤销。"
                    + "\n不会接受训练真值、改动空间框或授予输入权限。确认已逐帧检查这些候选？",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
            self.host.refresh_source()
            self._require_baseline_identity(baseline)
            if (self._baseline_reviews != before or not self.baseline_range_inspected.isChecked()
                    or (self.baseline_range_start.value(), self.baseline_range_end.value(), self.baseline_range_verdict.currentData())
                        != (first, last, verdict)):
                raise TrainingDatasetProjectError("TRACKING_RANGE_REVIEW_CHANGED")
            proposed, final = review_tracking_baseline_range(self.host.session, baseline, before, **kwargs)
            self._commit_baseline_reviews(proposed, f"区间第 {first}–{last} 帧人工判读", verify_files=False)
            self.spatial_status.setText(f"已记录 {len(final['changed_frame_ids'])} 个候选；其余未改动，可撤销。\n" + detail)
        except Exception as exc:
            self.spatial_status.setText(f"未批量记录：{type(exc).__name__}: {exc}")

    def _export_baseline(self):
        if not self.baseline_export_button.isEnabled(): return
        try:
            self.host.refresh_source()
            tracking_baseline_report(self.host.session, self._baseline, self._baseline_reviews, verify_files=False)
            path, _ = QFileDialog.getSaveFileName(self, "导出只读跟踪评测报告（不写 Dataset）", "tracking-baseline.json", "JSON (*.json)")
            if not path: return
            # A report is not a second annotation store or a Dataset mutation.
            if Path(path).resolve().is_relative_to(self.host.session.store.root.resolve()):
                raise TrainingDatasetProjectError("TRACKING_BASELINE_EXPORT_OUTSIDE_DATASET_REQUIRED")
            if Path(path).exists():
                raise TrainingDatasetProjectError("TRACKING_BASELINE_EXPORT_NEW_FILE_REQUIRED", "请选择新的报告文件名，不覆盖现有资产。")
            report = tracking_baseline_report(self.host.session, self._baseline, self._baseline_reviews)
            output = QSaveFile(path)
            encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            if not output.open(QIODevice.WriteOnly): raise OSError(output.errorString())
            if output.write(encoded) != len(encoded) or not output.commit():
                output.cancelWriting(); raise OSError(output.errorString())
            self.spatial_status.setText("基线报告已导出；未审核帧为 UNKNOWN。未修改 Dataset、训练标签或 Live 资格。")
        except Exception as exc:
            self.spatial_status.setText(f"报告未导出：{type(exc).__name__}: {exc}")

    def _draw_spatial(self, record):
        current = self.host.session.current_frame_id
        for key, origin in regions_at_frame(record, self._frames, current,
                pts_us=self.host.session.current_video_time_us()):
            b = key.region
            item_type = QGraphicsEllipseItem if key.shape == "ellipse" else QGraphicsRectItem
            item = item_type(QRectF(b.x, b.y, b.width, b.height))
            label = "插值预览 · 未观察/未复核" if origin == "interpolation" else (
                "人工已复核" if key.review == "human_reviewed" else "待逐帧复核建议")
            color = "#ffb368" if key.role == "danger" else "#65c8e8"
            pen_style = Qt.SolidLine if key.review == "human_reviewed" and origin != "interpolation" else Qt.DashLine
            item.setPen(QPen(QColor(color), 2, pen_style)); item.setZValue(5)
            item.setData(0, "teaching:spatial:" + key.role); item.setToolTip(ROLE_LABELS[key.role] + " · " + label)
            scene = self.host.canvas.scene(); scene.addItem(item)
            text = scene.addSimpleText(ROLE_LABELS[key.role] + " · " + label)
            text.setFlag(QGraphicsItem.ItemIgnoresTransformations)
            text.setBrush(QColor(color)); text.setPos(b.x, max(0, b.y - 18 / max(.01, self.host.canvas.transform().m11())))
            text.setZValue(6)
            text.setData(0, "teaching:spatial-label")

    def _save(self):
        if self._suspended or not self.save_button.isEnabled(): return
        try:
            context, base = self._context, self._base
            self.host.refresh_source()
            session = self.host.session
            if self._suspended or session is None or self._context != context:
                raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_SOURCE_CHANGED")
            if base != (session.project.revision, session.project.project_hash):
                raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_PROJECT_CHANGED")
            fields = dict(start_frame_id=self._frames[self.start_frame.value() - 1].frame_id,
                end_frame_id=self._frames[self.end_frame.value() - 1].frame_id,
                kind=self.kind.currentData(), description=self.description.toPlainText(),
                suggestion=self.suggestion.text(), success_note=self.success_note.text(),
                region=self._region, region_frame_id=self._region_frame_id,
                spatial_keyframes=self._spatial,
                review_status=self.review_status.currentData())
            record = replace(self._record, **fields) if self._record else make_teaching_record(session.project,
                sequence_id=self.host._active_sequence_id, **fields)
            revision = self._record.revision if self._record else None
            session.save_gameplay_teaching(record, expected_revision=self._base[0],
                expected_project_hash=self._base[1], expected_record_revision=revision)
            self._dirty = False
            self._record = next(r for r in teaching_records(session.project) if r.record_id == record.record_id)
            self._base = (session.project.revision, session.project.project_hash)
            self.host._render_current()
            self.status.setText("教学已保存，可关闭后重新打开；仍是人工证据，不是已验证技能。")
        except Exception as exc:
            self.status.setText("教学未保存；保留输入内容，请检查来源／并发修改。\n" + str(exc))

    def _delete(self):
        if self._suspended or not self.delete_button.isEnabled(): return
        context, base, record = self._context, self._base, self._record
        if QMessageBox.question(self, "删除这条教学？", "只删除所选攻略教学，并放弃这条教学的未保存修改；录像与训练标注保持原样。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
        try:
            self.host.refresh_source()
            if self._suspended or self.host.session is None or context != self._context:
                raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_SOURCE_CHANGED")
            self.host.session.delete_gameplay_teaching(record.record_id, expected_revision=base[0],
                expected_project_hash=base[1], expected_record_revision=record.revision)
            self.retire(discard=True);self.refresh();self.host._render_current()
            self.status.setText("这条攻略教学已删除；录像与训练标注保留。")
        except Exception as exc:
            self.status.setText("未删除，请重载并复核当前教学。\n" + str(exc))
