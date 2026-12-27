from __future__ import annotations

"""Layer 5D Track-assisted Annotation Qt surface.

The UI reviews tracker proposals over the existing Layer 5A/5B annotation
project. Tracker output remains non-authoritative until explicit human review
and one atomic promotion commit.
"""

import argparse
from pathlib import Path
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from automation_studio import APP_NAME
from automation_studio.track_assisted_annotation import (
    TrackAssistedAnnotationSession,
    TrackProposal,
    TrackerParameters,
)
from automation_studio.training_dataset_project import BoundingBox
from .replay_review_workbench import ReplayReviewWorkbenchWindow
from .styles import apply_modern_theme


class TrackAssistedAnnotationWindow(ReplayReviewWorkbenchWindow):
    def __init__(self, project_root: str | Path) -> None:
        self.tracker_session = TrackAssistedAnnotationSession(project_root)
        self._selected_proposal_id = ""
        self._replace_proposal_bbox_mode = False
        super().__init__(project_root)
        self.setWindowTitle(f"{APP_NAME} — 轨迹辅助标注")

    def _build_ui(self) -> None:
        super()._build_ui()
        toolbar = QToolBar("轨迹辅助", self)
        toolbar.setObjectName("TrackerToolbar")
        self.addToolBar(toolbar)

        toolbar.addWidget(QLabel("传播帧数：", self))
        self.propagation_frame_limit = QSpinBox(self)
        self.propagation_frame_limit.setRange(1, 500)
        self.propagation_frame_limit.setValue(30)
        self.propagation_frame_limit.setToolTip(
            "从当前选中关键帧向后传播的最大帧数。"
            "如果目标会在录制段结束前消失或死亡，请设置更短的传播范围。"
        )
        self.propagation_frame_limit.setKeyboardTracking(False)
        toolbar.addWidget(self.propagation_frame_limit)

        propagate = QPushButton("从选中框向后传播 ▶", self)
        propagate.clicked.connect(self._propagate_selected)
        toolbar.addWidget(propagate)
        accept_high = QPushButton("接受高置信度建议", self)
        accept_high.clicked.connect(self._accept_high_confidence)
        toolbar.addWidget(accept_high)
        commit = QPushButton("提交已接受轨迹", self)
        commit.clicked.connect(self._commit_track)
        toolbar.addWidget(commit)
        discard = QPushButton("丢弃当前临时建议", self)
        discard.clicked.connect(self._discard_active_batch)
        toolbar.addWidget(discard)

        dock = QDockWidget("轨迹建议审核", self)
        dock.setObjectName("TrackerProposalDock")
        dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        panel = QWidget(dock)
        layout = QVBoxLayout(panel)
        self.tracker_summary = QLabel("当前没有待审核的轨迹建议", panel)
        self.tracker_summary.setWordWrap(True)
        layout.addWidget(self.tracker_summary)
        self.proposal_list = QListWidget(panel)
        self.proposal_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.proposal_list.setStyleSheet(
            "QListWidget::item:selected { background: #235b83; color: white; border: 2px solid #7dd3fc; }"
        )
        self.proposal_list.setToolTip("单击选择；Ctrl 增减选择；Shift 范围选择；列表获得焦点后 Ctrl+A 全选。当前预览与批量选区独立。")
        self.proposal_list.itemSelectionChanged.connect(self._update_review_summary)
        self.proposal_list.currentItemChanged.connect(self._proposal_selected)
        layout.addWidget(self.proposal_list, 1)
        row = QHBoxLayout()
        accept = QPushButton("接受已选建议", panel)
        self.accept_selected_button = accept
        accept.clicked.connect(self._accept_selected_proposal)
        row.addWidget(accept)
        reject = QPushButton("拒绝已选建议", panel)
        self.reject_selected_button = reject
        reject.clicked.connect(self._reject_selected_proposal)
        row.addWidget(reject)
        layout.addLayout(row)
        clear = QPushButton("清空选择", panel)
        clear.clicked.connect(self.proposal_list.clearSelection)
        layout.addWidget(clear)
        layout.addWidget(QLabel("单击 / Ctrl 多选 / Shift 范围 / Ctrl+A 全选\n纠正标注框仅作用于当前预览项；接受/拒绝仅作用于已选项。", panel))
        correct = QPushButton("纠正建议标注框", panel)
        correct.clicked.connect(self._correct_selected_proposal_bbox)
        layout.addWidget(correct)
        panel.setLayout(layout)
        dock.setWidget(panel)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)

    def _active_proposals_for_frame(self) -> tuple[TrackProposal, ...]:
        batch = self.tracker_session.active_batch
        if batch is None:
            return ()
        frame_id = self.session.current_frame_id
        return tuple(item for item in batch.proposals if item.frame_id == frame_id)

    def _refresh_all(self, *, annotation_base=None) -> None:
        super()._refresh_all(annotation_base=annotation_base)
        if not hasattr(self, "proposal_list"):
            return
        batch = self.tracker_session.active_batch
        batch_id = batch.batch_id if batch is not None else ""
        same_batch = getattr(self, "_displayed_batch_id", "") == batch_id
        selected = self._selected_proposal_ids() if same_batch else ()
        self.proposal_list.blockSignals(True)
        # Update rows in place during navigation. Rebuilding inside currentItemChanged
        # interrupts Qt's Ctrl/Shift selection gesture before it has completed.
        ids = tuple(item.proposal_id for item in batch.proposals) if batch else ()
        existing = tuple(str(self.proposal_list.item(i).data(Qt.UserRole))
                         for i in range(self.proposal_list.count()))
        if ids != existing or not same_batch:
            self.proposal_list.clear()
            if not same_batch:
                self._selected_proposal_id = ""
                self._replace_proposal_bbox_mode = False
            for proposal_id in ids:
                item = QListWidgetItem()
                item.setData(Qt.UserRole, proposal_id)
                self.proposal_list.addItem(item)
        self._displayed_batch_id = batch_id
        self._displayed_batch_hash = batch.batch_hash if batch else ""
        for row, proposal in enumerate(batch.proposals if batch else ()):
            marker = "当前帧" if proposal.frame_id == self.session.current_frame_id else ""
            anomalies = ",".join(proposal.anomaly_codes) or "正常"
            item = self.proposal_list.item(row)
            item.setText(f"{marker} f{proposal.frame_index + 1} | {proposal.confidence:.3f} | "
                         f"{proposal.recommendation} | {proposal.decision} | {anomalies}")
            item.setSelected(proposal.proposal_id in selected)
        self.proposal_list.blockSignals(False)
        self._update_review_summary()

        if self.session.frame_count and self._displayed_image is not None:
            view = self.session.current_view()
            self.canvas.set_annotations(
                view.annotations,
                self._selected_annotation_id,
                self._active_proposals_for_frame(),
                self._selected_proposal_id,
            )

    def _selected_proposal_ids(self) -> tuple[str, ...]:
        return tuple(str(item.data(Qt.UserRole)) for item in self.proposal_list.selectedItems())

    def _update_review_summary(self) -> None:
        batch = self.tracker_session.active_batch
        selected = len(self.proposal_list.selectedItems())
        if batch is None:
            text = "总数 0 | 已选择 0 | 已接受 0 | 已拒绝 0 | 待审核 0。请选择已确认的手工框并传播。"
        else:
            counts = {state: sum(p.decision == state for p in batch.proposals)
                      for state in ("accepted", "rejected", "pending")}
            text = (f"{batch.backend_id} | 总数 {len(batch.proposals)} | 已选择 {selected} | "
                    f"已接受 {counts['accepted']} | 已拒绝 {counts['rejected']} | 待审核 {counts['pending']}\n"
                    f"当前预览与选区独立；上限 {batch.parameters.max_frames} | 停止原因 {batch.stopped_reason or '无'}")
        self.tracker_summary.setText(text)
        self.accept_selected_button.setEnabled(selected > 0)
        self.reject_selected_button.setEnabled(selected > 0)

    def _active_batch_blocks_project_edit(self, action: str) -> bool:
        batch = self.tracker_session.active_batch
        if batch is None:
            return False
        QMessageBox.information(
            self,
            "轨迹辅助标注",
            "当前还有一批尚未提交的轨迹建议。\n\n"
            "这些建议仍是临时数据，还不是 AnnotationProject 真值。"
            "请先“提交已接受轨迹”或“丢弃当前临时建议”，然后再执行："
            f"{action}。",
        )
        return True

    def _set_add_mode(self) -> None:
        if self._active_batch_blocks_project_edit("绘制新的手工关键帧"):
            return
        super()._set_add_mode()

    def _set_replace_mode(self) -> None:
        if self._active_batch_blocks_project_edit("重画已持久化标注"):
            return
        super()._set_replace_mode()

    def _apply_class(self) -> None:
        if self._active_batch_blocks_project_edit("修改已持久化标注类别"):
            return
        super()._apply_class()

    def _delete_selected_annotation(self) -> None:
        if self._active_batch_blocks_project_edit("删除已持久化标注"):
            return
        super()._delete_selected_annotation()

    def _mark_hard_sample(self) -> None:
        if self._active_batch_blocks_project_edit("编辑困难样本队列"):
            return
        super()._mark_hard_sample()

    def _resolve_hard_sample(self) -> None:
        if self._active_batch_blocks_project_edit("editing the hard-sample queue"):
            return
        super()._resolve_hard_sample()

    def _delete_hard_sample(self) -> None:
        if self._active_batch_blocks_project_edit("editing the hard-sample queue"):
            return
        super()._delete_hard_sample()

    def _propagate_selected(self) -> None:
        if self.tracker_session.active_batch is not None:
            self._active_batch_blocks_project_edit("开始新的传播")
            return
        if not self._selected_annotation_id:
            QMessageBox.information(self, "轨迹辅助标注", "请先选择一个已确认的手工标注框。")
            return
        try:
            frame_limit = int(self.propagation_frame_limit.value())
            batch = self.tracker_session.generate_forward(
                self._selected_annotation_id,
                parameters=TrackerParameters(max_frames=frame_limit),
            )
            self._selected_proposal_id = batch.proposals[0].proposal_id if batch.proposals else ""
            self.statusBar().showMessage(
                f"轨迹器生成了 {len(batch.proposals)} 个建议，传播上限 {frame_limit} 帧；"
                f"停止原因={batch.stopped_reason}",
                8000,
            )
            self._refresh_all()
        except Exception as exc:
            self._show_error("轨迹传播失败", exc)

    def _proposal_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        self._selected_proposal_id = str(current.data(Qt.UserRole) or "") if current is not None else ""
        batch = self.tracker_session.active_batch
        if not self._selected_proposal_id or batch is None:
            return
        proposal = next((item for item in batch.proposals if item.proposal_id == self._selected_proposal_id), None)
        if proposal is None:
            return
        if proposal.frame_id != self.session.current_frame_id:
            try:
                self.session.seek_frame(proposal.frame_id)
            except Exception as exc:
                self._show_error("轨迹建议导航失败", exc)
                return
        self._refresh_all()

    def _accept_selected_proposal(self) -> None:
        self._review_selected("accepted")

    def _reject_selected_proposal(self) -> None:
        self._review_selected("rejected")

    def _review_selected(self, decision: str) -> None:
        ids = self._selected_proposal_ids()
        if not ids:
            self.statusBar().showMessage("请先显式选择要审核的轨迹建议。", 5000)
            return
        batch_id, batch_hash = self._displayed_batch_id, self._displayed_batch_hash
        if len(ids) > 1 and QMessageBox.question(
            self, "批量人工审核",
            f"将对已选 {len(ids)} 条建议记录{'接受' if decision == 'accepted' else '拒绝'}。\n"
            "请确认已目视检查这些建议；此操作仅保存建议审核，不提交正式标注。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        try:
            self.tracker_session.set_decisions(
                ids, decision, expected_batch_id=batch_id,
                expected_batch_hash=batch_hash,
            )
            self._refresh_all()
        except Exception as exc:
            self._show_error("审核轨迹建议失败", exc)

    def _accept_high_confidence(self) -> None:
        try:
            self.tracker_session.accept_suggested()
            self._refresh_all()
        except Exception as exc:
            self._show_error("批量接受高置信度建议失败", exc)

    def _correct_selected_proposal_bbox(self) -> None:
        if not self._selected_proposal_id:
            QMessageBox.information(self, "轨迹辅助标注", "请先选择一条轨迹建议。")
            return
        self._replace_proposal_bbox_mode = True
        self.statusBar().showMessage("请重新绘制正确的标注框；纠正后的建议会自动标记为已接受。", 7000)

    def _box_drawn(self, bbox: BoundingBox) -> None:
        if self._replace_proposal_bbox_mode and self._selected_proposal_id:
            try:
                self.tracker_session.set_decision(self._selected_proposal_id, "accepted", bbox=bbox)
                self._replace_proposal_bbox_mode = False
                self._refresh_all()
            except Exception as exc:
                self._show_error("纠正建议标注框失败", exc)
            return
        if self._active_batch_blocks_project_edit("drawing another manual keyframe"):
            return
        super()._box_drawn(bbox)

    def _discard_active_batch(self) -> None:
        batch = self.tracker_session.active_batch
        if batch is None:
            self.statusBar().showMessage("当前没有可丢弃的临时轨迹建议。", 5000)
            return
        if QMessageBox.question(
            self,
            "丢弃当前临时建议",
            "确认丢弃当前这批轨迹建议吗？\n\n"
            "只会删除尚未提交的临时建议；已经提交的标注和轨迹不会改变。",
        ) != QMessageBox.Yes:
            return
        batch_id = self.tracker_session.discard_active_batch()
        self._selected_proposal_id = ""
        self._replace_proposal_bbox_mode = False
        self.statusBar().showMessage(
            f"已丢弃临时轨迹建议 {batch_id}；已持久化的标注没有改变。",
            8000,
        )
        self._refresh_all()

    def _commit_track(self) -> None:
        try:
            project = self.tracker_session.commit_track()
            self.session.reload(preserve_frame_id=self.session.current_frame_id)
            self._selected_proposal_id = ""
            self._selected_annotation_id = ""
            self.statusBar().showMessage(
                f"轨迹已原子提交，项目修订为 {project.revision}。",
                8000,
            )
            self._refresh_all()
        except Exception as exc:
            self._show_error("轨迹提交失败", exc)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5D Track-assisted Annotation")
    parser.add_argument("project_root")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv)
    apply_modern_theme(app)
    window = TrackAssistedAnnotationWindow(args.project_root)
    window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
