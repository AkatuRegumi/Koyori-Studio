from __future__ import annotations

"""Layer 5B data-only Replay Review Workbench Qt surface.

This UI edits the durable Layer 5A AnnotationProject through ReplayReviewSession.
It owns presentation state only and has no RuntimePlan, Runner, input, live
capture-session, or model-promotion authority.
"""

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sys
import time
import threading
from bisect import bisect_right
from typing import Callable, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QObject, Signal, QEvent
from PySide6.QtGui import QAction, QColor, QBrush, QPen, QPixmap, QImage
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QComboBox,
    QFileDialog,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSlider,
    QScrollArea,
    QSplitter,
    QSizePolicy,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.replay_review_workbench import (
    ReplayReviewSession,
    TimelineState,
    resolve_replay_dataset_from_koyori_project,
    project_replay_context,
)
from automation_studio.training_dataset_project import AnnotationProject, AnnotationProjectStore, BoundingBox, TrainingDatasetProjectError
from automation_studio.koyori_project_context import ROLE_TRAINING_DATASET
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.koyori_project_manifest import load_koyori_project_manifest, KOYORI_PROJECT_MANIFEST_FILENAME
from .styles import apply_modern_theme
from .widgets.image_pixel_view import ImagePixelView


class _ReplayInfoLabel(QLabel):
    """Reserve text rows; content changes never resize the playback controls."""
    def __init__(self, parent, *, rows=2):
        super().__init__(parent)
        self._rows = rows
        self.setWordWrap(rows > 1)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self._reserve_height()

    def _reserve_height(self):
        margins = self.contentsMargins()
        self.setFixedHeight(self.fontMetrics().lineSpacing() * self._rows
            + margins.top() + margins.bottom() + 2 * self.margin() + 4)

    def changeEvent(self, event):
        super().changeEvent(event)
        if hasattr(self, "_rows") and event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._reserve_height()

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)  # Full information remains available on narrow panes.

    def clear(self):
        super().clear()
        self.setToolTip("")


