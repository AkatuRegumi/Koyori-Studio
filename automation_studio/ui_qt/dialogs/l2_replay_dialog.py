"""Workbench controls and projections for the offline L2 product."""
from __future__ import annotations

import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QRectF, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QSizePolicy, QSpinBox, QSplitter, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from automation_studio.approved_model_runtime_product import MODEL_RUNTIME_ADMISSION_REQUIRED
from automation_studio.bandit_parameter_tuning import export_winning_bandit_variant, load_l2_bandit_arm_pool, select_next_bandit_arm
from automation_studio.canonical_application_run_service import get_canonical_application_run_service
from automation_studio.gameplay_video import decode_video_preview, file_hash
from automation_studio.l2_replay_variant_comparison import compare_replay_variants, generate_safe_tuning_variants
from automation_studio.replay_capture_provider import verify_blueprint_replay, write_replay_report
from automation_studio.run_storage_settings import resolve_runs_root
from automation_studio.training_dataset_project import AnnotationProjectStore


class ReplayFramePreview(QLabel):
    enlarge_requested = Signal()

    def __init__(self):
        super().__init__()
        self.frame = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumSize(230, 160)

    def set_frame(self, frame):
        self.frame = frame
        self._fit()

    def _fit(self):
        if self.frame.isNull():
            self.clear()
        else:
            self.setPixmap(self.frame.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.frame.isNull():
            self._fit()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.frame.isNull():
            self.enlarge_requested.emit()
        else:
            super().mouseDoubleClickEvent(event)


class ReplayWorker(QThread):
    ready = Signal(dict, dict)
    failed = Signal(str)

    def __init__(self, parent, blueprint, frames, variants, output, options, *, reuse_prepared):
        super().__init__(parent)
        self.blueprint = blueprint
        self.frames = frames
        self.variants = variants
        self.output = output
        self.options = options
        self.reuse_prepared = reuse_prepared
        self.cancellation = Event()

    def run(self):
        try:
            if self.variants:
                comparison = compare_replay_variants(self.blueprint, self.frames, self.variants,
                    output=self.output, cancellation=self.cancellation, reuse_prepared=self.reuse_prepared, **self.options)
                baseline = next((row for row in comparison["variants"] if row["id"] == "baseline"), {})
                path = baseline.get("report_file")
                replay = json.loads((self.output / path).read_text(encoding="utf-8")) if path else baseline
            else:
                comparison = {}
                replay = verify_blueprint_replay(self.blueprint, self.frames,
                    cancellation=self.cancellation, **self.options)
                write_replay_report(replay, self.output)
        except (OSError, ValueError, RuntimeError) as exc:
            self.failed.emit("回放已取消。" if self.cancellation.is_set() else str(exc))
        else:
            self.ready.emit(replay, comparison)


class L2ReplayDialog(QDialog):
    def __init__(self, workbench):
        super().__init__(workbench)
        self.workbench = workbench
        self.setWindowTitle("录像回放验证 (L2)")
        self.resize(980, 680)
        self.worker = None
        self.close_pending = False
        self.report = {}
        self.comparison = {}
        self.output = None
        self.default_blueprint = ""
        self._run_spec = None
        self.bandit_pool = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("L2 离线录制回放 · 干跑输入 · 实机验收需单独进行"))
        form = QFormLayout()
        layout.addLayout(form)
        self.blueprint = QLineEdit()
        self.frames = QLineEdit()
        self.variants = QLineEdit()
        form.addRow("已保存蓝图", self._path_row(self.blueprint, ("浏览…", self._browse_blueprint)))
        form.addRow("录像素材", self._path_row(self.frames, ("目录…", self._browse_directory),
                                              ("MP4…", self._browse_video)))
        self.generate_variants_button = QPushButton("生成安全调参候选")
        self.generate_variants_button.clicked.connect(self.generate_variants)
        variant_config = self._path_row(self.variants, ("JSON…", self._browse_variants))
        variant_config.addWidget(self.generate_variants_button)
        form.addRow("变体配置（可选）", variant_config)
        self.max_steps = self._spin(0, 100000, 0)
        self.max_steps.setSpecialValueText("使用蓝图预算")
        self.start_index = self._spin(0, 2147483647, 0)
        self.stop_index = self._spin(0, 2147483647, 0)
        self.stop_index.setSpecialValueText("录制末尾")
        self.stride = self._spin(1, 2147483647, 1)
        span = QHBoxLayout()
        for name, widget in (("起始帧", self.start_index), ("结束帧（不含）", self.stop_index), ("步长", self.stride)):
            span.addWidget(QLabel(name))
            span.addWidget(widget)
        form.addRow("切片", span)
        self.exhaust = QComboBox()
        self.exhaust.addItem("帧耗尽后停止", "stop")
        self.exhaust.addItem("使用最后一帧", "hold_last")
        form.addRow("步数上限", self.max_steps)
        form.addRow("耗尽处理", self.exhaust)

        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.start_button = QPushButton("开始双跑验证")
        self.cancel_button = QPushButton("取消")
        self.open_report_button = QPushButton("打开报告目录")
        self.locate_button = QPushButton("在画布定位首故障节点")
        for button, slot in ((self.start_button, self.start), (self.cancel_button, self.cancel),
                             (self.open_report_button, self.open_report), (self.locate_button, self.locate_fault)):
            controls.addWidget(button)
            button.clicked.connect(slot)
        self.start_button.setDefault(True)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.rm1_button = QPushButton("审核对应蓝图的模型运行准入 (RM1)…")
        self.rm1_button.clicked.connect(self.open_model_admission)
        layout.addWidget(self.rm1_button, alignment=Qt.AlignmentFlag.AlignLeft)

        tabs = QTabWidget()
        layout.addWidget(tabs)
        self.summary = QPlainTextEdit(readOnly=True)
        tabs.addTab(self.summary, "结果与节点")
        self.recognition = QTreeWidget()
        self.recognition.setHeaderLabels(["录像帧", "节点 / 观察器", "结果", "证据"])
        self.recognition.currentItemChanged.connect(self._refresh_actions)
        self.recognition.currentItemChanged.connect(self._show_frame_preview)
        self.frame_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.frame_splitter.addWidget(self.recognition)
        self.frame_preview = ReplayFramePreview()
        self.frame_preview.setToolTip("拖动分隔条调整宽度，双击打开大图。")
        self.frame_preview.enlarge_requested.connect(self._open_frame_preview)
        self._show_frame_preview(None)
        self.frame_splitter.addWidget(self.frame_preview)
        self.frame_splitter.setChildrenCollapsible(False)
        self.frame_splitter.setStretchFactor(1, 1)
        self.frame_splitter.setSizes([400, 560])
        tabs.addTab(self.frame_splitter, "识别帧")
        self.timeline = QPlainTextEdit(readOnly=True)
        tabs.addTab(self.timeline, "小地图与干跑动作")
        self.variant_table = QTreeWidget()
        self.variant_table.setHeaderLabels(["变体", "结果", "双跑一致", "帧", "命中", "动作", "故障节点",
                                            "预筛结论", "MoveTo 掉目标", "Bandit 试跑摘要"])
        self.variant_table.currentItemChanged.connect(self._refresh_actions)
        experiment = QWidget()
        experiment_layout = QVBoxLayout(experiment)
        experiment_layout.addWidget(self.variant_table)
        experiment_controls = QHBoxLayout()
        self.open_bandit_button = QPushButton("按 Bandit 推荐打开试跑蓝图")
        self.refresh_bandit_button = QPushButton("刷新试跑摘要")
        self.export_variant_button = QPushButton("将选中变体另存为新蓝图…")
        for button, slot in ((self.open_bandit_button, self.open_bandit_trial),
                             (self.refresh_bandit_button, self.refresh_bandit_summary),
                             (self.export_variant_button, self.export_variant)):
            button.clicked.connect(slot)
            experiment_controls.addWidget(button)
        experiment_layout.addLayout(experiment_controls)
        self.bandit_status = QLabel()
        self.bandit_status.setWordWrap(True)
        experiment_layout.addWidget(self.bandit_status)
        tabs.addTab(experiment, "离线变体")
        self.hard_sample_button = QPushButton("将选中未命中帧加入困难样本")
        self.hard_sample_button.clicked.connect(self.add_hard_sample)
        layout.addWidget(self.hard_sample_button)
        self.sync_current_document()
        self._refresh_actions()

    @staticmethod
    def _spin(minimum, maximum, value):
        box = QSpinBox()
        box.setRange(minimum, maximum)
        box.setValue(value)
        return box

    @staticmethod
    def _path_row(edit, *actions):
        row = QHBoxLayout()
        row.addWidget(edit)
        for label, slot in actions:
            button = QPushButton(label)
            button.clicked.connect(slot)
            row.addWidget(button)
        return row

    def sync_current_document(self):
        path = self.workbench.project_path
        if self.blueprint.text() in {"", self.default_blueprint}:
            self.default_blueprint = str(path) if path else ""
            self.blueprint.setText(self.default_blueprint)
        if path and not self.workbench.dirty:
            if self.status.text().startswith("当前文档有未保存"):
                self.status.clear()
        elif self.worker is None:
            self.status.setText("当前文档有未保存内容。请保存后回放，或选择其他已保存的蓝图。")

    def _browse_blueprint(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择已保存蓝图", "", "Blueprint v2 (*.blueprint_v2.json)")
        if path:
            self.blueprint.setText(path)

    def _browse_directory(self):
        path = QFileDialog.getExistingDirectory(self, "选择帧目录或 AnnotationProject")
        if path:
            self.frames.setText(path)

    def _browse_video(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择录像", "", "MP4 (*.mp4)")
        if path:
            self.frames.setText(path)

    def _browse_variants(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择变体配置", "", "JSON (*.json)")
        if path:
            self.variants.setText(path)

    def generate_variants(self):
        value = self.blueprint.text().strip()
        if not value or not Path(value).is_file():
            self.status.setText("请选择已保存蓝图。")
            return
        path = Path(value).resolve()
        current = self.workbench.project_path
        if current and current.resolve() == path and self.workbench.dirty:
            self.status.setText("当前蓝图有未保存修改，请先保存。")
            return
        health_path = getattr(self.workbench, "_run_health_blueprint", "")
        summary = (getattr(self.workbench, "_run_health_summary", None)
                   if health_path and Path(health_path).resolve() == path else None)
        try:
            config = generate_safe_tuning_variants(path, health_summary=summary)
            if not config["variants"]:
                self.status.setText("蓝图中没有可生成的安全调参候选。")
                return
            output = resolve_runs_root() / f"l2_tuning_{uuid4().hex}" / "variants.json"
            output.parent.mkdir(parents=True)
            output.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self.variants.setText(str(output))
        self.status.setText(f"已生成 {len(config['variants'])} 个候选。点击「开始双跑验证」进行预筛。")

    def start(self):
        if self.worker is not None:
            return
        entered = self.blueprint.text().strip()
        if not entered:
            self.status.setText("请先保存当前蓝图，或选择已保存的蓝图。")
            return
        blueprint = Path(entered).resolve()
        current = self.workbench.project_path
        if current and current.resolve() == blueprint and self.workbench.dirty:
            self.status.setText("当前文档有未保存修改，请先保存再回放。")
            return
        source = self.frames.text().strip()
        if not blueprint.is_file() or not source:
            self.status.setText("请选择已保存的蓝图和录像素材。")
            return
        frames = Path(source).resolve()
        variants = self.variants.text().strip()
        variant_path = Path(variants).resolve() if variants else None
        options = dict(max_steps=self.max_steps.value() or None, start=self.start_index.value(),
                       stop=self.stop_index.value() or None, stride=self.stride.value(),
                       exhaust=self.exhaust.currentData())
        run_spec = (blueprint, frames, variant_path, options)
        runs_root = resolve_runs_root()
        reuse_prepared = run_spec == self._run_spec and self.output.parent == runs_root and any(
            row.get("error_code") == MODEL_RUNTIME_ADMISSION_REQUIRED for row in self.comparison.get("variants", ())
        )
        if not reuse_prepared:
            self.output = runs_root / f"l2_workbench_{uuid4().hex}"
        self._run_spec = run_spec
        self.report = self.comparison = {}
        self.bandit_pool = None
        self.bandit_status.clear()
        self.recognition.clear()
        self.variant_table.clear()
        self._show_frame_preview(None)
        self._run_blueprint = blueprint
        self._run_frames = frames
        self.worker = ReplayWorker(self, blueprint, frames, variant_path, self.output, options,
                                   reuse_prepared=reuse_prepared)
        self.worker.ready.connect(self.show_result)
        self.worker.failed.connect(self.status.setText)
        self.worker.finished.connect(self._finished)
        self.status.setText("正在后台回放…")
        self._refresh_actions()
        self.worker.start()

    def cancel(self):
        if self.worker is not None:
            self.worker.cancellation.set()
            self.status.setText("正在取消，等待运行清理…")

    def _finished(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self._refresh_actions()
        if self.close_pending:
            self.close_pending = False
            self.close()

    def done(self, result):
        if self.worker is not None:
            self.close_pending = True
            self.cancel()
        else:
            super().done(result)

    def closeEvent(self, event):
        if self.worker is not None:
            self.close_pending = True
            self.cancel()
            event.ignore()
        else:
            super().closeEvent(event)

    def hideEvent(self, event):
        self.recognition.setCurrentItem(None)
        self._show_frame_preview(None)
        super().hideEvent(event)

    def show_result(self, replay, comparison):
        self.report, self.comparison = replay, comparison
        cancelled = replay.get("cancelled") or comparison.get("cancelled")
        needs_rm1 = any(row.get("error_code") == MODEL_RUNTIME_ADMISSION_REQUIRED
                        for row in (replay, *comparison.get("variants", ())))
        if cancelled:
            self.status.setText("回放已取消。")
        elif needs_rm1:
            self.status.setText("模型尚未通过运行准入 (RM1)。请选择待审变体或基线，审核对应的已保存蓝图，再开始双跑。")
        else:
            self.status.setText("离线评估已完成。")
        self.summary.setPlainText("\n".join([
            f"{'基线' if comparison else '回放'}结果 {'通过' if replay.get('ok') else '未通过'}",
            f"双跑一致 {'是' if replay.get('repeat_equal') else '否'}",
            f"摘要 {replay.get('repeat_digest', '')}",
            f"读取 {replay.get('frames_consumed', 0)} 帧 · 识别命中 {replay.get('recognition_hits', 0)} 次",
            f"失败节点 {replay.get('first_fault_node', '')}",
            replay.get("error", ""),
            "", "节点访问次数",
            *(f"{node}  {count}" for node, count in replay.get("coverage", {}).items()),
        ]))
        self.timeline.setPlainText("\n".join([
            "小地图轨迹",
            *(f"{row['node_id']}  {row['detail']}" for row in replay.get("minimap_trace", ())),
            "", "干跑动作",
            *(f"{row['node_id']}  {row['action']}  {row['key'] or row['position'] or row['parameters']}"
              for row in replay.get("dry_run_actions", ())),
        ]))
        self.recognition.clear()
        for row in replay.get("detection_history", ()):
            self._add_recognition(row["node_id"], row, row["recorded_frame"])
        for cycle, frame in zip(replay.get("scene_observations", ()), replay.get("scene_recorded_frames", ())):
            for observer, row in cycle.items():
                self._add_recognition(observer, row, frame)
        self.variant_table.clear()
        for row in comparison.get("variants", ()):
            label = "待 RM1 放行" if row["status"] == "rm1_required" else row["status"]
            item = QTreeWidgetItem([row["id"], "通过" if row["ok"] else label,
                                    "是" if row["repeat_equal"] else "否", str(row["frames_consumed"]),
                                    str(row["recognition_hits"]), str(row["dry_run_action_count"]),
                                    row["first_fault_node"],
                                    "通过预筛" if row.get("prescreen_verdict") == "admitted" else "已淘汰",
                                    str(row.get("target_lost", 0)), "—"])
            item.setData(0, Qt.ItemDataRole.UserRole, row)
            rank = comparison["ranking"].index(row["id"]) + 1 if row["id"] in comparison["ranking"] else None
            item.setToolTip(1, row["error"] or (f"离线参考第 {rank} 位" if rank else "双跑不一致，未参与排序"))
            item.setToolTip(7, row.get("prescreen_reason", ""))
            self.variant_table.addTopLevelItem(item)
        if comparison:
            self.refresh_bandit_summary()
        self._refresh_actions()

    def refresh_bandit_summary(self):
        self.bandit_pool = None
        for index in range(self.variant_table.topLevelItemCount()):
            self.variant_table.topLevelItem(index).setText(9, "—")
        try:
            self.bandit_pool = load_l2_bandit_arm_pool(self.output / "comparison_report.json")
            snapshot = get_canonical_application_run_service().strategy_memory_context_snapshot()
            selection = select_next_bandit_arm(self.bandit_pool, snapshot)
        except (OSError, ValueError) as exc:
            self.bandit_status.setText(f"无法推荐试跑 · {exc}")
            self._refresh_actions()
            return None
        for index in range(self.variant_table.topLevelItemCount()):
            item = self.variant_table.topLevelItem(index)
            stats = selection["arms"].get(item.text(0))
            if stats is None:
                continue
            score = "" if stats["ucb_score"] is None else f" · UCB {stats['ucb_score']:.3f}"
            marker = (
                " · 已降级" if stats["optimization_state"] == "demoted" else
                " · 推荐试跑" if stats["selected_reason"] else ""
            )
            if item.text(0) == selection["recommended_winner"]:
                marker += " · 推荐晋升"
            item.setText(9, f"{stats['trials']} 次 · 平均奖励 {stats['mean_reward']:.3f}{score}{marker}")
        if len(self.bandit_pool.arms) == 1:
            self.bandit_status.setText("只有基线通过预筛，当前没有可对照试跑的变体。")
        elif selection["trial"] is None:
            self.bandit_status.setText("通过预筛的蓝图已全部降级。")
        else:
            self.bandit_status.setText(f"下一次试跑建议 · {selection['strategy_id']}")
        self._refresh_actions()
        return selection

    def open_bandit_trial(self):
        selection = self.refresh_bandit_summary()
        if selection is None or len(self.bandit_pool.arms) < 2 or selection["trial"] is None:
            return
        try:
            if not self.workbench.open_bandit_trial_blueprint(selection["trial"]):
                self.bandit_status.setText("请重新打开已验证的蓝图，当前文档未就绪或存在未保存修改。")
                return
        except (OSError, ValueError) as exc:
            self.bandit_status.setText(str(exc))
            return
        self.workbench.status.showMessage(
            f"已挂接 Bandit 试跑 {selection['strategy_id']}。绑定目标后，使用现有「运行」按钮。", 10000)
        self.hide()

    def show_bandit_trial_result(self, bandit, message):
        if self.bandit_pool and self.bandit_pool.l2_report_digest == bandit["l2_report_digest"]:
            self.refresh_bandit_summary()
            self.bandit_status.setText(message + " · " + self.bandit_status.text())

    def export_variant(self):
        selected = self.variant_table.currentItem()
        if selected is None or self.bandit_pool is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "另存为新蓝图", "", "Blueprint v2 (*.blueprint_v2.json)")
        if not path:
            return
        if not path.endswith(".blueprint_v2.json"):
            path += ".blueprint_v2.json"
        try:
            export_winning_bandit_variant(self.bandit_pool, selected.text(0), path)
        except (ValueError, OSError) as exc:
            self.bandit_status.setText(str(exc))
        else:
            self.bandit_status.setText(f"已另存为 {path}")

    def _add_recognition(self, name, row, frame):
        matched = row.get("matched")
        if matched is None:
            return
        detail = str(row.get("reason") or row.get("text") or ("" if matched else "matched=false"))
        item = QTreeWidgetItem([str(frame["source_index"]) if frame else "—", name,
                                "命中" if matched else "未命中", detail])
        item.setData(0, Qt.ItemDataRole.UserRole + 1, (frame, row))
        if matched is False and frame and (
            frame.get("persisted") or frame.get("file_name") or self._run_frames.suffix.casefold() == ".mp4"
        ):
            item.setData(0, Qt.ItemDataRole.UserRole, (frame, name, detail))
        self.recognition.addTopLevelItem(item)

    def _show_frame_preview(self, item, *_):
        self.frame_preview.set_frame(QPixmap())
        frame, row = item.data(0, Qt.ItemDataRole.UserRole + 1) if item is not None else (None, {})
        mp4 = item is not None and self._run_frames.suffix.lower() == ".mp4" and self._run_frames.is_file()
        if not frame or not (mp4 or frame.get("file_name") or frame.get("persisted")):
            self.frame_preview.setText("选择录像帧以预览")
            return
        try:
            if frame.get("persisted"):
                store = AnnotationProjectStore(self._run_frames, read_only=True)
                pixmap = QPixmap()
                pixmap.loadFromData(store.read_frame_bytes(frame["frame_id"], expected_project_hash=frame["project_hash"]))
            elif mp4:
                image = decode_video_preview(self._run_frames, frame["source_index"], pts=frame.get("video_pts"))
                pixels = image.convert("RGB")
                pixmap = QPixmap.fromImage(QImage(pixels.tobytes(), pixels.width, pixels.height,
                                                  pixels.width * 3, QImage.Format.Format_RGB888))
            else:
                pixmap = QPixmap(str(self._run_frames / frame["file_name"]))
        except (OSError, ValueError) as exc:
            self.frame_preview.setText(f"无法读取录像帧\n{exc}")
            return
        if pixmap.isNull():
            self.frame_preview.setText("无法打开录像帧图像")
        else:
            self._draw_recognition_boxes(pixmap, row)
            self.frame_preview.set_frame(pixmap)

    @staticmethod
    def _draw_recognition_boxes(pixmap, row):
        boxes = row.get("boxes") or [hit.get("box") for hit in row.get("instances", ())] or [row.get("box")]
        painter = QPainter(pixmap)
        painter.setPen(QPen(QColor("#b5f7ff"), max(2, round(pixmap.width() / 400))))
        for box in boxes:
            if isinstance(box, dict):
                box = [box[key] for key in ("x", "y", "width", "height")] if "width" in box else None
            if box and len(box) == 4:
                painter.drawRect(QRectF(*box))
        painter.end()

    def _open_frame_preview(self):
        dialog = QDialog(self)
        dialog.setObjectName("l2FramePreviewDialog")
        dialog.setWindowTitle("录像帧预览")
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        view = ReplayFramePreview()
        view.set_frame(self.frame_preview.frame)
        QVBoxLayout(dialog).addWidget(view)
        dialog.resize(1080, 720)
        dialog.show()

    def _rm1_row(self):
        selected = self.variant_table.currentItem()
        rows = (selected.data(0, Qt.ItemDataRole.UserRole),) if selected else (
            self.report, *self.comparison.get("variants", ())
        )
        return next((row for row in rows if row.get("error_code") == MODEL_RUNTIME_ADMISSION_REQUIRED), None)

    def open_model_admission(self):
        row = self._rm1_row()
        if row is None:
            return
        path = Path(row.get("blueprint", self._run_blueprint))
        self.workbench.open_runtime_model_admission(blueprint_path=path)

    def _fault_node(self):
        selected = self.variant_table.currentItem()
        row = selected.data(0, Qt.ItemDataRole.UserRole) if selected else self.report
        return row.get("first_fault_node", "")

    def _refresh_actions(self, *_):
        running = self.worker is not None
        self.start_button.setEnabled(not running)
        self.generate_variants_button.setEnabled(not running)
        self.open_bandit_button.setEnabled(not running and bool(self.comparison))
        self.refresh_bandit_button.setEnabled(not running and bool(self.comparison))
        variant = self.variant_table.currentItem()
        self.export_variant_button.setEnabled(not running and variant is not None and self.bandit_pool is not None
            and any(arm.strategy_id == variant.text(0) for arm in self.bandit_pool.arms))
        self.cancel_button.setEnabled(running)
        self.open_report_button.setEnabled(not running and self.output is not None and self.output.is_dir())
        self.locate_button.setEnabled(not running and bool(self._fault_node()))
        self.rm1_button.setVisible(not running and self._rm1_row() is not None)
        selected = self.recognition.currentItem()
        self.hard_sample_button.setEnabled(not running and selected is not None
                                           and bool(selected.data(0, Qt.ItemDataRole.UserRole)))

    def locate_fault(self):
        node = self._fault_node()
        current = self.workbench.project_path
        if current is None or current.resolve() != self._run_blueprint or not self.workbench._find_node(node):
            self.status.setText("请切换到对应蓝图标签页，再定位这个节点。")
            return
        self.workbench.enter_node_canvas_workspace()
        self.workbench.canvas.select_node(node)
        self.hide()
        self.workbench.activateWindow()

    def open_report(self):
        if self.output is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output)))

    def add_hard_sample(self):
        selected = self.recognition.currentItem()
        data = selected.data(0, Qt.ItemDataRole.UserRole) if selected else None
        if not data or self.worker is not None:
            return
        frame, observer, detail = data
        persisted = bool(frame.get("persisted"))
        source = self._run_frames / frame["file_name"] if frame.get("file_name") else self._run_frames
        if persisted:
            target = self._run_frames
        else:
            current = self.workbench.project_path
            selected_directory = QFileDialog.getExistingDirectory(
                self, "选择目标 AnnotationProject", str(current.parent if current else self._run_frames.parent))
            if not selected_directory:
                return
            target = Path(selected_directory)
        choice = QMessageBox.question(self, "登记困难样本",
                                      f"来源 {source}\n帧号 {frame['source_index']} · {observer}\n"
                                      f"原因 {detail}\n登记到 {target} 并等待审核？",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        if choice != QMessageBox.StandardButton.Yes:
            return
        try:
            store = AnnotationProjectStore(target)
            metadata = {"recorded_frame_index": frame["source_index"]}
            if persisted:
                frame_id, revision = frame["frame_id"], frame["revision"]
                metadata["recording_project_hash"] = frame["project_hash"]
                sample_id = ""
            else:
                project = store.load(verify_frame_files=False)
                metadata["source_path"] = str(source.resolve())
                if frame.get("file_name"):
                    pixels, suffix = source.read_bytes(), source.suffix.lower()
                    sequence_id = "l2.images." + sha256(str(self._run_frames.resolve()).encode()).hexdigest()
                    provenance = {"capture_sequence": {"sequence_id": sequence_id}}
                    metadata["recording_group"] = f"recording:{sequence_id}"
                else:
                    digest = file_hash(source)
                    image = decode_video_preview(source, frame["source_index"], pts=frame.get("video_pts"))
                    buffer = BytesIO()
                    image.save(buffer, format="PNG")
                    pixels, suffix = buffer.getvalue(), ".png"
                    provenance = {"reviewed_video_source": {"video_sha256": digest, "full_scene_reviewed": False}}
                    metadata["recording_group"] = f"video:{digest}"
                provenance["l2_recording_source"] = dict(metadata)
                imported = store.import_detached_frame(
                    pixels, suffix=suffix, source_kind="l2_replay_frame", source_name=source.name,
                    extras=provenance, expected_revision=project.revision)
                frame_id, revision = imported.frame.frame_id, imported.project.revision
                sample_key = json.dumps([frame_id, metadata, observer, detail], sort_keys=True, ensure_ascii=False)
                sample_id = "hard_sample." + sha256(sample_key.encode()).hexdigest()[:32]
            record = store.add_hard_sample(
                frame_id=frame_id, reason="l2_replay_missed_detection", review_status="pending",
                failure_reason=f"{observer}: {detail}", expected_revision=revision,
                metadata=metadata, hard_sample_id=sample_id)
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
        else:
            self.status.setText(f"已登记待审核样本 {record.hard_sample_id}。")
