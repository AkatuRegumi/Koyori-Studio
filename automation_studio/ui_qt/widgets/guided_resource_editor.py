from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any, Mapping, Sequence
from uuid import uuid4

from automation_studio.nodes.param_validation import explicit_float_param, explicit_int_param

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSaveFile, QIODevice, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGraphicsScene,
    QHBoxLayout,
    QGroupBox,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
from automation_studio.formal_resource_authoring import (
    FormalResourceTypeDescriptor,
    ResourceFieldContract,
    ResourceValidationIssue,
    compatible_resources,
    descriptor_for_resource_type,
    get_path,
    initialize_resource_identity,
    load_local_yolo_model,
    local_yolo_model_blueprints,
    set_path,
    validate_formal_resource_candidate,
    validate_formal_resource_identity_stability,
)
from automation_studio.game_control_profile import (
    GameControlProfile, MOUSE_BUTTON_BINDINGS, MOUSE_WHEEL_BINDINGS, SemanticControlAction,
    default_wasd_game_control_profile,
)
from automation_studio.ui_qt.widgets.image_pixel_view import ImagePixelView
from automation_studio.ui_qt.widgets.key_capture import KeyCaptureDialog
from automation_studio.weighted_action_pool import SPATIAL_DISTANCE_FIELDS, TIME_FIELDS, is_single_press, parse_spatial_condition


_TEMPLATE_MATCH_MODE_LABELS = {
    "sqdiff_normed": "标准整块像素",
    "outlined_text_ccoeff": "镂空描边文字抗背景",
    "ccoeff_normed": "结构相关 · 忽略整体亮度偏移",
}
_SCENE_ENTITY_THRESHOLD_HINT = "此场景单位的模板试测和运行都使用这里的阈值。模板图资源自己的阈值用于其它识别节点。"


