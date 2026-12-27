from __future__ import annotations

# subblueprint_interface_reference_manager_v0_1
# subblueprint_binding_ux_v0_1
# subblueprint_call_runtime_enabled=False / global_watcher_scheduler_enabled=False

import json
import os
import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from automation_studio.canonical_authoring_contract import (
    validate_blueprint_definition_document,
)
from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Interface,
    BlueprintV2InterfacePort,
    BlueprintV2Project,
    BlueprintV2SubBlueprintRef,
    load_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_parent_instance_authoring import (
    plan_canonical_parent_instance_creation,
    suggest_instance_id,
    suggest_reference_id,
)

from automation_studio.canonical_interface_authoring import (
    CanonicalInterfaceEndpoint,
    enumerate_internal_interface_endpoints,
    make_empty_canonical_interface,
    normalized_canonical_interface_definition,
    validate_canonical_interface_authoring_definition,
)
from automation_studio.subblueprint_contract import (
    SUBBLUEPRINT_BINDING_UX_CONTRACT,
    SUBBLUEPRINT_MANAGER_CONTRACT,
    coerce_subblueprint_binding_map,
    is_supported_subblueprint_json_path,
    strip_blueprint_json_suffix,
)

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _text_item(value: Any = "", *, editable: bool = True) -> QTableWidgetItem:
    item = QTableWidgetItem("" if value is None else str(value))
    if not editable:
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
    return item


