from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from automation_studio.nodes import NodeRegistry, NodeSpec


@dataclass(frozen=True)
class NodeSearchCandidate:
    spec: NodeSpec
    target_port: str = ""
    reason: str = ""


class NodeSearchDialog(QDialog):
    """Small searchable NodeSpec picker.

    V4.9.7 uses this in two places:
    - blank canvas right-click -> add node
    - drag wire to blank canvas -> add compatible node and auto-connect
    """

    def __init__(
        self,
        registry: NodeRegistry,
        *,
        title: str = "添加节点",
        hint: str = "搜索并选择要添加的节点。",
        candidates: Optional[Iterable[NodeSearchCandidate]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self._all_candidates = list(candidates) if candidates is not None else [
            NodeSearchCandidate(spec=spec) for spec in registry.authoring_all()
        ]
        self._selected_spec_id: str = ""
        self._selected_target_port: str = ""

        self.setWindowTitle(title)
        self.resize(720, 520)

        self.hint = QLabel(hint)
        self.hint.setWordWrap(True)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索节点名称 / 规格 ID / 分类 / 说明...")
        self.search.textChanged.connect(self._refresh)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["节点", "规格 ID", "目标端口", "说明"])
        self.tree.setItemsExpandable(True)
        self.tree.setExpandsOnDoubleClick(True)
        self.tree.itemDoubleClicked.connect(self._accept_item)
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self._accept_current)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QDialogButtonBox.Ok).setText("添加")
        self.buttons.button(QDialogButtonBox.Cancel).setText("取消")
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(False)

        layout = QVBoxLayout(self)
        layout.addWidget(self.hint)
        layout.addWidget(self.search)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.buttons)

        self._refresh()

    @property
    def selected_spec_id(self) -> str:
        return self._selected_spec_id

    @property
    def selected_target_port(self) -> str:
        return self._selected_target_port

    def selected_spec(self) -> NodeSpec:
        return self.registry.get(self._selected_spec_id)

    def _candidate_matches(self, candidate: NodeSearchCandidate, query: str) -> bool:
        if not query:
            return True
        spec = candidate.spec
        haystack = " ".join([
            spec.spec_id,
            spec.label,
            spec.category,
            spec.description,
            candidate.target_port,
            candidate.reason,
            " ".join(spec.capabilities),
            " ".join(spec.role_tags),
        ]).lower()
        return query in haystack

    def _refresh(self) -> None:
        query = self.search.text().strip().lower()
        self.tree.clear()

        grouped: dict[str, list[NodeSearchCandidate]] = {}
        for candidate in self._all_candidates:
            if not self._candidate_matches(candidate, query):
                continue
            grouped.setdefault(candidate.spec.category or "未分类", []).append(candidate)

        first_match: QTreeWidgetItem | None = None
        for category in sorted(grouped):
            root = QTreeWidgetItem([category, "", "", ""])
            root.setData(0, Qt.UserRole, None)
            self.tree.addTopLevelItem(root)
            for candidate in sorted(grouped[category], key=lambda c: (c.spec.label, c.spec.spec_id, c.target_port)):
                spec = candidate.spec
                item = QTreeWidgetItem([
                    spec.label,
                    spec.spec_id,
                    candidate.target_port,
                    candidate.reason or spec.description,
                ])
                item.setData(0, Qt.UserRole, (spec.spec_id, candidate.target_port))
                item.setToolTip(0, spec.description)
                item.setToolTip(1, spec.spec_id)
                root.addChild(item)
                if first_match is None:
                    first_match = item
            root.setExpanded(True)

        self.tree.expandAll()
        if first_match is not None:
            self.tree.setCurrentItem(first_match)
            self.tree.scrollToItem(first_match)
        else:
            self.buttons.button(QDialogButtonBox.Ok).setEnabled(False)

        for col in range(4):
            self.tree.resizeColumnToContents(col)

    def _on_selection_changed(self) -> None:
        item = self.tree.currentItem()
        data = item.data(0, Qt.UserRole) if item else None
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(data))

    def _accept_item(self, item: QTreeWidgetItem, column: int) -> None:
        data = item.data(0, Qt.UserRole)
        if not data:
            return
        self._selected_spec_id, self._selected_target_port = data
        self.accept()

    def _accept_current(self) -> None:
        item = self.tree.currentItem()
        if not item:
            return
        data = item.data(0, Qt.UserRole)
        if not data:
            return
        self._selected_spec_id, self._selected_target_port = data
        self.accept()
