from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..project_quick_switcher import (
    FavoriteIdentityStore,
    QuickSwitchCatalog,
    QuickSwitchKind,
    QuickSwitchTarget,
    apply_favorites,
    search_quick_switch_catalog,
    target_by_id,
)

PROJECT_QUICK_SWITCHER_DIALOG_CONTRACT = (
    "identity_pinned_search_favorites_accessible_dialog_v0_1"
)

_KIND_LABELS = {
    QuickSwitchKind.PROJECT: "项目",
    QuickSwitchKind.MODULE: "模块",
    QuickSwitchKind.DOCUMENT: "文档",
    QuickSwitchKind.INSTANCE: "实例",
    QuickSwitchKind.PANEL: "面板",
    QuickSwitchKind.NODE: "节点",
    QuickSwitchKind.RESOURCE: "资源",
    QuickSwitchKind.FAILURE: "故障",
    QuickSwitchKind.RUN_STATUS: "运行",
}


class ProjectQuickSwitcherDialog(QDialog):
    """Search/favorite surface only; route execution stays in MainWindow."""

    favorites_changed = Signal(object)

    def __init__(
        self,
        catalog: QuickSwitchCatalog,
        favorites: FavoriteIdentityStore,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ProjectQuickSwitcherDialog")
        self.setWindowTitle("全局搜索")
        self.setModal(True)
        self.resize(720, 520)
        self._base_catalog = catalog
        self._favorites = favorites
        self._catalog = apply_favorites(catalog, favorites)
        self._selected_target_id = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(8)

        title = QLabel("全局搜索 · 文档 / 实例 / 节点 / 资源 / 运行 / 故障 / 面板", self)
        title.setObjectName("QuickSwitcherTitle")
        root.addWidget(title)

        self.search = QLineEdit(self)
        self.search.setObjectName("QuickSwitcherSearch")
        self.search.setPlaceholderText("输入名称、类型、状态或 ID；搜索当前 GraphCanvas 工作区…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._refresh)
        root.addWidget(self.search)

        self.results = QListWidget(self)
        self.results.setObjectName("QuickSwitcherResults")
        self.results.setSelectionMode(QAbstractItemView.SingleSelection)
        self.results.itemDoubleClicked.connect(lambda _item: self._accept_current())
        self.results.itemSelectionChanged.connect(self._sync_favorite_button)
        root.addWidget(self.results, 1)

        footer = QHBoxLayout()
        self.summary = QLabel("", self)
        self.summary.setObjectName("QuickSwitcherSummary")
        footer.addWidget(self.summary, 1)
        self.favorite_button = QPushButton("☆ 收藏", self)
        self.favorite_button.setObjectName("QuickSwitcherFavoriteButton")
        self.favorite_button.setEnabled(False)
        self.favorite_button.clicked.connect(self._toggle_current_favorite)
        footer.addWidget(self.favorite_button, 0)
        root.addLayout(footer)

        buttons = QDialogButtonBox(QDialogButtonBox.Open | QDialogButtonBox.Cancel, self)
        buttons.button(QDialogButtonBox.Open).setText("打开")
        buttons.accepted.connect(self._accept_current)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.search.setFocus)
        QShortcut(QKeySequence("Ctrl+D"), self, activated=self._toggle_current_favorite)
        self._refresh()
        self.search.setFocus(Qt.OtherFocusReason)

    @property
    def selected_target(self) -> QuickSwitchTarget | None:
        return target_by_id(self._catalog, self._selected_target_id)

    def _current_target(self) -> QuickSwitchTarget | None:
        item = self.results.currentItem()
        if item is None:
            return None
        return target_by_id(self._catalog, str(item.data(Qt.UserRole) or ""))

    def _refresh(self) -> None:
        selected_id = self._current_target().target_id if self._current_target() is not None else ""
        self._catalog = apply_favorites(self._base_catalog, self._favorites)
        result = search_quick_switch_catalog(self._catalog, self.search.text(), limit=200)
        self.results.clear()
        selected_row = -1
        for row, target in enumerate(result.matches):
            kind_label = _KIND_LABELS.get(target.kind, target.kind.value)
            prefix = "★ " if target.favorite else ""
            status = f" · {target.status}" if target.status else ""
            item = QListWidgetItem(f"{prefix}[{kind_label}] {target.label}{status}")
            item.setData(Qt.UserRole, target.target_id)
            item.setToolTip(
                f"{target.subtitle}\nidentity={target.target_id}\nroute={target.route.value}"
            )
            self.results.addItem(item)
            if target.target_id == selected_id:
                selected_row = row
        if self.results.count():
            self.results.setCurrentRow(selected_row if selected_row >= 0 else 0)
        self.summary.setText(
            f"{len(result.matches)} 项 · 收藏 {len(self._favorites.snapshot().target_ids)} 项"
        )
        self._sync_favorite_button()

    def _sync_favorite_button(self) -> None:
        target = self._current_target()
        eligible = bool(target is not None and target.favorite_eligible)
        self.favorite_button.setEnabled(eligible)
        if not eligible:
            self.favorite_button.setText("☆ 不可收藏")
        elif target is not None and target.favorite:
            self.favorite_button.setText("★ 取消收藏")
        else:
            self.favorite_button.setText("☆ 收藏")

    def _toggle_current_favorite(self) -> None:
        target = self._current_target()
        if target is None or not target.favorite_eligible:
            return
        snapshot = self._favorites.toggle(target.target_id)
        self.favorites_changed.emit(snapshot)
        self._refresh()

    def _accept_current(self) -> None:
        target = self._current_target()
        if target is None:
            return
        self._selected_target_id = target.target_id
        self.accept()


__all__ = [
    "PROJECT_QUICK_SWITCHER_DIALOG_CONTRACT",
    "ProjectQuickSwitcherDialog",
]
