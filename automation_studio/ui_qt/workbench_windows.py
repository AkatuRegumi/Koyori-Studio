"""Qt lifetime/navigation for existing modeless product workbenches.

This is UI ownership only. Project context, subprocesses and runtime authority
remain with their existing product owners.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QRect, QSize, Qt, QTimer
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMenu, QPushButton, QToolButton, QDialog, QWidget
from shiboken6 import isValid


def activate_window(window: QWidget) -> None:
    """Explicit user navigation; do not change maximized state or use topmost."""
    if not isValid(window):
        return
    if window.isMinimized():
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    frame = window.frameGeometry()
    title = QRect(frame.topLeft(), QSize(frame.width(), min(40, frame.height())))
    if not any((part := title.intersected(screen.availableGeometry())).width() >= 80
               and part.height() >= 16 for screen in QApplication.screens()):
        screen = window.screen() or QApplication.primaryScreen()
        if screen is not None:
            window.move(screen.availableGeometry().topLeft())
    window.raise_()
    window.activateWindow()


class WorkbenchWindows(QObject):
    def __init__(self, home: QWidget) -> None:
        super().__init__(home)
        self.home = home
        self.windows: dict[str, QDialog] = {}
        home.destroyed.connect(self._owner_destroyed)

    def live(self) -> tuple[QDialog, ...]:
        return tuple(window for window in self.windows.values() if isValid(window))

    def existing(self, key: str) -> QDialog | None:
        window = self.windows.get(key)
        if window is not None and isValid(window):
            activate_window(window)
            return window
        self.windows.pop(key, None)
        return None

    def register(self, key: str, window: QDialog) -> QDialog:
        current = self.windows.get(key)
        if current is not None and isValid(current) and current is not window:
            raise RuntimeError("WORKBENCH_WINDOW_ALREADY_REGISTERED: " + key)
        self.windows[key] = window  # explicit Python lifetime; no native owner HWND
        window.setParent(None, Qt.WindowType.Window |
                         Qt.WindowType.WindowMinMaxButtonsHint | Qt.WindowType.WindowCloseButtonHint)
        window.setWindowModality(Qt.WindowModality.NonModal)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

        window.finished.connect(lambda *_args: self._retire(key, window))
        window.destroyed.connect(lambda *_args: self._retire(key, window))
        layout = window.layout()
        if layout is not None and hasattr(layout, "insertLayout"):
            bar = QHBoxLayout()
            home_button = QPushButton("返回 Home", window)
            home_button.setObjectName("WorkbenchReturnHome")
            home_button.clicked.connect(lambda: activate_window(self.home) if isValid(self.home) else None)
            bar.addWidget(home_button)
            switch = QToolButton(window)
            switch.setText("切换工作台")
            switch.setObjectName("WorkbenchSwitcher")
            switch.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(switch)
            menu.aboutToShow.connect(lambda: self.populate_menu(menu))
            switch.setMenu(menu)
            bar.addWidget(switch)
            bar.addStretch(1)
            layout.insertLayout(0, bar)
        window.show()
        return window

    def _retire(self, key: str, window: QDialog) -> None:
        if self.windows.get(key) is window:
            self.windows.pop(key, None)
        if isValid(window):
            # UI polling ends on close; background product jobs are not cancelled.
            for timer in window.findChildren(QTimer):
                timer.stop()

    def populate_menu(self, menu: QMenu) -> None:
        menu.clear()
        menu.addAction("Home", lambda: activate_window(self.home))
        for window in self.live():
            menu.addAction(window.windowTitle(), lambda checked=False, target=window: activate_window(target))

    def close_all(self) -> bool:
        # Close events retain existing draft/cancellation guards. Never force-delete.
        for window in self.live():
            if not window.close():
                activate_window(window)
                return False
            # Custom closeEvent implementations may accept without emitting
            # QDialog.finished; native close acceptance is still authoritative.
            for key, current in tuple(self.windows.items()):
                if current is window:
                    self._retire(key, window)
        return True

    def _owner_destroyed(self, *_args):
        for window in self.live():
            window.close()


def workbench_windows(home: QWidget | None) -> WorkbenchWindows | None:
    if home is None:
        return None
    registry = getattr(home, "_workbench_windows", None)
    if registry is None:
        registry = WorkbenchWindows(home)
        home._workbench_windows = registry
    return registry


def existing_workbench(home: QWidget | None, key: str) -> QDialog | None:
    registry = workbench_windows(home)
    return registry.existing(key) if registry is not None else None


def show_workbench(home: QWidget | None, key: str, window: QDialog) -> QDialog:
    registry = workbench_windows(home)
    if registry is not None:
        return registry.register(key, window)
    window.setWindowFlag(Qt.WindowType.Window, True)
    window.setWindowModality(Qt.WindowModality.NonModal)
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    window.show()
    return window
