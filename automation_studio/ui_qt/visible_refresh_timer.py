"""Visibility lifetime for UI-only refreshes. Never use for runtime services."""
from PySide6.QtCore import QEvent, QObject, QTimer


class VisibleRefreshTimer(QObject):
    def __init__(self, widget, timer: QTimer) -> None:
        super().__init__(widget)
        self._widget = widget
        self._timer = timer
        self._closed = False
        widget.installEventFilter(self)
        self._window = widget.window()
        if self._window is not widget:
            self._window.installEventFilter(self)
        self._sync()

    def _sync(self) -> None:
        active = (not self._closed and self._widget.isVisible()
                  and not self._window.isMinimized())
        if active:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def close(self, *_args) -> None:
        self._closed = True
        self._timer.stop()

    def eventFilter(self, watched, event):  # noqa: N802
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WindowStateChange):
            self._sync()
        return False


def bind_visible_refresh(widget, timer: QTimer) -> VisibleRefreshTimer:
    return VisibleRefreshTimer(widget, timer)
