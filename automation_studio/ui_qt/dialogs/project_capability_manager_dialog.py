from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from automation_studio.blueprint_v2 import BlueprintV2Project
from automation_studio.blueprint_v2.models import (
    ProjectCapabilityExport,
    ProjectCapabilityImport,
)
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.project_capability_composition import validate_project_capability_composition


from automation_studio.project_capability_authoring import (
    derive_current_capability_export,
    derive_instance_capability_import,
)


class ProjectCapabilityManagerDialog(QDialog):
    """Normal Qt authoring surface for ProjectCapability Export / Import.

    The JSON editors expose the exact saved contracts without inventing a second
    model. Guided buttons derive safe records from the current canonical
    interface and canonical child instances.
    """

    def __init__(
        self,
        project: BlueprintV2Project,
        registry: NodeRegistry,
        *,
        project_path: Path | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("管理项目能力导出 / 导入")
        self.resize(1040, 700)
        self._project = deepcopy(project)
        self._registry = registry
        self._project_path = project_path.resolve() if project_path is not None else None

        root = QVBoxLayout(self)
        hint = QLabel(
            "项目能力是 Saved Blueprint v2 的正式 ProjectCapabilityExport / Import。"
            "导出必须绑定当前 Canonical interface；导入必须绑定精确 Canonical 子蓝图实例。"
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        tabs = QTabWidget(self)
        self.export_editor = QPlainTextEdit(self)
        self.import_editor = QPlainTextEdit(self)
        self.export_editor.setPlainText(
            json.dumps([item.to_dict() for item in project.project_capability_exports], ensure_ascii=False, indent=2)
        )
        self.import_editor.setPlainText(
            json.dumps([item.to_dict() for item in project.project_capability_imports], ensure_ascii=False, indent=2)
        )
        tabs.addTab(self._page(self.export_editor, export=True), "能力导出")
        tabs.addTab(self._page(self.import_editor, export=False), "能力导入")
        root.addWidget(tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Save).setText("验证并应用")
        buttons.accepted.connect(self._accept_checked)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _page(self, editor: QPlainTextEdit, *, export: bool) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.addWidget(editor, 1)
        row = QHBoxLayout()
        button = QPushButton("从当前 Canonical interface 新增导出" if export else "从第一个 Canonical 实例新增导入", page)
        button.clicked.connect(self._append_export if export else self._append_import)
        row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        return page

    @staticmethod
    def _read_array(editor: QPlainTextEdit, label: str) -> list[dict[str, Any]]:
        try:
            payload = json.loads(editor.toPlainText() or "[]")
        except json.JSONDecodeError as exc:
            raise ValueError(f"{label} JSON 无效：{exc}") from exc
        if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
            raise ValueError(f"{label} 必须是 JSON object 数组")
        return payload

    def _append_export(self) -> None:
        try:
            payload = self._read_array(self.export_editor, "能力导出")
            record = derive_current_capability_export(
                self._project, capability_id=f"project.capability.{len(payload)+1}"
            )
            payload.append(record.to_dict())
            self.export_editor.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        except ValueError as exc:
            QMessageBox.warning(self, "无法生成能力导出", str(exc))

    def _append_import(self) -> None:
        try:
            if self._project_path is None:
                raise ValueError("父 Blueprint 必须先保存，才能解析项目相对子蓝图定义")
            instances = [item for item in self._project.subblueprint_instances if item.enabled]
            if not instances:
                raise ValueError("当前项目没有已启用的 Canonical 子蓝图实例")
            payload = self._read_array(self.import_editor, "能力导入")
            record = derive_instance_capability_import(
                self._project,
                self._project_path,
                instance_id=instances[0].instance_id,
                import_id=f"import.{instances[0].instance_id}.{len(payload)+1}",
            )
            payload.append(record.to_dict())
            self.import_editor.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        except ValueError as exc:
            QMessageBox.warning(self, "无法生成能力导入", str(exc))

    def result_capabilities(self) -> tuple[list[ProjectCapabilityExport], list[ProjectCapabilityImport]]:
        exports = [ProjectCapabilityExport.from_dict(item) for item in self._read_array(self.export_editor, "能力导出")]
        imports = [ProjectCapabilityImport.from_dict(item) for item in self._read_array(self.import_editor, "能力导入")]
        candidate = deepcopy(self._project)
        candidate.project_capability_exports = exports
        candidate.project_capability_imports = imports
        report = validate_project_capability_composition(
            candidate,
            self._registry,
            source_path=self._project_path,
        )
        if not report.ok:
            raise ValueError("\n".join(issue.format() for issue in report.issues[:20]))
        return exports, imports

    def _accept_checked(self) -> None:
        try:
            self.result_capabilities()
        except (ValueError, TypeError) as exc:
            QMessageBox.warning(self, "项目能力设置无效", str(exc))
            return
        self.accept()
