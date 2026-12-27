from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from automation_studio.project_module_authoring import (
    EDITOR_TARGET_BLUEPRINT,
    EDITOR_TARGET_PROJECT_DIAGNOSTICS,
    EDITOR_TARGET_RESOURCES,
    EDITOR_TARGET_RUNTIME_DEBUG,
    EDITOR_TARGET_WATCHERS,
    MODULE_KIND_COMBAT,
    MODULE_KIND_CONTROL_CONFIG,
    MODULE_KIND_ITEMS,
    MODULE_KIND_MENU,
    MODULE_KIND_MODEL_RESOURCES,
    MODULE_KIND_MOVEMENT,
    MODULE_KIND_OBSERVERS,
    MODULE_KIND_ORCHESTRATOR,
    MODULE_KIND_RECOVERY,
    MODULE_KIND_RUN_RECORDS,
    ProjectModuleDefinition,
    ProjectModuleTargetBinding,
)

PROJECT_MODULE_AUTHORING_DIALOG_CONTRACT = (
    "qt_project_module_authoring_dialog_project_owned_definition_only_v0_1"
)


_KIND_ROWS: tuple[tuple[str, str], ...] = (
    ("总控", MODULE_KIND_ORCHESTRATOR),
    ("移动", MODULE_KIND_MOVEMENT),
    ("战斗", MODULE_KIND_COMBAT),
    ("道具 / 吃药", MODULE_KIND_ITEMS),
    ("菜单", MODULE_KIND_MENU),
    ("恢复 / 脱离卡死", MODULE_KIND_RECOVERY),
    ("观察器配置", MODULE_KIND_OBSERVERS),
    ("控制配置", MODULE_KIND_CONTROL_CONFIG),
    ("模型与资源", MODULE_KIND_MODEL_RESOURCES),
    ("运行记录 / 调试证据", MODULE_KIND_RUN_RECORDS),
)

_TARGET_ROWS: tuple[tuple[str, str], ...] = (
    ("蓝图编辑器", EDITOR_TARGET_BLUEPRINT),
    ("观察器面板", EDITOR_TARGET_WATCHERS),
    ("资源面板", EDITOR_TARGET_RESOURCES),
    ("运行调试面板", EDITOR_TARGET_RUNTIME_DEBUG),
    ("项目诊断面板", EDITOR_TARGET_PROJECT_DIAGNOSTICS),
)

_DEFAULT_EDITOR_LABELS = {value: label for label, value in _TARGET_ROWS}


@dataclass(frozen=True, slots=True)
class ProjectModuleAuthoringDraft:
    module_kind: str
    display_name: str
    description: str
    editor_label: str
    target: ProjectModuleTargetBinding


