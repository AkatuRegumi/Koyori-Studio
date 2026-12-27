from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QMenu,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..contextual_workbench import (
    CONTEXTUAL_WORKBENCH_COMPOSITION_CONTRACT,
    CONTEXTUAL_WORKBENCH_COMPOSITION_SCHEMA,
    ContextualSurfaceKind,
    ContextualTargetAvailability,
    ContextualWorkbenchTarget,
    ContextualWorkbenchTargetStore,
)
from .contextual_surface_host import ContextualSurfaceHost
from .workbench_panel_stack import WorkbenchPanelStack


FINAL_WORKBENCH_SHELL_CONTRACT = "canvas_first_independent_multi_overlay_workbench_shell_v0_4"
LEGACY_DEFAULT_ROUTE_RETIREMENT_CONTRACT = (
    "legacy_card_detail_dual_canvas_default_route_retired_v0_1"
)
FINAL_SHELL_LAYOUT_SCHEMA = "canvas_first_independent_multi_overlay_workbench_shell_v0_4"


@dataclass(frozen=True)
class _PanelEntry:
    key: str
    label: str
    side: str
    widget: QWidget
    order: int


class RunFailureNotice(QFrame):
    """One canvas overlay. The shell and the notice own no Run data."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("RunFailureNotice")
        self.setStyleSheet(
            "QFrame#RunFailureNotice { background: palette(window);"
            " border: 1px solid palette(mid); border-left: 3px solid #c35a63; border-radius: 8px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 10, 10)
        heading = QHBoxLayout()
        self.title = QLabel()
        self.title.setTextFormat(Qt.PlainText)
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-weight: 600;")
        heading.addWidget(self.title, 1)
        self.dismiss_button = QToolButton()
        self.dismiss_button.setText("×")
        self.dismiss_button.setToolTip("关闭通知")
        self.dismiss_button.setAccessibleName("关闭通知")
        self.dismiss_button.clicked.connect(self.hide)
        heading.addWidget(self.dismiss_button, 0, Qt.AlignTop)
        layout.addLayout(heading)
        self.message = QLabel()
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.actions = QHBoxLayout()
        self.locate_button = QPushButton("定位故障")
        self.details_button = QPushButton("查看技术详情")
        self.model_admission_button = QPushButton("模型运行准入…")
        self.model_admission_button.hide()
        self.actions.addWidget(self.locate_button)
        self.actions.addWidget(self.details_button)
        self.actions.addWidget(self.model_admission_button)
        self.actions.addStretch(1)
        layout.addLayout(self.actions)
        self.hide()
        parent.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Resize and not self.isHidden():
            self.place()
        return super().eventFilter(watched, event)

    def place(self) -> None:
        width = min(390, self.parentWidget().width() - 24)
        actions_width = self.locate_button.sizeHint().width() + self.details_button.sizeHint().width() + 28
        if not self.model_admission_button.isHidden():
            actions_width += self.model_admission_button.sizeHint().width() + self.actions.spacing()
        self.actions.setDirection(QBoxLayout.TopToBottom if width < actions_width else QBoxLayout.LeftToRight)
        self.resize(width, self.layout().totalHeightForWidth(width))
        self.move(self.parentWidget().width() - self.width() - 12, 12)

    def present(self, title: str, message: str, *, can_locate: bool, can_open_model_admission: bool = False) -> None:
        self.title.setText(title)
        self.message.setText(message)
        self.locate_button.setVisible(can_locate)
        self.model_admission_button.setVisible(can_open_model_admission)
        self.show()
        self.place()
        self.raise_()


class FinalWorkbenchShell(QWidget):
    """Canvas-first product shell with non-compressing overlay provider surfaces.

    The shell is composition only.  It owns no Blueprint, RuntimePlan, Runner,
    Trace, Topology, Evidence or navigation truth.  The active GraphCanvas keeps
    the full central geometry while each product panel owns one independent,
    movable and resizable overlay host above the same canvas.  Several panels may
    be visible at once; their geometry and lifecycle are never multiplexed through
    one shared provider widget.  The bottom remains a fixed runtime-summary strip.

    A small compatibility API is intentionally retained for old MainWindow menu
    actions and torture tests.  It maps legacy drawer requests onto the independent
    overlay collection; it does not revive fixed panel stacks, auto-hide drawers or
    a second default composition.
    """

    panel_visibility_changed = Signal(str, bool)
    current_panel_changed = Signal(str)
    quick_switch_requested = Signal()
    project_space_requested = Signal()
    module_space_requested = Signal()
    workspace_view_requested = Signal(str)
    spatial_return_requested = Signal()

    def __init__(
        self,
        base_widget: QWidget,
        *,
        breadcrumb: QWidget | None,
        navigation_corner: QWidget | None,
        inspector_host: QWidget,
        graphcanvas_only: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("FinalWorkbenchShell")
        self.setProperty("contract", FINAL_WORKBENCH_SHELL_CONTRACT)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.graphcanvas_only = bool(graphcanvas_only)
        if self.graphcanvas_only:
            self.setAccessibleName("Automation Studio Blueprint 工作台")
            self.setAccessibleDescription(
                "活动 BlueprintDocument 的现有 GraphCanvas 是唯一中央产品表面。"
            )
        else:
            self.setAccessibleName("Automation Studio 活体细胞空间工作台")
            self.setAccessibleDescription(
                "统一空间为默认工作区；项目、模块和上下文表面共享同一导航与目标事实。"
            )

        self.base_widget = base_widget
        self.document_workspace = base_widget
        self.breadcrumb = breadcrumb
        self.navigation_corner = navigation_corner
        self.inspector_host = inspector_host
        self.contextual_target_store = ContextualWorkbenchTargetStore()
        self._entries: dict[str, _PanelEntry] = {}
        self._overlay_hosts: dict[str, ContextualSurfaceHost] = {}
        self._overlay_default_sizes: dict[str, tuple[int, int]] = {}
        self._overlay_default_corners: dict[str, str] = {}
        self._overlay_open_order: list[str] = []
        self._panel_menu_actions: dict[str, QAction] = {}
        self._runtime_island: QWidget | None = None
        self._task_spatial_workspace: QWidget | None = None
        self._workspace_view_mode: str = "canvas"
        self._pinned_by_side = {"left": False, "right": False, "bottom": False}
        # Compatibility-only state retained for callers that used to tune drawer
        # sizes.  It is not used for final-shell geometry.
        self._drawer_sizes = {"left": 320, "right": 420, "bottom": 250}
        self.drawers: dict[str, QWidget] = {}
        self.rails: dict[str, QWidget] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.top_bar = QFrame(self)
        self.top_bar.setObjectName("FinalWorkbenchTopBar")
        top = QHBoxLayout(self.top_bar)
        top.setContentsMargins(6, 3, 6, 3)
        top.setSpacing(6)
        if breadcrumb is not None:
            breadcrumb.setParent(self.top_bar)
            top.addWidget(breadcrumb, 1)
        else:
            self.blueprint_surface_label = QLabel("Blueprint 编辑器", self.top_bar)
            self.blueprint_surface_label.setObjectName("FinalShellBlueprintSurfaceLabel")
            self.blueprint_surface_label.setAccessibleName("当前 Blueprint 编辑器")
            top.addWidget(self.blueprint_surface_label, 1)
        self.spatial_return_button = QPushButton("← 返回任务空间", self.top_bar)
        self.spatial_return_button.setObjectName("FinalShellSpatialReturnButton")
        self.spatial_return_button.setToolTip("返回父蓝图的活体任务空间")
        self.spatial_return_button.clicked.connect(self.spatial_return_requested)
        self.spatial_return_button.hide()
        top.addWidget(self.spatial_return_button, 0)
        self.task_spatial_view_button = QToolButton(self.top_bar)
        self.task_spatial_view_button.setObjectName("FinalShellTaskSpatialViewButton")
        self.task_spatial_view_button.setText("任务空间")
        self.task_spatial_view_button.setCheckable(True)
        self.task_spatial_view_button.setToolTip("切换到活体细胞式空间任务工作台")
        self.task_spatial_view_button.clicked.connect(
            lambda _checked=False: self.workspace_view_requested.emit("spatial")
        )
        top.addWidget(self.task_spatial_view_button, 0)
        self.node_canvas_view_button = QToolButton(self.top_bar)
        self.node_canvas_view_button.setObjectName("FinalShellNodeCanvasViewButton")
        self.node_canvas_view_button.setText("节点画布")
        self.node_canvas_view_button.setCheckable(True)
        self.node_canvas_view_button.setChecked(True)
        self.node_canvas_view_button.setToolTip("切换到传统 Blueprint 节点画布")
        self.node_canvas_view_button.clicked.connect(
            lambda _checked=False: self.workspace_view_requested.emit("canvas")
        )
        top.addWidget(self.node_canvas_view_button, 0)
        self.quick_switch_button = QPushButton("全局搜索", self.top_bar)
        self.quick_switch_button.setObjectName("FinalShellQuickSwitchButton")
        self.quick_switch_button.setAccessibleName("搜索当前工作区的文档、实例、节点、资源、运行与故障")
        self.quick_switch_button.setToolTip("全局搜索（Ctrl+K）；Ctrl+F 继续用于节点库局部搜索")
        self.quick_switch_button.clicked.connect(self.quick_switch_requested)
        top.addWidget(self.quick_switch_button, 0)
        self.window_button = QToolButton(self.top_bar)
        self.window_button.setObjectName("FinalShellWindowButton")
        self.window_button.setText("窗口")
        self.window_button.setToolTip("打开、关闭或重置工作台浮动面板")
        self.window_button.setPopupMode(QToolButton.InstantPopup)
        self.window_menu = QMenu(self.window_button)
        self.window_button.setMenu(self.window_menu)
        self.window_panel_separator = self.window_menu.addSeparator()
        self.reset_overlay_action = self.window_menu.addAction("重置全部面板位置与大小")
        self.reset_overlay_action.triggered.connect(self.reset_overlay_geometry)
        self.close_overlay_action = self.window_menu.addAction("关闭全部面板")
        self.close_overlay_action.triggered.connect(
            lambda _checked=False: self.close_all_drawers(animate=False)
        )
        top.addWidget(self.window_button, 0)
        self.mode_label = QLabel("EDIT", self.top_bar)
        self.mode_label.setObjectName("FinalShellModeLabel")
        self.mode_label.setToolTip("同空间 Edit / Run / Debug 模式")
        top.addWidget(self.mode_label, 0)
        self.global_status_label = QLabel("空闲", self.top_bar)
        self.global_status_label.setObjectName("FinalShellGlobalStatus")
        top.addWidget(self.global_status_label, 0)
        self.runtime_island_host = QWidget(self.top_bar)
        self.runtime_island_layout = QHBoxLayout(self.runtime_island_host)
        self.runtime_island_layout.setContentsMargins(0, 0, 0, 0)
        self.runtime_island_layout.setSpacing(0)
        top.addWidget(self.runtime_island_host, 0)
        root.addWidget(self.top_bar, 0)

        self.body = QFrame(self)
        self.body.setObjectName("FinalWorkbenchBody")
        body = QHBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.left_region = QFrame(self.body)
        self.left_region.setObjectName("FinalWorkbenchLeftRegion")
        self.left_region.setMinimumWidth(72)
        self.left_region.setMaximumWidth(190)
        left = QVBoxLayout(self.left_region)
        left.setContentsMargins(4, 6, 4, 6)
        left.setSpacing(5)
        if navigation_corner is not None:
            navigation_corner.setParent(self.left_region)
            left.addWidget(navigation_corner, 0)
        self.project_button = QPushButton("项目空间", self.left_region)
        self.project_button.setObjectName("FinalShellProjectSpaceButton")
        self.project_button.setAccessibleName("进入项目空间")
        self.project_button.clicked.connect(self.project_space_requested)
        self.module_button = QPushButton("模块空间", self.left_region)
        self.module_button.setObjectName("FinalShellModuleSpaceButton")
        self.module_button.setAccessibleName("进入当前项目模块空间")
        self.module_button.clicked.connect(self.module_space_requested)
        if self.graphcanvas_only:
            self.project_button.hide()
            self.module_button.hide()
        else:
            left.addWidget(self.project_button, 0)
            left.addWidget(self.module_button, 0)
        self.left_panel_buttons = QVBoxLayout()
        self.left_panel_buttons.setSpacing(4)
        left.addLayout(self.left_panel_buttons)
        self.left_stack = WorkbenchPanelStack("FinalWorkbenchLeftStack", self.left_region)
        self.left_stack.hide()
        left.addStretch(1)
        body.addWidget(self.left_region, 0)

        self.center_region = QFrame(self.body)
        self.center_region.setObjectName("FinalWorkbenchCenterRegion")
        self.center_region.installEventFilter(self)
        center = QVBoxLayout(self.center_region)
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(0)
        base_widget.setParent(self.center_region)
        center.addWidget(base_widget, 1)
        self.run_failure_notice = RunFailureNotice(self.center_region)
        # The inspector keeps the compatibility name ``contextual_surface`` because
        # scene-selection callers address it as the authoritative contextual target.
        # Every normal product panel receives a separate host in ``add_panel`` so
        # minimap/details/debug/etc. can remain open simultaneously and keep their
        # own geometry.
        self.contextual_surface = ContextualSurfaceHost(self.center_region)
        self.contextual_surface.setObjectName("ContextualSurfaceHost_inspector")
        self.contextual_surface.close_requested.connect(self.clear_contextual_target)
        self.contextual_surface.geometry_changed.connect(lambda _state: None)
        self.contextual_surface.visibility_changed.connect(
            lambda visible: self.panel_visibility_changed.emit("inspector", bool(visible))
        )
        self.contextual_surface.add_surface("inspector", "Inspector", inspector_host)
        self._overlay_hosts["inspector"] = self.contextual_surface
        self._overlay_default_sizes["inspector"] = (460, 600)
        self._overlay_default_corners["inspector"] = "right_top"
        body.addWidget(self.center_region, 1)

        self.right_region = QFrame(self.body)
        self.right_region.setObjectName("FinalWorkbenchRightRegion")
        self.right_region.setMinimumWidth(0)
        self.right_region.setMaximumWidth(0)
        right = QVBoxLayout(self.right_region)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        self.right_stack = WorkbenchPanelStack("FinalWorkbenchRightProviderStack", self.right_region)
        right.addWidget(self.right_stack, 1)
        self.right_stack.hide()
        self.right_region.hide()
        body.addWidget(self.right_region, 0)
        root.addWidget(self.body, 1)

        self.bottom_region = QFrame(self)
        self.bottom_region.setObjectName("FinalWorkbenchBottomRegion")
        bottom = QVBoxLayout(self.bottom_region)
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(0)
        self.runtime_summary_bar = QFrame(self.bottom_region)
        self.runtime_summary_bar.setObjectName("FinalWorkbenchRuntimeSummaryBar")
        summary = QHBoxLayout(self.runtime_summary_bar)
        summary.setContentsMargins(8, 2, 8, 2)
        summary.setSpacing(8)
        self.runtime_summary_label = QLabel("运行摘要：空闲", self.runtime_summary_bar)
        self.runtime_summary_label.setObjectName("FinalShellRuntimeSummary")
        summary.addWidget(self.runtime_summary_label, 1)
        self.trace_navigation_label = QLabel("Trace：—", self.runtime_summary_bar)
        self.trace_navigation_label.setObjectName("FinalShellTraceNavigation")
        summary.addWidget(self.trace_navigation_label, 0)
        self.diagnostics_status_label = QLabel("诊断：就绪", self.runtime_summary_bar)
        self.diagnostics_status_label.setObjectName("FinalShellDiagnosticsStatus")
        summary.addWidget(self.diagnostics_status_label, 0)
        bottom.addWidget(self.runtime_summary_bar, 0)
        self.bottom_stack = WorkbenchPanelStack("FinalWorkbenchBottomStack", self.bottom_region)
        self.bottom_stack.hide()
        self.runtime_summary_bar.setMaximumHeight(30)
        root.addWidget(self.bottom_region, 0)

        for stack in (self.left_stack, self.right_stack, self.bottom_stack):
            stack.panel_visibility_changed.connect(self.panel_visibility_changed)
            stack.current_panel_changed.connect(self.current_panel_changed)

        self.setStyleSheet(
            """
            QWidget#FinalWorkbenchShell { background: palette(window); }
            QFrame#FinalWorkbenchTopBar, QFrame#FinalWorkbenchRuntimeSummaryBar {
                background: palette(alternate-base);
                border: 1px solid palette(mid);
            }
            QFrame#FinalWorkbenchTopBar { border-left: 0; border-right: 0; border-top: 0; }
            QFrame#FinalWorkbenchRuntimeSummaryBar { border-left: 0; border-right: 0; border-bottom: 0; }
            QFrame#FinalWorkbenchLeftRegion, QFrame#FinalWorkbenchRightRegion {
                background: palette(window);
                border: 1px solid palette(mid);
                border-top: 0;
                border-bottom: 0;
            }
            QFrame#FinalWorkbenchLeftRegion { border-left: 0; }
            QFrame#FinalWorkbenchRightRegion { border-right: 0; }
            QLabel#FinalShellModeLabel {
                border: 1px solid palette(highlight);
                border-radius: 8px;
                padding: 3px 8px;
                font-weight: 600;
            }
            QLabel#FinalShellGlobalStatus, QLabel#FinalShellRuntimeSummary,
            QLabel#FinalShellTraceNavigation, QLabel#FinalShellDiagnosticsStatus {
                color: palette(mid);
            }
            QPushButton#FinalShellProjectSpaceButton,
            QPushButton#FinalShellModuleSpaceButton,
            QPushButton#FinalShellQuickSwitchButton,
            QPushButton[objectName^="FinalShellPanelButton_"] {
                min-height: 28px;
                border-radius: 9px;
                border: 1px solid palette(mid);
                padding: 4px 9px;
                text-align: left;
            }
            QPushButton#FinalShellQuickSwitchButton { text-align: center; }
            QPushButton:focus { border: 2px solid palette(highlight); }
            """
        )
        self.reset_default_layout()

    def _active_snapshot_surface(self) -> tuple[str, ContextualSurfaceHost | None]:
        """Return the current independent panel host for compatibility snapshots.

        V4.313 normal product panels no longer share ``self.contextual_surface``;
        that name is reserved for the inspector target.  Historical accessibility
        and continuous-workspace snapshots still expose one ``contextual`` slot,
        so it must follow the most recently active independent overlay host and
        only fall back to the inspector when no normal panel is active.
        """

        panel_key = self.active_panel_key()
        if panel_key:
            host = self._overlay_hosts.get(panel_key)
            if host is not None and host.is_logically_visible():
                return panel_key, host
        if self.contextual_surface.is_logically_visible():
            return self.contextual_surface.active_key, self.contextual_surface
        return "", None

    def accessibility_snapshot(self) -> dict[str, object]:
        active_key, active_host = self._active_snapshot_surface()
        return {
            "accessible_name": self.accessibleName(),
            "description": self.accessibleDescription(),
            "mode": self.mode_label.text(),
            "global_status": self.global_status_label.text(),
            "contextual_surface": active_key,
            "contextual_visible": bool(
                active_host is not None and active_host.is_logically_visible()
            ),
            "visible_panels": self.visible_panel_keys(),
            "contextual_description": (
                active_host.accessibleDescription() if active_host is not None else ""
            ),
            "inspector_surface": self.contextual_surface.active_key,
            "inspector_visible": self.contextual_surface.is_logically_visible(),
            "project_button": self.project_button.accessibleName(),
            "module_button": self.module_button.accessibleName(),
            "quick_switch": self.quick_switch_button.accessibleName(),
        }

    def _stack_for_side(self, side: str) -> WorkbenchPanelStack:
        if side == "left":
            return self.left_stack
        if side == "right":
            return self.right_stack
        if side == "bottom":
            return self.bottom_stack
        raise ValueError(f"unsupported final-shell side: {side}")

    def set_runtime_island(self, widget: QWidget) -> None:
        self._runtime_island = widget
        widget.setParent(self.runtime_island_host)
        self.runtime_island_layout.addWidget(widget, 0)
        widget.show()
        self._sync_runtime_island_density()

    def add_panel(
        self,
        key: str,
        label: str,
        widget: QWidget,
        *,
        side: str,
        default_size: tuple[int, int] | None = None,
        default_corner: str = "",
    ) -> None:
        normalized = str(key or "").strip()
        if not normalized:
            raise ValueError("panel key must not be empty")
        if normalized in self._entries or normalized in self._overlay_hosts:
            raise ValueError(f"duplicate panel key: {normalized}")
        if side not in {"left", "right"}:
            raise ValueError(f"unsupported final-shell overlay side: {side}")
        entry = _PanelEntry(
            normalized, str(label or normalized), side, widget, len(self._entries)
        )
        self._entries[normalized] = entry

        host = ContextualSurfaceHost(self.center_region)
        host.setObjectName(f"ContextualSurfaceHost_{normalized}")
        host.close_requested.connect(
            lambda panel_key=normalized: self._close_overlay_panel(panel_key)
        )
        host.visibility_changed.connect(
            lambda visible, panel_key=normalized: self._on_overlay_visibility_changed(
                panel_key, bool(visible)
            )
        )
        host.geometry_changed.connect(lambda _state: None)
        host.add_surface(normalized, entry.label, widget)
        self._overlay_hosts[normalized] = host
        fallback_size = (390, 560) if side == "left" else (480, 600)
        self._overlay_default_sizes[normalized] = tuple(default_size or fallback_size)
        self._overlay_default_corners[normalized] = str(
            default_corner or ("left_top" if side == "left" else "right_top")
        )

        button = QPushButton(entry.label, self.left_region)
        button.setObjectName(f"FinalShellPanelButton_{normalized}")
        button.clicked.connect(
            lambda _checked=False, panel_key=normalized: self.toggle_panel(panel_key)
        )
        self.left_panel_buttons.addWidget(button, 0)

        action = QAction(entry.label, self.window_menu)
        self.window_menu.insertAction(self.window_panel_separator, action)
        action.setCheckable(True)
        action.toggled.connect(
            lambda checked=False, panel_key=normalized: self._set_panel_action_visible(
                panel_key, bool(checked)
            )
        )
        self._panel_menu_actions[normalized] = action

    def panel(self, key: str) -> QWidget | None:
        entry = self._entries.get(str(key or ""))
        return entry.widget if entry is not None else None

    def panel_host(self, key: str) -> ContextualSurfaceHost | None:
        return self._overlay_hosts.get(str(key or ""))

    def panel_menu_actions(self) -> dict[str, QAction]:
        return dict(self._panel_menu_actions)

    def panel_keys(self) -> list[str]:
        return [
            item.key
            for item in sorted(self._entries.values(), key=lambda item: item.order)
        ]

    def visible_panel_keys(self) -> list[str]:
        return [key for key in self.panel_keys() if self.is_panel_visible(key)]

    @staticmethod
    def _subtract_overlay_rect(source: QRect, obstacle: QRect) -> list[QRect]:
        """Return free rectangles from ``source`` after one overlay intersection.

        This is pure workspace geometry.  It never traverses a Provider QObject
        tree and never changes panel or canvas ownership.
        """

        intersection = source.intersected(obstacle)
        if intersection.isEmpty():
            return [QRect(source)]
        sx1, sy1 = source.x(), source.y()
        sx2, sy2 = sx1 + source.width(), sy1 + source.height()
        ix1, iy1 = intersection.x(), intersection.y()
        ix2, iy2 = ix1 + intersection.width(), iy1 + intersection.height()
        pieces: list[QRect] = []
        candidates = (
            QRect(sx1, sy1, sx2 - sx1, iy1 - sy1),
            QRect(sx1, iy2, sx2 - sx1, sy2 - iy2),
            QRect(sx1, iy1, ix1 - sx1, iy2 - iy1),
            QRect(ix2, iy1, sx2 - ix2, iy2 - iy1),
        )
        for rect in candidates:
            if rect.width() > 0 and rect.height() > 0:
                pieces.append(rect)
        return pieces

    def visible_overlay_rects_for(self, target: QWidget) -> list[QRect]:
        """Map visible, stable top-level overlay hosts into ``target`` space."""

        rects: list[QRect] = []
        seen: set[int] = set()
        for host in self._overlay_hosts.values():
            identity = id(host)
            if identity in seen:
                continue
            seen.add(identity)
            if not host.is_logically_visible():
                continue
            # Overlay hosts and the canvas viewport are siblings below
            # ``center_region``. QWidget.mapFrom(parent, ...) only accepts an
            # ancestor and emits a Qt warning for this topology, so bridge the
            # two stable coordinate spaces through global coordinates.
            origin = target.mapFromGlobal(host.mapToGlobal(QPoint(0, 0)))
            rect = QRect(origin, host.size()).intersected(target.rect())
            if not rect.isEmpty():
                rects.append(rect)
        return rects

    def suggest_canvas_creation_viewport_point(self, canvas: QWidget) -> QPoint | None:
        """Choose a visible authoring point without moving any overlay or camera.

        Panel- and menu-triggered creation uses the centre of the largest
        currently unobscured viewport region. Explicit canvas gestures already
        provide their exact scene position and do not call this method. A stale
        pointer captured while the cursor leaves the canvas for a panel must not
        become the next node's authoring position.
        """

        viewport_getter = getattr(canvas, "viewport", None)
        if not callable(viewport_getter):
            return None
        viewport = viewport_getter()
        if viewport is None:
            return None
        canvas_rect = viewport.rect()
        if canvas_rect.isEmpty():
            return None
        overlays = self.visible_overlay_rects_for(viewport)
        transform_getter = getattr(canvas, "transform", None)
        scale = 1.0
        if callable(transform_getter):
            try:
                scale = max(0.05, float(transform_getter().m11() or 1.0))
            except (AttributeError, TypeError, ValueError):
                scale = 1.0
        half_node_width = max(32, int(round(112.0 * scale)))
        half_node_height = max(24, int(round(46.0 * scale)))

        free_rects = [QRect(canvas_rect)]
        for overlay in overlays:
            next_rects: list[QRect] = []
            for free_rect in free_rects:
                next_rects.extend(self._subtract_overlay_rect(free_rect, overlay))
            free_rects = next_rects or free_rects
        candidates = [rect for rect in free_rects if rect.width() >= 80 and rect.height() >= 60]
        if not candidates:
            return canvas_rect.center()
        best = max(
            candidates,
            key=lambda rect: (rect.width() * rect.height(), rect.width(), rect.height()),
        )
        horizontal_inset = max(24, half_node_width)
        vertical_inset = max(24, half_node_height)
        safe = best.adjusted(
            horizontal_inset,
            vertical_inset,
            -horizontal_inset,
            -vertical_inset,
        )
        return (safe if not safe.isEmpty() else best).center()

    def _on_overlay_visibility_changed(self, key: str, visible: bool) -> None:
        if visible:
            if key in self._overlay_open_order:
                self._overlay_open_order.remove(key)
            self._overlay_open_order.append(key)
        elif key in self._overlay_open_order:
            self._overlay_open_order.remove(key)
        self.panel_visibility_changed.emit(key, bool(visible))
        self._sync_panel_menu_actions()

    def _close_overlay_panel(self, key: str) -> None:
        self.hide_panel(key)
        current = self.contextual_target_store.snapshot()
        if current.provider_key == str(key or ""):
            self.contextual_target_store.clear()

    def _set_panel_action_visible(self, key: str, visible: bool) -> None:
        if visible:
            self.show_panel(key)
        else:
            self.hide_panel(key)

    def toggle_panel(self, key: str) -> bool:
        if self.is_panel_visible(key):
            return self.hide_panel(key)
        return self.show_panel(key)

    def show_panel(self, key: str, *, animate: bool = False) -> bool:
        del animate
        entry = self._entries.get(str(key or ""))
        host = self._overlay_hosts.get(str(key or ""))
        if entry is None or host is None:
            return False
        target = self._manual_surface_target(entry.key, entry.label)
        changed = host.show_surface(entry.key, target=target)
        if entry.key in self._overlay_open_order:
            self._overlay_open_order.remove(entry.key)
        self._overlay_open_order.append(entry.key)
        self._position_overlay_host(entry.key)
        host.raise_()
        self.current_panel_changed.emit(entry.key)
        self._sync_panel_menu_actions()
        return bool(changed)

    def hide_panel(self, key: str, *, animate: bool = False) -> bool:
        del animate
        entry = self._entries.get(str(key or ""))
        host = self._overlay_hosts.get(str(key or ""))
        if entry is None or host is None:
            return False
        if host.is_logically_visible():
            host.clear()
        if entry.key in self._overlay_open_order:
            self._overlay_open_order.remove(entry.key)
        self._sync_panel_menu_actions()
        return True

    def is_panel_visible(self, key: str) -> bool:
        host = self._overlay_hosts.get(str(key or ""))
        return bool(host is not None and host.is_logically_visible())

    def active_panel_key(self, side: str | None = None) -> str:
        for key in reversed(self._overlay_open_order):
            entry = self._entries.get(key)
            if entry is None or not self.is_panel_visible(key):
                continue
            if side is None or entry.side == side:
                return key
        return ""

    def raise_visible_overlays(self) -> None:
        """Restore overlay z-order after the central document surface is raised.

        Authoring refreshes may legitimately focus/raise the existing
        DocumentWorkspace.  Overlay visibility and geometry are independent UI
        facts, so the visible hosts must then be raised again without being
        closed, recreated or repositioned.
        """

        if (
            self._workspace_view_mode == "spatial"
            and self._task_spatial_workspace is not None
            and not self._task_spatial_workspace.isHidden()
        ):
            self._task_spatial_workspace.raise_()
        for key in tuple(self._overlay_open_order):
            host = self._overlay_hosts.get(key)
            if host is not None and host.is_logically_visible():
                host.raise_()
        if self.contextual_surface.is_logically_visible():
            self.contextual_surface.raise_()
        if not self.run_failure_notice.isHidden():
            self.run_failure_notice.raise_()

    def set_side_pinned(self, side: str, pinned: bool) -> None:
        if side not in self._pinned_by_side:
            raise ValueError(f"unsupported final-shell side: {side}")
        self._pinned_by_side[side] = bool(pinned)

    def is_side_pinned(self, side: str) -> bool:
        return bool(self._pinned_by_side.get(side, False))

    def close_side(self, side: str, *, animate: bool = False) -> None:
        del animate
        for key in tuple(self.visible_panel_keys()):
            entry = self._entries.get(key)
            if entry is not None and entry.side == side:
                self.hide_panel(key)

    def close_all_drawers(self, *, animate: bool = False) -> None:
        del animate
        for key in tuple(self.visible_panel_keys()):
            self.hide_panel(key)
        self.clear_contextual_target()

    def close_unpinned_drawers(self, *, animate: bool = True) -> bool:
        del animate
        changed = False
        for key in tuple(self.visible_panel_keys()):
            entry = self._entries.get(key)
            if entry is None or self.is_side_pinned(entry.side):
                continue
            self.hide_panel(key)
            changed = True
        return changed

    def reset_default_layout(self) -> None:
        self.close_all_drawers(animate=False)
        for side in self._pinned_by_side:
            self._pinned_by_side[side] = False
        self.left_region.setMaximumWidth(190)
        self.right_region.setMaximumWidth(0)
        self.bottom_region.setMaximumHeight(self.runtime_summary_bar.sizeHint().height() + 2)
        for host in self._overlay_hosts.values():
            host.reset_manual_geometry()
        self._overlay_open_order.clear()
        self._sync_runtime_island_density()
        self._sync_panel_menu_actions()

    def export_state(self) -> dict[str, Any]:
        return {
            "schema_version": FINAL_SHELL_LAYOUT_SCHEMA,
            "visible_panels": self.visible_panel_keys(),
            "panel_geometries": {
                key: host.geometry_state()
                for key, host in self._overlay_hosts.items()
                if key != "inspector"
            },
            "inspector_visible": self.contextual_surface.is_logically_visible(),
            "inspector_geometry": self.contextual_surface.geometry_state(),
            "pinned_by_side": dict(self._pinned_by_side),
            "legacy_default_routes_retired": True,
            "scene_dominant_default": True,
            # Compatibility projection for readers that only understand V4.313
            # Hotfix1's single contextual-surface state.
            "contextual_surface": self.active_panel_key(),
            "contextual_surface_geometry": (
                self._overlay_hosts[self.active_panel_key()].geometry_state()
                if self.active_panel_key() in self._overlay_hosts
                else self.contextual_surface.geometry_state()
            ),
        }

    def restore_state(self, state: Any) -> bool:
        if not isinstance(state, dict):
            return False
        schema = str(state.get("schema_version") or "")
        if schema == FINAL_SHELL_LAYOUT_SCHEMA:
            self.reset_default_layout()
            geometries = state.get("panel_geometries", {})
            if isinstance(geometries, dict):
                for key, value in geometries.items():
                    host = self._overlay_hosts.get(str(key))
                    if host is not None:
                        host.restore_geometry_state(value)
            self.contextual_surface.restore_geometry_state(state.get("inspector_geometry"))
            visible = state.get("visible_panels", [])
            if isinstance(visible, list):
                for key in visible:
                    if str(key) in self._entries:
                        self.show_panel(str(key))
            if bool(state.get("inspector_visible", False)):
                self.show_contextual_inspector()
            pinned = state.get("pinned_by_side", {})
            if isinstance(pinned, dict):
                for side in self._pinned_by_side:
                    self._pinned_by_side[side] = bool(pinned.get(side, False))
            return True

        if schema in {
            "canvas_first_resizable_overlay_workbench_shell_v0_3",
            "final_living_cell_workbench_shell_v0_1",
            "final_living_cell_workbench_shell_v0_2",
        }:
            # One-way migration from the former shared host: restore its one
            # visible provider into that provider's new independent host.
            self.reset_default_layout()
            key = str(state.get("contextual_surface") or "")
            if not key:
                current = state.get("current")
                visible = state.get("visible")
                if isinstance(current, dict) and isinstance(visible, dict):
                    for side in ("left", "right", "bottom"):
                        candidate = str(current.get(side) or "")
                        rows = visible.get(side, [])
                        if candidate and isinstance(rows, list) and candidate in rows:
                            key = candidate
                            break
            if key in self._entries:
                host = self._overlay_hosts[key]
                host.restore_geometry_state(state.get("contextual_surface_geometry"))
                self.show_panel(key)
            elif key == "inspector":
                self.contextual_surface.restore_geometry_state(
                    state.get("contextual_surface_geometry")
                )
                self.show_contextual_inspector()
            pinned = state.get("pinned_by_side", {})
            if isinstance(pinned, dict):
                for side in self._pinned_by_side:
                    self._pinned_by_side[side] = bool(pinned.get(side, False))
            return True

        if schema in {"auto_hide_overlay_workbench_v0_1", "auto_hide_overlay_workbench_v0_2"}:
            self.reset_default_layout()
            active = state.get("active_by_side", {})
            open_sides = state.get("open_sides")
            if not isinstance(open_sides, list):
                legacy_open = str(state.get("open_side") or "")
                open_sides = [legacy_open] if legacy_open else []
            if isinstance(active, dict):
                for side in ("left", "right", "bottom"):
                    if side not in {str(item) for item in open_sides}:
                        continue
                    key = str(active.get(side) or "")
                    if key in self._entries:
                        self.show_panel(key)
            return True
        return False

    @property
    def contextual_target(self) -> ContextualWorkbenchTarget:
        return self.contextual_target_store.snapshot()

    def show_contextual_inspector(self) -> bool:
        target = self._manual_surface_target(
            "inspector", "统一 Inspector", ContextualSurfaceKind.INSPECTOR, publish=True
        )
        changed = self.contextual_surface.show_surface("inspector", target=target)
        self._position_overlay_host("inspector")
        return bool(changed)

    def _manual_surface_target(
        self,
        provider_key: str,
        title: str,
        surface_kind: ContextualSurfaceKind = ContextualSurfaceKind.PROVIDER,
        *,
        publish: bool = False,
    ) -> ContextualWorkbenchTarget:
        """Build presentation metadata without coupling independent panel state.

        Only the inspector/scene contextual target is published into the single
        target store.  Manually opened product panels retain their own host state
        and must not overwrite one another merely because several are visible.
        """

        current = self.contextual_target_store.snapshot()
        target = ContextualWorkbenchTarget(
            schema=CONTEXTUAL_WORKBENCH_COMPOSITION_SCHEMA,
            contract=CONTEXTUAL_WORKBENCH_COMPOSITION_CONTRACT,
            revision=0,
            project_id=current.project_id,
            source_document_id=current.source_document_id,
            module_id=current.module_id,
            editor_target="manual_contextual_provider",
            surface_kind=surface_kind,
            provider_key=str(provider_key or ""),
            title=str(title or provider_key or "上下文表面"),
            subtitle="现有能力 Provider",
            identity_label=(
                f"surface={provider_key}"
                + (f" · project={current.project_id}" if current.project_id else " · scope=global")
            ),
            availability=ContextualTargetAvailability.AVAILABLE,
            target_document_id=current.target_document_id,
            target_blueprint_path=current.target_blueprint_path,
        )
        return self.contextual_target_store.publish(target) if publish else target

    # Compatibility alias retained for historical callers.  Manual panels no
    # longer publish into the shared target store.
    def _publish_manual_surface_target(
        self,
        provider_key: str,
        title: str,
        surface_kind: ContextualSurfaceKind = ContextualSurfaceKind.PROVIDER,
    ) -> ContextualWorkbenchTarget:
        return self._manual_surface_target(
            provider_key, title, surface_kind, publish=True
        )

    def apply_contextual_target(self, target: ContextualWorkbenchTarget) -> ContextualWorkbenchTarget:
        published = self.contextual_target_store.publish(target)
        if not published.available:
            self.contextual_surface.show_unavailable(published)
            self._position_overlay_host("inspector")
        elif published.surface_kind is ContextualSurfaceKind.BLUEPRINT:
            self.contextual_surface.clear()
        elif published.provider_key in self._entries:
            key = published.provider_key
            host = self._overlay_hosts[key]
            host.show_surface(key, target=published)
            if key in self._overlay_open_order:
                self._overlay_open_order.remove(key)
            self._overlay_open_order.append(key)
            self._position_overlay_host(key)
            self._sync_panel_menu_actions()
        elif published.provider_key == "inspector":
            self.contextual_surface.show_surface("inspector", target=published)
            self._position_overlay_host("inspector")
        else:
            self.contextual_surface.show_unavailable(published)
            self._position_overlay_host("inspector")
        return published

    def clear_contextual_surface(self) -> None:
        self.contextual_surface.clear()

    def clear_contextual_target(self) -> ContextualWorkbenchTarget:
        """Clear only the authoritative inspector target.

        Independently opened product panels remain visible until their own close
        buttons or panel actions close them.
        """

        published = self.contextual_target_store.clear()
        self.contextual_surface.clear()
        return published

    def _default_overlay_rect(self, key: str) -> tuple[int, int, int, int]:
        host = self._overlay_hosts[key]
        margin = 12
        available = self.center_region.rect().adjusted(margin, margin, -margin, -margin)
        desired_width, desired_height = self._overlay_default_sizes.get(key, (480, 600))
        width = min(max(300, int(desired_width)), max(300, available.width()))
        height = min(max(240, int(desired_height)), max(240, available.height()))
        corner = self._overlay_default_corners.get(key, "right_top")
        if corner.startswith("left"):
            x = available.left()
        else:
            x = available.right() - width + 1
        if corner.endswith("bottom"):
            y = available.bottom() - height + 1
        else:
            entry = self._entries.get(key)
            order = entry.order if entry is not None else 0
            cascade = min(96, max(0, order * 18))
            y = min(available.bottom() - height + 1, available.top() + cascade)
        return x, y, width, height

    def _position_overlay_host(self, key: str) -> None:
        host = self._overlay_hosts.get(str(key or ""))
        if host is None or not host.is_logically_visible():
            return
        if host.has_manual_geometry:
            host.constrain_to_parent()
            host.raise_()
            return
        host.setGeometry(*self._default_overlay_rect(key))
        host.constrain_to_parent()
        host.raise_()

    def _position_contextual_surface(self) -> None:
        # Compatibility hook for older callers; only the inspector owns this name.
        self._position_overlay_host("inspector")

    def reset_overlay_geometry(self) -> None:
        for key, host in self._overlay_hosts.items():
            host.reset_manual_geometry()
            self._position_overlay_host(key)

    def _sync_panel_menu_actions(self) -> None:
        for key, action in self._panel_menu_actions.items():
            checked = self.is_panel_visible(key)
            if bool(action.isChecked()) == checked:
                continue
            action.blockSignals(True)
            action.setChecked(checked)
            action.blockSignals(False)

    def continuous_workspace_snapshot(self) -> dict[str, Any]:
        """Return presentation-only facts for V4.294 validation.

        The snapshot observes geometry and provider lifecycle only.  It owns no
        navigation, project or runtime truth.
        """

        center_width = max(0, self.center_region.width())
        body_width = max(1, self.body.width())
        visible_keys = self.visible_panel_keys()
        bounded = all(
            self.center_region.rect().contains(self._overlay_hosts[key].geometry())
            for key in visible_keys
        ) and (
            not self.contextual_surface.is_logically_visible()
            or self.center_region.rect().contains(self.contextual_surface.geometry())
        )
        active_key, active_host = self._active_snapshot_surface()
        return {
            "schema": "continuous_workspace_l0_l2_depth_v0_1",
            "scene_dominant_default": True,
            "center_width": center_width,
            "body_width": body_width,
            "center_width_ratio": float(center_width) / float(body_width),
            "left_region_width": self.left_region.width(),
            "right_region_visible": self.right_region.isVisible(),
            "contextual_surface_active": active_key,
            "contextual_surface_logically_visible": bool(
                active_host is not None and active_host.is_logically_visible()
            ),
            "contextual_surface_bounded": bounded,
            "visible_overlay_panels": visible_keys,
            "independent_overlay_host_count": len(self._overlay_hosts),
            "inspector_surface_active": self.contextual_surface.active_key,
            "inspector_surface_logically_visible": self.contextual_surface.is_logically_visible(),
            "legacy_default_routes_retired": True,
        }

    def set_mode_projection(self, projection: object | None) -> None:
        mode = str(getattr(getattr(projection, "mode", None), "value", "EDIT") or "EDIT")
        label = str(getattr(projection, "status_label", "") or mode)
        self.mode_label.setText(label)
        self.mode_label.setProperty("mode", mode)
        self.mode_label.style().unpolish(self.mode_label)
        self.mode_label.style().polish(self.mode_label)

    def set_runtime_summary(
        self,
        *,
        running: bool,
        label: str,
        state: str,
        run_id: str = "",
        current_node: str = "",
    ) -> None:
        normalized_state = str(state or ("running" if running else "idle"))
        finalizing_labels = {
            "finalizing": "执行结束，正在收尾",
            "finalizing_succeeded": "执行成功，正在收尾",
            "finalizing_failed": "执行失败，正在收尾",
            "finalizing_cancelled": "已取消，正在收尾",
            "finalizing_stopped": "已停止，正在收尾",
        }
        finalizing = normalized_state.startswith("finalizing")
        display_state = finalizing_labels.get(normalized_state, normalized_state)
        self.global_status_label.setText(display_state)
        run_text = f" · run_id={run_id}" if run_id else ""
        self.runtime_summary_label.setText(
            f"运行摘要：{label or '-'} · {display_state}{run_text}"
        )
        self.trace_navigation_label.setText(
            f"Trace：{current_node or '—'}"
        )
        self.diagnostics_status_label.setText(
            "诊断：收尾中" if finalizing else ("诊断：运行中" if running else "诊断：就绪")
        )

    def _sync_runtime_island_density(self) -> None:
        island = self._runtime_island
        if island is None:
            return
        setter = getattr(island, "set_compact", None)
        if callable(setter):
            setter(self.width() < 1180)

    def set_spatial_task_workspace(self, widget: QWidget) -> None:
        """Mount the Living-Cell Spatial Task Workspace inside center_region without replacing GraphCanvas."""
        widget.setParent(self.center_region)
        widget.setGeometry(self.center_region.rect())
        widget.hide()
        self._task_spatial_workspace = widget

    def set_workspace_view_mode(self, mode: str) -> None:
        target = "spatial" if str(mode or "") == "spatial" and self._task_spatial_workspace is not None else "canvas"
        self._workspace_view_mode = target
        self.task_spatial_view_button.setChecked(target == "spatial")
        self.node_canvas_view_button.setChecked(target == "canvas")
        if self._task_spatial_workspace is not None:
            if target == "spatial":
                self._task_spatial_workspace.setGeometry(self.center_region.rect())
                self._task_spatial_workspace.show()
                self._task_spatial_workspace.raise_()
                self.raise_visible_overlays()
            else:
                self._task_spatial_workspace.hide()

    def is_spatial_task_workspace_visible(self) -> bool:
        return bool(self._task_spatial_workspace is not None and self._task_spatial_workspace.isVisible())

    def set_spatial_return_visible(self, visible: bool, *, label: str = "← 返回任务空间") -> None:
        self.spatial_return_button.setText(label)
        self.spatial_return_button.setVisible(bool(visible))

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.center_region and event.type() == QEvent.Resize:
            if self._task_spatial_workspace is not None:
                self._task_spatial_workspace.setGeometry(self.center_region.rect())
        return super().eventFilter(watched, event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_runtime_island_density()
        if self._task_spatial_workspace is not None:
            self._task_spatial_workspace.setGeometry(self.center_region.rect())
        for key in tuple(self._overlay_hosts):
            self._position_overlay_host(key)
        self.raise_visible_overlays()


__all__ = [
    "FINAL_WORKBENCH_SHELL_CONTRACT",
    "LEGACY_DEFAULT_ROUTE_RETIREMENT_CONTRACT",
    "FINAL_SHELL_LAYOUT_SCHEMA",
    "FinalWorkbenchShell",
]
