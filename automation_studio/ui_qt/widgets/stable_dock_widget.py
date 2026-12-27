from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QTimer
from PySide6.QtWidgets import QDockWidget, QWidget


STABLE_DOCK_WINDOW_LIFECYCLE_CONTRACT = "stable_dock_window_lifecycle_v0_1"


def _event_type(name: str):
    """Resolve Qt event enums across PySide6 enum exposure variants."""
    event_type_enum = getattr(QEvent, "Type", None)
    if event_type_enum is not None:
        value = getattr(event_type_enum, name, None)
        if value is not None:
            return value
    return getattr(QEvent, name, None)


_TITLEBAR_DOUBLE_CLICK_EVENTS = frozenset(
    value
    for value in (
        _event_type("MouseButtonDblClick"),
        _event_type("NonClientAreaMouseButtonDblClick"),
    )
    if value is not None
)
_WINDOW_STATE_CHANGE_EVENT = _event_type("WindowStateChange")


class StableDockWidget(QDockWidget):
    """QDockWidget with deterministic title-bar and floating-window behavior.

    Native QDockWidget title bars toggle docked/floating state on double-click.
    On Windows that can look like the panel loses its frame in-place, and a
    maximized floating dock may later restore with unusable geometry. The
    workbench exposes drag/reset recovery, so this base class consumes native
    title-bar double-clicks and keeps floating docks in a normal window state.
    """

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(title, parent)
        self._last_normal_floating_geometry = QRect()
        self.topLevelChanged.connect(self._on_top_level_changed)

    def event(self, event: QEvent) -> bool:  # noqa: N802 - Qt API name
        event_type = event.type()
        if event_type in _TITLEBAR_DOUBLE_CLICK_EVENTS:
            event.accept()
            return True
        if (
            _WINDOW_STATE_CHANGE_EVENT is not None
            and event_type == _WINDOW_STATE_CHANGE_EVENT
            and self.isFloating()
            and self.isMaximized()
        ):
            QTimer.singleShot(0, self._restore_normal_floating_state)
        return super().event(event)

    def moveEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().moveEvent(event)
        self._remember_normal_floating_geometry()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        self._remember_normal_floating_geometry()

    def _on_top_level_changed(self, floating: bool) -> None:
        if floating:
            QTimer.singleShot(0, self._remember_normal_floating_geometry)

    def _remember_normal_floating_geometry(self) -> None:
        if not self.isFloating() or self.isMaximized() or self.isMinimized():
            return
        geometry = self.geometry()
        if geometry.isValid() and geometry.width() > 0 and geometry.height() > 0:
            self._last_normal_floating_geometry = QRect(geometry)

    def _restore_normal_floating_state(self) -> None:
        if not self.isFloating():
            return
        self.showNormal()
        if self._last_normal_floating_geometry.isValid():
            self.setGeometry(self._last_normal_floating_geometry)
        self.show()
        self.raise_()