class WeightedActionPoolTable(QWidget):
    def __init__(self, resources: Sequence[BlueprintV2Resource]):
        super().__init__()
        semantic_actions = set()
        for resource in compatible_resources(resources, "game_control_profile"):
            try:
                profile = GameControlProfile.from_dict(resource.value)
            except ValueError:
                continue  # Invalid profiles cannot supply authoring choices.
            semantic_actions.update(
                binding.semantic_action.value for binding in profile.bindings if is_single_press(binding)
            )
        self._semantic_actions = sorted(semantic_actions)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(
            ("启用", "名称", "按键", "语义动作", "权重", "冷却(ms)", "按住(ms)", "等待(ms)", "空间条件")
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().hide()
        for column, width in enumerate((48, 125, 68, 145, 65, 76, 76, 76, 90)):
            self.table.setColumnWidth(column, width)
        self.table.setMinimumHeight(220)
        layout.addWidget(self.table)
        actions = QHBoxLayout()
        add = QPushButton("新增动作")
        remove = QPushButton("删除所选")
        self.record_key_button = QPushButton("录制所选按键…")
        self.record_key_button.setEnabled(False)
        self.record_key_button.clicked.connect(self._record_selected_key)
        self.table.currentCellChanged.connect(self._update_record_key_button)
        add.clicked.connect(self._add_action)
        remove.clicked.connect(self._remove_action)
        actions.addWidget(add)
        actions.addWidget(self.record_key_button)
        actions.addWidget(remove)
        actions.addStretch()
        layout.addLayout(actions)
        hint = QLabel("选中直接按键的动作后可录制。使用语义动作时，请给执行节点连接对应的游戏控制配置。")
        hint.setWordWrap(True)
        layout.addWidget(hint)

    def _add_action(self) -> None:
        self._append_action({"action_id": uuid4().hex, "enabled": True, "weight": 1})
        row = self.table.rowCount() - 1
        self.table.setCurrentCell(row, 1)
        self.table.editItem(self.table.item(row, 1))

    def _remove_action(self) -> None:
        if self.table.currentRow() >= 0:
            self.table.removeRow(self.table.currentRow())

    def _update_record_key_button(self) -> None:
        semantic = self.table.cellWidget(self.table.currentRow(), 3)
        self.record_key_button.setEnabled(semantic is not None and not semantic.currentData())

    def _record_selected_key(self) -> None:
        key = self.table.item(self.table.currentRow(), 2)
        dialog = KeyCaptureDialog(self)
        if dialog.exec() == QDialog.Accepted:
            key.setText(dialog.captured_key)

    def _append_action(self, action: Mapping[str, Any]) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        enabled = QTableWidgetItem()
        enabled.setFlags(enabled.flags() & ~Qt.ItemIsEditable)
        enabled.setCheckState(Qt.Checked if action.get("enabled") else Qt.Unchecked)
        enabled.setData(Qt.UserRole, action.get("action_id"))
        self.table.setItem(row, 0, enabled)
        self.table.setItem(row, 1, QTableWidgetItem(str(action.get("name", ""))))
        key = QTableWidgetItem(str(action.get("key", "")))
        self.table.setItem(row, 2, key)
        semantic = QComboBox()
        semantic.addItem("直接按键", "")
        for choice in self._semantic_actions:
            semantic.addItem(choice, choice)
        current = str(action.get("semantic_action", ""))
        if current and semantic.findData(current) < 0:
            semantic.addItem(current, current)
        semantic.setCurrentIndex(semantic.findData(current))
        semantic.setToolTip("选择语义动作时，从所连接的 GameControlProfile 解析按键")
        self.table.setCellWidget(row, 3, semantic)

        def update_key_editability() -> None:
            flags = key.flags()
            key.setFlags(flags & ~Qt.ItemIsEditable if semantic.currentData() else flags | Qt.ItemIsEditable)
            self._update_record_key_button()

        semantic.currentIndexChanged.connect(update_key_editability)
        update_key_editability()
        for column, field in enumerate(("weight", *TIME_FIELDS), 4):
            self.table.setItem(row, column, QTableWidgetItem(str(action.get(field, 0))))
        condition = QPushButton()
        value = deepcopy(action.get("spatial_condition") or {})
        condition.setProperty("spatial_condition", value)
        condition.setText("编辑…" if value else "不限…")
        condition.clicked.connect(lambda: self._edit_spatial_condition(condition))
        self.table.setCellWidget(row, 8, condition)

    def _edit_spatial_condition(self, button: QPushButton) -> None:
        value = button.property("spatial_condition")
        dialog = QDialog(self)
        dialog.setWindowTitle("技能槽空间条件")
        form = QFormLayout(dialog)
        names = ("最小横向距离", "最大横向距离", "最大纵向偏差")
        distances = {}
        for field, label in zip(SPATIAL_DISTANCE_FIELDS, names):
            edit = QLineEdit(str(value.get(field, "")))
            edit.setPlaceholderText("不限")
            form.addRow(label, edit)
            distances[field] = edit
        facing = QComboBox()
        facing.addItem("不限", "any")
        facing.addItem("面向目标", "toward_target")
        facing.setCurrentIndex(facing.findData(value.get("requires_facing", "any")))
        form.addRow("朝向", facing)
        roles = {}
        for role, label in (("target", "通用目标"), ("enemy", "敌人"), ("boss", "首领"), ("door", "通道"),
                            ("loot", "掉落物"), ("interactable", "交互物")):
            box = QCheckBox(label)
            box.setChecked(role in value.get("target_roles", []))
            form.addRow(box)
            roles[role] = box
        count = QLineEdit(str(value.get("min_target_count", "")))
        count.setPlaceholderText("不限，至少有一个目标才判断距离")
        form.addRow("最小可见目标数", count)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        form.addRow(buttons)
        buttons.rejected.connect(dialog.reject)

        def accept() -> None:
            try:
                result = {field: float(edit.text()) for field, edit in distances.items() if edit.text().strip()}
                if facing.currentData() != "any":
                    result["requires_facing"] = facing.currentData()
                selected = [role for role, box in roles.items() if box.isChecked()]
                if selected:
                    result["target_roles"] = selected
                if count.text().strip():
                    result["min_target_count"] = int(count.text())
                result = parse_spatial_condition(result)
            except ValueError as exc:
                QMessageBox.warning(dialog, "空间条件无效", str(exc))
                return
            button.setProperty("spatial_condition", result)
            button.setText("编辑…" if result else "不限…")
            dialog.accept()

        buttons.accepted.connect(accept)
        dialog.exec()

    def load_value(self, actions: list[dict[str, Any]]) -> None:
        self.table.setRowCount(0)
        for action in actions:
            self._append_action(action)

    def collect_value(self) -> list[dict[str, Any]]:
        actions = []
        for row in range(self.table.rowCount()):
            enabled = self.table.item(row, 0)
            semantic = self.table.cellWidget(row, 3).currentData()
            action = {
                "action_id": enabled.data(Qt.UserRole),
                "enabled": enabled.checkState() == Qt.Checked,
                "name": self.table.item(row, 1).text().strip(),
                "key": "" if semantic else self.table.item(row, 2).text().strip(),
                "semantic_action": semantic,
            }
            for column, field in enumerate(("weight", *TIME_FIELDS), 4):
                raw = self.table.item(row, column).text().strip()
                try:
                    action[field] = float(raw) if field == "weight" else int(raw)
                except ValueError:
                    action[field] = raw  # The formal resource validator reports the invalid row.
            condition = self.table.cellWidget(row, 8).property("spatial_condition")
            if condition:
                action["spatial_condition"] = condition
            actions.append(action)
        return actions


class ObserverProfileTable(QWidget):
    """Structured RGB position-observer authoring without profile-shape JSON.

    Only ``rgb_color_region`` observers that emit ``entity_position`` are
    projected into the table. Other observer/output families remain lossless
    and keep their original order for the Advanced JSON surface. Editable rows
    merge their field changes back into the original payload so future/unknown
    keys are not silently discarded.
    """

    _TOKEN_ROLE = int(Qt.UserRole) + 1
    _ORIGINAL_ROLE = int(Qt.UserRole) + 2
    _ADVANCED_ROLE = int(Qt.UserRole) + 3

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._order: list[tuple[str, Any]] = []
        self._token_counter = 0
        self._syncing_advanced = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, 10)
        self.table.setHorizontalHeaderLabels([
            "启用",
            "Observer ID",
            "目标颜色",
            "容差",
            "最小像素",
            "多实例",
            "组件最小像素",
            "最大实例",
            "实体角色",
            "实体 ID",
        ])
        self.table.setMinimumHeight(250)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        root.addWidget(self.table, 1)
        controls = QHBoxLayout()
        add_btn = QPushButton("添加 RGB 位置目标")
        remove_btn = QPushButton("删除选中")
        add_btn.clicked.connect(self._add_default_row_clicked)
        remove_btn.clicked.connect(self.remove_selected_rows)
        controls.addWidget(add_btn)
        controls.addWidget(remove_btn)
        controls.addStretch(1)
        root.addLayout(controls)

        self.component_advanced_group = QGroupBox("组件提取高级参数（当前选中 Observer）")
        advanced_form = QFormLayout(self.component_advanced_group)
        self.component_advanced_target_label = QLabel("未选择 Observer")
        self.component_connectivity_combo = QComboBox()
        self.component_connectivity_combo.addItem("4 邻域", 4)
        self.component_connectivity_combo.addItem("8 邻域", 8)
        self.component_density_threshold_spin = QDoubleSpinBox()
        self.component_density_threshold_spin.setDecimals(4)
        self.component_density_threshold_spin.setSingleStep(0.05)
        self.component_density_threshold_spin.setRange(0.0, 1.0)
        self.component_max_queries_spin = QSpinBox()
        self.component_max_queries_spin.setRange(1, 512)
        self.component_max_depth_spin = QSpinBox()
        self.component_max_depth_spin.setRange(1, 16)
        self.component_merge_gap_spin = QSpinBox()
        self.component_merge_gap_spin.setRange(0, 8)
        self.component_max_queries_spin.setToolTip("GPU 多实例组件提取的最大 ROI 查询预算；预算耗尽时本周期会 fail-closed。")
        self.component_max_depth_spin.setToolTip("组件空间递归拆分的最大深度。")
        self.component_merge_gap_spin.setToolTip("相邻组件允许合并的像素间隙。")
        advanced_form.addRow("当前 Observer", self.component_advanced_target_label)
        advanced_form.addRow("连通性", self.component_connectivity_combo)
        advanced_form.addRow("密度阈值", self.component_density_threshold_spin)
        advanced_form.addRow("查询预算", self.component_max_queries_spin)
        advanced_form.addRow("最大深度", self.component_max_depth_spin)
        advanced_form.addRow("合并间隙 (px)", self.component_merge_gap_spin)
        root.addWidget(self.component_advanced_group)

        self.table.currentCellChanged.connect(self._on_current_cell_changed)
        self.component_connectivity_combo.currentIndexChanged.connect(self._store_advanced_for_current_row)
        self.component_density_threshold_spin.valueChanged.connect(self._store_advanced_for_current_row)
        self.component_max_queries_spin.valueChanged.connect(self._store_advanced_for_current_row)
        self.component_max_depth_spin.valueChanged.connect(self._store_advanced_for_current_row)
        self.component_merge_gap_spin.valueChanged.connect(self._store_advanced_for_current_row)
        self._set_advanced_enabled(False)

        self.notice = QLabel()
        self.notice.setWordWrap(True)
        root.addWidget(self.notice)

    @staticmethod
    def _advanced_defaults(params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        value = dict(params or {})
        connectivity = int(value.get("component_connectivity", 8) or 8)
        if connectivity not in {4, 8}:
            connectivity = 8
        return {
            "component_connectivity": connectivity,
            "component_density_threshold": max(0.0, min(1.0, explicit_float_param(value.get("component_density_threshold"), 0.65))),
            "component_max_queries": max(1, min(512, int(value.get("component_max_queries", 96) or 96))),
            "component_max_depth": max(1, min(16, int(value.get("component_max_depth", 10) or 10))),
            "component_merge_gap_px": max(0, min(8, explicit_int_param(value.get("component_merge_gap_px"), 1))),
        }

    def _set_advanced_enabled(self, enabled: bool) -> None:
        self.component_advanced_group.setEnabled(bool(enabled))
        if not enabled:
            self.component_advanced_target_label.setText("未选择 Observer")

    def _current_observer_item(self) -> QTableWidgetItem | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        return self.table.item(row, 1)

    def _on_current_cell_changed(
        self,
        _current_row: int,
        _current_column: int,
        _previous_row: int,
        _previous_column: int,
    ) -> None:
        self._load_advanced_for_current_row()

    def _load_advanced_for_current_row(self) -> None:
        item = self._current_observer_item()
        if item is None:
            self._set_advanced_enabled(False)
            return
        payload = item.data(self._ADVANCED_ROLE)
        values = self._advanced_defaults(payload if isinstance(payload, Mapping) else {})
        self._syncing_advanced = True
        try:
            index = self.component_connectivity_combo.findData(values["component_connectivity"])
            self.component_connectivity_combo.setCurrentIndex(max(0, index))
            self.component_density_threshold_spin.setValue(values["component_density_threshold"])
            self.component_max_queries_spin.setValue(values["component_max_queries"])
            self.component_max_depth_spin.setValue(values["component_max_depth"])
            self.component_merge_gap_spin.setValue(values["component_merge_gap_px"])
            self.component_advanced_target_label.setText(item.text() or "未命名 Observer")
        finally:
            self._syncing_advanced = False
        self._set_advanced_enabled(True)

    def _store_advanced_for_current_row(self, *_args: Any) -> None:
        if self._syncing_advanced:
            return
        item = self._current_observer_item()
        if item is None:
            return
        item.setData(
            self._ADVANCED_ROLE,
            {
                "component_connectivity": int(self.component_connectivity_combo.currentData() or 8),
                "component_density_threshold": float(self.component_density_threshold_spin.value()),
                "component_max_queries": int(self.component_max_queries_spin.value()),
                "component_max_depth": int(self.component_max_depth_spin.value()),
                "component_merge_gap_px": int(self.component_merge_gap_spin.value()),
            },
        )

    @staticmethod
    def _rgb_text(value: Any) -> str:
        try:
            items = [max(0, min(255, int(item))) for item in list(value)[:3]]
        except Exception:
            items = [0, 0, 0]
        while len(items) < 3:
            items.append(0)
        return ",".join(str(item) for item in items)

    @staticmethod
    def _parse_rgb(text: str) -> list[int]:
        parts = [item.strip() for item in str(text or "").replace(";", ",").split(",") if item.strip()]
        if len(parts) != 3:
            raise ValueError("目标颜色必须是 R,G,B 三个整数")
        values = [int(item) for item in parts]
        if any(item < 0 or item > 255 for item in values):
            raise ValueError("目标颜色每个通道必须在 0..255")
        return values

    @staticmethod
    def _is_guided_rgb_position(value: Mapping[str, Any]) -> bool:
        output = dict(value.get("output", {}) or {})
        return (
            str(value.get("observer_type", "") or "") == "rgb_color_region"
            and str(output.get("kind", "") or "") == "entity_position"
        )

    def _new_token(self) -> str:
        self._token_counter += 1
        return f"observer_row_{self._token_counter}"

    def _color_button(self, rgb: Any) -> QPushButton:
        button = QPushButton(self._rgb_text(rgb))
        button.clicked.connect(lambda _checked=False, target=button: self._choose_color(target))
        return button

    def _choose_color(self, button: QPushButton) -> None:
        try:
            rgb = self._parse_rgb(button.text())
        except Exception:
            rgb = [0, 0, 0]
        selected = QColorDialog.getColor(QColor(*rgb), self, "选择目标颜色")
        if selected.isValid():
            button.setText(f"{selected.red()},{selected.green()},{selected.blue()}")

    def _add_default_row_clicked(self, _checked: bool = False) -> None:
        token = self.add_default_row()
        self._order.append(("row", token))
        self._refresh_notice()

    def add_default_row(self, payload: Mapping[str, Any] | None = None) -> str:
        value = deepcopy(dict(payload or {}))
        params = dict(value.get("params", {}) or {})
        output = dict(value.get("output", {}) or {})
        row = self.table.rowCount()
        token = self._new_token()
        self.table.insertRow(row)
        enabled = QCheckBox()
        enabled.setChecked(bool(value.get("enabled", True)))
        self.table.setCellWidget(row, 0, enabled)
        observer_item = QTableWidgetItem(str(value.get("observer_id", f"target_{row + 1}")))
        observer_item.setData(self._TOKEN_ROLE, token)
        observer_item.setData(self._ORIGINAL_ROLE, value)
        observer_item.setData(self._ADVANCED_ROLE, self._advanced_defaults(params))
        self.table.setItem(row, 1, observer_item)
        self.table.setCellWidget(row, 2, self._color_button(params.get("target_rgb", [75, 219, 106])))
        tolerance = QSpinBox()
        tolerance.setRange(0, 255)
        tolerance.setValue(int(params.get("tolerance", 10) or 0))
        self.table.setCellWidget(row, 3, tolerance)
        min_pixels = QSpinBox()
        min_pixels.setRange(1, 100_000_000)
        min_pixels.setValue(max(1, int(params.get("min_pixels", 64) or 1)))
        self.table.setCellWidget(row, 4, min_pixels)
        multi = QCheckBox()
        multi.setChecked(bool(params.get("multi_instance", False)))
        self.table.setCellWidget(row, 5, multi)
        component_min = QSpinBox()
        component_min.setRange(1, 100_000_000)
        component_min.setValue(max(1, int(params.get("component_min_pixels", params.get("min_pixels", 64)) or 1)))
        self.table.setCellWidget(row, 6, component_min)
        max_instances = QSpinBox()
        max_instances.setRange(1, 256)
        max_instances.setValue(max(1, min(256, int(params.get("component_max_instances", 64) or 64))))
        self.table.setCellWidget(row, 7, max_instances)
        role = QComboBox()
        for item in ("target", "player", "entity"):
            role.addItem(item, item)
        role_value = str(output.get("entity_role", "target") or "target")
        role_index = role.findData(role_value)
        if role_index < 0:
            role.addItem(role_value, role_value)
            role_index = role.count() - 1
        role.setCurrentIndex(max(0, role_index))
        self.table.setCellWidget(row, 8, role)
        self.table.setItem(row, 9, QTableWidgetItem(str(output.get("entity_id", f"visual_target_{row + 1}"))))
        if self.table.currentRow() < 0:
            self.table.setCurrentCell(row, 1)
        return token

    def _refresh_notice(self) -> None:
        preserved_count = sum(1 for kind, _value in self._order if kind == "preserved")
        self.notice.setText(
            f"另有 {preserved_count} 个非 RGB 位置观察器保持原样和原顺序；可在“高级 / 原始数据”中编辑。"
            if preserved_count
            else "每一行保存为正式 rgb_color_region → entity_position Observer；点击颜色按钮可直接取色。"
        )

    def load_value(self, observers: Sequence[Mapping[str, Any]] | None) -> None:
        self.table.setRowCount(0)
        self._order = []
        self._token_counter = 0
        for item in observers or ():
            value = deepcopy(dict(item or {}))
            if self._is_guided_rgb_position(value):
                token = self.add_default_row(value)
                self._order.append(("row", token))
            else:
                self._order.append(("preserved", value))
        if self.table.rowCount() == 0 and not self._order:
            token = self.add_default_row()
            self._order.append(("row", token))
        if self.table.rowCount() > 0:
            self.table.setCurrentCell(0, 1)
            self._load_advanced_for_current_row()
        else:
            self._set_advanced_enabled(False)
        self._refresh_notice()

    def _collect_rows(self) -> dict[str, dict[str, Any]]:
        rows: dict[str, dict[str, Any]] = {}
        seen_ids: set[str] = set()
        for row in range(self.table.rowCount()):
            enabled = self.table.cellWidget(row, 0)
            observer_item = self.table.item(row, 1)
            color = self.table.cellWidget(row, 2)
            tolerance = self.table.cellWidget(row, 3)
            min_pixels = self.table.cellWidget(row, 4)
            multi = self.table.cellWidget(row, 5)
            component_min = self.table.cellWidget(row, 6)
            max_instances = self.table.cellWidget(row, 7)
            role = self.table.cellWidget(row, 8)
            entity_item = self.table.item(row, 9)
            observer_id = str(observer_item.text() if observer_item else "").strip()
            if not observer_id:
                raise ValueError(f"第 {row + 1} 行 Observer ID 不能为空")
            if observer_id in seen_ids:
                raise ValueError(f"Observer ID 重复：{observer_id}")
            seen_ids.add(observer_id)
            token = str(observer_item.data(self._TOKEN_ROLE) if observer_item else "")
            if not token:
                token = self._new_token()
                if observer_item is not None:
                    observer_item.setData(self._TOKEN_ROLE, token)
                self._order.append(("row", token))
            original = observer_item.data(self._ORIGINAL_ROLE) if observer_item else {}
            payload = deepcopy(original if isinstance(original, Mapping) else {})
            params = deepcopy(dict(payload.get("params", {}) or {}))
            advanced_payload = observer_item.data(self._ADVANCED_ROLE) if observer_item else {}
            advanced = self._advanced_defaults(advanced_payload if isinstance(advanced_payload, Mapping) else params)
            output = deepcopy(dict(payload.get("output", {}) or {}))
            rgb = self._parse_rgb(color.text() if isinstance(color, QPushButton) else "")
            min_value = int(min_pixels.value()) if isinstance(min_pixels, QSpinBox) else 1
            params.update({
                "target_rgb": rgb,
                "tolerance": int(tolerance.value()) if isinstance(tolerance, QSpinBox) else 10,
                "min_pixels": min_value,
                "multi_instance": bool(multi.isChecked()) if isinstance(multi, QCheckBox) else False,
                "component_connectivity": advanced["component_connectivity"],
                "component_min_pixels": int(component_min.value()) if isinstance(component_min, QSpinBox) else min_value,
                "component_max_instances": int(max_instances.value()) if isinstance(max_instances, QSpinBox) else 64,
                "component_density_threshold": advanced["component_density_threshold"],
                "component_max_queries": advanced["component_max_queries"],
                "component_max_depth": advanced["component_max_depth"],
                "component_merge_gap_px": advanced["component_merge_gap_px"],
            })
            output.update({
                "kind": "entity_position",
                "entity_role": str(role.currentData() if isinstance(role, QComboBox) else "target"),
                "entity_id": str(entity_item.text() if entity_item else "").strip(),
            })
            payload.update({
                "observer_id": observer_id,
                "observer_type": "rgb_color_region",
                "enabled": bool(enabled.isChecked()) if isinstance(enabled, QCheckBox) else True,
                "params": params,
                "output": output,
            })
            rows[token] = payload
        return rows

    def collect_value(self) -> list[dict[str, Any]]:
        rows = self._collect_rows()
        result: list[dict[str, Any]] = []
        emitted: set[str] = set()
        for kind, value in self._order:
            if kind == "preserved":
                result.append(deepcopy(dict(value or {})))
                continue
            token = str(value)
            if token in rows:
                result.append(rows[token])
                emitted.add(token)
        for token, payload in rows.items():
            if token not in emitted:
                result.append(payload)
        return result

    def remove_selected_rows(self) -> None:
        selected_rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in selected_rows:
            self.table.removeRow(row)
        if self.table.rowCount() > 0:
            target_row = min(selected_rows[-1] if selected_rows else 0, self.table.rowCount() - 1)
            self.table.setCurrentCell(target_row, 1)
            self._load_advanced_for_current_row()
        else:
            self._set_advanced_enabled(False)
        self._refresh_notice()


class CalibrationFrameView(ImagePixelView):
    """Keep all selections and overlays in frozen-image pixels."""

    point_selected = Signal(QPoint)
    area_selected = Signal(QRect)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setMinimumSize(340, 260)
        self.setBackgroundBrush(QColor("#10131c"))
        self.setAlignment(Qt.AlignCenter)
        self.image = QImage()
        self.rectangle_mode = True
        self.drag_start = None
        self.selection = QRect()
        self.boxes = []
        self.crosshairs = []
        self.route_arrow = None

    def set_image(self, image: QImage) -> None:
        self.image = image
        self.scene().clear()
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(1)
        self.scene().addPixmap(pixmap)
        self.set_image_extent(QRectF(image.rect()))
        self.drag_start = None
        self.selection = QRect()
        self.set_overlay()

    def set_overlay(self, boxes=(), crosshairs=(), route_arrow=None) -> None:
        self.boxes = list(boxes)
        self.crosshairs = list(crosshairs)
        self.route_arrow = route_arrow
        self.viewport().update()

    def _image_point(self, event) -> QPoint:
        point = self.mapToScene(event.position().toPoint())
        return QPoint(int(point.x() // 1), int(point.y() // 1))

    def _drag_rect(self, end: QPoint) -> QRect:
        return QRect(self.drag_start, end).normalized().intersected(self.image.rect())

    def mousePressEvent(self, event):
        point = self._image_point(event)
        if event.button() != Qt.LeftButton or not self.image.rect().contains(point):
            return super().mousePressEvent(event)
        if self.rectangle_mode:
            self.drag_start = point
            self.selection = QRect()
        else:
            self.point_selected.emit(point)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_start is None:
            return super().mouseMoveEvent(event)
        self.selection = self._drag_rect(self._image_point(event))
        self.viewport().update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self.drag_start is None:
            return super().mouseReleaseEvent(event)
        end = self._image_point(event)
        self.selection = self._drag_rect(end)
        dragged = end != self.drag_start
        self.drag_start = None
        self.viewport().update()
        if dragged:
            self.area_selected.emit(self.selection)

    def drawForeground(self, painter, rect):
        def pen(color, width=1, style=Qt.SolidLine):
            stroke = QPen(QColor(color), width, style)
            stroke.setCosmetic(True)
            painter.setPen(stroke)

        for box, color, inset in self.boxes:
            pen(color, 1 if inset else 2, Qt.DotLine if inset else Qt.SolidLine)
            painter.drawRect(box)
        for point in self.crosshairs:
            pen("#ffdc70", 2)
            painter.drawLine(point + QPointF(-6, 0), point + QPointF(6, 0))
            painter.drawLine(point + QPointF(0, -6), point + QPointF(0, 6))
        if not self.selection.isEmpty():
            pen("#67d8ff", 2)
            painter.drawRect(QRectF(self.selection))
        if self.route_arrow is not None:
            start, end = self.route_arrow
            pen("#ffdc70", 3)
            painter.drawLine(start, end)
            direction = end - start
            wing = QPointF(-direction.y(), direction.x()) * 0.18
            painter.drawLine(end, end - direction * 0.3 + wing)
            painter.drawLine(end, end - direction * 0.3 - wing)


class ResourceFrameCalibrationDialog(QDialog):
    """Read a single frame and edit only the resource draft."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.minimap = editor.resource_type == "minimap_grid_profile"
        self.anchor = None
        self.setWindowTitle("小地图帧标定" if self.minimap else "场景单位帧标定")
        self.resize(920, 660)
        root = QVBoxLayout(self)
        actions = QHBoxLayout()
        capture = QPushButton("从绑定窗口抓一帧")
        capture.setEnabled(editor.capture_frame is not None)
        capture.clicked.connect(self.capture_bound_frame)
        load = QPushButton("打开本地 PNG…")
        load.clicked.connect(self.open_png)
        self.mode = QComboBox()
        self.mode.addItem("拖框标定 ROI", "roi")
        if self.minimap:
            for label, field in (("吸取玩家格", "player_markers"), ("吸取 Boss 格", "target_markers"),
                                 ("吸取途经格", "waypoint_markers"),
                                 ("吸取有效房间格", "room_markers")):
                self.mode.addItem(label, field)
        else:
            self.mode.addItem("标定锚点与脚底", "anchor")
            self.mode.addItem("拖框裁剪 PNG 模板", "template")
        self.mode.currentIndexChanged.connect(self.change_mode)
        preview = QPushButton("刷新网格" if self.minimap else "试测当前帧")
        preview.clicked.connect(self.preview_frame)
        actions.addWidget(capture)
        actions.addWidget(load)
        if not self.minimap:
            self.crop_template_button = QPushButton("裁剪并保存 PNG…")
            self.crop_template_button.clicked.connect(
                lambda: self.mode.setCurrentIndex(self.mode.findData("template"))
            )
            actions.addWidget(self.crop_template_button)
        actions.addWidget(self.mode)
        actions.addWidget(preview)
        root.addLayout(actions)
        self.canvas = CalibrationFrameView(self)
        grid = QHBoxLayout()
        if self.minimap:
            fields = (("rows", "行"), ("cols", "列"), ("cell_inset_ratio", "内缩比例"))
        else:
            fields = (("tolerance", "颜色容差"), ("min_pixels", "最小面积"), ("confidence", "场景单位阈值"))
        for key, label in fields:
            source = editor._field_widgets[key]
            control = type(source)()
            control.setRange(source.minimum(), source.maximum())
            if isinstance(control, QDoubleSpinBox):
                control.setDecimals(4)
                control.setSingleStep(.01)
            control.setValue(source.value())
            control.valueChanged.connect(source.setValue)
            if key == "confidence":
                control.setToolTip(_SCENE_ENTITY_THRESHOLD_HINT)
            if self.minimap:
                control.valueChanged.connect(self.preview_frame)
            grid.addWidget(QLabel(label))
            grid.addWidget(control)
        if not self.minimap:
            self.clear_roi_button = QPushButton("清除识别区域（ROI）")
            self.clear_roi_button.clicked.connect(self.clear_entity_roi)
            grid.addWidget(self.clear_roi_button)
        else:
            goal = editor._field_widgets["goal_mode"]
            self.goal_mode = QComboBox(self)
            for index in range(goal.count()):
                self.goal_mode.addItem(goal.itemText(index), goal.itemData(index))
            self.goal_mode.setCurrentIndex(goal.currentIndex())
            self.goal_mode.currentIndexChanged.connect(goal.setCurrentIndex)
            goal.currentIndexChanged.connect(self.goal_mode.setCurrentIndex)
            goal.currentIndexChanged.connect(self.preview_frame)
            grid.addWidget(QLabel("目标模式"))
            grid.addWidget(self.goal_mode)
            waypoint = editor._field_widgets["visit_waypoint_markers_first"]
            self.visit_waypoints_first = QCheckBox("优先访问途经格", self)
            self.visit_waypoints_first.setChecked(waypoint.isChecked())
            self.visit_waypoints_first.toggled.connect(waypoint.setChecked)
            waypoint.toggled.connect(self.visit_waypoints_first.setChecked)
            waypoint.toggled.connect(self.preview_frame)
            grid.addWidget(self.visit_waypoints_first)
        grid.addStretch()
        grid.addWidget(self.canvas.zoom_controls(self))
        root.addLayout(grid)
        if not self.minimap:
            source_mode = editor._field_widgets["template_match_mode"]
            self.template_match_mode = QComboBox()
            for mode, label in _TEMPLATE_MATCH_MODE_LABELS.items():
                self.template_match_mode.addItem(label, mode)
            self.template_match_mode.setCurrentIndex(source_mode.currentIndex())
            self.template_match_mode.currentIndexChanged.connect(source_mode.setCurrentIndex)
            source_kind = editor._field_widgets["source_kind"]
            self.template_match_mode.setEnabled(source_kind.currentData() == "template")
            source_kind.currentIndexChanged.connect(
                lambda: self.template_match_mode.setEnabled(source_kind.currentData() == "template")
            )
            match_row = QHBoxLayout()
            match_row.addWidget(QLabel("模板匹配模式"))
            match_row.addWidget(self.template_match_mode)
            match_row.addStretch()
            root.addLayout(match_row)
        self.canvas.point_selected.connect(self.select_point)
        self.canvas.area_selected.connect(self.select_area)
        root.addWidget(self.canvas, 1)
        self.status = QLabel("请抓取绑定窗口的一帧，或打开与实际客户区同尺寸的参考 PNG。")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def set_frame(self, image: QImage) -> None:
        self.anchor = None
        image = image.convertToFormat(QImage.Format_RGB888)
        image.setDevicePixelRatio(1)
        self.canvas.set_image(image)
        self.change_mode()
        if self.minimap:
            self.preview_frame()

    def capture_bound_frame(self) -> None:
        try:
            result = self.editor.capture_frame()
        except (RuntimeError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        if not result.ok or result.pixmap is None or result.pixmap.isNull():
            self.status.setText(result.error or "绑定窗口未返回可用画面。")
            return
        self.set_frame(result.pixmap.toImage())

    def open_png(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "打开参考截图", "", "PNG (*.png)")
        if not path:
            return
        image = QImage(path, "PNG")
        if image.isNull():
            self.status.setText("无法读取这张 PNG。")
            return
        self.set_frame(image)

    def change_mode(self) -> None:
        mode = self.mode.currentData()
        self.anchor = None
        self.canvas.rectangle_mode = mode in {"roi", "template"}
        self.canvas.selection = QRect()
        self.canvas.viewport().update()
        self.status.setText({
            "roi": "拖拽框选需要识别的区域。" if self.minimap else "拖拽设置搜索范围。要保存模板，请点「裁剪并保存 PNG…」。",
            "template": "框住要识别的图案，松开鼠标后选择模板 PNG 的保存位置。",
            "anchor": "先点视觉锚点中心，再点脚底位置。",
        }.get(mode, "点击画面中对应格子的颜色。"))

    def clear_entity_roi(self) -> None:
        self.editor._field_widgets["roi"].setCurrentIndex(0)
        self.canvas.selection = QRect()
        self.canvas.set_overlay()
        self.status.setText("已清除 ROI，试测将搜索整张参考画面。")

    def _write_json_field(self, field, value) -> None:
        self.editor._field_widgets[field].setPlainText(json.dumps(value, ensure_ascii=False, indent=2))

    def select_point(self, point: QPoint) -> None:
        mode = self.mode.currentData()
        if mode == "anchor":
            if self.anchor is None:
                self.anchor = point
                self.canvas.set_overlay(crosshairs=[QPointF(point)])
                self.status.setText("再点一次角色脚底。")
                return
            delta = point - self.anchor
            self.anchor = None
            fields = self.editor._field_widgets
            fields["anchor"].setCurrentIndex(fields["anchor"].findData("center"))
            fields["offset_x"].setValue(delta.x())
            fields["offset_y"].setValue(delta.y())
            self.canvas.set_overlay(crosshairs=[QPointF(point)])
            self.status.setText(f"已回填中心锚点 → 脚底偏移 x={delta.x()}, y={delta.y()} px。")
            return
        color = self.canvas.image.pixelColor(point).name().upper()
        value = self.editor._collect_form_value().get(mode, [])
        if not isinstance(value, list):
            self.status.setText("请先修正此标记的列表格式。")
            return
        markers = deepcopy(value)
        if markers and isinstance(markers[0], dict):
            markers[0]["color"] = color
        elif markers:
            markers[0] = color
        else:
            markers.append({"color": color, "tolerance": 24, "min_ratio": .05})
        self._write_json_field(mode, markers)
        self.preview_frame()

    def select_area(self, rect: QRect) -> None:
        if self.mode.currentData() == "template":
            self.save_cropped_template(rect)
            return
        x, y, w, h = rect.getRect()
        if self.minimap:
            width, height = self.canvas.image.width(), self.canvas.image.height()
            self._write_json_field("roi", dict(x=x/width, y=y/height, width=w/width, height=h/height,
                                               unit="normalized", coordinate_space="window_client"))
            self.preview_frame()
        else:
            self.editor.add_calibration_reference(
                "roi", "region", "截图识别区域",
                dict(x=x, y=y, width=w, height=h, coordinate_space="window"),
            )
            self.status.setText(f"已回填 Region 草稿 · {x}, {y} · {w} × {h} px")

    def save_cropped_template(self, rect: QRect) -> None:
        root = self.editor.project_root
        path, _ = QFileDialog.getSaveFileName(
            self, "保存并绑定裁剪模板", str(root / f"{self.editor.resource_id}.png"), "PNG (*.png)",
        )
        if not path:
            return
        output = Path(path).with_suffix(".png").resolve()
        if output.exists():
            self.status.setText("请选择新的 PNG 文件名，避免覆盖已有模板。")
            return
        file = QSaveFile(str(output))
        if not file.open(QIODevice.WriteOnly) or not self.canvas.image.copy(rect).save(file, "PNG") or not file.commit():
            self.status.setText(f"模板保存失败 · {file.errorString()}")
            return
        self.editor.add_calibration_reference(
            "template_image", "template_image", output.stem,
            {"path": output.relative_to(root).as_posix()
             if self.editor.project_path and output.is_relative_to(root) else str(output)},
        )
        source = self.editor._field_widgets["source_kind"]
        source.setCurrentIndex(source.findData("template"))
        self.status.setText(f"已保存 {output.name} 并绑定到草稿。应用资源修改后写入蓝图。")

    def preview_frame(self) -> None:
        if self.canvas.image.isNull():
            return
        self.canvas.set_overlay()
        self.canvas.selection = QRect()
        try:
            if self.minimap:
                self.preview_minimap()
            else:
                self.preview_entity()
        except (ValueError, RuntimeError, OSError) as exc:
            self.status.setText(str(exc))

    def preview_minimap(self) -> None:
        from automation_studio.minimap_grid_navigation import (
            classify_minimap_grid_on_frame, minimap_grid_axis_spans, parse_minimap_grid_profile, plan_minimap_route,
        )
        from automation_studio.runtime_plan.capture_contract import FrameSnapshot

        image = self.canvas.image
        frame = FrameSnapshot(image.width(), image.height(), "RGB", bytes(image.constBits()),
                              image.bytesPerLine(), coordinate_space="window_client")
        profile = parse_minimap_grid_profile(self.editor._collect_form_value())
        observed = classify_minimap_grid_on_frame(frame, profile)
        route = plan_minimap_route(observed, profile)
        roi = observed["roi_pixels"]
        x, y, w, h = roi["x"], roi["y"], roi["width"], roi["height"]
        rows, cols, inset = profile["rows"], profile["cols"], profile["cell_inset_ratio"]
        y_spans, x_spans = minimap_grid_axis_spans(y, h, rows), minimap_grid_axis_spans(x, w, cols)
        sample_y = minimap_grid_axis_spans(y, h, rows, inset)
        sample_x = minimap_grid_axis_spans(x, w, cols, inset)
        colors = {"player": "#55a7ff", "target": "#ff626e", "room": "#6fd7a0", "void": "#687288"}
        waypoints = {tuple(cell) for cell in observed["waypoint_cells"]}
        boxes = []
        for cell in observed["cell_states"]:
            r, c = cell["cell"]
            for ys, xs, inner in ((y_spans, x_spans, False), (sample_y, sample_x, True)):
                y0, y1 = ys[r]
                x0, x1 = xs[c]
                color = colors[cell["role"]]
                if (r, c) in waypoints and (not inner or cell["role"] not in {"player", "target"}):
                    color = "#f4b740"
                elif cell["cell"] == route.get("target_cell") and (inner or cell["role"] != "player"):
                    color = colors["target"]
                boxes.append((QRectF(x0, y0, x1-x0, y1-y0), color, inner))
        arrow = None
        if route.get("next_cell"):
            points = []
            for r, c in (route["current_cell"], route["next_cell"]):
                points.append(QPointF(sum(x_spans[c])/2, sum(y_spans[r])/2))
            arrow = tuple(points)
        self.canvas.set_overlay(boxes, route_arrow=arrow)
        self.status.setText(f"有效房间 {len(observed['occupied_cells'])} · "
                            f"途经格 {len(waypoints)} · 路线阶段 {route['route_stage']} · "
                            f"下一方向 {route['next_direction']} · {route['detail']}\n"
                            f"layout_id {route['layout_id'] or '未确认'}")

    def preview_entity(self) -> None:
        from automation_studio.framebus_latest_only import FrameSnapshot
        from automation_studio.scene_entity_resources import scene_entity_observer
        from automation_studio.unified_perception import DeclarativeObserverProfile, ObserverRuntimeRegistry
        from automation_studio.evidence_resolution import bbox_anchor_xy

        value, issues = self.editor.candidate_value()
        if issues or value is None:
            raise ValueError("请先完善单位资源 · " + " / ".join(issue.as_text() for issue in issues))
        if value["source_kind"] == "yolo":
            raise ValueError("YOLO 试测需要正式模型运行准入。这里可使用其参考截图标定 ROI 和脚底偏移。")
        card = BlueprintV2Resource(self.editor.resource_id, "scene_entity", "", value)
        project = BlueprintV2Project(name="SceneEntity calibration", entry_node="", resources=self.editor.resources)
        raw, _ = scene_entity_observer(project, card, root=self.editor.project_root, space="window_client")
        observer = DeclarativeObserverProfile.from_dict(raw)
        image = self.canvas.image
        width, height, stride = image.width(), image.height(), image.bytesPerLine()
        data = image.constBits()
        payload = b"".join(data[start:start+width*3] for start in range(0, stride*height, stride))
        frame = FrameSnapshot(1, 0.0, "authoring_preview", 1, "window_client", (0, 0, width, height),
                              (width, height), payload=payload)
        registry = ObserverRuntimeRegistry()
        try:
            result = registry.observe(frame, observer)
        finally:
            registry.close()
        instances = result.instances
        if observer.params.get("scene_entity_single") and instances:
            instances = (max(instances, key=lambda item: item.match_count),)
        detections = [item.bbox for item in instances]
        if not detections and result.matched and result.bbox:
            detections.append(result.bbox)
        crosses = []
        for x, y, w, h in detections:
            ax, ay = bbox_anchor_xy(x, y, x+w, y+h, observer.output.position_anchor)
            crosses.append(QPointF(ax + observer.output.position_offset_x, ay + observer.output.position_offset_y))
        self.canvas.set_overlay([(QRectF(*bbox), "#6fd7a0", False) for bbox in detections], crosses)
        if result.reason == "template_larger_than_search_region":
            self.status.setText("模板比搜索区域大。请清除 ROI；若参考图也是裁剪图，请抓取完整客户区画面再试。")
        else:
            self.status.setText(f"命中 {len(detections)} 个 · {result.reason}")


class GuidedResourceEditor(QWidget):
    """Registry-driven editor for one formal resource draft.

    The widget owns a single draft value.  The guided form and Advanced JSON tab
    are two projections of that same draft; neither writes into the live project.
    """

    model_resource_selected = Signal(str)

    def __init__(
        self,
        resource_type: str,
        resource_id: str,
        value: Mapping[str, Any] | None,
        resources: Sequence[BlueprintV2Resource] | None = None,
        *,
        window_service: Any = None,
        capture_frame=None,
        project_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.resource_type = str(resource_type or "")
        self.resource_id = str(resource_id or "")
        self.resources = list(resources or ())
        self.capture_frame = capture_frame
        self.project_path = project_path
        self.project_root = project_path.resolve().parent if project_path else Path.cwd()
        self._calibration_resources: list[BlueprintV2Resource] = []
        self.window_service = window_service
        self.descriptor: FormalResourceTypeDescriptor | None = descriptor_for_resource_type(self.resource_type)
        self._original_value = deepcopy(dict(value or {}))
        self._base_value = initialize_resource_identity(
            self.resource_type,
            self.resource_id,
            self._original_value,
        )
        self._field_widgets: dict[str, QWidget] = {}
        self._syncing_tabs = False
        self._output_authoring_catalog: Any = None
        self._output_settings_group: QGroupBox | None = None
        self._output_settings_form: QFormLayout | None = None
        self._output_backend_summary: QLabel | None = None
        self._output_readiness_status: QLabel | None = None
        self._output_preflight_button: QPushButton | None = None
        self._output_external_status: QLabel | None = None
        self._output_external_schema_preview: QPlainTextEdit | None = None
        self._output_refresh_button: QPushButton | None = None
        self._output_manage_mcp: QPushButton | None = None
        self._capture_authoring_catalog: Any = None
        self._capture_source_summary: QLabel | None = None
        self._capture_transport_summary: QLabel | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.guided_page = QWidget()
        self.guided_form = QFormLayout(self.guided_page)
        self.guided_form.setContentsMargins(4, 4, 4, 4)
        self.guided_form.setSpacing(8)
        self.raw_edit = QPlainTextEdit()
        self.raw_edit.setPlainText(json.dumps(self._base_value, ensure_ascii=False, indent=2))
        self.raw_edit.setPlaceholderText("高级/原始 value JSON；未知类型将在此无损编辑。")
        self.tabs.addTab(self.guided_page, "引导配置")
        self.tabs.addTab(self.raw_edit, "高级 / 原始数据")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        self.issue_label = QLabel()
        self.issue_label.setWordWrap(True)
        self.issue_label.setStyleSheet("QLabel { color: #ff6b6b; }")
        root.addWidget(self.issue_label)

        if self.descriptor is None:
            message = QLabel("当前版本不认识此资源类型。将保留原始 type/value，不合并默认值，也不会改写为 template_image。")
            message.setWordWrap(True)
            self.guided_form.addRow(message)
            self.tabs.setCurrentIndex(1)
        else:
            self._build_guided_form(self.descriptor)
            self._load_form_value(self._base_value)

    def add_calibration_reference(self, field, resource_type, name, value) -> None:
        resource = BlueprintV2Resource(f"{resource_type}_{uuid4().hex[:10]}", resource_type, name, value)
        self.resources.append(resource)
        self._calibration_resources.append(resource)
        combo = self._field_widgets[field]
        combo.addItem(name, resource.id)
        combo.setCurrentIndex(combo.count() - 1)

    def calibration_resources(self, value) -> list[BlueprintV2Resource]:
        references = {value.get("roi"), value.get("template_image")} if self.resource_type == "scene_entity" else set()
        return [resource for resource in self._calibration_resources if resource.id in references]

    def open_frame_calibration(self) -> None:
        dialog = ResourceFrameCalibrationDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def set_resource_id(self, resource_id: str) -> None:
        self.resource_id = str(resource_id or "")
        # The outer Blueprint resource record ID is editable.  A formal domain
        # identity (binding_id/policy_id/profile_id/transport_id) is not.  Keep
        # the read-only identity projection anchored to the original payload.

    def _build_guided_form(self, descriptor: FormalResourceTypeDescriptor) -> None:
        if descriptor.type_id in {"scene_entity", "minimap_grid_profile"}:
            calibration = QPushButton("截图标定与预览…")
            calibration.clicked.connect(self.open_frame_calibration)
            self.guided_form.addRow(calibration)
        if descriptor.legacy_compatibility_only:
            notice = QLabel(
                "此资源类型仅保留用于旧 Blueprint 兼容与显式迁移。新产品作者入口不会再创建 Blueprint-owned WindowBinding；请使用 Product Window Target Binding + target_role。"
            )
            notice.setWordWrap(True)
            self.guided_form.addRow("兼容状态", notice)
        if descriptor.editor_adapter == "window_binding":
            choose = QPushButton("从当前窗口列表选择…")
            choose.setToolTip("只保存标题、窗口类和进程名；不会保存 HWND、PID、窗口矩形或 DPI。")
            choose.clicked.connect(self._choose_window)
            self.guided_form.addRow("窗口选择", choose)

        for contract in descriptor.fields:
            if contract.advanced:
                continue
            widget = self._make_field_widget(contract)
            self._field_widgets[contract.path] = widget
            if contract.help_text:
                widget.setToolTip(contract.help_text)
            self.guided_form.addRow(contract.label, widget)

        if descriptor.editor_adapter == "scene_entity":
            source = self._field_widgets["source_kind"]
            source.currentIndexChanged.connect(self._refresh_scene_entity_form)
            self._refresh_scene_entity_form()

        if descriptor.editor_adapter == "capture_source":
            self._build_capture_source_adapter()

        if descriptor.editor_adapter == "capture_transport":
            self._build_capture_transport_adapter()

        if descriptor.editor_adapter == "output_transport":
            self._build_output_transport_adapter()

        if descriptor.editor_adapter == "model_resource":
            self._build_model_resource_adapter()

        if descriptor.editor_adapter == "game_control":
            controls = QHBoxLayout()
            add_btn = QPushButton("添加映射")
            remove_btn = QPushButton("删除选中")
            preset_btn = QPushButton("载入 WASD 常用预设")
            add_btn.clicked.connect(self._add_game_control_row)
            remove_btn.clicked.connect(self._remove_game_control_rows)
            preset_btn.clicked.connect(self._load_wasd_preset)
            controls.addWidget(add_btn)
            controls.addWidget(remove_btn)
            controls.addWidget(preset_btn)
            controls.addStretch(1)
            holder = QWidget()
            holder.setLayout(controls)
            self.guided_form.addRow("映射操作", holder)

    def _build_model_resource_adapter(self) -> None:
        self._local_model_combo = QComboBox()
        self._local_model_combo.setObjectName("localModelResourcePicker")
        self._local_model_combo.setEditable(True)
        self._local_model_combo.setInsertPolicy(QComboBox.NoInsert)
        self._local_model_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self._local_model_combo.setMinimumContentsLength(18)
        self._local_model_combo.completer().setFilterMode(Qt.MatchContains)
        self._local_model_combo.completer().setCaseSensitivity(Qt.CaseInsensitive)

        refresh = QPushButton("刷新列表")
        refresh.clicked.connect(self._refresh_local_models)
        browse = QPushButton("浏览本地模型资源…")
        browse.clicked.connect(self._browse_local_model)
        row = QHBoxLayout()
        row.addWidget(self._local_model_combo, 1)
        row.addWidget(refresh)
        row.addWidget(browse)
        self.guided_form.addRow("已保存模型", row)

        self._model_summary = QLabel()
        self._model_summary.setTextFormat(Qt.PlainText)
        self._model_summary.setWordWrap(True)
        self._model_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.guided_form.addRow("模型摘要", self._model_summary)
        self._model_device = QComboBox()
        self._model_device.setObjectName("modelResourceDevice")
        self._model_device.addItems(["0", "cpu", "auto"])
        self.guided_form.addRow("推理设备", self._model_device)
        self._local_model_combo.currentIndexChanged.connect(self._select_local_model)
        for control in (self._local_model_combo, refresh, browse):
            control.setEnabled(self.project_path is not None)
        self._refresh_local_models()

    def _refresh_local_models(self) -> None:
        combo = self._local_model_combo
        prior = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("输入文字筛选已保存模型" if self.project_path else "先保存蓝图，再选择本地模型")
        if self.project_path is not None:
            for path in local_yolo_model_blueprints(self.project_root):
                try:
                    _, label = load_local_yolo_model(path, self.project_root)
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                combo.addItem(label, str(path))
                combo.setItemData(combo.count() - 1, str(path), Qt.ToolTipRole)
        combo.setCurrentIndex(max(0, combo.findData(prior)))
        combo.blockSignals(False)

    def _browse_local_model(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "选择 model_resource.blueprint_v2.json", str(self.project_root),
            "模型资源蓝图 (*.blueprint_v2.json);;JSON (*.json)",
        )
        if filename:
            self._load_local_model(Path(filename).resolve())

    def _select_local_model(self, index: int) -> None:
        filename = self._local_model_combo.itemData(index)
        if filename:
            self._load_local_model(Path(filename))

    def _load_local_model(self, path: Path) -> None:
        combo = self._local_model_combo
        try:
            resource, label = load_local_yolo_model(path, self.project_root)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            combo.setCurrentIndex(0)
            self.issue_label.setText(str(exc))
            return
        combo.blockSignals(True)
        index = combo.findData(str(path))
        if index < 0:
            combo.addItem(label, str(path))
            index = combo.count() - 1
        else:
            combo.setItemText(index, label)
        combo.setItemData(index, str(path), Qt.ToolTipRole)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)
        self._base_value = resource.value
        self._load_form_value(self._base_value)
        self.model_resource_selected.emit(resource.name or resource.id)
        self.issue_label.clear()

    def _refresh_model_summary(self, value: Mapping[str, Any]) -> None:
        artifact = value.get("artifact_descriptor")
        artifact = artifact if isinstance(artifact, Mapping) else {}
        path = str(artifact.get("path", "") or "")
        lines = [
            f"模型 ID：{value.get('model_resource_id') or '—'}",
            f"版本：{value.get('resource_revision') or '—'}",
            f"审批状态：{value.get('approval_status') or '—'}",
            f"权重路径：{path or '—'}",
            f"权重 SHA-256：{artifact.get('sha256') or '—'}",
        ]
        if path and Path(path).is_absolute():
            lines.append("当前为绝对路径。RM1 要求权重位于蓝图目录内并使用相对路径。")
        self._model_summary.setText("\n".join(lines))
        self._model_device.setEnabled(artifact.get("kind") == "yolo_local_artifact_v0_1")
        device = str(artifact.get("device", "auto"))
        if self._model_device.findText(device) < 0:
            self._model_device.addItem(device)
        self._model_device.setCurrentText(device)

    def _build_capture_source_adapter(self) -> None:
        """Explain stable CaptureSource semantics without selecting a backend."""

        source_kind = self._field_widgets.get("source_kind")
        target_role = self._field_widgets.get("target_role")
        coordinate_space = self._field_widgets.get("coordinate_space")

        if isinstance(source_kind, QComboBox):
            existing = str(source_kind.currentData() or source_kind.currentText() or "")
            source_kind.blockSignals(True)
            source_kind.clear()
            source_kind.addItem("整个虚拟桌面", "virtual_desktop")
            source_kind.addItem("Product Window Target 的窗口客户区", "window_client")
            source_kind.addItem("指定显示器", "display")
            index = source_kind.findData(existing)
            source_kind.setCurrentIndex(max(0, index))
            source_kind.blockSignals(False)
            source_kind.currentIndexChanged.connect(self._refresh_capture_source_adapter)

        if isinstance(target_role, QComboBox):
            existing = str(target_role.currentData() or target_role.currentText() or "")
            target_role.blockSignals(True)
            target_role.clear()
            target_role.addItem("不使用窗口目标", "")
            target_role.addItem("主目标窗口 (primary)", "primary")
            index = target_role.findData(existing)
            target_role.setCurrentIndex(max(0, index))
            target_role.blockSignals(False)

        summary = QLabel()
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._capture_source_summary = summary
        self.guided_form.addRow("捕获语义", summary)

        if isinstance(coordinate_space, QComboBox):
            coordinate_space.setToolTip(
                "由捕获对象决定：整个桌面使用 screen；窗口客户区使用 window_client。"
            )

        self._refresh_capture_source_adapter()

    def _refresh_capture_source_adapter(self) -> None:
        source_kind = self._field_widgets.get("source_kind")
        target_role = self._field_widgets.get("target_role")
        coordinate_space = self._field_widgets.get("coordinate_space")
        kind = str(source_kind.currentData() or "") if isinstance(source_kind, QComboBox) else ""
        monitor_index = self._field_widgets.get("monitor_index")
        if monitor_index is not None:
            monitor_index.setEnabled(kind == "display")

        legacy_binding_id = str(self._base_value.get("window_binding_id", "") or "").strip()
        legacy_binding_path = bool(legacy_binding_id) and not str(
            self._base_value.get("target_role", "") or ""
        ).strip()

        if kind == "window_client":
            if isinstance(target_role, QComboBox):
                desired_role = "" if legacy_binding_path else "primary"
                target_role.blockSignals(True)
                index = target_role.findData(desired_role)
                if index >= 0:
                    target_role.setCurrentIndex(index)
                target_role.blockSignals(False)
                target_role.setEnabled(False)
            if isinstance(coordinate_space, QComboBox):
                coordinate_space.blockSignals(True)
                index = coordinate_space.findData("window_client")
                if index >= 0:
                    coordinate_space.setCurrentIndex(index)
                coordinate_space.blockSignals(False)
            if legacy_binding_path:
                target_text = (
                    f"当前资源仍使用兼容 WindowBinding：{legacy_binding_id}。"
                    "不会在普通编辑时静默迁移身份；新建资源使用 Product Window Target primary。"
                )
            else:
                target_text = (
                    "运行时通过 Product Window Target 的 primary 角色解析当前已绑定窗口；"
                    "Blueprint 不保存 HWND/PID。"
                )
            text = (
                f"窗口客户区：{target_text}截图后端仍必须通过 CaptureTransport 显式选择。"
                "\n窗口游戏可选：native_wgc_gpu_surface（GPU） / wgc_window（WGC） / "
                "mss_window_client（兼容调试）。不会自动切换，也不会静默 fallback。"
            )
        else:
            if isinstance(target_role, QComboBox):
                target_role.blockSignals(True)
                index = target_role.findData("")
                if index >= 0:
                    target_role.setCurrentIndex(index)
                target_role.blockSignals(False)
                target_role.setEnabled(False)
            if isinstance(coordinate_space, QComboBox):
                coordinate_space.blockSignals(True)
                index = coordinate_space.findData("screen")
                if index >= 0:
                    coordinate_space.setCurrentIndex(index)
                coordinate_space.blockSignals(False)
            text = (
                "指定显示器：在「运行配置与预算」中选择 DISPLAY。可使用 MSS 或匹配该显示器的 DXGI 输出。"
                if kind == "display" else
                "整个虚拟桌面：在「运行配置与预算」中选择 DESKTOP，并使用 MSS 捕获所有显示器。"
            )

        if self._capture_source_summary is not None:
            self._capture_source_summary.setText(text)

    def _build_capture_transport_adapter(self) -> None:
        """Project existing host capture-provider facts into the authoring UI."""

        from automation_studio.capture_transport_authoring import CaptureTransportAuthoringCatalog

        try:
            self._capture_authoring_catalog = CaptureTransportAuthoringCatalog()
        except Exception as exc:
            self._capture_authoring_catalog = None
            warning = QLabel(f"截图后端目录不可用：{exc}")
            warning.setWordWrap(True)
            self.guided_form.addRow("截图后端目录", warning)
            return

        provider_combo = self._field_widgets.get("provider_id")
        if isinstance(provider_combo, QComboBox):
            existing = str(provider_combo.currentData() or provider_combo.currentText() or "")
            provider_combo.blockSignals(True)
            provider_combo.clear()
            for provider_id in self._capture_authoring_catalog.provider_ids():
                descriptor = self._capture_authoring_catalog.provider(provider_id)
                label = provider_id if descriptor is None else f"{descriptor.label}  ·  {provider_id}"
                provider_combo.addItem(label, provider_id)
            if existing:
                index = provider_combo.findData(existing)
                if index >= 0:
                    provider_combo.setCurrentIndex(index)
            provider_combo.blockSignals(False)
            provider_combo.currentIndexChanged.connect(self._refresh_capture_transport_adapter)

        summary = QLabel()
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._capture_transport_summary = summary
        self.guided_form.addRow("后端说明", summary)
        self._refresh_capture_transport_adapter()

    def _refresh_capture_transport_adapter(self) -> None:
        combo = self._field_widgets.get("provider_id")
        provider_id = str(combo.currentData() or "") if isinstance(combo, QComboBox) else ""
        descriptor = (
            self._capture_authoring_catalog.provider(provider_id)
            if self._capture_authoring_catalog is not None and provider_id
            else None
        )
        if self._capture_transport_summary is None:
            return
        if descriptor is None:
            self._capture_transport_summary.setText("请选择当前 Host 已注册的截图后端。")
            return
        source_label = ", ".join(descriptor.source_kinds) or "-"
        coordinate_label = ", ".join(descriptor.coordinate_spaces) or "-"
        self._capture_transport_summary.setText(
            f"{descriptor.note}\n"
            f"适用 CaptureSource：{source_label}；坐标空间：{coordinate_label}；"
            f"需要窗口目标：{'是' if descriptor.requires_window else '否'}。\n"
            "Saved CaptureTransport 只选择技术 Provider；fallback_policy 固定为 none，"
            "不会自动换后端。"
        )

    def _build_output_transport_adapter(self) -> None:
        """Build one backend-aware authoring projection for OutputTransport.

        The controls only edit the Saved Blueprint resource draft.  Backend
        identity remains explicit, discovery is user-triggered metadata
        enrichment, and no control dispatches an action.
        """

        from automation_studio.output_transport_authoring import OutputTransportAuthoringCatalog

        try:
            self._output_authoring_catalog = OutputTransportAuthoringCatalog()
        except Exception as exc:
            self._output_authoring_catalog = None
            warning = QLabel(f"输出后端目录不可用：{exc}")
            warning.setWordWrap(True)
            self.guided_form.addRow("输出后端目录", warning)
            return

        backend_combo = self._field_widgets.get("backend_id")
        if isinstance(backend_combo, QComboBox):
            existing = str(backend_combo.currentData() or backend_combo.currentText() or "")
            backend_combo.blockSignals(True)
            backend_combo.clear()
            for backend_id in self._output_authoring_catalog.backend_ids():
                descriptor = self._output_authoring_catalog.backend(backend_id)
                label = backend_id if descriptor is None else f"{backend_id} — {descriptor.label}"
                backend_combo.addItem(label, backend_id)
            if existing:
                index = backend_combo.findData(existing)
                if index >= 0:
                    backend_combo.setCurrentIndex(index)
            backend_combo.blockSignals(False)
            backend_combo.currentIndexChanged.connect(self._refresh_output_transport_adapter)

        group = QGroupBox("输出后端详情 / backend-specific settings")
        form = QFormLayout(group)
        self._output_settings_group = group
        self._output_settings_form = form

        summary = QLabel()
        summary.setWordWrap(True)
        summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._output_backend_summary = summary
        form.addRow("后端事实", summary)

        readiness = QLabel()
        readiness.setWordWrap(True)
        readiness.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._output_readiness_status = readiness
        form.addRow("只读 Readiness", readiness)

        preflight_button = QPushButton("重新检查当前 Host Readiness")
        preflight_button.setToolTip(
            "只检查当前 Host 是否注册所选 backend、backend-specific settings 是否可接受，"
            "以及还缺哪些运行时上下文；不会获得 live authority、不会解析 WindowTarget、"
            "不会调用 Provider DISCOVER，也不会发送任何输出。"
        )
        preflight_button.clicked.connect(self._refresh_output_transport_readiness)
        self._output_preflight_button = preflight_button
        form.addRow("Readiness 检查", preflight_button)

        activation_mode = QComboBox()
        activation_mode.addItem("使用后端默认", "")
        activation_mode.addItem("if_needed", "if_needed")
        activation_mode.addItem("always", "always")
        activation_mode.currentIndexChanged.connect(self._refresh_output_transport_readiness)
        self._field_widgets["settings.foreground_activation_mode"] = activation_mode
        form.addRow("前台激活模式", activation_mode)

        foreground_settle = QLineEdit()
        foreground_settle.setPlaceholderText("空白=默认；0～1000 ms")
        foreground_settle.editingFinished.connect(self._refresh_output_transport_readiness)
        self._field_widgets["settings.foreground_settle_ms"] = foreground_settle
        form.addRow("前台稳定等待 (ms)", foreground_settle)

        post_pause = QLineEdit()
        post_pause.setPlaceholderText("空白=保持后端默认；0～1000 ms")
        post_pause.editingFinished.connect(self._refresh_output_transport_readiness)
        self._field_widgets["settings.post_action_pause_ms"] = post_pause
        form.addRow("动作后暂停 (ms)", post_pause)

        message_timeout = QLineEdit()
        message_timeout.setPlaceholderText("空白=默认；0～1000 ms")
        message_timeout.editingFinished.connect(self._refresh_output_transport_readiness)
        self._field_widgets["settings.message_timeout_ms"] = message_timeout
        form.addRow("Win32 消息超时 (ms)", message_timeout)

        provider_combo = QComboBox()
        provider_combo.currentIndexChanged.connect(self._on_external_provider_changed)
        self._field_widgets["settings.provider_id"] = provider_combo
        self._populate_external_providers()
        form.addRow("External Provider", provider_combo)

        capability_combo = QComboBox()
        capability_combo.addItem("请选择 host-admitted Capability…", "")
        capability_combo.currentIndexChanged.connect(self._update_external_capability_detail)
        self._field_widgets["settings.capability_id"] = capability_combo
        form.addRow("External Capability", capability_combo)

        external_timeout = QLineEdit()
        external_timeout.setPlaceholderText("空白=30000；1～120000 ms")
        external_timeout.editingFinished.connect(self._refresh_output_transport_readiness)
        self._field_widgets["settings.timeout_ms"] = external_timeout
        form.addRow("External 超时 (ms)", external_timeout)

        refresh = QPushButton("刷新 Provider DISCOVER 元数据")
        refresh.setToolTip(
            "显式执行协议的 DISCOVER 操作，仅用于名称/描述/input_schema 展示；"
            "发现结果不会授予 capability authority。"
        )
        refresh.clicked.connect(self._discover_external_provider)
        self._output_refresh_button = refresh
        form.addRow("External 发现", refresh)
        self._output_manage_mcp = QPushButton("管理 MCP 服务器与工具…")
        self._output_manage_mcp.clicked.connect(self._configure_mcp_registry)
        form.addRow(self._output_manage_mcp)

        status = QLabel()
        status.setWordWrap(True)
        status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._output_external_status = status
        form.addRow("External 权限事实", status)

        schema_preview = QPlainTextEdit()
        schema_preview.setReadOnly(True)
        schema_preview.setMaximumHeight(150)
        schema_preview.setPlaceholderText("Provider DISCOVER 后显示 input_schema；仅作动作参数作者参考。")
        self._output_external_schema_preview = schema_preview
        form.addRow("Capability input_schema", schema_preview)

        self.guided_form.addRow(group)
        self._refresh_output_transport_adapter()

    def _output_row_visible(self, widget: QWidget | None, visible: bool) -> None:
        if widget is None or self._output_settings_form is None:
            return
        widget.setVisible(bool(visible))
        label = self._output_settings_form.labelForField(widget)
        if label is not None:
            label.setVisible(bool(visible))

    def _refresh_output_transport_adapter(self, *_args: Any) -> None:
        if self._output_authoring_catalog is None:
            return
        backend_combo = self._field_widgets.get("backend_id")
        if not isinstance(backend_combo, QComboBox):
            return
        backend_id = str(backend_combo.currentData() or "")
        descriptor = self._output_authoring_catalog.backend(backend_id)
        if self._output_backend_summary is not None:
            if descriptor is None:
                self._output_backend_summary.setText("未识别的输出后端；运行时将 fail-closed。")
            else:
                actions = ", ".join(descriptor.supported_actions) or "(none declared)"
                self._output_backend_summary.setText(
                    f"authority={descriptor.actuation_authority_class} · "
                    f"ownership={descriptor.actuation_ownership_domain} · "
                    f"target={descriptor.actuation_target_scope} · "
                    f"background={descriptor.background} · foreground={descriptor.requires_foreground} · "
                    f"cursor_seized={descriptor.cursor_seized}\n"
                    f"supported_actions: {actions}\n"
                    "后端必须由 Saved Blueprint 显式选择；本编辑器不会自动改选或 fallback。"
                )

        managed = set(self._output_authoring_catalog.managed_settings_for_backend(backend_id))
        for path in (
            "settings.foreground_activation_mode",
            "settings.foreground_settle_ms",
            "settings.post_action_pause_ms",
            "settings.message_timeout_ms",
            "settings.provider_id",
            "settings.capability_id",
            "settings.timeout_ms",
        ):
            self._output_row_visible(self._field_widgets.get(path), path.split(".", 1)[1] in managed)
        external = backend_id == "external_native_capability"
        self._output_row_visible(self._output_refresh_button, external)
        self._output_row_visible(self._output_manage_mcp, external)
        self._output_row_visible(self._output_external_status, external)
        self._output_row_visible(self._output_external_schema_preview, external)
        if external:
            self._populate_external_capabilities()
        elif self._output_external_status is not None:
            self._output_external_status.setText("")
        self._refresh_output_transport_readiness()

    def _populate_external_providers(self):
        combo = self._field_widgets["settings.provider_id"]
        previous = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("请选择 host-registered Provider…", "")
        for provider in self._output_authoring_catalog.external_policy_catalog():
            provider_id = provider["provider_id"]
            combo.addItem(f"{provider_id}  [{provider['adapter_id']}]", provider_id)
        if previous and combo.findData(previous) < 0:
            combo.addItem(f"{previous} — 当前 Host 未注册", previous)
        combo.setCurrentIndex(max(0, combo.findData(previous)))
        combo.blockSignals(False)

    def _configure_mcp_registry(self):
        from automation_studio.output_transport_authoring import OutputTransportAuthoringCatalog
        from automation_studio.ui_qt.dialogs.mcp_registry_dialog import McpRegistryDialog

        dialog = McpRegistryDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._output_authoring_catalog = OutputTransportAuthoringCatalog()
            self._populate_external_providers()
            self._refresh_output_transport_adapter()
        dialog.deleteLater()

    def _on_external_provider_changed(self, *_args: Any) -> None:
        # Changing provider is an explicit identity change. Never carry a
        # capability selection across providers on the user's behalf.
        self._populate_external_capabilities(preserve_current=False)
        self._refresh_output_transport_readiness()

    def _populate_external_capabilities(self, *_args: Any, preserve_current: bool = True) -> None:
        if self._output_authoring_catalog is None:
            return
        provider_combo = self._field_widgets.get("settings.provider_id")
        capability_combo = self._field_widgets.get("settings.capability_id")
        if not isinstance(provider_combo, QComboBox) or not isinstance(capability_combo, QComboBox):
            return
        provider_id = str(provider_combo.currentData() or "")
        previous = str(capability_combo.currentData() or "") if preserve_current else ""
        capability_combo.blockSignals(True)
        capability_combo.clear()
        capability_combo.addItem("请选择 host-admitted Capability…", "")
        for item in self._output_authoring_catalog.external_capabilities(provider_id, include_denied=False):
            display = item.display_name or item.external_name
            suffix = f" — {display}" if display and display != item.capability_id else ""
            capability_combo.addItem(f"{item.capability_id}{suffix}", item.capability_id)
            index = capability_combo.count() - 1
            capability_combo.setItemData(
                index,
                f"external_name={item.external_name}\nside_effect={item.side_effect_class}\n"
                f"adapter={item.adapter_id}\ndiscovered={item.discovered}",
                Qt.ToolTipRole,
            )
        if previous:
            index = capability_combo.findData(previous)
            if index < 0:
                capability_combo.addItem(f"{previous} — 当前 Host 未列为可调用", previous)
                index = capability_combo.count() - 1
            capability_combo.setCurrentIndex(index)
        capability_combo.blockSignals(False)
        self._update_external_capability_detail()

    def _update_external_capability_detail(self, *_args: Any) -> None:
        if self._output_authoring_catalog is None:
            return
        provider_combo = self._field_widgets.get("settings.provider_id")
        capability_combo = self._field_widgets.get("settings.capability_id")
        if not isinstance(provider_combo, QComboBox) or not isinstance(capability_combo, QComboBox):
            return
        provider_id = str(provider_combo.currentData() or "")
        capability_id = str(capability_combo.currentData() or "")
        selected = next(
            (
                item
                for item in self._output_authoring_catalog.external_capabilities(provider_id)
                if item.capability_id == capability_id
            ),
            None,
        )
        if self._output_external_status is not None:
            if not provider_id:
                self._output_external_status.setText("请选择 Provider。不会自动选择 MCP/Plugin。")
            elif not capability_id:
                self._output_external_status.setText(
                    "请选择 Capability。只有 Host policy 中 allow_invoke=true 的 exact capability 才会显示为正常候选。"
                )
            elif selected is None:
                self._output_external_status.setText(
                    "当前值不在 Host policy 可调用目录中；可以保留资源文本，但运行 preflight 将 fail-closed。"
                )
            else:
                discovered = "已发现" if selected.discovered else "仅 Host policy（未运行 DISCOVER）"
                self._output_external_status.setText(
                    f"adapter={selected.adapter_id} · external_name={selected.external_name} · "
                    f"side_effect={selected.side_effect_class} · allow_invoke={selected.allow_invoke} · {discovered}\n"
                    "Host policy 是 authority；DISCOVER 只补充描述/schema，不会授予权限。"
                )
        if self._output_external_schema_preview is not None:
            schema = {} if selected is None else selected.input_schema
            self._output_external_schema_preview.setPlainText(
                "" if not schema else json.dumps(schema, ensure_ascii=False, indent=2)
            )
        self._refresh_output_transport_readiness()

    def _current_output_transport_readiness_value(self) -> dict[str, Any]:
        value = deepcopy(dict(self._base_value or {}))
        return self._collect_output_transport_adapter(value)

    def _refresh_output_transport_readiness(self, *_args: Any) -> None:
        if self._output_authoring_catalog is None or self._output_readiness_status is None:
            return
        try:
            projection = self._output_authoring_catalog.preflight_transport_value(
                self._current_output_transport_readiness_value()
            ).to_dict()
        except Exception as exc:
            self._output_readiness_status.setText(
                f"BLOCKED · READINESS_PROJECTION_FAILED: {type(exc).__name__}: {exc}\n"
                "该检查不会改变资源，也不会触发任何输出。"
            )
            return

        status = str(projection.get("status", "") or "unknown")
        diagnostics = projection.get("diagnostics", []) or []
        requirements = projection.get("runtime_requirements", []) or []
        settings_preflight = projection.get("settings_preflight", {}) or {}
        lines = [
            f"status={status} · resource_ready={projection.get('resource_ready')} · "
            f"host_backend_registered={projection.get('host_backend_registered')} · "
            f"host_settings_preflight_ready={projection.get('host_settings_preflight_ready')}",
            "dispatch_ready=False（本面板只做只读资源/Host preflight；运行时 authority、target、ownership、final admission 仍由正式产品链决定）",
        ]
        if settings_preflight:
            compact = ", ".join(
                f"{key}={value}" for key, value in settings_preflight.items()
                if key in {"provider_id", "capability_id", "external_name", "side_effect_class", "adapter_id", "policy_admitted", "invoke_allowed"}
            )
            if compact:
                lines.append("host_settings: " + compact)
        if requirements:
            lines.append("runtime_requirements: " + ", ".join(str(item) for item in requirements))
        for item in diagnostics:
            if not isinstance(item, Mapping):
                continue
            path = str(item.get("path", "") or "")
            code = str(item.get("code", "") or "")
            message = str(item.get("message", "") or "")
            lines.append(f"{str(item.get('level', 'info')).upper()} {path + ': ' if path else ''}{code} — {message}")
        self._output_readiness_status.setText("\n".join(lines))

    def _discover_external_provider(self) -> None:
        if self._output_authoring_catalog is None:
            return
        provider_combo = self._field_widgets.get("settings.provider_id")
        if not isinstance(provider_combo, QComboBox):
            return
        provider_id = str(provider_combo.currentData() or "")
        if not provider_id:
            if self._output_external_status is not None:
                self._output_external_status.setText("请先显式选择 Provider，再刷新 DISCOVER 元数据。")
            return
        try:
            snapshot = self._output_authoring_catalog.discover_external_provider(provider_id, timeout_ms=5000)
        except Exception as exc:
            snapshot = {"ok": False, "error_code": type(exc).__name__, "detail": str(exc)}
        self._populate_external_capabilities()
        if not bool(snapshot.get("ok", False)) and self._output_external_status is not None:
            self._output_external_status.setText(
                f"DISCOVER 失败：{snapshot.get('error_code', '')} {snapshot.get('detail', '')}\n"
                "资源不会自动改 backend/capability；Host policy authority 未改变。"
            )

    @staticmethod
    def _optional_number_from_edit(widget: QWidget | None, *, integer: bool = False) -> Any:
        if not isinstance(widget, QLineEdit):
            return None
        text = widget.text().strip()
        if not text:
            return None
        try:
            return int(text) if integer else float(text)
        except ValueError:
            return text

    def _load_output_transport_adapter_values(self, value: Mapping[str, Any]) -> None:
        if self._output_authoring_catalog is None:
            return
        settings_raw = value.get("settings", {}) if isinstance(value, Mapping) else {}
        settings = dict(settings_raw) if isinstance(settings_raw, Mapping) else {}

        activation = self._field_widgets.get("settings.foreground_activation_mode")
        if isinstance(activation, QComboBox):
            desired = str(settings.get("foreground_activation_mode", "") or "")
            index = activation.findData(desired)
            activation.setCurrentIndex(max(0, index))
        for path, key in (
            ("settings.foreground_settle_ms", "foreground_settle_ms"),
            ("settings.post_action_pause_ms", "post_action_pause_ms"),
            ("settings.message_timeout_ms", "message_timeout_ms"),
            ("settings.timeout_ms", "timeout_ms"),
        ):
            widget = self._field_widgets.get(path)
            if isinstance(widget, QLineEdit):
                widget.setText("" if key not in settings else str(settings.get(key, "")))

        provider_combo = self._field_widgets.get("settings.provider_id")
        if isinstance(provider_combo, QComboBox):
            provider_id = str(settings.get("provider_id", "") or "")
            index = provider_combo.findData(provider_id)
            if index < 0 and provider_id:
                provider_combo.addItem(f"{provider_id} — 当前 Host 未注册", provider_id)
                index = provider_combo.count() - 1
            provider_combo.setCurrentIndex(max(0, index))

        self._populate_external_capabilities()
        capability_combo = self._field_widgets.get("settings.capability_id")
        if isinstance(capability_combo, QComboBox):
            capability_id = str(settings.get("capability_id", "") or "")
            index = capability_combo.findData(capability_id)
            if index < 0 and capability_id:
                capability_combo.addItem(f"{capability_id} — 当前 Host 未列为可调用", capability_id)
                index = capability_combo.count() - 1
            capability_combo.setCurrentIndex(max(0, index))
        self._refresh_output_transport_adapter()
        self._update_external_capability_detail()

    def _collect_output_transport_adapter(self, value: dict[str, Any]) -> dict[str, Any]:
        if self._output_authoring_catalog is None:
            return value
        backend_combo = self._field_widgets.get("backend_id")
        backend_id = str(backend_combo.currentData() or "") if isinstance(backend_combo, QComboBox) else str(value.get("backend_id", "") or "")
        value["backend_id"] = backend_id
        settings_raw = value.get("settings", {})
        settings = dict(settings_raw) if isinstance(settings_raw, Mapping) else {}

        # Managed settings are backend-specific.  Explicitly changing backend
        # must not leave stale Provider/Win32/PyAutoGUI knobs attached to the
        # new backend. Unknown/future settings remain lossless in Advanced JSON.
        all_managed: set[str] = set()
        for candidate_backend in self._output_authoring_catalog.backend_ids():
            all_managed.update(self._output_authoring_catalog.managed_settings_for_backend(candidate_backend))
        for key in all_managed:
            settings.pop(key, None)

        managed = set(self._output_authoring_catalog.managed_settings_for_backend(backend_id))
        activation = self._field_widgets.get("settings.foreground_activation_mode")
        if "foreground_activation_mode" in managed and isinstance(activation, QComboBox):
            selected = str(activation.currentData() or "")
            if selected:
                settings["foreground_activation_mode"] = selected
        for path, key in (
            ("settings.foreground_settle_ms", "foreground_settle_ms"),
            ("settings.post_action_pause_ms", "post_action_pause_ms"),
            ("settings.message_timeout_ms", "message_timeout_ms"),
        ):
            if key not in managed:
                continue
            parsed = self._optional_number_from_edit(self._field_widgets.get(path))
            if parsed is not None:
                settings[key] = parsed

        if backend_id == "external_native_capability":
            provider_combo = self._field_widgets.get("settings.provider_id")
            capability_combo = self._field_widgets.get("settings.capability_id")
            provider_id = str(provider_combo.currentData() or "") if isinstance(provider_combo, QComboBox) else ""
            capability_id = str(capability_combo.currentData() or "") if isinstance(capability_combo, QComboBox) else ""
            settings["provider_id"] = provider_id
            settings["capability_id"] = capability_id
            timeout = self._optional_number_from_edit(self._field_widgets.get("settings.timeout_ms"), integer=True)
            if timeout is not None:
                settings["timeout_ms"] = timeout

        value["settings"] = settings
        return value

    def _refresh_scene_entity_form(self) -> None:
        current = self._field_widgets["source_kind"].currentData()
        fields = {
            "color": ("red", "green", "blue", "tolerance", "min_pixels"),
            "template": ("template_image", "template_match_mode"),
            "yolo": ("yolo_model", "label"),
        }
        for group, paths in fields.items():
            for path in paths:
                self.guided_form.setRowVisible(self._field_widgets[path], group == current)
        self.guided_form.setRowVisible(self._field_widgets["confidence"], current != "color")
        self._field_widgets["confidence"].setToolTip(_SCENE_ENTITY_THRESHOLD_HINT)

    def _make_field_widget(self, contract: ResourceFieldContract) -> QWidget:
        kind = contract.editor_kind
        if kind in {"text", "identity", "fixed", "json_scalar", "action_id_set"}:
            widget = QLineEdit()
            widget.setReadOnly(bool(contract.read_only or kind in {"identity", "fixed"}))
            if kind == "action_id_set":
                widget.setPlaceholderText("例如 interact, jump, skill.slot_1")
            return widget
        if kind in {"enum", "enum_open"}:
            combo = QComboBox()
            for option in contract.options:
                label = _TEMPLATE_MATCH_MODE_LABELS[option] if contract.path == "template_match_mode" else option
                if self.resource_type == "minimap_grid_profile" and contract.path == "goal_mode":
                    label = {"target_marker": "识别目标 / Boss 标记",
                             "explore_unvisited": "探索未访问房间（迷雾图推荐）",
                             "fixed_cell": "固定目标格（在高级数据填写坐标）"}[option]
                combo.addItem(label, option)
            if kind == "enum_open":
                combo.setEditable(True)
            combo.setEnabled(not contract.read_only)
            return combo
        if kind == "bool":
            check = QCheckBox()
            check.setEnabled(not contract.read_only)
            return check
        if kind == "float":
            spin = QDoubleSpinBox()
            spin.setDecimals(4)
            spin.setRange(
                float(contract.minimum if contract.minimum is not None else -1_000_000_000.0),
                float(contract.maximum if contract.maximum is not None else 1_000_000_000.0),
            )
            spin.setEnabled(not contract.read_only)
            return spin
        if kind == "observer_profile_table":
            return ObserverProfileTable()
        if kind == "weighted_action_table":
            return WeightedActionPoolTable(self.resources)
        if kind == "int":
            spin = QSpinBox()
            spin.setRange(
                int(contract.minimum if contract.minimum is not None else -2_147_483_648),
                int(contract.maximum if contract.maximum is not None else 2_147_483_647),
            )
            spin.setEnabled(not contract.read_only)
            return spin
        if kind == "resource_ref":
            combo = QComboBox()
            combo.addItem("未选择", "")
            for resource in compatible_resources(self.resources, contract.reference_type, exclude_id=self.resource_id):
                combo.addItem(resource.name or resource.id, resource.id)
                combo.setItemData(combo.count() - 1, f"{resource.id} / {resource.resource_type}", Qt.ToolTipRole)
            return combo
        if kind == "enum_set":
            listing = QListWidget()
            listing.setSelectionMode(QAbstractItemView.MultiSelection)
            listing.setMaximumHeight(150)
            for option in contract.options:
                QListWidgetItem(option, listing)
            return listing
        if kind in {"json", "json_list"}:
            edit = QPlainTextEdit()
            edit.setMaximumHeight(120)
            return edit
        if kind == "game_control_table":
            table = QTableWidget(0, 8)
            table.setHorizontalHeaderLabels([
                "语义动作",
                "按键",
                "模式",
                "修饰键(逗号)",
                "互斥组",
                "允许同时",
                "释放策略",
                "设备",
            ])
            table.setMinimumHeight(230)
            table.setSelectionBehavior(QAbstractItemView.SelectRows)
            return table
        fallback = QLineEdit()
        return fallback

    def _load_form_value(self, value: Mapping[str, Any]) -> None:
        for contract in self.descriptor.fields if self.descriptor else ():
            if contract.advanced:
                continue
            widget = self._field_widgets.get(contract.path)
            if widget is None:
                continue
            actual = get_path(value, contract.path, contract.default)
            if isinstance(widget, QLineEdit):
                if contract.editor_kind == "json_scalar":
                    widget.setText(json.dumps(actual, ensure_ascii=False))
                elif contract.editor_kind == "action_id_set":
                    widget.setText(", ".join(str(item) for item in (actual or [])))
                else:
                    widget.setText("" if actual is None else str(actual))
            elif isinstance(widget, QComboBox):
                index = widget.findData(actual)
                if index < 0:
                    index = widget.findText(str(actual))
                if index < 0 and actual not in (None, ""):
                    widget.addItem(str(actual), actual)
                    index = widget.count() - 1
                widget.setCurrentIndex(max(0, index))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(actual))
            elif isinstance(widget, QSpinBox):
                try:
                    widget.setValue(int(actual))
                except (TypeError, ValueError):
                    widget.setValue(widget.minimum())
            elif isinstance(widget, QDoubleSpinBox):
                try:
                    widget.setValue(float(actual))
                except (TypeError, ValueError):
                    widget.setValue(widget.minimum())
            elif isinstance(widget, (ObserverProfileTable, WeightedActionPoolTable)):
                widget.load_value(actual if isinstance(actual, list) else [])
            elif isinstance(widget, QListWidget):
                selected = {str(item) for item in (actual or [])}
                for index in range(widget.count()):
                    item = widget.item(index)
                    item.setSelected(item.text() in selected)
            elif isinstance(widget, QPlainTextEdit):
                empty = [] if contract.editor_kind == "json_list" else {}
                widget.setPlainText(json.dumps(actual if actual is not None else empty, ensure_ascii=False, indent=2))
            elif isinstance(widget, QTableWidget):
                self._load_game_control_table(widget, actual if isinstance(actual, list) else [])
        if self.descriptor and self.descriptor.editor_adapter == "capture_source":
            self._refresh_capture_source_adapter()
        if self.descriptor and self.descriptor.editor_adapter == "capture_transport":
            self._refresh_capture_transport_adapter()
        if self.descriptor and self.descriptor.editor_adapter == "output_transport":
            self._load_output_transport_adapter_values(value)
        if self.descriptor and self.descriptor.editor_adapter == "model_resource":
            self._refresh_model_summary(value)

    def _collect_form_value(self) -> dict[str, Any]:
        value = deepcopy(self._base_value)
        for contract in self.descriptor.fields if self.descriptor else ():
            if contract.advanced:
                continue
            widget = self._field_widgets.get(contract.path)
            if widget is None:
                continue
            actual: Any
            if isinstance(widget, QLineEdit):
                text = widget.text().strip()
                if contract.editor_kind == "json_scalar":
                    try:
                        actual = json.loads(text)
                    except Exception:
                        actual = text
                elif contract.editor_kind == "action_id_set":
                    actual = [item.strip() for item in text.split(",") if item.strip()]
                else:
                    actual = text
            elif isinstance(widget, QComboBox):
                actual = widget.currentData()
                if widget.isEditable() and (actual is None or widget.currentText() != widget.itemText(widget.currentIndex())):
                    actual = widget.currentText().strip()
            elif isinstance(widget, QCheckBox):
                actual = bool(widget.isChecked())
            elif isinstance(widget, QSpinBox):
                actual = int(widget.value())
            elif isinstance(widget, QDoubleSpinBox):
                actual = float(widget.value())
            elif isinstance(widget, WeightedActionPoolTable):
                actual = widget.collect_value()
            elif isinstance(widget, ObserverProfileTable):
                try:
                    actual = widget.collect_value()
                except ValueError as exc:
                    self.issue_label.setText(str(exc))
                    actual = []
            elif isinstance(widget, QListWidget):
                actual = [item.text() for item in widget.selectedItems()]
            elif isinstance(widget, QPlainTextEdit):
                try:
                    empty = "[]" if contract.editor_kind == "json_list" else "{}"
                    actual = json.loads(widget.toPlainText() or empty)
                except Exception:
                    actual = widget.toPlainText()
            elif isinstance(widget, QTableWidget):
                actual = self._collect_game_control_table(widget)
            else:
                continue
            set_path(value, contract.path, actual)
        if self.resource_type == "minimap_grid_profile":
            for key in ("waypoint_markers", "visit_waypoint_markers_first"):
                if key not in self._base_value and not value[key]:
                    value.pop(key)
        if self.descriptor and self.descriptor.editor_adapter == "capture_source":
            source_kind = str(value.get("source_kind", "") or "")
            if source_kind != "display":
                value.pop("monitor_index", None)
            if source_kind in {"virtual_desktop", "display"}:
                value["window_binding_id"] = ""
                value["target_role"] = ""
                value["coordinate_space"] = "screen"
            elif source_kind == "window_client":
                legacy_binding_id = str(self._base_value.get("window_binding_id", "") or "").strip()
                legacy_binding_path = bool(legacy_binding_id) and not str(
                    self._base_value.get("target_role", "") or ""
                ).strip()
                value["coordinate_space"] = "window_client"
                if legacy_binding_path:
                    value["window_binding_id"] = legacy_binding_id
                    value["target_role"] = ""
                else:
                    value["window_binding_id"] = ""
                    value["target_role"] = "primary"
        if self.descriptor and self.descriptor.editor_adapter == "output_transport":
            value = self._collect_output_transport_adapter(value)
        if self.descriptor and self.descriptor.editor_adapter == "model_resource" and self._model_device.isEnabled():
            artifact = value["artifact_descriptor"]
            device = self._model_device.currentText()
            if device != str(artifact.get("device", "auto")):
                artifact["device"] = device
        return value

    def candidate_value(self) -> tuple[dict[str, Any] | None, list[ResourceValidationIssue]]:
        if self.tabs.currentIndex() == 1 or self.descriptor is None:
            raw = self.raw_edit.toPlainText()
            try:
                parsed = json.loads(raw or "{}")
            except Exception as exc:
                return None, [ResourceValidationIssue("value", "RESOURCE_JSON_PARSE_FAILED", str(exc))]
            if not isinstance(parsed, dict):
                return None, [ResourceValidationIssue("value", "RESOURCE_VALUE_OBJECT_REQUIRED", "value 必须是 JSON 对象")]
            value = deepcopy(parsed)
        else:
            value = self._collect_form_value()
        issues = validate_formal_resource_identity_stability(
            self.resource_type,
            self._original_value,
            value,
        )
        issues.extend(validate_formal_resource_candidate(
            self.resource_type,
            self.resource_id,
            value,
            self.resources,
        ))
        self._display_issues(issues)
        return value, issues

    def _display_issues(self, issues: Sequence[ResourceValidationIssue]) -> None:
        for widget in self._field_widgets.values():
            widget.setStyleSheet("")
        if not issues:
            self.issue_label.setText("")
            return
        self.issue_label.setText("\n".join(f"• {item.as_text()}" for item in issues))
        for issue in issues:
            widget = self._field_widgets.get(issue.path)
            if widget is not None:
                widget.setStyleSheet("border: 1px solid #ff5f5f;")
                widget.setToolTip(issue.message)

    def _on_tab_changed(self, index: int) -> None:
        if self._syncing_tabs or self.descriptor is None:
            return
        self._syncing_tabs = True
        try:
            if index == 1:
                value = self._collect_form_value()
                self.raw_edit.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
            else:
                try:
                    parsed = json.loads(self.raw_edit.toPlainText() or "{}")
                except Exception as exc:
                    self.issue_label.setText(f"高级 JSON 解析失败：{exc}")
                    self.tabs.setCurrentIndex(1)
                    return
                if not isinstance(parsed, dict):
                    self.issue_label.setText("高级 JSON 必须是对象。")
                    self.tabs.setCurrentIndex(1)
                    return
                candidate = deepcopy(parsed)
                identity_issues = validate_formal_resource_identity_stability(
                    self.resource_type,
                    self._original_value,
                    candidate,
                )
                if identity_issues:
                    self._display_issues(identity_issues)
                    self.tabs.setCurrentIndex(1)
                    return
                self._base_value = candidate
                self._load_form_value(self._base_value)
                self.issue_label.setText("")
        finally:
            self._syncing_tabs = False

    def _choose_window(self) -> None:
        if self.window_service is None:
            QMessageBox.information(self, "窗口选择不可用", "当前编辑器没有 WindowService。仍可手动填写标题。")
            return
        try:
            windows = self.window_service.list_windows(include_noise=False)
            if not windows:
                windows = self.window_service.list_windows(include_noise=True)
        except Exception as exc:
            QMessageBox.warning(self, "窗口枚举失败", str(exc))
            return
        if not windows:
            QMessageBox.information(self, "没有可用窗口", "请确认目标窗口可见且未最小化。")
            return
        labels = [item.display_label() for item in windows]
        choice, ok = QInputDialog.getItem(self, "选择窗口绑定", "选择窗口：", labels, 0, False)
        if not ok or not choice:
            return
        selected = windows[labels.index(choice)]
        values = {
            "title_match.mode": "exact",
            "title_match.value": selected.title,
            "window_class": selected.class_name,
            "process_executable": selected.process_executable,
        }
        for path, item in values.items():
            widget = self._field_widgets.get(path)
            if isinstance(widget, QLineEdit):
                widget.setText(str(item or ""))
            elif isinstance(widget, QComboBox):
                index = widget.findData(item)
                widget.setCurrentIndex(max(0, index))

    def _load_game_control_table(self, table: QTableWidget, bindings: Sequence[Mapping[str, Any]]) -> None:
        table.setRowCount(0)
        for binding in bindings:
            self._add_game_control_row(dict(binding))

    def _add_game_control_row(self, payload: Mapping[str, Any] | None = None) -> None:
        table = self._field_widgets.get("bindings")
        if not isinstance(table, QTableWidget):
            return
        data = dict(payload or {})
        row = table.rowCount()
        table.insertRow(row)
        action = QComboBox()
        for item in SemanticControlAction:
            action.addItem(item.value, item.value)
        action.setEditable(True)
        action.setCurrentText(str(data.get("semantic_action", "interact")))
        table.setCellWidget(row, 0, action)
        binding = QComboBox()
        binding.setEditable(True)
        binding.setEditText(str(data.get("binding", "")))
        binding.setProperty("displacement_mode", str(data.get("displacement_mode", "none")))
        table.setCellWidget(row, 1, binding)
        mode = QComboBox()
        for item in ("hold", "press", "toggle"):
            mode.addItem(item, item)
        mode.setCurrentIndex(max(0, mode.findData(str(data.get("action_mode", "hold")))))
        table.setCellWidget(row, 2, mode)
        table.setItem(row, 3, QTableWidgetItem(",".join(str(item) for item in data.get("modifiers", []) or [])))
        table.setItem(row, 4, QTableWidgetItem(str(data.get("exclusive_group", ""))))
        simultaneous = QCheckBox()
        simultaneous.setChecked(bool(data.get("simultaneous_allowed", True)))
        table.setCellWidget(row, 5, simultaneous)
        release = QComboBox()
        for item in ("explicit", "after_press", "controller_terminal"):
            release.addItem(item, item)
        release.setCurrentIndex(max(0, release.findData(str(data.get("release_policy", "explicit")))))
        table.setCellWidget(row, 6, release)
        device = QComboBox()
        device.addItems(["keyboard", "mouse"])
        device.setCurrentText(str(data.get("device_type", "keyboard")))
        table.setCellWidget(row, 7, device)

        def update_mode() -> None:
            wheel = device.currentText() == "mouse" and binding.currentText() in MOUSE_WHEEL_BINDINGS
            if wheel:
                mode.setCurrentText("press")
            mode.setEnabled(not wheel)

        def update_device() -> None:
            value = binding.currentText()
            selected_mode = mode.currentText()
            mouse = device.currentText() == "mouse"
            binding.blockSignals(True)
            binding.clear()
            binding.setEditable(not mouse)
            if mouse:
                binding.addItems([*MOUSE_BUTTON_BINDINGS, *MOUSE_WHEEL_BINDINGS])
                binding.setCurrentIndex(binding.findText(value))
            else:
                binding.setEditText(value)
            binding.blockSignals(False)
            mode.clear()
            for option in (("hold", "press") if mouse else ("hold", "press", "toggle")):
                mode.addItem(option, option)
            mode.setCurrentText(selected_mode)
            update_mode()

        device.currentTextChanged.connect(update_device)
        binding.currentTextChanged.connect(update_mode)
        update_device()

    def _remove_game_control_rows(self) -> None:
        table = self._field_widgets.get("bindings")
        if not isinstance(table, QTableWidget):
            return
        for row in sorted({index.row() for index in table.selectedIndexes()}, reverse=True):
            table.removeRow(row)

    def _load_wasd_preset(self) -> None:
        table = self._field_widgets.get("bindings")
        if isinstance(table, QTableWidget):
            self._load_game_control_table(table, default_wasd_game_control_profile().to_dict()["bindings"])

    def _collect_game_control_table(self, table: QTableWidget) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for row in range(table.rowCount()):
            action = table.cellWidget(row, 0)
            mode = table.cellWidget(row, 2)
            simultaneous = table.cellWidget(row, 5)
            release = table.cellWidget(row, 6)
            binding = table.cellWidget(row, 1)
            device = table.cellWidget(row, 7)
            modifiers_item = table.item(row, 3)
            group_item = table.item(row, 4)
            rows.append({
                "semantic_action": str(action.currentText().strip() if isinstance(action, QComboBox) else ""),
                "device_type": device.currentText(),
                "binding": binding.currentText().strip(),
                "action_mode": str(mode.currentData() if isinstance(mode, QComboBox) else "hold"),
                "modifiers": [item.strip() for item in str(modifiers_item.text() if modifiers_item else "").split(",") if item.strip()],
                "exclusive_group": str(group_item.text() if group_item else "").strip(),
                "simultaneous_allowed": bool(simultaneous.isChecked()) if isinstance(simultaneous, QCheckBox) else True,
                "release_policy": str(release.currentData() if isinstance(release, QComboBox) else "explicit"),
                **({"displacement_mode": binding.property("displacement_mode")}
                   if binding.property("displacement_mode") != "none" else {}),
            })
        return rows


class GuidedResourceCreationDialog(QDialog):
    def __init__(
        self,
        resource_type: str,
        resource_id: str,
        default_name: str,
        default_value: Mapping[str, Any],
        resources: Sequence[BlueprintV2Resource] | None = None,
        *,
        window_service: Any = None,
        capture_frame=None,
        project_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"创建资源：{resource_type}")
        self.resize(720, 720)
        self.resource_type = resource_type
        self.resource_id = resource_id
        root = QVBoxLayout(self)
        common = QFormLayout()
        self.id_edit = QLineEdit(resource_id)
        self.id_edit.setReadOnly(True)
        self.name_edit = QLineEdit(default_name)
        self.note_edit = QLineEdit()
        common.addRow("资源 ID", self.id_edit)
        common.addRow("名称", self.name_edit)
        common.addRow("备注", self.note_edit)
        root.addLayout(common)
        self.editor = GuidedResourceEditor(
            resource_type,
            resource_id,
            default_value,
            resources,
            window_service=window_service,
            capture_frame=capture_frame,
            project_path=project_path,
            parent=self,
        )
        self.editor.model_resource_selected.connect(self.name_edit.setText)
        root.addWidget(self.editor, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText("验证并创建")
        self.buttons.accepted.connect(self._accept_if_valid)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)
        self._payload: dict[str, Any] | None = None

    def _accept_if_valid(self) -> None:
        value, issues = self.editor.candidate_value()
        if value is None or issues:
            return
        self._payload = {
            "id": self.resource_id,
            "resource_type": self.resource_type,
            "name": self.name_edit.text(),
            "note": self.note_edit.text(),
            "value": value,
            "calibration_resources": self.editor.calibration_resources(value),
        }
        self.accept()

    def payload(self) -> dict[str, Any] | None:
        return deepcopy(self._payload)


__all__ = ["GuidedResourceCreationDialog", "GuidedResourceEditor", "ObserverProfileTable"]