def _confirm_recording_sequence_deletion(parent, preview, root):
    counts = {"标注": 0, "AnnotationTrack": 0, "教学": 0, "机制": 0, "HardSample": 0}
    counts.update(dict(preview.references))
    references = "；".join(f"{name} {count}" for name, count in counts.items())
    if not preview.references: references += "；其他正式引用 0"
    text = (f"Dataset：{root}\nDataset ID：{preview.project_id} · revision {preview.project_revision}"
        f"\n录制段：{preview.sequence_id}\n{preview.kind} · {preview.frame_count} 帧"
        f"\n预计可回收：{preview.reclaimable_bytes:,} 字节（{preview.reclaimable_bytes / 1024**2:.2f} MiB）"
        f"\n引用检查：{references}\n")
    if not preview.can_delete:
        QMessageBox.warning(parent, "无法删除录像段：存在依赖", text + "请先通过对应正式入口处理依赖；不会级联删除。")
        return False
    return QMessageBox.question(parent, "永久删除选中录像段？", text +
        "\n只删除此段及其独占文件，不删除其他录像或修改 Project Dataset 关联。"
        "当前段未保存的临时教学/判读和选区将清除。删除不能撤销。是否继续？",
        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes


class _RecordingRepairDialog(QDialog):
    """Restricted Store diagnosis, not a partial/unchecked Replay player."""
    def __init__(self, root, parent=None, *, expected_project_id="", source_valid=lambda: True):
        super().__init__(parent)
        self.setObjectName("replayRecordingRepairDialog")
        self.setWindowTitle("检查 / 修复失效录像")
        self.resize(900, 650)
        self.store = AnnotationProjectStore(root)
        self.expected_project_id = expected_project_id
        self.source_valid = source_valid
        self.report = self.last_result = None
        layout = QVBoxLayout(self)
        heading = QLabel(f"来源：{self.store.root}\n正常 Replay 仍要求完整校验。此处只诊断登记；不会播放缺失媒体。", self)
        heading.setWordWrap(True); layout.addWidget(heading)
        self.sequences = QListWidget(self)
        self.sequences.setObjectName("replayRecordingRepairList")
        self.sequences.currentItemChanged.connect(self._selection_changed)
        layout.addWidget(self.sequences, 1)
        self.details = QPlainTextEdit(self); self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        self.message = QLabel(self); self.message.setWordWrap(True); layout.addWidget(self.message)
        buttons = QHBoxLayout()
        self.refresh_button = QPushButton("重新检查", self)
        self.refresh_button.clicked.connect(self._refresh)
        self.remove_button = QPushButton("移除选中失效段登记…", self)
        self.remove_button.setObjectName("replayRemoveInvalidRegistration")
        self.remove_button.clicked.connect(self._remove)
        close = QPushButton("关闭并重新读取 Replay", self); close.clicked.connect(self.accept)
        for button in (self.refresh_button, self.remove_button, close): buttons.addWidget(button)
        layout.addLayout(buttons)
        self._refresh()

    def _refresh(self):
        selected = self.sequences.currentItem()
        selected_id = selected.data(Qt.UserRole) if selected else ""
        self.report = None; self.sequences.clear(); self.remove_button.setEnabled(False)
        try:
            if not self.source_valid(): raise TrainingDatasetProjectError("RECORDING_REPAIR_SOURCE_CHANGED")
            self.report = self.store.diagnose_recording_sequences(expected_project_id=self.expected_project_id)
            self.expected_project_id = self.report.project_id
            for row in self.report.sequences:
                state = "正常（哈希 / 索引检查）" if not row.problems else "失效：" + "/".join(sorted({f.status for f in row.files if f.status != "NORMAL"}) or ["PTS 索引错误"])
                if row.references: state += " · 依赖阻断"
                item = QListWidgetItem(f"{row.sequence_id or '未分段保存帧（只读）'} · {row.frame_count} 帧 · {state}")
                item.setData(Qt.UserRole, row.sequence_id); self.sequences.addItem(item)
                if row.sequence_id == selected_id: self.sequences.setCurrentItem(item)
            self.message.setText(f"Dataset {self.report.project_id} · revision {self.report.project_revision}。"
                "仅选中的无依赖失效段可移除；保留所有尚存媒体文件和完整元数据备份。")
            self._selection_changed()
        except Exception as exc:
            self.details.clear()
            self.message.setText(f"检查失败，未修复：{type(exc).__name__}: {exc}")

    def _selected(self):
        item = self.sequences.currentItem()
        return next((r for r in self.report.sequences if item and r.sequence_id == item.data(Qt.UserRole)), None) if self.report else None

    def _selection_changed(self, *_):
        row = self._selected()
        self.remove_button.setEnabled(bool(row and row.can_remove_registration))
        if row is None: self.details.clear(); return
        lines = [f"精确段：{row.sequence_id}\n{row.kind} · {row.frame_count} 帧",
            "依赖检查：" + ("；".join(f"{k} {n}" for k, n in row.references) or "无 Dataset 正式引用"),
            *row.problems[:30]]
        for f in row.files[:30]:
            lines.append(f"{f.relative_path}\n  {f.status} · {f.size:,} 字节\n  登记 {f.expected_hash}\n  实际 {f.actual_hash or '无'}")
        if len(row.files) > 30: lines.append(f"其余 {len(row.files)-30} 个文件也已检查；此处截断显示。")
        self.details.setPlainText("\n".join(lines))

    def _remove(self):
        row, report = self._selected(), self.report
        if row is None or not row.can_remove_registration: return
        try:
            if not self.source_valid(): raise TrainingDatasetProjectError("RECORDING_REPAIR_SOURCE_CHANGED")
            answer = QMessageBox.question(self, "仅移除失效录像段登记？",
                f"Dataset：{self.store.root}\nID：{report.project_id} · revision {report.project_revision}\n"
                f"录像段：{row.sequence_id}\n{row.frame_count} 帧；失效原因：\n" + "\n".join(row.problems[:10]) +
                "\n引用检查：无正式依赖。\n提交前保存完整元数据备份；仅移除此段登记，不删除尚存文件、其他段或 Project 关联。"
                "备份不补造媒体，也不会自动回滚。是否继续？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes: return
            if not self.source_valid() or report is not self.report or row != self._selected():
                raise TrainingDatasetProjectError("RECORDING_REPAIR_SOURCE_CHANGED_AFTER_CONFIRMATION")
            self.last_result = self.store.remove_invalid_recording_registration(report, row.sequence_id)
            self._refresh()
            result = self.last_result
            self.message.setText(f"已移除登记：{result.sequence_id}。尚存文件未删除。\n备份：{result.backup_path}\n"
                + ("完整 Dataset 校验通过，可重新读取 Replay。" if result.integrity_ok else
                    "登记已提交，但其他完整性问题仍阻断 Replay：" + result.integrity_error)
                + ("\n" + result.commit_warning if result.commit_warning else ""))
        except Exception as exc:
            self.message.setText(f"修复未完成，请重新检查：{type(exc).__name__}: {exc}")


class _ReplayDecodeWorker(QObject):
    """One bounded latest-request worker over the existing session/cache."""
    ready = Signal(object)

    def __init__(self, session, parent):
        super().__init__(parent)
        self.session = session
        self._condition = threading.Condition()
        self._pending = None
        self._version = 0
        self._closing = False
        self.coalesced = 0
        self.thread = threading.Thread(target=self._run, name="replay-evidence-decoder", daemon=True)
        self.thread.start()

    def cancel_pending(self):
        with self._condition:
            self._version += 1
            self._pending = None
            self._condition.notify_all()

    def request(self, request):
        with self._condition:
            if self._closing: return
            if self._pending is not None: self.coalesced += 1
            self._version += 1
            self._pending = (self._version, request)
            self._condition.notify_all()

    def shutdown(self):
        with self._condition:
            self._closing = True; self._pending = None; self._version += 1
            self.session.retire_reads()
            self._condition.notify_all()

    def _run(self):
        from automation_studio.gameplay_video import VideoReadCancelled
        try:
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._closing or self._pending is not None)
                    if self._closing: return
                    version, request = self._pending; self._pending = None
                cancelled = lambda: self._closing or self._version != version
                try:
                    result = self.session.video_frame_for_id(request["frame_id"],
                        expected_project_hash=request["project_hash"], cancelled=cancelled)
                    if cancelled(): continue
                    payload = dict(request, result=result, stats=self.session.replay_decode_stats())
                except VideoReadCancelled: continue
                except Exception as exc: payload = dict(request, error=exc)
                if cancelled(): continue
                try: self.ready.emit(payload)
                except RuntimeError: return
                # Allow a quiet pause before at most two low-priority neighbor
                # reads. A newer request cancels prefetch between codec frames.
                with self._condition:
                    self._condition.wait_for(cancelled, timeout=.12)
                if cancelled() or not self.session._prefetch_allowed: continue
                for fid in request["neighbors"][:2]:
                    if cancelled(): break
                    try:
                        self.session.video_frame_for_id(fid, expected_project_hash=request["project_hash"], cancelled=cancelled)
                    except Exception: break  # Speculation never replaces foreground error evidence.
        finally:
            self.session.close()


class AnnotationCanvas(ImagePixelView):
    """Image canvas that returns bbox geometry in source-image pixel space."""

    def __init__(self, on_box_drawn: Callable[[BoundingBox], None] | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._pixmap_item: QGraphicsPixmapItem | None = None
        self._drag_origin: QPointF | None = None
        self._preview_item: QGraphicsRectItem | None = None
        self._on_box_drawn = on_box_drawn
        from automation_studio.ui_qt.gameplay_mask_tools import MaskGestureEditor, MaskOverlayCache
        self.mask_editor = MaskGestureEditor(self)
        self.mask_overlays = MaskOverlayCache()
        # Viewport child, outside both the graphics scene and the outer layout.
        # Loading/error messages cannot resize the canvas or navigation row.
        self.message_label = QLabel(self.viewport())
        self.message_label.setWordWrap(True)
        self.message_label.setAlignment(Qt.AlignCenter)
        self.message_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.message_label.setStyleSheet("background: rgba(11, 15, 20, 220); color: #cbd5e1; padding: 12px;")
        self.message_label.setGeometry(self.viewport().rect().adjusted(16, 16, -16, -16))
        self.message_label.hide()
        self.setRenderHints(self.renderHints())
        self.setMouseTracking(True)
        self.setBackgroundBrush(QBrush(QColor("#0b0f14")))

    def set_pixmap(self, pixmap: QPixmap, annotations=(), selected_annotation_id: str = "", proposals=(), selected_proposal_id: str = "") -> None:
        if pixmap.isNull():
            raise TrainingDatasetProjectError("REPLAY_REVIEW_IMAGE_DECODE_FAILED", "null pixmap")
        if pixmap.devicePixelRatio() != 1:
            pixmap = QPixmap(pixmap)
            pixmap.setDevicePixelRatio(1)
        if self._pixmap_item is None: self._pixmap_item = self._scene.addPixmap(pixmap)
        else: self._pixmap_item.setPixmap(pixmap)
        self._pixmap_item.setVisible(True)
        self._pixmap_item.setZValue(0)
        self.set_image_extent(QRectF(pixmap.rect()))
        self.set_annotations(annotations, selected_annotation_id, proposals, selected_proposal_id)

    def set_annotations(self, annotations, selected_annotation_id="", proposals=(), selected_proposal_id=""):
        self.mask_editor.cancel()
        for item in self._scene.items():
            if item is not self._pixmap_item:
                self._scene.removeItem(item)
        self._drag_origin = self._preview_item = None
        for annotation in annotations:
            bbox = annotation.bbox
            item = QGraphicsRectItem(QRectF(bbox.x, bbox.y, bbox.width, bbox.height))
            item.setData(0, annotation.annotation_id)
            item.setToolTip(f"{annotation.annotation_id}\nclass={annotation.class_id}\n{annotation.review_status}")
            color = "#ffcc66" if annotation.annotation_id == selected_annotation_id else "#66d9ef"
            pen = QPen(QColor(color), 2)
            pen.setCosmetic(True)
            item.setPen(pen)
            item.setBrush(QBrush(QColor(0, 0, 0, 0)))
            item.setZValue(2)
            self._scene.addItem(item)
        for proposal in proposals:
            bbox = proposal.bbox
            item = QGraphicsRectItem(QRectF(bbox.x, bbox.y, bbox.width, bbox.height))
            item.setData(0, proposal.proposal_id)
            item.setToolTip(
                f"proposal={proposal.proposal_id}\nconfidence={proposal.confidence:.3f}\n"
                f"{proposal.recommendation} / {proposal.decision}"
            )
            if proposal.proposal_id == selected_proposal_id:
                color = QColor("#ffcc66")
                width = 3
            elif proposal.recommendation == "needs_review":
                color = QColor("#ff7a90")
                width = 2
            else:
                color = QColor("#8be9a8")
                width = 2
            pen = QPen(color, width, Qt.DashLine)
            pen.setCosmetic(True)
            item.setPen(pen)
            item.setBrush(QBrush(QColor(0, 0, 0, 0)))
            item.setZValue(2.5)
            self._scene.addItem(item)

    def hide_frame(self):
        self.mask_editor.configure()
        for item in self._scene.items():
            if item is not self._pixmap_item: self._scene.removeItem(item)
        if self._pixmap_item is not None: self._pixmap_item.setVisible(False)
        self._drag_origin = self._preview_item = None
        self._on_box_drawn = None

    def clear_frame(self) -> None:
        self.mask_editor.configure(); self.mask_overlays.clear()
        self._scene.clear()
        self._pixmap_item = None
        self._drag_origin = None
        self._preview_item = None
        self.set_image_extent(QRectF())

    def set_frame(
        self,
        image_path: str,
        annotations,
        selected_annotation_id: str = "",
        proposals=(),
        selected_proposal_id: str = "",
    ) -> None:
        pixmap = QPixmap(image_path)
        if pixmap.isNull():
            raise TrainingDatasetProjectError("REPLAY_REVIEW_IMAGE_DECODE_FAILED", image_path)
        self.set_pixmap(pixmap, annotations, selected_annotation_id, proposals, selected_proposal_id)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self.message_label.setGeometry(self.viewport().rect().adjusted(16, 16, -16, -16))

    def _box_rect(self, position) -> QRectF:
        point = self.mapToScene(position)
        bounds = self._scene.sceneRect()
        x = min(max(round(point.x()), bounds.left()), bounds.right())
        y = min(max(round(point.y()), bounds.top()), bounds.bottom())
        return QRectF(self._drag_origin, QPointF(x, y)).normalized()

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self.mask_editor.mouse_press(event): event.accept(); return
        if self._on_box_drawn is not None and event.button() == Qt.LeftButton and self._pixmap_item is not None:
            point = self.mapToScene(event.position().toPoint())
            if self._scene.sceneRect().contains(point):
                self._drag_origin = QPointF(round(point.x()), round(point.y()))
                if self._preview_item is not None:
                    self._scene.removeItem(self._preview_item)
                self._preview_item = QGraphicsRectItem(QRectF(point, point))
                pen = QPen(QColor("#ffffff"), 1, Qt.DashLine)
                pen.setCosmetic(True)
                self._preview_item.setPen(pen)
                self._preview_item.setZValue(3)
                self._scene.addItem(self._preview_item)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self.mask_editor.mouse_move(event): event.accept(); return
        if self._drag_origin is not None and self._preview_item is not None:
            self._preview_item.setRect(self._box_rect(event.position().toPoint()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self.mask_editor.mouse_release(event): event.accept(); return
        if event.button() == Qt.LeftButton and self._drag_origin is not None:
            rect = self._box_rect(event.position().toPoint())
            if self._preview_item is not None:
                self._scene.removeItem(self._preview_item)
            self._preview_item = None
            self._drag_origin = None
            if rect.width() >= 2 and rect.height() >= 2:
                self._on_box_drawn(BoundingBox(rect.x(), rect.y(), rect.width(), rect.height()))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self,event):
        if self.mask_editor.mouse_double_click(event): event.accept(); return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self,event):
        if self.mask_editor.key_press(event): event.accept(); return
        super().keyPressEvent(event)


class ProjectReplayReviewWidget(QWidget):
    """Embeddable read-only view over the existing ReplayReviewSession cursor.

    Project resolution and pixel integrity stay with their existing owners.
    Selection/render keys below are disposable UI state, never execution facts.
    """

    def __init__(self, project_manifest: Callable[[], str | Path | None], parent: QWidget | None = None,
                 *, open_blueprint: Callable[[Path | None], object] | None = None, practice_controller=None) -> None:
        super().__init__(parent)
        self.open_blueprint = open_blueprint
        self.practice_controller = practice_controller
        self.setObjectName("projectReplayReview")
        self._project_manifest = project_manifest
        self.session: ReplayReviewSession | None = None
        self._source_key = None
        self._render_key = None
        self._active_sequence_id = ""
        self._active = False
        self._standalone_dataset: Path | None = None
        self._standalone_dataset_id = ""
        self._manifest_key: tuple[str, str] | None = None
        self._requested_sequence_id = ""
        self._selection_error = ""
        self._sequence_delete_busy = False
        self._decode_worker = None
        self._decode_generation = 0
        self._pending_frame = None
        self._displayed_frame_id = ""
        self._dataset_stamp = None
        self._last_requested_index = 0
        self._last_decoder_stats = {}
        self._decode_timer = QTimer(self)
        self._decode_timer.setSingleShot(True)
        self._decode_timer.setInterval(25)
        self._decode_timer.timeout.connect(self._dispatch_decode)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.source_label = _ReplayInfoLabel(self, rows=4)
        self.source_label.setText("Replay · 保存帧 · 离线只读，非 fresh Live SceneState")
        layout.addWidget(self.source_label)
        self.canvas = AnnotationCanvas(None, self)
        self.canvas.setObjectName("gameplayReplayCanvas")
        self.empty_label = self.canvas.message_label
        from automation_studio.ui_qt.gameplay_teaching_timeline import GameplayTeachingInspector
        self.teaching_button = QPushButton("攻略教学", self)
        self.teaching_button.setObjectName("gameplayTeachingMode")
        self.teaching_button.setCheckable(True)
        self._teaching_docked = False
        self.teaching_editor = GameplayTeachingInspector(self)
        self.teaching_editor.setMinimumWidth(240)
        self.teaching_editor.setMaximumWidth(380)
        self.canvas_splitter = QSplitter(Qt.Horizontal, self)
        self.canvas_splitter.addWidget(self.canvas)
        self.canvas_splitter.addWidget(self.teaching_editor)
        self.canvas_splitter.setStretchFactor(0, 1)
        self.teaching_editor.hide()
        layout.addWidget(self.canvas_splitter, 1)
        self.teaching_editor.timeline.hide()
        layout.addWidget(self.teaching_editor.timeline)
        sequence_row = QHBoxLayout()
        sequence_row.addWidget(QLabel("录制段：", self))
        self.sequence_combo = QComboBox(self)
        self.sequence_combo.setObjectName("gameplayReplaySequence")
        self.sequence_combo.currentIndexChanged.connect(self._sequence_changed)
        sequence_row.addWidget(self.sequence_combo, 1)
        sequence_row.addWidget(self.teaching_button)
        self.mask_candidates_button = QPushButton("视频追踪候选 / 审核…",self)
        self.mask_candidates_button.setObjectName("replayVideoMaskAcquisition")
        self.mask_candidates_button.clicked.connect(self._open_mask_acquisition)
        sequence_row.addWidget(self.mask_candidates_button)
        self.video_resources_button=QPushButton('项目素材资源…',self)
        self.video_resources_button.setObjectName('replayVideoProjectResources')
        self.video_resources_button.clicked.connect(self._configure_video_resources)
        sequence_row.addWidget(self.video_resources_button)
        self.teaching_button.toggled.connect(self._teaching_mode_changed)
        self.open_dataset_button = QPushButton("打开已有录像…", self)
        self.open_dataset_button.setObjectName("gameplayReplayOpenDataset")
        self.open_dataset_button.setToolTip("打开含 annotation_project.json 的已保存录像资源目录；只切换 Replay，不改 Project 关联或后续录制保存位置。")
        self.open_dataset_button.clicked.connect(self._choose_existing_dataset)
        sequence_row.addWidget(self.open_dataset_button)
        self.reload_button = QPushButton("刷新录像", self)
        self.reload_button.clicked.connect(lambda: self.refresh_source(force=True))
        sequence_row.addWidget(self.reload_button)
        self.delete_sequence_button = QPushButton("删除选中录像段…", self)
        self.delete_sequence_button.setObjectName("gameplayReplayDeleteSequence")
        self.delete_sequence_button.setToolTip("检查完整录像段的依赖后明确确认删除；全部保存帧不能删除。")
        self.delete_sequence_button.clicked.connect(self._delete_selected_sequence)
        sequence_row.addWidget(self.delete_sequence_button)
        self.repair_recordings_button = QPushButton("检查 / 修复失效录像…", self)
        self.repair_recordings_button.setObjectName("gameplayReplayRepairRecordings")
        self.repair_recordings_button.clicked.connect(self._repair_recordings)
        sequence_row.addWidget(self.repair_recordings_button)
        layout.addLayout(sequence_row)
        self.sequence_delete_status = _ReplayInfoLabel(self, rows=2)
        self.sequence_delete_status.setObjectName("gameplayReplaySequenceActionStatus")
        layout.addWidget(self.sequence_delete_status)
        row = QHBoxLayout()
        self.play_button = QPushButton("播放", self)
        self.play_button.setObjectName("gameplayReplayPlayPause")
        self.play_button.clicked.connect(self._toggle_playback)
        self._playback_timer = QTimer(self)
        self._playback_timer.setInterval(10)
        self._playback_timer.timeout.connect(self._playback_tick)
        self._playback_advancing = False
        row.addWidget(self.play_button)
        self.previous_button = QPushButton("◀ 上一帧", self)
        self.next_button = QPushButton("下一帧 ▶", self)
        self.previous_button.clicked.connect(lambda: self.timeline_slider.setValue(self.timeline_slider.value() - 1))
        self.next_button.clicked.connect(lambda: self.timeline_slider.setValue(self.timeline_slider.value() + 1))
        row.addWidget(self.previous_button)
        self.timeline_slider = QSlider(Qt.Horizontal, self)
        self.timeline_slider.setObjectName("gameplayReplayTimeline")
        self.timeline_slider.valueChanged.connect(self._timeline_changed)
        self.timeline_slider.sliderReleased.connect(self._dispatch_decode)
        row.addWidget(self.timeline_slider, 1)
        row.addWidget(self.next_button)
        layout.addLayout(row)
        self.frame_label = _ReplayInfoLabel(self, rows=1)
        self.time_label = _ReplayInfoLabel(self)
        self.timeline_state_label = _ReplayInfoLabel(self)
        layout.addWidget(self.frame_label)
        layout.addWidget(self.time_label)
        layout.addWidget(self.timeline_state_label)
        cache_row = QHBoxLayout()
        cache_row.addWidget(QLabel("回放 RGB 缓存", self))
        self.cache_budget_combo = QComboBox(self)
        self.cache_budget_combo.addItem("128 MiB", 128 * 1024 * 1024)
        self.cache_budget_combo.addItem("256 MiB", 256 * 1024 * 1024)
        self.cache_budget_combo.currentIndexChanged.connect(self._cache_budget_changed)
        cache_row.addWidget(self.cache_budget_combo)
        self.cache_status = _ReplayInfoLabel(self)
        self.cache_status.setText("有界缓存；健康状态未知时不预读")
        cache_row.addWidget(self.cache_status, 1)
        layout.addLayout(cache_row)
        # Gameplay mounts this sibling in its existing right evidence pane.
        self.evidence_widget = QListWidget(self)
        self.evidence_widget.setObjectName("gameplayReplayEvidence")
        self.evidence_widget.hide()
        self._clear("切换到 Replay 后读取当前 Project 的 Training Dataset。")

    def _clear(self, message: str) -> None:
        self._pause_playback()
        self._decode_timer.stop(); self._decode_generation += 1
        self._pending_frame = None; self._displayed_frame_id = ""
        self._dataset_stamp = None; self._last_requested_index = 0; self._last_decoder_stats = {}
        self.teaching_editor.retire(reason=message)
        if self._decode_worker is not None:
            self._decode_worker.shutdown(); self._decode_worker = None
        elif self.session is not None: self.session.close()
        self.session = None
        self._source_key = self._render_key = None
        self._active_sequence_id = ""
        self.canvas.clear_frame()
        self.canvas._on_box_drawn = None
        self.evidence_widget.clear()
        self.sequence_combo.blockSignals(True)
        self.sequence_combo.clear()
        self.sequence_combo.blockSignals(False)
        self.timeline_slider.blockSignals(True)
        self.timeline_slider.setRange(0, 0)
        self.timeline_slider.setValue(0)
        self.timeline_slider.blockSignals(False)
        self.timeline_slider.setEnabled(False)
        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)
        self.play_button.setEnabled(False)
        self.delete_sequence_button.setEnabled(False)
        self.sequence_delete_status.clear()
        self.frame_label.setText("帧 0 / 0")
        self.time_label.clear()
        self.timeline_state_label.setText("EMPTY")
        self.cache_status.setText("无当前回放缓存；旧来源已撤销")
        self.empty_label.setText(message)
        self.empty_label.show()
        source = f"显式录像来源：{self._standalone_dataset}" if self._standalone_dataset is not None else "Project Training Dataset / 尚未读取"
        self.source_label.setText("Replay · " + source + "\n保存帧 / 离线只读，非 fresh Live SceneState")

    def set_active(self, active: bool) -> bool:
        if not active and not self.teaching_editor.confirm_discard():return False
        self._active = bool(active)
        if self._active:
            self.refresh_source(force=True)
        else:
            self._clear("Replay 已关闭；回放像素与标注不进入 Live 通路。")
        return True

    def _configure_video_resources(self):
        try:
            if not self._project_manifest():raise ValueError('请先打开 Koyori Project；独立录像仍可通过 Advanced 手动选择。')
            from .mask_asset_review import VideoWorkflowResourcesDialog
            if VideoWorkflowResourcesDialog(self._project_manifest,
                    source_root=self.session.store.root if self.session else None,parent=self).exec()==QDialog.Accepted:
                self.refresh_source(force=True)
        except Exception as exc:QMessageBox.warning(self,'项目资源配置未打开',f'{type(exc).__name__}: {exc}')

    def _open_mask_acquisition(self):
        try:
            if self.session is None or not self._active_sequence_id:
                raise ValueError("先打开已有录像，并在录制段下拉框选择真实视频段；不要选择全部保存帧。")
            self._pause_playback()
            from .mask_asset_review import VideoMaskAcquisitionDialog
            VideoMaskAcquisitionDialog(source_root=self.session.store.root,
                sequence_id=self._active_sequence_id,parent=self,
                project_manifest=self._project_manifest if self._project_manifest() else None).exec()
        except Exception as exc:QMessageBox.warning(self,"视频候选入口未打开",f"{type(exc).__name__}: {exc}")

    def _choose_existing_dataset(self) -> None:
        # Use an explicit Qt acceptance boundary, including on Windows. The
        # native static picker is outside our signal/refresh path; choosing a
        # save destination elsewhere must never stand in for this handoff.
        picker = QFileDialog(self, "打开已有录像资源目录（含 annotation_project.json）",
            str(self._standalone_dataset or ""))
        picker.setObjectName("gameplayReplaySourcePicker")
        picker.setOption(QFileDialog.DontUseNativeDialog, True)
        picker.setFileMode(QFileDialog.Directory)
        picker.setOption(QFileDialog.ShowDirsOnly, True)
        picker.setLabelText(QFileDialog.Accept, "打开录像")
        picker.setLabelText(QFileDialog.FileName, "录像资源目录：")
        try:
            if picker.exec() != QFileDialog.Accepted:
                return
            selected = picker.selectedFiles()
            if len(selected) != 1 or not selected[0]:
                raise TrainingDatasetProjectError("REPLAY_REVIEW_DIRECTORY_SELECTION_EMPTY")
            # Both manual acceptance and recording completion enter this exact
            # source retirement/validation path. No recording is prerequisite.
            self.open_saved_sequence(selected[0], "")
        except Exception as exc:
            message = f"打开录像失败（目录选择/移交）：{type(exc).__name__}: {exc}"
            self._selection_error = message
            self._clear(message)
        finally:
            picker.deleteLater()

    @staticmethod
    def _project_scope(manifest):
        if not manifest: return ("", "")
        document = load_koyori_project_manifest(manifest)
        return (str(document.manifest_path.resolve()), document.manifest.project_id)

    def _repair_source(self):
        manifest = self._project_manifest()
        scope = self._project_scope(manifest)
        if self._standalone_dataset is not None and self._manifest_key == scope:
            return self._standalone_dataset.resolve(), scope, self._standalone_dataset_id
        if manifest:
            context,role_name=project_replay_context(manifest)
            role = context.role(role_name)
            dataset = context.optional_resolved_path(role_name)
            if dataset is not None and role.stable_identity_type == "annotation_project":
                return Path(dataset).resolve(), scope, role.stable_identity.get("project_id", "")
        raise TrainingDatasetProjectError("RECORDING_REPAIR_SOURCE_REQUIRED", "请先打开已有录像，或选择 Project Dataset")

    def _repair_recordings(self):
        if self._sequence_delete_busy: return
        try:
            source = self._repair_source()
            worker = self._decode_worker
            self._sequence_delete_busy = True
            self._clear("已停止 Replay 读取，正在检查失效录像登记…")
            if worker is not None:
                worker.thread.join(timeout=2)
                if worker.thread.is_alive():
                    raise TrainingDatasetProjectError("RECORDING_DELETE_DECODER_RELEASE_PENDING")
            dialog = _RecordingRepairDialog(source[0], self, expected_project_id=source[2],
                source_valid=lambda: self._repair_source() == source)
            try:
                dialog.exec()
                result = dialog.last_result
            finally: dialog.deleteLater()
            if result is not None: self._requested_sequence_id = ""
            self._sequence_delete_busy = False
            self.refresh_source(force=True)
            if result is not None:
                self.sequence_delete_status.setText(f"已移除失效段登记；备份：{result.backup_path}。"
                    + ("完整校验通过。" if result.integrity_ok else "完整校验仍受阻：" + result.integrity_error))
        except Exception as exc:
            self._sequence_delete_busy = False
            self.sequence_delete_status.setText(f"失效录像检查/修复未完成：{type(exc).__name__}: {exc}")
        finally:
            self._sequence_delete_busy = False

    def _delete_selected_sequence(self):
        if self._sequence_delete_busy: return
        session, source_key, sequence_id = self.session, self._source_key, self._active_sequence_id
        project_scope = self._manifest_key
        if session is None or not sequence_id:
            self.sequence_delete_status.setText("请先选择一个具体录像段；不能删除全部保存帧。")
            return
        self._pause_playback()
        try:
            self.refresh_source()
            if self.session is not session or self._source_key != source_key or self._active_sequence_id != sequence_id:
                raise TrainingDatasetProjectError("RECORDING_DELETE_SOURCE_CHANGED")
            preview = session.inspect_recording_sequence_deletion(sequence_id)
            if not _confirm_recording_sequence_deletion(self, preview, session.store.root): return
            self.refresh_source()
            if self.session is not session or self._source_key != source_key or self._active_sequence_id != sequence_id:
                raise TrainingDatasetProjectError("RECORDING_DELETE_SOURCE_CHANGED_AFTER_CONFIRMATION")
            old_order = [s.sequence_id for s in session.capture_sequences()]
            ordinal = old_order.index(sequence_id)
            self._sequence_delete_busy = True
            worker = self._decode_worker
            self._clear("正在释放所选录像的解码缓存并提交删除…")
            if worker is not None:
                worker.thread.join(timeout=2)
                if worker.thread.is_alive():
                    raise TrainingDatasetProjectError("RECORDING_DELETE_DECODER_RELEASE_PENDING", "未提交删除；请稍后重试")
            if self._project_scope(self._project_manifest()) != project_scope:
                raise TrainingDatasetProjectError("RECORDING_DELETE_PROJECT_CHANGED_BEFORE_COMMIT")
            result = session.delete_recording_sequence(preview)
            remaining = session.capture_sequences()
            self._requested_sequence_id = remaining[min(ordinal, len(remaining)-1)].sequence_id if remaining else ""
            self._sequence_delete_busy = False
            self.refresh_source(force=True)
            pending = self.session.deletion_cleanup_pending if self.session else result.pending_files
            self.sequence_delete_status.setText(
                f"已删除录像段索引：{sequence_id} · {result.frame_count} 帧；已回收 {result.reclaimed_bytes:,} 字节。"
                + ("\n文件清理尚未完成；刷新或重新打开 Replay 可恢复：" + "；".join(pending[:3]) if pending else "")
                + ("\n回放重新加载未成功；请核对上方来源错误。已提交的删除不会因此回滚。"
                   if self.session is None and remaining else ""))
        except Exception as exc:
            self._sequence_delete_busy = False
            self.refresh_source(force=True)
            # A rejected CAS must not silently arm the delete button for a
            # different recording after the old view/cache was retired.
            if self.session is not None and self._source_key == source_key:
                selected = self.sequence_combo.findData(sequence_id)
                if selected >= 0: self.sequence_combo.setCurrentIndex(selected)
            self.sequence_delete_status.setText(f"删除未完成，请核对当前索引/清理状态：{type(exc).__name__}: {exc}")
        finally:
            self._sequence_delete_busy = False

    def open_saved_sequence(self, dataset_root: str | Path, sequence_id: str) -> bool:
        """Explicit Gameplay save handoff to the same offline Replay owner.

        This is a disposable selection, never a Project Context mutation. A
        subsequent Project change retires it through the normal source fence.
        """
        if not self.teaching_editor.confirm_discard():return False
        self._selection_error = ""
        self._clear("正在切换到显式选择的录像；旧画面已撤销…")
        self._standalone_dataset_id = ""
        self._requested_sequence_id = sequence_id
        try:
            # Keep the requested locator even if filesystem resolution fails;
            # a later refresh must retry it, not silently reopen the old source.
            self._standalone_dataset = Path(dataset_root)
            self._standalone_dataset = self._standalone_dataset.resolve()
            self._manifest_key = self._project_scope(self._project_manifest())
            if self._active:
                self.refresh_source(force=True)
            if self.session is not None and sequence_id:
                selected = self.sequence_combo.findData(sequence_id)
                if selected < 0:
                    self._clear("刚保存的录制段不可用；请重新选择来源。")
                    return False
                self.sequence_combo.setCurrentIndex(selected)
                self._timeline_changed(0)
        except Exception as exc:
            self._clear(f"无法打开所选录像；请重新选择有效资源目录。\n{type(exc).__name__}: {exc}")
            return False
        return True

    def dock_teaching_editor(self, tabs) -> int:
        """Use Gameplay's existing property pane; keep the replay picture large."""
        self._teaching_docked = True
        self.teaching_dock = QScrollArea(tabs)
        self.teaching_dock.setWidgetResizable(True)
        self.teaching_dock.setWidget(self.teaching_editor)
        self.teaching_editor.show()
        index = tabs.addTab(self.teaching_dock, "攻略教学")
        tabs.setTabVisible(index, False)
        def show(checked):
            tabs.setTabVisible(index, bool(checked and self._active))
            if checked and self._active: tabs.setCurrentIndex(index)
        self.teaching_button.toggled.connect(show)
        return index

    def _teaching_mode_changed(self, checked: bool) -> None:
        if not checked: self.canvas.mask_editor.configure()
        if not self._teaching_docked:
            self.teaching_editor.setVisible(checked)
        self.teaching_editor.timeline.setVisible(checked)
        if self.session is not None:
            self._render_current()

    def refresh_source(self, *, force: bool = False) -> None:
        if not self._active or self._sequence_delete_busy:
            return
        try:
            manifest = self._project_manifest()
            manifest_path = Path(manifest).resolve() if manifest else None
            if manifest_path is not None and manifest_path.is_dir():
                manifest_path = manifest_path / KOYORI_PROJECT_MANIFEST_FILENAME
            manifest_path = str(manifest_path) if manifest_path is not None else ""
            self.open_dataset_button.setEnabled(True)
            # Revoke an old explicit selection even when the new manifest is
            # unavailable; validating it must not leave prior Project pixels.
            if self._manifest_key is not None and self._manifest_key[0] != manifest_path:
                self._standalone_dataset = None
                self._standalone_dataset_id = ""
                self._requested_sequence_id = ""
                self._selection_error = ""
                self._clear("Project 已切换；重新读取当前来源。")
                self._manifest_key = None
            manifest_key = self._project_scope(manifest)
            if self._manifest_key is not None and self._manifest_key != manifest_key:
                self._standalone_dataset = None; self._standalone_dataset_id = ""
                self._requested_sequence_id = ""
                self._selection_error = ""
                self._clear("Project 身份已变化；旧显式录像选择已撤销。")
            self._manifest_key = manifest_key
            if self._selection_error:
                self._clear(self._selection_error)
                return
            role = None
            if self._standalone_dataset is not None:
                dataset = self._standalone_dataset
                key = ("standalone_dataset", manifest_key, str(dataset))
            elif manifest:
                context,role_name=project_replay_context(manifest)
                self._project_replay_role=role_name
                if context.project_id != manifest_key[1]:
                    raise TrainingDatasetProjectError("REPLAY_REVIEW_PROJECT_IDENTITY_CHANGED")
                role = context.role(role_name)
                dataset = context.optional_resolved_path(role_name)
                key = (context.manifest_path, context.project_id, role.asset_id, str(dataset),
                    role.stable_identity_type, json.dumps(dict(role.stable_identity), sort_keys=True))
            else:
                dataset = self._standalone_dataset
                key = ("standalone_dataset", str(dataset))
            if dataset is None:
                self._clear("请点“打开已有录像…”选择已保存的录像资源；也可在 Project 的 Training & Models 中关联 Dataset。")
                return
            if self.session is None or key != self._source_key:
                # Retire the old source before opening another; never leave its
                # pixels/coordinates visible when the replacement fails.
                self._clear("正在读取所选 Replay 来源…")
                self.session = ReplayReviewSession(dataset, cache_budget_bytes=self.cache_budget_combo.currentData(),
                    health_provider=getattr(self.practice_controller, "body_proprioception", None))
                if self._standalone_dataset is not None:
                    if self._standalone_dataset_id and self._standalone_dataset_id != self.session.project.project_id:
                        raise TrainingDatasetProjectError("REPLAY_REVIEW_DATASET_IDENTITY_MISMATCH")
                    self._standalone_dataset_id = self.session.project.project_id
                self._decode_worker = _ReplayDecodeWorker(self.session, self)
                self._decode_worker.ready.connect(self._decoded_ready)
                worker = self._decode_worker
                self.destroyed.connect(lambda: worker.shutdown())
                self._source_key = key
                sequences = self.session.capture_sequences()
                if self._requested_sequence_id:
                    if self._requested_sequence_id not in {s.sequence_id for s in sequences}:
                        raise TrainingDatasetProjectError("REPLAY_REVIEW_SAVED_SEQUENCE_MISSING")
                    self._active_sequence_id = self._requested_sequence_id
                    self._requested_sequence_id = ""
                else:
                    self._active_sequence_id = sequences[-1].sequence_id if sequences else ""
            else:
                stamp = _file_stamp(self.session.store.path)
                if force or stamp != self._dataset_stamp:
                    latest = self.session.store.load(verify_frame_files=False)
                else: latest = self.session.project
                if force or latest.project_hash != self.session.project.project_hash:
                    if self._standalone_dataset is not None and latest.project_id != self._standalone_dataset_id:
                        raise TrainingDatasetProjectError("REPLAY_REVIEW_DATASET_IDENTITY_MISMATCH")
                    self._decode_generation += 1; self._pending_frame = None
                    self._decode_worker.cancel_pending()
                    self.session.reload()
            self._dataset_stamp = _file_stamp(self.session.store.path)
            if role is not None and (role.stable_identity_type != "annotation_project"
                    or role.stable_identity.get("project_id") != self.session.project.project_id):
                raise TrainingDatasetProjectError("REPLAY_REVIEW_DATASET_IDENTITY_MISMATCH")
            self._refresh_sequences()
            self._update_source_label()
            if not self.session.frame_count:
                self._clear("Dataset 中尚无保存帧。可切回 Live 开始录制，或在 Training & Models 导入图片序列。")
                return
            indices = self._active_frame_indices()
            if self.session.current_index not in indices:
                self.session.seek_index(indices[0])
            view = self.session.current_view()
            stat = Path(view.image_path).stat()
            render_key = (self.session.project.project_hash, view.frame.frame_id, stat.st_mtime_ns, stat.st_size)
            if force or render_key != self._render_key:
                self._render_current()
                self._render_key = render_key
        except Exception as exc:
            self._clear("无法读取所选回放：资源缺失、损坏或来源已变化。旧画面已清空。\n"
                "请用“打开已有录像…”选择含 annotation_project.json 的有效资源目录，或修复该来源；不会回退到其他 Dataset。\n"
                + f"{type(exc).__name__}: {exc}")

    def _update_source_label(self):
        if self.session is None: return
        from automation_studio.gameplay_video import video_assets
        assets = video_assets(self.session.project)
        sequence = next((s for s in self.session.capture_sequences() if s.sequence_id == self._active_sequence_id), None)
        video = next((a for a in assets if a["sequence_id"] == self._active_sequence_id), None)
        kind = "H.264 MP4 视频 / 真实 PTS" if video else ("离散图像帧" if sequence or not assets else "H.264 / 保存帧合集")
        selected = f"录制段 {sequence.ordinal} · {sequence.sequence_id} · {sequence.frame_count} 帧" if sequence else f"全部 {self.session.frame_count} 帧"
        mode = "显式打开录像" if self._standalone_dataset is not None else (
            "Project 录像 Dataset" if getattr(self,'_project_replay_role','')=='replay_dataset' else "Project Training Dataset")
        self.source_label.setText(f"Replay · {mode} · {self.session.project.display_name}\n"
            f"完整来源：{self.session.store.root}\n{selected} · {kind} · Dataset 总计 {self.session.frame_count} 帧\n"
            "保存帧 / 离线只读，非 fresh Live SceneState")
        self.delete_sequence_button.setEnabled(bool(self._active_sequence_id))
        if self.session.deletion_cleanup_pending:
            self.sequence_delete_status.setText("先前删除的文件清理待恢复：" + "；".join(self.session.deletion_cleanup_pending[:3]))

    def _active_frame_indices(self) -> Sequence[int]:
        if self.session is None:
            return ()
        sequence = next((s for s in self.session.capture_sequences() if s.sequence_id == self._active_sequence_id), None)
        return sequence.frame_indices if sequence else range(self.session.frame_count)

    def _refresh_sequences(self) -> None:
        sequences = self.session.capture_sequences()
        if self._active_sequence_id not in {s.sequence_id for s in sequences}:
            if self._active_sequence_id:
                raise TrainingDatasetProjectError("REPLAY_REVIEW_SEQUENCE_MISSING")
        choices = [(f"全部保存帧 · {self.session.frame_count} 帧", "")]
        for sequence in sequences:
            choices.append((f"录制段 {sequence.ordinal} · {sequence.frame_count} 帧", sequence.sequence_id))
        current = [(self.sequence_combo.itemText(i), self.sequence_combo.itemData(i)) for i in range(self.sequence_combo.count())]
        if current == choices and self.sequence_combo.currentData() == self._active_sequence_id:
            return
        self.sequence_combo.blockSignals(True)
        self.sequence_combo.clear()
        for label, identity in choices:
            self.sequence_combo.addItem(label, identity)
        self.sequence_combo.setCurrentIndex(max(0, self.sequence_combo.findData(self._active_sequence_id)))
        self.sequence_combo.blockSignals(False)

    def _sequence_changed(self, _index: int) -> None:
        wanted = str(self.sequence_combo.currentData() or "")
        old_source = self._source_key
        self.refresh_source()
        if self.session is None or self._source_key != old_source:
            return
        # A concurrent Project switch invalidates a selection from the old menu.
        if wanted and wanted not in {s.sequence_id for s in self.session.capture_sequences()}:
            return
        if wanted != self._active_sequence_id:
            # Async decode must not leave the previous recording's draft/CAS
            # controls usable while new evidence is still loading.
            if not self.teaching_editor.confirm_discard():
                self.sequence_combo.blockSignals(True)
                self.sequence_combo.setCurrentIndex(self.sequence_combo.findData(self._active_sequence_id))
                self.sequence_combo.blockSignals(False);return
        self._active_sequence_id = wanted
        self._timeline_changed(0)

    def _timeline_changed(self, value: int) -> None:
        if not self._playback_advancing: self._pause_playback()
        old_source = self._source_key
        self.refresh_source()
        if self.session is None or self._source_key != old_source:
            return
        indices = self._active_frame_indices()
        if not indices:
            return
        try:
            self.session.seek_index(indices[max(0, min(value, len(indices) - 1))])
            self._render_current()
        except Exception as exc:
            self._clear("回放帧不可用；不会保留上一帧的画面或标注。\n" + str(exc))

    def closeEvent(self, event):
        if self.set_active(False) is False:event.ignore();return
        super().closeEvent(event)

    def _cache_budget_changed(self):
        if self.session is not None:
            self.session.configure_video_cache(self.cache_budget_combo.currentData())

    def _dispatch_decode(self):
        self._decode_timer.stop()
        if self._pending_frame is not None and self._decode_worker is not None:
            self._decode_worker.request(self._pending_frame)

    def _decoded_ready(self, payload):
        if (self.session is None or payload["generation"] != self._decode_generation
                or payload["source_key"] != self._source_key or payload["project_hash"] != self.session.project.project_hash
                or payload["dataset_id"] != self.session.project.project_id
                or payload["frame_id"] != self.session.current_frame_id): return
        try:
            # Re-read changed manifest/context and media/index stats before a
            # background result can become visible or editable evidence.
            self.refresh_source()
            if self.session is None or payload["generation"] != self._decode_generation: return
            if "error" in payload: raise payload["error"]
            self.session._video_decoder.validate_source_identity()
            self._pending_frame = None
            self._last_decoder_stats = payload["stats"]
            self._render_current(video_frame=payload["result"])
        except Exception as exc:
            self._clear(f"回放帧不可用；旧请求和像素已撤销。\n解码／显示阶段：{type(exc).__name__}: {exc}")

    def _request_video(self, view):
        if self._pending_frame is not None and (self._pending_frame["frame_id"], self._pending_frame["project_hash"]) == (
                view.frame.frame_id, self.session.project.project_hash): return
        self._decode_generation += 1; self._decode_worker.cancel_pending()
        direction = 1 if view.index >= self._last_requested_index else -1
        self._last_requested_index = view.index
        indices = self._active_frame_indices()
        local = indices.index(view.index)
        self.timeline_slider.blockSignals(True)
        self.timeline_slider.setRange(0, len(indices) - 1); self.timeline_slider.setValue(local)
        self.timeline_slider.blockSignals(False)
        self.timeline_slider.setEnabled(True)
        self.previous_button.setEnabled(local > 0); self.next_button.setEnabled(local < len(indices) - 1)
        self._pending_frame = dict(generation=self._decode_generation, source_key=self._source_key,
            project_hash=self.session.project.project_hash, dataset_id=self.session.project.project_id,
            frame_id=view.frame.frame_id, neighbors=[self.session._frame_at(i).frame_id
                for i in (view.index + direction, view.index + direction * 2)
                if 0 <= i < self.session.frame_count and self.session._frame_at(i).extras.get("capture_sequence", {}).get("sequence_id")
                    == view.frame.extras["capture_sequence"]["sequence_id"]])
        self._displayed_frame_id = ""; self.canvas.hide_frame(); self.evidence_widget.clear()
        self.empty_label.setText("正在解码所选视频帧；上一帧不作为当前位置证据。"); self.empty_label.show()
        self.frame_label.setText(f"正在加载第 {self.timeline_slider.value() + 1} 帧")
        self.time_label.clear()
        self.teaching_editor.geometry_label.setText("正在加载：当前帧的空间证据尚未确认。")
        self.teaching_editor._controls()
        self._decode_timer.start()

    def _render_current(self, *, video_frame=None) -> None:
        view = self.session.current_view()
        if view.frame.source_kind == "recorded_video":
            if video_frame is None:
                video_frame = self.session.cached_video_frame(view.frame.frame_id)
                if video_frame is not None:
                    self._last_decoder_stats = dict(self.session._video_decoder.last_stats,
                        health=self.session._health_reason, prefetch_allowed=self.session._prefetch_allowed)
            if video_frame is None:
                self._request_video(view); return
            if video_frame.index != view.frame.extras["video_position"]["frame_index"]:
                raise TrainingDatasetProjectError("REPLAY_REVIEW_FRAME_IDENTITY_MISMATCH")
            image = QImage(video_frame.rgb, video_frame.width, video_frame.height,
                video_frame.width * 3, QImage.Format_RGB888)
            pixmap = QPixmap.fromImage(image)
        else:
            pixmap = QPixmap()
            if not pixmap.loadFromData(self.session.current_image_bytes()):
                raise TrainingDatasetProjectError("REPLAY_REVIEW_IMAGE_DECODE_FAILED")
        if (pixmap.width(), pixmap.height()) != (view.frame.width, view.frame.height):
            raise TrainingDatasetProjectError("REPLAY_REVIEW_IMAGE_DIMENSIONS_MISMATCH")
        if self._pending_frame is not None:
            self._decode_generation += 1; self._decode_timer.stop(); self._decode_worker.cancel_pending()
            self._pending_frame = None
        self.canvas.set_pixmap(pixmap, view.annotations)
        self._displayed_frame_id = view.frame.frame_id
        self.empty_label.hide()
        indices = self._active_frame_indices()
        index = indices.index(view.index)
        self.timeline_slider.blockSignals(True)
        self.timeline_slider.setRange(0, len(indices) - 1)
        self.timeline_slider.setValue(index)
        self.timeline_slider.blockSignals(False)
        self.timeline_slider.setEnabled(True)
        self.previous_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < len(indices) - 1)
        self.frame_label.setText(f"帧 {index + 1} / {len(indices)} · {view.frame.width}×{view.frame.height}")
        timestamp = view.frame.extras.get("capture_sequence", {}).get("timestamp")
        video_time = self.session.current_video_time_us()
        is_video = video_time is not None
        self.play_button.setEnabled(is_video)
        recorded_time = isinstance(timestamp, str) and bool(timestamp.strip()) or (
            isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) and math.isfinite(timestamp))
        self.time_label.setText(f"记录时间：{timestamp}" if recorded_time else "未记录时间；按离散帧索引浏览（无连续视频时钟）")
        if is_video:
            self.time_label.setText(f"视频 PTS：{video_time / 1_000_000:.6f}s · 可变帧率 / 真实采集时间，不是 Live freshness")
            self.timeline_state_label.setText("H.264 视频 · 人工攻略教学，不提供真实按键或已验证动作事实")
        else:
            item = self.session.timeline()[view.index]
            self.timeline_state_label.setText(f"{item.state.value} · 标注 {item.annotation_count} · 困难样本 {item.hard_sample_count}")
        classes = {c.class_id: c.name for c in view.classes}
        self.evidence_widget.clear()
        for annotation in view.annotations:
            bbox = annotation.bbox
            self.evidence_widget.addItem(f"{classes[annotation.class_id]} · {annotation.review_status} · {annotation.source}\n"
                f"框 ({bbox.x:g}, {bbox.y:g}) {bbox.width:g}×{bbox.height:g}"
                + (f" · track={annotation.track_id}" if annotation.track_id else ""))
        for sample in view.hard_samples:
            self.evidence_widget.addItem(f"Hard Sample · {sample.review_status} · {sample.reason}")
        if not view.annotations and not view.hard_samples:
            self.evidence_widget.addItem("当前帧没有已保存标注或困难样本；不推断新的视觉证据。")
        stat = Path(view.image_path).stat()
        self._render_key = (self.session.project.project_hash, view.frame.frame_id, stat.st_mtime_ns, stat.st_size)
        self.teaching_editor.refresh()
        self.canvas._on_box_drawn = (self.teaching_editor.box_drawn if self.teaching_button.isChecked()
            and self.teaching_editor.isEnabled() and not self.teaching_editor._invalid else None)
        stats = self._last_decoder_stats
        if stats:
            self.cache_status.setText(f"命中 {stats.get('hits', 0)} / seek {stats.get('seeks', 0)} · "
                f"缓存 {stats.get('bytes', 0) / 1048576:.1f} MiB · 淘汰 {stats.get('evictions', 0)} · "
                + ("附近预读开启" if stats.get("prefetch_allowed") else "健康预算：不预读"))

    def _pause_playback(self):
        self._playback_timer.stop()
        self.play_button.setText("播放")

    def _toggle_playback(self):
        if self._playback_timer.isActive():
            self._pause_playback(); return
        if self.session is None or self.session.current_video_time_us() is None: return
        self._playback_started = time.monotonic()
        self._playback_origin_us = self.session.current_video_time_us()
        self.play_button.setText("暂停")
        self._playback_timer.start()

    def _playback_tick(self):
        if self.session is None or self.session._video_decoder is None:
            self._pause_playback(); return
        rows = self.session._video_decoder.rows
        elapsed = self._playback_origin_us + (time.monotonic() - self._playback_started) * 1_000_000
        # Advance according to actual PTS. Slow rendering skips presentation
        # positions, never duplicates encoded frames or changes stored evidence.
        wanted = max(0, bisect_right(rows, elapsed, key=lambda row: row[0]) - 1)
        sequence = next(s for s in self.session.capture_sequences()
            if s.sequence_id == self.session._video_asset["sequence_id"])
        indices = self._active_frame_indices()
        local = indices.index(sequence.frame_indices[wanted])
        self._playback_advancing = True
        try:
            if local != self.timeline_slider.value(): self.timeline_slider.setValue(local)
        finally:
            self._playback_advancing = False
        if wanted >= len(rows) - 1: self._pause_playback()


