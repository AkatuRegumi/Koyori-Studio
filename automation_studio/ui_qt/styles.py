from __future__ import annotations

from PySide6.QtGui import QPalette, QColor
from PySide6.QtWidgets import QApplication


def apply_modern_theme(app: QApplication) -> None:
    """Apply the shared final living-cell workbench theme.

    This remains one palette/QSS authority for the existing Qt product shell.
    Spatial identity, runtime state and motion continue to come from formal
    projections rather than from theme selectors.
    """

    palette = QPalette()
    palette.setColor(QPalette.Window, QColor("#15191f"))
    palette.setColor(QPalette.WindowText, QColor("#d8dee9"))
    palette.setColor(QPalette.Base, QColor("#10141a"))
    palette.setColor(QPalette.AlternateBase, QColor("#171d24"))
    palette.setColor(QPalette.Text, QColor("#d8dee9"))
    palette.setColor(QPalette.Button, QColor("#202733"))
    palette.setColor(QPalette.ButtonText, QColor("#d8dee9"))
    palette.setColor(QPalette.Highlight, QColor("#2f8cff"))
    palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ToolTipBase, QColor("#17212b"))
    palette.setColor(QPalette.ToolTipText, QColor("#eaf2fb"))
    palette.setColor(QPalette.PlaceholderText, QColor("#718096"))
    app.setPalette(palette)

    app.setStyleSheet(
        """
        * {
            font-family: "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
            font-size: 9pt;
        }

        QMainWindow {
            background: #11161d;
        }

        QMenuBar {
            background: #11161d;
            color: #d8dee9;
            border-bottom: 1px solid #293241;
            padding: 2px 6px;
        }

        QMenuBar::item {
            background: transparent;
            padding: 6px 10px;
            border-radius: 6px;
        }

        QMenuBar::item:selected {
            background: #222b38;
        }

        QMenu {
            background: #151b23;
            color: #d8dee9;
            border: 1px solid #303a49;
            padding: 6px;
        }

        QMenu::item {
            padding: 6px 22px;
            border-radius: 5px;
        }

        QMenu::item:selected {
            background: #2b76d2;
            color: #ffffff;
        }

        QToolBar#MainToolbar {
            background: #151b23;
            border: 0;
            border-bottom: 1px solid #293241;
            spacing: 8px;
            padding: 6px 8px;
        }

        QToolButton {
            background: #222b38;
            color: #e6edf5;
            border: 1px solid #344154;
            border-radius: 8px;
            padding: 6px 10px;
        }

        QToolButton:hover {
            background: #2a3545;
            border-color: #4c5d76;
        }

        QToolButton:pressed {
            background: #2f8cff;
            border-color: #2f8cff;
            color: #ffffff;
        }

        QDockWidget {
            titlebar-close-icon: none;
            titlebar-normal-icon: none;
            color: #d8dee9;
            font-weight: 600;
        }

        QDockWidget::title {
            background: #151b23;
            color: #d8dee9;
            padding: 7px 10px;
            border: 1px solid #293241;
            border-bottom: 0;
        }

        QWidget#PanelBody {
            background: #151b23;
            border: 1px solid #293241;
        }

        QWidget#LeftWorkbenchPanelStack,
        QWidget#RightWorkbenchPanelStack,
        QWidget#BottomWorkbenchPanelStack {
            background: #151b23;
            border: 1px solid #293241;
        }

        QWidget#WorkbenchOverlayHost {
            background: #0f141b;
        }

        QFrame#WorkbenchEdgeRail_left,
        QFrame#WorkbenchEdgeRail_right,
        QFrame#WorkbenchEdgeRail_bottom {
            background: rgba(17, 22, 29, 245);
            border: 1px solid #293241;
        }

        QFrame#WorkbenchEdgeRail_left {
            border-left: 0;
            border-top: 0;
        }

        QFrame#WorkbenchEdgeRail_right {
            border-right: 0;
            border-top: 0;
        }

        QFrame#WorkbenchEdgeRail_bottom {
            border-left: 0;
            border-right: 0;
            border-bottom: 0;
        }

        QToolButton[objectName^="EdgeRailButton_"] {
            background: transparent;
            border: 1px solid transparent;
            border-radius: 7px;
            padding: 5px 4px;
            color: #9ca9bb;
        }

        QToolButton[objectName^="EdgeRailButton_"]:hover {
            background: #202936;
            color: #e6edf5;
        }

        QToolButton[objectName^="EdgeRailButton_"]:checked {
            background: #244f80;
            border-color: #2f8cff;
            color: #ffffff;
        }

        QFrame[objectName^="OverlayDrawer_"] {
            background: #151b23;
            border: 1px solid #3a4658;
            border-radius: 10px;
        }

        QWidget#OverlayDrawerHeader {
            background: #171e27;
            border-bottom: 1px solid #293241;
        }

        QLabel#OverlayDrawerTitle {
            color: #edf4ff;
            font-weight: 700;
        }

        QToolButton#OverlayDrawerPinButton {
            background: transparent;
            border: 1px solid transparent;
            border-radius: 6px;
            color: #aab6c7;
            padding: 0;
        }

        QToolButton#OverlayDrawerPinButton:hover {
            background: #202936;
            color: #ffffff;
        }

        QToolButton#OverlayDrawerPinButton:checked {
            background: #244f80;
            border-color: #2f8cff;
            color: #ffffff;
        }

        QPushButton#OverlayDrawerCloseButton {
            background: transparent;
            border: 0;
            border-radius: 6px;
            color: #aab6c7;
            font-size: 13pt;
            padding: 0;
        }

        QPushButton#OverlayDrawerCloseButton:hover {
            background: #3b2630;
            color: #ffffff;
        }

        QFrame#OverlayDrawerResizeHandle {
            background: #263242;
            border: 0;
        }

        QFrame#OverlayDrawerResizeHandle:hover {
            background: #2f8cff;
        }

        QFrame#RuntimeCommandIsland {
            background: rgba(21, 27, 35, 245);
            border: 1px solid #42516a;
            border-radius: 11px;
        }

        QLabel#RuntimeIslandStatus {
            color: #dce7f5;
            font-weight: 700;
        }

        QLabel#RuntimeIslandNode {
            color: #91a0b4;
            padding-left: 3px;
        }

        QLabel#RuntimeHudElapsed {
            color: #6fc3ff;
            font-family: "Cascadia Mono", "Consolas", monospace;
            font-weight: 700;
            padding: 0 2px;
        }

        QToolButton#RuntimeHudHotkeyButton {
            background: #11161d;
            min-width: 26px;
            padding-left: 6px;
            padding-right: 6px;
        }

        QToolButton#RuntimeHudLiveTestToggle {
            background: #202833;
            color: #c7d2df;
            border: 1px solid #42516a;
            border-radius: 7px;
            min-height: 24px;
            padding: 3px 9px;
            font-weight: 700;
        }

        QToolButton#RuntimeHudLiveTestToggle:checked {
            background: #78350f;
            color: #fff3d6;
            border-color: #f59e0b;
        }

        QToolButton#RuntimeHudLiveTestToggle:disabled {
            color: #7f8b9a;
            border-color: #344154;
        }

        QPushButton#RuntimeHudPauseButton,
        QPushButton#RuntimeHudResumeButton,
        QPushButton#RuntimeHudStopButton,
        QPushButton#RuntimeHudCancelButton {
            background: #222b38;
            color: #e6edf5;
            border: 1px solid #344154;
            border-radius: 7px;
            min-height: 24px;
            padding: 3px 8px;
        }

        QPushButton#RuntimeHudPauseButton:hover,
        QPushButton#RuntimeHudResumeButton:hover {
            border-color: #6fc3ff;
            background: #27384a;
        }

        QPushButton#RuntimeHudStopButton:hover,
        QPushButton#RuntimeHudCancelButton:hover {
            border-color: #ff6b7a;
            background: #3b2630;
        }

        QLabel#RunMonitorHotkeyStatus {
            color: #91a0b4;
        }

        QToolButton#RuntimeIslandRunButton {
            background: #1685e5;
            border-color: #2f9dff;
            color: #ffffff;
            font-weight: 700;
        }

        QToolButton#RuntimeIslandTasksButton {
            background: #11161d;
        }

        QLabel#GlobalWatcherPageTitle {
            color: #edf4ff;
            font-weight: 700;
            font-size: 11pt;
        }

        QListWidget#GlobalWatcherCardList {
            background: #10161e;
            border: 1px solid #293241;
            border-radius: 7px;
            padding: 3px;
        }

        QListWidget#GlobalWatcherCardList::item {
            background: #171e27;
            border: 1px solid #293241;
            border-radius: 7px;
            color: #cfd9e7;
            margin: 3px;
            padding: 7px;
        }

        QListWidget#GlobalWatcherCardList::item:hover {
            background: #202936;
            border-color: #42516a;
        }

        QListWidget#GlobalWatcherCardList::item:selected {
            background: #203a58;
            border-color: #2f8cff;
            color: #ffffff;
        }

        QLabel#GlobalWatcherListSummary {
            color: #91a0b4;
            padding: 3px;
        }

        QSplitter::handle {
            background: #202936;
        }

        QSplitter::handle:horizontal {
            width: 4px;
        }

        QSplitter::handle:vertical {
            height: 4px;
        }

        QWidget#CanvasRoot {
            background: #0f141b;
        }

        QLabel#WorkbenchTitle {
            color: #edf4ff;
            font-size: 14pt;
            font-weight: 700;
            padding: 10px 6px 2px 6px;
        }

        QLabel#WorkbenchSubtitle {
            color: #8f9bad;
            padding: 0 6px 8px 6px;
        }

        QLabel#SectionTitle {
            color: #e6edf5;
            font-weight: 700;
            padding: 8px 2px 4px 2px;
        }

        QLabel#MutedText {
            color: #8f9bad;
        }

        QFrame#Card {
            background: #151b23;
            border: 1px solid #293241;
            border-radius: 12px;
        }

        QFrame#CardAccent {
            background: #151b23;
            border: 1px solid #2f8cff;
            border-radius: 12px;
        }

        QLineEdit, QSpinBox, QDoubleSpinBox {
            background: #0f141b;
            color: #d8dee9;
            border: 1px solid #303a49;
            border-radius: 8px;
            padding: 7px 9px;
            selection-background-color: #2f8cff;
        }

        QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
            border-color: #2f8cff;
        }

        QTreeWidget, QTreeView {
            background: #151b23;
            alternate-background-color: #11161d;
            color: #d8dee9;
            border: 1px solid #293241;
            border-radius: 10px;
            outline: 0;
            padding: 4px;
        }

        QTreeWidget::item, QTreeView::item {
            min-height: 24px;
            padding: 4px;
            border-radius: 6px;
        }

        QTreeWidget::item:hover, QTreeView::item:hover {
            background: #202936;
        }

        QTreeWidget::item:selected, QTreeView::item:selected {
            background: #2f8cff;
            color: #ffffff;
        }

        QHeaderView::section {
            background: #11161d;
            color: #8f9bad;
            border: 0;
            border-bottom: 1px solid #293241;
            padding: 6px;
        }

        QTabWidget::pane {
            border: 1px solid #293241;
            background: #151b23;
            border-radius: 10px;
            top: -1px;
        }

        QTabBar::tab {
            background: #11161d;
            color: #8f9bad;
            border: 1px solid #293241;
            border-bottom: 0;
            padding: 7px 12px;
            border-top-left-radius: 8px;
            border-top-right-radius: 8px;
            margin-right: 2px;
        }

        QTabBar::tab:selected {
            background: #151b23;
            color: #e6edf5;
            border-color: #3a4658;
        }

        QPlainTextEdit {
            background: #0f141b;
            color: #d8dee9;
            border: 1px solid #293241;
            border-radius: 10px;
            padding: 10px;
            selection-background-color: #2f8cff;
            font-family: "Cascadia Mono", "Consolas", monospace;
            font-size: 9pt;
        }

        QPlainTextEdit#CanvasTextCard {
            background: rgba(21, 27, 35, 238);
            border: 1px solid #344154;
            border-radius: 12px;
        }


        QGraphicsView#BlueprintCanvasView {
            background: #0f141b;
            border: 0;
        }

        QStatusBar {
            background: #11161d;
            color: #8f9bad;
            border-top: 1px solid #293241;
        }

        QScrollBar:vertical {
            background: #11161d;
            width: 12px;
            margin: 2px;
            border-radius: 6px;
        }

        QScrollBar::handle:vertical {
            background: #3a4658;
            min-height: 28px;
            border-radius: 6px;
        }

        QScrollBar::handle:vertical:hover {
            background: #4c5d76;
        }

        QScrollBar::add-line:vertical,
        QScrollBar::sub-line:vertical {
            height: 0;
        }

        QScrollBar:horizontal {
            background: #11161d;
            height: 12px;
            margin: 2px;
            border-radius: 6px;
        }

        QScrollBar::handle:horizontal {
            background: #3a4658;
            min-width: 28px;
            border-radius: 6px;
        }

        QScrollBar::add-line:horizontal,
        QScrollBar::sub-line:horizontal {
            width: 0;
        }
        """
    )