class ProjectModuleAuthoringDialog(QDialog):
    """Qt editor for one project-owned module definition.

    The dialog returns an editing-domain draft only. It does not save files,
    mutate navigation state, compile Blueprint v2, or touch runtime services.
    """

    def __init__(
        self,
        *,
        definition: ProjectModuleDefinition | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._definition = definition
        self.setObjectName("ProjectModuleAuthoringDialog")
        self.setWindowTitle("新建模块" if definition is None else "编辑模块")
        self.setModal(True)
        self.resize(620, 460)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        scope = QLabel(
            "这些字段属于已保存项目的编辑元数据；不会创建 Runtime 节点、执行顺序或输入权限。",
            self,
        )
        scope.setObjectName("ProjectModuleAuthoringBoundaryLabel")
        scope.setWordWrap(True)
        root.addWidget(scope)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        root.addLayout(form, 1)

        if definition is not None:
            identity = QLineEdit(definition.module_id, self)
            identity.setObjectName("ProjectModuleStableId")
            identity.setReadOnly(True)
            identity.setToolTip("稳定身份不会因重命名、改类型或重新绑定而改变")
            form.addRow("稳定 module_id", identity)

        self.kind_combo = QComboBox(self)
        self.kind_combo.setObjectName("ProjectModuleKindCombo")
        for label, value in _KIND_ROWS:
            self.kind_combo.addItem(label, value)
        form.addRow("模块类型", self.kind_combo)

        self.display_name_edit = QLineEdit(self)
        self.display_name_edit.setObjectName("ProjectModuleDisplayName")
        self.display_name_edit.setMaxLength(120)
        form.addRow("显示名称", self.display_name_edit)

        self.description_edit = QPlainTextEdit(self)
        self.description_edit.setObjectName("ProjectModuleDescription")
        self.description_edit.setMaximumBlockCount(12)
        self.description_edit.setPlaceholderText("说明这个模块负责什么；不会改变执行语义。")
        form.addRow("说明", self.description_edit)

        self.target_combo = QComboBox(self)
        self.target_combo.setObjectName("ProjectModuleEditorTargetCombo")
        for label, value in _TARGET_ROWS:
            self.target_combo.addItem(label, value)
        self.target_combo.currentIndexChanged.connect(self._sync_default_editor_label)
        form.addRow("编辑入口", self.target_combo)

        self.editor_label_edit = QLineEdit(self)
        self.editor_label_edit.setObjectName("ProjectModuleEditorLabel")
        self.editor_label_edit.setMaxLength(120)
        form.addRow("入口标签", self.editor_label_edit)

        self.blueprint_ref_edit = QLineEdit(self)
        self.blueprint_ref_edit.setObjectName("ProjectModuleBlueprintRef")
        self.blueprint_ref_edit.setPlaceholderText("可选，例如 blueprints/movement.json")
        form.addRow("Blueprint 引用", self.blueprint_ref_edit)

        self.resource_ref_edit = QLineEdit(self)
        self.resource_ref_edit.setObjectName("ProjectModuleResourceRef")
        self.resource_ref_edit.setPlaceholderText("可选，例如 resources/control_profile")
        form.addRow("资源引用", self.resource_ref_edit)

        reference_note = QLabel(
            "Blueprint 引用与资源引用只能填写一个；留空表示打开当前项目对应的现有编辑区域。",
            self,
        )
        reference_note.setWordWrap(True)
        reference_note.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        form.addRow("", reference_note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel,
            parent=self,
        )
        buttons.setObjectName("ProjectModuleAuthoringButtons")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._populate(definition)

    def _set_combo_value(self, combo: QComboBox, value: str) -> None:
        index = combo.findData(str(value or ""))
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _populate(self, definition: ProjectModuleDefinition | None) -> None:
        if definition is None:
            self._set_combo_value(self.kind_combo, MODULE_KIND_MOVEMENT)
            self._set_combo_value(self.target_combo, EDITOR_TARGET_BLUEPRINT)
            self.editor_label_edit.setText(_DEFAULT_EDITOR_LABELS[EDITOR_TARGET_BLUEPRINT])
            return
        self._set_combo_value(self.kind_combo, definition.module_kind)
        self.display_name_edit.setText(definition.display_name)
        self.description_edit.setPlainText(definition.description)
        self._set_combo_value(self.target_combo, definition.target.editor_target)
        self.editor_label_edit.setText(definition.editor_label)
        self.blueprint_ref_edit.setText(definition.target.blueprint_ref)
        self.resource_ref_edit.setText(definition.target.resource_ref)

    def _sync_default_editor_label(self) -> None:
        current = self.editor_label_edit.text().strip()
        known_defaults = set(_DEFAULT_EDITOR_LABELS.values())
        if current and current not in known_defaults:
            return
        target = str(self.target_combo.currentData() or "")
        self.editor_label_edit.setText(_DEFAULT_EDITOR_LABELS.get(target, "编辑区域"))

    def draft(self) -> ProjectModuleAuthoringDraft:
        return ProjectModuleAuthoringDraft(
            module_kind=str(self.kind_combo.currentData() or "").strip(),
            display_name=self.display_name_edit.text().strip(),
            description=self.description_edit.toPlainText().strip(),
            editor_label=self.editor_label_edit.text().strip(),
            target=ProjectModuleTargetBinding(
                editor_target=str(self.target_combo.currentData() or "").strip(),
                blueprint_ref=self.blueprint_ref_edit.text().strip(),
                resource_ref=self.resource_ref_edit.text().strip(),
            ),
        )

    def _validate_and_accept(self) -> None:
        draft = self.draft()
        if not draft.display_name:
            QMessageBox.warning(self, "模块定义无效", "显示名称不能为空。")
            self.display_name_edit.setFocus(Qt.OtherFocusReason)
            return
        if not draft.editor_label:
            QMessageBox.warning(self, "模块定义无效", "入口标签不能为空。")
            self.editor_label_edit.setFocus(Qt.OtherFocusReason)
            return
        if draft.target.blueprint_ref and draft.target.resource_ref:
            QMessageBox.warning(
                self,
                "模块定义无效",
                "Blueprint 引用与资源引用不能同时填写。",
            )
            return
        self.accept()


__all__ = [
    "PROJECT_MODULE_AUTHORING_DIALOG_CONTRACT",
    "ProjectModuleAuthoringDraft",
    "ProjectModuleAuthoringDialog",
]