def _file_stamp(path):
    stat = Path(path).stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino


class ReplayReviewWorkbenchWindow(QMainWindow):
    def __init__(self, project_root: str | Path) -> None:
        super().__init__()
        self.session = ReplayReviewSession(project_root)
        self._dataset_project_id = self.session.project.project_id
        self._selected_hard_sample_id = ""
        self._displayed_frame_id = ""
        self._displayed_image: tuple[str, str, QPixmap] | None = None
        sequences = self.session.capture_sequences()
        self._active_sequence_id = sequences[-1].sequence_id if sequences else ""
        if sequences and sequences[-1].frame_indices:
            self.session.seek_index(sequences[-1].frame_indices[0])
        self._selected_annotation_id = ""
        self._replace_bbox_mode = False
        self.setWindowTitle(f"{APP_NAME} — 回放标注工作台")
        self.resize(1480, 900)
        self._build_ui()
        self._refresh_all()
        self._dataset_stamp = _file_stamp(self.session.store.path)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if (event.type() != QEvent.Type.ActivationChange or not self.isActiveWindow()
                or getattr(self, "_integrity_blocked", False)):
            return
        try:
            stamp = _file_stamp(self.session.store.path)
            if stamp != self._dataset_stamp:
                latest = self.session.store.load(verify_frame_files=False)
                if latest.project_id == self._dataset_project_id and latest.classes != self.session.project.classes:
                    self.session.reload()
                    self._refresh_all()
                self._dataset_stamp = stamp
        except (OSError, TrainingDatasetProjectError) as exc:
            self.statusBar().showMessage(f"未能刷新数据集类别。{exc}")

    def _build_ui(self) -> None:
        toolbar = QToolBar("回放标注", self)
        toolbar.setObjectName("MainToolbar")
        self.addToolBar(toolbar)
        prev_action = QAction("◀ 上一帧", self)
        prev_action.triggered.connect(self._previous_frame)
        toolbar.addAction(prev_action)
        next_action = QAction("下一帧 ▶", self)
        next_action.triggered.connect(self._next_frame)
        toolbar.addAction(next_action)
        toolbar.addSeparator()
        toolbar.addWidget(QLabel("录制段：", self))
        self.sequence_combo = QComboBox(self)
        self.sequence_combo.setMinimumWidth(220)
        self.sequence_combo.currentIndexChanged.connect(self._sequence_changed)
        toolbar.addWidget(self.sequence_combo)
        self.delete_sequence_button = QPushButton("删除选中录像段…", self)
        self.delete_sequence_button.setObjectName("replayReviewDeleteSequence")
        self.delete_sequence_button.clicked.connect(self._delete_selected_sequence)
        toolbar.addWidget(self.delete_sequence_button)
        self.repair_recordings_button = QPushButton("检查 / 修复失效录像…", self)
        self.repair_recordings_button.clicked.connect(self._repair_recordings)
        toolbar.addWidget(self.repair_recordings_button)
        toolbar.addSeparator()
        export_action = QAction("导出 YOLO", self)
        export_action.triggered.connect(self._export_yolo)
        toolbar.addAction(export_action)

        root = QWidget(self)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(8)

        splitter = QSplitter(Qt.Horizontal, root)

        left = QWidget(splitter)
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("类别"))
        self.class_combo = QComboBox(left)
        left_layout.addWidget(self.class_combo)
        self.apply_class_button = QPushButton("应用类别到选中框", left)
        self.apply_class_button.clicked.connect(self._apply_class)
        left_layout.addWidget(self.apply_class_button)
        left_layout.addSpacing(10)
        self.add_box_button = QPushButton("绘制新标注框", left)
        self.add_box_button.clicked.connect(self._set_add_mode)
        left_layout.addWidget(self.add_box_button)
        self.replace_box_button = QPushButton("重画选中标注框", left)
        self.replace_box_button.clicked.connect(self._set_replace_mode)
        left_layout.addWidget(self.replace_box_button)
        self.delete_box_button = QPushButton("删除选中标注框", left)
        self.delete_box_button.clicked.connect(self._delete_selected_annotation)
        left_layout.addWidget(self.delete_box_button)
        left_layout.addSpacing(10)
        self.mark_hard_button = QPushButton("标记当前帧为困难样本", left)
        self.mark_hard_button.clicked.connect(self._mark_hard_sample)
        left_layout.addWidget(self.mark_hard_button)
        left_layout.addStretch(1)
        splitter.addWidget(left)

        self.canvas = AnnotationCanvas(self._box_drawn, splitter)
        splitter.addWidget(self.canvas)
        toolbar.addSeparator()
        toolbar.addWidget(self.canvas.zoom_controls(toolbar))

        right = QWidget(splitter)
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(QLabel("当前帧标注"))
        self.annotation_list = QListWidget(right)
        self.annotation_list.currentItemChanged.connect(self._annotation_selected)
        right_layout.addWidget(self.annotation_list, 2)
        right_layout.addWidget(QLabel("困难样本队列"))
        right_layout.addWidget(QLabel("点击困难样本查看对应帧（仅查看）。"))
        self.hard_sample_list = QListWidget(right)
        self.hard_sample_list.itemClicked.connect(self._hard_sample_clicked)
        self.hard_sample_list.itemActivated.connect(self._hard_sample_clicked)
        right_layout.addWidget(self.hard_sample_list, 1)
        self.hard_sample_view_label = _ReplayInfoLabel(right, rows=3)
        right_layout.addWidget(self.hard_sample_view_label)
        hard_buttons = QHBoxLayout()
        resolve_button = QPushButton("标记已解决", right)
        resolve_button.clicked.connect(self._resolve_hard_sample)
        hard_buttons.addWidget(resolve_button)
        delete_hard_button = QPushButton("删除", right)
        delete_hard_button.clicked.connect(self._delete_hard_sample)
        hard_buttons.addWidget(delete_hard_button)
        right_layout.addLayout(hard_buttons)
        splitter.addWidget(right)

        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([230, 940, 300])
        outer.addWidget(splitter, 1)

        timeline_row = QHBoxLayout()
        self.frame_label = QLabel("帧 0 / 0", root)
        timeline_row.addWidget(self.frame_label)
        self.timeline_slider = QSlider(Qt.Horizontal, root)
        self.timeline_slider.setTracking(False)
        self.timeline_slider.valueChanged.connect(self._timeline_changed)
        timeline_row.addWidget(self.timeline_slider, 1)
        self.timeline_state_label = QLabel("EMPTY", root)
        timeline_row.addWidget(self.timeline_state_label)
        outer.addLayout(timeline_row)

        self.setCentralWidget(root)
        self.setStatusBar(QStatusBar(self))

    def _show_error(self, title: str, exc: Exception) -> None:
        QMessageBox.critical(self, title, str(exc))
        self.statusBar().showMessage(str(exc), 10000)

    def closeEvent(self, event):
        self.session.close()
        super().closeEvent(event)

    def _capture_sequences(self):
        return self.session.capture_sequences()

    def _repair_recordings(self):
        self._integrity_blocked = True
        self.session.close()
        self.canvas.clear_frame()
        self._clear_hard_sample_view()
        self.centralWidget().setEnabled(False)
        self.sequence_combo.setEnabled(False)
        dialog = _RecordingRepairDialog(self.session.store.root, self,
            expected_project_id=self.session.project.project_id)
        try:
            dialog.exec()
            self.session.reload(verify_frame_files=True)
            self._integrity_blocked = False
            self.centralWidget().setEnabled(True)
            self.sequence_combo.setEnabled(True)
            self._active_sequence_id = ""
            self._refresh_all()
        except Exception as exc:
            self._show_error("完整性校验仍阻断 Replay；不会播放不完整来源", exc)
        finally: dialog.deleteLater()

    def _delete_selected_sequence(self):
        if getattr(self, "_integrity_blocked", False): return
        sequence_id, session = self._active_sequence_id, self.session
        if not sequence_id:
            self.statusBar().showMessage("请选择一个具体录像段；全部保存帧不能删除。")
            return
        try:
            preview = session.inspect_recording_sequence_deletion(sequence_id)
            if not _confirm_recording_sequence_deletion(self, preview, session.store.root): return
            if self.session is not session or self._active_sequence_id != sequence_id:
                raise TrainingDatasetProjectError("RECORDING_DELETE_SOURCE_CHANGED_AFTER_CONFIRMATION")
            old = [s.sequence_id for s in session.capture_sequences()]
            ordinal = old.index(sequence_id)
            self._clear_hard_sample_view()
            result = session.delete_recording_sequence(preview)
            remaining = session.capture_sequences()
            self._active_sequence_id = remaining[min(ordinal, len(remaining)-1)].sequence_id if remaining else ""
            if remaining: session.seek_index(self._active_frame_indices()[0])
            self._refresh_all()
            pending = result.pending_files or session.deletion_cleanup_pending
            self.statusBar().showMessage(f"已删除 {sequence_id} · {result.frame_count} 帧；已回收 {result.reclaimed_bytes:,} 字节。"
                + (" 文件清理待恢复：" + "；".join(pending[:3]) if pending else ""))
        except Exception as exc:
            self._clear_hard_sample_view()
            self._show_error("删除未完成，请核对索引与清理状态", exc)

    def _active_sequence(self):
        if not self._active_sequence_id:
            return None
        return next(
            (item for item in self._capture_sequences() if item.sequence_id == self._active_sequence_id),
            None,
        )

    def _active_frame_indices(self) -> tuple[int, ...]:
        sequence = self._active_sequence()
        if sequence is not None:
            return sequence.frame_indices
        return tuple(range(self.session.frame_count))

    def _refresh_sequence_selector(self) -> None:
        sequences = self._capture_sequences()
        available = {item.sequence_id for item in sequences}
        if self._active_sequence_id and self._active_sequence_id not in available:
            self._active_sequence_id = sequences[-1].sequence_id if sequences else ""
        self.sequence_combo.blockSignals(True)
        self.sequence_combo.clear()
        self.sequence_combo.addItem(f"全部帧 · {self.session.frame_count}", "")
        for item in sequences:
            self.sequence_combo.addItem(
                f"录制段 {item.ordinal} · {item.frame_count} 帧",
                item.sequence_id,
            )
        wanted = self.sequence_combo.findData(self._active_sequence_id)
        self.sequence_combo.setCurrentIndex(wanted if wanted >= 0 else 0)
        self.sequence_combo.blockSignals(False)
        self.delete_sequence_button.setEnabled(bool(self._active_sequence_id))

    def _sequence_changed(self, _index: int) -> None:
        sequence_id = str(self.sequence_combo.currentData() or "")
        self._active_sequence_id = sequence_id
        indices = self._active_frame_indices()
        if indices:
            self.session.seek_index(indices[0])
        self._selected_annotation_id = ""
        self._replace_bbox_mode = False
        self._refresh_all()

    def _refresh_all(self, *, annotation_base: AnnotationProject | None = None) -> None:
        if getattr(self, "_integrity_blocked", False):
            self.canvas.clear_frame()
            return
        if self.session.project.project_id != self._dataset_project_id:
            self._clear_hard_sample_view()
            raise TrainingDatasetProjectError("REPLAY_REVIEW_PROJECT_IDENTITY_MISMATCH")
        view = self.session.current_view() if self.session.frame_count else None
        if (annotation_base is not None and view is not None and self._displayed_image is not None
                and view.project_revision in (annotation_base.revision, annotation_base.revision + 1)
                and view.classes == annotation_base.classes
                and self._displayed_image[:2] == (view.frame.frame_id, view.frame.content_sha256)):
            self._refresh_annotation_list(view)
            self.canvas.set_annotations(view.annotations, self._selected_annotation_id)
            self._refresh_annotation_status(view)
            return
        current_class = self.class_combo.currentData()
        self.class_combo.blockSignals(True)
        self.class_combo.clear()
        for item in self.session.project.classes:
            self.class_combo.addItem(f"{item.class_id}: {item.name}", item.class_id)
        if current_class is not None:
            index = self.class_combo.findData(current_class)
            if index >= 0:
                self.class_combo.setCurrentIndex(index)
        self.class_combo.blockSignals(False)
        if view is None:
            self._clear_hard_sample_view()
            self._refresh_sequence_selector()
            self.hard_sample_list.clear()
            self.timeline_slider.blockSignals(True)
            self.timeline_slider.setRange(0, 0)
            self.timeline_slider.blockSignals(False)
            self.timeline_slider.setEnabled(False)
            self.frame_label.setText("帧 0 / 0")
            self.timeline_state_label.setText("EMPTY")
            self.hard_sample_view_label.setText("Dataset 中没有保存帧；未显示旧画面。")
            return
        self.timeline_slider.setEnabled(True)
        try:
            if self.session.project.project_id != self._dataset_project_id:
                raise TrainingDatasetProjectError("REPLAY_REVIEW_PROJECT_IDENTITY_MISMATCH")
            # Decode the exact saved bytes verified by the Dataset owner. Do not
            # reopen an unchecked path or reuse the preceding recording's image.
            pixmap = QPixmap()
            if not pixmap.loadFromData(self.session.current_image_bytes()):
                raise TrainingDatasetProjectError("REPLAY_REVIEW_IMAGE_DECODE_FAILED")
            if (pixmap.width(), pixmap.height()) != (view.frame.width, view.frame.height):
                raise TrainingDatasetProjectError("REPLAY_REVIEW_IMAGE_DIMENSIONS_MISMATCH")
        except Exception:
            self._clear_hard_sample_view()
            raise
        self._refresh_sequence_selector()

        active_indices = self._active_frame_indices()
        try:
            local_index = active_indices.index(view.index)
        except ValueError:
            # Navigation from a proposal may point at a different recording.
            # Follow that recording instead of pretending the global index is
            # local to the previously selected sequence.
            matching = next(
                (item for item in self._capture_sequences() if view.index in item.frame_indices),
                None,
            )
            self._active_sequence_id = matching.sequence_id if matching is not None else ""
            self._refresh_sequence_selector()
            active_indices = self._active_frame_indices()
            local_index = active_indices.index(view.index) if view.index in active_indices else 0

        self.timeline_slider.blockSignals(True)
        self.timeline_slider.setMinimum(0)
        self.timeline_slider.setMaximum(max(len(active_indices) - 1, 0))
        self.timeline_slider.setValue(local_index)
        self.timeline_slider.blockSignals(False)
        sequence = self._active_sequence()
        if sequence is None:
            self.frame_label.setText(
                f"帧 {view.index + 1} / {self.session.frame_count} — "
                f"{view.frame.source_name or view.frame.frame_id}"
            )
        else:
            self.frame_label.setText(
                f"录制段 {sequence.ordinal} · 帧 {local_index + 1} / {len(active_indices)} "
                f"· 全局 {view.index + 1} / {self.session.frame_count} — "
                f"{view.frame.source_name or view.frame.frame_id}"
            )
        is_video = view.frame.source_kind == "recorded_video"
        self._refresh_annotation_list(view)

        self.hard_sample_list.blockSignals(True)
        self.hard_sample_list.clear()
        viewed_sample = None
        for sample in self.session.hard_sample_queue():
            frame_marker = "●" if sample.frame_id == view.frame.frame_id else "○"
            item = QListWidgetItem(f"{frame_marker} {sample.review_status} | {sample.reason} | {sample.frame_id[:18]}")
            item.setData(Qt.UserRole, sample.hard_sample_id)
            item.setData(Qt.UserRole + 1, self._dataset_project_id)
            item.setToolTip(f"{sample.hard_sample_id}\n{sample.frame_id}\n{sample.review_status}")
            self.hard_sample_list.addItem(item)
            if sample.hard_sample_id == self._selected_hard_sample_id and sample.frame_id == view.frame.frame_id:
                viewed_sample = sample
                self.hard_sample_list.setCurrentItem(item)
        self.hard_sample_list.blockSignals(False)
        if viewed_sample is None:
            self._selected_hard_sample_id = ""

        if is_video:
            self.canvas.set_pixmap(pixmap)
            self.canvas._on_box_drawn = None  # video teaching lives in Gameplay; YOLO needs explicit extraction
        else:
            self.canvas.set_pixmap(pixmap, view.annotations, self._selected_annotation_id)
            self.canvas._on_box_drawn = self._box_drawn
        self._displayed_frame_id = view.frame.frame_id
        self._displayed_image = (view.frame.frame_id, view.frame.content_sha256, pixmap)
        self.hard_sample_view_label.setText(
            f"当前查看：{viewed_sample.review_status} · {viewed_sample.hard_sample_id}\n"
            f"保存帧：{viewed_sample.frame_id}"
            if viewed_sample is not None else "未选择困难样本；点击队列项查看对应帧。"
        )
        self._refresh_annotation_status(view)

    def _refresh_annotation_list(self, view) -> None:
        self.annotation_list.blockSignals(True)
        self.annotation_list.clear()
        selected_row = -1
        class_names = {item.class_id: item.name for item in view.classes}
        for row, annotation in enumerate(view.annotations):
            bbox = annotation.bbox
            item = QListWidgetItem(
                f"{class_names.get(annotation.class_id, annotation.class_id)}  "
                f"[{bbox.x:.0f},{bbox.y:.0f},{bbox.width:.0f},{bbox.height:.0f}]  {annotation.review_status}"
            )
            item.setData(Qt.UserRole, annotation.annotation_id)
            self.annotation_list.addItem(item)
            if annotation.annotation_id == self._selected_annotation_id:
                selected_row = row
        if selected_row >= 0:
            self.annotation_list.setCurrentRow(selected_row)
        elif view.annotations:
            # Signals are blocked; keep the selection ID and class in sync directly.
            self.annotation_list.setCurrentRow(0)
            default_annotation = view.annotations[0]
            self._selected_annotation_id = default_annotation.annotation_id
            class_index = self.class_combo.findData(default_annotation.class_id)
            if class_index >= 0:
                self.class_combo.setCurrentIndex(class_index)
        else:
            self._selected_annotation_id = ""
        self.annotation_list.blockSignals(False)

    def _refresh_annotation_status(self, view) -> None:
        self.timeline_state_label.setText(
            "H.264 视频 · 离线证据" if view.frame.source_kind == "recorded_video"
            else self.session.timeline()[view.index].state.value
        )
        self.statusBar().showMessage(
            f"Data-only | project={self.session.project.project_id} | revision={self.session.project.revision} | "
            f"annotations={len(self.session.project.annotations)} | hard_samples={len(self.session.project.hard_samples)}"
        )

    def _clear_hard_sample_view(self) -> None:
        self._selected_hard_sample_id = ""
        self._selected_annotation_id = ""
        self._replace_bbox_mode = False
        self._displayed_frame_id = ""
        self._displayed_image = None
        self.hard_sample_list.blockSignals(True)
        self.hard_sample_list.setCurrentRow(-1)
        self.hard_sample_list.clearSelection()
        self.hard_sample_list.blockSignals(False)
        self.annotation_list.blockSignals(True)
        self.annotation_list.clear()
        self.annotation_list.blockSignals(False)
        self.canvas.clear_frame()
        self.canvas._on_box_drawn = None
        self.hard_sample_view_label.setText("无法查看困难样本对应帧；未显示其他帧。")
        self.frame_label.setText("未显示保存帧")
        self.timeline_state_label.setText("UNKNOWN")

    def _hard_sample_clicked(self, item: QListWidgetItem) -> None:
        try:
            project = self.session.store.load(verify_frame_files=False)
            if (item.data(Qt.UserRole + 1) != self._dataset_project_id
                    or project.project_id != self._dataset_project_id
                    or self.session.project.project_id != self._dataset_project_id):
                raise TrainingDatasetProjectError("REPLAY_REVIEW_PROJECT_IDENTITY_MISMATCH")
            sample_id = str(item.data(Qt.UserRole) or "")
            sample = next((s for s in project.hard_samples if s.hard_sample_id == sample_id), None)
            if sample is None:
                raise TrainingDatasetProjectError("HARD_SAMPLE_NOT_FOUND", sample_id)
            if project.project_hash != self.session.project.project_hash:
                raise TrainingDatasetProjectError("REPLAY_REVIEW_PROJECT_CHANGED", "请重新打开当前数据集后查看。")
            self.session.seek_frame(sample.frame_id)
            self._selected_hard_sample_id = sample.hard_sample_id
            self._selected_annotation_id = ""
            self._replace_bbox_mode = False
            self._refresh_all()
        except Exception as exc:
            self._clear_hard_sample_view()
            self._show_error("困难样本定位失败（未显示其他帧）", exc)

    def _timeline_changed(self, value: int) -> None:
        try:
            indices = self._active_frame_indices()
            if not indices:
                return
            local_index = max(0, min(int(value), len(indices) - 1))
            self.session.seek_index(indices[local_index])
            self._selected_annotation_id = ""
            self._replace_bbox_mode = False
            self._refresh_all()
        except Exception as exc:
            self._show_error("Timeline navigation failed", exc)

    def _previous_frame(self) -> None:
        if self.timeline_slider.value() <= 0:
            return
        self.timeline_slider.setValue(self.timeline_slider.value() - 1)

    def _next_frame(self) -> None:
        if self.timeline_slider.value() >= self.timeline_slider.maximum():
            return
        self.timeline_slider.setValue(self.timeline_slider.value() + 1)

    def _annotation_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if self._displayed_image is None:
            return
        self._selected_annotation_id = str(current.data(Qt.UserRole) or "") if current is not None else ""
        view = self.session.current_view()
        if self._selected_annotation_id:
            annotation = next((item for item in view.annotations if item.annotation_id == self._selected_annotation_id), None)
            if annotation is not None:
                index = self.class_combo.findData(annotation.class_id)
                if index >= 0:
                    self.class_combo.setCurrentIndex(index)
        self.canvas.set_annotations(view.annotations, self._selected_annotation_id)

    def _set_add_mode(self) -> None:
        self._replace_bbox_mode = False
        self.statusBar().showMessage("请在画面中拖拽绘制新的手工标注框。", 5000)

    def _set_replace_mode(self) -> None:
        if not self._selected_annotation_id:
            QMessageBox.information(self, "回放标注", "请先选择一个标注框。")
            return
        self._replace_bbox_mode = True
        self.statusBar().showMessage("请在画面中重新拖拽，为选中的标注框绘制新位置。", 5000)

    def _box_drawn(self, bbox: BoundingBox) -> None:
        base = self.session.project
        try:
            class_id = int(self.class_combo.currentData())
            if self._replace_bbox_mode and self._selected_annotation_id:
                annotation = self.session.correct_annotation(
                    self._selected_annotation_id,
                    class_id=class_id,
                    bbox=bbox,
                )
                self._selected_annotation_id = annotation.annotation_id
                self._replace_bbox_mode = False
            else:
                annotation = self.session.add_bbox(class_id=class_id, bbox=bbox)
                self._selected_annotation_id = annotation.annotation_id
            self._refresh_all(annotation_base=base)
        except Exception as exc:
            self._show_error("标注框编辑失败", exc)

    def _apply_class(self) -> None:
        if not self._selected_annotation_id:
            return
        base = self.session.project
        try:
            annotation = self.session.correct_annotation(
                self._selected_annotation_id,
                class_id=int(self.class_combo.currentData()),
            )
            self._selected_annotation_id = annotation.annotation_id
            self._refresh_all(annotation_base=base)
        except Exception as exc:
            self._show_error("类别修改失败", exc)

    def _delete_selected_annotation(self) -> None:
        if not self._selected_annotation_id:
            return
        if QMessageBox.question(self, "删除标注", "确认删除选中的标注框，并解除相关审核引用吗？") != QMessageBox.Yes:
            return
        base = self.session.project
        try:
            self.session.delete_annotation(self._selected_annotation_id, detach_references=True)
            self._selected_annotation_id = ""
            self._replace_bbox_mode = False
            self._refresh_all(annotation_base=base)
        except Exception as exc:
            self._show_error("删除失败", exc)

    def _mark_hard_sample(self) -> None:
        try:
            annotation_ids = tuple(item.annotation_id for item in self.session.current_view().annotations)
            self.session.mark_hard_sample(reason="manual_review", annotation_ids=annotation_ids)
            self._refresh_all()
        except Exception as exc:
            self._show_error("困难样本标记失败", exc)

    def _resolve_hard_sample(self) -> None:
        current = self.hard_sample_list.currentItem()
        if current is None:
            return
        try:
            self.session.set_hard_sample_status(str(current.data(Qt.UserRole) or ""), "resolved")
            self._refresh_all()
        except Exception as exc:
            self._show_error("困难样本更新失败", exc)

    def _delete_hard_sample(self) -> None:
        current = self.hard_sample_list.currentItem()
        if current is None:
            return
        try:
            self.session.delete_hard_sample(str(current.data(Qt.UserRole) or ""))
            self._refresh_all()
        except Exception as exc:
            self._show_error("困难样本删除失败", exc)

    def _export_yolo(self) -> None:
        if getattr(self, "_integrity_blocked", False): return
        parent = QFileDialog.getExistingDirectory(self, "选择 YOLO 导出的父目录", str(self.session.store.root.parent))
        if not parent:
            return
        output = Path(parent) / f"yolo_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        try:
            receipt = self.session.export_yolo_detect(output)
            QMessageBox.information(
                self,
                "YOLO 导出完成",
                f"数据集版本：{receipt.dataset_version_id}\n图片数：{receipt.image_count}\n标注数：{receipt.annotation_count}\n{receipt.output_dir}",
            )
        except Exception as exc:
            self._show_error("YOLO 导出失败", exc)


