from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget


DETERMINISTIC_WORKBENCH_LAYOUT_CONTRACT = "deterministic_workbench_layout_v0_1"
PANEL_STACK_CONTRACT = "workbench_panel_stack_v0_1"


@dataclass(frozen=True)
class _PanelEntry:
    key: str
    label: str
    widget: QWidget
    order: int


class WorkbenchPanelStack(QWidget):
    """Stable tabbed container for core workbench panels.

    Core IDE surfaces live inside QSplitter/QTabWidget containers instead of
    QMainWindow's dock topology. Tabs can be shown or hidden deterministically
    without creating floating native windows or leaving stale dock geometry.
    """

    panel_visibility_changed = Signal(str, bool)
    current_panel_changed = Signal(str)

    def __init__(self, object_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self._entries: dict[str, _PanelEntry] = {}
        self._visible_keys: list[str] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.tabs = QTabWidget(self)
        self.tabs.setObjectName(f"{object_name}Tabs")
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(False)
        self.tabs.setTabsClosable(False)
        self.tabs.currentChanged.connect(self._on_current_changed)
        layout.addWidget(self.tabs, 1)

    def add_panel(self, key: str, label: str, widget: QWidget, *, visible: bool = True) -> None:
        normalized = str(key or "").strip()
        if not normalized:
            raise ValueError("panel key must not be empty")
        if normalized in self._entries:
            raise ValueError(f"duplicate panel key: {normalized}")
        entry = _PanelEntry(normalized, str(label or normalized), widget, len(self._entries))
        self._entries[normalized] = entry
        widget.setParent(self.tabs)
        if visible:
            self.set_panel_visible(normalized, True, select=False)
        else:
            widget.hide()
        self._update_container_visibility()

    def panel(self, key: str) -> QWidget | None:
        entry = self._entries.get(str(key or ""))
        return entry.widget if entry is not None else None

    def panel_keys(self) -> list[str]:
        return [entry.key for entry in sorted(self._entries.values(), key=lambda item: item.order)]

    def visible_panel_keys(self) -> list[str]:
        return list(self._visible_keys)

    def is_panel_visible(self, key: str) -> bool:
        return str(key or "") in self._visible_keys

    def set_panel_visible(self, key: str, visible: bool, *, select: bool = True) -> bool:
        normalized = str(key or "")
        entry = self._entries.get(normalized)
        if entry is None:
            return False
        currently_visible = normalized in self._visible_keys
        if visible and not currently_visible:
            insert_at = sum(
                1 for visible_key in self._visible_keys
                if self._entries[visible_key].order < entry.order
            )
            self._visible_keys.insert(insert_at, normalized)
            self.tabs.insertTab(insert_at, entry.widget, entry.label)
            entry.widget.show()
            if select:
                self.tabs.setCurrentIndex(insert_at)
            self.panel_visibility_changed.emit(normalized, True)
        elif not visible and currently_visible:
            index = self._visible_keys.index(normalized)
            self._visible_keys.pop(index)
            self.tabs.removeTab(index)
            entry.widget.hide()
            self.panel_visibility_changed.emit(normalized, False)
        elif visible and select:
            self.set_current_panel(normalized)
        self._update_container_visibility()
        return True

    def show_panel(self, key: str) -> bool:
        return self.set_panel_visible(key, True, select=True)

    def hide_panel(self, key: str) -> bool:
        return self.set_panel_visible(key, False, select=False)

    def show_all_panels(self) -> None:
        for key in self.panel_keys():
            self.set_panel_visible(key, True, select=False)
        if self._visible_keys:
            self.set_current_panel(self._visible_keys[0])

    def set_current_panel(self, key: str) -> bool:
        normalized = str(key or "")
        if normalized not in self._visible_keys:
            return False
        self.tabs.setCurrentIndex(self._visible_keys.index(normalized))
        return True

    def current_panel_key(self) -> str:
        index = self.tabs.currentIndex()
        if 0 <= index < len(self._visible_keys):
            return self._visible_keys[index]
        return ""

    def export_state(self) -> dict[str, Any]:
        return {
            "schema_version": PANEL_STACK_CONTRACT,
            "visible": self.visible_panel_keys(),
            "current": self.current_panel_key(),
        }

    def restore_state(self, state: Any) -> bool:
        if not isinstance(state, dict):
            return False
        if str(state.get("schema_version") or "") not in {"", PANEL_STACK_CONTRACT}:
            return False
        visible_raw = state.get("visible")
        if not isinstance(visible_raw, list):
            return False
        requested = [str(key) for key in visible_raw if str(key) in self._entries]
        for key in self.panel_keys():
            self.set_panel_visible(key, key in requested, select=False)
        current = str(state.get("current") or "")
        if current and current in requested:
            self.set_current_panel(current)
        elif requested:
            self.set_current_panel(requested[0])
        self._update_container_visibility()
        return True

    def _on_current_changed(self, index: int) -> None:
        if 0 <= index < len(self._visible_keys):
            self.current_panel_changed.emit(self._visible_keys[index])

    def _update_container_visibility(self) -> None:
        self.setVisible(bool(self._visible_keys))
