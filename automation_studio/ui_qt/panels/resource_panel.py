from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Resource
from automation_studio.ui_qt.resource_types import RESOURCE_TYPE_IDS
from automation_studio.weighted_action_pool import POOL_TYPE


class ResourcePanel(QWidget):
    """Blueprint v2 resource browser.

    First-pass scope:
    - list resources grouped by resource_type
    - select resource and send it to DetailsPanel
    - add/delete resources by request signals
    """

    resource_selected = Signal(str)
    resource_activated = Signal(str)
    add_resource_requested = Signal()
    duplicate_action_pool_requested = Signal(str)
    delete_resource_requested = Signal(str)
    create_reference_node_requested = Signal(str)
    assemble_scene_capture_requested = Signal(str)
    attach_scene_state_resource_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ResourcePanel")
        self.project: BlueprintV2Project | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索资源 ID / 名称 / 类型...")
        self.search.textChanged.connect(self.refresh)
        layout.addWidget(self.search)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["资源", "类型", "名称"])
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)
        self.tree.itemDoubleClicked.connect(self._on_item_activated)
        layout.addWidget(self.tree, 1)

        buttons = QHBoxLayout()
        self.add_btn = QPushButton("新增")
        self.create_ref_btn = QPushButton("创建引用节点")
        self.delete_btn = QPushButton("删除")
        self.duplicate_pool_btn = QPushButton("复制动作池…")
        self.duplicate_pool_btn.hide()
        self.assemble_capture_btn = QPushButton("装配场景感知...")
        self.attach_scene_profile_btn = QPushButton("挂接场景配置...")
        self.create_ref_btn.setEnabled(False)
        self.delete_btn.setEnabled(False)
        self.assemble_capture_btn.setEnabled(False)
        self.attach_scene_profile_btn.setEnabled(False)
        self.add_btn.clicked.connect(self.add_resource_requested.emit)
        self.create_ref_btn.clicked.connect(self._emit_create_reference_node)
        self.delete_btn.clicked.connect(self._emit_delete_current)
        self.duplicate_pool_btn.clicked.connect(
            lambda: self.duplicate_action_pool_requested.emit(self.selected_resource_id())
        )
        self.assemble_capture_btn.clicked.connect(self._emit_assemble_scene_capture)
        self.attach_scene_profile_btn.clicked.connect(self._emit_attach_scene_state_resource)
        buttons.addWidget(self.add_btn)
        buttons.addWidget(self.create_ref_btn)
        buttons.addWidget(self.delete_btn)
        layout.addLayout(buttons)
        layout.addWidget(self.duplicate_pool_btn)
        layout.addWidget(self.assemble_capture_btn)
        layout.addWidget(self.attach_scene_profile_btn)


    def set_project(self, project: BlueprintV2Project) -> None:
        self.project = project
        self.refresh()

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def refresh(self) -> None:
        self.tree.clear()
        self.delete_btn.setEnabled(False)
        self.create_ref_btn.setEnabled(False)
        self.duplicate_pool_btn.hide()
        self.assemble_capture_btn.setEnabled(False)
        self.attach_scene_profile_btn.setEnabled(False)
        if not self.project:
            return

        query = self.search.text().strip().lower()
        grouped: dict[str, list[BlueprintV2Resource]] = {}
        for res in self.project.resources:
            haystack = " ".join([res.id, res.name, res.resource_type, res.note]).lower()
            if query and query not in haystack:
                continue
            grouped.setdefault(res.resource_type or "unknown", []).append(res)

        order = [*RESOURCE_TYPE_IDS, "unknown"]
        sorted_types = sorted(grouped.keys(), key=lambda key: (order.index(key) if key in order else 999, key))
        for resource_type in sorted_types:
            root = QTreeWidgetItem([resource_type, "", ""])
            root.setData(0, Qt.UserRole, "")
            root.setExpanded(True)
            self.tree.addTopLevelItem(root)
            for res in sorted(grouped[resource_type], key=lambda item: item.id):
                item = QTreeWidgetItem([res.id, res.resource_type, res.name])
                item.setData(0, Qt.UserRole, res.id)
                item.setToolTip(0, res.note or res.id)
                root.addChild(item)

        for col in range(3):
            self.tree.resizeColumnToContents(col)

    def selected_resource_id(self) -> str:
        item = self.tree.currentItem()
        if not item:
            return ""
        return str(item.data(0, Qt.UserRole) or "")

    def select_resource(self, resource_id: str) -> None:
        for top_index in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(top_index)
            for child_index in range(root.childCount()):
                child = root.child(child_index)
                if str(child.data(0, Qt.UserRole) or "") == resource_id:
                    self.tree.setCurrentItem(child)
                    return

    def _on_selection_changed(self) -> None:
        resource_id = self.selected_resource_id()
        # 单击只负责选中资源、启用按钮；不要自动跳到 Details。
        # 资源详情跳转改为双击，避免在资源列表里移动选择时误触。
        self.delete_btn.setEnabled(bool(resource_id))
        self.create_ref_btn.setEnabled(bool(resource_id))
        resource_type = ""
        if resource_id and self.project is not None:
            resource = next(
                (item for item in self.project.resources if item.id == resource_id),
                None,
            )
            resource_type = str(resource.resource_type or "") if resource is not None else ""
        self.duplicate_pool_btn.setVisible(resource_type == POOL_TYPE)
        self.assemble_capture_btn.setEnabled(
            resource_type in {"capture_source", "capture_transport"}
        )
        self.attach_scene_profile_btn.setEnabled(
            resource_type
            in {
                "observer_profile",
                "evidence_resolution_profile",
                "evidence_fusion_profile",
                "temporal_scene_profile",
                "scene_context_classifier_profile",
            }
        )

    def _on_item_activated(self, item: QTreeWidgetItem, column: int) -> None:
        # 双击 / 激活条目时才进入资源详情。
        resource_id = str(item.data(0, Qt.UserRole) or "")
        if resource_id:
            # Keep the shared/follow-selection inspector in sync, then request
            # an independent inspector so this resource can stay open while
            # the user examines another object.
            self.resource_selected.emit(resource_id)
            self.resource_activated.emit(resource_id)

    def _emit_create_reference_node(self) -> None:
        resource_id = self.selected_resource_id()
        if resource_id:
            self.create_reference_node_requested.emit(resource_id)

    def _emit_assemble_scene_capture(self) -> None:
        resource_id = self.selected_resource_id()
        if resource_id:
            self.assemble_scene_capture_requested.emit(resource_id)

    def _emit_attach_scene_state_resource(self) -> None:
        resource_id = self.selected_resource_id()
        if resource_id:
            self.attach_scene_state_resource_requested.emit(resource_id)

    def _emit_delete_current(self) -> None:
        resource_id = self.selected_resource_id()
        if resource_id:
            self.delete_resource_requested.emit(resource_id)
