"""Project run repair evidence and queue the existing manual review."""
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from automation_studio.recognition_repair import LIVE_RECHECK_REQUIRED, analyze_recognition_repair, queue_recognition_repair
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text
from automation_studio.ui_qt.single_flight_read import SingleFlightRead
from automation_studio.ui_qt.widgets.blueprint_patch_review import show_blueprint_patch_diff


class RecognitionRepairActions(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.run = None
        self.store = None
        self.busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        actions = QHBoxLayout()
        self.analyze = QPushButton("生成修订建议")
        self.analyze.clicked.connect(self._analyze)
        self.options = QComboBox()
        self.options.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.options.setMinimumContentsLength(12)
        self.options.currentIndexChanged.connect(self._selection_changed)
        self.propose = QPushButton("提交待审补丁")
        self.propose.clicked.connect(self._queue)
        actions.addWidget(self.analyze)
        actions.addWidget(self.options, 1)
        actions.addWidget(self.propose)
        layout.addLayout(actions)
        recording = QHBoxLayout()
        self.frames = QLineEdit(placeholderText="可选 L2 录像或帧目录")
        browse = QToolButton(text="选择…")
        menu = QMenu(browse)
        menu.addAction("MP4 录像", self._choose_video)
        menu.addAction("帧目录或 AnnotationProject", self._choose_directory)
        browse.setMenu(menu)
        browse.setPopupMode(QToolButton.InstantPopup)
        recording.addWidget(self.frames, 1)
        recording.addWidget(browse)
        layout.addLayout(recording)
        self.description = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        layout.addWidget(self.description)
        self.job = SingleFlightRead(self)
        self.job.ready.connect(self._queued)
        self.job.failed.connect(self._failed)
        self.hide()

    def set_run(self, run, store):
        if self.run == run and self.store is store:
            return
        self.run, self.store = run, store
        self.options.clear()
        self.description.clear()
        self.frames.clear()
        self._selection_changed()
        self.setVisible(bool(run and (run.get("failure_provenance") or
                                     (run.get("recognition_health") or {}).get("anomalies"))))

    def _choose_video(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择离线录像", "", "MP4 (*.mp4)")
        if path:
            self.frames.setText(path)

    def _choose_directory(self):
        path = QFileDialog.getExistingDirectory(self, "选择离线帧目录或 AnnotationProject")
        if path:
            self.frames.setText(path)

    def _analyze(self):
        diagnosis = analyze_recognition_repair(self.run)
        self.options.clear()
        for row in diagnosis["suggestions"]:
            node = row["evidence"]["node_id"]
            self.options.addItem(f"{node} · {row['message'].split('。', 1)[0]}", row)
        if not self.options.count():
            self.description.setText("当前证据没有可用的模板或 OCR 修订建议。")

    def _selection_changed(self):
        row = self.options.currentData()
        self.analyze.setEnabled(not self.busy)
        self.propose.setEnabled(bool(self.store and not self.busy and row and
                                     row["kind"] in {"adjust_threshold", "restrict_search", "extend_wait"}))
        if row:
            evidence = row["evidence"]
            scores = " · ".join(f"{label} {evidence[key]:g}" for key, label in (
                ("score", "得分"), ("threshold", "阈值"), ("score_margin", "分差"),
                ("ambiguous_candidate_count", "候选数"),
            ) if key in evidence)
            change = f"建议阈值 {row['value']:.3f}" if row["kind"] == "adjust_threshold" else ""
            self.description.setText("\n".join(filter(None, (
                row["message"], " · ".join(filter(None, (scores, change))) or evidence.get("detail"),
                f"Run {evidence['run_id']} · {evidence['node_id']} · {evidence['sample_ref']}",
                LIVE_RECHECK_REQUIRED,
            ))))

    def _queue(self):
        self.busy = self.job.request(partial(
            queue_recognition_repair, self.run, self.options.currentData(), self.store,
            frames=self.frames.text().strip() or None,
        ))
        self._selection_changed()
        self.description.setText("正在校验候选补丁及选定的 L2 素材…")

    def _queued(self, record):
        self.busy = False
        self._selection_changed()
        self.description.setText(f"已进入待审队列 · {record['proposal_id']}")
        show_blueprint_patch_diff(self, record)

    def _failed(self, error):
        self.busy = False
        self._selection_changed()
        message = {
            "REPAIR_EDITABLE_SOURCE_REQUIRED": "请从已保存、可编辑的源蓝图重新运行。",
            "REPAIR_SOURCE_SHA_MISMATCH": "现有源蓝图与本次运行的文件哈希不同，请复核新版本。",
            "REPAIR_MANUAL_EDIT_REQUIRED": "此建议需在蓝图中手动修订。",
            "REPAIR_L2_THUMBNAIL_NOT_RECORDING": "黑匣子缩略图无法用于 L2 回放，请选择独立录制素材。",
        }.get(str(error), bounded_failure_summary_text(str(error)))
        self.description.setText(f"补丁未入队 · {message}")