def _check_item(value: bool) -> QTableWidgetItem:
    item = QTableWidgetItem()
    item.setFlags((item.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
    item.setCheckState(Qt.Checked if value else Qt.Unchecked)
    return item


def _default_to_text(value: Any) -> str:
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _parse_default(text: str) -> Any:
    raw = str(text or "").strip()
    if not raw:
        return None
    return json.loads(raw)


class SubBlueprintInterfaceManagerDialog(QDialog):
    """Visual editor for the optional Blueprint v2 composition interface."""

    def __init__(self, interface: BlueprintV2Interface, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("contract", SUBBLUEPRINT_MANAGER_CONTRACT)
        self.setWindowTitle("管理当前蓝图接口")
        self.resize(980, 620)

        root = QVBoxLayout(self)
        hint = QLabel(
            "接口只描述子蓝图可接收/返回的数据或资源。名称必须是稳定 ASCII 标识符；"
            "此处不会创建 Runtime 调用栈。"
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.description_edit = QLineEdit(interface.description)
        self.description_edit.setPlaceholderText("接口说明（可选）")
        root.addWidget(self.description_edit)

        self.tabs = QTabWidget()
        self.input_table = self._make_port_table(interface.inputs, is_input=True)
        self.output_table = self._make_port_table(interface.outputs, is_input=False)
        self.tabs.addTab(self._wrap_table(self.input_table, is_input=True), "输入")
        self.tabs.addTab(self._wrap_table(self.output_table, is_input=False), "输出")
        root.addWidget(self.tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("应用接口")
        buttons.accepted.connect(self._accept_checked)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _make_port_table(
        self,
        ports: list[BlueprintV2InterfacePort],
        *,
        is_input: bool,
    ) -> QTableWidget:
        table = QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(["名称", "类型", "层", "必需", "默认值 JSON", "说明"])
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        for port in ports:
            self._append_port_row(table, port, is_input=is_input)
        return table

    def _wrap_table(self, table: QTableWidget, *, is_input: bool) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(table, 1)
        row = QHBoxLayout()
        add_btn = QPushButton("新增输入" if is_input else "新增输出")
        remove_btn = QPushButton("删除选中")
        add_btn.clicked.connect(
            lambda: self._append_port_row(
                table,
                BlueprintV2InterfacePort(
                    name="input_name" if is_input else "output_name",
                    port_type="any",
                    layer="data",
                ),
                is_input=is_input,
            )
        )
        remove_btn.clicked.connect(lambda: self._remove_selected_rows(table))
        row.addWidget(add_btn)
        row.addWidget(remove_btn)
        row.addStretch(1)
        layout.addLayout(row)
        return page

    def _append_port_row(
        self,
        table: QTableWidget,
        port: BlueprintV2InterfacePort,
        *,
        is_input: bool,
    ) -> None:
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, _text_item(port.name))
        table.setItem(row, 1, _text_item(port.port_type or "any"))
        table.setItem(row, 2, _text_item(port.layer or "data"))
        table.setItem(row, 3, _check_item(bool(port.required) if is_input else False))
        table.setItem(row, 4, _text_item(_default_to_text(port.default) if is_input else ""))
        table.setItem(row, 5, _text_item(port.description))
        if not is_input:
            table.item(row, 3).setFlags(table.item(row, 3).flags() & ~Qt.ItemIsEnabled)
            table.item(row, 4).setFlags(table.item(row, 4).flags() & ~Qt.ItemIsEditable)

    def _remove_selected_rows(self, table: QTableWidget) -> None:
        rows = sorted({index.row() for index in table.selectedIndexes()}, reverse=True)
        for row in rows:
            table.removeRow(row)

    def _read_ports(self, table: QTableWidget, *, is_input: bool) -> list[BlueprintV2InterfacePort]:
        result: list[BlueprintV2InterfacePort] = []
        seen: set[str] = set()
        for row in range(table.rowCount()):
            name = str(table.item(row, 0).text() if table.item(row, 0) else "").strip()
            port_type = str(table.item(row, 1).text() if table.item(row, 1) else "").strip()
            layer = str(table.item(row, 2).text() if table.item(row, 2) else "").strip()
            required = bool(table.item(row, 3) and table.item(row, 3).checkState() == Qt.Checked) if is_input else False
            default_text = str(table.item(row, 4).text() if table.item(row, 4) else "") if is_input else ""
            description = str(table.item(row, 5).text() if table.item(row, 5) else "").strip()
            if not _IDENTIFIER_RE.fullmatch(name):
                raise ValueError(f"接口名称无效：{name!r}")
            folded = name.casefold()
            if folded in seen:
                raise ValueError(f"接口名称重复：{name}")
            seen.add(folded)
            if not port_type:
                raise ValueError(f"接口 {name} 缺少类型")
            if layer not in {"data", "resource"}:
                raise ValueError(f"接口 {name} 的层必须是 data 或 resource")
            try:
                default = _parse_default(default_text) if is_input else None
            except json.JSONDecodeError as exc:
                raise ValueError(f"接口 {name} 默认值不是合法 JSON：{exc.msg}") from exc
            result.append(
                BlueprintV2InterfacePort(
                    name=name,
                    port_type=port_type,
                    layer=layer,
                    required=required,
                    default=default,
                    description=description,
                )
            )
        return result

    def result_interface(self) -> BlueprintV2Interface:
        return BlueprintV2Interface(
            inputs=self._read_ports(self.input_table, is_input=True),
            outputs=self._read_ports(self.output_table, is_input=False),
            description=self.description_edit.text().strip(),
        )

    def _accept_checked(self) -> None:
        try:
            self.result_interface()
        except ValueError as exc:
            QMessageBox.warning(self, "接口设置无效", str(exc))
            return
        self.accept()


class CanonicalSubBlueprintInstanceDialog(QDialog):
    """Create one saved canonical child instance in the current parent Blueprint."""

    def __init__(
        self,
        parent_project: BlueprintV2Project,
        *,
        parent_project_path: Path,
        registry: NodeRegistry,
        suggested_position: Position,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.parent_project = parent_project
        self.parent_project_path = Path(parent_project_path).resolve(strict=False)
        self.registry = registry
        self.suggested_position = suggested_position
        self.setWindowTitle("添加 Canonical 子蓝图实例")
        self.resize(760, 360)

        root = QVBoxLayout(self)
        hint = QLabel(
            "选择一个已经保存、已经声明 Canonical Inputs / Outputs 的子蓝图。"
            "本操作只在当前父蓝图中创建相对引用和 pinned instance；随后使用普通端口拖线完成第二阶段连接。"
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        form = QFormLayout()
        child_row = QHBoxLayout()
        self.child_path_edit = QLineEdit()
        browse = QPushButton("选择文件…")
        browse.clicked.connect(self._browse_child)
        child_row.addWidget(self.child_path_edit, 1)
        child_row.addWidget(browse)
        child_wrap = QWidget()
        child_wrap.setLayout(child_row)
        form.addRow("子蓝图文件", child_wrap)

        self.reference_id_edit = QLineEdit()
        self.instance_id_edit = QLineEdit()
        self.display_name_edit = QLineEdit()
        form.addRow("引用 ID", self.reference_id_edit)
        form.addRow("实例 ID", self.instance_id_edit)
        form.addRow("显示名称", self.display_name_edit)
        root.addLayout(form)

        self.preview = QLabel("请选择一个已保存的 child Blueprint。")
        self.preview.setWordWrap(True)
        root.addWidget(self.preview)
        root.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("创建父实例")
        buttons.accepted.connect(self._accept_checked)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.child_path_edit.editingFinished.connect(self._refresh_preview)

    def _browse_child(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "选择已保存的子蓝图",
            str(self.parent_project_path.parent),
            "Blueprint v2 (*.blueprint_v2.json *.json);;所有文件 (*)",
        )
        if selected:
            self.child_path_edit.setText(str(Path(selected).resolve(strict=False)))
            self._refresh_preview()

    def _refresh_preview(self) -> None:
        raw = self.child_path_edit.text().strip()
        if not raw:
            self.preview.setText("请选择一个已保存的 child Blueprint。")
            return
        path = Path(raw).resolve(strict=False)
        if not self.reference_id_edit.text().strip():
            self.reference_id_edit.setText(suggest_reference_id(self.parent_project, path))
        if not self.instance_id_edit.text().strip():
            self.instance_id_edit.setText(
                suggest_instance_id(self.parent_project, self.reference_id_edit.text())
            )
        try:
            plan = self.result_plan()
        except Exception as exc:
            self.preview.setText(f"无法创建：{exc}")
            return
        if not self.display_name_edit.text().strip():
            self.display_name_edit.setText(plan.child_name)
        self.preview.setText(
            f"Saved child: {plan.child_name or plan.child_path.name}\n"
            f"Inputs {len(plan.input_port_ids)} / Outputs {len(plan.output_port_ids)} · "
            f"reference={'new' if plan.reference_created else 'reuse'}:{plan.reference.id} · "
            f"pin={plan.instance.pinned_interface_revision_or_hash[:28]}…"
        )

    def result_plan(self):
        return plan_canonical_parent_instance_creation(
            self.parent_project,
            parent_path=self.parent_project_path,
            child_path=self.child_path_edit.text().strip(),
            registry=self.registry,
            reference_id=self.reference_id_edit.text().strip(),
            instance_id=self.instance_id_edit.text().strip(),
            display_name=self.display_name_edit.text().strip(),
            position=self.suggested_position,
        )

    def _accept_checked(self) -> None:
        try:
            self.result_plan()
        except Exception as exc:
            QMessageBox.warning(self, "无法创建 Canonical 实例", str(exc))
            return
        self.accept()


class SubBlueprintReferenceManagerDialog(QDialog):
    """Visual editor for project-relative child references."""

    def __init__(
        self,
        references: list[BlueprintV2SubBlueprintRef],
        *,
        parent_project_path: Path,
        call_usage: dict[str, int] | None = None,
        registry: NodeRegistry | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("contract", SUBBLUEPRINT_MANAGER_CONTRACT)
        self.setWindowTitle("管理子蓝图引用")
        self.resize(1120, 620)
        self.parent_project_path = Path(parent_project_path).resolve(strict=False)
        self.call_usage = dict(call_usage or {})
        self.registry = registry

        root = QVBoxLayout(self)
        hint = QLabel(
            "引用路径始终保存为父蓝图目录的相对路径。修改引用 ID 时，主窗口会自动迁移调用节点；"
            "删除仍被调用的引用会在应用前再次确认。"
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["启用", "引用 ID", "显示名称", "相对路径", "备注", "调用数", "状态"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        for ref in references:
            self._append_reference(ref)
        root.addWidget(self.table, 1)

        tools = QHBoxLayout()
        add_btn = QPushButton("选择文件并添加")
        remove_btn = QPushButton("删除选中")
        refresh_btn = QPushButton("刷新状态")
        add_btn.clicked.connect(self._choose_and_add)
        remove_btn.clicked.connect(self._remove_selected)
        refresh_btn.clicked.connect(self.refresh_status)
        tools.addWidget(add_btn)
        tools.addWidget(remove_btn)
        tools.addWidget(refresh_btn)
        tools.addStretch(1)
        root.addLayout(tools)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("应用引用")
        buttons.accepted.connect(self._accept_checked)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.refresh_status()

    def _append_reference(self, ref: BlueprintV2SubBlueprintRef) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        enabled = _check_item(ref.enabled)
        id_item = _text_item(ref.id)
        id_item.setData(Qt.UserRole, ref.id)
        self.table.setItem(row, 0, enabled)
        self.table.setItem(row, 1, id_item)
        self.table.setItem(row, 2, _text_item(ref.alias))
        self.table.setItem(row, 3, _text_item(ref.path))
        self.table.setItem(row, 4, _text_item(ref.note))
        self.table.setItem(row, 5, _text_item(self.call_usage.get(ref.id, 0), editable=False))
        self.table.setItem(row, 6, _text_item("", editable=False))

    def _suggest_id(self, child_path: Path) -> str:
        name = strip_blueprint_json_suffix(child_path.name)
        base = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_").lower() or "child_blueprint"
        if base[0].isdigit():
            base = f"child_{base}"
        existing = {
            str(self.table.item(row, 1).text() if self.table.item(row, 1) else "").casefold()
            for row in range(self.table.rowCount())
        }
        candidate = base
        index = 2
        while candidate.casefold() in existing:
            candidate = f"{base}_{index}"
            index += 1
        return candidate

    def _choose_and_add(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "选择子蓝图",
            str(self.parent_project_path.parent),
            "Blueprint v2 (*.blueprint_v2.json *.json);;所有文件 (*)",
        )
        if not selected:
            return
        child_path = Path(selected).resolve(strict=False)
        if child_path == self.parent_project_path:
            QMessageBox.warning(self, "不能引用自身", "当前蓝图不能引用自身。")
            return
        try:
            relative = os.path.relpath(child_path, self.parent_project_path.parent).replace("\\", "/")
        except ValueError:
            QMessageBox.warning(self, "路径不可移植", "父蓝图与子蓝图不在同一磁盘卷。")
            return
        alias = ""
        try:
            child = load_blueprint_v2(child_path)
            if self.registry is not None:
                validate_blueprint_definition_document(child, self.registry, source_path=child_path).require_ok()
            alias = child.name
        except Exception as exc:
            QMessageBox.warning(self, "子蓝图无效", f"无法加载或验证子蓝图：\n{exc}")
            return
        self._append_reference(
            BlueprintV2SubBlueprintRef(
                id=self._suggest_id(child_path),
                path=relative,
                alias=alias,
                enabled=True,
                note="V4.34.6.2.1 reference manager",
            )
        )
        self.refresh_status()

    def _remove_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        self.refresh_status()

    def _row_reference(self, row: int) -> BlueprintV2SubBlueprintRef:
        return BlueprintV2SubBlueprintRef(
            id=str(self.table.item(row, 1).text() if self.table.item(row, 1) else "").strip(),
            path=str(self.table.item(row, 3).text() if self.table.item(row, 3) else "").strip().replace("\\", "/"),
            alias=str(self.table.item(row, 2).text() if self.table.item(row, 2) else "").strip(),
            enabled=bool(self.table.item(row, 0) and self.table.item(row, 0).checkState() == Qt.Checked),
            note=str(self.table.item(row, 4).text() if self.table.item(row, 4) else "").strip(),
        )

    def result_references(self) -> list[BlueprintV2SubBlueprintRef]:
        references = [self._row_reference(row) for row in range(self.table.rowCount())]
        seen: set[str] = set()
        for ref in references:
            if not _IDENTIFIER_RE.fullmatch(ref.id):
                raise ValueError(f"引用 ID 无效：{ref.id!r}")
            folded = ref.id.casefold()
            if folded in seen:
                raise ValueError(f"引用 ID 重复：{ref.id}")
            seen.add(folded)
            if not is_supported_subblueprint_json_path(ref.path):
                raise ValueError(f"引用路径必须以 .json 结尾（推荐 .blueprint_v2.json）：{ref.path}")
            if Path(ref.path).is_absolute():
                raise ValueError(f"引用路径必须是相对路径：{ref.path}")
        return references

    def reference_renames(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 1)
            if item is None:
                continue
            old_id = str(item.data(Qt.UserRole) or "").strip()
            new_id = str(item.text() or "").strip()
            if old_id and new_id and old_id != new_id:
                result[old_id] = new_id
        return result

    def refresh_status(self) -> None:
        for row in range(self.table.rowCount()):
            ref = self._row_reference(row)
            target = (self.parent_project_path.parent / ref.path).resolve(strict=False)
            status = "已禁用" if not ref.enabled else ("有效" if target.exists() else "文件缺失")
            item = self.table.item(row, 6)
            if item is None:
                item = _text_item("", editable=False)
                self.table.setItem(row, 6, item)
            item.setText(status)
            item.setToolTip(str(target))
            call_count = self.call_usage.get(str(self.table.item(row, 1).data(Qt.UserRole) or ref.id), 0)
            self.table.item(row, 5).setText(str(call_count))

    def _accept_checked(self) -> None:
        try:
            self.result_references()
        except ValueError as exc:
            QMessageBox.warning(self, "引用设置无效", str(exc))
            return
        self.accept()


class SubBlueprintBindingDialog(QDialog):
    """Visual child-interface binding editor for one subblueprint.call node."""

    def __init__(
        self,
        child_project: BlueprintV2Project,
        *,
        input_bindings: Any,
        output_bindings: Any,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("contract", SUBBLUEPRINT_BINDING_UX_CONTRACT)
        self.child_project = child_project
        self.setWindowTitle(f"编辑子蓝图绑定 · {child_project.name}")
        self.resize(920, 650)

        current_inputs = coerce_subblueprint_binding_map(input_bindings)
        current_outputs = coerce_subblueprint_binding_map(output_bindings)

        root = QVBoxLayout(self)
        hint = QLabel(
            "左侧是子蓝图声明的接口，最右列填写父蓝图运行上下文中的稳定字段名。"
            "“同名补全”只填空白项；真实调用执行仍关闭。"
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.tabs = QTabWidget()
        self.input_table = self._make_binding_table(child_project.interface.inputs, current_inputs, is_input=True)
        self.output_table = self._make_binding_table(child_project.interface.outputs, current_outputs, is_input=False)
        self.tabs.addTab(self.input_table, "输入绑定")
        self.tabs.addTab(self.output_table, "输出绑定")
        root.addWidget(self.tabs, 1)

        tools = QHBoxLayout()
        fill_btn = QPushButton("同名补全空白项")
        clear_optional_btn = QPushButton("清空当前页")
        fill_btn.clicked.connect(self.fill_same_name)
        clear_optional_btn.clicked.connect(self.clear_current)
        tools.addWidget(fill_btn)
        tools.addWidget(clear_optional_btn)
        tools.addStretch(1)
        root.addLayout(tools)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("应用绑定")
        buttons.accepted.connect(self._accept_checked)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _make_binding_table(self, ports, bindings: dict[str, str], *, is_input: bool) -> QTableWidget:
        table = QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(["子端口", "类型", "层", "约束", "默认值", "父级字段名"])
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        for port in ports:
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, _text_item(port.name, editable=False))
            table.setItem(row, 1, _text_item(port.port_type, editable=False))
            table.setItem(row, 2, _text_item(port.layer, editable=False))
            constraint = "必需" if is_input and port.required and port.default is None else ("可选" if is_input else "输出")
            table.setItem(row, 3, _text_item(constraint, editable=False))
            table.setItem(row, 4, _text_item(_default_to_text(port.default), editable=False))
            table.setItem(row, 5, _text_item(bindings.get(port.name, "")))
        return table

    def fill_same_name(self) -> None:
        for table in (self.input_table, self.output_table):
            for row in range(table.rowCount()):
                local_item = table.item(row, 5)
                if local_item is not None and not local_item.text().strip():
                    local_item.setText(table.item(row, 0).text())

    def clear_current(self) -> None:
        table = self.input_table if self.tabs.currentIndex() == 0 else self.output_table
        for row in range(table.rowCount()):
            table.item(row, 5).setText("")

    def _read_table(self, table: QTableWidget, *, is_input: bool) -> dict[str, str]:
        result: dict[str, str] = {}
        for row in range(table.rowCount()):
            child_name = table.item(row, 0).text()
            local_name = table.item(row, 5).text().strip()
            required = table.item(row, 3).text() == "必需"
            if not local_name:
                if is_input and required:
                    raise ValueError(f"必需输入尚未绑定：{child_name}")
                continue
            if not _IDENTIFIER_RE.fullmatch(local_name):
                raise ValueError(f"父级字段名无效：{local_name!r}")
            result[child_name] = local_name
        return result

    def result_bindings(self) -> tuple[dict[str, str], dict[str, str]]:
        return (
            self._read_table(self.input_table, is_input=True),
            self._read_table(self.output_table, is_input=False),
        )

    def _accept_checked(self) -> None:
        try:
            self.result_bindings()
        except ValueError as exc:
            QMessageBox.warning(self, "绑定设置无效", str(exc))
            return
        self.accept()


__all__ = [
    "CanonicalBlueprintInterfaceManagerDialog",
    "CanonicalSubBlueprintInstanceDialog",
    "SubBlueprintBindingDialog",
    "SubBlueprintInterfaceManagerDialog",
    "SubBlueprintReferenceManagerDialog",
]


class CanonicalBlueprintInterfaceManagerDialog(QDialog):
    """Single-document editor for canonical typed gateways and exact bindings.

    The two tables are the authoring projection of one Inputs gateway and one
    Outputs gateway.  Each row owns one stable typed interface slot and one exact
    internal endpoint binding.  No executable gateway node is created.
    """

    COLUMNS = (
        "接口 ID",
        "显示名",
        "边类型",
        "端口类型",
        "绑定到内部端口",
        "必需",
        "默认值 JSON",
        "说明",
    )

    def __init__(
        self,
        project: BlueprintV2Project,
        registry: NodeRegistry,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("contract", "canonical_blueprint_interface_gateway_authoring_v0_1")
        self.setWindowTitle("管理 Canonical Inputs / Outputs")
        self.resize(1260, 720)
        self._project = project
        self._registry = registry
        self._definition = (
            normalized_canonical_interface_definition(project.blueprint_interface)
            if project.blueprint_interface is not None
            else make_empty_canonical_interface(project)
        )
        self._endpoints = enumerate_internal_interface_endpoints(project, registry)
        self._endpoint_by_key = {
            (item.direction, item.node_id, item.internal_port_id): item
            for item in self._endpoints
        }

        root = QVBoxLayout(self)
        hint = QLabel(
            "Inputs / Outputs 是当前 child Blueprint 的 canonical interface gateway。"
            "每一行都是一个带稳定 ID、类型和精确内部端口绑定的槽位；gateway 不是 Runtime 节点，"
            "也不会创建第二执行路径。"
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        identity_row = QHBoxLayout()
        identity_row.addWidget(QLabel("Interface ID"))
        self.interface_id_edit = QLineEdit(self._definition.interface_id)
        identity_row.addWidget(self.interface_id_edit, 1)
        identity_row.addWidget(QLabel("Definition Document ID"))
        self.definition_document_id_edit = QLineEdit(
            self._definition.definition_document_id
        )
        identity_row.addWidget(self.definition_document_id_edit, 1)
        root.addLayout(identity_row)

        self.description_edit = QLineEdit(self._definition.description)
        self.description_edit.setPlaceholderText("Canonical interface 说明（可选）")
        root.addWidget(self.description_edit)

        self.tabs = QTabWidget()
        self.input_table = self._make_table("input")
        self.output_table = self._make_table("output")
        self.tabs.addTab(self._wrap_table(self.input_table, "input"), "Inputs")
        self.tabs.addTab(self._wrap_table(self.output_table, "output"), "Outputs")
        root.addWidget(self.tabs, 1)

        self.revision_label = QLabel()
        self.revision_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.revision_label)
        self._refresh_revision_preview()

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("应用 Canonical Interface")
        buttons.accepted.connect(self._accept_checked)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _make_table(self, direction: str) -> QTableWidget:
        table = QTableWidget(0, len(self.COLUMNS))
        table.setHorizontalHeaderLabels(list(self.COLUMNS))
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)

        ports = {
            str(item.interface_port_id): item
            for item in self._definition.ports
            if str(item.direction) == direction
        }
        bindings = {
            str(item.interface_port_id): item for item in self._definition.bindings
        }
        for port_id, port in ports.items():
            binding = bindings.get(port_id)
            self._append_row(table, direction, port=port, binding=binding)
        return table

    def _wrap_table(self, table: QTableWidget, direction: str) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(table, 1)
        row = QHBoxLayout()
        add_btn = QPushButton("公开内部输入" if direction == "input" else "公开内部输出")
        remove_btn = QPushButton("删除选中槽位")
        add_btn.clicked.connect(lambda: self._append_row(table, direction))
        remove_btn.clicked.connect(lambda: self._remove_rows(table))
        row.addWidget(add_btn)
        row.addWidget(remove_btn)
        row.addStretch(1)
        layout.addLayout(row)
        return page

    def _endpoint_options(self, direction: str) -> tuple[CanonicalInterfaceEndpoint, ...]:
        return tuple(item for item in self._endpoints if item.direction == direction)

    def _next_default_port_id(self, table: QTableWidget, direction: str) -> str:
        base = "input_name" if direction == "input" else "output_name"
        existing = {
            str(table.item(row, 0).text() if table.item(row, 0) else "").strip().casefold()
            for row in range(table.rowCount())
        }
        candidate = base
        suffix = 2
        while candidate.casefold() in existing:
            candidate = f"{base}_{suffix}"
            suffix += 1
        return candidate

    def _append_row(
        self,
        table: QTableWidget,
        direction: str,
        *,
        port: BlueprintInterfacePort | None = None,
        binding: BlueprintInterfaceBinding | None = None,
    ) -> None:
        options = self._endpoint_options(direction)
        row = table.rowCount()
        table.insertRow(row)
        default_id = self._next_default_port_id(table, direction)
        table.setItem(row, 0, _text_item(port.interface_port_id if port else default_id))
        table.setItem(row, 1, _text_item(port.display_name if port else ""))

        combo = QComboBox()
        selected_index = -1
        binding_key = (
            direction,
            str(binding.internal_node_id),
            str(binding.internal_port_id),
        ) if binding is not None else None
        for option in options:
            combo.addItem(option.display_label, option)
            if binding_key == (direction, option.node_id, option.internal_port_id):
                selected_index = combo.count() - 1
        if binding is not None and selected_index < 0:
            missing = CanonicalInterfaceEndpoint(
                node_id=str(binding.internal_node_id),
                node_title=str(binding.internal_node_id),
                internal_port_id=str(binding.internal_port_id),
                port_label=str(binding.internal_port_id),
                direction=direction,
                edge_kind=str(port.edge_kind if port else "data"),
                port_type=str(port.port_type if port else "any"),
                required=bool(port.required if port else False),
                multiple=bool(port.multiple if port else False),
                authoring_visible=False,
            )
            combo.insertItem(0, f"[缺失] {missing.display_label}", missing)
            selected_index = 0
        if selected_index >= 0:
            combo.setCurrentIndex(selected_index)
        table.setCellWidget(row, 4, combo)

        endpoint = combo.currentData()
        edge_kind = str(port.edge_kind if port else getattr(endpoint, "edge_kind", "data"))
        port_type = str(port.port_type if port else getattr(endpoint, "port_type", "any"))
        table.setItem(row, 2, _text_item(edge_kind, editable=False))
        table.setItem(row, 3, _text_item(port_type, editable=False))
        table.setItem(row, 5, _check_item(bool(port.required) if port and direction == "input" else False))
        table.setItem(
            row,
            6,
            _text_item(
                _default_to_text(port.default) if port and direction == "input" else "",
                editable=direction == "input",
            ),
        )
        table.setItem(row, 7, _text_item(port.description if port else ""))
        if direction == "output":
            table.item(row, 5).setFlags(table.item(row, 5).flags() & ~Qt.ItemIsEnabled)
        combo.currentIndexChanged.connect(
            lambda _index, target=table, target_row=row: self._sync_endpoint_columns(
                target, target_row
            )
        )
        self._sync_endpoint_columns(table, row)
        self._refresh_revision_preview()

    def _sync_endpoint_columns(self, table: QTableWidget, row: int) -> None:
        combo = table.cellWidget(row, 4)
        endpoint = combo.currentData() if isinstance(combo, QComboBox) else None
        if endpoint is None:
            return
        table.setItem(row, 2, _text_item(endpoint.edge_kind, editable=False))
        table.setItem(row, 3, _text_item(endpoint.port_type, editable=False))
        self._refresh_revision_preview()

    def _remove_rows(self, table: QTableWidget) -> None:
        rows = sorted({index.row() for index in table.selectedIndexes()}, reverse=True)
        for row in rows:
            table.removeRow(row)
        self._refresh_revision_preview()

    def _read_table(
        self,
        table: QTableWidget,
        direction: str,
    ) -> tuple[list[BlueprintInterfacePort], list[BlueprintInterfaceBinding]]:
        ports: list[BlueprintInterfacePort] = []
        bindings: list[BlueprintInterfaceBinding] = []
        for row in range(table.rowCount()):
            port_id = str(table.item(row, 0).text() if table.item(row, 0) else "").strip()
            display_name = str(table.item(row, 1).text() if table.item(row, 1) else "").strip()
            combo = table.cellWidget(row, 4)
            endpoint = combo.currentData() if isinstance(combo, QComboBox) else None
            if endpoint is None:
                raise ValueError(f"{direction} {port_id or row}: 必须绑定一个内部端口")
            required = bool(
                direction == "input"
                and table.item(row, 5)
                and table.item(row, 5).checkState() == Qt.Checked
            )
            default_text = str(table.item(row, 6).text() if table.item(row, 6) else "")
            try:
                default = _parse_default(default_text) if direction == "input" else None
            except json.JSONDecodeError as exc:
                raise ValueError(f"接口 {port_id} 默认值不是合法 JSON：{exc.msg}") from exc
            description = str(table.item(row, 7).text() if table.item(row, 7) else "").strip()
            ports.append(
                BlueprintInterfacePort(
                    interface_port_id=port_id,
                    display_name=display_name or endpoint.port_label or port_id,
                    direction=direction,
                    edge_kind=endpoint.edge_kind,
                    port_type=endpoint.port_type,
                    required=required,
                    multiple=bool(endpoint.multiple) if direction == "input" else False,
                    default=default,
                    description=description,
                )
            )
            bindings.append(
                BlueprintInterfaceBinding(
                    interface_port_id=port_id,
                    internal_node_id=endpoint.node_id,
                    internal_port_id=endpoint.internal_port_id,
                )
            )
        return ports, bindings

    def result_definition(self) -> BlueprintInterfaceDefinition:
        input_ports, input_bindings = self._read_table(self.input_table, "input")
        output_ports, output_bindings = self._read_table(self.output_table, "output")
        definition = BlueprintInterfaceDefinition(
            interface_id=self.interface_id_edit.text().strip(),
            definition_document_id=self.definition_document_id_edit.text().strip(),
            revision_or_hash="",
            ports=input_ports + output_ports,
            bindings=input_bindings + output_bindings,
            description=self.description_edit.text().strip(),
        )
        definition = normalized_canonical_interface_definition(definition)
        report = validate_canonical_interface_authoring_definition(
            self._project, definition, self._registry
        )
        if not report.ok:
            raise ValueError("\n".join(issue.format() for issue in report.issues))
        return definition

    def _refresh_revision_preview(self) -> None:
        if not hasattr(self, "revision_label"):
            return
        self.revision_label.setText(
            "应用时将根据完整的 interface identity、typed slots 与 exact bindings "
            "生成确定性的 sha256 revision。"
        )

    def _accept_checked(self) -> None:
        try:
            self.result_definition()
        except ValueError as exc:
            QMessageBox.warning(self, "Canonical interface 无效", str(exc))
            return
        self.accept()
