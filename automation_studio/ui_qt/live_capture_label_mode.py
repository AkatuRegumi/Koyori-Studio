from __future__ import annotations

"""Layer 5C Live Capture Label Mode Qt surface.

This is a training-data sidecar. It compiles one explicit Saved Blueprint v2 to
materialize its read-only capture backend, but never executes the RuntimePlan,
never creates/uses Runner authority, and never emits real input.
"""

import argparse
from datetime import datetime
from pathlib import Path
import sys

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.live_capture_label_mode import (
    DEFAULT_MAX_SEQUENCE_FRAMES,
    LiveCaptureLabelError,
    LiveCaptureLabelSession,
    LiveCaptureState,
    LivePreviewFrame,
)
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.training_dataset_project import BoundingBox, TrainingDatasetProjectError
from automation_studio.services import WindowService
from automation_studio.training_capture_source_authoring import (
    TrainingWindowCaptureSelection,
    author_training_window_capture_blueprint,
)
from .replay_review_workbench import AnnotationCanvas
from .styles import apply_modern_theme


SOURCE_WINDOW_WGC = "window_wgc"
SOURCE_DESKTOP_MSS = "desktop_mss"


class LiveCaptureLabelWorkbenchWindow(QMainWindow):
    def __init__(
        self,
        project_root: str | Path,
        capture_blueprint_path: str | Path,
        *,
        target_fps: float = 5.0,
    ) -> None:
        super().__init__()
        self._project_root = Path(project_root).expanduser().resolve(strict=True)
        self._desktop_capture_blueprint_path = Path(capture_blueprint_path).expanduser().resolve(strict=True)
        self._window_service = WindowService()
        self._selected_window = None
        self._selected_window_blueprint_path: Path | None = None
        self.live = LiveCaptureLabelSession(
            self._project_root,
            self._desktop_capture_blueprint_path,
            window_service=self._window_service,
        )
        self.review: ReplayReviewSession | None = None
        self._saved_frame_id = ""
        self._selected_annotation_id = ""
        self._replace_bbox_mode = False
        self._target_fps = max(1.0, min(float(target_fps), 10.0))
        self.setWindowTitle(f"{APP_NAME} — 实时采集标注工作台")
        self.resize(1480, 900)
        self._build_ui()
        self._refresh_class_list()
        self._set_editing_enabled(False)
        self._timer = QTimer(self)
        self._timer.setInterval(max(100, int(round(1000.0 / self._target_fps))))
        self._timer.timeout.connect(self._capture_tick)
        self.statusBar().showMessage(
            "就绪——尚未开始采集。准备好后点击“开始采集”；仅打开本窗口不会自动采集画面。"
        )

    def _build_ui(self) -> None:
        toolbar = QToolBar("实时采集标注", self)
        toolbar.setObjectName("MainToolbar")
        self.addToolBar(toolbar)

        self.start_action = QAction("开始采集", self)
        self.start_action.triggered.connect(self._start_capture)
        toolbar.addAction(self.start_action)
        self.pause_action = QAction("暂停", self)
        self.pause_action.triggered.connect(self._pause)
        self.pause_action.setEnabled(False)
        toolbar.addAction(self.pause_action)
        self.resume_action = QAction("继续", self)
        self.resume_action.triggered.connect(self._resume)
        self.resume_action.setEnabled(False)
        toolbar.addAction(self.resume_action)
        toolbar.addSeparator()
        self.start_sequence_action = QAction("开始录制序列", self)
        self.start_sequence_action.triggered.connect(self._start_sequence_recording)
        self.start_sequence_action.setEnabled(False)
        toolbar.addAction(self.start_sequence_action)
        self.stop_sequence_action = QAction("停止并提交序列", self)
        self.stop_sequence_action.triggered.connect(self._stop_sequence_recording)
        self.stop_sequence_action.setEnabled(False)
        toolbar.addAction(self.stop_sequence_action)
        toolbar.addSeparator()
        self.save_action = QAction("保存暂停关键帧", self)
        self.save_action.triggered.connect(self._save_keyframe)
        self.save_action.setEnabled(False)
        toolbar.addAction(self.save_action)
        export_action = QAction("导出 YOLO", self)
        export_action.triggered.connect(self._export_yolo)
        toolbar.addAction(export_action)

        root = QWidget(self)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(8)

        source_row = QHBoxLayout()
        source_row.addWidget(QLabel("采集源："))
        self.capture_source_combo = QComboBox(root)
        self.capture_source_combo.addItem("窗口客户区 — WGC（游戏推荐）", SOURCE_WINDOW_WGC)
        self.capture_source_combo.addItem("虚拟桌面 — MSS", SOURCE_DESKTOP_MSS)
        self.capture_source_combo.currentIndexChanged.connect(self._capture_source_mode_changed)
        source_row.addWidget(self.capture_source_combo)
        self.choose_window_button = QPushButton("选择窗口…", root)
        self.choose_window_button.clicked.connect(self._choose_window)
        source_row.addWidget(self.choose_window_button)
        self.window_target_label = QLabel("尚未选择目标窗口", root)
        self.window_target_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        source_row.addWidget(self.window_target_label, 1)
        outer.addLayout(source_row)

        mode_row = QHBoxLayout()
        self.mode_label = QLabel("就绪——尚未开始采集", root)
        self.source_label = QLabel("", root)
        mode_row.addWidget(QLabel("模式："))
        mode_row.addWidget(self.mode_label)
        mode_row.addSpacing(16)
        mode_row.addWidget(self.source_label, 1)
        outer.addLayout(mode_row)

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
        self.mark_hard_button = QPushButton("标记关键帧为困难样本", left)
        self.mark_hard_button.clicked.connect(self._mark_hard_sample)
        left_layout.addWidget(self.mark_hard_button)
        left_layout.addStretch(1)
        splitter.addWidget(left)

        self.canvas = AnnotationCanvas(self._box_drawn, splitter)
        splitter.addWidget(self.canvas)

        right = QWidget(splitter)
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(QLabel("已保存关键帧标注"))
        self.annotation_list = QListWidget(right)
        self.annotation_list.currentItemChanged.connect(self._annotation_selected)
        right_layout.addWidget(self.annotation_list, 2)
        right_layout.addWidget(QLabel("困难样本队列"))
        self.hard_sample_list = QListWidget(right)
        right_layout.addWidget(self.hard_sample_list, 1)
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

        self.frame_label = QLabel("采集已停止。点击“开始采集”进入实时预览。", root)
        outer.addWidget(self.frame_label)

        self.setCentralWidget(root)
        self.setStatusBar(QStatusBar(self))
        self._update_source_status()
        self._refresh_capture_source_controls()

    def _capture_source_mode(self) -> str:
        return str(self.capture_source_combo.currentData() or SOURCE_WINDOW_WGC)

    def _refresh_capture_source_controls(self) -> None:
        ready = self.live.state is LiveCaptureState.READY
        mode = self._capture_source_mode()
        self.capture_source_combo.setEnabled(ready)
        self.choose_window_button.setEnabled(ready and mode == SOURCE_WINDOW_WGC)
        if mode == SOURCE_WINDOW_WGC:
            if self._selected_window is None:
                self.window_target_label.setText("尚未选择目标窗口")
            else:
                title = str(getattr(self._selected_window, "title", "") or "<untitled>")
                process = str(getattr(self._selected_window, "process_executable", "") or "")
                self.window_target_label.setText(f"{title}" + (f" | {process}" if process else ""))
            self.start_action.setEnabled(ready and self._selected_window is not None)
        else:
            self.window_target_label.setText("完整虚拟桌面")
            self.start_action.setEnabled(ready)

    def _capture_source_mode_changed(self, _index: int) -> None:
        if self.live.state is not LiveCaptureState.READY:
            return
        self._update_source_status()
        self._refresh_capture_source_controls()

    def _choose_window(self) -> None:
        if self.live.state is not LiveCaptureState.READY:
            return
        try:
            exclude_hwnds = []
            try:
                hwnd = int(self.winId())
                if hwnd:
                    exclude_hwnds.append(hwnd)
            except Exception:
                pass
            windows = self._window_service.list_windows(exclude_hwnds=exclude_hwnds, include_noise=False)
            if not windows:
                windows = self._window_service.list_windows(exclude_hwnds=exclude_hwnds, include_noise=True)
        except Exception as exc:
            self._show_error("窗口枚举失败", exc)
            return
        if not windows:
            QMessageBox.information(self, "没有可用窗口", "请让目标窗口保持可见且不要最小化，然后重试。")
            return
        labels = [item.display_label() for item in windows]
        choice, ok = QInputDialog.getItem(self, "选择训练采集窗口", "窗口：", labels, 0, False)
        if not ok or not choice:
            return
        self._selected_window = windows[labels.index(choice)]
        self._selected_window_blueprint_path = None
        self._update_source_status()
        self._refresh_capture_source_controls()
        self.statusBar().showMessage(
            "已选择稳定的 WindowBinding 身份。HWND/PID 仅为瞬时信息，不会写入训练项目。",
            8000,
        )

    def _selected_window_capture_blueprint(self) -> Path:
        if self._selected_window is None:
            raise LiveCaptureLabelError("LIVE_CAPTURE_WINDOW_SELECTION_REQUIRED")
        selection = TrainingWindowCaptureSelection.from_window_info(self._selected_window)
        output = (
            Path.cwd()
            / "runs"
            / "latest"
            / "layer5c_live_capture_label_mode"
            / "window_capture_profiles"
            / f"selected_window_{selection.stable_fingerprint()}.blueprint_v2.json"
        )
        result = author_training_window_capture_blueprint(selection, output)
        self._selected_window_blueprint_path = result.path
        return result.path

    def _prepare_selected_capture_session(self) -> LiveCaptureLabelSession:
        mode = self._capture_source_mode()
        if mode == SOURCE_WINDOW_WGC:
            capture_path = self._selected_window_capture_blueprint()
        elif mode == SOURCE_DESKTOP_MSS:
            capture_path = self._desktop_capture_blueprint_path
        else:
            raise LiveCaptureLabelError("LIVE_CAPTURE_SOURCE_SELECTION_UNSUPPORTED", mode)
        candidate = LiveCaptureLabelSession(
            self._project_root,
            capture_path,
            window_service=self._window_service,
        )
        old = self.live
        self.live = candidate
        old.close("training_live_capture_source_selection_replaced")
        self._refresh_class_list()
        return candidate

    def _update_source_status(self) -> None:
        snap = self.live.snapshot()
        if snap.state is LiveCaptureState.READY:
            mode = self._capture_source_mode()
            if mode == SOURCE_WINDOW_WGC:
                selected = str(getattr(self._selected_window, "title", "") or "") if self._selected_window is not None else "<choose window>"
                self.source_label.setText(f"window_client | wgc_window | {selected}")
            else:
                self.source_label.setText(f"virtual_desktop | mss_virtual_desktop | {Path(self._desktop_capture_blueprint_path).name}")
            return
        self.source_label.setText(
            f"{snap.provider_id} | {snap.source_kind} | {snap.coordinate_space} | {Path(snap.capture_blueprint_path).name}"
        )

    def _show_error(self, title: str, exc: Exception) -> None:
        QMessageBox.critical(self, title, str(exc))
        self.statusBar().showMessage(str(exc), 10000)

    @staticmethod
    def _pixmap(frame: LivePreviewFrame) -> QPixmap:
        image = QImage(frame.rgb, frame.width, frame.height, frame.width * 3, QImage.Format_RGB888).copy()
        return QPixmap.fromImage(image)

    def _start_capture(self) -> None:
        try:
            self._prepare_selected_capture_session()
            self.live.start()
            self._update_source_status()
            self.mode_label.setText("实时")
            self.start_action.setEnabled(False)
            self.pause_action.setEnabled(True)
            self.resume_action.setEnabled(False)
            self.start_sequence_action.setEnabled(True)
            self.stop_sequence_action.setEnabled(False)
            self.save_action.setEnabled(False)
            self._refresh_capture_source_controls()
            self._timer.start()
            self._capture_tick()
        except Exception as exc:
            self._timer.stop()
            self._refresh_capture_source_controls()
            self._show_error("开始采集失败", exc)

    def _capture_tick(self) -> None:
        if self.live.state is not LiveCaptureState.RUNNING:
            return
        try:
            frame = self.live.capture_once()
            self.canvas.set_pixmap(self._pixmap(frame), ())
            snap = self.live.snapshot()
            sequence_text = (
                f" | 序列 {snap.sequence_frame_count}/{snap.sequence_max_frames}"
                if snap.sequence_recording
                else ""
            )
            self.frame_label.setText(
                f"实时帧 {frame.frame_id} | 采集 #{frame.capture_index} | {frame.width}×{frame.height} | "
                f"代次 {frame.source_generation}{sequence_text}"
            )
            self.statusBar().showMessage(
                f"实时只读采集 | {frame.provider_id} | 目标 {self._target_fps:.1f} FPS | "
                "无 Runner / 无输入 / 无实时调度"
            )
            if snap.sequence_recording and snap.sequence_frame_count >= snap.sequence_max_frames:
                self._stop_sequence_recording(auto=True)
        except Exception as exc:
            self._timer.stop()
            self.live.abort_sequence_recording("training_sequence_capture_failed")
            self.start_sequence_action.setEnabled(self.live.state is LiveCaptureState.RUNNING)
            self.stop_sequence_action.setEnabled(False)
            self.pause_action.setEnabled(self.live.state is LiveCaptureState.RUNNING)
            self._show_error("实时采集失败", exc)

    def _start_sequence_recording(self) -> None:
        try:
            snap = self.live.start_sequence_recording(max_frames=DEFAULT_MAX_SEQUENCE_FRAMES)
            self.mode_label.setText("实时——正在录制训练序列")
            self.start_sequence_action.setEnabled(False)
            self.stop_sequence_action.setEnabled(True)
            self.pause_action.setEnabled(False)
            self.resume_action.setEnabled(False)
            self.save_action.setEnabled(False)
            self.statusBar().showMessage(
                f"正在录制有界的脱离式帧序列 {snap.sequence_id} "
                f"（最多 {snap.sequence_max_frames} 帧）。"
            )
        except Exception as exc:
            self._show_error("开始序列录制失败", exc)

    def _stop_sequence_recording(self, _checked: bool = False, *, auto: bool = False) -> None:
        was_active = self._timer.isActive()
        if was_active:
            self._timer.stop()
        try:
            saved = self.live.commit_sequence_recording()
            self.mode_label.setText(
                f"实时——序列已提交 · {saved.frame_count} 帧 · 修订 {saved.project_revision}"
            )
            self.start_sequence_action.setEnabled(True)
            self.stop_sequence_action.setEnabled(False)
            self.pause_action.setEnabled(True)
            self.statusBar().showMessage(
                f"{'自动' if auto else ''}已提交训练序列 {saved.sequence_id}："
                f"{saved.frame_count} 个有序帧，项目修订 {saved.project_revision}。"
                "可打开“轨迹辅助标注”从一个或少量手工关键帧向后传播。",
                12000,
            )
        except Exception as exc:
            self.live.abort_sequence_recording("training_sequence_commit_failed")
            self.start_sequence_action.setEnabled(self.live.state is LiveCaptureState.RUNNING)
            self.stop_sequence_action.setEnabled(False)
            self.pause_action.setEnabled(self.live.state is LiveCaptureState.RUNNING)
            self._show_error("提交训练序列失败", exc)
        finally:
            if was_active and self.live.state is LiveCaptureState.RUNNING:
                self._timer.start()

    def _pause(self) -> None:
        try:
            frame = self.live.pause()
            self._timer.stop()
            self.mode_label.setText("已暂停——脱离式关键帧尚未保存")
            self.pause_action.setEnabled(False)
            self.resume_action.setEnabled(True)
            self.start_sequence_action.setEnabled(False)
            self.stop_sequence_action.setEnabled(False)
            self.save_action.setEnabled(True)
            self.canvas.set_pixmap(self._pixmap(frame), ())
            self.statusBar().showMessage("已暂停。编辑前请先把当前不可变帧保存到 AnnotationProject。")
        except Exception as exc:
            self._show_error("暂停失败", exc)

    def _resume(self) -> None:
        try:
            self.live.resume()
            self.review = None
            self._saved_frame_id = ""
            self._selected_annotation_id = ""
            self._replace_bbox_mode = False
            self._set_editing_enabled(False)
            self.mode_label.setText("LIVE")
            self.start_action.setEnabled(False)
            self.pause_action.setEnabled(True)
            self.resume_action.setEnabled(False)
            self.start_sequence_action.setEnabled(True)
            self.stop_sequence_action.setEnabled(False)
            self.save_action.setEnabled(False)
            self._timer.start()
            self._capture_tick()
        except Exception as exc:
            self._show_error("继续采集失败", exc)

    def _save_keyframe(self) -> None:
        try:
            saved = self.live.save_paused_keyframe()
            self.review = ReplayReviewSession(self.live.store.root)
            self.review.seek_frame(saved.frame_id)
            self._saved_frame_id = saved.frame_id
            self.mode_label.setText("已暂停——关键帧已保存")
            self._set_editing_enabled(True)
            self._refresh_saved_frame()
            verb = "已保存" if saved.imported else "已复用相同帧"
            self.statusBar().showMessage(
                f"{verb}脱离式关键帧 {saved.frame_id}，项目修订 {saved.project_revision}。"
                "现在对标注框的编辑会作为 AnnotationProject 的持久提交保存。"
            )
        except Exception as exc:
            self._show_error("保存关键帧失败", exc)

    def _set_editing_enabled(self, enabled: bool) -> None:
        for widget in (
            self.class_combo,
            self.apply_class_button,
            self.add_box_button,
            self.replace_box_button,
            self.delete_box_button,
            self.mark_hard_button,
            self.annotation_list,
            self.hard_sample_list,
        ):
            widget.setEnabled(enabled)

    def _refresh_class_list(self) -> None:
        project = self.live.store.load()
        current = self.class_combo.currentData()
        self.class_combo.clear()
        for item in project.classes:
            self.class_combo.addItem(f"{item.class_id}: {item.name}", item.class_id)
        if current is not None:
            index = self.class_combo.findData(current)
            if index >= 0:
                self.class_combo.setCurrentIndex(index)

    def _refresh_saved_frame(self) -> None:
        if self.review is None or not self._saved_frame_id:
            return
        self.review.reload(preserve_frame_id=self._saved_frame_id)
        self.review.seek_frame(self._saved_frame_id)
        view = self.review.current_view()
        class_names = {item.class_id: item.name for item in view.classes}
        self.annotation_list.blockSignals(True)
        self.annotation_list.clear()
        selected_row = -1
        for row, annotation in enumerate(view.annotations):
            bbox = annotation.bbox
            item = QListWidgetItem(
                f"{class_names.get(annotation.class_id, annotation.class_id)} "
                f"[{bbox.x:.0f},{bbox.y:.0f},{bbox.width:.0f},{bbox.height:.0f}] {annotation.review_status}"
            )
            item.setData(Qt.UserRole, annotation.annotation_id)
            self.annotation_list.addItem(item)
            if annotation.annotation_id == self._selected_annotation_id:
                selected_row = row
        if selected_row >= 0:
            self.annotation_list.setCurrentRow(selected_row)
        elif self.annotation_list.count() > 0:
            self.annotation_list.setCurrentRow(0)
        else:
            self._selected_annotation_id = ""
        self.annotation_list.blockSignals(False)

        self.hard_sample_list.clear()
        for sample in self.review.hard_sample_queue():
            marker = "●" if sample.frame_id == view.frame.frame_id else "○"
            item = QListWidgetItem(f"{marker} {sample.review_status} | {sample.reason} | {sample.frame_id[:18]}")
            item.setData(Qt.UserRole, sample.hard_sample_id)
            self.hard_sample_list.addItem(item)

        self.canvas.set_frame(view.image_path, view.annotations, self._selected_annotation_id)
        self.frame_label.setText(
            f"已保存关键帧 | {view.frame.width}×{view.frame.height} | 项目修订 {view.project_revision} | "
            f"标注 {len(view.annotations)}"
        )

    def _set_add_mode(self) -> None:
        self._replace_bbox_mode = False
        self.statusBar().showMessage("请在已保存的暂停关键帧上拖拽绘制标注框。", 5000)

    def _set_replace_mode(self) -> None:
        if not self._selected_annotation_id:
            QMessageBox.information(self, "实时标注", "请先选择一个标注框。")
            return
        self._replace_bbox_mode = True
        self.statusBar().showMessage("请重新拖拽，为选中的标注框绘制新位置。", 5000)

    def _box_drawn(self, bbox: BoundingBox) -> None:
        if self.review is None or not self._saved_frame_id:
            self.statusBar().showMessage("绘制标注前，请先暂停并保存当前实时帧。", 5000)
            return
        try:
            class_id = int(self.class_combo.currentData())
            if self._replace_bbox_mode and self._selected_annotation_id:
                annotation = self.review.correct_annotation(
                    self._selected_annotation_id,
                    class_id=class_id,
                    bbox=bbox,
                )
                self._selected_annotation_id = annotation.annotation_id
                self._replace_bbox_mode = False
            else:
                annotation = self.review.add_bbox(class_id=class_id, bbox=bbox)
                self._selected_annotation_id = annotation.annotation_id
            self._refresh_saved_frame()
        except Exception as exc:
            self._show_error("标注框编辑失败", exc)

    def _annotation_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        self._selected_annotation_id = str(current.data(Qt.UserRole) or "") if current is not None else ""
        if self.review is not None and self._saved_frame_id:
            self._refresh_saved_frame()

    def _apply_class(self) -> None:
        if self.review is None or not self._selected_annotation_id:
            return
        try:
            annotation = self.review.correct_annotation(
                self._selected_annotation_id,
                class_id=int(self.class_combo.currentData()),
            )
            self._selected_annotation_id = annotation.annotation_id
            self._refresh_saved_frame()
        except Exception as exc:
            self._show_error("类别修改失败", exc)

    def _delete_selected_annotation(self) -> None:
        if self.review is None or not self._selected_annotation_id:
            return
        if QMessageBox.question(self, "删除标注", "确认删除选中的标注框，并解除相关审核引用吗？") != QMessageBox.Yes:
            return
        try:
            self.review.delete_annotation(self._selected_annotation_id, detach_references=True)
            self._selected_annotation_id = ""
            self._replace_bbox_mode = False
            self._refresh_saved_frame()
        except Exception as exc:
            self._show_error("删除失败", exc)

    def _mark_hard_sample(self) -> None:
        if self.review is None:
            return
        try:
            annotation_ids = tuple(item.annotation_id for item in self.review.current_view().annotations)
            self.review.mark_hard_sample(reason="live_manual_review", annotation_ids=annotation_ids)
            self._refresh_saved_frame()
        except Exception as exc:
            self._show_error("困难样本标记失败", exc)

    def _resolve_hard_sample(self) -> None:
        if self.review is None:
            return
        current = self.hard_sample_list.currentItem()
        if current is None:
            return
        try:
            self.review.set_hard_sample_status(str(current.data(Qt.UserRole) or ""), "resolved")
            self._refresh_saved_frame()
        except Exception as exc:
            self._show_error("困难样本更新失败", exc)

    def _delete_hard_sample(self) -> None:
        if self.review is None:
            return
        current = self.hard_sample_list.currentItem()
        if current is None:
            return
        try:
            self.review.delete_hard_sample(str(current.data(Qt.UserRole) or ""))
            self._refresh_saved_frame()
        except Exception as exc:
            self._show_error("困难样本删除失败", exc)

    def _export_yolo(self) -> None:
        parent = QFileDialog.getExistingDirectory(self, "选择 YOLO 导出的父目录", str(self.live.store.root.parent))
        if not parent:
            return
        output = Path(parent) / f"yolo_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        try:
            receipt = self.live.store.export_yolo_detect(output)
            QMessageBox.information(
                self,
                "YOLO 导出完成",
                f"数据集版本：{receipt.dataset_version_id}\n图片数：{receipt.image_count}\n"
                f"标注数：{receipt.annotation_count}\n{receipt.output_dir}",
            )
        except Exception as exc:
            self._show_error("YOLO 导出失败", exc)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._timer.stop()
        try:
            self.live.close("training_live_capture_qt_closed")
        finally:
            super().closeEvent(event)


def run_live_capture_label_workbench(
    project_root: str | Path,
    capture_blueprint_path: str | Path,
    *,
    target_fps: float = 5.0,
) -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    apply_modern_theme(app)
    window = LiveCaptureLabelWorkbenchWindow(project_root, capture_blueprint_path, target_fps=target_fps)
    window.show()
    return int(app.exec())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5C Live Capture Label Mode")
    parser.add_argument("--project", required=True, help="AnnotationProject root directory")
    parser.add_argument("--capture-blueprint", required=True, help="Saved Blueprint v2 containing one explicit CaptureSource")
    parser.add_argument("--fps", type=float, default=5.0, help="Preview target FPS (bounded 1..10)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_live_capture_label_workbench(args.project, args.capture_blueprint, target_fps=args.fps)


if __name__ == "__main__":
    raise SystemExit(main())