def run_replay_review_workbench(
    project_root: str | Path | None = None,
    *,
    koyori_project_manifest_path: str | Path | None = None,
) -> int:
    if project_root is not None and koyori_project_manifest_path is not None:
        raise ValueError("REPLAY_REVIEW_PROJECT_SOURCE_AMBIGUOUS")
    if koyori_project_manifest_path is not None:
        project_root = resolve_replay_dataset_from_koyori_project(
            koyori_project_manifest_path
        )
    if project_root is None:
        raise ValueError("REPLAY_REVIEW_PROJECT_SOURCE_REQUIRED")

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    apply_modern_theme(app)
    try:
        window = ReplayReviewWorkbenchWindow(project_root)
    except (OSError, TrainingDatasetProjectError):
        # Standalone startup must expose diagnosis even though the strict
        # Session cannot be created. This dialog never becomes a player.
        dialog = _RecordingRepairDialog(project_root)
        dialog.exec()
        try:
            window = ReplayReviewWorkbenchWindow(project_root)
        except (OSError, TrainingDatasetProjectError) as exc:
            QMessageBox.warning(None, "回放仍不可用", f"完整 Dataset 校验未通过：{type(exc).__name__}: {exc}")
            return 1
        finally: dialog.deleteLater()
    window.show()
    return int(app.exec())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5B Replay Review Workbench")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--project", help="AnnotationProject root directory")
    source.add_argument(
        "--koyori-project",
        dest="koyori_project",
        help="Koyori Project manifest path; Replay resolves the shared training_dataset context",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_replay_review_workbench(
        args.project,
        koyori_project_manifest_path=args.koyori_project,
    )


if __name__ == "__main__":
    raise SystemExit(main())
