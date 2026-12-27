from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

PROJECT_DIAGNOSTICS_PANEL_CONTRACT = "project_diagnostics_panel_v0_1"


class ProjectDiagnosticsPanel(QWidget):
    """Independent project-level diagnostics surface.

    The panel adopts project/compile/audit widgets created by RuntimeDebugPanel
    so the existing rendering code and artifact parsers remain a single source
    of truth while the UX lifecycle becomes independent.
    """

    validate_requested = Signal()
    compile_requested = Signal()
    self_check_requested = Signal()
    refresh_requested = Signal()
    resource_audit_requested = Signal()
    project_bundle_self_test_requested = Signal()
    project_bundle_export_requested = Signal()
    resource_audit_open_requested = Signal()
    project_bundle_manifest_open_requested = Signal()
    project_bundle_folder_open_requested = Signal()
    focus_requested = Signal()

    def __init__(self, runtime_debug: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ProjectDiagnosticsPanel")
        self._runtime_debug = runtime_debug

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("项目诊断")
        title.setObjectName("ProjectDiagnosticsTitle")
        title.setToolTip("当前已保存蓝图的验证、编译、RuntimePlan、资源审计、打包产物与组件运行资格诊断。")
        header.addWidget(title)
        header.addWidget(self._make_action_menu(
            "项目检查",
            (
                ("验证", self.validate_requested),
                ("编译", self.compile_requested),
                ("自检", self.self_check_requested),
                ("刷新产物", self.refresh_requested),
            ),
        ))
        header.addWidget(self._make_action_menu(
            "资源操作",
            (
                ("审计当前蓝图", self.resource_audit_requested),
                ("Bundle自检", self.project_bundle_self_test_requested),
                ("导出Bundle", self.project_bundle_export_requested),
                ("打开审计报告", self.resource_audit_open_requested),
                ("打开Manifest", self.project_bundle_manifest_open_requested),
                ("打开Bundle目录", self.project_bundle_folder_open_requested),
            ),
        ))
        header.addStretch(1)
        layout.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("ProjectDiagnosticsTabs")
        layout.addWidget(self.tabs, 1)

        self.tabs.addTab(runtime_debug.validation_text, "验证")
        self.tabs.addTab(runtime_debug.compile_text, "编译")
        self.tabs.addTab(runtime_debug.runtime_plan_text, "RuntimePlan")
        self.tabs.addTab(runtime_debug.self_check_text, "自检")

        artifacts = QTabWidget()
        artifacts.setObjectName("ProjectDiagnosticsArtifactTabs")
        artifacts.addTab(runtime_debug.preview_index_text, "预览索引")
        artifacts.addTab(runtime_debug.debug_surface_text, "调试产物")
        self.tabs.addTab(artifacts, "原始产物")

        self.tabs.addTab(runtime_debug.resource_audit_text, "资源审计")
        self.tabs.addTab(runtime_debug.project_bundle_text, "Project Bundle")
        self.tabs.addTab(runtime_debug.worker_eligibility_text, "组件与捕获资格")


    def _make_action_menu(self, label: str, actions: tuple[tuple[str, Signal], ...]) -> QToolButton:
        button = QToolButton(self)
        button.setText(label)
        button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(button)
        for text, signal in actions:
            action = menu.addAction(text)
            action.triggered.connect(lambda _checked=False, target=signal: target.emit())
        button.setMenu(menu)
        return button

    def focus_widget(self, widget: QWidget) -> bool:
        found = self._focus_in_tabs(self.tabs, widget)
        if found:
            self.focus_requested.emit()
        return found

    def _focus_in_tabs(self, tabs: QTabWidget, target: QWidget) -> bool:
        for index in range(tabs.count()):
            child = tabs.widget(index)
            if child is target:
                tabs.setCurrentIndex(index)
                return True
            if isinstance(child, QTabWidget) and self._focus_in_tabs(child, target):
                tabs.setCurrentIndex(index)
                return True
        return False

    def clear_current_tab(self) -> None:
        widget = self._current_leaf(self.tabs)
        if hasattr(widget, "clear"):
            widget.clear()

    def _current_leaf(self, tabs: QTabWidget) -> QWidget:
        widget = tabs.currentWidget()
        if isinstance(widget, QTabWidget):
            return self._current_leaf(widget)
        return widget


__all__ = ["ProjectDiagnosticsPanel", "PROJECT_DIAGNOSTICS_PANEL_CONTRACT"]
