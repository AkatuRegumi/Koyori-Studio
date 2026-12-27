"""Home review of the existing external Blueprint proposal queue."""
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from automation_studio.ui_qt.widgets.blueprint_patch_review import show_blueprint_patch_diff


_KIND_LABELS = {"new_blueprint": "新蓝图", "patch_ops": "蓝图补丁", "outline_stage_fill": "阶段填充"}


class HomeBlueprintProposalsDialog(QDialog):
    def __init__(self, store, launch_blueprint_studio, parent=None):
        super().__init__(parent)
        self.store = store
        self.launch_blueprint_studio = launch_blueprint_studio
        self.setWindowTitle("待审蓝图与补丁")
        self.resize(740, 550)
        layout = QVBoxLayout(self)
        self.proposals = QListWidget()
        self.proposals.currentItemChanged.connect(self._selection_changed)
        layout.addWidget(self.proposals, 2)
        self.summary = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.summary, 3)
        actions = QHBoxLayout()
        self.review_button = QPushButton("查看差异…")
        self.review_button.clicked.connect(self._review)
        self.handoff_button = QPushButton("在 Blueprint Studio 打开审阅")
        self.handoff_button.clicked.connect(self._handoff)
        self.reject_button = QPushButton("拒绝提案")
        self.reject_button.clicked.connect(self._reject)
        refresh_button = QPushButton("刷新")
        refresh_button.clicked.connect(self.refresh)
        for button in (self.review_button, self.handoff_button, self.reject_button, refresh_button):
            actions.addWidget(button)
        layout.addLayout(actions)
        self.saved_actions = saved_actions = QDialogButtonBox()
        for label, callback in (
            ("打开所在位置", self._open_saved_folder),
            ("在 Blueprint Studio 打开", self._open_saved_blueprint),
            ("复制路径", self._copy_saved_path),
        ):
            saved_actions.addButton(label, QDialogButtonBox.ActionRole).clicked.connect(callback)
        saved_actions.hide()
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addWidget(saved_actions)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.refresh()

    def refresh(self):
        self.proposals.clear()
        self.records = {row["proposal_id"]: row for row in self.store.list_pending()}
        for proposal_id, record in self.records.items():
            kind = _KIND_LABELS[record.get("proposal_kind", "patch_ops")]
            title = record["title"] or Path(record["blueprint_path"]).name
            item = QListWidgetItem(f"{kind} · {title} · {record['source']}")
            item.setData(Qt.UserRole, proposal_id)
            self.proposals.addItem(item)
        self.proposals.setCurrentRow(0)
        self._selection_changed(self.proposals.currentItem())

    def _record(self):
        item = self.proposals.currentItem()
        return self.records[item.data(Qt.UserRole)] if item is not None else None

    def _selection_changed(self, item):
        record = self.records[item.data(Qt.UserRole)] if item is not None else None
        is_new = record is not None and record.get("proposal_kind") == "new_blueprint"
        self.review_button.setText("审阅新蓝图…" if is_new else "查看差异…")
        self.review_button.setEnabled(record is not None)
        self.handoff_button.setEnabled(record is not None and not is_new)
        self.reject_button.setEnabled(record is not None)
        if record is None:
            self.summary.setPlainText("暂无待审提案")
            return
        lines = [record["title"], f"来源 {record['source']}", record["reason"],
                 f"目标 {record['blueprint_path']}", *record["diff"]["summary_lines"]]
        if not is_new:
            lines.append("在 Blueprint Studio 审阅并应用到当前文档。")
        elif assets := record.get("composition_assets"):
            lines.extend((f"随蓝图保存 {len(assets)} 项依赖", *assets))
        self.summary.setPlainText("\n".join(lines))

    def _review(self):
        record = self._record()
        is_new = record.get("proposal_kind") == "new_blueprint"
        show_blueprint_patch_diff(
            self, record,
            apply=(lambda: self._resolve(record, "applied")) if is_new else None,
            reject=lambda: self._resolve(record, "rejected"),
        )

    def _reject(self):
        self._resolve(self._record(), "rejected")

    def _resolve(self, record, status):
        try:
            self.store.mark_status(
                record["proposal_id"], status, reviewed_path=record["blueprint_path"],
            )
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法更新提案", str(exc))
            return False
        if status == "applied":
            self.saved_path = Path(record["blueprint_path"])
            self.status.setText(f"已保存蓝图 · {self.saved_path}\n实跑取得效果验证后，可在能力库审阅该 Run。")
            self.saved_actions.show()
        else:
            self.status.setText("已拒绝提案")
            self.saved_actions.hide()
        self.refresh()
        return True

    def _launch(self, path):
        try:
            self.launch_blueprint_studio(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法打开 Blueprint Studio", str(exc))

    def _handoff(self):
        self._launch(Path(self._record()["blueprint_path"]))

    def _open_saved_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.saved_path.parent)))

    def _open_saved_blueprint(self):
        self._launch(self.saved_path)

    def _copy_saved_path(self):
        QApplication.clipboard().setText(str(self.saved_path))
