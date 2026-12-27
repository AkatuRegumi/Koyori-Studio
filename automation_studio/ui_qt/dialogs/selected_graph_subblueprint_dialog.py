from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest,
)


class SelectedGraphSubBlueprintDialog(QDialog):
    """Small explicit-migration dialog for selected graph extraction."""

    def __init__(
        self,
        *,
        selected_count: int,
        suggested_module_id: str = "extracted_module",
        suggested_display_name: str = "封装子蓝图",
        boundary_summary: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SelectedGraphSubBlueprintDialog")
        self.setWindowTitle("将选中节点封装为 Canonical 子蓝图")
        self.setModal(True)
        self.resize(580, 300)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        explanation = QLabel(
            f"将 {int(selected_count)} 个普通 Blueprint v2 节点移动到项目 modules/ 目录中的正式子蓝图。"
            "跨越选择边界的 exec/data/resource 连线会转换成类型化 Canonical 接口；"
            "父画布以一个固定接口的子蓝图实例替换原节点。此操作不会生成专用 Runtime 或第二 Runner。",
            self,
        )
        explanation.setWordWrap(True)
        root.addWidget(explanation)

        if boundary_summary:
            summary_label = QLabel(boundary_summary, self)
            summary_label.setWordWrap(True)
            root.addWidget(summary_label)

        form = QFormLayout()
        root.addLayout(form)

        self.module_id_edit = QLineEdit(str(suggested_module_id or "extracted_module"), self)
        self.module_id_edit.setPlaceholderText("ASCII 稳定 ID，例如 combat_recovery")
        form.addRow("模块 ID", self.module_id_edit)

        self.display_name_edit = QLineEdit(str(suggested_display_name or "封装子蓝图"), self)
        self.display_name_edit.setPlaceholderText("可使用中文名称作为显示名")
        form.addRow("显示名称", self.display_name_edit)

        note = QLabel(
            "注意：封装会在项目 modules/ 目录新建独立子蓝图文件；"
            "在父蓝图执行 Ctrl+Z 仅恢复父蓝图原节点与连线，不会自动删除磁盘上已创建的子蓝图文件。",
            self,
        )
        note.setWordWrap(True)
        root.addWidget(note)

        buttons = QDialogButtonBox(parent=self)
        wrap_button = buttons.addButton("封装", QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Cancel)
        wrap_button.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def request(self) -> SelectedGraphSubBlueprintRequest:
        return SelectedGraphSubBlueprintRequest(
            module_id=self.module_id_edit.text().strip(),
            display_name=self.display_name_edit.text().strip(),
        )


__all__ = ["SelectedGraphSubBlueprintDialog"]
