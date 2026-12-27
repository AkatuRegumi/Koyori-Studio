from __future__ import annotations

"""Layer 5E YOLO Pre-labeling Qt surface.

The surface loads an explicit Saved Blueprint v2 ModelResource and turns local
YOLO detections into non-authoritative proposals. Only human-reviewed proposals
may cross the AnnotationProject CAS promotion boundary.
"""

import argparse
from pathlib import Path
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from automation_studio import APP_NAME
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.model_prelabeling import (
    ModelPrelabelingSession,
    ModelPrelabelProposal,
    PrelabelParameters,
)
from automation_studio.training_dataset_project import BoundingBox
from .replay_review_workbench import ReplayReviewWorkbenchWindow
from .styles import apply_modern_theme


class YOLOPrelabelingWindow(ReplayReviewWorkbenchWindow):
    def __init__(
        self,
        project_root: str | Path,
        model_blueprint_path: str | Path | None = None,
        model_resource_id: str = "",
    ) -> None:
        self.model_session: ModelPrelabelingSession | None = None
        self._model_blueprint_path = Path(model_blueprint_path).expanduser().resolve(strict=False) if model_blueprint_path else None
        self._initial_model_resource_id = str(model_resource_id or "").strip()
        self._selected_model_proposal_id = ""
        self._replace_model_proposal_bbox_mode = False
        super().__init__(project_root)
        self.setWindowTitle("コヨリ · YOLO 模型预标注")
        if self._model_blueprint_path is not None:
            self._load_model_blueprint(self._model_blueprint_path, preferred_id=self._initial_model_resource_id)

    def _build_ui(self) -> None:
        super()._build_ui()
        toolbar = QToolBar("YOLO 模型预标注", self)
        toolbar.setObjectName("YOLOPrelabelToolbar")
        self.addToolBar(toolbar)

        load_model = QPushButton("加载模型资源蓝图…", self)
        load_model.setToolTip("选择包含已保存 ModelResource 的蓝图文件，用于离线生成预标注候选框。")
        load_model.clicked.connect(self._choose_model_blueprint)
        toolbar.addWidget(load_model)
        self.model_combo = QComboBox(self)
        self.model_combo.setMinimumWidth(260)
        self.model_combo.setToolTip("在当前蓝图中选择用于预标注的模型资源。")
        self.model_combo.currentIndexChanged.connect(self._model_resource_changed)
        toolbar.addWidget(self.model_combo)

        prelabel_current = QPushButton("预标注当前帧", self)
        prelabel_current.setToolTip("仅对当前画面运行模型推理，生成待审核的候选检测框。")
        prelabel_current.clicked.connect(self._prelabel_current_frame)
        toolbar.addWidget(prelabel_current)
        prelabel_all = QPushButton("预标注全部帧", self)
        prelabel_all.setToolTip("批量对数据集中全部图片生成待审核候选框（不会直接覆盖正式标注）。")
        prelabel_all.clicked.connect(self._prelabel_all_frames)
        toolbar.addWidget(prelabel_all)
        accept_high = QPushButton("采纳高置信度候选", self)
        accept_high.setToolTip("一键将高于置信度阈值的模型候选标记为“已采纳”，仍需点击“提交已审核候选”后才落盘。")
        accept_high.clicked.connect(self._accept_high_confidence)
        toolbar.addWidget(accept_high)
        commit = QPushButton("提交已审核候选", self)
        commit.setToolTip("将已采纳并校对过的候选框正式写入数据集标注文件。")
        commit.clicked.connect(self._commit_reviewed)
        toolbar.addWidget(commit)

        dock = QDockWidget("模型候选审核", self)
        dock.setObjectName("ModelProposalDock")
        dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        panel = QWidget(dock)
        layout = QVBoxLayout(panel)
        self.model_summary = QLabel("请先加载包含 ModelResource 的已保存蓝图再开始预标注。", panel)
        self.model_summary.setWordWrap(True)
        layout.addWidget(self.model_summary)
        self.model_proposal_list = QListWidget(panel)
        self.model_proposal_list.currentItemChanged.connect(self._model_proposal_selected)
        layout.addWidget(self.model_proposal_list, 1)
        row = QHBoxLayout()
        accept = QPushButton("采纳", panel)
        accept.setToolTip("采纳当前选中的模型候选框。")
        accept.clicked.connect(self._accept_selected_model_proposal)
        row.addWidget(accept)
        reject = QPushButton("拒绝", panel)
        reject.setToolTip("拒绝当前选中的误检候选框。")
        reject.clicked.connect(self._reject_selected_model_proposal)
        row.addWidget(reject)
        layout.addLayout(row)
        correct = QPushButton("框选修正候选框", panel)
        correct.setToolTip("在画布上重新拉框以修正当前选中候选的位置与尺寸。")
        correct.clicked.connect(self._correct_selected_model_proposal_bbox)
        layout.addWidget(correct)
        apply_class = QPushButton("将当前类别应用到候选", panel)
        apply_class.setToolTip("把左侧当前选中的标注类别改写到这条候选框上。")
        apply_class.clicked.connect(self._apply_selected_class_to_proposal)
        layout.addWidget(apply_class)
        panel.setLayout(layout)
        dock.setWidget(panel)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)

    def _choose_model_blueprint(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "加载模型资源蓝图",
            str(Path.cwd()),
            "Blueprint v2 (*.json *.blueprint_v2.json);;JSON (*.json);;所有文件 (*)",
        )
        if path:
            self._load_model_blueprint(Path(path))

    def _load_model_blueprint(self, path: Path, *, preferred_id: str = "") -> None:
        try:
            project = load_blueprint_v2(path)
            resources = [item for item in project.resources if item.resource_type == "model_resource"]
            if not resources:
                raise ValueError("Saved Blueprint contains no model_resource resources")
            self._model_blueprint_path = path.resolve(strict=False)
            self.model_combo.blockSignals(True)
            self.model_combo.clear()
            for resource in resources:
                rid = str(resource.value.get("model_resource_id", "") or "").strip()
                if rid:
                    self.model_combo.addItem(f"{rid} — {resource.name or resource.id}", rid)
            if self.model_combo.count() == 0:
                raise ValueError("Saved Blueprint has no valid model_resource_id")
            if preferred_id:
                index = self.model_combo.findData(preferred_id)
                if index >= 0:
                    self.model_combo.setCurrentIndex(index)
            self.model_combo.blockSignals(False)
            self._model_resource_changed(self.model_combo.currentIndex())
        except Exception as exc:
            self.model_combo.blockSignals(False)
            self._show_error("ModelResource load failed", exc)

    def _model_resource_changed(self, _index: int) -> None:
        if self._model_blueprint_path is None:
            return
        resource_id = str(self.model_combo.currentData() or "").strip()
        if not resource_id:
            return
        try:
            self.model_session = ModelPrelabelingSession(
                self.session.store.root,
                self._model_blueprint_path,
                resource_id,
            )
            model = self.model_session._model()
            self.model_summary.setText(
                f"{model.model_resource_id} | revision={model.resource_revision} | {model.approval_status} | "
                f"backend={model.backend_id} | hash={model.artifact_sha256[:12]}…"
            )
            self._selected_model_proposal_id = ""
            self._refresh_all()
        except Exception as exc:
            self.model_session = None
            self._show_error("ModelResource resolve failed", exc)

    def _active_model_proposals_for_frame(self) -> tuple[ModelPrelabelProposal, ...]:
        session = self.model_session
        if session is None or session.active_batch is None:
            return ()
        frame_id = self.session.current_frame_id
        return tuple(item for item in session.active_batch.proposals if item.frame_id == frame_id)

    def _refresh_all(self, *, annotation_base=None) -> None:
        super()._refresh_all(annotation_base=annotation_base)
        if not hasattr(self, "model_proposal_list"):
            return
        session = self.model_session
        batch = session.active_batch if session is not None else None
        self.model_proposal_list.blockSignals(True)
        self.model_proposal_list.clear()
        if batch is None:
            if session is None:
                self.model_summary.setText("请先加载包含 ModelResource 的已保存蓝图再开始预标注。")
            else:
                try:
                    model = session._model()
                    self.model_summary.setText(
                        f"{model.model_resource_id} | 版本={model.resource_revision} | {model.approval_status} | "
                        f"后端={model.backend_id} | 暂无待审候选批次"
                    )
                except Exception:
                    pass
        else:
            accepted = sum(1 for item in batch.proposals if item.decision == "accepted")
            rejected = sum(1 for item in batch.proposals if item.decision == "rejected")
            corrected = sum(1 for item in batch.proposals if item.corrected)
            self.model_summary.setText(
                f"{batch.model_resource_id} | {batch.backend_id} | proposals={len(batch.proposals)} | "
                f"accepted={accepted} | rejected={rejected} | corrected={corrected} | "
                f"unmapped={batch.unmapped_detection_count}"
            )
            selected_row = -1
            for row, proposal in enumerate(batch.proposals):
                marker = "●" if proposal.frame_id == self.session.current_frame_id else "○"
                corrected_flag = "corrected" if proposal.corrected else "raw"
                item = QListWidgetItem(
                    f"{marker} f{proposal.frame_index + 1} | {proposal.confidence:.3f} | "
                    f"{proposal.model_label or proposal.model_class_id}→class:{proposal.class_id} | "
                    f"{proposal.recommendation} | {proposal.decision} | {corrected_flag}"
                )
                item.setData(Qt.UserRole, proposal.proposal_id)
                self.model_proposal_list.addItem(item)
                if proposal.proposal_id == self._selected_model_proposal_id:
                    selected_row = row
            if selected_row >= 0:
                self.model_proposal_list.setCurrentRow(selected_row)
        self.model_proposal_list.blockSignals(False)

        if self.session.frame_count and self._displayed_image is not None:
            view = self.session.current_view()
            self.canvas.set_annotations(
                view.annotations,
                self._selected_annotation_id,
                self._active_model_proposals_for_frame(),
                self._selected_model_proposal_id,
            )

    def _require_model_session(self) -> ModelPrelabelingSession | None:
        if self.model_session is None:
            QMessageBox.information(self, "YOLO Pre-labeling", "Load a ModelResource Blueprint first.")
            return None
        return self.model_session

    def _prelabel_current_frame(self) -> None:
        session = self._require_model_session()
        if session is None:
            return
        try:
            batch = session.generate(frame_ids=[self.session.current_frame_id], parameters=PrelabelParameters(max_frames=1))
            self._selected_model_proposal_id = batch.proposals[0].proposal_id if batch.proposals else ""
            self.statusBar().showMessage(f"Model generated {len(batch.proposals)} proposal(s) for current frame.", 8000)
            self._refresh_all()
        except Exception as exc:
            self._show_error("YOLO pre-label failed", exc)

    def _prelabel_all_frames(self) -> None:
        session = self._require_model_session()
        if session is None:
            return
        try:
            batch = session.generate(parameters=PrelabelParameters(max_frames=max(1, self.session.frame_count)))
            self._selected_model_proposal_id = batch.proposals[0].proposal_id if batch.proposals else ""
            self.statusBar().showMessage(
                f"Model generated {len(batch.proposals)} proposal(s) across {batch.frame_count} frames.",
                8000,
            )
            self._refresh_all()
        except Exception as exc:
            self._show_error("YOLO pre-label failed", exc)

    def _model_proposal_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        self._selected_model_proposal_id = str(current.data(Qt.UserRole) or "") if current is not None else ""
        session = self.model_session
        batch = session.active_batch if session is not None else None
        if not self._selected_model_proposal_id or batch is None:
            return
        proposal = next((item for item in batch.proposals if item.proposal_id == self._selected_model_proposal_id), None)
        if proposal is None:
            return
        if proposal.frame_id != self.session.current_frame_id:
            try:
                self.session.seek_frame(proposal.frame_id)
            except Exception as exc:
                self._show_error("Proposal navigation failed", exc)
                return
        self._refresh_all()

    def _accept_selected_model_proposal(self) -> None:
        if not self._selected_model_proposal_id or self.model_session is None:
            return
        try:
            self.model_session.set_decision(self._selected_model_proposal_id, "accepted")
            self._refresh_all()
        except Exception as exc:
            self._show_error("Proposal accept failed", exc)

    def _reject_selected_model_proposal(self) -> None:
        if not self._selected_model_proposal_id or self.model_session is None:
            return
        try:
            self.model_session.set_decision(self._selected_model_proposal_id, "rejected")
            self._refresh_all()
        except Exception as exc:
            self._show_error("Proposal reject failed", exc)

    def _accept_high_confidence(self) -> None:
        session = self._require_model_session()
        if session is None:
            return
        try:
            session.accept_suggested()
            self._refresh_all()
        except Exception as exc:
            self._show_error("High-confidence proposal review failed", exc)

    def _correct_selected_model_proposal_bbox(self) -> None:
        if not self._selected_model_proposal_id:
            QMessageBox.information(self, "YOLO Pre-labeling", "Select a model proposal first.")
            return
        self._replace_model_proposal_bbox_mode = True
        self.statusBar().showMessage("Draw a corrected bbox. The corrected proposal will be marked accepted.", 7000)

    def _apply_selected_class_to_proposal(self) -> None:
        if not self._selected_model_proposal_id or self.model_session is None:
            return
        class_id = self.class_combo.currentData()
        if class_id is None:
            return
        try:
            self.model_session.set_decision(self._selected_model_proposal_id, "accepted", class_id=int(class_id))
            self._refresh_all()
        except Exception as exc:
            self._show_error("Proposal class correction failed", exc)

    def _box_drawn(self, bbox: BoundingBox) -> None:
        if self._replace_model_proposal_bbox_mode and self._selected_model_proposal_id and self.model_session is not None:
            try:
                self.model_session.set_decision(self._selected_model_proposal_id, "accepted", bbox=bbox)
                self._replace_model_proposal_bbox_mode = False
                self._refresh_all()
            except Exception as exc:
                self._show_error("Proposal bbox correction failed", exc)
            return
        super()._box_drawn(bbox)

    def _commit_reviewed(self) -> None:
        session = self._require_model_session()
        if session is None:
            return
        try:
            project = session.commit_reviewed()
            self.session.reload(preserve_frame_id=self.session.current_frame_id)
            self._selected_model_proposal_id = ""
            self._selected_annotation_id = ""
            self.statusBar().showMessage(
                f"Reviewed model proposals committed atomically at project revision {project.revision}.",
                8000,
            )
            self._refresh_all()
        except Exception as exc:
            self._show_error("Model proposal commit failed", exc)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5E YOLO Pre-labeling")
    parser.add_argument("project_root")
    parser.add_argument("model_blueprint", nargs="?", default="")
    parser.add_argument("--model-resource-id", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv)
    apply_modern_theme(app)
    window = YOLOPrelabelingWindow(
        args.project_root,
        args.model_blueprint or None,
        args.model_resource_id,
    )
    window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
