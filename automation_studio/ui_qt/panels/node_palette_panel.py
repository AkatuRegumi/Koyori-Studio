from __future__ import annotations

from collections import defaultdict

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QLineEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from automation_studio.nodes import NodeRegistry, NodeSpec, assess_node_execution_context
from automation_studio.nodes.task_flow import TASK_FLOW_CAPABILITY


class NodePalettePanel(QWidget):
    spec_selected = Signal(object)
    spec_activated = Signal(object)

    def __init__(self, registry: NodeRegistry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NodePalettePanel")
        self.registry = registry
        self._task_flow_context = False
        self._execution_context = ""
        self._available_host_capabilities: frozenset[str] | None = None

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索节点规格...")

        self.tree = QTreeWidget()
        self.tree.setAlternatingRowColors(True)
        self.tree.setHeaderLabels(["节点", "规格 ID"])
        self.tree.itemSelectionChanged.connect(self._emit_selected_spec)
        self.tree.itemDoubleClicked.connect(self._emit_activated_spec)
        self.search.textChanged.connect(self.refresh)

        self.hint = QLabel("NodeSpec 注册表 · V4.9.2.2 只读")
        self.hint.setObjectName("MutedText")
        self.hint.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        layout.addWidget(self.search)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.hint)
        self.refresh()

    def set_task_flow_context(self, enabled: bool) -> None:
        """Show the Orchestrator Task Flow palette without creating a second graph protocol."""
        enabled = bool(enabled)
        if self._task_flow_context == enabled:
            return
        self._task_flow_context = enabled
        self.search.clear()
        if enabled:
            self.search.setPlaceholderText("搜索 Task Flow 高级节点...")
            self.hint.setText(
                "总控 Task Flow · 普通 Blueprint v2 NodeSpec · standard compiler → RuntimePlan → unique Runner"
            )
        else:
            self.search.setPlaceholderText("搜索节点规格...")
            self.hint.setText("NodeSpec 注册表 · V4.9.2.2 只读")
        self.refresh()

    @property
    def task_flow_context(self) -> bool:
        return bool(self._task_flow_context)

    def set_execution_context(
        self,
        context: str | None,
        *,
        available_host_capabilities: set[str] | frozenset[str] | None = None,
    ) -> None:
        normalized = str(context or "").strip()
        capabilities = (
            None
            if available_host_capabilities is None
            else frozenset(
                str(item or "").strip()
                for item in available_host_capabilities
                if str(item or "").strip()
            )
        )
        if (
            self._execution_context == normalized
            and self._available_host_capabilities == capabilities
        ):
            return
        self._execution_context = normalized
        self._available_host_capabilities = capabilities
        self.refresh()

    @property
    def execution_context(self) -> str:
        return self._execution_context

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def refresh(self) -> None:
        query = self.search.text().strip()
        specs = self.registry.authoring_search(query) if query else self.registry.authoring_all()
        if self._task_flow_context:
            allowed_support_specs = {"core.start", "core.log", "core.wait", "core.fail", "perception.await_fresh_observation"}
            specs = [
                spec
                for spec in specs
                if TASK_FLOW_CAPABILITY in set(spec.capabilities)
                or spec.spec_id in allowed_support_specs
            ]
        by_category: dict[str, list[NodeSpec]] = defaultdict(list)
        for spec in specs:
            by_category[spec.category or "未分类"].append(spec)

        self.tree.clear()
        for category in sorted(by_category):
            root = QTreeWidgetItem([category, ""])
            root.setData(0, Qt.UserRole, None)
            root.setExpanded(True)
            self.tree.addTopLevelItem(root)
            for spec in sorted(by_category[category], key=lambda s: (s.label, s.spec_id)):
                child = QTreeWidgetItem([spec.label, spec.spec_id])
                tooltip_lines = [spec.description]
                if self._execution_context:
                    assessment = assess_node_execution_context(
                        spec,
                        self._execution_context,
                        available_host_capabilities=self._available_host_capabilities,
                    )
                    if assessment.admissible is False:
                        child.setDisabled(True)
                        tooltip_lines.extend(
                            [
                                "",
                                f"当前执行上下文不可用：{assessment.context}",
                                f"原因：{assessment.reason or '-'}",
                            ]
                        )
                        if assessment.missing_host_capabilities:
                            tooltip_lines.append(
                                "缺少宿主能力："
                                + ", ".join(assessment.missing_host_capabilities)
                            )
                    elif assessment.status == "unspecified":
                        tooltip_lines.extend(
                            [
                                "",
                                f"执行上下文尚未声明：{assessment.context}",
                                "仍可编辑已有图；不会把未声明状态伪装成已支持。",
                            ]
                        )
                    else:
                        tooltip_lines.extend(
                            ["", f"执行上下文：{assessment.context} · supported"]
                        )
                child.setToolTip(0, "\n".join(tooltip_lines))
                child.setToolTip(1, spec.spec_id)
                child.setData(0, Qt.UserRole, spec.spec_id)
                root.addChild(child)
        self.tree.resizeColumnToContents(0)

    def _emit_selected_spec(self) -> None:
        item = self.tree.currentItem()
        if not item:
            return
        spec_id = item.data(0, Qt.UserRole)
        if not spec_id:
            return
        try:
            spec = self.registry.get(str(spec_id))
        except KeyError:
            return
        self.spec_selected.emit(spec)


    def _emit_activated_spec(self, item: QTreeWidgetItem, column: int) -> None:
        if item.isDisabled():
            return
        spec_id = item.data(0, Qt.UserRole)
        if not spec_id:
            return
        try:
            spec = self.registry.get(str(spec_id))
        except KeyError:
            return
        self.spec_activated.emit(spec)
