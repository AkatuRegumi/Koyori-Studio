from __future__ import annotations

from pathlib import Path
from datetime import datetime, timezone
from dataclasses import replace
import copy
import json
import math
import os
import re
import time
import uuid
from types import SimpleNamespace
from typing import Any, Iterable, Optional

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, QThread, QUrl, Slot, QMetaObject, QSettings, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QFont, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QDialog,
    QDialogButtonBox,
    QComboBox,
    QFormLayout,
    QInputDialog,
    QLineEdit,
    QApplication,
    QMainWindow,
    QMessageBox,
    QStatusBar,
    QMenu,
    QStyle,
    QSystemTrayIcon,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizeGrip,
)

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.companion_task_awareness import companion_run_event_facts
from automation_studio.koyori_companion_settings import publish_companion_event
from automation_studio.run_health_summary import format_run_health
from automation_studio.workbench_scheduled_run import (
    WorkbenchScheduledRun, scheduled_document_rejection,
    scheduled_run_rejection, scheduled_time_text, set_scheduled_run_sleep_prevention,
)
from automation_studio.expression_arbitration import ExpressionArbitrator
from automation_studio.expression_output import (
    DesktopNotificationExpressionChannel,
    ExpressionDispatcher,
    ExpressionKind,
    KoyoriExpression,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.resident_local_control import request_active_resident_run_command
from automation_studio.io_transport_resources import CaptureProviderRegistry, CaptureTransportResource
from automation_studio.scene_capture_authoring import build_scene_capture_authoring_catalog
from automation_studio.canonical_authoring_contract import (
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
    validate_blueprint_definition_document,
)
from automation_studio.nodes.port_compatibility import (
    input_port_accepts_multiple_edges,
    port_allows_new_authoring_edge,
    ports_type_compatible,
    validate_new_authoring_connection,
)
from automation_studio.instance_authoring_projection import (
    instance_port_spec,
    project_canonical_instances_for_authoring,
)
from automation_studio.hierarchical_authoring_address import HierarchicalAuthoringAddress
from automation_studio.canonical_interface_authoring import (
    apply_canonical_interface_definition,
    bind_interface_port_to_internal_endpoint,
    enumerate_internal_interface_endpoints,
    make_empty_canonical_interface,
    publish_internal_endpoint,
)
from automation_studio.canonical_parent_instance_authoring import (
    apply_canonical_parent_instance_creation,
    plan_canonical_parent_instance_creation,
)
from automation_studio.subblueprint_authoring import (
    new_blank_definition, adapt_ordinary_definition, unique_definition_path,
    publish_definition_and_plan, validate_adapted_boundary,
    validate_saved_definition_assets,
)
from automation_studio.ui_qt.dialogs.composition_authoring_dialogs import (
    CompositionResourcesDialog, ExecutionBudgetDialog,
)
from automation_studio.composition_resource_authoring import document_fingerprint, inspect_composition_resources
from automation_studio.visual_target_click_module_authoring import (
    create_visual_target_click_module,
)
from automation_studio.selected_graph_subblueprint_authoring import (
    apply_selected_graph_subblueprint_extraction,
    extract_selected_graph_to_subblueprint,
    format_extraction_error_zh,
    preflight_selected_graph_subblueprint_extraction,
    suggest_stable_module_id,
)
from automation_studio.dependency_closed_blueprint_clipboard import (
    BlueprintClipboardPayload,
    build_dependency_closed_clipboard,
    paste_dependency_closed_clipboard,
)
from automation_studio.shared_subblueprint_definition_authoring import (
    apply_instance_definition_rebind,
    copy_saved_child_definition,
    plan_instance_definition_rebind,
)
from automation_studio.hierarchical_authoring_compile import (
    AUTHORING_COMPILED,
    AUTHORING_DEPENDENCY_STALE,
    AUTHORING_DIRTY,
    AUTHORING_ERROR,
    AUTHORING_INTERFACE_STALE,
    AUTHORING_UNKNOWN,
    CHANGE_INTERFACE,
    CHANGE_NONE,
    CHANGE_PRESENTATION,
    CHANGE_SEMANTIC,
    BlueprintAuthoringCompileState,
    BlueprintAuthoringRevision,
    OpenBlueprintDependencyIndex,
    normalize_blueprint_path,
)
from automation_studio.blueprint_auto_layout import arrange_blueprint
from automation_studio.blueprint_v2 import (
    BlueprintV2Project,
    BlueprintV2Node,
    BlueprintV2Group,
    BlueprintV2Resource,
    BlueprintV2Edge,
    BlueprintV2Watcher,
    BlueprintV2Interface,
    BlueprintV2SubBlueprintRef,
    SubBlueprintInstance,
    make_blank_project,
    load_blueprint_v2,
    make_minimal_demo_project,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.project_module_authoring import (
    ProjectModuleAuthoringService,
    ProjectModuleDefinition,
    ProjectModuleReferenceError,
    ProjectModuleValidationError,
    effective_project_modules,
    project_module_id_for_node,
)
from automation_studio.project_editing_identity import (
    PROJECT_EDITING_IDENTITY_TOP_LEVEL_KEYS,
    has_explicit_project_editing_identity,
    materialize_project_editing_identity,
    require_project_uid,
)
from automation_studio.workspace_project import (
    MEMBER_STATE_MISSING,
    RELATION_DECLARED_NAVIGATION_REFERENCE,
    RELATION_DECLARED_RESOURCE_REFERENCE,
    WorkspaceRelinkError,
    WorkspaceValidationError,
    add_workspace_editing_relation,
    add_workspace_project_with_position,
    deterministic_ephemeral_workspace,
    new_workspace,
    reconcile_ephemeral_workspace,
    relink_missing_workspace_project,
    remove_workspace_editing_relation,
    remove_workspace_project,
    replace_missing_workspace_project_reference,
    set_workspace_project_position,
)

from automation_studio.project_spatial_layout import (
    ProjectSpatialLayoutAuthoringService,
    ProjectSpatialLayoutValidationError,
    deterministic_default_project_spatial_layout,
)
from automation_studio.blueprint_v2.auto_data_link import propose_auto_data_links
from automation_studio.nodes import (
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    NodeSpec,
    default_registry,
)
from automation_studio.nodes.task_flow import TASK_FLOW_SPEC_IDS
from automation_studio.runtime_plan import (
    RuntimePlan,
    analyze_runtime_service_requirements,
    compile_blueprint_v2_to_runtime_plan,
    build_ocr_backend_request,
    build_ocr_recognition_result,
    build_yolo_backend_request,
    build_yolo_recognition_result,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
    APPLICATION_MODE_LIVE_AUTO,
    COMMAND_CANCEL,
    COMMAND_PAUSE,
    COMMAND_RESUME,
    COMMAND_STOP,
    CanonicalApplicationRunOutcome,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunTicket,
    request_canonical_application_command,
    reserve_canonical_application_run,
    get_canonical_application_run_service,
    close_canonical_application_run_service,
)
from automation_studio.product_run_viewmodel import ProductRunViewModel
from automation_studio.product_failure_presentation import render_product_failure_diagnostics
from automation_studio.run_reports import CANONICAL_RUN_EVIDENCE_JSON
from automation_studio.run_storage_settings import load_run_storage_settings, resolve_canonical_run_output_dir
from automation_studio.resource_manager import (
    audit_project_resources,
    export_project_bundle,
    render_resource_audit_text,
    run_project_bundle_self_test,
    write_resource_audit,
)
from automation_studio.services import WindowInfo, WindowService
from automation_studio.services.input_service import resolve_bound_window_target_to_screen
from automation_studio.services.environment_check import run_environment_check
from automation_studio.global_watcher_contract import validate_global_watcher_definitions
from automation_studio.subblueprint_contract import (
    SUBBLUEPRINT_CALL_SPEC,
    audit_subblueprint_graph,
    collect_subblueprint_call_usage,
    migrate_subblueprint_reference_ids,
    render_subblueprint_audit_text,
    resolve_subblueprint_call_target,
    strip_blueprint_json_suffix,
    write_subblueprint_audit,
)

from .canvas.graph_canvas_input_profile import (
    BlueprintCanvasView,
    EDGE_DISPLAY_MODES,
    EDGE_DISPLAY_MODE_ALL,
    EDGE_DISPLAY_MODE_DIM_RESOURCES,
    EDGE_DISPLAY_MODE_SELECTED_ONLY,
    EDGE_ROUTING_BEZIER,
    EDGE_ROUTING_ORTHOGONAL,
    EDGE_ROUTING_STYLES,
    set_edge_waypoints,
)
from .input_profile import InputProfileStore, PRESET_PROFILES, get_preset
from .spatial_display_preferences import (
    SpatialDisplayPreferenceStore,
    SpatialDisplayPreferences,
)
from .resource_types import RESOURCE_CREATABLE_TYPE_IDS, RESOURCE_TYPE_IDS, default_resource_name, default_resource_value, label_for_resource_type, normalize_resource_type
from automation_studio.formal_resource_authoring import (
    descriptor_for_resource_type,
    get_path,
    validate_formal_resource_candidate,
    validate_formal_resource_identity_stability,
    validate_project_authoring_resource_closure,
)
from automation_studio.ui_qt.widgets.guided_resource_editor import GuidedResourceCreationDialog
from automation_studio.natural_language_goal_adapter import validate_goal_adapter_profile_for_authoring
from automation_studio.self_authoring_ui_readiness import inspect_self_authoring_ui_readiness
from automation_studio.self_authoring_ui_environment_seed import prepare_self_authoring_environment_seed
from automation_studio.self_authoring_ui_learning import (
    inspect_self_authoring_ui_learning_status,
    learned_behavior_paths_for_goal_authoring,
    promote_current_self_authored_behavior_to_library,
)
from .capture_service import CaptureResult, CaptureService
from .image_match_service import ImageMatchResult, ImageMatchService
from .color_match_service import ColorMatchResult, ColorMatchService
from .ocr_service import OCRHostService
from .yolo_service import YOLOHostService
from .recognition_result import RecognitionResult
from .single_flight_read import SingleFlightRead
from .dialogs.node_search_dialog import NodeSearchCandidate, NodeSearchDialog
from .dialogs.project_module_authoring_dialog import (
    ProjectModuleAuthoringDialog,
    ProjectModuleAuthoringDraft,
)
from .dialogs.project_capability_manager_dialog import ProjectCapabilityManagerDialog
from .dialogs.product_window_picker import choose_product_window
from .dialogs.visual_target_click_module_dialog import VisualTargetClickModuleDialog
from .dialogs.selected_graph_subblueprint_dialog import SelectedGraphSubBlueprintDialog
from .dialogs.conditional_task_dialog import ConditionalTaskDialog
from automation_studio.conditional_task_authoring import ConditionalTaskAuthoring
from .dialogs.subblueprint_manager_dialogs import (
    CanonicalBlueprintInterfaceManagerDialog,
    CanonicalSubBlueprintInstanceDialog,
    SubBlueprintBindingDialog,
    SubBlueprintInterfaceManagerDialog,
    SubBlueprintReferenceManagerDialog,
)
from .panels.details_panel import DetailsPanel
from .panels.node_palette_panel import NodePalettePanel
from .panels.resource_panel import ResourcePanel
from .panels.runtime_debug_panel import RuntimeDebugPanel
from .panels.project_diagnostics_panel import ProjectDiagnosticsPanel
from .panels.self_authoring_panel import SelfAuthoringPanel
from .self_authoring_goal_worker import SelfAuthoringGoalWorker, SelfAuthoringGoalWorkerRequest
from .widgets.self_authoring_environment_seed_dialog import SelfAuthoringEnvironmentSeedDialog
from .panels.global_watcher_panel import GlobalWatcherPanel
from .widgets.capture_preview_overlay import CapturePreviewOverlay
from .widgets.graph_canvas_minimap import GraphCanvasMinimap
from .widgets.graph_canvas_performance_panel import GraphCanvasPerformancePanel
from .runtime_worker import RuntimePlanWorker, RuntimeWorkerRequest
from .workspace_lifecycle import WorkspaceMode, resolve_workspace_visibility
from .same_space_mode import (
    SameSpaceModeProjection,
    resolve_same_space_mode_projection,
)
from .contextual_workbench import (
    ContextualTargetAvailability,
    ContextualSurfaceKind,
    ContextualWorkbenchTarget,
    build_contextual_workbench_target,
    build_module_authoring_portal_target,
    resolve_blueprint_ref_path,
)
from .windows import RunMonitorWindow
from .documents import (
    BlueprintDocument,
    WorkspaceDocument,
    CanvasViewState,
    DocumentManager,
    RunDocumentBinding,
    SubBlueprintNavigationFrame,
    SubBlueprintNavigationHistory,
    normalize_document_path,
)
from .widgets.document_workspace import DocumentWorkspace
from .widgets.blueprint_patch_review import BlueprintChangeBar, show_blueprint_patch_diff
from automation_studio.blueprint_live_patch import (
    BlueprintPatchProposalStore, build_stage_context_packet, canonical_blueprint_sha256, preview_blueprint_patch,
    preview_outline_stage_fill_patch,
)
from automation_studio.resident_product_process import default_resident_state_dir
from .widgets.overlay_workbench import WorkbenchOverlayHost
from .widgets.final_workbench_shell import (
    FINAL_SHELL_LAYOUT_SCHEMA,
    FinalWorkbenchShell,
)
from .widgets.project_quick_switcher_dialog import ProjectQuickSwitcherDialog
from .widgets.runtime_command_island import RuntimeCommandIsland
from .widgets.unified_inspector_host import UnifiedInspectorHost
from .global_hotkeys import (
    GlobalRuntimeHotkeyManager,
    RuntimeHotkeyPreferenceStore,
    RuntimeHotkeySettingsDialog,
    runtime_hotkey_bindings_from_configuration,
    display_runtime_hotkey_sequence,
    runtime_hotkey_binding_status,
    runtime_hotkey_start_safety,
)
from .failure_evidence_drilldown import (
    FailureEvidenceJumpKind,
    FailureEvidenceJumpTarget,
)
from .unified_inspector import (
    InspectorTargetIdentity,
    UnifiedInspectorProjection,
    UnifiedInspectorProviderKind,
    build_unified_inspector_projection,
)
from .spatial_runtime_overlay import (
    SpatialRuntimeOverlaySnapshot,
    build_spatial_runtime_overlay,
)
from .project_navigation import (
    EDITOR_TARGET_BLUEPRINT,
    EDITOR_TARGET_PROJECT_DIAGNOSTICS,
    EDITOR_TARGET_RESOURCES,
    EDITOR_TARGET_RUNTIME_DEBUG,
    EDITOR_TARGET_WATCHERS,
    ModuleKind,
    NavigationLevel,
    ProjectRunSummary,
    ProjectSpaceViewModel,
    build_project_space_viewmodels,
    build_workspace_project_space_viewmodels,
    module_view_by_id,
    project_view_by_document_id,
    project_view_by_id,
)
from .project_quick_switcher import (
    FavoriteIdentityStore,
    QuickSwitchRoute,
    QuickSwitchTarget,
    build_canvas_global_search_catalog,
    target_by_id,
)

# V4.34.6.3 SubBlueprint Runtime Call Plan Contract markers:
# subblueprint_json_extension_policy_v0_1 / plain_json_blueprint_reference=True
# blueprint_v2_content_validation_authoritative=True / recommended_suffix=.blueprint_v2.json
# subblueprint_call_runtime_enabled=False / global_watcher_scheduler_enabled=False

# V4.34.6.2 SubBlueprint Interface / Reference Manager & Binding UX markers:
# subblueprint_interface_reference_manager_v0_1 / subblueprint_binding_ux_v0_1
# subblueprint_reference_rename_migration=True / subblueprint_visual_binding_editor=True
# subblueprint_call_runtime_enabled=False / global_watcher_scheduler_enabled=False

# V4.34.6.1 SubBlueprint Call Binding & Multi-document Navigation markers:
# subblueprint_call_binding_v0_1 / subblueprint_navigation_history_v0_1
# subblueprint_call_runtime_enabled=False / subblueprint_double_click_navigation=True
# subblueprint_alt_left_back=True / global_watcher_scheduler_enabled=False

# V4.34.5 Compact Runtime HUD & Global Hotkeys markers:
# compact_runtime_hud_v0_1 / global_runtime_hotkeys_v0_1
# windows_register_hotkey_v0_1 / qt_application_shortcut_fallback_v0_1
# runtime_hud_one_line=True / runtime_hud_elapsed_current_node=True
# system_wide_runtime_controls=True / runtime_semantics_changed=False
# global_watcher_scheduler_enabled=False

# V4.34.3.3.2 Overlay Collision & Sidebar Navigation Polish markers:
# overlay_placement_manager_v0_1
# runtime_island_collision_avoidance_v0_1
# global_watcher_sidebar_navigation_v0_1
# runtime_island_avoids_right_drawer=True
# runtime_island_compact_fallback=True
# global_watcher_list_editor_pages=True
# global_watcher_list_scrollable=True
# global_watcher_editor_scrollable=True
# capture_preview_behavior_changed=False
# V4.34.3.3 Auto-Hide Overlay Workbench markers:
# auto_hide_overlay_workbench_v0_2 / overlay_edge_rail_v0_1 / overlay_drawer_v0_1
# overlay_drawer_pin_v0_1 / document_tab_safe_area_v0_1
# runtime_island_deferred_reflow_v0_1
# runtime_command_island_v0_1 / canvas_remains_full_size=True
# core_panels_overlay_canvas=True / edge_rails_always_available=True
# click_outside_or_escape_closes_drawer=True / drawer_sizes_persisted=True
# qdockwidget_core_panels=False / fixed_splitter_core_panels=False
# runtime_semantics_changed=False / global_watcher_scheduler_enabled=False

# V4.34.3.2 Deterministic Workbench Layout markers:
# deterministic_workbench_layout_v0_1 / workbench_panel_stack_v0_1
# core_panels_use_qwidget=True / core_dock_topology_removed=True
# splitter_layout_persisted=True / legacy_qmainwindow_dock_state_ignored=True
# default_layout_idempotent=True / runtime_semantics_changed=False
# global_watcher_scheduler_enabled=False

# V4.34.3.1 Qt Dock / Worker Eligibility Hotfix markers:
# runtime_debug_worker_focus_shadowing_hotfix_v0_1
# stable_dock_window_lifecycle_v0_1
# worker_eligibility_surface_error_isolated=True
# dock_titlebar_double_click_blocked=True / floating_dock_maximize_normalized=True
# global_watcher_scheduler_enabled=False / runtime_semantics_changed=False

# V4.34.2 Runtime / Debug Information Architecture markers:
# runtime_debug_information_architecture_v0_1
# debug_center_information_architecture_v0_1
# project_diagnostics_panel_v0_1
# run_monitor_responsibility_separated=True
# debug_center_top_level_sections=7 / project_diagnostics_sections=8
# project_diagnostics_independent_dock=True / runtime_semantics_changed=False

# V4.36.0 Global Watcher Scheduler Production Enablement markers:
# global_watcher_scheduler_production_v0_1 / global_watcher_shared_frame_cycle_v0_1
# global_watcher_scheduler_available=True / global_watcher_scheduler_default_on=False
# global_watcher_scheduler_project_opt_in=True / global_watcher_scheduler_runner_gate=True
# global_watcher_scheduler_run_owned=True / global_watcher_scheduler_background_thread=False
# global_watcher_scheduler_detection_bus_publish=True / runtime_semantics_changed_when_enabled=True

# V4.34.3 Global Watcher Contract + UI markers:
# global_watcher_contract_v0_1 / watcher_service_plan_v0_1
# global_watcher_panel_v0_1 / project_level_watcher_definitions=True
# global_watcher_source_is_watcher_node=True / scope_fixed_global=True
# global_watcher_scheduler_default_on=False / runtime_semantics_changed=False

# V4.34.1 Multi-Blueprint Document Workspace markers for UI contract checks:
# multi_blueprint_document_workspace_v0_1 / blueprint_document_model_v0_1
# document_manager_v0_1 / document_workspace_tabs_v0_1
# per_document_canvas=True / per_document_dirty_history_selection=True
# document_path_deduplication=True / workspace_document_session_persisted=True
# runtime_document_binding_frozen=True / runtime_semantics_changed=False

# V4.20.1 Capture Provider Split / Headless Frame Contract markers for UI contract checks:
# capture_provider_split_headless_frame_contract_v0_1 / headless_frame_snapshot_v0_1


class _DocumentEditorNavigationCompatibility:
    """Compatibility-only navigation snapshot for the GraphCanvas product reset.

    The object never owns or activates project/module/L0-L4 surfaces.  Legacy
    callers may still publish stable project/module identities while every
    route resolves to the existing Blueprint editor.
    """

    def __init__(self) -> None:
        self._revision = 0
        self._state = SimpleNamespace(
            revision=0,
            current_level=NavigationLevel.EXISTING_EDITOR,
            selected_project_id="",
            selected_module_id="",
            selected_editor_target=EDITOR_TARGET_BLUEPRINT,
            back_target=None,
            breadcrumb=(),
        )

    def _publish(
        self,
        *,
        project_id: str = "",
        module_id: str = "",
        editor_target: str = EDITOR_TARGET_BLUEPRINT,
    ):
        self._revision += 1
        self._state = SimpleNamespace(
            revision=self._revision,
            current_level=NavigationLevel.EXISTING_EDITOR,
            selected_project_id=str(project_id or ""),
            selected_module_id=str(module_id or ""),
            selected_editor_target=str(editor_target or EDITOR_TARGET_BLUEPRINT),
            back_target=None,
            breadcrumb=(),
        )
        return self._state

    def snapshot(self):
        return self._state

    def show_project_space(self):
        return self._publish()

    def show_module_space(self, project_id: str, **_kwargs):
        return self._publish(project_id=project_id)

    def show_module_detail(self, project_id: str, module_id: str, **_kwargs):
        return self._publish(project_id=project_id, module_id=module_id)

    def show_editor(self, project_id: str, *, editor_target: str = EDITOR_TARGET_BLUEPRINT, **_kwargs):
        return self._publish(project_id=project_id, editor_target=editor_target)

    def show_editor_portal(self, project_id: str, module_id: str, *, editor_target: str = EDITOR_TARGET_BLUEPRINT, **_kwargs):
        return self._publish(
            project_id=project_id,
            module_id=module_id,
            editor_target=editor_target,
        )

    def back(self):
        return self._state


class _RetiredSpatialSurfaceCompatibility:
    """Non-visual bridge for legacy callers after the spatial Overlay retires.

    It creates no QWidget, QGraphicsView, QGraphicsScene or navigation surface.
    The existing active BlueprintCanvasView remains the only visible product
    canvas.  Methods are intentionally inert so saved authoring services and
    historical utility code can be migrated without reviving a second scene.
    """

    def __init__(self, window: "ModularShellWindow", inspector_host: UnifiedInspectorHost) -> None:
        self._window = window
        self.unified_inspector_host = inspector_host
        self.failure_drilldowns: dict[str, Any] = {}

    @property
    def unified_scene_canvas(self):
        return self._window.canvas

    def isVisible(self) -> bool:  # noqa: N802 - Qt compatibility spelling
        return False

    def show(self) -> None:
        return None

    def hide(self) -> None:
        return None

    def raise_(self) -> None:
        return None

    def show_editor(self) -> bool:
        return True

    def show_project_space(self) -> bool:
        return False

    def show_module_space(self, *_args, **_kwargs) -> bool:
        return False

    def show_module_detail(self, *_args, **_kwargs) -> bool:
        return False

    def show_editor_portal(self, *_args, **_kwargs) -> bool:
        return False

    @property
    def unified_inspector_projection(self):
        return self._window._active_unified_inspector_projection()

    def unified_inspector_projection_for_project(self, project_id: str):
        return self._window._unified_inspector_projection_for_project(project_id)

    def refresh_blueprint_document_projection(self, *_args, **_kwargs) -> None:
        return None

    def __getattr__(self, name: str):
        if name.startswith("set_") or name.startswith("clear_"):
            return lambda *_args, **_kwargs: None
        raise AttributeError(name)


class _DetailsInspectorTitleBar(QWidget):
    """Koyori-themed chrome for one persistent Details inspector."""

    def __init__(self, owner: QDialog) -> None:
        super().__init__(owner)
        self._owner = owner
        self._drag_origin: QPoint | None = None
        self.setObjectName("PersistentDetailsInspectorTitleBar")
        self.setFixedHeight(34)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 6, 0)
        layout.setSpacing(8)

        self.title_label = QLabel("详情")
        self.title_label.setObjectName("PersistentDetailsInspectorTitle")
        layout.addWidget(self.title_label, 1)

        self.close_button = QPushButton("×")
        self.close_button.setObjectName("PersistentDetailsInspectorClose")
        self.close_button.setFixedSize(28, 26)
        self.close_button.setToolTip("关闭此详情窗口")
        self.close_button.clicked.connect(owner.close)
        layout.addWidget(self.close_button, 0, Qt.AlignRight | Qt.AlignVCenter)

    def set_title(self, title: str) -> None:
        self.title_label.setText(str(title or "详情"))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_origin = event.globalPosition().toPoint() - self._owner.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_origin is not None and event.buttons() & Qt.LeftButton:
            self._owner.move(event.globalPosition().toPoint() - self._drag_origin)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_origin = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            # Lightweight maximize/restore gesture without reintroducing native chrome.
            if self._owner.isMaximized():
                self._owner.showNormal()
            else:
                self._owner.showMaximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _PersistentDetailsInspectorDialog(QDialog):
    """Frameless, resizable multi-inspector shell matching the Koyori workbench."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint)
        self.setObjectName("PersistentDetailsInspector")
        self.setModal(False)
        self.setMinimumSize(420, 420)
        self.resize(540, 680)
        self.setStyleSheet(
            """
            QDialog#PersistentDetailsInspector {
                background: #111821;
                border: 1px solid #334155;
            }
            QWidget#PersistentDetailsInspectorTitleBar {
                background: #18212c;
                border-bottom: 1px solid #2d3a49;
            }
            QLabel#PersistentDetailsInspectorTitle {
                color: #e5edf7;
                font-weight: 600;
            }
            QPushButton#PersistentDetailsInspectorClose {
                border: none;
                border-radius: 5px;
                background: transparent;
                color: #b7c3d4;
                font-size: 18px;
            }
            QPushButton#PersistentDetailsInspectorClose:hover {
                background: #b42332;
                color: #ffffff;
            }
            QSizeGrip#PersistentDetailsInspectorGrip {
                background: transparent;
            }
            """
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        self.title_bar = _DetailsInspectorTitleBar(self)
        outer.addWidget(self.title_bar, 0)

        self.content_host = QWidget(self)
        self.content_host.setObjectName("PersistentDetailsInspectorContent")
        self.content_layout = QVBoxLayout(self.content_host)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(0)
        outer.addWidget(self.content_host, 1)

        grip_row = QWidget(self)
        grip_row.setFixedHeight(14)
        grip_layout = QHBoxLayout(grip_row)
        grip_layout.setContentsMargins(0, 0, 2, 2)
        grip_layout.setSpacing(0)
        grip_layout.addStretch(1)
        grip = QSizeGrip(self)
        grip.setObjectName("PersistentDetailsInspectorGrip")
        grip_layout.addWidget(grip, 0, Qt.AlignRight | Qt.AlignBottom)
        outer.addWidget(grip_row, 0)

    def set_inspector_title(self, title: str) -> None:
        visible = str(title or "详情")
        self.setWindowTitle(visible)
        self.title_bar.set_title(visible)

    def set_inspector_content(self, widget: QWidget) -> None:
        self.content_layout.addWidget(widget, 1)


class ModularShellWindow(QMainWindow):
    """V4.12.9.3 Window / Panel Visibility Menu.

    这一版在只读画布基础上增加：
    - 双击节点库添加节点
    - 选中节点后编辑标题、备注、启用状态和参数
    - 保存 / 另存为 blueprint_v2

    资源列表改为双击打开详情，RuntimePlan 状态栏把总运行资源放在前面。
    新增底部 Runtime / Debug Dock，用于承载验证、编译、自检和后续运行产物。
    顶部工具栏开始承载蓝图运作类入口：调试面板、窗口绑定、截图测试。
    """

    RESOURCE_NODE_SPEC_BY_TYPE = {
        "template_image": "resource.template_image",
        "color_point_set": "resource.color_point_set",
        "capture_source": "resource.capture_source",
        "region": "resource.region",
        "yolo_model": "resource.yolo_model",
        "window_binding": "resource.window_binding",
        "capture_transport": "resource.capture_transport",
        "output_transport": "resource.output_transport",
        "input_execution_policy": "resource.input_execution_policy",
        "supervised_desktop_io_policy": "resource.supervised_desktop_io_policy",
        "game_control_profile": "resource.game_control_profile",
        "weighted_action_pool": "resource.weighted_action_pool",
        "controller_profile": "resource.controller_profile",
        "observer_profile": "resource.observer_profile",
        "scene_entity": "resource.scene_entity",
        "evidence_resolution_profile": "resource.evidence_resolution_profile",
        "evidence_fusion_profile": "resource.evidence_fusion_profile",
        "temporal_scene_profile": "resource.temporal_scene_profile",
        "scene_context_classifier_profile": "resource.scene_context_classifier_profile",
    }

    # V4.34.1 compatibility facade.  The existing main-window operations keep
    # using self.project / self.canvas while the backing state is isolated per
    # BlueprintDocument.  This avoids a risky one-shot rewrite of the whole UI.
    @property
    def active_document(self) -> BlueprintDocument:
        return self.document_manager.active_document

    @property
    def project(self) -> BlueprintV2Project:
        return self.active_document.project

    @project.setter
    def project(self, value: BlueprintV2Project) -> None:
        self.active_document.project = value

    @property
    def project_path(self) -> Path | None:
        return self.active_document.project_path

    @project_path.setter
    def project_path(self, value: Path | None) -> None:
        self.active_document.project_path = Path(value) if value is not None else None

    @property
    def dirty(self) -> bool:
        return self.active_document.dirty

    @dirty.setter
    def dirty(self, value: bool) -> None:
        self.active_document.dirty = bool(value)

    @property
    def canvas(self) -> BlueprintCanvasView:
        canvas = self.active_document.canvas
        if canvas is None:
            raise RuntimeError("active Blueprint document has no canvas")
        return canvas

    @property
    def selected_node_id(self) -> str:
        return self.active_document.selected_node_id

    @selected_node_id.setter
    def selected_node_id(self, value: str) -> None:
        self.active_document.selected_node_id = str(value or "")

    @property
    def selected_instance_id(self) -> str:
        return self.active_document.selected_instance_id

    @selected_instance_id.setter
    def selected_instance_id(self, value: str) -> None:
        self.active_document.selected_instance_id = str(value or "")

    @property
    def selected_edge_id(self) -> str:
        return self.active_document.selected_edge_id

    @selected_edge_id.setter
    def selected_edge_id(self, value: str) -> None:
        self.active_document.selected_edge_id = str(value or "")

    @property
    def selected_node_ids(self) -> list[str]:
        return self.active_document.selected_node_ids

    @selected_node_ids.setter
    def selected_node_ids(self, value: list[str]) -> None:
        self.active_document.selected_node_ids = list(value or [])

    @property
    def selected_instance_ids(self) -> list[str]:
        return self.active_document.selected_instance_ids

    @selected_instance_ids.setter
    def selected_instance_ids(self, value: list[str]) -> None:
        self.active_document.selected_instance_ids = list(value or [])

    @property
    def selected_edge_ids(self) -> list[str]:
        return self.active_document.selected_edge_ids

    @selected_edge_ids.setter
    def selected_edge_ids(self, value: list[str]) -> None:
        self.active_document.selected_edge_ids = list(value or [])

    @property
    def selected_group_id(self) -> str:
        return self.active_document.selected_group_id

    @selected_group_id.setter
    def selected_group_id(self, value: str) -> None:
        self.active_document.selected_group_id = str(value or "")

    @property
    def selected_resource_id(self) -> str:
        return self.active_document.selected_resource_id

    @selected_resource_id.setter
    def selected_resource_id(self, value: str) -> None:
        self.active_document.selected_resource_id = str(value or "")

    @property
    def last_recognition_result(self) -> RecognitionResult | None:
        return self.active_document.last_recognition_result

    @last_recognition_result.setter
    def last_recognition_result(self, value: RecognitionResult | None) -> None:
        self.active_document.last_recognition_result = value

    @property
    def undo_stack(self) -> list[tuple[str, dict[str, Any]]]:
        return self.active_document.undo_stack

    @property
    def redo_stack(self) -> list[tuple[str, dict[str, Any]]]:
        return self.active_document.redo_stack

    @property
    def _move_history_active(self) -> bool:
        return self.active_document.move_history_active

    @_move_history_active.setter
    def _move_history_active(self, value: bool) -> None:
        self.active_document.move_history_active = bool(value)

    @property
    def _history_restoring(self) -> bool:
        return self.active_document.history_restoring

    @_history_restoring.setter
    def _history_restoring(self, value: bool) -> None:
        self.active_document.history_restoring = bool(value)

    def __init__(self, project_path: Optional[str] = None, *, companion_data_dir: str | Path | None = None) -> None:
        super().__init__()
        app = QApplication.instance()
        if not app.property("canonicalTaskJournalShutdownConnected"):
            app.aboutToQuit.connect(close_canonical_application_run_service)
            app.setProperty("canonicalTaskJournalShutdownConnected", True)
        self._run_output_dir = resolve_canonical_run_output_dir()
        self._companion_data_dir = companion_data_dir
        self._companion_seen_patch_ids: set[str] = set()
        self._compress_canonical_evidence = load_run_storage_settings().compress_canonical_evidence
        self.registry = default_registry()
        self.document_manager = DocumentManager()
        self.document_manager.add_document(make_blank_project(), project_path=None, dirty=False)
        self._workspace_document_id: str = ""
        self._workspace_projection_ephemeral: bool = True
        self.project_navigation = _DocumentEditorNavigationCompatibility()
        self._project_run_summaries: dict[str, ProjectRunSummary] = {}
        self._project_runtime_overlays: dict[str, SpatialRuntimeOverlaySnapshot] = {}
        self._project_run_viewmodels: dict[str, ProductRunViewModel] = {}
        self._unified_inspector_projection_by_project_id: dict[str, UnifiedInspectorProjection] = {}
        self._quick_switch_catalog_revision: int = 0
        self._contextual_portal_target: ContextualWorkbenchTarget | None = None
        self._contextual_portal_source_document_id: str = ""
        self._contextual_portal_target_document_id: str = ""
        self.subblueprint_navigation = SubBlueprintNavigationHistory()
        self.open_blueprint_dependencies = OpenBlueprintDependencyIndex()
        self._inline_authoring_focus_document_id: str = ""
        self._inline_authoring_focus_address: HierarchicalAuthoringAddress | None = None
        self._inline_authoring_move_document_id: str = ""
        self._inline_authoring_move_address: HierarchicalAuthoringAddress | None = None
        self._inline_authoring_move_before_snapshot: dict[str, Any] | None = None
        self._inline_authoring_move_changed: bool = False
        self._inline_detail_offset_move_document_id: str = ""
        self._inline_detail_offset_move_instance_id: str = ""
        self._inline_detail_offset_move_before_snapshot: dict[str, Any] | None = None
        self._inline_detail_offset_move_changed: bool = False
        self.history_limit: int = 50
        self._runtime_document_binding: RunDocumentBinding | None = None
        self._clipboard_nodes: list[dict[str, Any]] = []
        self._clipboard_edges: list[dict[str, Any]] = []
        self._clipboard_groups: list[dict[str, Any]] = []
        self._clipboard_payload: dict[str, Any] | None = None
        self._clipboard_paste_count: int = 0
        self.input_profile_store = InputProfileStore()
        self.input_profile = self.input_profile_store.load()
        self.input_profile_combo: QComboBox | None = None
        self.runtime_hotkey_store = RuntimeHotkeyPreferenceStore()
        self.runtime_hotkey_configuration = self.runtime_hotkey_store.load()
        self.spatial_display_preference_store = SpatialDisplayPreferenceStore()
        self.spatial_display_preferences = self.spatial_display_preference_store.load()
        self.reduced_motion_action: QAction | None = None
        self.window_service = WindowService()
        # WB5: Product Window Target truth is Resident-owned.  Blueprint Studio is
        # only a typed UI client; ``bound_window`` below remains a legacy preview
        # mirror for historical capture/OCR/YOLO diagnostics and is never the
        # canonical product binding/lease authority.
        self.window_target_product_client = KoyoriDesktopShellController(
            project_root=Path(__file__).resolve().parents[2]
        )
        self.capture_service = CaptureService()
        self.ocr_host_service = OCRHostService(
            self.capture_service,
            window_info_provider=lambda: self._resolved_product_window_for_preview(),
        )
        self.yolo_host_service = YOLOHostService(
            self.capture_service,
            window_info_provider=lambda: self._resolved_product_window_for_preview(),
            model_path_resolver=lambda value: self._resolve_project_path(value),
        )
        self.image_match_service = ImageMatchService()
        self.color_match_service = ColorMatchService()
        self.bound_window: WindowInfo | None = None
        self._bound_window_binding_generation: int = 0
        self.last_recognition_result: RecognitionResult | None = None
        self._runtime_worker_thread: QThread | None = None
        self._runtime_worker: RuntimePlanWorker | None = None
        self._runtime_worker_label: str = ""
        self._runtime_worker_request: RuntimeWorkerRequest | None = None
        self._runtime_worker_ticket: CanonicalApplicationRunTicket | None = None
        self._runtime_worker_run_id: str = ""
        self._runtime_worker_view_model: ProductRunViewModel | None = None
        self._runtime_worker_trace_sequence: int = 0
        self._runtime_worker_topology_revision: int = 0
        self._runtime_worker_stop_requested: bool = False
        self._runtime_worker_cancel_requested: bool = False
        self._runtime_worker_pause_requested: bool = False
        self._runtime_worker_started_at_ms: int = 0
        self._runtime_worker_ui_state: str = "idle"
        self._runtime_worker_last_migration_decision: dict[str, Any] = {}
        self.stop_worker_action: QAction | None = None
        self.cancel_worker_action: QAction | None = None
        self.pause_worker_action: QAction | None = None
        self.resume_worker_action: QAction | None = None
        self._workspace_mode: WorkspaceMode = WorkspaceMode.EDIT
        self._same_space_mode_projection: SameSpaceModeProjection | None = None
        self._workspace_settings = QSettings("AutomationStudio", "AutomationStudio")
        saved_edge_display = str(
            self._workspace_settings.value("canvas/edge_display_mode", EDGE_DISPLAY_MODE_ALL) or EDGE_DISPLAY_MODE_ALL
        )
        self._edge_display_mode: str = (
            saved_edge_display if saved_edge_display in EDGE_DISPLAY_MODES else EDGE_DISPLAY_MODE_ALL
        )
        saved_edge_routing = str(
            self._workspace_settings.value("canvas/edge_routing_style", EDGE_ROUTING_BEZIER) or EDGE_ROUTING_BEZIER
        )
        self._edge_routing_style: str = (
            saved_edge_routing if saved_edge_routing in EDGE_ROUTING_STYLES else EDGE_ROUTING_BEZIER
        )
        self._waypoint_history_active: bool = False
        self._moved_object_ids_during_drag: set[str] = set()
        self._group_move_history_active: bool = False
        self._group_resize_history_active: bool = False
        self._edge_display_mode_actions: dict[str, QAction] = {}
        self._edge_routing_style_actions: dict[str, QAction] = {}
        self.project_quick_switch_favorites = FavoriteIdentityStore(
            self._load_project_quick_switch_favorite_ids()
        )
        self._system_tray: QSystemTrayIcon | None = None
        self._expression_dispatcher = ExpressionDispatcher()
        self._expression_arbitrator = ExpressionArbitrator(self._expression_dispatcher)
        self._last_expression_receipt: dict[str, Any] = {}
        self._global_hotkey_manager: GlobalRuntimeHotkeyManager | None = None
        self._global_hotkey_status: dict[str, Any] = {}
        self._task_continuity_reader = SingleFlightRead(self)
        self._task_continuity_reader.ready.connect(self._apply_task_continuity_read)
        self._task_continuity_reader.failed.connect(self._handle_task_continuity_read_failed)
        self._task_continuity_detail_reader = SingleFlightRead(self)
        self._task_continuity_detail_reader.ready.connect(self._apply_task_continuity_step_detail)
        self._task_continuity_detail_reader.failed.connect(self._handle_task_continuity_step_detail_failed)

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} - 空白蓝图启动")
        self.resize(1320, 820)
        self.input_profile_actions: dict[str, QAction] = {}
        self._build_ui()
        self._load_initial_project(project_path)
        try:
            self._ensure_workspace_projection_document()
        except WorkspaceValidationError as exc:
            self._record_workspace_projection_failure(exc)
        self._restore_workspace_layout()
        self._refresh_project_navigation_views()
        QTimer.singleShot(0, self._focus_active_blueprint_canvas)

    def _active_canvas_route(self, canvas: BlueprintCanvasView, handler):
        """Route canvas signals only when their document is the active tab.

        Hidden canvases may rebuild during save-all/session restore and emit
        selection summaries. Those notifications must never mutate the active
        document's Inspector, selection or history state.
        """

        def _routed(*args):
            try:
                if self.active_document.canvas is not canvas:
                    return None
            except RuntimeError:
                return None
            return handler(*args)

        return _routed

    def _active_canvas_performance_begin(self) -> int:
        try:
            canvas = self.active_document.canvas
        except RuntimeError:
            return 0
        if canvas is None or not hasattr(canvas, "begin_performance_measurement"):
            return 0
        return int(canvas.begin_performance_measurement())

    def _active_canvas_performance_end(self, metric: str, started_ns: int) -> None:
        try:
            canvas = self.active_document.canvas
        except RuntimeError:
            return
        if canvas is not None and hasattr(canvas, "end_performance_measurement"):
            canvas.end_performance_measurement(metric, started_ns)

    def _active_canvas_performance_increment(self, counter: str, value: int = 1) -> None:
        try:
            canvas = self.active_document.canvas
        except RuntimeError:
            return
        if canvas is not None and hasattr(canvas, "increment_performance_counter"):
            canvas.increment_performance_counter(counter, value)

    def _complete_canvas_selection_interaction(self) -> None:
        try:
            canvas = self.active_document.canvas
        except RuntimeError:
            return
        if canvas is not None and hasattr(canvas, "complete_selection_interaction"):
            canvas.complete_selection_interaction()

    def _invoke_details_handler_for_document(
        self,
        document_id: str,
        handler,
        *args,
    ):
        target_document_id = str(document_id or "")
        if target_document_id and self.document_manager.active_document_id != target_document_id:
            self.document_workspace.activate_document(target_document_id)
        if target_document_id and self.document_manager.active_document_id != target_document_id:
            self.status.showMessage(
                "详情窗口所属文档当前不可切换；已拒绝跨文档编辑。",
                6000,
            )
            return None
        return handler(*args)

    def _wire_details_panel(
        self,
        panel: DetailsPanel,
        *,
        document_id: str = "",
    ) -> None:
        panel.set_window_service(self.window_service)
        panel.set_capture_source_type_ids(
            self.capture_service.source_type_ids(include_node=True)
        )
        panel.set_authoring_frame_capture(lambda: self._capture_bound_authoring_frame(document_id))

        def _connect(signal, handler) -> None:
            if document_id:
                signal.connect(
                    lambda *args, fn=handler, did=document_id: self._invoke_details_handler_for_document(
                        did, fn, *args
                    )
                )
            else:
                signal.connect(handler)

        def _connect_with_panel(signal, handler) -> None:
            if document_id:
                signal.connect(
                    lambda *args, fn=handler, did=document_id, owner_panel=panel: self._invoke_details_handler_for_document(
                        did, fn, *args, owner_panel
                    )
                )
            else:
                signal.connect(
                    lambda *args, fn=handler, owner_panel=panel: fn(*args, owner_panel)
                )

        _connect(panel.node_update_requested, self._apply_node_update)
        _connect(panel.edge_update_requested, self._apply_edge_update)
        _connect(panel.group_update_requested, self._apply_group_update)
        _connect(panel.group_export_context_requested, self._export_canvas_group_context)
        _connect(panel.group_ai_edit_requested, self._open_canvas_group_ai)
        _connect(panel.group_review_patches_requested, self._review_stage_patches)
        _connect(panel.resource_update_requested, self._apply_resource_update)
        _connect(panel.capture_source_test_requested, self.test_capture_source_resource)
        _connect_with_panel(
            panel.capture_source_frozen_region_pick_requested,
            self.pick_capture_source_region_from_capture,
        )
        _connect_with_panel(
            panel.region_frozen_region_pick_requested,
            self.pick_region_resource_from_capture,
        )
        _connect(panel.region_preview_requested, self.preview_region_resource)
        _connect(panel.template_image_match_requested, self.test_template_image_resource)
        _connect(panel.color_point_set_match_requested, self.test_color_point_set_resource)
        _connect(panel.vision_node_probe_requested, self.test_vision_node_probe)
        _connect(panel.subblueprint_open_requested, self.open_subblueprint_from_node)
        _connect(
            panel.subblueprint_binding_edit_requested,
            self.edit_subblueprint_call_bindings,
        )

    def _details_inspector_document_id(self) -> str:
        return str(getattr(self.active_document, "document_id", "") or "")

    def _populate_details_inspector(
        self,
        panel: DetailsPanel,
        kind: str,
        object_id: str,
    ) -> str:
        if kind == "node":
            node = self._find_node(object_id)
            if node is None:
                return ""
            try:
                spec = self.registry.get(node.spec)
            except Exception:
                spec = None
            panel.show_node(
                node,
                spec,
                self.project.resources,
                self.project.nodes,
                self.project.edges,
                self.project.subblueprints,
            )
            panel.activate_edit_tab(focus_primary=True)
            return node.title or node.id
        if kind == "edge":
            edge = self._find_edge(object_id)
            if edge is None:
                return ""
            panel.show_edge(edge)
            panel.activate_edit_tab(focus_primary=True)
            return edge.label or edge.id
        if kind == "resource":
            resource = self._find_resource(object_id)
            if resource is None:
                return ""
            panel.show_resource(
                resource,
                self._collect_resource_refs(resource.id),
                self.project_path,
                self.project.resources,
                prefer_edit=True,
            )
            panel.activate_edit_tab(focus_primary=True)
            return resource.name or resource.id
        return ""

    def _open_persistent_details_inspector(
        self,
        kind: str,
        object_id: str,
    ) -> None:
        object_id = str(object_id or "")
        if not object_id:
            return
        document_id = self._details_inspector_document_id()
        key = (document_id, str(kind or ""), object_id)
        existing = self._details_inspector_windows.get(key)
        if existing is not None:
            dialog, panel = existing
            title = self._populate_details_inspector(panel, kind, object_id)
            if title:
                kind_label = {
                    "node": "节点",
                    "edge": "连线",
                    "resource": "资源",
                }.get(kind, "详情")
                if hasattr(dialog, "set_inspector_title"):
                    dialog.set_inspector_title(f"{kind_label}详情 · {title}")
                else:
                    dialog.setWindowTitle(f"{kind_label}详情 · {title}")
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            return

        dialog = _PersistentDetailsInspectorDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        panel = DetailsPanel(dialog.content_host)
        self._wire_details_panel(panel, document_id=document_id)
        dialog.set_inspector_content(panel)
        title = self._populate_details_inspector(panel, kind, object_id)
        if not title:
            dialog.deleteLater()
            return
        kind_label = {
            "node": "节点",
            "edge": "连线",
            "resource": "资源",
        }.get(kind, "详情")
        dialog.set_inspector_title(f"{kind_label}详情 · {title}")
        self._details_inspector_windows[key] = (dialog, panel)
        dialog.destroyed.connect(
            lambda _obj=None, k=key: self._details_inspector_windows.pop(k, None)
        )

        # Spawn near the upper-right work area and cascade multiple inspectors
        # instead of stacking them all in the screen center.
        cascade = int(self._details_inspector_spawn_index % 8) * 24
        self._details_inspector_spawn_index += 1
        target_x = self.frameGeometry().x() + self.width() - dialog.width() - 44 - cascade
        target_y = self.frameGeometry().y() + 92 + cascade
        screen = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            target_x = max(
                available.left() + 16,
                min(target_x, available.right() - dialog.width() - 16),
            )
            target_y = max(
                available.top() + 16,
                min(target_y, available.bottom() - dialog.height() - 16),
            )
        dialog.move(target_x, target_y)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _open_resource_details_inspector(self, resource_id: str) -> None:
        resource = self._find_resource(str(resource_id or ""))
        if resource is None:
            return
        self._open_persistent_details_inspector("resource", resource.id)
        self.status.showMessage(
            f"已打开独立资源详情：{resource.id}",
            5000,
        )

    def _configure_document_canvas(self, canvas: BlueprintCanvasView) -> None:
        if not hasattr(canvas, "set_input_profile"):
            raise RuntimeError(
                "BlueprintCanvasView.set_input_profile 不存在。"
                "请确认 graph_canvas_input_profile.py 已完整覆盖。"
            )
        canvas.set_input_profile(self.input_profile)
        route = lambda handler: self._active_canvas_route(canvas, handler)
        canvas.node_selected.connect(route(self._on_canvas_node_selected))
        canvas.node_activated.connect(route(self.open_subblueprint_from_node))
        canvas.node_detail_activated.connect(
            lambda node_id: self._route_canvas_node_details(canvas, node_id)
        )
        canvas.instance_selected.connect(route(self._on_canvas_instance_selected))
        canvas.instance_selection_changed.connect(route(self._on_canvas_instance_selection_changed))
        canvas.instance_activated.connect(route(self.open_subblueprint_from_instance))
        canvas.child_detail_activated.connect(route(self.open_subblueprint_child_object))
        canvas.child_object_selected.connect(route(self._on_inline_child_object_selected))
        canvas.child_object_move_begin_requested.connect(route(self._on_inline_child_object_move_begin))
        canvas.child_object_moved.connect(route(self._on_inline_child_object_moved))
        canvas.child_object_move_end_requested.connect(route(self._on_inline_child_object_move_end))
        canvas.instance_inline_detail_offset_move_begin_requested.connect(
            route(self._on_inline_detail_offset_move_begin)
        )
        canvas.instance_inline_detail_offset_moved.connect(
            route(self._on_inline_detail_offset_moved)
        )
        canvas.instance_inline_detail_offset_move_end_requested.connect(
            route(self._on_inline_detail_offset_move_end)
        )
        canvas.instance_inline_detail_offset_edit_requested.connect(
            route(self.edit_inline_detail_offset_for_instance)
        )
        canvas.instance_inline_detail_offset_reset_requested.connect(
            route(self.reset_inline_detail_offset_for_instance)
        )
        canvas.instance_repin_requested.connect(
            route(self.repin_instance_interface_from_canvas)
        )
        canvas.instance_detach_definition_requested.connect(
            route(self.detach_shared_child_definition_for_instance)
        )
        canvas.edge_selected.connect(route(self._on_canvas_edge_selected))
        if hasattr(canvas, "edge_detail_activated"):
            canvas.edge_detail_activated.connect(route(self._open_canvas_edge_details))
        canvas.group_selected.connect(route(self._on_canvas_group_selected))
        canvas.node_moved.connect(route(self._on_canvas_node_moved))
        canvas.instance_moved.connect(route(self._on_canvas_instance_moved))
        canvas.group_moved.connect(route(self._on_canvas_group_moved))
        canvas.node_move_begin_requested.connect(route(self._on_canvas_node_move_begin))
        canvas.node_move_end_requested.connect(route(self._on_canvas_node_move_end))
        canvas.instance_move_begin_requested.connect(route(self._on_canvas_instance_move_begin))
        canvas.instance_move_end_requested.connect(route(self._on_canvas_node_move_end))
        canvas.node_delete_requested.connect(route(self._delete_node))
        canvas.instance_delete_requested.connect(route(self._delete_subblueprint_instance))
        canvas.nodes_edges_delete_requested.connect(route(self._delete_many))
        canvas.graph_objects_delete_requested.connect(route(self._delete_many_graph_objects))
        canvas.group_delete_requested.connect(route(self._delete_group))
        canvas.group_create_requested.connect(route(self._create_group_from_selection))
        canvas.group_create_empty_requested.connect(route(self._create_empty_stage_group))
        canvas.groups_collapse_all_requested.connect(route(self._toggle_all_groups_collapsed))
        canvas.group_export_context_requested.connect(route(self._export_canvas_group_context))
        canvas.group_ai_edit_requested.connect(route(self._open_canvas_group_ai))
        canvas.group_review_patches_requested.connect(route(self._review_stage_patches))
        canvas.group_move_begin_requested.connect(route(self._on_canvas_group_move_begin))
        canvas.group_move_end_requested.connect(route(self._on_canvas_group_move_end))
        canvas.group_resize_begin_requested.connect(route(self._on_canvas_group_resize_begin))
        canvas.group_resized.connect(route(self._on_canvas_group_resized))
        canvas.group_resize_end_requested.connect(route(self._on_canvas_group_resize_end))
        canvas.group_rename_requested.connect(route(self._rename_group_dialog))
        canvas.group_fit_requested.connect(route(self._fit_group_to_members))
        canvas.group_absorb_inside_requested.connect(route(self._absorb_inside_objects_into_group))
        canvas.group_toggle_collapsed_requested.connect(route(self._toggle_group_collapsed))
        canvas.group_extract_subblueprint_requested.connect(route(self.extract_group_to_subblueprint_dialog))
        canvas.selected_nodes_extract_subblueprint_requested.connect(
            route(lambda ids: self.extract_selected_nodes_to_subblueprint_dialog(node_ids=ids))
        )
        canvas.node_duplicate_requested.connect(route(self._duplicate_node))
        canvas.node_set_entry_requested.connect(route(self._set_entry_node))
        canvas.edge_delete_requested.connect(route(self._delete_edge))
        canvas.edge_create_requested.connect(route(self._create_edge_from_ports))
        canvas.edge_waypoints_change_begin_requested.connect(route(self._on_canvas_edge_waypoints_begin))
        canvas.edge_waypoints_changed.connect(route(self._on_canvas_edge_waypoints_changed))
        canvas.edge_waypoints_change_end_requested.connect(route(self._on_canvas_edge_waypoints_end))
        canvas.edge_display_mode_changed.connect(route(self._on_canvas_edge_display_mode_changed))
        canvas.edge_routing_style_changed.connect(route(self._on_canvas_edge_routing_style_changed))
        canvas.set_edge_display_mode(self._edge_display_mode, emit_signal=False)
        canvas.set_edge_routing_style(self._edge_routing_style, emit_signal=False)
        canvas.canonical_interface_publish_endpoint_requested.connect(
            route(self._publish_canonical_interface_endpoint)
        )
        canvas.canonical_interface_binding_requested.connect(
            route(self._bind_canonical_interface_endpoint)
        )
        canvas.connect_blank_requested.connect(route(self._create_node_from_wire))
        canvas.add_node_requested.connect(route(self._open_add_node_dialog_at))
        canvas.connect_failed.connect(route(self._on_connect_failed))
        canvas.port_hovered.connect(route(self._on_port_hovered))
        canvas.selected_items_changed.connect(route(self._on_canvas_selection_changed))
        canvas.align_left_requested.connect(route(self.align_left))
        canvas.align_top_requested.connect(route(self.align_top))
        canvas.distribute_horizontal_requested.connect(route(self.distribute_horizontal))
        canvas.distribute_vertical_requested.connect(route(self.distribute_vertical))
        canvas.snap_selected_requested.connect(route(self.snap_selected_to_grid))
        self._install_canvas_shortcut_filter(canvas)

    def _attach_document_canvas(self, document: BlueprintDocument, *, activate: bool, fit_view: bool = True) -> BlueprintCanvasView:
        if document.canvas is None:
            canvas = BlueprintCanvasView()
            document.canvas = canvas
            self._configure_document_canvas(canvas)
            canvas.set_project(
                document.project,
                document.project_path,
                self.registry,
                definition_overrides=self._open_definition_overrides(),
                fit_view=fit_view,
            )
            initial_tab = self.document_workspace.count() == 0
            if initial_tab:
                self.document_workspace.blockSignals(True)
            self.document_workspace.add_document(document.document_id, canvas, document.tab_title())
            if initial_tab:
                self.document_workspace.blockSignals(False)
        if activate:
            self.document_manager.activate(document.document_id)
            self.document_workspace.activate_document(document.document_id)
        if hasattr(self, "graph_canvas_minimap"):
            self.graph_canvas_minimap.set_canvas(document.canvas if activate else self.canvas)
        return document.canvas

    def _route_canvas_node_details(self, canvas: BlueprintCanvasView, node_id: str) -> None:
        """Keep a single detached diagnostic for rejected/failed Qt activation."""
        document = next((d for d in self.document_manager.documents if d.canvas is canvas), None)
        record = {"source_document_id": document.document_id if document else "",
            "active_document_id": self.document_manager.active_document_id,
            "node_id": str(node_id), "status": "REJECTED_INACTIVE_DOCUMENT"}
        self._last_node_details_activation = record
        if document is None or document is not self.active_document:
            self.status.showMessage("节点详情请求未打开：来源画布不是当前活动文档；请读取界面与运行诊断。", 6000)
            return
        try:
            self._open_canvas_node_details(node_id)
            record["status"] = ("OPENED" if (document.document_id, "node", str(node_id)) in self._details_inspector_windows
                else "TARGET_NOT_FOUND")
        except Exception as exc:
            record.update(status="SLOT_FAILED", error_type=type(exc).__name__)
            self.status.showMessage(f"节点详情打开失败：{type(exc).__name__}；请读取界面与运行诊断。", 8000)

    def _interaction_runtime_diagnostics(self) -> dict[str, Any]:
        """Explicit UI readback, not a controller or recurring profiler."""
        workspace = getattr(self, "document_workspace", None)
        worker = getattr(self, "_runtime_worker", None)
        view = getattr(self, "_runtime_worker_view_model", None)
        trace_entries = getattr(getattr(view, "run_trace", None), "entries", ())
        node = next((str(e.node_id) for e in reversed(trace_entries) if e.node_id), "")
        return {"observed_at": datetime.now(timezone.utc).isoformat(),
            "active_document_id": self.document_manager.active_document_id,
            "visible_document_id": workspace.current_document_id() if workspace else "",
            "last_detail_activation": dict(getattr(self, "_last_node_details_activation", {})),
            "workspace_projection_error": dict(getattr(self, "_last_workspace_projection_error", {})),
            "canvases": [{"document_id": d.document_id,
                "double_click": dict(getattr(d.canvas, "_last_double_click_diagnostic", {}))}
                for d in self.document_manager.documents if d.canvas is not None],
            "worker": worker.wait_diagnostic_snapshot() if worker else {"status": "NO_WORKBENCH_WORKER"},
            "last_projected_node_id": node,
            "note": "一次只读采样；不唤醒运行、不发送输入。投影节点可能滞后，Root cause / wake source 未确定。"}

    def show_interaction_runtime_diagnostics(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("界面与运行诊断（只读）")
        box.setText("已读取本次界面路由和当前 Worker 栈。可展开详情复制；没有保存文件、截图或发送输入。")
        box.setDetailedText(json.dumps(self._interaction_runtime_diagnostics(), ensure_ascii=False, indent=2))
        box.exec()

    def _capture_active_document_view_state(self) -> None:
        try:
            document = self.active_document
            if document.canvas is not None and hasattr(document.canvas, "export_view_state"):
                document.view_state = CanvasViewState.from_dict(document.canvas.export_view_state())
        except RuntimeError:
            return

    def _activate_document_from_workspace(self, document_id: str) -> None:
        binding = self._runtime_document_binding
        if (
            binding is not None
            and binding.active
            and not self._runtime_worker_is_running()
            and document_id != binding.document_id
        ):
            # Synchronous runtime bridges still call a few UI-owned services.
            # Keep their document frozen until the run returns; worker-backed
            # runs may freely switch tabs because their request is detached.
            self.document_workspace.blockSignals(True)
            try:
                self.document_workspace.activate_document(binding.document_id)
            finally:
                self.document_workspace.blockSignals(False)
            self.status.showMessage(
                f"{binding.label}进行中，暂时不能切换离开运行文档。", 5000
            )
            return
        previous_id = self.document_manager.active_document_id
        if previous_id and previous_id != document_id:
            self._clear_inline_authoring_focus()
            previous = self.document_manager.get_blueprint(previous_id)
            if previous is not None and previous.canvas is not None and hasattr(previous.canvas, "export_view_state"):
                previous.view_state = CanvasViewState.from_dict(previous.canvas.export_view_state())
        document = self.document_manager.get_blueprint(document_id)
        if document is None:
            return
        self.document_manager.activate(document_id)
        if hasattr(self, "graph_canvas_minimap"):
            self.graph_canvas_minimap.set_canvas(document.canvas)
        if hasattr(self, "capture_preview_overlay"):
            overlay_visible = self.capture_preview_overlay.isVisible()
            self.capture_preview_overlay.set_anchor_widget(document.canvas.viewport())
            if overlay_visible:
                self.capture_preview_overlay.show()
                self.capture_preview_overlay.raise_()
        self._refresh_project_views(f"已切换文档：{document.display_name}", rebuild_canvas=False)
        self._check_external_blueprint_changes(check_disk=True)
        self._refresh_same_space_mode_projection()
        if hasattr(self, "runtime_command_island") and not self._runtime_worker_is_running():
            self._refresh_live_run_target()
        if hasattr(self, "self_authoring_panel") and hasattr(self, "final_workbench_shell"):
            try:
                if self._is_workbench_panel_visible("self_authoring"):
                    self.refresh_self_authoring_readiness()
            except Exception:
                pass

    def _on_document_order_changed(self, document_ids: list[str]) -> None:
        try:
            self.document_manager.reorder(document_ids)
        except ValueError:
            return
        self._save_document_workspace_session()

    def _update_document_tab(self, document: BlueprintDocument | None = None) -> None:
        target = document or self.active_document
        running = bool(
            self._runtime_document_binding is not None
            and self._runtime_document_binding.document_id == target.document_id
            and self._runtime_document_binding.active
        )
        self.document_workspace.set_document_title(target.document_id, target.tab_title(running=running))

    def _current_workspace_document(self) -> WorkspaceDocument | None:
        if not self._workspace_document_id:
            return None
        return self.document_manager.get_workspace(self._workspace_document_id)

    def _ensure_workspace_projection_document(self) -> WorkspaceDocument:
        current = self._current_workspace_document()
        if current is not None:
            if self._workspace_projection_ephemeral:
                reconciled = reconcile_ephemeral_workspace(
                    current.workspace,
                    self.document_manager.documents,
                )
                if reconciled is not current.workspace:
                    current.workspace = reconciled
                    current.document_revision = max(
                        current.document_revision,
                        reconciled.revision,
                    )
            return current
        workspace = deterministic_ephemeral_workspace(self.document_manager.documents)
        workspace = reconcile_ephemeral_workspace(
            workspace,
            self.document_manager.documents,
        )
        document = self.document_manager.add_workspace_document(
            workspace, activate=False
        )
        self._workspace_document_id = document.document_id
        self._workspace_projection_ephemeral = True
        return document

    def _project_navigation_projects(self):
        workspace_document = self._ensure_workspace_projection_document()
        return build_workspace_project_space_viewmodels(
            workspace_document.workspace,
            self.document_manager.documents,
            self._project_run_summaries,
            registry=self.registry,
        )

    def _record_workspace_projection_failure(self, exc: WorkspaceValidationError) -> None:
        # Workspace validation remains authoritative. An optional cross-document
        # projection must not prevent inspecting/editing the active Blueprint.
        self._last_workspace_projection_error = {"error_type": type(exc).__name__,
            "issue_codes": sorted({issue.partition(":")[0] for issue in exc.issues}),
            "issue_count": len(exc.issues)}
        self._unified_inspector_projection_by_project_id.clear()
        self.unified_inspector_host.clear_projection(
            "工作区投影校验失败：" + ", ".join(self._last_workspace_projection_error["issue_codes"])
            + "。当前 Blueprint 的节点/资源详情仍可使用；未修改项目身份。")
        self.status.showMessage("工作区投影不可用；当前蓝图详情仍可使用。请在窗口菜单读取诊断；没有修改项目身份或工作区文件。", 8000)

    def _workspace_project_view(self, project_id: str):
        return project_view_by_id(self._project_navigation_projects(), project_id)

    def _workspace_ref_for_project_id(self, project_id: str) -> str:
        project = self._workspace_project_view(project_id)
        return (
            project.identity.workspace_project_ref_id
            if project is not None
            else ""
        )

    def _refresh_workspace_authoring_context(self) -> None:
        if not hasattr(self, "project_navigation_overlay"):
            return
        document = self._current_workspace_document()
        if document is None:
            return
        label = document.display_name
        if self._workspace_projection_ephemeral:
            label = f"{label}（临时，先新建或另存为后才能编辑）"
        mode_projection = self._refresh_same_space_mode_projection()
        self.project_navigation_overlay.set_workspace_context(
            label=label,
            dirty=document.dirty,
            can_undo=bool(document.undo_stack),
            can_redo=bool(document.redo_stack),
            authoring_enabled=mode_projection.workspace_structure_authoring_enabled,
            layout_authoring_enabled=mode_projection.workspace_layout_authoring_enabled,
            module_layout_authoring_enabled=(
                mode_projection.module_layout_authoring_enabled
            ),
        )

    def _workspace_member_path(
        self,
        document: WorkspaceDocument,
        path_text: str,
    ) -> Path:
        candidate = Path(str(path_text or "").replace("\\", "/"))
        if candidate.is_absolute() or document.workspace_path is None:
            return candidate
        return document.workspace_path.parent / candidate

    def _load_available_workspace_projects(
        self,
        document: WorkspaceDocument,
    ) -> None:
        for membership in document.workspace.project_memberships:
            if membership.member_state == MEMBER_STATE_MISSING:
                continue
            path = self._workspace_member_path(
                document, membership.last_known_source_path
            )
            if path.exists():
                try:
                    candidate = load_blueprint_v2(path)
                    if require_project_uid(candidate) != membership.project_uid:
                        continue
                except Exception:
                    continue
                self.load_project(path, activate=False, quiet=True)

    def _require_formal_workspace_document(
        self,
        action_name: str,
    ) -> WorkspaceDocument | None:
        document = self._current_workspace_document()
        if document is None:
            self.status.showMessage("当前没有工作区文档。", 5000)
            return None
        if self._workspace_projection_ephemeral:
            self.status.showMessage(
                f"{action_name}需要先新建工作区或将临时项目空间另存为正式工作区。",
                7000,
            )
            return None
        if self._workspace_mode is not WorkspaceMode.EDIT:
            self.status.showMessage("仅编辑模式允许修改工作区。", 5000)
            return None
        return document

    def _require_formal_workspace_layout_document(
        self, action_name: str
    ) -> WorkspaceDocument | None:
        document = self._current_workspace_document()
        if document is None:
            self.status.showMessage("当前没有工作区文档。", 5000)
            return None
        if self._workspace_projection_ephemeral:
            self.status.showMessage(
                f"{action_name}需要先新建工作区或将临时项目空间另存为正式工作区。",
                7000,
            )
            return None
        projection = self._refresh_same_space_mode_projection()
        if not projection.workspace_layout_authoring_enabled:
            self.status.showMessage(
                f"当前 {projection.mode.value.upper()} 模式不允许修改工作区空间布局。",
                5000,
            )
            return None
        return document

    def _prepare_workspace_switch(self, action_name: str) -> bool:
        current = self._current_workspace_document()
        if current is None:
            return True
        if not self._confirm_close_workspace_document(current, action_name):
            return False
        self.document_manager.close(current.document_id)
        self._workspace_document_id = ""
        self._workspace_projection_ephemeral = True
        return True

    @Slot()
    def new_workspace_document(self) -> None:
        name, accepted = QInputDialog.getText(
            self,
            "新建工作区",
            "工作区名称：",
            text="Automation Studio Workspace",
        )
        if not accepted or not str(name).strip():
            return
        if not self._prepare_workspace_switch("切换到新工作区"):
            return
        document = self.document_manager.add_workspace_document(
            new_workspace(str(name).strip()),
            activate=False,
        )
        self._workspace_document_id = document.document_id
        self._workspace_projection_ephemeral = False
        self.project_navigation.show_project_space()
        self._refresh_project_navigation_views()
        self._save_document_workspace_session()
        self.status.showMessage(f"已新建工作区：{document.display_name}", 5000)

    @Slot()
    def open_workspace_document_dialog(self) -> None:
        current = self._current_workspace_document()
        start = (
            current.workspace_path.parent
            if current is not None and current.workspace_path is not None
            else Path.cwd()
        )
        path_text, _ = QFileDialog.getOpenFileName(
            self,
            "打开 Automation Studio Workspace",
            str(start),
            "Automation Studio Workspace (*.workspace.json *.json);;所有文件 (*)",
        )
        if not path_text:
            return
        path = Path(path_text)
        try:
            loaded = WorkspaceDocument.load(path)
        except Exception as exc:
            QMessageBox.critical(
                self,
                "打开工作区失败",
                f"无法打开工作区：\n{path}\n\n{exc}",
            )
            return
        if not self._prepare_workspace_switch("打开其他工作区"):
            return
        try:
            document = self.document_manager.add_workspace_document(
                loaded.workspace,
                workspace_path=path,
                activate=False,
            )
        except Exception as exc:
            QMessageBox.critical(
                self,
                "打开工作区失败",
                f"无法打开工作区：\n{path}\n\n{exc}",
            )
            return
        self._workspace_document_id = document.document_id
        self._workspace_projection_ephemeral = False
        self._load_available_workspace_projects(document)
        self.project_navigation.show_project_space()
        self._refresh_project_navigation_views()
        self._save_document_workspace_session()
        self.status.showMessage(f"已打开工作区：{path}", 6000)

    def _save_workspace_document(
        self,
        document: WorkspaceDocument,
        *,
        save_as: bool = False,
    ) -> bool:
        target = document.workspace_path
        if save_as or target is None:
            suggested = target or (
                Path.cwd() / "workspaces" / f"{document.display_name}.workspace.json"
            )
            path_text, _ = QFileDialog.getSaveFileName(
                self,
                "保存 Automation Studio Workspace",
                str(suggested),
                "Automation Studio Workspace (*.workspace.json *.json);;所有文件 (*)",
            )
            if not path_text:
                return False
            target = Path(path_text)
            duplicate = self.document_manager.find_any_by_path(target)
            if duplicate is not None and duplicate.document_id != document.document_id:
                QMessageBox.warning(
                    self,
                    "保存工作区失败",
                    "该路径已由另一个文档打开。",
                )
                return False
        try:
            document.save(target)
            self.document_manager.set_workspace_path(document.document_id, target)
        except Exception as exc:
            QMessageBox.critical(
                self,
                "保存工作区失败",
                f"无法保存工作区：\n{target}\n\n{exc}",
            )
            return False
        self._workspace_projection_ephemeral = False
        self._refresh_project_navigation_views()
        self._save_document_workspace_session()
        self.status.showMessage(f"已保存工作区：{target}", 6000)
        return True

    @Slot()
    def save_workspace_document(self) -> None:
        document = self._current_workspace_document()
        if document is not None:
            self._save_workspace_document(
                document,
                save_as=self._workspace_projection_ephemeral,
            )

    @Slot()
    def save_workspace_document_as(self) -> None:
        document = self._current_workspace_document()
        if document is not None:
            self._save_workspace_document(document, save_as=True)

    @Slot()
    def add_project_to_workspace(self) -> None:
        document = self._require_formal_workspace_document("添加项目")
        if document is None:
            return
        start = document.workspace_path.parent if document.workspace_path else Path.cwd()
        path_text, _ = QFileDialog.getOpenFileName(
            self,
            "添加 Blueprint v2 到工作区",
            str(start),
            "Blueprint v2 (*.blueprint_v2.json *.json);;所有文件 (*)",
        )
        if not path_text:
            return
        path = Path(path_text)
        blueprint_document = self.load_project(path, activate=False, quiet=True)
        if blueprint_document is None:
            QMessageBox.warning(
                self,
                "添加失败",
                "所选文件不是有效 Blueprint v2 项目。",
            )
            return
        if not has_explicit_project_editing_identity(blueprint_document.project):
            materialize_project_editing_identity(blueprint_document.project)
            blueprint_document.dirty = True
        try:
            changed = document.apply_command(
                "添加工作区项目",
                lambda current: add_workspace_project_with_position(
                    current,
                    blueprint_document.project,
                    path,
                ),
            )
        except (WorkspaceValidationError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "添加项目失败", str(exc))
            return
        if changed:
            self._refresh_project_navigation_views()
            self.status.showMessage(f"已添加项目：{path.name}", 5000)

    @Slot(str)
    def remove_project_from_workspace(self, project_id: str) -> None:
        document = self._require_formal_workspace_document("移除项目")
        view = self._workspace_project_view(project_id)
        ref_id = self._workspace_ref_for_project_id(project_id)
        if document is None or view is None or not ref_id:
            return
        if not self._allow_destructive_edit(
            "移除运行项目的工作区引用",
            document_id=view.identity.document_id,
        ):
            return
        reply = QMessageBox.question(
            self,
            "移除工作区项目",
            f"从工作区移除“{view.identity.display_name}”？\n\n磁盘上的项目文件不会被删除。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        if document.apply_command(
            "移除工作区项目",
            lambda current: remove_workspace_project(current, ref_id),
        ):
            self.project_navigation.show_project_space()
            self._refresh_project_navigation_views()
            self.status.showMessage("已移除工作区引用；项目文件未删除。", 6000)

    def _select_relink_path(self, title: str) -> Path | None:
        document = self._current_workspace_document()
        start = (
            document.workspace_path.parent
            if document is not None and document.workspace_path is not None
            else Path.cwd()
        )
        path_text, _ = QFileDialog.getOpenFileName(
            self,
            title,
            str(start),
            "Blueprint v2 (*.blueprint_v2.json *.json);;所有文件 (*)",
        )
        return Path(path_text) if path_text else None

    @Slot(str)
    def relink_workspace_project(self, project_id: str) -> None:
        document = self._require_formal_workspace_document("Relink")
        ref_id = self._workspace_ref_for_project_id(project_id)
        path = self._select_relink_path("Relink 缺失项目")
        if document is None or not ref_id or path is None:
            return
        try:
            changed = document.apply_command(
                "Relink 工作区项目",
                lambda current: relink_missing_workspace_project(current, ref_id, path),
            )
        except (WorkspaceRelinkError, WorkspaceValidationError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Relink 失败", str(exc))
            return
        if changed:
            self.load_project(path, activate=False, quiet=True)
            self._refresh_project_navigation_views()
            self.status.showMessage("Relink 已完成并通过 project_uid 校验。", 6000)

    @Slot(str)
    def replace_workspace_project_reference(self, project_id: str) -> None:
        document = self._require_formal_workspace_document("Replace Reference")
        ref_id = self._workspace_ref_for_project_id(project_id)
        path = self._select_relink_path("Replace Missing Reference")
        if document is None or not ref_id or path is None:
            return
        reply = QMessageBox.warning(
            self,
            "确认替换项目引用",
            "Replace Reference 会保留 workspace_project_ref_id，但明确替换为另一个 project_uid。",
            QMessageBox.Ok | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if reply != QMessageBox.Ok:
            return
        try:
            changed = document.apply_command(
                "Replace 工作区项目引用",
                lambda current: replace_missing_workspace_project_reference(
                    current,
                    ref_id,
                    path,
                ),
            )
        except (WorkspaceValidationError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Replace Reference 失败", str(exc))
            return
        if changed:
            self.load_project(path, activate=False, quiet=True)
            self._refresh_project_navigation_views()
            self.status.showMessage("已显式替换工作区项目引用。", 6000)

    @Slot(str, float, float)
    def _request_commit_workspace_project_position(
        self,
        project_id: str,
        x: float,
        y: float,
    ) -> None:
        document = self._require_formal_workspace_layout_document("移动项目细胞")
        ref_id = self._workspace_ref_for_project_id(project_id)
        if document is None or not ref_id:
            self._refresh_project_navigation_views()
            return
        try:
            changed = document.apply_command(
                f"移动工作区项目:{ref_id}",
                lambda current: set_workspace_project_position(
                    current,
                    ref_id,
                    x=float(x),
                    y=float(y),
                ),
            )
        except (WorkspaceValidationError, ValueError, KeyError) as exc:
            self.status.showMessage(f"项目位置提交失败：{exc}", 7000)
            self._refresh_project_navigation_views()
            return
        self._refresh_project_navigation_views()
        if changed:
            self.status.showMessage("已提交一次工作区项目位置历史记录。", 4000)

    @Slot()
    def undo_workspace_edit(self) -> None:
        document = self._require_formal_workspace_document("撤销")
        if document is not None and document.undo():
            self.project_navigation.show_project_space()
            self._refresh_project_navigation_views()

    @Slot()
    def redo_workspace_edit(self) -> None:
        document = self._require_formal_workspace_document("重做")
        if document is not None and document.redo():
            self.project_navigation.show_project_space()
            self._refresh_project_navigation_views()

    @Slot(str)
    def add_workspace_relation(self, source_project_id: str) -> None:
        document = self._require_formal_workspace_document("新增工作区关系")
        source_ref = self._workspace_ref_for_project_id(source_project_id)
        if document is None or not source_ref:
            return
        labels = ("导航引用", "资源引用")
        label, accepted = QInputDialog.getItem(
            self,
            "新增工作区关系",
            "关系类型：",
            list(labels),
            0,
            False,
        )
        if not accepted:
            return
        try:
            if label == "导航引用":
                targets = [
                    item
                    for item in self._project_navigation_projects()
                    if item.identity.workspace_project_ref_id != source_ref
                ]
                if not targets:
                    self.status.showMessage("没有可作为导航引用目标的其他项目。", 5000)
                    return
                target_labels = [item.identity.display_name for item in targets]
                target_label, target_accepted = QInputDialog.getItem(
                    self,
                    "新增导航引用",
                    "目标项目：",
                    target_labels,
                    0,
                    False,
                )
                if not target_accepted:
                    return
                target = targets[target_labels.index(target_label)]
                transform = lambda current: add_workspace_editing_relation(
                    current,
                    relation_kind=RELATION_DECLARED_NAVIGATION_REFERENCE,
                    source_workspace_project_ref_id=source_ref,
                    target_workspace_project_ref_id=(
                        target.identity.workspace_project_ref_id
                    ),
                )
            else:
                resource_ref, resource_accepted = QInputDialog.getText(
                    self,
                    "新增资源引用",
                    "资源引用标识：",
                )
                if not resource_accepted or not str(resource_ref).strip():
                    return
                transform = lambda current: add_workspace_editing_relation(
                    current,
                    relation_kind=RELATION_DECLARED_RESOURCE_REFERENCE,
                    source_workspace_project_ref_id=source_ref,
                    resource_ref=str(resource_ref).strip(),
                )
            changed = document.apply_command("新增工作区编辑关系", transform)
        except (WorkspaceValidationError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "新增关系失败", str(exc))
            return
        if changed:
            self._refresh_project_navigation_views()

    @Slot()
    def remove_workspace_relation(self) -> None:
        document = self._require_formal_workspace_document("删除工作区关系")
        if document is None:
            return
        relations = tuple(document.workspace.declared_editing_relations)
        if not relations:
            self.status.showMessage("当前工作区没有显式编辑关系。", 4000)
            return
        labels = [
            f"{item.relation_kind} · {item.relation_id[:8]}" for item in relations
        ]
        label, accepted = QInputDialog.getItem(
            self,
            "删除工作区关系",
            "选择关系：",
            labels,
            0,
            False,
        )
        if not accepted:
            return
        relation = relations[labels.index(label)]
        if document.apply_command(
            "删除工作区编辑关系",
            lambda current: remove_workspace_editing_relation(
                current,
                relation.relation_id,
            ),
        ):
            self._refresh_project_navigation_views()

    def _sync_workspace_project_path_for_document(
        self,
        document: BlueprintDocument,
    ) -> None:
        workspace_document = self._current_workspace_document()
        if (
            workspace_document is None
            or self._workspace_projection_ephemeral
            or document.project_path is None
        ):
            return
        try:
            project_uid = require_project_uid(document.project)
        except Exception:
            return
        membership = next(
            (
                item
                for item in workspace_document.workspace.project_memberships
                if item.project_uid == project_uid
            ),
            None,
        )
        if membership is None:
            return
        path_text = str(document.project_path).replace("\\", "/")
        if membership.last_known_source_path == path_text:
            return
        from automation_studio.workspace_project import update_workspace_project_path

        workspace_document.apply_command(
            "更新项目路径",
            lambda current: update_workspace_project_path(
                current,
                membership.workspace_project_ref_id,
                document.project_path,
            ),
        )

    def _load_project_quick_switch_favorite_ids(self) -> tuple[str, ...]:
        raw = self._workspace_settings.value(
            "navigation/quick_switcher_favorites_v0_1",
            "[]",
        )
        if isinstance(raw, (list, tuple)):
            values = raw
        else:
            try:
                values = json.loads(str(raw or "[]"))
            except (TypeError, ValueError, json.JSONDecodeError):
                values = []
        if not isinstance(values, (list, tuple)):
            return ()
        return tuple(sorted({str(item) for item in values if str(item)}))

    def _save_project_quick_switch_favorites(self) -> None:
        snapshot = self.project_quick_switch_favorites.snapshot()
        self._workspace_settings.setValue(
            "navigation/quick_switcher_favorites_v0_1",
            json.dumps(list(snapshot.target_ids), ensure_ascii=False),
        )

    def _project_quick_switch_catalog(self):
        self._quick_switch_catalog_revision += 1
        panel_labels = {
            "node_palette": "节点库",
            "global_watcher": "全局监视器",
            "resources": "资源",
            "details": "详情",
            "runtime_debug": "调试中心",
            "project_diagnostics": "项目诊断",
            "minimap": "小地图",
        }
        catalog = build_canvas_global_search_catalog(
            self.document_manager.documents,
            panel_labels=panel_labels,
            runtime_views=self._project_run_viewmodels,
            revision=self._quick_switch_catalog_revision,
        )
        before = self.project_quick_switch_favorites.snapshot()
        eligible_ids = (
            item.target_id for item in catalog.targets if item.favorite_eligible
        )
        after = self.project_quick_switch_favorites.retain_known(eligible_ids)
        if after.revision != before.revision:
            self._save_project_quick_switch_favorites()
        return catalog

    def show_project_quick_switcher(self) -> None:
        dialog = ProjectQuickSwitcherDialog(
            self._project_quick_switch_catalog(),
            self.project_quick_switch_favorites,
            self,
        )
        dialog.favorites_changed.connect(
            lambda _snapshot: self._save_project_quick_switch_favorites()
        )
        if dialog.exec() != ProjectQuickSwitcherDialog.Accepted:
            return
        target = dialog.selected_target
        if target is None:
            return
        current = target_by_id(self._project_quick_switch_catalog(), target.target_id)
        if current is None:
            self.status.showMessage("全局搜索目标已失效，未执行导航。", 5000)
            return
        self._open_project_quick_switch_target(current)

    def _open_project_quick_switch_target(self, target: QuickSwitchTarget) -> None:
        route = target.route
        if route is QuickSwitchRoute.PANEL:
            if target.panel_key == "minimap":
                self.show_graph_canvas_minimap()
            elif target.panel_key:
                self._show_workbench_panel(target.panel_key)
            return
        if route in {
            QuickSwitchRoute.DOCUMENT_EDITOR,
            QuickSwitchRoute.INSTANCE_EDITOR,
            QuickSwitchRoute.NODE_EDITOR,
            QuickSwitchRoute.RESOURCE_PANEL,
            QuickSwitchRoute.RUNTIME_DEBUG,
            QuickSwitchRoute.FAILURE_DETAIL,
        }:
            document = self.document_manager.get_blueprint(target.document_id)
            if document is None:
                self.status.showMessage("全局搜索文档已关闭或失效。", 5000)
                return
            if self.active_document.document_id != document.document_id:
                self.document_workspace.activate_document(document.document_id)
            if route is QuickSwitchRoute.DOCUMENT_EDITOR:
                self.status.showMessage(f"已定位文档：{document.display_name}", 4000)
                return
            if route is QuickSwitchRoute.INSTANCE_EDITOR:
                instance = self._find_subblueprint_instance(target.module_id)
                if instance is None:
                    self.status.showMessage("子蓝图实例目标已失效。", 5000)
                    return
                self.canvas.select_instance(target.module_id)
                self.status.showMessage(f"已定位实例：{target.label}", 5000)
                return
            if route is QuickSwitchRoute.NODE_EDITOR:
                node = self._find_node(target.node_id)
                if node is None:
                    self.status.showMessage("节点目标已失效。", 5000)
                    return
                self.canvas.select_node(target.node_id)
                self.status.showMessage(f"已定位节点：{target.label}", 5000)
                return
            if route is QuickSwitchRoute.RESOURCE_PANEL:
                resource = self._find_resource(target.resource_id)
                if resource is None:
                    self.status.showMessage("资源目标已失效。", 5000)
                    return
                self._show_workbench_panel("resources")
                self.resource_panel.select_resource(target.resource_id)
                self._on_resource_selected(target.resource_id)
                return
            if route is QuickSwitchRoute.RUNTIME_DEBUG:
                self.show_runtime_debug_panel()
                return
            if route is QuickSwitchRoute.FAILURE_DETAIL:
                self.show_runtime_debug_panel(refresh_history=False)
                self.runtime_debug.focus_failure_detail()
                return

        # Historical ProjectSpace/ModuleSpace routes remain readable for old
        # favorites only; the current global-search catalog never emits them.
        project = self._activate_navigation_project(target.project_id)
        if project is None or project.identity.document_id != target.document_id:
            self.status.showMessage("快速切换项目身份不匹配，已拒绝导航。", 5000)
            return
        if route is QuickSwitchRoute.PROJECT_MODULE_SPACE:
            self._open_project_module_space(project.identity.project_id)
            return
        if route is QuickSwitchRoute.MODULE_EDITOR_PORTAL:
            module = module_view_by_id(project, target.module_id)
            if module is None:
                self.status.showMessage("模块目标已失效，未执行导航。", 5000)
                self.project_navigation.show_module_space(
                    project.identity.project_id,
                    project_label=project.identity.display_name,
                )
                self._refresh_project_navigation_views()
                return
            self._open_module_editor_target(
                project.identity.project_id,
                module.identity.module_id,
                module.editor_target,
            )
            return
        if route is QuickSwitchRoute.MODULE_DETAIL:
            module = module_view_by_id(project, target.module_id)
            if module is None:
                self.status.showMessage("兼容模块详情目标已失效，未执行导航。", 5000)
                self.project_navigation.show_module_space(
                    project.identity.project_id,
                    project_label=project.identity.display_name,
                )
                self._refresh_project_navigation_views()
                return
            self._open_module_drilldown(
                project.identity.project_id,
                module.identity.module_id,
            )
            return
        if route is QuickSwitchRoute.NODE_EDITOR:
            if not target.node_id or self._find_node(target.node_id) is None:
                self.status.showMessage("节点目标已失效，未执行导航。", 5000)
                return
            self._open_project_editor(project.identity.project_id)
            self.canvas.select_node(target.node_id)
            self.status.showMessage(f"已定位节点：{target.label}", 5000)
            return
        if route is QuickSwitchRoute.RESOURCE_PANEL:
            resource = self._find_resource(target.resource_id)
            if resource is None:
                self.status.showMessage("资源目标已失效，未执行导航。", 5000)
                return
            module = next(
                (
                    item
                    for item in project.modules
                    if item.identity.module_kind == ModuleKind.MODEL_RESOURCES.value
                ),
                None,
            )
            if module is None:
                self.status.showMessage("资源模块入口不存在，未执行导航。", 5000)
                return
            self._open_module_editor_target(
                project.identity.project_id,
                module.identity.module_id,
                module.editor_target,
            )
            self.resource_panel.select_resource(target.resource_id)
            self._on_resource_selected(target.resource_id)
            return
        if route is QuickSwitchRoute.FAILURE_DETAIL:
            if target.run_id:
                view = self._project_run_viewmodels.get(project.identity.document_id)
                if view is None or view.run_id != target.run_id:
                    self.status.showMessage("故障目标所属运行已更新，未显示旧诊断。", 5000)
                    return
            self.show_runtime_debug_panel(refresh_history=False)
            self.runtime_debug.focus_failure_detail()
            self.status.showMessage(f"已定位只读故障诊断：{target.label}", 5000)
            return
        if route is QuickSwitchRoute.RUNTIME_DEBUG:
            if target.run_id:
                view = self._project_run_viewmodels.get(project.identity.document_id)
                if view is None or view.run_id != target.run_id:
                    self.status.showMessage("运行状态目标已更新，未打开旧运行事实。", 5000)
                    return
            module = next(
                (
                    item
                    for item in project.modules
                    if item.identity.module_kind == ModuleKind.RUN_RECORDS.value
                ),
                None,
            )
            if module is not None:
                self._open_module_editor_target(
                    project.identity.project_id,
                    module.identity.module_id,
                    module.editor_target,
                )
            else:
                self.show_runtime_debug_panel()
            return
        self.status.showMessage("未知全局搜索目标，已拒绝导航。", 5000)

    def _record_project_run_summary(self, view: ProductRunViewModel) -> bool:
        binding = self._runtime_document_binding
        expected_run_id = str(getattr(self, "_runtime_worker_run_id", "") or "")
        if binding is None or not binding.document_id:
            return False
        if expected_run_id and view.run_id != expected_run_id:
            return False
        candidate = ProjectRunSummary.from_view_model(binding.document_id, view)
        current = self._project_run_summaries.get(binding.document_id)
        if current is not None:
            if current.run_id == candidate.run_id and current.view_revision > candidate.view_revision:
                return False
        self._project_run_summaries[binding.document_id] = candidate
        current_view = self._project_run_viewmodels.get(binding.document_id)
        if (
            current_view is None
            or current_view.run_id != view.run_id
            or current_view.revision <= view.revision
        ):
            self._project_run_viewmodels[binding.document_id] = view
        projects = self._project_navigation_projects()
        project = project_view_by_document_id(projects, binding.document_id)
        if project is not None:
            overlay = build_spatial_runtime_overlay(
                project,
                view,
                document_id=binding.document_id,
            )
            if overlay.accepted:
                current_overlay = self._project_runtime_overlays.get(binding.document_id)
                if (
                    current_overlay is None
                    or current_overlay.run_id != overlay.run_id
                    or current_overlay.view_revision <= overlay.view_revision
                ):
                    self._project_runtime_overlays[binding.document_id] = overlay
        return True

    def _sync_editor_portal_escape_shortcut(self) -> None:
        shortcut = getattr(self, "editor_portal_escape_shortcut", None)
        if shortcut is not None:
            shortcut.setEnabled(False)

    def _focus_active_blueprint_canvas(self) -> None:
        """Keep the active document GraphCanvas as the visible product surface."""
        try:
            document = self.active_document
        except RuntimeError:
            return
        canvas = document.canvas
        if canvas is None:
            return
        self.document_workspace.show()
        self.document_workspace.raise_()
        canvas.show()
        canvas.setFocus(Qt.OtherFocusReason)
        shell = getattr(self, "final_workbench_shell", None)
        if shell is not None and hasattr(shell, "raise_visible_overlays"):
            shell.raise_visible_overlays()

    def _unified_inspector_projection_for_project(
        self, project_id: str
    ) -> UnifiedInspectorProjection | None:
        return self._unified_inspector_projection_by_project_id.get(
            str(project_id or "")
        )

    def _active_unified_inspector_projection(self) -> UnifiedInspectorProjection | None:
        try:
            document_id = self.active_document.document_id
        except RuntimeError:
            return None
        project = next(
            (
                item
                for item in self._project_navigation_projects()
                if item.identity.document_id == document_id
            ),
            None,
        )
        if project is None:
            return None
        return self._unified_inspector_projection_for_project(
            project.identity.project_id
        )

    def _refresh_unified_inspector_projection(
        self, *, projects: tuple[ProjectSpaceViewModel, ...] | None = None,
    ) -> None:
        """Publish Inspector targets without a spatial Overlay or Scene owner."""
        refresh_started = self._active_canvas_performance_begin()
        projects_started = self._active_canvas_performance_begin()
        try:
            if projects is None:
                projects = self._project_navigation_projects()
        except WorkspaceValidationError as exc:
            self._record_workspace_projection_failure(exc)
            self._active_canvas_performance_end("unified_inspector_refresh", refresh_started)
            return
        self._last_workspace_projection_error = {}
        self._active_canvas_performance_end("workspace_project_viewmodels", projects_started)
        valid_project_ids = {item.identity.project_id for item in projects}
        self._unified_inspector_projection_by_project_id = {
            project_id: projection
            for project_id, projection in self._unified_inspector_projection_by_project_id.items()
            if project_id in valid_project_ids
        }
        try:
            active_document_id = self.active_document.document_id
        except RuntimeError:
            self.unified_inspector_host.clear_projection()
            self._active_canvas_performance_end("unified_inspector_refresh", refresh_started)
            return
        project = next(
            (item for item in projects if item.identity.document_id == active_document_id),
            None,
        )
        if project is None:
            self.unified_inspector_host.clear_projection()
            self._active_canvas_performance_end("unified_inspector_refresh", refresh_started)
            return
        state = self.project_navigation.snapshot()
        build_started = self._active_canvas_performance_begin()
        projection = build_unified_inspector_projection(
            project,
            view=self._project_run_viewmodels.get(active_document_id),
            overlay=self._project_runtime_overlays.get(active_document_id),
            drilldown=self.project_navigation_overlay.failure_drilldowns.get(
                project.identity.project_id
            ),
            selected_module_id=str(getattr(state, "selected_module_id", "") or ""),
            selected_node_id=self.selected_node_id,
            selected_resource_id=self.selected_resource_id,
        )
        self._active_canvas_performance_end(
            "unified_inspector_projection_build", build_started
        )
        self._unified_inspector_projection_by_project_id[
            project.identity.project_id
        ] = projection
        if self.unified_inspector_host.projection == projection:
            self._active_canvas_performance_increment(
                "unified_inspector_equivalent_projection_skips"
            )
        else:
            host_started = self._active_canvas_performance_begin()
            self.unified_inspector_host.set_projection(projection)
            self._active_canvas_performance_end(
                "unified_inspector_host_apply", host_started
            )
        drilldown = self.project_navigation_overlay.failure_drilldowns.get(
            project.identity.project_id
        )
        if drilldown is not None and getattr(drilldown, "accepted", False):
            self.unified_inspector_host.set_failure_snapshot(drilldown)
        self._active_canvas_performance_end("unified_inspector_refresh", refresh_started)

    def _refresh_project_navigation_views(self) -> None:
        """Refresh non-spatial project facts without reviving the retired Overlay.

        V4.301.0 Hotfix8 deliberately keeps project/module authoring services and
        runtime summaries available to menus and panels, while the active
        BlueprintDocument canvas remains the only central product surface.
        """
        try:
            projects = self._project_navigation_projects()
        except WorkspaceValidationError as exc:
            self._record_workspace_projection_failure(exc)
            self._focus_active_blueprint_canvas()
            return
        valid_document_ids = {item.identity.document_id for item in projects}
        for document_id in tuple(self._project_runtime_overlays):
            if document_id not in valid_document_ids:
                self._project_runtime_overlays.pop(document_id, None)
        for document_id in tuple(self._project_run_viewmodels):
            if document_id not in valid_document_ids:
                self._project_run_viewmodels.pop(document_id, None)
        if self._contextual_portal_target is not None:
            self._clear_contextual_portal_binding()
        self._sync_editor_portal_escape_shortcut()
        self._refresh_workspace_authoring_context()
        self._refresh_unified_inspector_projection(projects=projects)
        self._focus_active_blueprint_canvas()

    def _set_orchestrator_task_flow_context(self, enabled: bool) -> None:
        """Switch only the palette/display context; the existing Blueprint canvas remains authoritative."""
        enabled = bool(enabled)
        if hasattr(self, "node_palette"):
            self.node_palette.set_task_flow_context(enabled)
        if hasattr(self, "canvas"):
            self.canvas.setProperty("orchestrator_task_flow_context", enabled)
            self.canvas.viewport().update()

    def _clear_contextual_portal_binding(self) -> None:
        portal_target = self._contextual_portal_target
        self._contextual_portal_target = None
        self._contextual_portal_source_document_id = ""
        self._contextual_portal_target_document_id = ""
        shell = getattr(self, "final_workbench_shell", None)
        # Portal navigation owns only the contextual target it published.  A
        # restored or manually opened provider (for example ``details``) uses
        # the same authoritative ContextualWorkbenchTargetStore but is not a
        # Portal binding.  Leaving/initialising the Portal route must therefore
        # clear the shell only while its current immutable target is exactly the
        # target previously committed by this binding.
        if (
            shell is not None
            and portal_target is not None
            and shell.contextual_target == portal_target
        ):
            shell.clear_contextual_target()

    def _resolve_contextual_module_target(
        self,
        project_view,
        module,
        *,
        allow_document_only_blueprint: bool = False,
    ) -> ContextualWorkbenchTarget:
        """Resolve one module to one exact existing editor/provider target.

        A non-empty Blueprint reference may load its exact saved document, but
        it never falls back to whichever Blueprint happens to be active.
        """

        source_document = self.document_manager.get_blueprint(
            project_view.identity.document_id
        )
        if (
            source_document is not None
            and module.editor_target == EDITOR_TARGET_BLUEPRINT
            and str(module.identity.blueprint_ref or "").strip()
        ):
            reference_path = resolve_blueprint_ref_path(
                source_document,
                module.identity.blueprint_ref,
            )
            if (
                reference_path is not None
                and self.document_manager.find_by_path(reference_path) is None
            ):
                self.load_project(reference_path, activate=False, quiet=True)
        resolver = (
            build_module_authoring_portal_target
            if allow_document_only_blueprint
            else build_contextual_workbench_target
        )
        return resolver(
            project_view,
            module,
            self.document_manager.documents,
        )

    def _apply_contextual_module_target(
        self,
        target: ContextualWorkbenchTarget,
    ) -> ContextualWorkbenchTarget:
        """Resolve one exact target onto the existing document/editor providers.

        Blueprint targets activate their existing document tab and GraphCanvas
        directly.  Non-Blueprint providers may still use the contextual shell,
        but no editor Portal or spatial Overlay is created.
        """

        if target.exposes_existing_blueprint:
            activated = self.document_workspace.activate_document(
                target.target_document_id
            )
            if (
                not activated
                or self.document_manager.active_document_id
                != target.target_document_id
            ):
                return replace(
                    target,
                    availability=ContextualTargetAvailability.UNAVAILABLE,
                    surface_kind=ContextualSurfaceKind.UNAVAILABLE,
                    diagnostic_code="BLUEPRINT_TARGET_ACTIVATION_REJECTED",
                    associated_node_ids=(),
                )
            if target.associated_node_ids:
                self.canvas.select_nodes(list(target.associated_node_ids))
            self.canvas.setFocus(Qt.OtherFocusReason)
            self.final_workbench_shell.clear_contextual_target()
            return target

        return self.final_workbench_shell.apply_contextual_target(target)

    def show_project_space_navigation(self) -> None:
        """Compatibility route: reveal the active root Blueprint canvas."""
        self._set_orchestrator_task_flow_context(False)
        self._clear_contextual_portal_binding()
        self._focus_active_blueprint_canvas()
        self.status.showMessage("当前产品表面为活动 Blueprint 画布。", 4000)

    def show_current_module_space_navigation(self) -> None:
        """Compatibility route retained for menus; no module-space surface exists."""
        self._set_orchestrator_task_flow_context(False)
        self._focus_active_blueprint_canvas()
        self.status.showMessage("模块以当前 Blueprint 节点关联呈现；没有独立模块空间。", 5000)

    def _activate_navigation_project(self, project_id: str):
        projects = self._project_navigation_projects()
        project_view = project_view_by_id(projects, project_id)
        if project_view is None:
            self.status.showMessage("项目入口已失效，已返回项目空间。", 5000)
            self.show_project_space_navigation()
            return None
        document_id = project_view.identity.document_id
        if not document_id:
            workspace_document = self._current_workspace_document()
            if (
                workspace_document is not None
                and project_view.identity.member_state != MEMBER_STATE_MISSING
                and project_view.identity.project_path
            ):
                path = self._workspace_member_path(
                    workspace_document,
                    project_view.identity.project_path,
                )
                loaded = None
                try:
                    candidate = load_blueprint_v2(path)
                    if require_project_uid(candidate) == project_view.identity.project_uid:
                        loaded = self.load_project(path, activate=False, quiet=True)
                except Exception:
                    loaded = None
                if loaded is not None:
                    self._refresh_project_navigation_views()
                    project_view = project_view_by_id(
                        self._project_navigation_projects(),
                        project_id,
                    )
                    document_id = (
                        project_view.identity.document_id
                        if project_view is not None
                        else ""
                    )
            if not document_id:
                self.status.showMessage(
                    "项目引用当前不可用；请使用 Relink 或 Replace Reference。",
                    6000,
                )
                return None
        if document_id != self.document_manager.active_document_id:
            self.document_workspace.activate_document(document_id)
        if self.document_manager.active_document_id != document_id:
            self.status.showMessage(
                "当前运行边界暂时冻结了文档切换；导航没有中断运行。",
                5000,
            )
            return None
        return project_view

    @Slot(str)
    def _open_project_module_space(self, project_id: str) -> None:
        self._set_orchestrator_task_flow_context(False)
        self._clear_contextual_portal_binding()
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return
        self.project_navigation.show_module_space(
            project_view.identity.project_id,
            project_label=project_view.identity.display_name,
        )
        self._refresh_project_navigation_views()
        self.status.showMessage(
            f"已进入模块地图：{project_view.identity.display_name}",
            4000,
        )

    @Slot(str)
    def _open_project_editor(self, project_id: str) -> None:
        self._set_orchestrator_task_flow_context(False)
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return
        self.project_navigation.show_editor(
            project_view.identity.project_id,
            project_label=project_view.identity.display_name,
            editor_target=EDITOR_TARGET_BLUEPRINT,
            editor_label="蓝图编辑器",
        )
        self._refresh_project_navigation_views()
        self.canvas.setFocus(Qt.OtherFocusReason)
        self.status.showMessage(
            f"已打开蓝图编辑器：{project_view.identity.display_name}",
            4000,
        )

    def _project_module_definition_for_entry(
        self,
        project_id: str,
        module_entry_id: str,
    ) -> ProjectModuleDefinition | None:
        project_view = project_view_by_id(self._project_navigation_projects(), project_id)
        if project_view is None:
            return None
        prefix = f"{project_view.identity.project_id}:"
        entry_id = str(module_entry_id or "")
        if not entry_id.startswith(prefix):
            return None
        definition_id = entry_id[len(prefix):]
        return next(
            (
                item
                for item in effective_project_modules(self.active_document.project)
                if item.module_id == definition_id
            ),
            None,
        )

    def _association_node_ids(self, node_ids: object | None = None) -> tuple[str, ...]:
        candidates: list[str]
        if isinstance(node_ids, (list, tuple, set)):
            candidates = [str(item or "").strip() for item in node_ids]
        elif isinstance(node_ids, str):
            candidates = [str(node_ids or "").strip()]
        else:
            candidates = list(self.selected_node_ids)
            if not candidates and self.selected_node_id:
                candidates = [self.selected_node_id]
        valid = {str(node.id) for node in tuple(self.project.nodes)}
        return tuple(dict.fromkeys(item for item in candidates if item and item in valid))

    def _apply_project_module_node_association(
        self,
        node_ids: object,
        module_id: str,
    ) -> int:
        """Apply one legacy migration-only node membership edit.

        This method is intentionally not exposed by the normal product menus.
        Canonical module authoring uses ``SubBlueprintInstance.instance_id`` and
        ProjectModule ``blueprint_instance_id`` projection instead.
        """

        ids = self._association_node_ids(node_ids)
        if not ids:
            return 0
        target_module = str(module_id or "").strip()
        definitions = {item.module_id: item for item in effective_project_modules(self.project)}
        if target_module and target_module not in definitions:
            raise KeyError(f"unknown project module_id: {target_module}")

        history_label = (
            f"设置节点模块关联:{target_module}"
            if target_module
            else "清除节点模块关联"
        )
        before_snapshot = self._project_snapshot()
        self._begin_edit(history_label)
        service = ProjectModuleAuthoringService(self.project)
        changed = 0
        try:
            for node_id in ids:
                node = self._find_node(node_id)
                if node is None:
                    continue
                current = project_module_id_for_node(node)
                if current == target_module:
                    continue
                if target_module:
                    service.associate_node(target_module, node_id)
                elif current:
                    service.clear_node_association(node_id)
                else:
                    continue
                changed += 1
        except (KeyError, ProjectModuleValidationError, ValueError):
            self.project = BlueprintV2Project.from_dict(copy.deepcopy(before_snapshot))
            self._discard_noop_history_entry(history_label, before_snapshot)
            raise

        if not changed:
            self._discard_noop_history_entry(history_label, before_snapshot)
            return 0

        module_label = (
            definitions[target_module].display_name
            if target_module
            else "未关联"
        )
        self._mark_dirty(
            f"已将 {changed} 个节点的项目模块关联设置为：{module_label}"
        )
        self._refresh_project_views(
            "节点模块关联已更新",
            rebuild_canvas=False,
        )
        self.canvas.select_nodes(list(ids))
        return changed

    @Slot()
    def set_selected_nodes_project_module_association(self) -> None:
        ids = self._association_node_ids()
        if not ids:
            self.status.showMessage("请先在蓝图编辑器中选择至少一个节点。", 5000)
            return
        definitions = tuple(effective_project_modules(self.project))
        if not definitions:
            self.status.showMessage("当前项目没有可关联的项目模块。", 5000)
            return

        clear_label = "（解除项目模块关联）"
        labels = [clear_label]
        module_ids: list[str] = [""]
        for definition in definitions:
            labels.append(f"{definition.display_name} · {definition.module_id}")
            module_ids.append(definition.module_id)

        current_ids = {
            project_module_id_for_node(node)
            for node in self.project.nodes
            if node.id in ids
        }
        current_index = 0
        if len(current_ids) == 1:
            current = next(iter(current_ids))
            if current in module_ids:
                current_index = module_ids.index(current)

        choice, accepted = QInputDialog.getItem(
            self,
            "设置节点所属项目模块",
            f"为选中的 {len(ids)} 个节点选择项目模块：",
            labels,
            current_index,
            False,
        )
        if not accepted:
            return
        try:
            index = labels.index(str(choice))
            changed = self._apply_project_module_node_association(
                ids,
                module_ids[index],
            )
        except (KeyError, ProjectModuleValidationError, ValueError) as exc:
            self.status.showMessage(f"节点模块关联失败：{exc}", 7000)
            return
        if not changed:
            self.status.showMessage("节点模块关联没有变化。", 4000)

    def _create_project_module_from_draft(
        self,
        project_id: str,
        draft: ProjectModuleAuthoringDraft,
    ) -> ProjectModuleDefinition | None:
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return None
        history_label = "新建项目模块"
        before_snapshot = self._project_snapshot()
        self._begin_edit(history_label)
        try:
            created = ProjectModuleAuthoringService(self.project).create_module(
                module_kind=draft.module_kind,
                display_name=draft.display_name,
                description=draft.description,
                editor_label=draft.editor_label,
                target=draft.target,
            )
        except (ProjectModuleValidationError, ValueError) as exc:
            self._discard_noop_history_entry(history_label, before_snapshot)
            self.status.showMessage(f"模块创建失败：{exc}", 7000)
            return None
        self._mark_dirty()
        self._refresh_project_views(
            f"已创建模块：{created.display_name}", rebuild_canvas=False
        )
        self.project_navigation.show_module_space(
            project_view.identity.project_id,
            project_label=project_view.identity.display_name,
        )
        self._refresh_project_navigation_views()
        entry_id = f"{project_view.identity.project_id}:{created.module_id}"
        self.project_navigation_overlay.set_authoring_selection(entry_id)
        return created

    def _edit_project_module_from_draft(
        self,
        project_id: str,
        module_entry_id: str,
        draft: ProjectModuleAuthoringDraft,
    ) -> ProjectModuleDefinition | None:
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return None
        definition = self._project_module_definition_for_entry(
            project_id, module_entry_id
        )
        if definition is None:
            self.status.showMessage("模块身份已失效，未执行编辑。", 5000)
            return None
        history_label = f"编辑项目模块:{definition.module_id}"
        before_snapshot = self._project_snapshot()
        self._begin_edit(history_label)
        service = ProjectModuleAuthoringService(self.project)
        try:
            updated = service.update_module(
                definition.module_id,
                module_kind=draft.module_kind,
                display_name=draft.display_name,
                description=draft.description,
                editor_label=draft.editor_label,
                target_binding=draft.target,
            )
        except (ProjectModuleValidationError, ValueError, KeyError) as exc:
            self._discard_noop_history_entry(history_label, before_snapshot)
            self.status.showMessage(f"模块编辑失败：{exc}", 7000)
            return None
        self._mark_dirty()
        self._refresh_project_views(
            f"已更新模块：{updated.display_name}", rebuild_canvas=False
        )
        self.project_navigation.show_module_space(
            project_view.identity.project_id,
            project_label=project_view.identity.display_name,
        )
        self._refresh_project_navigation_views()
        self.project_navigation_overlay.set_authoring_selection(module_entry_id)
        return updated

    def _delete_project_module_by_entry_id(
        self,
        project_id: str,
        module_entry_id: str,
    ) -> ProjectModuleDefinition | None:
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return None
        definition = self._project_module_definition_for_entry(
            project_id, module_entry_id
        )
        if definition is None:
            self.status.showMessage("模块身份已失效，未执行删除。", 5000)
            return None
        history_label = f"删除项目模块:{definition.module_id}"
        before_snapshot = self._project_snapshot()
        self._begin_edit(history_label)
        try:
            removed = ProjectModuleAuthoringService(self.project).delete_module(
                definition.module_id
            )
        except ProjectModuleReferenceError as exc:
            self._discard_noop_history_entry(history_label, before_snapshot)
            self.status.showMessage(
                "模块仍被 Task Flow 引用，已拒绝删除："
                + ", ".join(exc.reference_ids),
                8000,
            )
            return None
        except (ProjectModuleValidationError, ValueError, KeyError) as exc:
            self._discard_noop_history_entry(history_label, before_snapshot)
            self.status.showMessage(f"模块删除失败：{exc}", 7000)
            return None
        self._mark_dirty()
        self.project_navigation.show_module_space(
            project_view.identity.project_id,
            project_label=project_view.identity.display_name,
        )
        self._refresh_project_views(
            f"已删除模块：{removed.display_name}", rebuild_canvas=False
        )
        return removed

    def _commit_project_module_spatial_position(
        self,
        project_id: str,
        module_entry_id: str,
        *,
        x: float,
        y: float,
    ) -> bool:
        """Commit one release-time layout edit as one validated history command.

        Transient drag motion remains inside the shared display projection and
        must never call this document-authoring boundary.
        """

        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return False
        definition = self._project_module_definition_for_entry(
            project_id, module_entry_id
        )
        if definition is None:
            self.status.showMessage("模块身份已失效，未提交空间位置。", 5000)
            return False
        service = ProjectSpatialLayoutAuthoringService(self.project)
        current = service.snapshot().position_map().get(definition.module_id)
        if current is not None and float(current.x) == float(x) and float(current.y) == float(y):
            return False
        history_label = f"移动项目模块:{definition.module_id}"
        before_snapshot = self._project_snapshot()
        self._begin_edit(history_label)
        try:
            service.set_module_position(definition.module_id, x=float(x), y=float(y))
        except (ProjectSpatialLayoutValidationError, ValueError, KeyError) as exc:
            self._discard_noop_history_entry(history_label, before_snapshot)
            self.status.showMessage(f"模块空间位置提交失败：{exc}", 7000)
            return False
        if self._project_snapshot() == before_snapshot:
            self._discard_noop_history_entry(history_label, before_snapshot)
            return False
        self._mark_dirty()
        self._refresh_project_views(
            f"已更新模块空间位置：{definition.display_name}",
            rebuild_canvas=False,
        )
        self._refresh_project_navigation_views()
        return True

    @Slot(str, str, float, float)
    def _request_commit_project_module_spatial_position(
        self,
        project_id: str,
        module_entry_id: str,
        x: float,
        y: float,
    ) -> None:
        if not self._commit_project_module_spatial_position(
            project_id, module_entry_id, x=float(x), y=float(y)
        ):
            # A rejected or stale drag preview must return to the authoritative
            # project document projection rather than becoming Qt-only truth.
            self._refresh_project_navigation_views()

    @Slot(str)
    def _request_reset_project_module_spatial_layout(self, project_id: str) -> None:
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return
        service = ProjectSpatialLayoutAuthoringService(self.project)
        default_layout = deterministic_default_project_spatial_layout(
            effective_project_modules(self.project)
        )
        if service.snapshot().to_dict() == default_layout.to_dict():
            self.status.showMessage("模块空间布局已经是默认状态。", 4000)
            self._refresh_project_navigation_views()
            return
        history_label = "重置项目模块空间布局"
        before_snapshot = self._project_snapshot()
        self._begin_edit(history_label)
        try:
            service.reset_to_default()
        except (ProjectSpatialLayoutValidationError, ValueError, KeyError) as exc:
            self._discard_noop_history_entry(history_label, before_snapshot)
            self.status.showMessage(f"模块空间布局重置失败：{exc}", 7000)
            self._refresh_project_navigation_views()
            return
        if self._project_snapshot() == before_snapshot:
            self._discard_noop_history_entry(history_label, before_snapshot)
            self._refresh_project_navigation_views()
            return
        self._mark_dirty()
        self._refresh_project_views("已恢复默认模块空间布局", rebuild_canvas=False)
        self._refresh_project_navigation_views()

    @Slot(str)
    def _request_create_project_module(self, project_id: str) -> None:
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return
        dialog = ProjectModuleAuthoringDialog(parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._create_project_module_from_draft(project_id, dialog.draft())

    @Slot(str, str)
    def _request_edit_project_module(
        self, project_id: str, module_entry_id: str
    ) -> None:
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return
        if not self._allow_destructive_edit(
            "修改运行项目的模块绑定",
            document_id=project_view.identity.document_id,
        ):
            return
        definition = self._project_module_definition_for_entry(
            project_id, module_entry_id
        )
        if definition is None:
            self.status.showMessage("模块身份已失效，未打开编辑器。", 5000)
            return
        dialog = ProjectModuleAuthoringDialog(
            definition=definition, parent=self
        )
        if dialog.exec() != QDialog.Accepted:
            return
        self._edit_project_module_from_draft(
            project_id, module_entry_id, dialog.draft()
        )

    @Slot(str, str)
    def _request_delete_project_module(
        self, project_id: str, module_entry_id: str
    ) -> None:
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return
        if not self._allow_destructive_edit(
            "删除运行项目模块",
            document_id=project_view.identity.document_id,
        ):
            return
        definition = self._project_module_definition_for_entry(
            project_id, module_entry_id
        )
        if definition is None:
            self.status.showMessage("模块身份已失效，未执行删除。", 5000)
            return
        answer = QMessageBox.question(
            self,
            "删除项目模块",
            f"确定删除模块“{definition.display_name}”吗？\n"
            "如果 Task Flow 仍引用该模块，删除会被安全拒绝。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._delete_project_module_by_entry_id(project_id, module_entry_id)

    @Slot(str, str)
    def _open_module_drilldown(self, project_id: str, module_id: str) -> None:
        """Open the exact module target in the existing document GraphCanvas.

        Module detail cards and module-space navigation are retired from the
        normal product path.
        """
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return
        module = module_view_by_id(project_view, module_id)
        if module is None:
            self.status.showMessage("模块入口身份不匹配，未改变活动蓝图。", 5000)
            return
        self._open_module_editor_target(
            project_view.identity.project_id,
            module.identity.module_id,
            module.editor_target,
        )

    @Slot(str, str)
    def _open_breadcrumb_module_target(self, project_id: str, module_id: str) -> None:
        state = self.project_navigation.snapshot()
        if (
            state.current_level is NavigationLevel.EDITOR_PORTAL
            and state.selected_project_id == str(project_id or "")
            and state.selected_module_id == str(module_id or "")
        ):
            self._return_from_editor_portal()
            return
        # V4.283: MODULE_DETAIL is no longer a default intermediate page.
        # Breadcrumb/module navigation opens the existing editor through the
        # context-preserving Portal.  The explicit "兼容详情" action remains
        # the only product-accessible route to the transitional detail page.
        project = project_view_by_id(
            self._project_navigation_projects(), str(project_id or "")
        )
        module = module_view_by_id(project, str(module_id or "")) if project else None
        if project is None or module is None:
            self.status.showMessage("模块入口已失效，未执行导航。", 5000)
            return
        self._open_module_editor_target(
            project.identity.project_id,
            module.identity.module_id,
            module.editor_target,
        )

    @Slot()
    def _handle_editor_portal_escape(self) -> None:
        if self.project_navigation.snapshot().current_level is NavigationLevel.EDITOR_PORTAL:
            self._return_from_editor_portal()

    @Slot(str, str, str)
    def _open_module_editor_target(
        self,
        project_id: str,
        module_id: str,
        editor_target: str,
        *,
        allow_document_only_blueprint: bool = True,
    ) -> bool:
        """Resolve one module onto existing editor/provider surfaces only."""
        project_view = project_view_by_id(
            self._project_navigation_projects(),
            str(project_id or ""),
        )
        if project_view is None:
            return False
        module = module_view_by_id(project_view, str(module_id or ""))
        if module is None or module.editor_target != str(editor_target or ""):
            self.status.showMessage("模块入口身份不匹配，未改变活动蓝图。", 5000)
            return False
        target = self._resolve_contextual_module_target(
            project_view,
            module,
            allow_document_only_blueprint=allow_document_only_blueprint,
        )
        if not target.available:
            self.status.showMessage(
                target.diagnostic_code or "CONTEXTUAL_TARGET_NOT_AVAILABLE",
                7000,
            )
            return False
        if (
            module.editor_target == EDITOR_TARGET_BLUEPRINT
            and (not target.exposes_existing_blueprint or not target.target_document_id)
        ):
            self.status.showMessage(
                target.diagnostic_code or "BLUEPRINT_TARGET_NOT_AVAILABLE", 7000
            )
            return False
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return False
        is_orchestrator_task_flow = (
            module.identity.module_kind == ModuleKind.ORCHESTRATOR.value
            and module.editor_target == EDITOR_TARGET_BLUEPRINT
        )
        self._set_orchestrator_task_flow_context(is_orchestrator_task_flow)
        published = self._apply_contextual_module_target(target)
        if not published.available:
            self.status.showMessage(
                published.diagnostic_code or "CONTEXTUAL_TARGET_NOT_AVAILABLE",
                7000,
            )
            return False
        self.project_navigation.show_editor(
            project_id,
            editor_target=module.editor_target,
        )
        self._focus_active_blueprint_canvas()
        if published.exposes_existing_blueprint and not published.associated_node_ids:
            self.status.showMessage(
                "已打开精确 Blueprint；可通过编辑菜单设置所选节点的模块关联。",
                7000,
            )
        else:
            self.status.showMessage(
                f"已定位模块目标：{project_view.identity.display_name} / {module.label}",
                5000,
            )
        return True

    def _resolve_l4_exact_target(
        self, project_id: str, module_id: str, node_id: str
    ):
        project_view = project_view_by_id(
            self._project_navigation_projects(), str(project_id or "")
        )
        module = module_view_by_id(project_view, str(module_id or "")) if project_view else None
        if project_view is None or module is None:
            return None, None, None
        target = self._resolve_contextual_module_target(project_view, module)
        if (
            not target.exposes_existing_blueprint
            or str(node_id or "") not in target.associated_node_ids
        ):
            return project_view, module, None
        document = self.document_manager.get_blueprint(target.target_document_id)
        if document is None:
            return project_view, module, None
        node = next(
            (item for item in tuple(document.project.nodes or ()) if item.id == node_id),
            None,
        )
        return project_view, module, (target, document, node) if node is not None else None

    @Slot(str, str, str)
    def _select_l4_readonly_node(
        self, project_id: str, module_id: str, node_id: str
    ) -> None:
        project_view, module, resolved = self._resolve_l4_exact_target(
            project_id, module_id, node_id
        )
        if project_view is None or module is None or resolved is None:
            self.status.showMessage("L4 节点映射不可用；未改变当前选择。", 5000)
            return
        _target, document, node = resolved
        # Reuse the canonical BlueprintDocument selection fields.  L4 owns no
        # independent selection store and selecting a readonly node never changes route.
        document.clear_selection()
        document.selected_node_id = str(node.id)
        document.selected_node_ids[:] = [str(node.id)]
        document.view_state.selected_node_ids[:] = [str(node.id)]
        document.view_state.selected_edge_ids.clear()
        if self.document_manager.active_document_id == document.document_id:
            self.canvas.select_nodes([str(node.id)])
            self._on_canvas_node_selected(node)
        self.status.showMessage(
            f"L4 已选择节点：{node.title or node.spec}", 3500
        )

    @Slot(str, str, str)
    def _open_l4_readonly_node_in_portal(
        self, project_id: str, module_id: str, node_id: str
    ) -> None:
        project_view, module, resolved = self._resolve_l4_exact_target(
            project_id, module_id, node_id
        )
        if project_view is None or module is None or resolved is None:
            self.status.showMessage("L4 节点无法精确解析，Portal 未打开。", 6000)
            return
        if self._open_module_editor_target(
            project_view.identity.project_id,
            module.identity.module_id,
            module.editor_target,
        ):
            self._select_l4_readonly_node(project_id, module_id, node_id)

    @Slot(str, str)
    def _select_task_flow_preview_node(self, project_id: str, node_id: str) -> None:
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return
        preview = project_view.task_flow_preview
        if preview is None or preview.node(node_id) is None:
            self.status.showMessage("Task Flow 预览节点已失效。", 5000)
            return
        node = self._find_node(node_id)
        if node is None or node.spec not in TASK_FLOW_SPEC_IDS:
            self.status.showMessage("Task Flow Blueprint 节点不存在。", 5000)
            return
        # The existing GraphCanvas selection remains the only Blueprint selection truth.
        self.canvas.select_node(node.id)
        self._on_canvas_node_selected(node)

    @Slot(str, str)
    def _open_task_flow_preview_node(self, project_id: str, node_id: str) -> None:
        project_view = self._activate_navigation_project(project_id)
        if project_view is None:
            return
        preview = project_view.task_flow_preview
        if preview is None or preview.node(node_id) is None:
            self.status.showMessage("Task Flow 预览节点已失效。", 5000)
            return
        orchestrator = next(
            (
                module
                for module in project_view.modules
                if module.identity.module_kind == ModuleKind.ORCHESTRATOR.value
                and module.editor_target == EDITOR_TARGET_BLUEPRINT
            ),
            None,
        )
        if orchestrator is None:
            self.status.showMessage("当前项目没有可用的总控 Blueprint Portal。", 5000)
            return
        self._open_module_editor_target(
            project_id, orchestrator.identity.module_id, orchestrator.editor_target
        )
        self._select_task_flow_preview_node(project_id, node_id)

    @Slot(str, str)
    def _associate_portal_selected_nodes_to_module(
        self, project_id: str, module_id: str
    ) -> None:
        state = self.project_navigation.snapshot()
        if (
            state.current_level is not NavigationLevel.EDITOR_PORTAL
            or state.selected_project_id != str(project_id or "")
            or state.selected_module_id != str(module_id or "")
        ):
            self.status.showMessage("Portal 上下文已变化，节点关联请求被拒绝。", 5000)
            return
        ids = self._association_node_ids()
        if not ids:
            self.status.showMessage("请先在当前 Blueprint 中选择至少一个节点。", 5000)
            return
        stable_module_id = str(module_id or "").partition(":")[2] or str(module_id or "")
        try:
            changed = self._apply_project_module_node_association(
                ids, stable_module_id
            )
        except (KeyError, ProjectModuleValidationError, ValueError) as exc:
            self.status.showMessage(f"Portal 节点关联失败：{exc}", 7000)
            return
        if not changed:
            self.status.showMessage("所选节点已经属于当前模块。", 4000)
            return
        self._refresh_project_navigation_views()
        project_view = project_view_by_id(
            self._project_navigation_projects(), str(project_id or "")
        )
        module = (
            module_view_by_id(project_view, str(module_id or ""))
            if project_view is not None
            else None
        )
        if project_view is not None and module is not None:
            target = self._resolve_contextual_module_target(
                project_view, module, allow_document_only_blueprint=True
            )
            self._apply_contextual_module_target(target)
        self.status.showMessage(
            f"已将 {changed} 个 Blueprint 节点正式关联到当前模块；L4 投影现在可用。",
            6000,
        )

    @Slot()
    def _return_from_editor_portal(self) -> None:
        state = self.project_navigation.snapshot()
        if state.current_level is not NavigationLevel.EDITOR_PORTAL:
            return
        self._set_orchestrator_task_flow_context(False)
        self.project_navigation.back()
        source_document_id = self._contextual_portal_source_document_id
        self._clear_contextual_portal_binding()
        if source_document_id:
            self.document_workspace.activate_document(source_document_id)
        self._refresh_project_navigation_views()
        if hasattr(self.project_navigation_overlay, "unified_scene_canvas"):
            self.project_navigation_overlay.unified_scene_canvas.setFocus(
                Qt.OtherFocusReason
            )
        self.status.showMessage("已返回原模块空间视口。", 4000)

    @Slot(object)
    def _open_failure_evidence_jump(self, target: object) -> None:
        if not isinstance(target, FailureEvidenceJumpTarget):
            self.status.showMessage("无效的只读诊断跳转目标。", 5000)
            return
        project = project_view_by_id(
            self._project_navigation_projects(),
            target.project_id,
        )
        if project is None:
            self.status.showMessage("诊断跳转的项目身份已失效。", 5000)
            return
        document_id = project.identity.document_id
        view = self._project_run_viewmodels.get(document_id)
        if view is None:
            self.status.showMessage("诊断跳转缺少身份匹配的运行快照。", 5000)
            return
        if target.kind is FailureEvidenceJumpKind.SOURCE_MODULE:
            self._open_module_drilldown(target.project_id, target.module_id)
            return
        if target.kind is FailureEvidenceJumpKind.RELATED_CONFIG:
            self._open_module_editor_target(
                target.project_id,
                target.module_id,
                target.editor_target,
            )
            return

        payload: dict[str, Any] | None = None
        title = "故障与证据"
        if target.kind is FailureEvidenceJumpKind.RUN_TRACE:
            entry = next(
                (
                    item
                    for item in view.run_trace.entries
                    if item.sequence == target.trace_sequence
                ),
                None,
            )
            if entry is not None:
                payload = entry.to_dict()
                title = f"Run Trace #{target.trace_sequence}"
        elif target.kind is FailureEvidenceJumpKind.RUNTIME_TOPOLOGY:
            node = next(
                (
                    item
                    for item in view.runtime_topology.nodes
                    if item.node_id == target.topology_node_id
                ),
                None,
            )
            if node is not None:
                payload = node.to_dict()
                title = f"Runtime Topology · {node.label or node.node_id}"
        elif target.kind is FailureEvidenceJumpKind.EVIDENCE:
            record = next(
                (
                    item
                    for item in view.runtime_topology.freshness
                    if item.subject_id == target.freshness_subject_id
                ),
                None,
            )
            if record is not None:
                payload = record.to_dict()
                title = f"Evidence / Freshness · {record.subject_id}"
        if payload is None:
            self.status.showMessage("诊断事实已更新或目标不存在，未执行跳转。", 5000)
            return
        payload = {
            "readonly": True,
            "run_id": view.run_id,
            "view_revision": view.revision,
            "project_id": target.project_id,
            "diagnostic_fact": payload,
        }
        self.runtime_debug.show_text(
            "单条诊断详情",
            title,
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        )
        self.show_runtime_debug_panel(refresh_history=False)
        self.runtime_debug.focus_diagnostic_detail()
        self.status.showMessage(f"已打开只读诊断：{title}", 5000)

    def _focus_unified_inspector_module(
        self,
        project_id: str,
        module_id: str,
    ) -> bool:
        if not module_id:
            return True
        project = project_view_by_id(self._project_navigation_projects(), project_id)
        if project is None or module_view_by_id(project, module_id) is None:
            return False
        self.project_navigation.show_module_detail(
            project.identity.project_id,
            module_id,
        )
        self._refresh_project_navigation_views()
        return True

    @Slot(object)
    def _open_unified_inspector_target(self, target: object) -> None:
        if not isinstance(target, InspectorTargetIdentity):
            self.status.showMessage("无效的统一 Inspector 目标。", 5000)
            return
        project = project_view_by_id(
            self._project_navigation_projects(),
            target.project_id,
        )
        if project is None or project.identity.document_id != target.document_id:
            self.status.showMessage("Inspector 目标的项目/文档身份已失效。", 5000)
            return
        projection = self._unified_inspector_projection_for_project(
            target.project_id
        )
        if projection is None or projection.target_by_id(target.target_id) != target:
            self.status.showMessage("Inspector 目标已经更新，已安全拒绝。", 5000)
            return
        if self._activate_navigation_project(target.project_id) is None:
            self.status.showMessage("Inspector 目标的项目/文档身份已失效。", 5000)
            return
        if target.run_id:
            view = self._project_run_viewmodels.get(target.document_id)
            if (
                view is None
                or view.run_id != target.run_id
                or view.revision != target.view_revision
                or view.run_trace.revision != target.trace_revision
                or view.runtime_topology.revision != target.topology_revision
            ):
                self.status.showMessage(
                    "Inspector 目标来自旧运行快照，已安全拒绝。",
                    5000,
                )
                return
        if target.module_id and not self._focus_unified_inspector_module(
            target.project_id,
            target.module_id,
        ):
            self.status.showMessage("Inspector 模块身份已失效。", 5000)
            return

        provider = target.provider
        if provider is UnifiedInspectorProviderKind.NODE_INSPECTOR:
            node = self._find_node(target.node_id)
            if node is None:
                self.status.showMessage("Inspector 节点身份已失效。", 5000)
                return
            self._open_project_editor(target.project_id)
            self.canvas.select_node(node.id)
            self._on_canvas_node_selected(node)
            self._show_workbench_panel("details")
        elif provider is UnifiedInspectorProviderKind.RESOURCE_DETAIL:
            resource = self._find_resource(target.resource_id)
            if resource is None:
                self.status.showMessage("Inspector 资源身份已失效。", 5000)
                return
            self._on_resource_selected(resource.id)
        elif provider is UnifiedInspectorProviderKind.MODULE_EDITOR:
            if not self._open_module_editor_target(
                target.project_id,
                target.module_id,
                target.editor_target,
                allow_document_only_blueprint=False,
            ):
                return
        elif provider is UnifiedInspectorProviderKind.RUN_MONITOR:
            self.show_run_monitor_window()
        elif provider in {
            UnifiedInspectorProviderKind.RUN_TRACE,
            UnifiedInspectorProviderKind.RUNTIME_TOPOLOGY,
            UnifiedInspectorProviderKind.EVIDENCE,
        }:
            self._apply_workspace_mode(WorkspaceMode.DEBUG)
            if provider is UnifiedInspectorProviderKind.RUN_TRACE:
                jump_kind = FailureEvidenceJumpKind.RUN_TRACE
            elif provider is UnifiedInspectorProviderKind.RUNTIME_TOPOLOGY:
                jump_kind = FailureEvidenceJumpKind.RUNTIME_TOPOLOGY
            else:
                jump_kind = FailureEvidenceJumpKind.EVIDENCE
            self._open_failure_evidence_jump(
                FailureEvidenceJumpTarget(
                    kind=jump_kind,
                    label=target.label,
                    project_id=target.project_id,
                    module_id=target.module_id,
                    trace_sequence=target.trace_sequence,
                    topology_node_id=target.topology_node_id,
                    freshness_subject_id=target.freshness_subject_id,
                    editor_target=target.editor_target,
                    enabled=True,
                )
            )
        elif provider is UnifiedInspectorProviderKind.FAILURE_EVIDENCE:
            self._apply_workspace_mode(WorkspaceMode.DEBUG)
            snapshot = self.project_navigation_overlay.failure_drilldowns.get(
                target.project_id
            )
            if snapshot is None or not snapshot.accepted:
                self.status.showMessage("故障详情已更新或不可用。", 5000)
                return
            self.project_navigation_overlay.unified_inspector_host.set_failure_snapshot(
                snapshot
            )
        else:
            self.status.showMessage("Inspector Provider 不受支持。", 5000)
            return
        self.status.showMessage(f"Inspector 已定位：{target.label}", 5000)

    def _build_ui(self) -> None:
        # V4.34.3.3 Auto-Hide Overlay Workbench. The document canvas owns the
        # entire central area; core IDE panels live in transient edge drawers.
        # Neither QMainWindow dock topology nor fixed splitter sidebars resize it.
        self.document_workspace = DocumentWorkspace(self)
        self.document_workspace.document_activated.connect(self._activate_document_from_workspace)
        self.document_workspace.document_close_requested.connect(self.close_document)
        self.document_workspace.document_order_changed.connect(self._on_document_order_changed)

        # V4.301.0 Hotfix8: the normal product surface is the active
        # BlueprintDocument's existing GraphCanvas.  The former project/module
        # spatial Overlay is not constructed and therefore cannot cover the
        # DocumentWorkspace or create a second product Scene.
        self.unified_inspector_host = UnifiedInspectorHost(self.document_workspace)
        self.unified_inspector_host.target_requested.connect(
            self._open_unified_inspector_target
        )
        self.unified_inspector_host.failure_jump_requested.connect(
            self._open_failure_evidence_jump
        )
        self.project_navigation_overlay = _RetiredSpatialSurfaceCompatibility(
            self, self.unified_inspector_host
        )
        self.project_navigation_breadcrumb = None
        self.project_navigation_corner = None
        self.editor_portal_escape_shortcut = QShortcut(
            QKeySequence(Qt.Key_Escape),
            self,
            activated=self._handle_editor_portal_escape,
        )
        self.editor_portal_escape_shortcut.setContext(Qt.WindowShortcut)
        self.editor_portal_escape_shortcut.setEnabled(False)

        self.node_palette = NodePalettePanel(self.registry)
        # The primary Studio authoring target is the canonical product path.
        # Unsupported nodes are disabled only in the palette; already-saved
        # graphs remain loadable/editable for migration or other contexts.
        self.node_palette.set_execution_context(
            EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT
        )
        self.node_palette.spec_selected.connect(self._on_spec_selected)
        self.node_palette.spec_activated.connect(self._add_node_from_spec)

        self.global_watcher_panel = GlobalWatcherPanel(self)
        self.global_watcher_panel.add_requested.connect(self.add_global_watcher)
        self.global_watcher_panel.duplicate_requested.connect(self.duplicate_global_watcher)
        self.global_watcher_panel.delete_requested.connect(self.delete_global_watcher)
        self.global_watcher_panel.update_requested.connect(self.update_global_watcher)
        self.global_watcher_panel.scheduler_setting_changed.connect(self.set_global_watcher_scheduler_enabled)
        self.global_watcher_panel.focus_node_requested.connect(self.focus_global_watcher_node)

        self.details = DetailsPanel()
        self._details_inspector_windows: dict[tuple[str, str, str], tuple[QDialog, DetailsPanel]] = {}
        self._details_inspector_spawn_index = 0
        self._wire_details_panel(self.details)

        self.resource_panel = ResourcePanel()
        self.resource_panel.resource_selected.connect(self._on_resource_selected)
        self.resource_panel.resource_activated.connect(self._open_resource_details_inspector)
        self.resource_panel.add_resource_requested.connect(self._add_resource)
        self.resource_panel.duplicate_action_pool_requested.connect(self._duplicate_action_pool)
        self.resource_panel.delete_resource_requested.connect(self._delete_resource)
        self.resource_panel.create_reference_node_requested.connect(self._create_reference_node_for_resource)
        self.resource_panel.assemble_scene_capture_requested.connect(self.assemble_scene_capture_authoring)
        self.resource_panel.attach_scene_state_resource_requested.connect(
            self.attach_scene_state_resource_authoring
        )

        self.graph_canvas_minimap = GraphCanvasMinimap()
        self.graph_canvas_performance = GraphCanvasPerformancePanel(lambda: self.canvas)

        self.runtime_debug = RuntimeDebugPanel()
        self.runtime_debug.open_l2_health_button.clicked.connect(self._open_run_health_replay)
        self.runtime_debug.set_ocr_backend_status(self.ocr_host_service.backend_manifest())
        self.runtime_debug.set_yolo_backend_status(self.yolo_host_service.backend_manifest())
        self.runtime_debug.validate_requested.connect(self.validate_current_project)
        self.runtime_debug.failure_repair.test_requested.connect(self._test_reviewed_repair_candidate)
        self.runtime_debug.compile_requested.connect(self.compile_preview)
        self.runtime_debug.run_requested.connect(self.run_runtime_plan)
        self.runtime_debug.self_check_requested.connect(self.self_check_run)
        self.runtime_debug.worker_self_check_requested.connect(self.self_check_run_worker)
        self.runtime_debug.worker_dry_run_requested.connect(self.run_background_dry_run_runtime_plan)
        self.runtime_debug.worker_stop_requested.connect(self.request_runtime_worker_stop)
        self.runtime_debug.worker_cancel_requested.connect(self.request_runtime_worker_cancel)
        self.runtime_debug.worker_pause_requested.connect(self.request_runtime_worker_pause)
        self.runtime_debug.worker_resume_requested.connect(self.request_runtime_worker_resume)
        self.runtime_debug.vision_run_requested.connect(self.run_vision_runtime_plan)
        self.runtime_debug.debug_surface_refresh_requested.connect(self.refresh_ui_debug_surface)
        self.runtime_debug.task_continuity_requested.connect(
            lambda: self.refresh_task_continuity(background=True)
        )
        self.runtime_debug.task_continuity_query_requested.connect(
            lambda query: self.refresh_task_continuity(query, background=True)
        )
        self.runtime_debug.task_continuity_step_detail_requested.connect(
            lambda payload: self.load_task_continuity_step_detail(payload, background=True)
        )
        self.runtime_debug.resource_audit_requested.connect(self.run_resource_audit_current_project)
        self.runtime_debug.project_bundle_self_test_requested.connect(self.run_project_bundle_self_test_ui)
        self.runtime_debug.project_bundle_export_requested.connect(self.export_current_project_bundle_ui)
        self.runtime_debug.resource_audit_open_requested.connect(self.open_resource_audit_report_ui)
        self.runtime_debug.project_bundle_manifest_open_requested.connect(self.open_project_bundle_manifest_ui)
        self.runtime_debug.project_bundle_folder_open_requested.connect(self.open_project_bundle_output_dir_ui)
        self.runtime_debug.subblueprint_debug_jump_requested.connect(self.open_subblueprint_debug_location)
        self.runtime_debug.critical_failure_focus_requested.connect(self.locate_critical_failure)
        self.runtime_debug.ocr_environment_requested.connect(self.show_ocr_environment_readiness)
        self.runtime_debug.safety_recovery_requested.connect(self.open_safety_recovery_dialog)
        self.runtime_debug.focus_requested.connect(self.show_runtime_debug_panel)

        self.project_diagnostics = ProjectDiagnosticsPanel(self.runtime_debug, self)
        self.runtime_debug.set_project_diagnostics_panel(self.project_diagnostics)
        self.project_diagnostics.validate_requested.connect(self.validate_current_project)
        self.project_diagnostics.compile_requested.connect(self.compile_preview)
        self.project_diagnostics.self_check_requested.connect(self.self_check_run)
        self.project_diagnostics.refresh_requested.connect(self.refresh_project_diagnostics_surface)
        self.project_diagnostics.resource_audit_requested.connect(self.run_resource_audit_current_project)
        self.project_diagnostics.project_bundle_self_test_requested.connect(self.run_project_bundle_self_test_ui)
        self.project_diagnostics.project_bundle_export_requested.connect(self.export_current_project_bundle_ui)
        self.project_diagnostics.resource_audit_open_requested.connect(self.open_resource_audit_report_ui)
        self.project_diagnostics.project_bundle_manifest_open_requested.connect(self.open_project_bundle_manifest_ui)
        self.project_diagnostics.project_bundle_folder_open_requested.connect(self.open_project_bundle_output_dir_ui)
        self.project_diagnostics.focus_requested.connect(self.show_project_diagnostics_panel)

        # Phase 14D: the normal Self-Authoring workbench remains one product
        # surface. Readiness/setup/Goal authoring keep their sealed boundaries;
        # terminal learning/reliability is projected read-only and Promotion is
        # an explicit authoring operation into the indexed Learned Library.
        self.self_authoring_panel = SelfAuthoringPanel(self)
        self.self_authoring_panel.refresh_requested.connect(
            self.refresh_self_authoring_readiness
        )
        self.self_authoring_panel.environment_seed_requested.connect(
            self.configure_self_authoring_environment_seed
        )
        self.self_authoring_panel.setup_resource_requested.connect(
            self.add_self_authoring_setup_resource
        )
        self.self_authoring_panel.goal_profile_requested.connect(
            self.add_self_authoring_goal_adapter_profile
        )
        self.self_authoring_panel.goal_authoring_requested.connect(
            self.start_self_authoring_goal_authoring
        )
        self.self_authoring_panel.learning_refresh_requested.connect(
            self.refresh_self_authoring_learning_status
        )
        self.self_authoring_panel.promotion_requested.connect(
            self.promote_self_authoring_behavior_to_library
        )
        self._self_authoring_goal_thread = None
        self._self_authoring_goal_worker = None

        # V4.283 Final Workbench Shell: one default composition around the
        # Unified living-cell workspace.  The old auto-hide drawer host remains
        # importable as an explicit compatibility surface but is no longer
        # constructed by the product path.
        self.runtime_command_island = RuntimeCommandIsland(self)
        self.runtime_command_island.live_test_toggle.toggled.connect(lambda _: self._refresh_live_run_target())
        self.runtime_command_island.target_preview_requested.connect(lambda: self._refresh_live_run_target(show_detail=True))
        self.runtime_command_island.run_requested.connect(self.run_runtime_plan)
        self.runtime_command_island.vision_run_requested.connect(self.run_vision_runtime_plan)
        self.runtime_command_island.self_check_requested.connect(self.self_check_run_worker)
        self.runtime_command_island.stop_requested.connect(self.request_runtime_worker_stop)
        self.runtime_command_island.cancel_requested.connect(self.request_runtime_worker_cancel)
        self.runtime_command_island.pause_requested.connect(self.request_runtime_worker_pause)
        self.runtime_command_island.resume_requested.connect(self.request_runtime_worker_resume)
        self.runtime_command_island.monitor_requested.connect(self.show_run_monitor_window)
        self.runtime_command_island.hotkey_config_requested.connect(
            self.configure_global_runtime_hotkeys
        )

        self.final_workbench_shell = FinalWorkbenchShell(
            self.document_workspace,
            breadcrumb=None,
            navigation_corner=None,
            inspector_host=self.unified_inspector_host,
            graphcanvas_only=True,
            parent=self,
        )
        self._install_blueprint_change_bars()
        self.final_workbench_shell.quick_switch_requested.connect(
            self.show_project_quick_switcher
        )
        self.unified_inspector_host.close_requested.connect(
            self.final_workbench_shell.clear_contextual_target
        )
        self.final_workbench_shell.add_panel(
            "node_palette", "节点库", self.node_palette, side="left",
            default_size=(360, 620), default_corner="left_top",
        )
        self.final_workbench_shell.add_panel(
            "global_watcher", "全局监视器", self.global_watcher_panel, side="left",
            default_size=(470, 560), default_corner="left_top",
        )
        self.final_workbench_shell.add_panel(
            "resources", "资源", self.resource_panel, side="left",
            default_size=(420, 620), default_corner="left_top",
        )
        self.final_workbench_shell.add_panel(
            "details", "详情", self.details, side="right",
            default_size=(440, 610), default_corner="right_top",
        )
        self.final_workbench_shell.add_panel(
            "runtime_debug", "调试中心", self.runtime_debug, side="right",
            default_size=(640, 640), default_corner="right_top",
        )
        notice = self.final_workbench_shell.run_failure_notice
        notice.locate_button.clicked.connect(self.locate_critical_failure)
        notice.details_button.clicked.connect(self.show_current_run_error)
        notice.model_admission_button.clicked.connect(self._open_failed_run_model_admission)
        debug_host = self.final_workbench_shell._overlay_hosts["runtime_debug"]
        debug_host.setMinimumSize(self.runtime_debug.minimumWidth(),
            self.runtime_debug.minimumHeight() + debug_host.header.sizeHint().height())
        self.final_workbench_shell.add_panel(
            "project_diagnostics", "项目诊断", self.project_diagnostics, side="right",
            default_size=(660, 650), default_corner="right_top",
        )
        self.final_workbench_shell.add_panel(
            "self_authoring", "コヨリ", self.self_authoring_panel, side="right",
            default_size=(560, 650), default_corner="right_top",
        )
        self.final_workbench_shell.add_panel(
            "minimap", "小地图", self.graph_canvas_minimap, side="right",
            default_size=(390, 300), default_corner="right_bottom",
        )
        self.final_workbench_shell.add_panel(
            "graph_canvas_performance", "画布性能", self.graph_canvas_performance, side="right",
            default_size=(760, 620), default_corner="right_bottom",
        )
        self.final_workbench_shell.panel_visibility_changed.connect(
            self._on_workbench_panel_visibility_changed
        )
        self.final_workbench_shell.set_runtime_island(self.runtime_command_island)
        from .widgets.task_spatial_workspace import TaskSpatialWorkspace

        self._spatial_return_document_id: str = ""
        self.task_spatial_workspace = TaskSpatialWorkspace(
            commit_callback=self._commit_spatial_task_candidate,
            ensure_saved_callback=self._ensure_active_document_saved_for_task_workspace,
            parent=self.final_workbench_shell.center_region,
        )
        self.task_spatial_workspace.set_reduced_motion(
            bool(getattr(self.spatial_display_preferences, "reduced_motion", False))
        )
        self.task_spatial_workspace.switch_to_canvas_requested.connect(
            self.enter_node_canvas_workspace
        )
        self.task_spatial_workspace.locate_node_requested.connect(
            self._locate_node_from_task_spatial_workspace
        )
        self.task_spatial_workspace.locate_group_requested.connect(
            self._locate_group_from_task_spatial_workspace
        )
        self.task_spatial_workspace.open_subblueprint_requested.connect(
            self._open_subblueprint_from_task_spatial_workspace
        )
        self.task_spatial_workspace.open_panel_requested.connect(self._show_workbench_panel)
        self.task_spatial_workspace.create_subblueprint_requested.connect(
            self.create_blank_subblueprint_dialog
        )
        self.task_spatial_workspace.reduced_motion_toggled.connect(self._set_reduced_motion)
        self.task_spatial_workspace.stage_review_requested.connect(self._review_stage_patches)
        self.task_spatial_workspace.stage_replay_requested.connect(self.open_l2_replay_dialog)
        self.task_spatial_workspace.stage_ai_requested.connect(self._open_stage_ai)
        self.final_workbench_shell.set_spatial_task_workspace(self.task_spatial_workspace)
        self.final_workbench_shell.workspace_view_requested.connect(
            self._set_workbench_view_mode
        )
        self.final_workbench_shell.spatial_return_requested.connect(
            self.return_to_task_spatial_workspace
        )
        # Compatibility attribute for menu/torture callers.  It now points to
        # the final shell API, not the retired auto-hide default composition.
        self.overlay_workbench = self.final_workbench_shell
        self.setCentralWidget(self.final_workbench_shell)

        self._attach_document_canvas(self.active_document, activate=True)

        # capture_preview_stable_owner_canvas_anchor_v0_1
        # capture_preview_survives_document_canvas_delete=True
        # Screenshot preview is owned by the stable final shell and only
        # anchored geometrically to the active canvas viewport. Document canvases
        # may be deleted when tabs change; they must not own this persistent widget.
        self.capture_preview_overlay = CapturePreviewOverlay(self.overlay_workbench)
        self.capture_preview_overlay.set_anchor_widget(self.canvas.viewport())
        self.capture_overlay_toggle_action: QAction | None = None
        self.capture_preview_overlay.visibility_changed.connect(self._on_capture_preview_overlay_visibility_changed)
        self.capture_preview_overlay.open_requested.connect(self.runtime_debug.open_capture_preview_dialog)

        self._panel_actions: dict[str, QAction] = {}
        self.overlay_workbench.reset_default_layout()

        # V4.34.0 Workspace / Window Lifecycle Foundation. This remains the
        # only always-independent top-level operational tool window.
        self.run_monitor = RunMonitorWindow()
        self.run_monitor.restore_main_requested.connect(self.enter_edit_workspace)
        self.run_monitor.stop_requested.connect(self.request_runtime_worker_stop)
        self.run_monitor.cancel_requested.connect(self.request_runtime_worker_cancel)
        self.run_monitor.pause_requested.connect(self.request_runtime_worker_pause)
        self.run_monitor.resume_requested.connect(self.request_runtime_worker_resume)

        # Runtime controls live in the final shell command island. Hidden QAction
        # objects remain as the single compatibility state surface used by the
        # worker lifecycle code and the low-frequency Run menu.
        self.stop_worker_action = QAction("停止后台", self)
        self.stop_worker_action.triggered.connect(self.request_runtime_worker_stop)
        self.stop_worker_action.setEnabled(False)
        self.cancel_worker_action = QAction("取消后台", self)
        self.cancel_worker_action.triggered.connect(self.request_runtime_worker_cancel)
        self.cancel_worker_action.setEnabled(False)
        self.pause_worker_action = QAction("暂停后台", self)
        self.pause_worker_action.triggered.connect(self.request_runtime_worker_pause)
        self.pause_worker_action.setEnabled(False)
        self.resume_worker_action = QAction("继续后台", self)
        self.resume_worker_action.triggered.connect(self.request_runtime_worker_resume)
        self.resume_worker_action.setEnabled(False)

        self._build_menus()

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self._scheduled_run: WorkbenchScheduledRun | None = None
        self._scheduled_run_bar = QWidget()
        countdown_layout = QHBoxLayout(self._scheduled_run_bar)
        countdown_layout.setContentsMargins(0, 0, 0, 0)
        self._scheduled_run_label = QLabel(textFormat=Qt.PlainText)
        self._scheduled_run_cancel = QPushButton("取消计划")
        self._scheduled_run_cancel.clicked.connect(self.cancel_scheduled_run)
        countdown_layout.addWidget(self._scheduled_run_label)
        countdown_layout.addWidget(self._scheduled_run_cancel)
        self.status.addPermanentWidget(self._scheduled_run_bar)
        self._scheduled_run_bar.hide()
        self._scheduled_run_timer = QTimer(self, interval=1000)
        self._scheduled_run_timer.timeout.connect(self._tick_scheduled_run)
        self._setup_system_tray()
        self._setup_global_runtime_hotkeys()

        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.focus_node_search)

    def _setup_global_runtime_hotkeys(self) -> None:
        """Register configured Runtime HUD controls without touching runtime semantics."""
        application = QApplication.instance()
        if application is None:
            return
        configuration = self.runtime_hotkey_configuration
        manager = GlobalRuntimeHotkeyManager(
            application,
            self,
            bindings=runtime_hotkey_bindings_from_configuration(configuration),
            prefer_system_wide=configuration.prefer_system_wide,
        )
        manager.triggered.connect(self._handle_global_runtime_hotkey)
        manager.status_changed.connect(self._on_global_hotkey_status_changed)
        self._global_hotkey_manager = manager
        self._on_global_hotkey_status_changed(manager.register())

    @Slot(dict)
    def _on_global_hotkey_status_changed(self, snapshot: dict[str, Any]) -> None:
        self._global_hotkey_status = dict(snapshot or {})
        if hasattr(self, "runtime_command_island"):
            self.runtime_command_island.set_hotkey_status(self._global_hotkey_status)
        if hasattr(self, "run_monitor"):
            self.run_monitor.set_hotkey_status(self._global_hotkey_status)

    @Slot(str)
    def _handle_global_runtime_hotkey(self, action_id: str) -> None:
        action_id = str(action_id or "")
        if action_id in {"runtime.stop", "runtime.cancel"} and self._cancel_computer_use():
            return
        binding = getattr(self, "_runtime_document_binding", None)
        # When Studio owns the system-wide Stop/Cancel hotkey but has no local
        # Runtime Worker, route that safety command to the already-existing
        # active Resident run instead.  This keeps one configured global key
        # useful when Conversation is the product surface without giving Studio
        # a second Runner or run-selection authority.
        if (
            action_id in {"runtime.stop", "runtime.cancel"}
            and not self._runtime_worker_is_running()
        ):
            try:
                resident_result = request_active_resident_run_command(
                    self.window_target_product_client.state_dir,
                    command=("cancel" if action_id == "runtime.cancel" else "stop"),
                    reason=f"automation studio global hotkey:{action_id}",
                    timeout_s=1.5,
                )
            except Exception:
                resident_result = {}
            if bool(resident_result.get("active_run_found", False)):
                if bool(resident_result.get("ok", False)):
                    label = "取消" if action_id == "runtime.cancel" else "停止"
                    self.status.showMessage(
                        f"已通过 Resident 安全控制请求{label}当前运行；等待正式终态回执。",
                        6000,
                    )
                else:
                    self.status.showMessage(
                        "Resident 当前运行的安全控制请求失败："
                        + str(resident_result.get("reason", "RUN_COMMAND_FAILED") or "RUN_COMMAND_FAILED"),
                        7000,
                    )
                return
        if action_id == "runtime.run" and binding is not None and bool(getattr(binding, "active", False)):
            self.status.showMessage(
                f"已有运行任务占用文档：{getattr(binding, 'label', '运行')}；未重复启动。",
                6000,
            )
            return
        if action_id == "runtime.run" and self.runtime_command_island.live_test_enabled():
            manager = getattr(self, "_global_hotkey_manager", None)
            snapshot = manager.status_snapshot() if manager is not None else {}
            source = snapshot.get("last_trigger", {}).get("source", "")
            # Only the actual application fallback may use the in-app route.
            # Unknown/stale global registration fails closed before starting a
            # new real-input Worker. Existing runs/control routes are unaffected.
            if source != "application" and (snapshot.get("prefer_system_wide", True) or source == "system_wide"):
                safety = runtime_hotkey_start_safety(snapshot)
                if not safety["ready"] or source != "system_wide":
                    self.status.showMessage(safety["reason"] or "全局热键真实运行已阻止：系统控制状态不可用。请配置停止与取消热键。", 10000)
                    return
        routes = {
            "runtime.run": self.run_runtime_plan,
            "runtime.pause_resume": self.toggle_runtime_worker_pause_resume,
            "runtime.stop": self.request_runtime_worker_stop,
            "runtime.cancel": self.request_runtime_worker_cancel,
            "runtime.monitor": self.show_run_monitor_window,
        }
        route = routes.get(action_id)
        if route is None:
            self.status.showMessage(f"未知全局运行热键动作：{action_id or '-'}", 5000)
            return
        self.runtime_debug.append_log(f"[HOTKEY] global runtime command action={action_id}")
        route()

    @Slot()
    def toggle_runtime_worker_pause_resume(self) -> None:
        if not self._runtime_worker_is_running() or self._runtime_worker is None:
            self.status.showMessage("没有正在运行的 Runtime Worker；暂停/继续热键未执行。", 5000)
            return
        if self._runtime_worker_stop_requested or self._runtime_worker_cancel_requested:
            self.status.showMessage("Runtime Worker 已在停止/取消中；暂停/继续热键未执行。", 5000)
            return
        if self._runtime_worker_pause_requested or self._runtime_worker_ui_state == "paused":
            self.request_runtime_worker_resume()
        else:
            self.request_runtime_worker_pause()

    def re_register_global_runtime_hotkeys(self) -> None:
        manager = getattr(self, "_global_hotkey_manager", None)
        if manager is None:
            self._setup_global_runtime_hotkeys()
            return
        snapshot = manager.register()
        self._on_global_hotkey_status_changed(snapshot)
        system_count = int(snapshot.get("system_wide_count", 0) or 0)
        fallback_count = int(snapshot.get("application_fallback_count", 0) or 0)
        self.status.showMessage(
            f"运行热键已重新注册：系统全局 {system_count}，应用内 {fallback_count}。"
            + snapshot.get("system_run_safety", {}).get("reason", ""),
            7000,
        )

    def configure_global_runtime_hotkeys(self) -> None:
        dialog = RuntimeHotkeySettingsDialog(self.runtime_hotkey_configuration, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        configuration = dialog.result_configuration()
        manager = getattr(self, "_global_hotkey_manager", None)
        if manager is not None:
            result = manager.reconfigure(bindings=runtime_hotkey_bindings_from_configuration(configuration),
                                         prefer_system_wide=configuration.prefer_system_wide)
            self._on_global_hotkey_status_changed(result)
            if not result.get("configuration_applied"):
                self.status.showMessage("旧系统热键未能释放，未应用或保存新配置；已有运行控制保持可用。请查看热键状态。", 10000)
                return
        else:
            self.runtime_hotkey_configuration = configuration
            self._setup_global_runtime_hotkeys()
        self.runtime_hotkey_store.save(configuration)
        self.runtime_hotkey_configuration = configuration

        snapshot = dict(self._global_hotkey_status or {})
        mode = "系统全局" if configuration.prefer_system_wide else "仅应用内"
        self.status.showMessage(
            "运行热键设置已保存并重新注册："
            f"{mode} / 系统 {int(snapshot.get('system_wide_count', 0) or 0)} / "
            f"应用 {int(snapshot.get('application_fallback_count', 0) or 0)} / "
            f"关闭 {int(snapshot.get('disabled_count', 0) or 0)}。"
            + snapshot.get("system_run_safety", {}).get("reason", ""),
            8000,
        )

    def show_global_runtime_hotkey_status(self) -> None:
        snapshot = dict(getattr(self, "_global_hotkey_status", {}) or {})
        rows = snapshot.get("bindings", [])
        host_integrity = snapshot.get("host_process_integrity", {})
        host_integrity = dict(host_integrity) if isinstance(host_integrity, dict) else {}
        if bool(host_integrity.get("probe_ok", False)):
            host_level = str(host_integrity.get("integrity_name", "unknown") or "unknown")
            host_privilege = "管理员 / 高完整性" if bool(host_integrity.get("elevated", False)) else "普通权限"
        elif bool(host_integrity.get("supported", False)):
            host_level = "unknown"
            host_privilege = "无法读取"
        else:
            host_level = "unsupported"
            host_privilege = "当前平台不支持"
        lines = [
            "Compact Runtime HUD & Configurable Global Hotkeys v0.2",
            "",
            f"平台：{snapshot.get('platform', '-')}",
            f"Koyori 权限：{host_privilege} ({host_level})",
            (
                "配置模式：Windows 系统全局"
                if bool(snapshot.get("prefer_system_wide", True))
                else "配置模式：仅 Automation Studio 应用内"
            ),
            f"Windows 系统全局：{int(snapshot.get('system_wide_count', 0) or 0)}",
            f"应用内：{int(snapshot.get('application_fallback_count', 0) or 0)}",
            f"已关闭：{int(snapshot.get('disabled_count', 0) or 0)}",
            "",
        ]
        if isinstance(rows, list) and rows:
            for row in rows:
                lines.append(runtime_hotkey_binding_status(row))
        else:
            lines.append("尚未注册运行热键。")
        safety = snapshot.get("system_run_safety", {})
        if safety.get("reason"):
            lines.extend(["", safety["reason"]])
        if snapshot.get("release_errors"):
            lines.append("旧注册释放失败：" + str(snapshot["release_errors"]))
        lines.extend([
            "",
            "边界：热键只调用现有 Qt UI 命令；不改变 RuntimePlan / Runner / 输入安全门。",
            "Global Watcher Scheduler 仍未启用。",
        ])
        QMessageBox.information(self, "全局运行热键状态", "\n".join(lines))

    def _install_canvas_shortcut_filter(self, canvas: BlueprintCanvasView | None = None) -> None:
        """Install canvas-only node editing shortcuts without stealing text shortcuts.

        V4.12.7.2 moved Ctrl+C / Ctrl+A away from global actions so debug text
        boxes can copy/select text again. Plain QShortcut objects on the viewport
        were too focus-sensitive, so V4.12.7.3 handles key presses through an
        event filter installed only on the QGraphicsView and its viewport.
        """
        target = canvas or self.canvas
        target.setFocusPolicy(Qt.StrongFocus)
        target.viewport().setFocusPolicy(Qt.StrongFocus)
        target.installEventFilter(self)
        target.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self:
            if event.type() == QEvent.WindowActivate:
                self._check_external_blueprint_changes(check_disk=True)
            return super().eventFilter(watched, event)
        if (
            hasattr(self, "canvas")
            and watched in (self.canvas, self.canvas.viewport())
            and event.type() == QEvent.KeyPress
        ):
            if self._handle_canvas_key_shortcut(event):
                return True
        return super().eventFilter(watched, event)

    def _handle_canvas_key_shortcut(self, event) -> bool:
        key = event.key()
        modifiers = event.modifiers()
        ctrl = bool(modifiers & Qt.ControlModifier)
        shift = bool(modifiers & Qt.ShiftModifier)
        alt = bool(modifiers & Qt.AltModifier)

        if alt:
            return False

        if ctrl and not shift and key == Qt.Key_D:
            self.duplicate_selected_node()
            event.accept()
            return True
        if ctrl and not shift and key == Qt.Key_C:
            self.copy_selected_nodes()
            event.accept()
            return True
        if ctrl and not shift and key == Qt.Key_V:
            self.paste_clipboard()
            event.accept()
            return True
        if ctrl and not shift and key == Qt.Key_A:
            self.canvas.select_all_nodes()
            event.accept()
            return True
        if ctrl and not shift and key == Qt.Key_G:
            self._create_group_from_selection()
            event.accept()
            return True
        if not ctrl and key in (Qt.Key_Delete, Qt.Key_Backspace):
            self.canvas.delete_selected()
            event.accept()
            return True
        return False

    def _build_menus(self) -> None:
        """Build low-frequency menus so the top runtime toolbar can stay clean."""
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("文件")
        new_action = file_menu.addAction("新建空白蓝图", self.new_blank_project)
        new_action.setShortcut("Ctrl+N")
        demo_action = file_menu.addAction("新建最小示例蓝图", self.new_minimal_demo_project)
        nlba_action = file_menu.addAction("自然语言编写 / 组合蓝图…", self.author_blueprint_natural_language)
        nlba_action.setObjectName("nlba_author_blueprint")
        navigation_action = file_menu.addAction("从观察准备移动 / 单次动作验证…", self.prepare_navigation_trials)
        navigation_action.setObjectName("prepare_navigation_trials")
        file_menu.addSeparator()
        open_action = file_menu.addAction("打开蓝图", self.open_project_dialog)
        open_action.setShortcut("Ctrl+O")
        file_menu.addAction("审阅外部新蓝图提案…", self._review_new_blueprint_proposals)
        save_action = file_menu.addAction("保存", self.save_project)
        save_action.setShortcut("Ctrl+S")
        save_as_action = file_menu.addAction("另存为", self.save_project_as)
        save_as_action.setShortcut("Ctrl+Shift+S")
        save_all_action = file_menu.addAction("保存全部", self.save_all_projects)
        save_all_action.setShortcut("Ctrl+Alt+S")
        reload_action = file_menu.addAction("重新加载当前标签", self.reload_project)
        reload_action.setShortcut("F5")
        file_menu.addSeparator()
        close_action = file_menu.addAction("关闭当前标签", self.close_current_document)
        close_action.setShortcut("Ctrl+W")
        file_menu.addAction("关闭其他标签", self.close_other_documents)
        file_menu.addAction("关闭全部标签", self.close_all_documents)
        file_menu.addSeparator()
        exit_action = file_menu.addAction("退出", self.quit_application)
        exit_action.setShortcut("Alt+F4")

        spatial_action = menu_bar.addAction("任务空间", self.toggle_task_spatial_workspace)
        spatial_action.setObjectName("open_task_spatial_workspace")
        spatial_action.setToolTip("切换到空间化任务流总览视图")
        task_ws_action = menu_bar.addAction("高层任务…", self.edit_task_workspace_dialog)
        task_ws_action.setObjectName("open_task_workspace")
        task_ws_action.setToolTip("编辑当前蓝图的主目标、阶段与条件任务（未保存蓝图需先确认保存路径）")

        subblueprint_menu = menu_bar.addMenu("子蓝图")
        self._subblueprint_menu = subblueprint_menu
        subblueprint_menu.addAction("创建子蓝图", self.create_blank_subblueprint_dialog)
        subblueprint_menu.addAction("插入已有蓝图", self.insert_existing_blueprint_dialog)
        subblueprint_menu.addAction(
            "将选中节点封装为子蓝图",
            self.extract_selected_nodes_to_subblueprint_dialog,
        )
        subblueprint_menu.addAction("条件任务卡片…", self.edit_conditional_task_dialog)
        subblueprint_menu.addAction("高层任务…", self.edit_task_workspace_dialog)
        subblueprint_menu.addAction("管理子蓝图", self.manage_subblueprint_references)
        back_subblueprint_action = subblueprint_menu.addAction(
            "返回父蓝图", self.navigate_back_from_subblueprint
        )
        back_subblueprint_action.setShortcut("Alt+Left")
        subblueprint_menu = subblueprint_menu.addMenu("高级")
        subblueprint_menu.addAction("管理 Canonical Inputs / Outputs...", self.manage_subblueprint_interface)
        subblueprint_menu.addAction("管理项目能力导出 / 导入...", self.manage_project_capabilities)
        subblueprint_menu.addAction("添加 Canonical 子蓝图实例...", self.create_canonical_subblueprint_instance_dialog)
        subblueprint_menu.addAction("创建视觉目标点击模块...", self.create_visual_target_click_module_dialog)
        subblueprint_menu.addAction("管理子蓝图引用...", self.manage_subblueprint_references)
        subblueprint_menu.addAction("添加子蓝图引用...", self.add_subblueprint_reference_dialog)
        open_subblueprint_action = subblueprint_menu.addAction(
            "打开选中调用节点", self.open_selected_subblueprint
        )
        open_subblueprint_action.setShortcut("Ctrl+Alt+Down")
        subblueprint_menu.addSeparator()
        subblueprint_menu.addAction("审计当前子蓝图依赖", self.run_subblueprint_audit_current_project)
        subblueprint_menu.addSeparator()
        subblueprint_menu.addAction("编译当前蓝图", self.compile_current_blueprint_authoring)
        subblueprint_menu.addAction("编译根项目", self.compile_root_blueprint_authoring)
        subblueprint_menu.addAction("编译层级依赖", self.compile_hierarchical_dependencies)
        subblueprint_menu.addAction("刷新/重新固定选中实例接口...", self.repin_selected_instance_interface)

        edit_menu = menu_bar.addMenu("编辑")
        undo_action = edit_menu.addAction("撤销", self.undo)
        undo_action.setShortcut("Ctrl+Z")
        redo_action = edit_menu.addAction("重做", self.redo)
        redo_action.setShortcut("Ctrl+Y")
        redo_alt_action = edit_menu.addAction("重做（备用快捷键）", self.redo)
        redo_alt_action.setShortcut("Ctrl+Shift+Z")
        edit_menu.addSeparator()
        duplicate_action = edit_menu.addAction("复制单节点", self.duplicate_selected_node)
        duplicate_action.setStatusTip("快捷键 Ctrl+D 仅在画布获得焦点时生效。")
        copy_action = edit_menu.addAction("复制选中节点", self.copy_selected_nodes)
        copy_action.setStatusTip("快捷键 Ctrl+C 仅在画布获得焦点时复制节点；文本框内 Ctrl+C 保持复制文本。")
        paste_action = edit_menu.addAction("粘贴节点", self.paste_clipboard)
        paste_action.setStatusTip("快捷键 Ctrl+V 仅在画布获得焦点时粘贴节点；文本框内 Ctrl+V 保持粘贴文本。")
        edit_menu.addSeparator()
        # V4.309: legacy node->module membership remains readable for migration only.
        # Normal product authoring projects module semantics from blueprint_instance_id.
        select_all_action = edit_menu.addAction("全选节点", lambda: self.canvas.select_all_nodes())
        select_all_action.setStatusTip("快捷键 Ctrl+A 仅在画布获得焦点时全选节点；文本框内 Ctrl+A 保持全选文本。")
        edit_menu.addAction("删除选中", lambda: self.canvas.delete_selected())

        view_menu = menu_bar.addMenu("视图")
        quick_switch_action = view_menu.addAction(
            "全局搜索…", self.show_project_quick_switcher
        )
        quick_switch_action.setShortcut("Ctrl+K")
        quick_switch_action.setStatusTip(
            "搜索当前文档、子蓝图实例、节点、资源、运行、故障与工作台面板。"
        )
        self._open_companion_action = view_menu.addAction(
            "打开 Koyori 伴侣与桌宠 (Home)", self._request_open_companion
        )
        view_menu.addSeparator()
        input_menu = view_menu.addMenu("输入方案")
        input_group = QActionGroup(self)
        input_group.setExclusive(True)
        self.input_profile_actions.clear()
        for profile_id, profile in PRESET_PROFILES.items():
            action = input_menu.addAction(profile.label)
            action.setCheckable(True)
            action.setData(profile_id)
            action.setActionGroup(input_group)
            action.triggered.connect(lambda checked=False, pid=profile_id: self._set_input_profile(pid))
            if profile_id == self.input_profile.profile_id:
                action.setChecked(True)
            self.input_profile_actions[profile_id] = action

        view_menu.addSeparator()
        self.reduced_motion_action = view_menu.addAction("减少空间动效")
        self.reduced_motion_action.setCheckable(True)
        self.reduced_motion_action.setChecked(
            self.spatial_display_preferences.reduced_motion
        )
        self.reduced_motion_action.setStatusTip(
            "停止运行信号粒子的持续移动，保留静态状态、故障与活动路径语义。"
        )
        self.reduced_motion_action.toggled.connect(self._set_reduced_motion)

        # V4.313 Hotfix3: the top-bar Window button is the single window/panel
        # command surface.  Do not duplicate the same choices in the native menu bar.
        self._build_window_menu(self.final_workbench_shell.window_menu)

        runtime_menu = QMenu("运行", menu_bar)
        menu_bar.addMenu(runtime_menu)
        runtime_menu.addAction("识别运行（真实截图识别）", self.run_vision_runtime_plan)
        runtime_menu.addAction("录像回放验证 (L2)…", self.open_l2_replay_dialog).setObjectName("open_l2_replay")
        runtime_menu.addAction("运行配置与预算…", self.edit_execution_budget)
        self._scheduled_run_action = runtime_menu.addAction("计划定时运行…", self.open_scheduled_run_dialog)
        self._scheduled_run_action.setObjectName("open_scheduled_run")
        runtime_menu.addAction("模型运行准入 (RM1)…", self.open_runtime_model_admission)
        runtime_menu.addSeparator()
        runtime_menu.addAction("调试面板", self.show_runtime_debug_panel)
        runtime_menu.addAction("打开独立运行监视器", self.show_run_monitor_window)
        runtime_menu.addAction("显示截图浮窗", self.show_capture_preview_overlay)
        runtime_menu.addSeparator()
        binding_menu = QMenu("窗口绑定", runtime_menu)
        runtime_menu.addMenu(binding_menu)
        binding_menu.addAction("绑定窗口", self.bind_window_dialog)
        binding_menu.addAction("绑定窗口（显示全部）", lambda: self.bind_window_dialog(show_all=True))
        binding_menu.addAction("重新解析绑定窗口", self.reresolve_bound_window)
        binding_menu.addAction("显示窗口绑定状态", self._show_bound_window_status)
        binding_menu.addAction("解绑窗口", self.unbind_window)
        binding_menu.addAction("截图测试...", self.run_capture_test_dialog)

        worker_menu = QMenu("后台 Worker 与热键", runtime_menu)
        runtime_menu.addMenu(worker_menu)
        worker_menu.addAction("后台自检（Worker）", self.self_check_run_worker)
        worker_menu.addAction("后台Dry-run（Worker）", self.run_background_dry_run_runtime_plan)
        worker_menu.addAction("停止后台 Worker", self.request_runtime_worker_stop)
        worker_menu.addAction("取消后台 Worker", self.request_runtime_worker_cancel)
        worker_menu.addAction("暂停后台 Worker", self.request_runtime_worker_pause)
        worker_menu.addAction("继续后台 Worker", self.request_runtime_worker_resume)
        worker_menu.addSeparator()
        worker_menu.addAction("配置运行热键...", self.configure_global_runtime_hotkeys)
        worker_menu.addAction("全局运行热键状态", self.show_global_runtime_hotkey_status)
        worker_menu.addAction("重新注册全局运行热键", self.re_register_global_runtime_hotkeys)
        worker_menu.addSeparator()
        worker_menu.addAction("重置截图浮窗位置", self.reset_capture_preview_overlay_position)
        worker_menu.addAction("刷新调试报告 Surface", self.refresh_ui_debug_surface)

        home_tools_menu = QMenu("全局工具与计划 (Home)", runtime_menu)
        runtime_menu.addMenu(home_tools_menu)
        home_tools_menu.addAction("Computer Use…", self.open_computer_use_dialog).setObjectName("open_computer_use")
        home_tools_menu.addAction("运行日志存储与优化…", self.open_run_storage_dialog).setObjectName("open_run_storage")
        home_tools_menu.addAction("环境检测", self.run_environment_check_dialog)
        home_tools_menu.addAction("技能审阅 / Library...", self.open_authored_skill_review_panel)
        home_tools_menu.addAction("跨运行计划进度（EC3）…", self.open_task_agenda_panel)

        resource_menu = QMenu("资源", menu_bar)
        menu_bar.addMenu(resource_menu)
        resource_menu.addAction("显示资源面板", lambda: self._show_workbench_panel("resources"))
        resource_menu.addAction("组合资源检查 / 整理…", self.organize_composition_resources)
        resource_menu.addAction("资源审计当前蓝图", self.run_resource_audit_current_project)
        resource_menu.addSeparator()
        resource_menu.addAction("装配场景感知...", lambda: self.assemble_scene_capture_authoring())
        resource_menu.addAction("挂接场景配置...", lambda: self.attach_scene_state_resource_authoring())
        resource_menu.addSeparator()
        bundle_menu = QMenu("Bundle 与高级诊断", resource_menu)
        resource_menu.addMenu(bundle_menu)
        bundle_menu.addAction("Project Bundle 自检", self.run_project_bundle_self_test_ui)
        bundle_menu.addAction("导出当前蓝图 Bundle 到 runs/latest", self.export_current_project_bundle_ui)
        bundle_menu.addAction("打开 Resource Audit 报告", self.open_resource_audit_report_ui)
        bundle_menu.addAction("打开 Project Bundle Manifest", self.open_project_bundle_manifest_ui)
        bundle_menu.addAction("打开 Project Bundle 输出目录", self.open_project_bundle_output_dir_ui)
        bundle_menu.addAction("刷新 Resource Manager Surface", self.refresh_ui_debug_surface)
        bundle_menu.addSeparator()
        bundle_menu.addAction("显示调试中心", self.show_runtime_debug_panel)
        bundle_menu.addAction("显示项目诊断", self.show_project_diagnostics_panel)

        registry_menu = QMenu("全局工具 (Home)", resource_menu)
        resource_menu.addMenu(registry_menu)
        registry_menu.addAction("MCP 服务器与工具管理…", self.open_mcp_registry_dialog).setObjectName("open_mcp_registry")

        canvas_menu = QMenu("画布", menu_bar)
        menu_bar.addMenu(canvas_menu)
        canvas_menu.addAction(
            "添加节点...",
            self._open_add_node_dialog_at_current_workspace_position,
        )
        canvas_menu.addAction("用选中对象创建分组", self._create_group_from_selection)
        canvas_menu.addAction("新建空白阶段分组…", self._create_empty_stage_group_at_view_center)
        self._bulk_group_actions = (
            canvas_menu.addAction("全部折叠分组", lambda: self._toggle_all_groups_collapsed(True)),
            canvas_menu.addAction("全部展开分组", lambda: self._toggle_all_groups_collapsed(False)),
        )
        canvas_menu.addSeparator()
        canvas_menu.addAction("自动整理排版", self._auto_arrange_canvas)
        canvas_menu.addAction("适配全图", lambda: self.canvas.fit_all())
        canvas_menu.addAction("回入口", lambda: self.canvas.focus_entry())
        canvas_menu.addAction("画布性能分析", self.show_graph_canvas_performance_panel)
        canvas_menu.addSeparator()
        canvas_menu.addAction("左对齐", self.align_left)
        canvas_menu.addAction("顶对齐", self.align_top)
        canvas_menu.addAction("水平等距", self.distribute_horizontal)
        canvas_menu.addAction("垂直等距", self.distribute_vertical)
        canvas_menu.addAction("网格吸附", self.snap_selected_to_grid)
        canvas_menu.addSeparator()
        edge_display_menu = canvas_menu.addMenu("连线显示模式")
        self._edge_display_mode_actions = {}
        for mode_key, label in (
            (EDGE_DISPLAY_MODE_ALL, "全部连线"),
            (EDGE_DISPLAY_MODE_DIM_RESOURCES, "淡化资源线"),
            (EDGE_DISPLAY_MODE_SELECTED_ONLY, "仅显示选中对象相关连线"),
        ):
            act = edge_display_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(self._edge_display_mode == mode_key)
            act.triggered.connect(lambda _checked=False, m=mode_key: self.set_canvas_edge_display_mode(m))
            self._edge_display_mode_actions[mode_key] = act
        edge_routing_menu = canvas_menu.addMenu("连线走线样式")
        self._edge_routing_style_actions = {}
        for style_key, label in (
            (EDGE_ROUTING_BEZIER, "贝塞尔曲线"),
            (EDGE_ROUTING_ORTHOGONAL, "正交折线"),
        ):
            act = edge_routing_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(self._edge_routing_style == style_key)
            act.triggered.connect(lambda _checked=False, s=style_key: self.set_canvas_edge_routing_style(s))
            self._edge_routing_style_actions[style_key] = act
        canvas_menu.addAction("清除选中连线的转接点", self.clear_selected_edge_waypoints)

    def _build_window_menu(self, window_menu) -> None:
        """Add non-panel window commands to the single top-bar Window menu.

        Panel check actions are owned by ``FinalWorkbenchShell`` so left shortcuts,
        the top menu and independent overlay hosts share one visibility truth.
        The native menu bar intentionally has no second ``窗口`` menu.
        """
        self._panel_actions.update(self.final_workbench_shell.panel_menu_actions())
        window_menu.addSeparator()
        window_menu.addAction("编辑模式（同一空间）", self.enter_edit_workspace)
        window_menu.addAction("运行模式（同一空间）", self.enter_run_workspace)
        window_menu.addAction("调试模式（同一空间）", self.enter_debug_workspace)
        window_menu.addAction("独立运行监视器", self.show_run_monitor_window)
        window_menu.addAction("读取界面与运行诊断（只读）", self.show_interaction_runtime_diagnostics)
        hide_main_action = window_menu.addAction(
            "隐藏主窗口（保留运行监视器）", self.hide_main_workbench
        )
        hide_main_action.setShortcut("Ctrl+Shift+H")
        window_menu.addSeparator()
        self.capture_overlay_toggle_action = window_menu.addAction("截图浮窗")
        self.capture_overlay_toggle_action.setCheckable(True)
        self.capture_overlay_toggle_action.setChecked(
            self.capture_preview_overlay.isVisible()
        )
        self.capture_overlay_toggle_action.toggled.connect(
            self._set_capture_preview_overlay_visible
        )

    def _setup_system_tray(self) -> None:
        """Create an optional recovery tray for hidden-editor run mode."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self)
        tray.setObjectName("AutomationStudioWorkspaceTray")
        tray.setIcon(self.style().standardIcon(QStyle.SP_ComputerIcon))
        tray.setToolTip(f"{APP_NAME} {APP_VERSION}")
        menu = QMenu(self)
        menu.addAction("显示主窗口", self.enter_edit_workspace)
        menu.addAction("显示运行监视器", self.show_run_monitor_window)
        menu.addAction("进入运行工作区", self.enter_run_workspace)
        menu.addSeparator()
        menu.addAction("退出 Automation Studio", self.quit_application)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_system_tray_activated)
        tray.show()
        self._system_tray = tray
        self._expression_dispatcher.register_channel(
            DesktopNotificationExpressionChannel(self._present_desktop_notification_expression)
        )

    def _present_desktop_notification_expression(self, expression: KoyoriExpression) -> str:
        tray = self._system_tray
        if tray is None:
            raise RuntimeError("desktop notification tray is unavailable")
        icon = (
            QSystemTrayIcon.Warning
            if expression.kind is ExpressionKind.WARNING or expression.priority >= 70
            else QSystemTrayIcon.Information
        )
        tray.showMessage(APP_NAME, expression.text, icon, 3000)
        return "qt_system_tray_presented"

    def _on_system_tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.enter_edit_workspace()

    def show_run_monitor_window(self) -> None:
        binding = self._runtime_document_binding
        if binding is not None and not binding.active:
            binding = None
        if binding is not None:
            self.run_monitor.set_project_context(binding.project_name, binding.project_path_text)
        else:
            self.run_monitor.set_project_context(
                self.project.name, str(self.project_path) if self.project_path else "<内存>"
            )
        self.run_monitor.show()
        self.run_monitor.raise_()
        self.run_monitor.activateWindow()

    def _build_same_space_mode_projection(self) -> SameSpaceModeProjection:
        binding = self._runtime_document_binding
        runtime_active = bool(binding is not None and binding.active)
        view = getattr(self, "_runtime_worker_view_model", None)
        run_id = str(getattr(view, "run_id", "") or getattr(self, "_runtime_worker_run_id", "") or "")
        plan_identity = str(getattr(view, "plan_identity", "") or "")
        active_document_id = str(self.document_manager.active_document_id or "")
        return resolve_same_space_mode_projection(
            self._workspace_mode,
            runtime_active=runtime_active,
            run_document_id=(binding.document_id if binding is not None else ""),
            active_document_id=active_document_id,
            formal_workspace=not self._workspace_projection_ephemeral,
            run_id=run_id,
            plan_identity=plan_identity,
        )

    def _refresh_same_space_mode_projection(self) -> SameSpaceModeProjection:
        projection = self._build_same_space_mode_projection()
        self._same_space_mode_projection = projection
        if hasattr(self, "project_navigation_overlay"):
            self.project_navigation_overlay.set_same_space_mode_projection(projection)
        if hasattr(self, "final_workbench_shell"):
            self.final_workbench_shell.set_mode_projection(projection)
        return projection

    def _same_space_continuity_signature(self) -> tuple[Any, ...]:
        """Freeze the active document editor context across mode-only changes."""
        try:
            document = self.active_document
        except RuntimeError:
            return ()
        canvas = document.canvas
        if canvas is None:
            return ()
        view_state = (
            canvas.export_view_state()
            if hasattr(canvas, "export_view_state")
            else document.view_state.to_dict()
        )
        return (
            document.document_id,
            id(canvas),
            id(canvas.scene()),
            self.project_navigation.snapshot(),
            view_state,
            tuple(document.selected_node_ids),
            tuple(document.selected_edge_ids),
            str(document.selected_node_id or ""),
            str(document.selected_edge_id or ""),
        )

    def _running_document_edit_context(self, document_id: str = "") -> bool:
        binding = self._runtime_document_binding
        target = str(document_id or self.document_manager.active_document_id or "")
        return bool(
            binding is not None
            and binding.active
            and target
            and target == binding.document_id
        )

    def _allow_destructive_edit(
        self,
        action_name: str,
        *,
        document_id: str = "",
    ) -> bool:
        if not self._running_document_edit_context(document_id):
            return True
        self.status.showMessage(
            f"{action_name}已阻止：当前项目正在使用固定 plan_identity 运行；请先停止运行。",
            8000,
        )
        self._refresh_same_space_mode_projection()
        return False

    def show_main_workbench(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        self.run_monitor.set_main_window_hidden(False)

    def hide_main_workbench(self) -> None:
        """Hide the editor without stopping the run or destroying tools."""
        self._save_workspace_layout()
        self.show_run_monitor_window()
        self.run_monitor.set_main_window_hidden(True)
        self.hide()
        tray = getattr(self, "_system_tray", None)
        if tray is not None:
            expression = KoyoriExpression.create(
                kind=ExpressionKind.NOTIFICATION,
                text="主编辑器已隐藏。可通过运行监视器或托盘恢复。",
                priority=40,
                preferred_channels=("desktop.notification",),
                source_refs=("workspace.hide_main_workbench",),
            )
            self._last_expression_receipt = self._expression_arbitrator.submit(expression).to_dict()

    def _apply_workspace_mode(self, mode: WorkspaceMode | str) -> None:
        resolved = mode if isinstance(mode, WorkspaceMode) else WorkspaceMode(str(mode))
        before = self._same_space_continuity_signature()
        self._workspace_mode = resolved
        projection = self._refresh_same_space_mode_projection()
        self._refresh_workspace_authoring_context()

        # V4.281: mode convergence happens inside the existing workbench.  RUN
        # no longer hides or recreates the editor; the independent monitor is an
        # optional companion surface over the same canonical run facts.
        self.show_main_workbench()
        if resolved is WorkspaceMode.RUN and projection.runtime_active:
            self.show_run_monitor_window()
        elif resolved is WorkspaceMode.DEBUG:
            self.show_runtime_debug_panel()
            self.show_project_diagnostics_panel()

        after = self._same_space_continuity_signature()
        if before and after != before:
            raise RuntimeError(
                "workspace mode switch changed active Blueprint document canvas/view/selection"
            )
        self._workspace_settings.setValue("workspace/last_mode", resolved.value)
        self.status.showMessage(
            f"已切换同空间模式：{projection.status_label}",
            4000,
        )

    def enter_edit_workspace(self) -> None:
        self._apply_workspace_mode(WorkspaceMode.EDIT)

    def enter_run_workspace(self) -> None:
        self._apply_workspace_mode(WorkspaceMode.RUN)

    def enter_debug_workspace(self) -> None:
        self._apply_workspace_mode(WorkspaceMode.DEBUG)

    def _save_document_workspace_session(self) -> None:
        settings = self._workspace_settings
        view_states: dict[str, dict[str, Any]] = {}
        for document in self.document_manager.documents:
            if document.canvas is not None and hasattr(document.canvas, "export_view_state"):
                document.view_state = CanvasViewState.from_dict(document.canvas.export_view_state())
            if document.project_path is not None:
                view_states[str(document.project_path)] = document.view_state.to_dict()
        session_entries = self.document_manager.session_entries()
        settings.setValue("workspace/open_documents", [item["path"] for item in session_entries])
        settings.setValue(
            "workspace/open_document_entries",
            json.dumps(session_entries, ensure_ascii=False),
        )
        active_path = self.project_path
        settings.setValue("workspace/active_document", str(active_path) if active_path is not None else "")
        settings.setValue("workspace/document_view_states", json.dumps(view_states, ensure_ascii=False))
        workspace_document = self._current_workspace_document()
        workspace_path = (
            workspace_document.workspace_path
            if workspace_document is not None
            and not self._workspace_projection_ephemeral
            else None
        )
        settings.setValue(
            "workspace/open_workspace_path",
            str(workspace_path) if workspace_path is not None else "",
        )

    def _legacy_dependency_session_paths(
        self, paths: list[str], active_path: str
    ) -> set[str]:
        """Identify clean dependency tabs from the pre-E5 path-only session format.

        The old format could not distinguish a root document from a child opened
        through an instance.  During one-way migration, any non-active file that
        is explicitly referenced by another restored Blueprint is treated as a
        transient dependency and omitted.  The user can still open it directly,
        which promotes it to a persistent tab.
        """

        candidates = {
            normalize_document_path(Path(item)): Path(item)
            for item in paths
            if str(item or "") and Path(item).exists()
        }
        active_key = normalize_document_path(Path(active_path)) if active_path else ""
        dependencies: set[str] = set()
        for parent_key, parent_path in candidates.items():
            try:
                project = load_blueprint_v2(parent_path)
            except Exception:
                continue
            for reference in project.subblueprints:
                declared = str(reference.path or "").strip()
                if not declared:
                    continue
                child_path = Path(declared)
                if not child_path.is_absolute():
                    child_path = parent_path.parent / child_path
                child_key = normalize_document_path(child_path)
                if child_key in candidates and child_key != active_key and child_key != parent_key:
                    dependencies.add(child_key)
        return dependencies

    def _restore_document_workspace_session(self) -> bool:
        settings = self._workspace_settings
        raw_entries = str(settings.value("workspace/open_document_entries", "") or "")
        entries: list[dict[str, Any]] = []
        if raw_entries:
            try:
                parsed = json.loads(raw_entries)
                if isinstance(parsed, list):
                    entries = [dict(item) for item in parsed if isinstance(item, dict)]
            except Exception:
                entries = []
        raw_paths = settings.value("workspace/open_documents", [])
        if isinstance(raw_paths, str):
            legacy_paths = [raw_paths] if raw_paths else []
        else:
            legacy_paths = [str(item) for item in (raw_paths or []) if str(item or "")]
        active_path = str(settings.value("workspace/active_document", "") or "")
        if entries:
            paths = [str(item.get("path", "") or "") for item in entries if str(item.get("path", "") or "")]
            entry_by_path = {
                normalize_document_path(Path(str(item.get("path", "") or ""))): item
                for item in entries
                if str(item.get("path", "") or "")
            }
            legacy_dependency_paths: set[str] = set()
        else:
            legacy_dependency_paths = self._legacy_dependency_session_paths(legacy_paths, active_path)
            paths = [
                item for item in legacy_paths
                if normalize_document_path(Path(item)) not in legacy_dependency_paths
            ]
            entry_by_path = {}
        try:
            view_states = json.loads(
                str(settings.value("workspace/document_view_states", "{}") or "{}")
            )
        except Exception:
            view_states = {}
        restored: list[BlueprintDocument] = []
        for path_text in paths:
            path = Path(path_text)
            if not path.exists():
                continue
            document = self.load_project(
                path,
                replace_active=(len(restored) == 0),
                activate=False,
                quiet=True,
            )
            if document is None:
                continue
            metadata = entry_by_path.get(normalize_document_path(path), {})
            document.session_persistence = str(
                metadata.get("session_persistence", "persistent") or "persistent"
            )
            document.session_pinned = bool(metadata.get("session_pinned", False))
            document.opened_from_parent_document_id = str(
                metadata.get("opened_from_parent_document_id", "") or ""
            )
            state = view_states.get(path_text) if isinstance(view_states, dict) else None
            document.view_state = CanvasViewState.from_dict(
                state if isinstance(state, dict) else {}
            )
            if document.canvas is not None and state:
                document.canvas.restore_view_state(document.view_state.to_dict())
            restored.append(document)
        if legacy_dependency_paths:
            settings.setValue("workspace/open_document_entries", "")
            settings.setValue("workspace/open_documents", [str(item.project_path) for item in restored if item.project_path is not None])

        workspace_restored = False
        workspace_path_text = str(
            settings.value("workspace/open_workspace_path", "") or ""
        )
        if workspace_path_text:
            workspace_path = Path(workspace_path_text)
            if workspace_path.exists():
                try:
                    loaded = WorkspaceDocument.load(workspace_path)
                    workspace_document = self.document_manager.add_workspace_document(
                        loaded.workspace,
                        workspace_path=workspace_path,
                        activate=False,
                    )
                    self._workspace_document_id = workspace_document.document_id
                    self._workspace_projection_ephemeral = False
                    self._load_available_workspace_projects(workspace_document)
                    workspace_restored = True
                except Exception:
                    workspace_restored = False

        if restored:
            target = (
                self.document_manager.find_by_path(active_path)
                if active_path
                else restored[0]
            )
            if target is None:
                target = restored[0]
            self.document_workspace.activate_document(target.document_id)
            self._refresh_project_views(
                f"已恢复工作区：{len(self.document_manager.documents)} 个蓝图",
                rebuild_canvas=False,
            )
        elif workspace_restored and self.document_manager.documents:
            target = self.document_manager.documents[0]
            self.document_workspace.activate_document(target.document_id)
            self._refresh_project_views(
                "已恢复正式工作区",
                rebuild_canvas=False,
            )
        return bool(restored or workspace_restored)

    def _save_workspace_layout(self) -> None:
        settings = self._workspace_settings
        self._save_document_workspace_session()
        settings.setValue("workspace/main_geometry", self.saveGeometry())
        settings.setValue("workspace/layout_schema", FINAL_SHELL_LAYOUT_SCHEMA)
        settings.setValue(
            "workspace/final_workbench_shell",
            json.dumps(self.final_workbench_shell.export_state(), ensure_ascii=False),
        )
        settings.remove("workspace/overlay_workbench")
        # Core workbench no longer consumes either QMainWindow dock topology or
        # fixed splitter geometry. Remove both generations of stale layout state.
        for key in (
            "workspace/main_state",
            "workspace/main_splitter",
            "workspace/center_splitter",
            "workspace/left_panel_stack",
            "workspace/right_panel_stack",
            "workspace/bottom_panel_stack",
        ):
            settings.remove(key)
        settings.setValue("workspace/run_monitor_geometry", self.run_monitor.saveGeometry())
        settings.setValue("workspace/run_monitor_always_on_top", self.run_monitor.always_on_top.isChecked())
        settings.sync()

    @staticmethod
    def _decode_overlay_workbench_state(raw: Any) -> dict[str, Any] | None:
        if isinstance(raw, dict):
            return raw
        try:
            parsed = json.loads(str(raw or ""))
        except Exception:
            return None
        return parsed if isinstance(parsed, dict) else None

    def _restore_workspace_layout(self) -> None:
        settings = self._workspace_settings
        geometry = settings.value("workspace/main_geometry")
        monitor_geometry = settings.value("workspace/run_monitor_geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

        schema = str(settings.value("workspace/layout_schema", "") or "")
        restored = False
        if schema == FINAL_SHELL_LAYOUT_SCHEMA:
            state = self._decode_overlay_workbench_state(
                settings.value("workspace/final_workbench_shell", "")
            )
            restored = self.final_workbench_shell.restore_state(state)
        elif schema in {"auto_hide_overlay_workbench_v0_1", "auto_hide_overlay_workbench_v0_2"}:
            # One-way migration: preserve explicit panel visibility, discard the
            # retired drawer geometry/animation/default-route composition.
            state = self._decode_overlay_workbench_state(
                settings.value("workspace/overlay_workbench", "")
            )
            restored = self.final_workbench_shell.restore_state(state)

        if not restored:
            self.reset_default_layout(persist=False, notify=False)
            # Damaged / incompatible layout recovery must win over queued Qt
            # startup visibility churn.  Schedule one no-persist reset for the
            # next event turn so the final fixed regions remain deterministic.
            QTimer.singleShot(0, self._enforce_invalid_layout_fallback_reset)
        else:
            self._sync_all_panel_actions()

        if monitor_geometry is not None:
            self.run_monitor.restoreGeometry(monitor_geometry)
        always_on_top = str(
            settings.value("workspace/run_monitor_always_on_top", "false")
        ).lower() in {"1", "true", "yes"}
        self.run_monitor.always_on_top.setChecked(always_on_top)
        # Safety: always start with the editor visible.
        self._workspace_mode = WorkspaceMode.EDIT
        self.run_monitor.set_main_window_hidden(False)


    def _enforce_invalid_layout_fallback_reset(self) -> None:
        """Clear stale optional-panel state after an invalid persisted layout.

        Some Qt backends deliver deferred visibility/layout events after startup;
        the second in-memory reset keeps the final shell deterministic without
        persisting fallback state or changing release identity.
        """
        self.overlay_workbench.reset_default_layout()
        self.capture_preview_overlay.reset_position()
        self._sync_all_panel_actions()

    def quit_application(self) -> None:
        self._save_workspace_layout()
        self.run_monitor.set_main_window_hidden(False)
        self.run_monitor.hide()
        self.close()

    def _on_capture_preview_overlay_visibility_changed(self, visible: bool) -> None:
        action = getattr(self, "capture_overlay_toggle_action", None)
        if action is None:
            return
        if action.isChecked() == visible:
            return
        action.blockSignals(True)
        action.setChecked(visible)
        action.blockSignals(False)

    def _set_capture_preview_overlay_visible(self, visible: bool) -> None:
        if visible:
            self.capture_preview_overlay.show()
            self.capture_preview_overlay.raise_()
            self.capture_preview_overlay.update_position()
            self.status.showMessage("已显示截图浮窗。", 3000)
            return
        self.capture_preview_overlay.hide()
        self.status.showMessage("已隐藏截图浮窗。", 3000)

    def _is_workbench_panel_visible(self, key: str) -> bool:
        return bool(self.overlay_workbench.is_panel_visible(key))

    def _sync_panel_action(self, key: str) -> None:
        action = self._panel_actions.get(key)
        if action is None:
            return
        visible = self._is_workbench_panel_visible(key)
        if action.isChecked() == visible:
            return
        action.blockSignals(True)
        action.setChecked(visible)
        action.blockSignals(False)

    def _sync_all_panel_actions(self) -> None:
        for key in self._panel_actions:
            self._sync_panel_action(key)

    def _set_workbench_panel_visible(self, key: str, visible: bool) -> None:
        if visible:
            self.overlay_workbench.show_panel(key)
        else:
            self.overlay_workbench.hide_panel(key)
        self._sync_all_panel_actions()

    def _show_workbench_panel(self, key: str) -> None:
        self.overlay_workbench.show_panel(key)
        self._sync_all_panel_actions()

    def _publish_companion_event(self, kind: str, payload: dict) -> bool:
        try:
            publish_companion_event(kind, payload, base_dir=self._companion_data_dir)
        except OSError as exc:
            self.status.showMessage(f"伴侣信箱写入失败 · {exc}", 5000)
            return False
        return True

    def _request_open_companion(self) -> None:
        if self._publish_companion_event("open_companion", {"tab": 0}):
            self.status.showMessage("已请求打开 Koyori Home。若未启动，请从托盘或 start_koyori.bat 打开。", 6500)

    @Slot(str, bool)
    def _on_workbench_panel_visibility_changed(self, key: str, visible: bool) -> None:
        self._sync_panel_action(key)
        if str(key or "") == "self_authoring" and bool(visible):
            self.refresh_self_authoring_readiness()

    def refresh_self_authoring_readiness(self) -> None:
        if not hasattr(self, "self_authoring_panel"):
            return
        try:
            readiness = inspect_self_authoring_ui_readiness(
                self.project,
                self.registry,
                project_path=self.project_path,
                dirty=bool(self.active_document.dirty),
            )
        except Exception as exc:
            self.self_authoring_panel.status_label.setText("就绪状态：检查出错（READINESS · ERROR）")
            self.self_authoring_panel.checks_text.setPlainText(
                f"Self-Authoring readiness inspection failed closed:\n{type(exc).__name__}: {exc}"
            )
            self.status.showMessage("コヨリ Self-Authoring readiness 检查失败。", 7000)
            return
        self.self_authoring_panel.set_readiness(readiness)
        self.refresh_self_authoring_learning_status(show_status=False)
        state = "READY" if readiness.ready else "NEEDS_SETUP"
        self.status.showMessage(
            f"コヨリ Self-Authoring readiness: {state} | "
            f"Environment={readiness.environment_contract_id or '-'} | "
            f"Capabilities={readiness.capability_descriptor_count}",
            7000,
        )

    @Slot()
    def refresh_self_authoring_learning_status(self, *, show_status: bool = True) -> None:
        if not hasattr(self, "self_authoring_panel"):
            return
        try:
            learning = inspect_self_authoring_ui_learning_status(
                self.project,
                self.registry,
                project_path=self.project_path,
                dirty=bool(self.active_document.dirty),
            )
        except Exception as exc:
            self.self_authoring_panel.learning_status_label.setText("学习状态：检查出错（LEARNING · ERROR）")
            self.self_authoring_panel.learning_text.setPlainText(
                f"Learning/Library projection failed closed:\n{type(exc).__name__}: {exc}"
            )
            if show_status:
                self.status.showMessage("コヨリ Learning / Learned Library 检查失败。", 8000)
            return
        self.self_authoring_panel.set_learning_status(learning)
        if show_status:
            state = (
                "ELIGIBLE" if learning.promotion_ready_revision_ids
                else "PROMOTED" if any(item.already_promoted for item in learning.revisions)
                else "TRACKING" if learning.applicable
                else "N/A"
            )
            self.status.showMessage(
                f"コヨリ Learning: {state} | evidence={learning.verified_evidence_count} | "
                f"library={int(dict(learning.library or {}).get('usable_entry_count', 0) or 0)}",
                7000,
            )

    @Slot(str)
    def promote_self_authoring_behavior_to_library(self, behavior_revision_id: str) -> None:
        if self._self_authoring_goal_is_running():
            QMessageBox.warning(self, "コヨリ正在创作", "Goal authoring 进行中，暂不执行 Promotion。")
            return
        if self._runtime_worker_is_running():
            QMessageBox.warning(self, "产品运行中", "请等待当前 canonical run 终态落盘后再执行 Promotion。")
            return
        revision_id = str(behavior_revision_id or "").strip()
        if not revision_id:
            return
        self.self_authoring_panel.set_promotion_busy(True)
        try:
            result = promote_current_self_authored_behavior_to_library(
                self.project,
                self.registry,
                project_path=self.project_path,
                dirty=bool(self.active_document.dirty),
                behavior_revision_id=revision_id,
            )
        except Exception as exc:
            self.self_authoring_panel.set_promotion_result(
                ok=False,
                detail=f"{type(exc).__name__}: {exc}",
            )
            self.status.showMessage("Learned Behavior Promotion 失败；未获得任何运行时/输入权限。", 10000)
        else:
            self.self_authoring_panel.set_promotion_result(
                ok=True,
                detail=(
                    f"Revision={result.promotion.behavior_revision_id}\n"
                    f"Capability={result.promotion.capability_id}\n"
                    f"Asset={result.promotion.promoted_asset_path}\n"
                    "已登记到 Learned Behavior Library；不会自动运行。"
                ),
            )
            self.status.showMessage("已显式晋升 Learned Behavior；后续 Goal authoring 可 reuse-first 发现。", 10000)
        finally:
            self.self_authoring_panel.set_promotion_busy(False)
            self.refresh_self_authoring_learning_status(show_status=False)

    @Slot()
    def configure_self_authoring_environment_seed(self) -> None:
        if self._self_authoring_goal_is_running():
            QMessageBox.warning(self, "コヨリ正在创作", "Goal authoring 进行中，暂不修改 Environment Seed。")
            return
        existing = dict(self.project.meta or {}).get("self_authoring_environment_contract", {})
        dialog = SelfAuthoringEnvironmentSeedDialog(
            existing if isinstance(existing, dict) else {},
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            request = dialog.request_value()
            result = prepare_self_authoring_environment_seed(self.project, request)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Environment Seed 配置失败",
                f"候选未提交；项目、dirty 与 undo 均未修改。\n\n{type(exc).__name__}: {exc}",
            )
            return

        self._begin_edit("配置 Self-Authoring Environment Seed")
        self.project = result.project
        self.dirty = True
        self._refresh_project_views(
            f"已配置 Environment Seed：{result.environment_contract.contract_id}"
        )
        self.refresh_self_authoring_readiness()
        self.status.showMessage(
            "Environment Seed 契约已写入当前 Blueprint；请继续补齐资源/Goal Adapter 并保存。",
            10000,
        )

    @Slot(str)
    def add_self_authoring_setup_resource(self, resource_type: str) -> None:
        if self._self_authoring_goal_is_running():
            QMessageBox.warning(self, "コヨリ正在创作", "Goal authoring 进行中，暂不修改 Seed 资源。")
            return
        normalized = normalize_resource_type(resource_type)
        matches = [
            item for item in self.project.resources
            if normalize_resource_type(item.resource_type) == normalized
        ]
        if len(matches) > 1:
            QMessageBox.warning(
                self,
                "Seed 资源存在歧义",
                f"当前已有 {len(matches)} 个 {normalized}；Self-Authoring Seed 要求单一事实，请先在资源面板整理。",
            )
            return
        if len(matches) == 1:
            resource = matches[0]
            spec_id = self._resource_node_spec_id_for_type(normalized)
            provider = next(
                (
                    node for node in self.project.nodes
                    if str(node.spec or "") == spec_id
                    and str(dict(node.params or {}).get("resource_id", "") or "") == resource.id
                ),
                None,
            )
            if spec_id and provider is None:
                self._create_reference_node_for_resource(resource.id)
            self.resource_panel.select_resource(resource.id)
            self.details.show_resource(
                resource,
                self._collect_resource_refs(resource.id),
                self.project_path,
                self.project.resources,
                prefer_edit=True,
            )
            self._show_workbench_panel("details")
            self.selected_resource_id = resource.id
            self.status.showMessage(
                f"已定位现有 {normalized}；请在 Inspector 完成正式字段配置。",
                8000,
            )
            self.refresh_self_authoring_readiness()
            return

        resource = self._add_resource_of_type(normalized, create_reference_node=True)
        if resource is None:
            return
        # Keep the normal resource editor as the authoring surface after the
        # convenience scaffold creates both the resource record and its Resource Node.
        self.resource_panel.select_resource(resource.id)
        self.details.show_resource(
            resource,
            self._collect_resource_refs(resource.id),
            self.project_path,
            self.project.resources,
            prefer_edit=True,
        )
        self._show_workbench_panel("details")
        self.selected_resource_id = resource.id
        self.refresh_self_authoring_readiness()

    @Slot()
    def add_self_authoring_goal_adapter_profile(self) -> None:
        if self._self_authoring_goal_is_running():
            QMessageBox.warning(self, "コヨリ正在创作", "Goal authoring 进行中，暂不修改 Goal Adapter Profile。")
            return
        matches = [node for node in self.project.nodes if str(node.spec or "") == "resource.goal_adapter_profile"]
        if len(matches) > 1:
            QMessageBox.warning(
                self,
                "Goal Adapter Profile 存在歧义",
                f"当前已有 {len(matches)} 个 Goal Adapter Profile；请先保留一个正式配置。",
            )
            return
        spec = self.registry.get("resource.goal_adapter_profile")
        if matches:
            node = matches[0]
        else:
            pos = self._suggest_new_node_position_for_current_workspace()
            node = self._add_node_at_position(spec, float(pos.x()), float(pos.y()))
            self._refresh_project_views(f"已添加 Goal Adapter Profile：{node.id}")
        self.canvas.select_node(node.id, center=False)
        self.selected_node_id = node.id
        self.selected_node_ids = [node.id]
        self.selected_resource_id = ""
        self.details.show_node(
            node, spec, self.project.resources, self.project.nodes, self.project.edges, self.project.subblueprints
        )
        self.details.activate_edit_tab(focus_primary=True)
        self._show_workbench_panel("details")
        self.status.showMessage(
            "已定位 Goal Adapter Profile；请在 Inspector 中用正式结构化编辑器完成配置并应用。",
            10000,
        )
        self.refresh_self_authoring_readiness()

    def _self_authoring_goal_is_running(self) -> bool:
        thread = getattr(self, "_self_authoring_goal_thread", None)
        return bool(thread is not None and thread.isRunning())

    @Slot(str, str)
    def start_self_authoring_goal_authoring(self, raw_goal_text: str, locale: str) -> None:
        if self._self_authoring_goal_is_running():
            QMessageBox.warning(self, "コヨリ正在创作", "已有 Self-Authoring Goal 正在生成 Blueprint。")
            return
        readiness = inspect_self_authoring_ui_readiness(
            self.project,
            self.registry,
            project_path=self.project_path,
            dirty=bool(self.active_document.dirty),
        )
        self.self_authoring_panel.set_readiness(readiness)
        if not readiness.ready or self.project_path is None:
            QMessageBox.warning(
                self,
                "当前蓝图尚未就绪",
                "请先把当前 Blueprint 配置成合法 Environment Seed，并保存到磁盘且保持无未保存修改。",
            )
            return
        goal_text = str(raw_goal_text or "").strip()
        selected_locale = str(locale or "").strip()
        if not goal_text or not selected_locale:
            QMessageBox.warning(self, "Goal 不能为空", "请输入自然语言 Goal，并选择允许的语言。")
            return

        seed_path = Path(self.project_path).resolve(strict=False)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        suggested = seed_path.with_name(f"{seed_path.stem}.koyori_goal_{stamp}.blueprint_v2.json")
        selected, _filter = QFileDialog.getSaveFileName(
            self,
            "保存コヨリ生成的新 Blueprint",
            str(suggested),
            "Blueprint v2 (*.blueprint_v2.json);;JSON (*.json)",
        )
        if not selected:
            return
        target_path = Path(selected).expanduser().resolve(strict=False)
        if target_path == seed_path:
            QMessageBox.warning(self, "不能覆盖 Environment Seed", "新行为必须保存为另一个 Blueprint 文件。")
            return
        if target_path.exists():
            QMessageBox.warning(self, "目标文件已存在", "Self-Authoring 初次生成不会覆盖已有 Blueprint，请选择新文件名。")
            return

        try:
            learned_paths = learned_behavior_paths_for_goal_authoring()
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Learned Behavior Library 不可用",
                f"Library 索引读取失败，Goal authoring 按 fail-closed 停止。\n\n{type(exc).__name__}: {exc}",
            )
            return

        request = SelfAuthoringGoalWorkerRequest(
            seed_path=seed_path,
            target_path=target_path,
            raw_goal_text=goal_text,
            locale=selected_locale,
            learned_behavior_paths=tuple(learned_paths),
            project_root=Path(__file__).resolve().parents[2],
        )
        thread = QThread(self)
        worker = SelfAuthoringGoalWorker(request)
        worker.moveToThread(thread)
        self._self_authoring_goal_thread = thread
        self._self_authoring_goal_worker = worker
        self.self_authoring_panel.set_authoring_busy(True)
        self.status.showMessage("コヨリ正在理解 Goal 并生成新的 Saved Blueprint…", 120000)

        thread.started.connect(worker.run)
        worker.succeeded.connect(self._handle_self_authoring_goal_succeeded, Qt.QueuedConnection)
        worker.failed.connect(self._handle_self_authoring_goal_failed, Qt.QueuedConnection)
        worker.succeeded.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        worker.succeeded.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._cleanup_self_authoring_goal_worker, Qt.QueuedConnection)
        thread.start()

    @Slot(object)
    def _handle_self_authoring_goal_succeeded(self, result) -> None:
        saved_path = Path(result.saved_path).resolve(strict=False)
        document = self.load_project(saved_path, activate=True)
        if document is None:
            self.self_authoring_panel.set_authoring_result(
                ok=False,
                detail=f"Blueprint 已生成但 UI 打开失败：{saved_path}",
            )
            self.status.showMessage("Self-Authoring 已生成文件，但打开新 Blueprint 失败。", 10000)
            return
        self.refresh_self_authoring_readiness()
        self.self_authoring_panel.set_authoring_result(
            ok=True,
            detail=(
                f"Goal={result.goal_id or '-'}\n"
                f"Mode={result.mode or '-'}\n"
                f"Saved={saved_path}\n"
                "已作为正常 Blueprint 标签打开；不会自动运行。"
            ),
        )
        self.status.showMessage(f"コヨリ已生成并打开新的 Blueprint：{saved_path.name}", 10000)

    @Slot(str)
    def _handle_self_authoring_goal_failed(self, message: str) -> None:
        self.self_authoring_panel.set_authoring_result(ok=False, detail=str(message or "unknown error"))
        self.status.showMessage("コヨリ Self-Authoring 失败；没有自动执行任何输入。", 10000)

    @Slot()
    def _cleanup_self_authoring_goal_worker(self) -> None:
        self._self_authoring_goal_thread = None
        self._self_authoring_goal_worker = None
        if hasattr(self, "self_authoring_panel"):
            self.self_authoring_panel.set_authoring_busy(False)

    @Slot(str)
    def _show_contextual_surface_from_scene(self, key: str) -> None:
        normalized = str(key or "").strip()
        if normalized == "inspector":
            self.final_workbench_shell.show_contextual_inspector()
        elif normalized:
            self.final_workbench_shell.show_panel(normalized)
        self._sync_all_panel_actions()

    def _ensure_visible_panel_stack_size(self) -> None:
        # Compatibility hook retained for callers from earlier workbench
        # generations. Final-shell providers update geometry without replacing
        # the authoritative center workspace.
        self.overlay_workbench.updateGeometry()

    def _apply_default_workbench_sizes(self) -> None:
        self.overlay_workbench.reset_default_layout()

    def show_all_panels(self) -> None:
        """Close optional providers while keeping final-shell regions available."""
        self.final_workbench_shell.close_all_drawers(animate=False)
        self._sync_all_panel_actions()
        self.status.showMessage("已关闭全部浮动面板；蓝图画布与运行摘要保持可见。", 3000)

    def reset_default_layout(self, *, persist: bool = True, notify: bool = True) -> None:
        """Reset deterministic final-shell regions without changing navigation truth."""
        self.final_workbench_shell.reset_default_layout()
        self.capture_preview_overlay.reset_position()
        self._sync_all_panel_actions()
        if persist:
            self._save_workspace_layout()
        if notify:
            self.status.showMessage("已重置最终工作台布局；统一空间与导航上下文保持不变。", 3000)

    def run_environment_check_dialog(self) -> None:
        """Run a quick dependency/environment check and show it in Debug Dock."""
        result = run_environment_check()
        self.runtime_debug.show_text("日志", "环境检测", result.to_text())
        self.show_runtime_debug_panel()
        self.status.showMessage("环境检测完成。" if result.ok else "环境检测发现问题。", 5000)

    def show_runtime_debug_panel(self, *, refresh_history: bool = True) -> None:
        """Show Debug Center in the movable, resizable canvas overlay."""
        self._show_workbench_panel("runtime_debug")
        if refresh_history:
            self.refresh_task_continuity(background=True)
        self.status.showMessage("已打开调试中心", 3000)

    def show_current_run_error(self) -> None:
        self.runtime_debug.focus_run_error()
        self.show_runtime_debug_panel(refresh_history=False)
        self.final_workbench_shell.run_failure_notice.hide()

    def open_task_agenda_panel(self) -> None:
        """Open EC3 Task Agenda coordination surface without forcing debug-tab triage."""
        self.show_runtime_debug_panel(refresh_history=False)
        self.runtime_debug.focus_task_agenda()
        self.status.showMessage("已打开跨运行计划进度（EC3）", 3000)

    def open_authored_skill_review_panel(self) -> None:
        """Open authored capability review / Library publication surface directly."""
        self.show_runtime_debug_panel(refresh_history=False)
        self.runtime_debug.focus_skill_review()
        self.status.showMessage("已打开技能审阅 / Library", 3000)

    def show_project_diagnostics_panel(self) -> None:
        """Show Project Diagnostics in the movable canvas overlay."""
        self._show_workbench_panel("project_diagnostics")
        self.status.showMessage("已打开项目诊断", 3000)

    def show_graph_canvas_minimap(self) -> None:
        self.graph_canvas_minimap.set_canvas(self.canvas)
        self._show_workbench_panel("minimap")
        self.status.showMessage("已打开当前 GraphCanvas 小地图", 3000)

    def show_graph_canvas_performance_panel(self) -> None:
        self._show_workbench_panel("graph_canvas_performance")
        self.graph_canvas_performance.refresh_snapshot()
        self.status.showMessage("已打开当前 GraphCanvas 性能分析", 3000)

    def show_global_watcher_panel(self) -> None:
        """Show and select the project-level Global Watcher editor."""
        self._show_workbench_panel("global_watcher")
        self.status.showMessage("已打开全局监视器（契约/UI，后台调度器尚未启用）", 4000)

    def _find_global_watcher(self, watcher_id: str) -> BlueprintV2Watcher | None:
        return next((item for item in self.project.watchers if item.id == watcher_id), None)

    def _next_global_watcher_id(self) -> str:
        used = {item.id for item in self.project.watchers}
        index = 1
        while f"global_watcher_{index}" in used:
            index += 1
        return f"global_watcher_{index}"

    def _default_global_watcher_source_node(self) -> str:
        for node in self.project.nodes:
            if not self.registry.has(node.spec):
                continue
            spec = self.registry.get(node.spec)
            tags = set(getattr(spec, "role_tags", []) or [])
            task_type = str(getattr(getattr(spec, "runtime", None), "task_type", "") or "")
            if "watcher" in tags or task_type == "watcher":
                return node.id
        return ""

    def add_global_watcher(self) -> None:
        watcher_id = self._next_global_watcher_id()
        self._begin_edit(f"新增全局监视器:{watcher_id}")
        watcher = BlueprintV2Watcher(
            id=watcher_id,
            name=f"全局监视器 {len(self.project.watchers) + 1}",
            watch_node=self._default_global_watcher_source_node(),
            action="publish_event",
            scope="global",
        )
        self.project.watchers.append(watcher)
        self.dirty = True
        self._refresh_project_views(f"已新增全局监视器：{watcher.name}", rebuild_canvas=False)
        self.global_watcher_panel.select_watcher(watcher.id)
        self.show_global_watcher_panel()

    def duplicate_global_watcher(self, watcher_id: str) -> None:
        source = self._find_global_watcher(watcher_id)
        if source is None:
            return
        new_id = self._next_global_watcher_id()
        self._begin_edit(f"复制全局监视器:{watcher_id}")
        payload = source.to_dict()
        payload["id"] = new_id
        payload["name"] = f"{source.name} 副本"
        duplicate = BlueprintV2Watcher.from_dict(payload)
        self.project.watchers.append(duplicate)
        self.dirty = True
        self._refresh_project_views(f"已复制全局监视器：{source.name}", rebuild_canvas=False)
        self.global_watcher_panel.select_watcher(duplicate.id)
        self.show_global_watcher_panel()

    def update_global_watcher(self, watcher_id: str, payload: dict[str, Any]) -> None:
        watcher = self._find_global_watcher(watcher_id)
        if watcher is None:
            return
        self._begin_edit(f"修改全局监视器:{watcher_id}")
        watcher.enabled = bool(payload.get("enabled", watcher.enabled))
        watcher.name = str(payload.get("name", watcher.name) or watcher.name or watcher_id).strip()
        watcher.watch_node = str(payload.get("watch_node", watcher.watch_node) or "").strip()
        watcher.scope = str(payload.get("scope", watcher.scope)).strip()
        watcher.action = str(payload.get("action", watcher.action) or "publish_event").strip()
        watcher.target_node = str(payload.get("target_node", watcher.target_node) or "").strip()
        watcher.priority = max(0, min(100, int(payload.get("priority", watcher.priority))))
        watcher.interval_ms = max(50, int(payload.get("interval_ms", watcher.interval_ms)))
        watcher.stable_hits = max(1, int(payload.get("stable_hits", watcher.stable_hits)))
        watcher.cooldown_ms = max(0, int(payload.get("cooldown_ms", watcher.cooldown_ms)))
        watcher.rearm_on_disappear = bool(
            payload.get("rearm_on_disappear", watcher.rearm_on_disappear)
        )
        watcher.max_event_age_ms = max(
            0, int(payload.get("max_event_age_ms", watcher.max_event_age_ms))
        )
        watcher.startup_policy = str(
            payload.get("startup_policy", watcher.startup_policy) or "with_run"
        ).strip()
        watcher.note = str(payload.get("note", watcher.note) or "")
        self.dirty = True
        report = validate_global_watcher_definitions(self.project, self.registry)
        issue_count = len(
            [issue for issue in report.issues if issue.watcher_id == watcher_id]
        )
        suffix = f"；当前有 {issue_count} 条契约提示" if issue_count else "；契约有效"
        self._refresh_project_views(
            f"已应用全局监视器：{watcher.name}{suffix}", rebuild_canvas=False
        )
        self.global_watcher_panel.select_watcher(watcher_id)

    def set_global_watcher_scheduler_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        current = bool(self.project.settings.get("global_watcher_scheduler_enabled", False))
        if current == enabled:
            return
        self._begin_edit("切换 Global Watcher Scheduler")
        self.project.settings["global_watcher_scheduler_enabled"] = enabled
        self.dirty = True
        state_text = "已启用（随 Runtime Run 启停）" if enabled else "已关闭"
        self._refresh_project_views(f"Global Watcher Scheduler {state_text}", rebuild_canvas=False)

    def delete_global_watcher(self, watcher_id: str) -> None:
        watcher = self._find_global_watcher(watcher_id)
        if watcher is None:
            return
        answer = QMessageBox.question(
            self,
            "删除全局监视器",
            f"确定删除“{watcher.name}”吗？\n\n这只删除项目级定义，不删除观察节点。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._begin_edit(f"删除全局监视器:{watcher_id}")
        self.project.watchers = [item for item in self.project.watchers if item.id != watcher_id]
        self.dirty = True
        self._refresh_project_views(f"已删除全局监视器：{watcher.name}", rebuild_canvas=False)

    def focus_global_watcher_node(self, node_id: str) -> None:
        if not self._find_node(node_id):
            self.status.showMessage(f"全局监视器观察节点不存在：{node_id}", 5000)
            return
        self.canvas.select_node(node_id)
        self.status.showMessage(f"已定位全局监视器观察节点：{node_id}", 4000)

    def reset_project_diagnostics_panel(self) -> None:
        self._show_workbench_panel("project_diagnostics")
        self.status.showMessage("已打开项目诊断底部抽屉", 3000)

    def reset_runtime_debug_panel(self) -> None:
        """Open Debug Center in the transient bottom overlay drawer."""
        self._show_workbench_panel("runtime_debug")
        self.status.showMessage("已打开调试中心底部抽屉", 3000)

    def refresh_ui_debug_surface(self) -> None:
        """Refresh report/preview tabs from the configured run output directory."""
        self.runtime_debug.load_debug_surface_from_dir(self._run_output_dir, raise_tab=True)
        self.status.showMessage(f"UI Debug Surface 已从 {self._run_output_dir} 刷新", 5000)

    def refresh_project_diagnostics_surface(self) -> None:
        """Refresh project-level artifacts without stealing Debug Center focus."""
        self.runtime_debug.load_debug_surface_from_dir(self._run_output_dir, raise_tab=False)
        self.project_diagnostics.focus_widget(self.runtime_debug.debug_surface_text)
        self.status.showMessage(f"Project Diagnostics 已从 {self._run_output_dir} 刷新", 5000)

    @Slot(object)
    def _handle_runtime_worker_reports_ready(self, artifacts: dict[str, Any]) -> None:
        """Display worker-produced reports; all file generation stays off the GUI thread."""
        paths = artifacts.get("paths", {})
        self._runtime_worker_reports = {"diagnostics_path": artifacts.get("diagnostics_path", ""),
                                        "evidence_path": paths.get(CANONICAL_RUN_EVIDENCE_JSON)}
        if artifacts.get("run_health"):
            self._run_health_blueprint = artifacts.get("run_health_blueprint", "")
            self._run_health_summary = artifacts["run_health"]
            self._runtime_worker_reports["run_health"] = self._run_health_summary
            self.runtime_debug.show_run_health(artifacts["run_health"])
        if bandit := artifacts.get("bandit_trial_result"):
            commit = bandit["commit"]
            message = (f"Bandit · {bandit['strategy_id']} 已记分，记忆版本 {commit['committed_revision']}"
                       if commit and commit.get("committed") else
                       f"Bandit · {bandit['strategy_id']} 未记分" + (f" · {commit.get('error_code')}" if commit else ""))
            self.runtime_debug.append_log(message)
            dialog = getattr(self, "_l2_replay_dialog", None)
            if dialog is not None:
                dialog.show_bandit_trial_result(bandit, message)
        if artifacts.get("error"):
            self.runtime_debug.append_log(f"UI Debug Surface 生成失败：{artifacts['error']}")
            return
        diagnostics_path = artifacts.get("diagnostics_path", "")
        if diagnostics_path:
            self.runtime_debug.append_log(f"[SERVICE_DIAGNOSTICS] {diagnostics_path}")
        if CANONICAL_RUN_EVIDENCE_JSON in paths:
            self.runtime_debug.append_log(f"[CANONICAL_RUN_EVIDENCE] {paths[CANONICAL_RUN_EVIDENCE_JSON]}")
        from automation_studio.run_battle_report import BATTLE_REPORT_VIEW
        battle = (artifacts.get("preloaded") or {}).get(BATTLE_REPORT_VIEW)
        expected_run = str(getattr(self, "_runtime_worker_run_id", "") or "")
        if battle and (not expected_run or battle["run_id"] == expected_run):
            self.runtime_debug.show_current_run_battle_report(battle)
            self._battle_document_binding = self._runtime_document_binding
            if hasattr(self, "_refresh_task_spatial_workspace"):
                self._refresh_task_spatial_workspace(auto_fit=False)
        self.runtime_debug.load_debug_surface_from_dir(
            artifacts.get("output_dir", self._run_output_dir), raise_tab=False, preloaded=artifacts.get("preloaded"))

    def show_capture_preview_overlay(self) -> None:
        """Show the movable canvas capture preview, even if it is currently empty."""
        pixmap = getattr(self.runtime_debug, "_latest_capture_pixmap", None)
        if pixmap is not None and not pixmap.isNull():
            self.capture_preview_overlay.set_pixmap(pixmap, title="截图预览")
        else:
            self.capture_preview_overlay.clear_preview()
            self.capture_preview_overlay.show()
            self.capture_preview_overlay.raise_()
            self.capture_preview_overlay.update_position()
        self.status.showMessage("已显示截图浮窗。", 3000)

    def reset_capture_preview_overlay_position(self) -> None:
        """Return the capture preview overlay to the canvas top-right corner."""
        self.capture_preview_overlay.reset_position()
        if not self.capture_preview_overlay.isVisible():
            self.show_capture_preview_overlay()
        self.status.showMessage("已重置截图浮窗位置。", 3000)


    def _resolved_product_window_for_preview(self) -> WindowInfo | None:
        """Project Resident-owned Product Window Target truth into Qt preview state.

        This is a read-only projection for authoring/diagnostics. It never creates,
        mutates, or re-resolves a product binding. The historical bound_window field
        remains only a non-authoritative preview mirror.
        """

        try:
            snapshot = self.window_target_product_client.window_target_status()
        except Exception:
            return self.bound_window

        if str(snapshot.get("status", "") or "") != "BOUND_RESOLVED":
            return None

        lease = (
            snapshot.get("runtime_lease", {})
            if isinstance(snapshot.get("runtime_lease"), dict)
            else {}
        )
        hwnd = int(lease.get("runtime_hwnd", 0) or 0)
        if not hwnd:
            return None

        info = self.window_service.window_info(hwnd)
        if info is None:
            return None

        self.bound_window = info
        self._bound_window_binding_generation = int(
            snapshot.get("window_generation", self._bound_window_binding_generation) or 0
        )
        return info

    def _capture_bound_authoring_frame(self, document_id: str = "") -> CaptureResult:
        if document_id and self.document_manager.active_document_id != document_id:
            raise ValueError("请先切回资源所属的蓝图，再抓取绑定窗口。")
        window = self._resolved_product_window_for_preview()
        if window is None:
            raise ValueError("请先绑定目标窗口，或打开本地参考 PNG。")
        return self.capture_service.capture_bound_client(window, backend="bound_printwindow")

    def _window_exclude_hwnds(self) -> set[int]:
        try:
            return {int(self.winId())}
        except Exception:
            return set()

    def _ensure_product_window_target_service_ready(self, *, action_label: str) -> bool:
        """Ensure standalone Blueprint Workbench can reach canonical target truth.

        ProductWindowTarget authority remains Resident-owned.  A standalone
        Workbench may be launched without the desktop shell, so the first
        explicit product-target mutation is allowed to attach to or start the
        existing canonical Resident process through the same typed controller.
        No Qt-local binding, repository, lease authority, or fallback is
        created here.
        """

        try:
            status = self.window_target_product_client.ensure_resident_running()
        except Exception as exc:
            self.runtime_debug.show_capture_window_status(
                f"{action_label}失败",
                (
                    "Product Window Target 依赖 canonical Resident authority；"
                    "Standalone Blueprint Workbench 无法连接或启动该服务。\n\n"
                    f"{type(exc).__name__}: {exc}\n\n"
                    "未创建 Qt-local fallback binding。"
                ),
            )
            self.status.showMessage(
                "Product Window Target 服务不可用；未创建 Qt fallback binding。",
                7000,
            )
            return False
        if not bool(getattr(status, "connected", False)):
            self.runtime_debug.show_capture_window_status(
                f"{action_label}失败",
                (
                    "Canonical Resident 未进入 connected 状态；"
                    "Product Window Target mutation 已 fail-closed。\n\n"
                    "未创建 Qt-local fallback binding。"
                ),
            )
            self.status.showMessage(
                "Product Window Target 服务未连接；未创建 Qt fallback binding。",
                7000,
            )
            return False
        return True

    def bind_window_dialog(self, checked: bool = False, *, show_all: bool = False) -> None:
        """Bind a visible window through the Resident-owned Product Window Target Authority.

        Qt enumerates candidates and sends only the explicitly selected live HWND to
        authenticated Resident control.  Resident immediately converts that ephemeral
        selection into a durable WindowTargetProfile and owns the active runtime lease.
        ``self.bound_window`` is kept only as a legacy local preview mirror.
        """
        del checked
        exclude_hwnds = self._window_exclude_hwnds()
        all_windows = self.window_service.list_windows(exclude_hwnds=exclude_hwnds, include_noise=True)
        windows = all_windows if show_all else self.window_service.list_windows(
            exclude_hwnds=exclude_hwnds,
            include_noise=False,
        )
        hidden_count = max(0, len(all_windows) - len(windows)) if not show_all else 0

        if not windows and all_windows and not show_all:
            windows = all_windows
            show_all = True
            hidden_count = 0

        if not windows:
            text = (
                "没有可绑定窗口。\n\n"
                "如果当前不是 Windows 环境，WindowService 会返回空列表；"
                "如果是在 Windows 上，请确认目标窗口可见、有标题、未最小化。"
            )
            self.runtime_debug.show_capture_window_status("绑定窗口", text)
            self.status.showMessage("没有可绑定窗口。", 6000)
            return

        mode_text = "全部窗口 / 排障模式" if show_all else "普通应用窗口"
        prompt = f"选择要设为 primary 产品目标的窗口：\n当前列表：{mode_text}"
        if hidden_count:
            prompt += f"\n已隐藏 {hidden_count} 个工具/Overlay/桌面壳窗口；如需排障请用 运行 -> 绑定窗口（显示全部）。"
        selected = choose_product_window(self, "绑定窗口 · Product Target", prompt, windows)
        if selected is None:
            self.status.showMessage("已取消绑定窗口。", 3000)
            return
        if not self._ensure_product_window_target_service_ready(action_label="产品窗口绑定"):
            return
        try:
            snapshot = self.window_target_product_client.bind_window_target_selected(
                hwnd=int(selected.hwnd),
                display_name=str(selected.title or ""),
            )
        except Exception as exc:
            self.runtime_debug.show_capture_window_status(
                "产品窗口绑定失败",
                f"Resident Product Window Target Authority 未接受绑定。\n\n{type(exc).__name__}: {exc}",
            )
            self.status.showMessage("产品窗口绑定失败；未创建 Qt fallback binding。", 7000)
            return

        # Legacy preview mirror only. Product Capture/Input use the Resident lease.
        self.bound_window = selected
        self._bound_window_binding_generation = int(
            snapshot.get("window_generation", self._bound_window_binding_generation + 1) or 0
        )
        self._show_bound_window_status("已绑定产品窗口")

    def unbind_window(self) -> None:
        try:
            self.window_target_product_client.unbind_window_target()
        except Exception as exc:
            self.runtime_debug.show_capture_window_status(
                "解绑窗口失败",
                f"Resident Product Window Target Authority 未确认解绑。\n\n{type(exc).__name__}: {exc}",
            )
            self.status.showMessage("解绑失败；未创建 Qt fallback 状态。", 7000)
            return
        self.bound_window = None
        self._bound_window_binding_generation += 1
        self._show_bound_window_status("已解绑产品窗口")

    def reresolve_bound_window(self) -> None:
        try:
            snapshot = self.window_target_product_client.reresolve_window_target()
        except Exception as exc:
            self.runtime_debug.show_capture_window_status(
                "重新解析绑定窗口失败",
                f"{type(exc).__name__}: {exc}",
            )
            self.status.showMessage("重新解析产品窗口失败。", 7000)
            return
        lease = snapshot.get("runtime_lease", {}) if isinstance(snapshot.get("runtime_lease"), dict) else {}
        hwnd = int(lease.get("runtime_hwnd", 0) or 0)
        self.bound_window = self.window_service.window_info(hwnd) if hwnd else None
        self._bound_window_binding_generation = int(
            snapshot.get("window_generation", self._bound_window_binding_generation) or 0
        )
        self._show_bound_window_status("已重新解析产品窗口")

    def _show_bound_window_status(self, title: str = "窗口状态") -> None:
        self._refresh_live_run_target()
        try:
            snapshot = self.window_target_product_client.window_target_status()
        except Exception as exc:
            self.runtime_debug.show_capture_window_status(
                title,
                "Product Window Target 状态不可用。Blueprint Studio 不会退回 Qt-local product binding。"
                f"\n\n{type(exc).__name__}: {exc}",
            )
            self.status.showMessage("Product Window Target 状态不可用。", 6000)
            return

        profile = snapshot.get("active_profile", {}) if isinstance(snapshot.get("active_profile"), dict) else {}
        lease = snapshot.get("runtime_lease", {}) if isinstance(snapshot.get("runtime_lease"), dict) else {}
        app_identity = profile.get("application_identity", {}) if isinstance(profile.get("application_identity"), dict) else {}
        lines = [
            "Product Window Target Authority",
            "",
            f"状态      : {snapshot.get('status', 'UNBOUND')}",
            f"Profile   : {snapshot.get('active_profile_id', '') or '<none>'}",
            f"原因      : {snapshot.get('reason', '') or '<none>'}",
            f"进程      : {lease.get('process_executable', '') or app_identity.get('process_executable', '') or '<none>'}",
            f"当前标题  : {lease.get('current_title', '') or '<none>'}",
            f"窗口类    : {lease.get('window_class', '') or app_identity.get('window_class', '') or '<none>'}",
            f"Runtime HWND: {lease.get('runtime_hwnd', 0) or '<none>'}  (diagnostic only)",
            f"Runtime PID : {lease.get('runtime_pid', 0) or '<none>'}  (diagnostic only)",
            f"Binding generation: {int(snapshot.get('binding_generation', 0) or 0)}",
            f"Window generation : {int(snapshot.get('window_generation', 0) or 0)}",
            f"Last rebind: {snapshot.get('last_rebind_reason', '') or '<none>'}",
            "",
            "Qt/Blueprint Studio 只是 Product Window Target Authority 的客户端。",
            "绑定不会授予输入权限；真实输入仍经过 SideEffectPolicy / Authorization / InputOwnership。",
        ]
        if self.bound_window is not None:
            lines.extend([
                "",
                "Legacy preview mirror (non-authoritative)",
                f"  HWND: {self.bound_window.hwnd_hex}",
                f"  Title: {self.bound_window.title or '<no title>'}",
            ])
        self.runtime_debug.show_capture_window_status(title, "\n".join(lines))
        self.status.showMessage(title, 5000)

    def run_capture_test_dialog(self) -> None:
        """One product-facing screenshot test entry with explicit backend choice."""

        choices: list[tuple[str, str]] = []
        if self.bound_window is not None:
            choices.extend([
                (
                    "native_wgc_gpu_surface",
                    "窗口 · WGC GPU（native_wgc_gpu_surface，GPU-only 诊断）",
                ),
                (
                    "wgc_window",
                    "窗口 · WGC（wgc_window，可直接预览）",
                ),
                (
                    "mss_window_client",
                    "窗口 · MSS 客户区（mss_window_client，可直接预览）",
                ),
                (
                    "bound_printwindow",
                    "兼容排障 · PrintWindow 客户区",
                ),
                (
                    "bound_auto",
                    "兼容排障 · bound_auto（质量优先）",
                ),
                (
                    "bound_auto_fast",
                    "兼容排障 · bound_auto_fast（速度优先）",
                ),
                (
                    "bound_client_crop",
                    "兼容排障 · Qt 可见客户区裁剪",
                ),
            ])
        choices.extend([
            (
                "native_dxgi_gpu_surface",
                "桌面 · DXGI GPU（native_dxgi_gpu_surface，GPU-only 诊断）",
            ),
            (
                "mss_virtual_desktop",
                "桌面 · MSS（mss_virtual_desktop，可直接预览）",
            ),
            (
                "screen_qt",
                "兼容排障 · Qt 全屏截图",
            ),
        ])

        labels = [label for _backend_id, label in choices]
        choice, ok = QInputDialog.getItem(
            self,
            "截图测试",
            "选择截图后端：\n"
            "产品 CaptureTransport 与兼容排障入口统一在这里；不会自动切换或静默 fallback。",
            labels,
            0,
            False,
        )
        if not ok or not choice:
            self.status.showMessage("已取消截图测试。", 3000)
            return

        backend_id = choices[labels.index(choice)][0]
        if backend_id in {
            "native_wgc_gpu_surface",
            "wgc_window",
            "mss_window_client",
            "native_dxgi_gpu_surface",
            "mss_virtual_desktop",
        }:
            self.run_product_capture_provider_test(backend_id)
        elif backend_id == "bound_auto_fast":
            self.run_bound_auto_fast_capture_test()
        elif backend_id == "bound_auto":
            self.run_bound_auto_capture_test()
        elif backend_id == "bound_client_crop":
            self.run_bound_client_capture_test()
        elif backend_id == "bound_printwindow":
            self.run_bound_printwindow_capture_test()
        else:
            self.run_screen_capture_test()

    def run_product_capture_provider_test(self, provider_id: str) -> None:
        """Test one explicit product CaptureTransport provider without fallback."""

        provider_id = str(provider_id or "").strip()
        try:
            registry = CaptureProviderRegistry.default()
            descriptor = registry.descriptor(provider_id)
        except Exception as exc:
            result = CaptureResult(
                False,
                "manual_product_capture_test",
                "product_capture_transport",
                provider_id or "<empty>",
                0,
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                error=f"{type(exc).__name__}: {exc}",
            )
            self._show_capture_result(f"截图测试：{provider_id or '<empty>'}", result)
            return

        source_kind = (
            next(iter(descriptor.source_kinds))
            if len(descriptor.source_kinds) == 1
            else ""
        )
        coordinate_space = (
            next(iter(descriptor.coordinate_spaces))
            if len(descriptor.coordinate_spaces) == 1
            else ""
        )
        requires_window = bool(descriptor.requires_window)
        if requires_window and self.bound_window is None:
            text = (
                f"截图测试：{provider_id}\n\n"
                "这个 Capture Provider 需要 Product Window Target。\n"
                "请先使用“运行 -> 绑定窗口”，再重新测试。"
            )
            self.runtime_debug.show_capture_window_status(
                f"截图测试：{provider_id}",
                text,
            )
            self.status.showMessage(
                f"{provider_id} 需要先绑定窗口。",
                6000,
            )
            return

        if self.bound_window is not None:
            latest = self.window_service.window_info(self.bound_window.hwnd)
            if latest is not None:
                self.bound_window = latest

        binding = SimpleNamespace(
            window_title=(
                str(self.bound_window.title or "")
                if self.bound_window is not None
                else ""
            ),
            window_hwnd=(
                int(self.bound_window.hwnd)
                if self.bound_window is not None
                else None
            ),
        )
        transport = CaptureTransportResource(
            transport_id=f"ui.capture_test.{provider_id}",
            provider_id=provider_id,
            enabled=True,
            allow_real_capture=True,
            fallback_policy="none",
            settings={},
            resource_revision="ui-capture-test",
        )
        perception = {
            "capture_backend": {
                "provider_id": provider_id,
                "enabled": True,
                "allow_real_capture": True,
                "allow_fallback": False,
            },
            "coordinate_space": coordinate_space,
        }

        provider = None
        started = time.perf_counter()
        try:
            provider = registry.create(
                transport,
                perception=perception,
                binding=binding,
                source_kind=source_kind,
                coordinate_space=coordinate_space,
                window_service=self.window_service,
                project_root=Path(__file__).resolve().parents[2],
            )
            frame = provider.capture_frame(frame_id=1, region=None)
            elapsed_ms = (time.perf_counter() - started) * 1000.0

            pixmap: QPixmap | None = None
            warnings: list[str] = []
            if bytes(frame.data or b""):
                pixel_format = str(frame.pixel_format or "").upper()
                if pixel_format == "RGB":
                    image = QImage(
                        bytes(frame.data),
                        int(frame.width),
                        int(frame.height),
                        int(frame.bytes_per_line or int(frame.width) * 3),
                        QImage.Format_RGB888,
                    ).copy()
                    pixmap = QPixmap.fromImage(image)
                else:
                    warnings.append(
                        f"当前截图测试预览暂不支持 CPU pixel_format={frame.pixel_format!r}；"
                        "Provider 已成功返回 FrameSnapshot。"
                    )
            elif frame.gpu_surface is not None:
                warnings.append(
                    "GPU-only Provider 已成功返回 opaque GPU surface。"
                    "按正式 no-CPU-readback 契约，本测试不会为了预览强制整帧回读；"
                    "请以 provider/frame 诊断确认该路径。"
                )
            else:
                warnings.append(
                    "Provider 返回的 FrameSnapshot 没有 CPU payload 或 GPU surface。"
                )

            chain = [
                "CaptureProviderRegistry.default() explicit provider route",
                f"provider_id={provider_id}",
                f"source_kind={source_kind}",
                f"coordinate_space={coordinate_space}",
                "fallback_policy=none",
                f"representation={frame.representation_kind}",
            ]
            contract = str(dict(frame.metadata or {}).get("contract", "") or "")
            if contract:
                chain.append(f"contract={contract}")

            result = CaptureResult(
                True,
                "manual_product_capture_test",
                source_kind or "product_capture_transport",
                provider_id,
                int(frame.frame_id or 1),
                str(frame.timestamp or datetime.now(timezone.utc).isoformat(timespec="milliseconds")),
                final_backend=provider_id,
                capture_policy="explicit_product_provider",
                occlusion_risk=("window_provider" if requires_window else "desktop_provider"),
                pixmap=pixmap,
                width=int(frame.width),
                height=int(frame.height),
                region=tuple(frame.region) if frame.region is not None else None,
                coordinate_space=str(frame.coordinate_space or coordinate_space or ""),
                hwnd=(
                    int(self.bound_window.hwnd)
                    if requires_window and self.bound_window is not None
                    else None
                ),
                window_title=(
                    str(self.bound_window.title or "")
                    if requires_window and self.bound_window is not None
                    else ""
                ),
                window_rect=(
                    self.bound_window.rect
                    if requires_window and self.bound_window is not None
                    else None
                ),
                client_rect=(
                    self.bound_window.client_rect
                    if requires_window and self.bound_window is not None
                    else None
                ),
                dpi_scale=(
                    float(self.bound_window.dpi_scale)
                    if requires_window and self.bound_window is not None
                    else None
                ),
                elapsed_ms=elapsed_ms,
                warnings=warnings,
                fallback_chain=chain,
            )
        except Exception as exc:
            error_text = f"{type(exc).__name__}: {exc}"
            warnings: list[str] = []
            if "NATIVE_CAPTURE_HOST_EXECUTABLE_MISSING" in error_text:
                warnings.append(
                    "Native GPU 截图 Host 尚未构建。开发源码树请在项目根目录运行 "
                    "build_native_capture_hosts_keep_open.bat；正式发行包应随产品携带已构建 Host。"
                )
            result = CaptureResult(
                False,
                "manual_product_capture_test",
                source_kind or "product_capture_transport",
                provider_id,
                0,
                datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                final_backend=provider_id,
                capture_policy="explicit_product_provider",
                coordinate_space=coordinate_space or "screen",
                hwnd=(
                    int(self.bound_window.hwnd)
                    if requires_window and self.bound_window is not None
                    else None
                ),
                window_title=(
                    str(self.bound_window.title or "")
                    if requires_window and self.bound_window is not None
                    else ""
                ),
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
                error=error_text,
                warnings=warnings,
                fallback_chain=[
                    "CaptureProviderRegistry.default() explicit provider route",
                    f"provider_id={provider_id}",
                    "fallback_policy=none",
                ],
            )
        finally:
            if provider is not None:
                try:
                    provider.close("ui_capture_test_complete")
                except TypeError:
                    try:
                        provider.close()
                    except Exception:
                        pass
                except Exception:
                    pass

        self._show_capture_result(f"截图测试：{provider_id}", result)

    def _show_capture_result(self, title: str, result: CaptureResult) -> None:
        lines = ["截图测试", ""]
        lines.extend(result.summary_lines())
        lines.extend(["", "已注册兼容截图后端"])
        for backend_id in self.capture_service.backend_ids():
            label = self.capture_service.backend_label(backend_id)
            lines.append(f"  · {backend_id}: {label}")
        try:
            from automation_studio.capture_transport_authoring import CaptureTransportAuthoringCatalog

            catalog = CaptureTransportAuthoringCatalog()
            lines.extend(["", "已注册 Product Capture Providers"])
            for provider_id in catalog.provider_ids():
                descriptor = catalog.provider(provider_id)
                if descriptor is None:
                    continue
                lines.append(f"  · {provider_id}: {descriptor.label}")
        except Exception as exc:
            lines.extend([
                "",
                f"Product Capture Provider 目录不可用：{type(exc).__name__}: {exc}",
            ])
        lines.extend([
            "",
            "边界",
            "  · V4.12.4 接入 bound_auto 策略；默认质量优先，另有速度优先。",
            "  · bound_printwindow 适合后台/无遮挡要求高的质量优先链路，但兼容性取决于目标窗口。",
            "  · bound_mss / bound_client_crop 来自屏幕可见区域，窗口被遮挡时可能污染截图。",
            "  · V4.12.5 起 capture_source 资源页可直接测试截图源；本面板显示统一 CaptureResult 诊断。",
        ])
        text = "\n".join(lines)
        pixmap = result.pixmap if result.ok else None
        self.runtime_debug.show_capture_window_status(title, text, pixmap)
        if pixmap is not None and not pixmap.isNull():
            self.capture_preview_overlay.set_pixmap(pixmap, title=f"{result.backend} {result.width}x{result.height}")
        if result.ok:
            self.status.showMessage(
                f"截图测试成功：{result.backend} -> {result.final_backend or result.backend} {result.width}x{result.height}，{result.elapsed_ms:.1f} ms",
                6000,
            )
        else:
            self.status.showMessage(f"截图测试失败：{result.backend} / {result.error}", 8000)

    def _resolve_project_path(self, path_text: str) -> Path:
        raw = str(path_text or "").strip().strip('"')
        if not raw:
            return Path("")
        path = Path(raw).expanduser()
        if path.is_absolute():
            return path
        base_dir = self.project_path.parent if self.project_path else Path.cwd()
        return base_dir / path

    def _capture_for_template_match(self, match_source: str) -> tuple[CaptureResult | None, str]:
        source = str(match_source or "auto")
        if source.startswith("capture_source:"):
            resource_id = source.split(":", 1)[1]
            resource = self._find_resource(resource_id)
            if resource is None or resource.resource_type != "capture_source":
                return None, f"未找到 capture_source 资源：{resource_id}"
            value = resource.value if isinstance(resource.value, dict) else {}
            source_type = str(value.get("source_type", "auto") or "auto")
            if source_type.startswith("bound") and self.bound_window is None:
                return None, f"capture_source 资源 {resource_id} 使用 {source_type}，需要先绑定窗口。"
            if self.bound_window is not None:
                latest = self.window_service.window_info(self.bound_window.hwnd)
                if latest is not None:
                    self.bound_window = latest
            return self.capture_service.capture_from_source_resource(resource_id, value, window_info=self.bound_window), f"capture_source:{resource_id}"

        if source.startswith("bound") and self.bound_window is None:
            return None, f"截图源 {source} 需要先绑定窗口。"
        if self.bound_window is not None:
            latest = self.window_service.window_info(self.bound_window.hwnd)
            if latest is not None:
                self.bound_window = latest
        capture_value = {"source_type": source, "region": None, "region_space": "auto"}
        return self.capture_service.capture_from_source_resource("template_match_capture", capture_value, window_info=self.bound_window), source

    def _show_image_match_result(
        self,
        title: str,
        result: ImageMatchResult,
        capture_result: CaptureResult | None = None,
        *,
        boundary_lines: list[str] | None = None,
    ) -> None:
        lines = ["模板匹配测试", ""]
        lines.extend(result.summary_lines())
        if capture_result is not None:
            lines.extend(["", "截图诊断"])
            lines.extend(capture_result.summary_lines())
        if boundary_lines is None:
            lines.extend([
                "",
                "边界",
                "  · V4.12.7 只做 template_image 资源页预览测试，不接正式 TemplateMatch 节点运行。",
                "  · 未命中时仍显示最高分位置，用于判断阈值、截图源或模板图是否需要调整。",
            ])
        else:
            lines.extend(["", *boundary_lines])
        recognition_result = RecognitionResult.from_image_match(
            result,
            capture_result,
            kind="template_match",
            source=title,
        )
        self.last_recognition_result = recognition_result
        pixmap = result.annotated_pixmap if result.annotated_pixmap is not None and not result.annotated_pixmap.isNull() else None
        self.runtime_debug.show_text("识别结果", title, "\n".join(lines))
        self.runtime_debug.show_recognition_result_json(title, recognition_result.to_dict(), raise_tab=False)
        if pixmap is not None:
            self.runtime_debug._latest_capture_pixmap = pixmap
            self.capture_preview_overlay.set_pixmap(pixmap, title=f"match {result.score:.3f} {'hit' if result.matched else 'best'}")
        if result.ok:
            self.status.showMessage(
                f"模板匹配{'命中' if result.matched else '未命中'}：score={result.score:.3f} threshold={result.threshold}",
                7000,
            )
        else:
            self.status.showMessage(f"模板匹配失败：{result.error}", 8000)

    def test_template_image_resource(self, _resource_id: str, payload: object) -> None:
        if not isinstance(payload, dict):
            self.runtime_debug.show_text("识别结果", "模板匹配测试", "template_image 测试 payload 无效。")
            self.status.showMessage("模板匹配测试失败：payload 无效。", 6000)
            return
        resource_id = str(payload.get("id") or _resource_id or "template_image")
        value = payload.get("value") if isinstance(payload.get("value"), dict) else {}
        if not isinstance(value, dict):
            value = {}
        template_path = self._resolve_project_path(str(value.get("path", "") or ""))
        try:
            threshold = float(payload.get("threshold", value.get("threshold", 0.85)))
        except Exception:
            threshold = 0.85
        match_source = str(payload.get("match_source", "auto") or "auto")

        capture_result, capture_error = self._capture_for_template_match(match_source)
        if capture_result is None:
            result = ImageMatchResult(
                ok=False,
                threshold=threshold,
                template_path=str(template_path),
                capture_source=match_source,
                error=capture_error,
            )
            self._show_image_match_result(f"模板匹配测试：{resource_id}", result, None)
            return

        result = self.image_match_service.match_template(
            capture_result=capture_result,
            template_path=template_path,
            threshold=threshold,
            capture_source_label=match_source,
        )
        self._show_image_match_result(f"模板匹配测试：{resource_id}", result, capture_result)

    def _show_color_match_result(
        self,
        title: str,
        result: ColorMatchResult,
        capture_result: CaptureResult | None = None,
        *,
        boundary_lines: list[str] | None = None,
    ) -> None:
        lines = ["颜色点集测试", ""]
        lines.extend(result.summary_lines())
        if capture_result is not None:
            lines.extend(["", "截图诊断"])
            lines.extend(capture_result.summary_lines())
        if boundary_lines is None:
            lines.extend([
                "",
                "边界",
                "  · V4.12.8 只做 color_point_set 资源页预览测试，不接正式 ColorMatch / MultiColorMatch 节点运行。",
                "  · 采样点会按 color_point_set.coordinate_space 解释；截图浮窗会标出命中/失败点。",
            ])
        else:
            lines.extend(["", *boundary_lines])
        recognition_result = RecognitionResult.from_color_match(
            result,
            capture_result,
            kind="color_points",
            source=title,
        )
        self.last_recognition_result = recognition_result
        pixmap = result.annotated_pixmap if result.annotated_pixmap is not None and not result.annotated_pixmap.isNull() else None
        self.runtime_debug.show_text("识别结果", title, "\n".join(lines))
        self.runtime_debug.show_recognition_result_json(title, recognition_result.to_dict(), raise_tab=False)
        if pixmap is not None:
            self.runtime_debug._latest_capture_pixmap = pixmap
            self.capture_preview_overlay.set_pixmap(pixmap, title=f"color {result.matched_points}/{result.enabled_points} {'hit' if result.matched else 'miss'}")
        if result.ok:
            self.status.showMessage(
                f"颜色点集{'命中' if result.matched else '未命中'}：{result.matched_points}/{result.enabled_points} mode={result.match_mode}",
                7000,
            )
        else:
            self.status.showMessage(f"颜色点集测试失败：{result.error}", 8000)

    def test_color_point_set_resource(self, _resource_id: str, payload: object) -> None:
        if not isinstance(payload, dict):
            self.runtime_debug.show_text("识别结果", "颜色点集测试", "color_point_set 测试 payload 无效。")
            self.status.showMessage("颜色点集测试失败：payload 无效。", 6000)
            return
        resource_id = str(payload.get("id") or _resource_id or "color_point_set")
        value = payload.get("value") if isinstance(payload.get("value"), dict) else {}
        if not isinstance(value, dict):
            value = {}
        match_source = str(payload.get("match_source", "auto") or "auto")
        match_mode = str(payload.get("match_mode", "all") or "all")
        try:
            ratio_threshold = float(payload.get("ratio_threshold", 1.0))
        except Exception:
            ratio_threshold = 1.0

        capture_result, capture_error = self._capture_for_template_match(match_source)
        if capture_result is None:
            result = ColorMatchResult(
                ok=False,
                match_mode=match_mode,
                ratio_threshold=ratio_threshold,
                coordinate_space=str(value.get("coordinate_space", "screen") or "screen"),
                capture_source=match_source,
                error=capture_error,
            )
            self._show_color_match_result(f"颜色点集测试：{resource_id}", result, None)
            return

        result = self.color_match_service.match_points(
            capture_result=capture_result,
            color_points_value=value,
            match_source_label=match_source,
            match_mode=match_mode,
            ratio_threshold=ratio_threshold,
        )
        self._show_color_match_result(f"颜色点集测试：{resource_id}", result, capture_result)

    def _resource_from_resource_node(self, node: BlueprintV2Node, expected_type: str) -> BlueprintV2Resource | None:
        params = node.params if isinstance(node.params, dict) else {}
        resource_id = str(params.get("resource_id", "") or "")
        if resource_id:
            resource = self._find_resource(resource_id)
            if resource is not None and resource.resource_type == expected_type:
                return resource
            return None
        if expected_type == "template_image":
            value = {
                "path": str(params.get("path", "") or ""),
                "name": str(params.get("name", "") or node.title or node.id),
                "threshold": params.get("threshold", 0.85),
                "priority": params.get("priority", 0),
                "enabled": params.get("enabled", True),
                "mock_hit": params.get("mock_hit", True),
                "mock_score": params.get("mock_score", 1.0),
                "mock_x": params.get("mock_x", 0),
                "mock_y": params.get("mock_y", 0),
                "mock_width": params.get("mock_width", 0),
                "mock_height": params.get("mock_height", 0),
                "coordinate_space": str(params.get("coordinate_space", "screen") or "screen"),
            }
        elif expected_type == "capture_source":
            value = {
                "source_type": str(params.get("source", params.get("source_type", "auto")) or "auto"),
                "region": None,
                "region_space": "auto",
            }
        elif expected_type == "color_point_set":
            value = {
                "coordinate_space": str(params.get("space", params.get("coordinate_space", "screen")) or "screen"),
                "tolerance": params.get("tolerance", 12),
                "points": copy.deepcopy(params.get("points", [])),
            }
        elif expected_type == "region":
            value = {
                "x": params.get("x", 0),
                "y": params.get("y", 0),
                "w": params.get("width", params.get("w", 0)),
                "h": params.get("height", params.get("h", 0)),
                "coordinate_space": str(params.get("space", params.get("coordinate_space", "screen")) or "screen"),
            }
        else:
            return None
        return BlueprintV2Resource(
            id=f"{node.id}:inline",
            resource_type=expected_type,
            name=node.title or node.id,
            value=value,
            note="inline resource node params",
        )

    def _connected_resource_for_node(self, node_id: str, dst_port: str, expected_type: str) -> BlueprintV2Resource | None:
        spec_id = self.RESOURCE_NODE_SPEC_BY_TYPE.get(expected_type, "")
        for edge in self.project.edges:
            if not edge.enabled:
                continue
            if edge.dst_node != node_id or edge.dst_port != dst_port:
                continue
            src = self._find_node(edge.src_node)
            if src is None:
                continue
            if spec_id and src.spec != spec_id:
                continue
            resource = self._resource_from_resource_node(src, expected_type)
            if resource is not None:
                return resource
        return None

    def _region_value_for_capture_source(self, region_resource: BlueprintV2Resource | None) -> tuple[dict[str, Any] | None, str]:
        if region_resource is None or not isinstance(region_resource.value, dict):
            return None, "auto"
        value = region_resource.value
        try:
            x = int(round(float(value.get("x", 0))))
            y = int(round(float(value.get("y", 0))))
            w = int(round(float(value.get("w", value.get("width", 0)))))
            h = int(round(float(value.get("h", value.get("height", 0)))))
        except Exception:
            return None, str(value.get("coordinate_space", value.get("space", "auto")) or "auto")
        if w <= 0 or h <= 0:
            return None, str(value.get("coordinate_space", value.get("space", "auto")) or "auto")
        region = {"x": x, "y": y, "w": w, "h": h}
        region_space = str(value.get("coordinate_space", value.get("space", "auto")) or "auto")
        return region, region_space

    def _capture_for_vision_node(
        self,
        node_id: str,
        *,
        capture_resource: BlueprintV2Resource | None = None,
        region_resource: BlueprintV2Resource | None = None,
    ) -> tuple[CaptureResult | None, str, str]:
        source_label = "auto"
        if capture_resource is not None and isinstance(capture_resource.value, dict):
            capture_value = copy.deepcopy(capture_resource.value)
            source_label = f"capture_source:{capture_resource.id}"
        else:
            capture_value = {"source_type": "auto", "region": None, "region_space": "auto"}
        if not isinstance(capture_value, dict):
            capture_value = {"source_type": "auto", "region": None, "region_space": "auto"}

        region, region_space = self._region_value_for_capture_source(region_resource)
        if region is not None:
            capture_value["region"] = region
            capture_value["region_space"] = region_space or "auto"
            source_label += f" + region:{region_resource.id if region_resource else 'inline'}"

        if self.bound_window is not None:
            latest = self.window_service.window_info(self.bound_window.hwnd)
            if latest is not None:
                self.bound_window = latest
        result = self.capture_service.capture_from_source_resource(
            f"node_probe:{node_id}",
            capture_value,
            window_info=self.bound_window,
        )
        source_type = str(capture_value.get("source_type", "auto") or "auto")
        return result, source_label, source_type

    def _float_param(self, params: dict[str, Any], key: str, default: float) -> float:
        try:
            return float(params.get(key, default))
        except Exception:
            return float(default)

    def _int_param(self, params: dict[str, Any], key: str, default: int) -> int:
        try:
            return int(round(float(params.get(key, default))))
        except Exception:
            return int(default)

    def _show_vision_node_probe_error(self, title: str, message: str) -> None:
        self.runtime_debug.show_text("识别结果", title, message)
        self.status.showMessage(message.splitlines()[0] if message else "识别节点测试失败", 8000)

    def test_vision_node_probe(self, node_id: str, payload: object) -> None:
        node = self._find_node(node_id)
        if node is None:
            self._show_vision_node_probe_error("识别节点测试", f"节点不存在：{node_id}")
            return
        params = dict(node.params or {})
        if isinstance(payload, dict) and isinstance(payload.get("params"), dict):
            params.update(dict(payload.get("params") or {}))
        title = f"识别节点测试：{node.title or node.id}"
        spec_id = node.spec
        capture_resource = self._connected_resource_for_node(node.id, "capture_source", "capture_source")
        region_resource = self._connected_resource_for_node(node.id, "region", "region")

        if spec_id in {"vision.template_match", "vision.wait_template_match"}:
            template_resource = self._connected_resource_for_node(node.id, "template", "template_image")
            if template_resource is None:
                self._show_vision_node_probe_error(
                    title,
                    "找图节点缺少模板图资源输入。\n请连接 resource.template_image 节点到 template 端口，或在资源节点中绑定 template_image 资源。",
                )
                return
            value = template_resource.value if isinstance(template_resource.value, dict) else {}
            template_path = self._resolve_project_path(str(value.get("path", "") or ""))
            threshold = self._float_param(params, "threshold", self._float_param(value, "threshold", 0.85))
            capture_result, capture_label, _source_type = self._capture_for_vision_node(
                node.id,
                capture_resource=capture_resource,
                region_resource=region_resource,
            )
            if capture_result is None:
                result = ImageMatchResult(
                    ok=False,
                    threshold=threshold,
                    template_path=str(template_path),
                    capture_source=capture_label,
                    error="截图结果不可用。",
                )
                self._show_image_match_result(title, result, None, boundary_lines=[
                    "边界",
                    "  · V4.12.9 只做视觉节点级识别测试，不接完整 RuntimePlan 执行。",
                ])
                return
            result = self.image_match_service.match_template(
                capture_result=capture_result,
                template_path=template_path,
                threshold=threshold,
                capture_source_label=capture_label,
            )
            self._show_image_match_result(title, result, capture_result, boundary_lines=[
                "边界",
                "  · V4.12.9 只做视觉节点级识别测试，不接完整 RuntimePlan 执行。",
                "  · 该结果来自当前节点参数、已连接资源节点和当前窗口绑定状态。",
            ])
            return

        if spec_id == "vision.multi_color_match":
            color_resource = self._connected_resource_for_node(node.id, "color_points", "color_point_set")
            if color_resource is None:
                self._show_vision_node_probe_error(
                    title,
                    "多点颜色节点缺少颜色点集资源输入。\n请连接 resource.color_point_set 节点到 color_points 端口。",
                )
                return
            value = copy.deepcopy(color_resource.value if isinstance(color_resource.value, dict) else {})
            if "tolerance" in params:
                value["tolerance"] = params.get("tolerance")
            match_mode = str(params.get("match_mode", "all") or "all")
            ratio_threshold = self._float_param(params, "ratio_threshold", 1.0)
            capture_result, capture_label, _source_type = self._capture_for_vision_node(
                node.id,
                capture_resource=capture_resource,
                region_resource=region_resource,
            )
            result = self.color_match_service.match_points(
                capture_result=capture_result,
                color_points_value=value,
                match_source_label=capture_label,
                match_mode=match_mode,
                ratio_threshold=ratio_threshold,
            )
            self._show_color_match_result(title, result, capture_result, boundary_lines=[
                "边界",
                "  · V4.12.9 只做视觉节点级识别测试，不接完整 RuntimePlan 执行。",
                "  · 该结果来自当前节点参数、已连接资源节点和当前窗口绑定状态。",
            ])
            return

        if spec_id in {"vision.color_match", "vision.wait_color_match"}:
            value, using_resource = self._single_color_points_value_for_node(node, params, note=f"{spec_id} node preview")
            capture_result, capture_label, _source_type = self._capture_for_vision_node(
                node.id,
                capture_resource=capture_resource,
                region_resource=region_resource,
            )
            result = self.color_match_service.match_points(
                capture_result=capture_result,
                color_points_value=value,
                match_source_label=capture_label,
                match_mode="all",
                ratio_threshold=1.0,
            )
            self._show_color_match_result(title, result, capture_result, boundary_lines=[
                "边界",
                "  · V4.12.9 只做视觉节点级识别测试，不接完整 RuntimePlan 执行。",
                "  · V4.23.2.1：单点颜色节点优先使用已连接 color_points 资源的第一个启用点；未连接时回退到节点参数。",
                f"  · 当前颜色来源：{'颜色点资源' if using_resource else '节点参数 fallback'}。",
            ])
            return

        if spec_id == "vision.ocr_read":
            if region_resource is None:
                self._show_vision_node_probe_error(
                    title,
                    "OCR 节点缺少显式区域资源输入。\n请连接 resource.region 到 region 端口后再测试。",
                )
                return
            project_copy = copy.deepcopy(self.project)
            preview_node = project_copy.node_map().get(node.id)
            if preview_node is None:
                self._show_vision_node_probe_error(title, f"OCR 预览无法定位节点：{node.id}")
                return
            preview_node.params = dict(params)
            try:
                preview_plan = compile_blueprint_authoring_preview(project_copy, self.registry, source_path=self.project_path)
                runtime_node = preview_plan.node_map().get(node.id)
                if runtime_node is None:
                    raise RuntimeError(f"RuntimePlan OCR node missing: {node.id}")
                request = build_ocr_backend_request(runtime_node, preview_plan)
                execution = self._execute_runtime_ocr_preview(request)
                recognition = build_ocr_recognition_result(request, execution.backend_result)
            except Exception as exc:
                self._show_vision_node_probe_error(title, f"OCR 预览构建失败：{type(exc).__name__}: {exc}")
                return
            self.runtime_debug.set_ocr_backend_status(execution.backend_manifest)
            self.runtime_debug.show_text("识别结果", title, "\n".join(execution.summary_lines()))
            self.runtime_debug.show_recognition_result_json(title, recognition, raise_tab=False)
            pixmap = execution.annotated_pixmap or (execution.capture_result.pixmap if execution.capture_result else None)
            if pixmap is not None and not pixmap.isNull():
                self.runtime_debug._latest_capture_pixmap = pixmap
                self.capture_preview_overlay.set_pixmap(
                    pixmap,
                    title=f"OCR {execution.backend_result.backend_id or '-'} {execution.backend_result.confidence:.3f}",
                )
            if execution.ok:
                self.status.showMessage(
                    f"OCR 预览完成：backend={execution.backend_result.backend_id or '-'} text={len(execution.backend_result.text)} chars confidence={execution.backend_result.confidence:.3f}",
                    9000,
                )
            else:
                self.status.showMessage(f"OCR 预览失败：{execution.backend_result.detail}", 10000)
            return

        if spec_id == "vision.yolo_detect":
            model_resource = self._connected_resource_for_node(node.id, "model", "yolo_model")
            if model_resource is None:
                self._show_vision_node_probe_error(
                    title,
                    "YOLO 节点缺少显式模型资源输入。\n请连接 resource.yolo_model 到 model 端口后再测试。",
                )
                return
            if region_resource is None:
                self._show_vision_node_probe_error(
                    title,
                    "YOLO 节点缺少显式区域资源输入。\n请连接 resource.region 到 region 端口后再测试。",
                )
                return
            project_copy = copy.deepcopy(self.project)
            preview_node = project_copy.node_map().get(node.id)
            if preview_node is None:
                self._show_vision_node_probe_error(title, f"YOLO 预览无法定位节点：{node.id}")
                return
            preview_node.params = dict(params)
            try:
                preview_plan = compile_blueprint_authoring_preview(project_copy, self.registry, source_path=self.project_path)
                runtime_node = preview_plan.node_map().get(node.id)
                if runtime_node is None:
                    raise RuntimeError(f"RuntimePlan YOLO node missing: {node.id}")
                request = build_yolo_backend_request(runtime_node, preview_plan)
                execution = self._execute_runtime_yolo_preview(request)
                recognition = build_yolo_recognition_result(request, execution.backend_result)
            except Exception as exc:
                self._show_vision_node_probe_error(title, f"YOLO 预览构建失败：{type(exc).__name__}: {exc}")
                return
            self.runtime_debug.set_yolo_backend_status(execution.backend_manifest)
            self.runtime_debug.show_text("识别结果", title, "\n".join(execution.summary_lines()))
            self.runtime_debug.show_recognition_result_json(title, recognition, raise_tab=False)
            pixmap = execution.annotated_pixmap or (execution.capture_result.pixmap if execution.capture_result else None)
            if pixmap is not None and not pixmap.isNull():
                self.runtime_debug._latest_capture_pixmap = pixmap
                self.capture_preview_overlay.set_pixmap(
                    pixmap,
                    title=f"YOLO {execution.backend_result.backend_id or '-'} detections={len(execution.backend_result.detections)}",
                )
            if execution.ok:
                self.status.showMessage(
                    f"YOLO 预览完成：backend={execution.backend_result.backend_id or '-'} detections={len(execution.backend_result.detections)}",
                    9000,
                )
            else:
                self.status.showMessage(f"YOLO 预览失败：{execution.backend_result.detail}", 10000)
            return

        self._show_vision_node_probe_error(title, f"当前节点不是可测试的视觉节点：{spec_id}")

    def pick_capture_source_region_from_capture(
        self,
        _resource_id: str,
        payload: object,
        panel: DetailsPanel | None = None,
    ) -> None:
        """Capture a full frame from capture_source, then let Details pick a crop on that frozen frame."""
        if not isinstance(payload, dict):
            self.runtime_debug.show_capture_window_status("截图取景框选", "资源测试 payload 无效。")
            self.status.showMessage("截图取景框选失败：payload 无效。", 6000)
            return
        resource_id = str(payload.get("id") or _resource_id or "capture_source")
        value = payload.get("value") if isinstance(payload.get("value"), dict) else {}
        if not isinstance(value, dict):
            value = {}
        source_type = str(value.get("source_type", "auto") or "auto")
        if source_type.startswith("bound"):
            if self.bound_window is None:
                text = (
                    f"截图取景框选：{resource_id}\n\n"
                    f"source_type={source_type} 需要先绑定窗口。\n"
                    "请点击顶部“绑定窗口”，选择目标窗口后再用截图取景框选。"
                )
                self.runtime_debug.show_capture_window_status(f"截图取景框选：{resource_id}", text)
                self.status.showMessage("截图取景框选需要先绑定窗口。", 7000)
                return
            latest = self.window_service.window_info(self.bound_window.hwnd)
            if latest is not None:
                self.bound_window = latest
        elif self.bound_window is not None:
            latest = self.window_service.window_info(self.bound_window.hwnd)
            if latest is not None:
                self.bound_window = latest

        full_value = dict(value)
        full_value["region"] = None
        result = self.capture_service.capture_from_source_resource(
            resource_id,
            full_value,
            window_info=self.bound_window,
        )
        self._show_capture_result(f"截图取景框选：{resource_id}", result)
        if not result.ok:
            return
        target_panel = panel or self.details
        try:
            accepted = target_panel.apply_capture_source_frozen_region_result(result)
        except Exception as exc:
            self.runtime_debug.show_error_report("截图取景框选", f"打开冻结截图框选窗口失败：{exc}")
            self.status.showMessage(f"截图取景框选失败：{exc}", 8000)
            return
        if accepted:
            self.status.showMessage("已从冻结截图写入 capture_source 裁剪区域。", 6000)

    def test_capture_source_resource(self, _resource_id: str, payload: object) -> None:
        """Run a capture test from the current capture_source resource form."""
        if not isinstance(payload, dict):
            self.runtime_debug.show_capture_window_status("截图源资源测试", "资源测试 payload 无效。")
            self.status.showMessage("截图源资源测试失败：payload 无效。", 6000)
            return
        resource_id = str(payload.get("id") or _resource_id or "capture_source")
        value = payload.get("value") if isinstance(payload.get("value"), dict) else {}
        if not isinstance(value, dict):
            value = {}
        source_type = str(value.get("source_type", "auto") or "auto")
        if source_type.startswith("bound"):
            if self.bound_window is None:
                text = (
                    f"截图源资源测试：{resource_id}\n\n"
                    f"source_type={source_type} 需要先绑定窗口。\n"
                    "请点击顶部“绑定窗口”，选择目标窗口后再测试此 capture_source。"
                )
                self.runtime_debug.show_capture_window_status(f"截图源资源测试：{resource_id}", text)
                self.status.showMessage("截图源资源测试需要先绑定窗口。", 7000)
                return
            latest = self.window_service.window_info(self.bound_window.hwnd)
            if latest is not None:
                self.bound_window = latest

        result = self.capture_service.capture_from_source_resource(
            resource_id,
            value,
            window_info=self.bound_window,
        )
        self._show_capture_result(f"截图源资源测试：{resource_id}", result)

    def _resolve_region_authoring_source_type(
        self,
        preview_source: str,
        coordinate_space: str,
    ) -> str:
        """Resolve Region authoring context without mutating Region runtime semantics."""

        source = str(preview_source or "auto").strip() or "auto"
        space = str(coordinate_space or "screen").strip() or "screen"
        if source != "auto":
            return source
        if space == "window":
            return "bound_auto"
        if space == "screen":
            return "screen_qt"
        return (
            "bound_auto"
            if self._resolved_product_window_for_preview() is not None
            else "screen_qt"
        )

    def pick_region_resource_from_capture(
        self,
        _resource_id: str,
        payload: object,
        panel: DetailsPanel | None = None,
    ) -> None:
        """Freeze the selected Region authoring context and pick geometry on that frame."""

        if not isinstance(payload, dict):
            self.runtime_debug.show_capture_window_status("Region 截图框选", "区域框选 payload 无效。")
            self.status.showMessage("Region 截图框选失败：payload 无效。", 6000)
            return
        resource_id = str(payload.get("id") or _resource_id or "region")
        value = payload.get("value") if isinstance(payload.get("value"), dict) else {}
        if not isinstance(value, dict):
            value = {}
        preview_source = str(payload.get("preview_source", "auto") or "auto")
        coordinate_space = str(value.get("coordinate_space", "screen") or "screen")
        if coordinate_space == "window_client":
            coordinate_space = "window"
        source_type = self._resolve_region_authoring_source_type(
            preview_source,
            coordinate_space,
        )
        preview_window = self._resolved_product_window_for_preview()

        if coordinate_space == "window" and not source_type.startswith("bound"):
            text = (
                f"Region 截图框选：{resource_id}\n\n"
                f"coordinate_space=window 需要绑定窗口截图上下文；当前 source_type={source_type}。\n"
                "请选择 auto 或 bound_*，并先绑定目标窗口。"
            )
            self.runtime_debug.show_capture_window_status(f"Region 截图框选：{resource_id}", text)
            self.status.showMessage("window Region 需要绑定窗口截图上下文。", 7000)
            return
        if source_type.startswith("bound") and preview_window is None:
            text = (
                f"Region 截图框选：{resource_id}\n\n"
                f"preview_source={preview_source} -> source_type={source_type} 需要 Product Window Target。\n"
                "当前没有可投影的 BOUND_RESOLVED runtime lease；请先绑定目标窗口。"
            )
            self.runtime_debug.show_capture_window_status(f"Region 截图框选：{resource_id}", text)
            self.status.showMessage("Region 截图框选需要 Product Window Target。", 7000)
            return

        capture_value = {
            "source_type": source_type,
            "region_space": "auto",
            "region": None,
        }
        result = self.capture_service.capture_from_source_resource(
            f"region_authoring:{resource_id}",
            capture_value,
            window_info=preview_window,
        )
        result.fallback_chain.append(
            f"region authoring pick coordinate_space={coordinate_space} "
            f"preview_source={preview_source} authority=product_window_target"
        )
        self._show_capture_result(
            f"Region 截图框选：{resource_id} / {source_type}",
            result,
        )
        if not result.ok:
            return

        target_panel = panel or self.details
        try:
            accepted = target_panel.apply_region_frozen_region_result(result)
        except Exception as exc:
            self.runtime_debug.show_error_report(
                "Region 截图框选",
                f"打开冻结截图框选窗口失败：{exc}",
            )
            self.status.showMessage(f"Region 截图框选失败：{exc}", 8000)
            return
        if accepted:
            self.status.showMessage(
                f"已从 {source_type} 冻结截图写入 {coordinate_space} Region。",
                6000,
            )

    def preview_region_resource(self, _resource_id: str, payload: object) -> None:
        """Preview a Region with the same Product Window Target projection as picking."""

        if not isinstance(payload, dict):
            self.runtime_debug.show_capture_window_status("区域资源预览", "区域预览 payload 无效。")
            self.status.showMessage("区域资源预览失败：payload 无效。", 6000)
            return
        resource_id = str(payload.get("id") or _resource_id or "region")
        value = payload.get("value") if isinstance(payload.get("value"), dict) else {}
        if not isinstance(value, dict):
            value = {}
        preview_source = str(payload.get("preview_source", "auto") or "auto")
        coordinate_space = str(value.get("coordinate_space", "screen") or "screen")
        if coordinate_space == "window_client":
            coordinate_space = "window"
        region = {
            "x": value.get("x", 0),
            "y": value.get("y", 0),
            "w": value.get("w", 0),
            "h": value.get("h", 0),
        }

        source_type = self._resolve_region_authoring_source_type(
            preview_source,
            coordinate_space,
        )
        preview_window = self._resolved_product_window_for_preview()
        region_space = coordinate_space if coordinate_space in {"window", "capture"} else "screen"

        if coordinate_space == "window" and not source_type.startswith("bound"):
            text = (
                f"区域资源预览：{resource_id}\n\n"
                f"coordinate_space=window 需要绑定窗口截图上下文；当前 source_type={source_type}。\n"
                "请选择 auto 或 bound_*，并先绑定目标窗口。"
            )
            self.runtime_debug.show_capture_window_status(f"区域资源预览：{resource_id}", text)
            self.status.showMessage("window Region 预览需要绑定窗口截图上下文。", 7000)
            return
        if source_type.startswith("bound") and preview_window is None:
            text = (
                f"区域资源预览：{resource_id}\n\n"
                f"preview_source={preview_source} -> source_type={source_type} 需要 Product Window Target。\n"
                "当前没有可投影的 BOUND_RESOLVED runtime lease；请先绑定目标窗口。"
            )
            self.runtime_debug.show_capture_window_status(f"区域资源预览：{resource_id}", text)
            self.status.showMessage("区域预览需要 Product Window Target。", 7000)
            return

        capture_value = {
            "source_type": source_type,
            "region_space": region_space,
            "region": region,
        }
        result = self.capture_service.capture_from_source_resource(
            f"region_preview:{resource_id}",
            capture_value,
            window_info=preview_window,
        )
        title = f"区域资源预览：{resource_id} / {source_type}"
        result.fallback_chain.append(
            f"region resource preview coordinate_space={coordinate_space} "
            f"preview_source={preview_source} authority=product_window_target"
        )
        self._show_capture_result(title, result)

    def run_screen_capture_test(self) -> None:
        """Run a Qt screen capture smoke test and show it in the Debug Dock."""
        result = self.capture_service.capture_screen(backend="screen_qt")
        self._show_capture_result("截图测试：screen_qt", result)

    def run_screen_mss_capture_test(self) -> None:
        """Run an MSS screen capture smoke test and show it in the Debug Dock."""
        result = self.capture_service.capture_screen(backend="screen_mss")
        self._show_capture_result("截图测试：screen_mss", result)

    def run_bound_client_capture_test(self) -> None:
        """Capture the current bound window client area by screen cropping."""
        if self.bound_window is None:
            text = "当前没有绑定窗口。请先点击顶部“绑定窗口”，再测试绑定窗口客户区截图。"
            self.runtime_debug.show_capture_window_status("截图测试：bound_client_crop", text)
            self.status.showMessage("当前没有绑定窗口，无法测试 bound_client_crop。", 6000)
            return
        latest = self.window_service.window_info(self.bound_window.hwnd)
        if latest is not None:
            self.bound_window = latest
        result = self.capture_service.capture_bound_client(self.bound_window, backend="bound_client_crop")
        self._show_capture_result("截图测试：bound_client_crop", result)

    def run_bound_mss_capture_test(self) -> None:
        """Capture the current bound window client area with MSS."""
        if self.bound_window is None:
            text = "当前没有绑定窗口。请先点击顶部“绑定窗口”，再测试 bound_mss。"
            self.runtime_debug.show_capture_window_status("截图测试：bound_mss", text)
            self.status.showMessage("当前没有绑定窗口，无法测试 bound_mss。", 6000)
            return
        latest = self.window_service.window_info(self.bound_window.hwnd)
        if latest is not None:
            self.bound_window = latest
        result = self.capture_service.capture_bound_client(self.bound_window, backend="bound_mss")
        self._show_capture_result("截图测试：bound_mss", result)

    def run_bound_printwindow_capture_test(self) -> None:
        """Capture the current bound window client area with Win32 PrintWindow."""
        if self.bound_window is None:
            text = "当前没有绑定窗口。请先点击顶部“绑定窗口”，再测试 bound_printwindow。"
            self.runtime_debug.show_capture_window_status("截图测试：bound_printwindow", text)
            self.status.showMessage("当前没有绑定窗口，无法测试 bound_printwindow。", 6000)
            return
        latest = self.window_service.window_info(self.bound_window.hwnd)
        if latest is not None:
            self.bound_window = latest
        result = self.capture_service.capture_bound_client(self.bound_window, backend="bound_printwindow")
        self._show_capture_result("截图测试：bound_printwindow", result)

    def run_bound_auto_capture_test(self) -> None:
        """Capture the current bound window with quality-first auto policy."""
        if self.bound_window is None:
            text = "当前没有绑定窗口。请先点击顶部“绑定窗口”，再测试 bound_auto。"
            self.runtime_debug.show_capture_window_status("截图测试：bound_auto", text)
            self.status.showMessage("当前没有绑定窗口，无法测试 bound_auto。", 6000)
            return
        latest = self.window_service.window_info(self.bound_window.hwnd)
        if latest is not None:
            self.bound_window = latest
        result = self.capture_service.capture_bound_client(self.bound_window, backend="bound_auto")
        self._show_capture_result("截图测试：bound_auto", result)

    def run_bound_auto_fast_capture_test(self) -> None:
        """Capture the current bound window with speed-first auto policy."""
        if self.bound_window is None:
            text = "当前没有绑定窗口。请先点击顶部“绑定窗口”，再测试 bound_auto_fast。"
            self.runtime_debug.show_capture_window_status("截图测试：bound_auto_fast", text)
            self.status.showMessage("当前没有绑定窗口，无法测试 bound_auto_fast。", 6000)
            return
        latest = self.window_service.window_info(self.bound_window.hwnd)
        if latest is not None:
            self.bound_window = latest
        result = self.capture_service.capture_bound_client(self.bound_window, backend="bound_auto_fast")
        self._show_capture_result("截图测试：bound_auto_fast", result)

    def _rebuild_open_blueprint_dependency_index(self) -> dict[str, BlueprintV2Project]:
        self.open_blueprint_dependencies.rebuild(self.document_manager.documents)
        return self.open_blueprint_dependencies.open_definition_overrides()

    def _open_definition_overrides(self) -> dict[str, BlueprintV2Project]:
        return self._rebuild_open_blueprint_dependency_index()

    def _refresh_ancestor_definition_projections(
        self,
        document: BlueprintDocument,
        *,
        overrides: dict[str, BlueprintV2Project] | None = None,
    ) -> None:
        if document.project_path is None:
            return
        current_overrides = overrides or self._rebuild_open_blueprint_dependency_index()
        for ancestor_id in self.open_blueprint_dependencies.ancestor_document_ids(document.document_id):
            ancestor = self.document_manager.get_blueprint(ancestor_id)
            if ancestor is None or ancestor.canvas is None:
                continue
            ancestor.canvas.refresh_open_definition_projections(
                definition_overrides=current_overrides,
            )

    def _propagate_authoring_change(
        self,
        document: BlueprintDocument,
        change_kind: str,
    ) -> None:
        overrides = self._rebuild_open_blueprint_dependency_index()
        parent_edges = self.open_blueprint_dependencies.parents_of(document.document_id)
        direct_parent_ids = {edge.parent_document_id for edge in parent_edges}
        ancestor_ids = set(
            self.open_blueprint_dependencies.ancestor_document_ids(document.document_id)
        )
        compile_state = document.authoring_compile
        interface_reverted = bool(
            compile_state is not None
            and compile_state.saved_revision is not None
            and compile_state.current_revision.interface_fingerprint
            == compile_state.saved_revision.interface_fingerprint
        )
        semantic_reverted = bool(
            compile_state is not None
            and not compile_state.has_unsaved_semantic_change
        )
        if change_kind == CHANGE_INTERFACE:
            for parent_id in direct_parent_ids:
                parent = self.document_manager.get_blueprint(parent_id)
                if parent is None or parent.authoring_compile is None:
                    continue
                if interface_reverted:
                    parent.authoring_compile.clear_stale_source(document.document_id)
                else:
                    parent.authoring_compile.mark_interface_stale(document.document_id)
            for ancestor_id in ancestor_ids - direct_parent_ids:
                ancestor = self.document_manager.get_blueprint(ancestor_id)
                if ancestor is None or ancestor.authoring_compile is None:
                    continue
                if semantic_reverted:
                    ancestor.authoring_compile.clear_stale_source(document.document_id)
                else:
                    ancestor.authoring_compile.mark_dependency_stale(document.document_id)
        elif change_kind == CHANGE_SEMANTIC:
            for ancestor_id in ancestor_ids:
                ancestor = self.document_manager.get_blueprint(ancestor_id)
                if ancestor is None or ancestor.authoring_compile is None:
                    continue
                if semantic_reverted:
                    ancestor.authoring_compile.clear_stale_source(document.document_id)
                else:
                    ancestor.authoring_compile.mark_dependency_stale(document.document_id)
        self._refresh_ancestor_definition_projections(document, overrides=overrides)
        for ancestor_id in ancestor_ids:
            ancestor = self.document_manager.get_blueprint(ancestor_id)
            if ancestor is not None:
                self._update_document_tab(ancestor)

    def _clear_inline_authoring_focus(self) -> None:
        self._inline_authoring_focus_document_id = ""
        self._inline_authoring_focus_address = None

    def _close_other_clean_transient_dependency_tabs(
        self, keep_path: Path
    ) -> None:
        """Keep dependency navigation preview-like instead of accumulating tabs.

        Dirty, pinned and currently active dependency documents are never closed.
        Direct File/Open promotes a dependency tab to persistent before this
        policy can affect it.
        """

        keep_key = normalize_document_path(keep_path)
        active_id = self.active_document.document_id if self.document_manager.documents else ""
        for document in list(self.document_manager.documents):
            if (
                document.document_id == active_id
                or document.project_path is None
                or document.session_persistence != "transient_dependency"
                or document.session_pinned
                or document.dirty
                or normalize_document_path(document.project_path) == keep_key
            ):
                continue
            self.close_document(document.document_id)

    def _ensure_inline_authoring_document(
        self,
        address: HierarchicalAuthoringAddress,
    ) -> BlueprintDocument | None:
        target_path = Path(str(address.definition_path or ""))
        document = self.document_manager.find_by_path(target_path)
        if document is not None:
            return document
        document = self.load_project(
            target_path,
            replace_active=False,
            activate=False,
            quiet=True,
        )
        if document is not None:
            document.session_persistence = "transient_dependency"
            self._update_document_tab(document)
        return document

    def _document_snapshot(self, document: BlueprintDocument) -> dict[str, Any]:
        return copy.deepcopy(document.project.to_dict())

    def _begin_document_edit(
        self,
        document: BlueprintDocument,
        label: str,
    ) -> dict[str, Any]:
        snapshot = self._document_snapshot(document)
        if document.history_restoring:
            return snapshot
        if document.undo_stack and document.undo_stack[-1][1] == snapshot:
            return snapshot
        if (
            label.startswith("内联移动子节点:")
            and document.undo_stack
            and document.undo_stack[-1][0] == label
        ):
            return snapshot
        document.undo_stack.append((str(label), snapshot))
        if len(document.undo_stack) > self.history_limit:
            document.undo_stack.pop(0)
        document.redo_stack.clear()
        return snapshot

    def _inline_history_document(self) -> BlueprintDocument | None:
        document_id = str(self._inline_authoring_focus_document_id or "")
        if not document_id:
            return None
        return self.document_manager.get_blueprint(document_id)

    def _sync_inline_authoring_position(
        self,
        address: HierarchicalAuthoringAddress,
        x: float,
        y: float,
    ) -> None:
        target_path = normalize_blueprint_path(address.definition_path)
        for document in self.document_manager.documents:
            canvas = document.canvas
            if canvas is None:
                continue
            if (
                document.project_path is not None
                and normalize_blueprint_path(document.project_path) == target_path
                and address.object_kind == "node"
            ):
                canvas.sync_project_node_position(address.object_id, x, y)
            canvas.sync_hierarchical_object_position(
                definition_path=address.definition_path,
                object_kind=address.object_kind,
                object_id=address.object_id,
                x=x,
                y=y,
            )

    def _show_inline_child_selection(
        self,
        document: BlueprintDocument,
        address: HierarchicalAuthoringAddress,
    ) -> None:
        canvas = self.active_document.canvas
        peer_ids = (
            canvas.shared_definition_instance_ids(address.instance_path)
            if canvas is not None and hasattr(canvas, "shared_definition_instance_ids")
            else [str(address.instance_path or "")]
        )
        peer_ids = [item for item in peer_ids if item]
        affected_count = max(1, len(peer_ids))
        definition_identity = str(
            address.definition_document_id
            or getattr(document.project.blueprint_interface, "definition_document_id", "")
            or document.document_id
        )
        common_lines = (
            "正在编辑共享子蓝图定义",
            f"definition_document_id: {definition_identity}",
            f"definition_path: {address.definition_path}",
            f"当前影响实例数: {affected_count}",
            f"affected_instances: {', '.join(peer_ids) if peer_ids else address.instance_path}",
            f"source_instance_path: {address.instance_path}",
        )
        node = next(
            (candidate for candidate in document.project.nodes if candidate.id == address.object_id),
            None,
        )
        if node is None:
            self.details.show_text(
                "共享子蓝图定义",
                "\n".join(
                    common_lines
                    + (
                        f"object: {address.object_kind}:{address.object_id}",
                        "嵌套实例投影仍为只读；联动高亮不产生第二选择或历史事实。",
                    )
                ),
            )
            return
        self.details.show_text(
            "共享子蓝图定义 · 内联子节点",
            "\n".join(
                common_lines
                + (
                    f"node_id: {node.id}",
                    f"spec: {node.spec}",
                    f"definition-owned position: ({node.position.x:.0f}, {node.position.y:.0f})",
                    "拖动节点会修改该 shared child BlueprintDocument 的正式位置，所有同定义实例投影同步。",
                    "拖动展开区标题栏只修改当前父实例的 inline_detail_offset，不改变子蓝图节点坐标。",
                    "Ctrl+Z / Ctrl+Y 会路由到该 child 文档的历史栈。",
                )
            ),
        )

    def _on_inline_child_object_selected(
        self,
        address: HierarchicalAuthoringAddress | None,
    ) -> None:
        started = self._active_canvas_performance_begin()
        self._active_canvas_performance_increment("typed_selection_dispatches")
        if address is None:
            self._clear_inline_authoring_focus()
            self.selected_node_id = ""
            self.selected_node_ids = []
            self.selected_edge_id = ""
            self.selected_edge_ids = []
            self.selected_instance_id = ""
            self.selected_instance_ids = []
            self.selected_group_id = ""
            self.selected_resource_id = ""
            self._refresh_unified_inspector_projection()
            self._complete_canvas_selection_interaction()
            self._active_canvas_performance_end("selection_dispatch", started)
            return
        document = self._ensure_inline_authoring_document(address)
        if document is None:
            self.status.showMessage(
                f"无法载入子蓝图定义：{address.definition_path}",
                7000,
            )
            self._complete_canvas_selection_interaction()
            self._active_canvas_performance_end("selection_dispatch", started)
            return
        self.selected_node_id = ""
        self.selected_node_ids = []
        self.selected_edge_id = ""
        self.selected_edge_ids = []
        self.selected_instance_id = ""
        self.selected_instance_ids = []
        self.selected_group_id = ""
        self.selected_resource_id = ""
        self._inline_authoring_focus_document_id = document.document_id
        self._inline_authoring_focus_address = address
        details_started = self._active_canvas_performance_begin()
        self._show_inline_child_selection(document, address)
        self._active_canvas_performance_end("details_refresh", details_started)
        self._refresh_unified_inspector_projection()
        peer_ids = self.active_document.canvas.shared_definition_instance_ids(
            address.instance_path
        ) if self.active_document.canvas is not None else []
        self.status.showMessage(
            f"正在编辑共享子蓝图定义：{document.display_name} / {address.object_id} "
            f"（影响 {max(1, len(peer_ids))} 个实例）",
            6000,
        )
        self._complete_canvas_selection_interaction()
        self._active_canvas_performance_end("selection_dispatch", started)

    def _on_inline_child_object_move_begin(
        self,
        address: HierarchicalAuthoringAddress,
    ) -> None:
        if not address.editable_in_revision_b:
            return
        document = self._ensure_inline_authoring_document(address)
        if document is None:
            return
        self._inline_authoring_focus_document_id = document.document_id
        self._inline_authoring_focus_address = address
        self._inline_authoring_move_document_id = document.document_id
        self._inline_authoring_move_address = address
        self._inline_authoring_move_changed = False
        self._inline_authoring_move_before_snapshot = self._begin_document_edit(
            document,
            f"内联移动子节点:{address.object_id}",
        )
        document.move_history_active = True

    def _on_inline_child_object_moved(
        self,
        address: HierarchicalAuthoringAddress,
        x: float,
        y: float,
    ) -> None:
        if not address.editable_in_revision_b:
            return
        document = self.document_manager.get_blueprint(
            self._inline_authoring_move_document_id
        ) or self._ensure_inline_authoring_document(address)
        if document is None:
            return
        node = next(
            (candidate for candidate in document.project.nodes if candidate.id == address.object_id),
            None,
        )
        if node is None:
            return
        node.position.x = float(x)
        node.position.y = float(y)
        document.dirty = True
        self._inline_authoring_move_changed = True
        self._sync_inline_authoring_position(address, float(x), float(y))
        self._update_document_tab(document)
        self._show_inline_child_selection(document, address)
        self.status.showMessage(
            f"子节点位置已更新：{document.display_name}/{address.object_id} "
            f"({x:.0f}, {y:.0f})",
            2500,
        )

    def _on_inline_child_object_move_end(
        self,
        address: HierarchicalAuthoringAddress,
    ) -> None:
        document = self.document_manager.get_blueprint(
            self._inline_authoring_move_document_id
        )
        before = self._inline_authoring_move_before_snapshot
        changed = bool(self._inline_authoring_move_changed)
        self._inline_authoring_move_document_id = ""
        self._inline_authoring_move_address = None
        self._inline_authoring_move_before_snapshot = None
        self._inline_authoring_move_changed = False
        if document is None:
            return
        document.move_history_active = False
        label = f"内联移动子节点:{address.object_id}"
        if not changed:
            if (
                before is not None
                and document.undo_stack
                and document.undo_stack[-1][0] == label
                and document.undo_stack[-1][1] == before
                and self._document_snapshot(document) == before
            ):
                document.undo_stack.pop()
            return
        if address.object_kind == "node":
            self._reconcile_group_membership_after_node_move(
                document.project,
                [address.object_id],
                canvas=document.canvas,
            )
        change_kind = document.refresh_authoring_revision()
        if change_kind != CHANGE_NONE:
            self._propagate_authoring_change(document, change_kind)
        self._update_document_tab(document)
        active = self.active_document
        if active.canvas is not None:
            active.canvas.select_hierarchical_object(address)
        self._show_inline_child_selection(document, address)

    def _on_inline_detail_offset_move_begin(self, instance_id: str) -> None:
        target = str(instance_id or "").strip()
        self._clear_inline_authoring_focus()
        document = self.active_document
        instance = next(
            (
                candidate
                for candidate in document.project.subblueprint_instances
                if str(candidate.instance_id) == target
            ),
            None,
        )
        if instance is None:
            return
        self._inline_detail_offset_move_document_id = document.document_id
        self._inline_detail_offset_move_instance_id = target
        self._inline_detail_offset_move_changed = False
        self._inline_detail_offset_move_before_snapshot = self._begin_document_edit(
            document,
            f"移动实例展开区:{target}",
        )
        document.move_history_active = True

    def _on_inline_detail_offset_moved(
        self,
        instance_id: str,
        x: float,
        y: float,
    ) -> None:
        target = str(instance_id or "").strip()
        document = self.document_manager.get_blueprint(
            self._inline_detail_offset_move_document_id
        ) or self.active_document
        if str(document.document_id) != str(self.active_document.document_id):
            return
        instance = next(
            (
                candidate
                for candidate in document.project.subblueprint_instances
                if str(candidate.instance_id) == target
            ),
            None,
        )
        if instance is None:
            return
        if (
            float(instance.inline_detail_offset.x) == float(x)
            and float(instance.inline_detail_offset.y) == float(y)
        ):
            return
        instance.inline_detail_offset.x = float(x)
        instance.inline_detail_offset.y = float(y)
        document.dirty = True
        self._inline_detail_offset_move_changed = True
        self._update_document_tab(document)
        self._update_window_title()
        self.status.showMessage(
            f"实例展开区位置已更新：{target} offset=({x:.0f}, {y:.0f})；child node.position 未改变",
            2500,
        )

    def _on_inline_detail_offset_move_end(self, instance_id: str) -> None:
        target = str(instance_id or self._inline_detail_offset_move_instance_id or "")
        document = self.document_manager.get_blueprint(
            self._inline_detail_offset_move_document_id
        )
        before = self._inline_detail_offset_move_before_snapshot
        changed = bool(self._inline_detail_offset_move_changed)
        self._inline_detail_offset_move_document_id = ""
        self._inline_detail_offset_move_instance_id = ""
        self._inline_detail_offset_move_before_snapshot = None
        self._inline_detail_offset_move_changed = False
        if document is None:
            return
        document.move_history_active = False
        label = f"移动实例展开区:{target}"
        if not changed:
            if (
                before is not None
                and document.undo_stack
                and document.undo_stack[-1][0] == label
                and document.undo_stack[-1][1] == before
                and self._document_snapshot(document) == before
            ):
                document.undo_stack.pop()
            return
        change_kind = document.refresh_authoring_revision()
        if change_kind != CHANGE_NONE:
            self._propagate_authoring_change(document, change_kind)
        self._update_document_tab(document)
        self._update_window_title()
        focus_address = self._inline_authoring_focus_address
        if focus_address is not None:
            child_document = self._inline_history_document()
            if child_document is not None:
                self._show_inline_child_selection(child_document, focus_address)

    def _restore_nonactive_document_snapshot(
        self,
        document: BlueprintDocument,
        snapshot: dict[str, Any],
        message: str,
    ) -> None:
        document.history_restoring = True
        focus_address = self._inline_authoring_focus_address
        try:
            document.project = BlueprintV2Project.from_dict(copy.deepcopy(snapshot))
            change_kind = document.refresh_authoring_revision()
            document.dirty = document.has_unsaved_authoring_change
            if document.canvas is not None:
                view_state = document.canvas.export_view_state()
                document.canvas.set_project(
                    document.project,
                    document.project_path,
                    self.registry,
                    fit_view=False,
                    definition_overrides=self._open_definition_overrides(),
                )
                document.canvas.restore_view_state(view_state)
            if change_kind != CHANGE_NONE:
                self._propagate_authoring_change(document, change_kind)
            self._update_document_tab(document)
            if focus_address is not None and self.active_document.canvas is not None:
                self.active_document.canvas.select_hierarchical_object(focus_address)
                self._show_inline_child_selection(document, focus_address)
            self.status.showMessage(message, 6000)
        finally:
            document.history_restoring = False

    def _clear_current_selection_state(self) -> None:
        self.selected_node_id = ""
        self.selected_instance_id = ""
        self.selected_edge_id = ""
        self.selected_node_ids = []
        self.selected_instance_ids = []
        self.selected_edge_ids = []
        self.selected_group_id = ""
        self.selected_resource_id = ""

    def _install_blueprint_change_bars(self) -> None:
        self._blueprint_patch_store = BlueprintPatchProposalStore(
            default_resident_state_dir(cwd=Path(__file__).resolve().parents[2])
        )
        self._blueprint_patch_signature = None
        self._pending_blueprint_patches = []
        self._active_blueprint_patch = None
        center = self.final_workbench_shell.center_region
        self.blueprint_patch_bar = BlueprintChangeBar(center, "BlueprintPatchReviewBar", (
            ("查看差异…", self._view_blueprint_patch),
            ("应用到当前画布", self._apply_blueprint_patch),
            ("拒绝", self._reject_blueprint_patch),
        ))
        self.blueprint_disk_bar = BlueprintChangeBar(center, "BlueprintDiskChangeBar", (
            ("重新加载", self.reload_project), ("忽略", self._ignore_external_blueprint_change),
        ))
        center.layout().insertWidget(0, self.blueprint_patch_bar)
        center.layout().insertWidget(1, self.blueprint_disk_bar)
        self.installEventFilter(self)
        self._blueprint_patch_timer = QTimer(self)
        self._blueprint_patch_timer.setInterval(1500)
        self._blueprint_patch_timer.timeout.connect(self._check_external_blueprint_changes)
        self._blueprint_patch_timer.start()

    def _blueprint_sync_run_active(self) -> bool:
        binding = self._runtime_document_binding
        return self._runtime_worker_is_running() or (binding is not None and binding.active)

    def _check_external_blueprint_changes(self, *, check_disk: bool = False, refresh: bool = False) -> None:
        if not self.document_manager.active_document_id or self._blueprint_sync_run_active():
            return
        document = self.active_document
        path = document.project_path.resolve() if document.project_path else None
        if check_disk and path is not None and document.last_disk_sha256:
            disk_sha = self._disk_blueprint_sha256(path)
            document.external_disk_sha256 = disk_sha if disk_sha != document.last_disk_sha256 else ""

        try:
            signature = self._blueprint_patch_store.directory.stat().st_mtime_ns
        except FileNotFoundError:
            signature = None
        changed = signature != self._blueprint_patch_signature
        if not (changed or check_disk or refresh):
            return
        if changed:
            self._pending_blueprint_patches = self._blueprint_patch_store.list_pending()
            self._blueprint_patch_signature = signature
            for record in self._pending_blueprint_patches:
                proposal_id = record["proposal_id"]
                if proposal_id not in self._companion_seen_patch_ids:
                    self._companion_seen_patch_ids.add(proposal_id)
                    self._publish_companion_event(
                        "patch_received",
                        {"blueprint_name": Path(record["blueprint_path"]).name.removesuffix(".blueprint_v2.json"),
                         "proposal_id": proposal_id},
                    )
        if changed or check_disk:
            other_paths = {doc.project_path.resolve() for doc in self.document_manager.documents
                           if doc is not document and doc.project_path}
            if any(Path(record["blueprint_path"]) in other_paths for record in self._pending_blueprint_patches):
                self.status.showMessage("其他蓝图标签有外部提案待审阅", 6000)
        document_patches = [
            record for record in self._pending_blueprint_patches if Path(record["blueprint_path"]) == path
        ]
        self._active_blueprint_patch = next(iter(document_patches), None)
        if self._active_blueprint_patch is not None:
            proposal = self._active_blueprint_patch
            summary = " · ".join(proposal["diff"]["summary_lines"])
            self.blueprint_patch_bar.label.setText(
                f'{proposal["title"] or "外部蓝图提案"} · 来源 {proposal["source"]} · {summary}'
            )
        self.blueprint_patch_bar.setVisible(self._active_blueprint_patch is not None)
        document.canvas.set_group_pending_patches(document_patches)
        self.details.set_group_pending_patch_counts(document.canvas.group_pending_patch_counts)
        if hasattr(self, "task_spatial_workspace"):
            self.task_spatial_workspace.set_stage_pending(document_patches)
        self._render_blueprint_disk_change()

    @staticmethod
    def _disk_blueprint_sha256(path: Path) -> str:
        try:
            return canonical_blueprint_sha256(load_blueprint_v2(path))
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    def _render_blueprint_disk_change(self) -> None:
        document = self.active_document
        changed = document.external_disk_sha256 and document.external_disk_sha256 != document.ignored_disk_sha256
        self.blueprint_disk_bar.label.setText(
            "磁盘蓝图已在外部更新，但当前画布有未保存编辑" if document.dirty else "磁盘蓝图已在外部更新"
        )
        self.blueprint_disk_bar.setVisible(bool(changed))

    def _ignore_external_blueprint_change(self) -> None:
        self.active_document.ignored_disk_sha256 = self.active_document.external_disk_sha256
        self._render_blueprint_disk_change()

    def _view_blueprint_patch(self) -> None:
        if self._active_blueprint_patch is not None:
            show_blueprint_patch_diff(self, self._active_blueprint_patch)

    def _review_new_blueprint_proposals(self) -> None:
        records = [record for record in self._blueprint_patch_store.list_pending()
                   if record.get("proposal_kind") == "new_blueprint"]
        if not records:
            self.status.showMessage("暂无待审的新蓝图", 5000)
            return
        choices = [f'{number}. {record["title"] or Path(record["blueprint_path"]).name}'
                   for number, record in enumerate(records, 1)]
        selected, ok = QInputDialog.getItem(self, "外部新蓝图提案", "选择提案", choices, editable=False)
        if ok:
            proposal = records[choices.index(selected)]
            show_blueprint_patch_diff(
                self, proposal, apply=lambda: self._apply_blueprint_patch(proposal=proposal),
                reject=lambda: self._reject_blueprint_patch(proposal=proposal),
            )

    def _resolve_blueprint_patch(self, proposal, status) -> bool:
        try:
            self._blueprint_patch_store.mark_status(
                proposal["proposal_id"], status, reviewed_path=proposal["blueprint_path"],
            )
        except (OSError, ValueError) as exc:
            self.status.showMessage(f"无法更新提案状态 · {exc}", 8000)
            return False
        self._pending_blueprint_patches = [
            row for row in self._pending_blueprint_patches if row["proposal_id"] != proposal["proposal_id"]
        ]
        return True

    def _reject_blueprint_patch(self, *, proposal=None) -> bool:
        proposal = proposal or self._active_blueprint_patch
        if proposal is not None and self._resolve_blueprint_patch(proposal, "rejected"):
            self._active_blueprint_patch = None
            self.blueprint_patch_bar.hide()
            self._check_external_blueprint_changes(refresh=True)
            self.status.showMessage("已拒绝外部蓝图提案", 5000)
            return True
        return False

    def _apply_blueprint_patch(self, *, proposal=None) -> bool:
        if self._blueprint_sync_run_active():
            self.status.showMessage("运行中不可热改蓝图，请先停止运行", 8000)
            return False
        proposal = proposal or self._active_blueprint_patch
        if proposal is not None and proposal.get("proposal_kind") == "new_blueprint":
            if not self._resolve_blueprint_patch(proposal, "applied"):
                return False
            self.load_project(Path(proposal["blueprint_path"]))
            self._check_external_blueprint_changes(refresh=True)
            return True
        document = self.active_document
        path = document.project_path
        if proposal is None or path is None or path.resolve() != Path(proposal["blueprint_path"]):
            return False
        base_sha = proposal["base_sha256"]
        if canonical_blueprint_sha256(document.project) != base_sha:
            self.status.showMessage("外部提案与当前画布版本冲突。可拒绝提案，或保存后重新发起。", 8000)
            return False
        if self._disk_blueprint_sha256(path) != base_sha:
            self._check_external_blueprint_changes(check_disk=True)
            self.status.showMessage("外部提案与磁盘版本冲突，尚未应用", 8000)
            return False
        if proposal.get("proposal_kind") == "outline_stage_fill":
            preview = preview_outline_stage_fill_patch(
                document.project, proposal["scope_stage_id"], proposal["fill_payload"],
                source_path=path, registry=self.registry,
            )
        else:
            preview = preview_blueprint_patch(
                document.project, proposal["operations"], source_path=path, registry=self.registry,
                scope_group_id=proposal.get("scope_group_id"),
            )
        if not preview["ok"]:
            errors = "\n".join(f'{item["code"]} · {item["message"]}' for item in preview["issues"])
            QMessageBox.warning(self, "外部提案校验失败", errors)
            return False
        if (preview["candidate_sha256"] != proposal["candidate_sha256"] or
                preview.get("scope_group_id") != proposal.get("scope_group_id")):
            self.status.showMessage("外部提案内容与候选指纹不一致，尚未应用", 8000)
            return False
        if not self._resolve_blueprint_patch(proposal, "applied"):
            return False
        self._clear_inline_authoring_focus()
        self._begin_edit(f'应用外部修改:{proposal["title"]}')
        document.project = preview["candidate"]
        self._mark_dirty()
        self._refresh_project_views("已应用外部提案，Ctrl+Z 撤销，Ctrl+S 保存到原文件")
        self._check_external_blueprint_changes(refresh=True)
        return True

    def _canvas_group_context(self, group_id: str) -> dict:
        return build_stage_context_packet(self.project, self.project_path, group_id=group_id, registry=self.registry)

    def _export_canvas_group_context(self, group_id: str) -> None:
        from .dialogs.stage_ai_dialog import show_stage_context

        show_stage_context(self, self._canvas_group_context(group_id))

    def _open_canvas_group_ai(self, group_id: str) -> None:
        self._open_stage_ai(self._canvas_group_context(group_id))

    def _review_stage_patches(self, group_id: str) -> None:
        if self.project_path is None:
            return
        records = self._blueprint_patch_store.list_pending(self.project_path, scope_group_id=group_id)
        if not records:
            self._check_external_blueprint_changes(refresh=True)
            return
        proposal = records[0]
        if len(records) > 1:
            choices = [f'{index}. {row["title"] or "阶段提案"} · {row["source"]}'
                       for index, row in enumerate(records, 1)]
            selected, ok = QInputDialog.getItem(self, "当前阶段待审补丁", "选择提案", choices, editable=False)
            if not ok:
                return
            proposal = records[choices.index(selected)]
        dialog = show_blueprint_patch_diff(
            self, proposal, apply=lambda: self._apply_blueprint_patch(proposal=proposal),
            reject=lambda: self._reject_blueprint_patch(proposal=proposal),
        )
        dialog.finished.connect(self._focus_after_stage_patch_review)

    def _focus_after_stage_patch_review(self) -> None:
        self.activateWindow()
        view = (self.task_spatial_workspace.stage_workbench.view
                if self.final_workbench_shell.is_spatial_task_workspace_visible() else self.canvas)
        view.setFocus(Qt.OtherFocusReason)

    def _open_stage_ai(self, packet: dict) -> None:
        from .dialogs.stage_ai_dialog import StageAIDialog, create_stage_provider_host

        aligned = (not self.active_document.dirty and self.project_path is not None and
                   self._disk_blueprint_sha256(self.project_path) == packet["base_sha256"])
        dialog = StageAIDialog(self, packet, aligned, self._blueprint_patch_store, self.registry,
                               host_factory=create_stage_provider_host)
        dialog.proposal_queued.connect(lambda: self._check_external_blueprint_changes(refresh=True))
        dialog.show()

    def _set_current_project(
        self,
        project: BlueprintV2Project,
        *,
        project_path: Path | None = None,
        dirty: bool = False,
        message: str = "已载入项目",
    ) -> None:
        """Replace the active document payload without replacing its tab/canvas."""
        document = self.active_document
        document.project = project
        document.project_path = Path(project_path) if project_path is not None else None
        document.dirty = bool(dirty)
        document.last_disk_sha256 = canonical_blueprint_sha256(project) if project_path and not dirty else ""
        document.external_disk_sha256 = document.ignored_disk_sha256 = ""
        document.authoring_compile = BlueprintAuthoringCompileState.create(
            project,
            saved=document.project_path is not None and not document.dirty,
        )
        document.clear_selection()
        document.reset_history()
        document.view_state = CanvasViewState()
        self._refresh_project_views(message)

    def _create_document(
        self,
        project: BlueprintV2Project,
        *,
        project_path: Path | None = None,
        dirty: bool = False,
        message: str,
        activate: bool = True,
        fit_view: bool = True,
    ) -> BlueprintDocument:
        # Capture the currently active canvas before DocumentManager changes its
        # active identity.  A newly opened child document otherwise becomes the
        # manager's active document before the workspace tab-change callback can
        # snapshot the parent selection/camera state.
        if activate:
            self._capture_active_document_view_state()
        existing = self.document_manager.find_by_path(project_path) if project_path is not None else None
        if existing is not None:
            if activate:
                self.document_workspace.activate_document(existing.document_id)
            self.status.showMessage(f"蓝图已打开，已定位现有标签：{existing.display_name}", 6000)
            return existing
        document = self.document_manager.add_document(
            project, project_path=project_path, dirty=dirty, activate=activate
        )
        if project_path and not dirty:
            document.last_disk_sha256 = canonical_blueprint_sha256(project)
        self._attach_document_canvas(document, activate=activate, fit_view=fit_view)
        self._rebuild_open_blueprint_dependency_index()
        self._update_document_tab(document)
        if activate:
            self._refresh_project_views(message, rebuild_canvas=False)
            self._check_external_blueprint_changes(check_disk=True)
        return document

    def new_blank_project(self) -> None:
        self._create_document(
            make_blank_project(),
            project_path=None,
            dirty=False,
            message="已新建空白蓝图标签",
        )

    def new_minimal_demo_project(self) -> None:
        self._create_document(
            make_minimal_demo_project(),
            project_path=None,
            dirty=False,
            message="已新建最小示例蓝图标签",
        )

    def _load_initial_project(self, project_path: Optional[str]) -> None:
        if project_path:
            self.load_project(Path(project_path), replace_active=True)
            return
        restored = self._restore_document_workspace_session()
        if not restored:
            self._refresh_project_views("已创建默认空白蓝图")

    def load_project(
        self,
        path: Path,
        *,
        replace_active: bool = False,
        activate: bool = True,
        quiet: bool = False,
        fit_view: bool = True,
    ) -> BlueprintDocument | None:
        resolved_path = Path(path)
        existing = self.document_manager.find_by_path(resolved_path)
        if existing is not None:
            if activate:
                self.document_workspace.activate_document(existing.document_id)
            if not quiet:
                existing.session_persistence = "persistent"
                existing.session_pinned = True
                self._update_document_tab(existing)
                self.status.showMessage(f"蓝图已打开：{resolved_path}", 6000)
            return existing
        try:
            project = load_blueprint_v2(resolved_path)
        except Exception as exc:
            if not quiet:
                QMessageBox.critical(self, "打开失败", f"无法打开 blueprint_v2 项目：\n{resolved_path}\n\n{exc}")
            return None
        if replace_active:
            self._set_current_project(
                project,
                project_path=resolved_path,
                dirty=False,
                message=f"已载入：{resolved_path}",
            )
            return self.active_document
        return self._create_document(
            project,
            fit_view=fit_view,
            project_path=resolved_path,
            dirty=False,
            message=f"已载入：{resolved_path}",
            activate=activate,
        )

    def _canonical_interface_endpoint(
        self, node_id: str, port_id: str, direction: str
    ):
        return next(
            (
                item
                for item in enumerate_internal_interface_endpoints(
                    self.project, self.registry, direction=str(direction or "")
                )
                if item.node_id == str(node_id or "")
                and item.internal_port_id == str(port_id or "")
            ),
            None,
        )

    def _publish_canonical_interface_endpoint(
        self, node_id: str, port_id: str, direction: str
    ) -> None:
        endpoint = self._canonical_interface_endpoint(node_id, port_id, direction)
        if endpoint is None:
            QMessageBox.warning(
                self,
                "公开 Canonical 端口失败",
                f"内部端口不存在或不可公开：{node_id}.{port_id}",
            )
            return
        definition = (
            copy.deepcopy(self.project.blueprint_interface)
            if self.project.blueprint_interface is not None
            else make_empty_canonical_interface(self.project)
        )
        base = re.sub(r"[^A-Za-z0-9._:-]+", "_", f"{node_id}_{port_id}").strip("_")
        base = base or ("input_port" if direction == "input" else "output_port")
        existing = {str(item.interface_port_id).casefold() for item in definition.ports}
        candidate = base
        suffix = 2
        while candidate.casefold() in existing:
            candidate = f"{base}_{suffix}"
            suffix += 1
        interface_port_id, ok = QInputDialog.getText(
            self,
            "公开 Canonical Input" if direction == "input" else "公开 Canonical Output",
            (
                f"内部端口：{endpoint.display_label}\n"
                f"{'该端口允许多个父级连接。' if endpoint.multiple else ''}\n"
                "请输入稳定的接口 ID："
            ),
            text=candidate,
        )
        if not ok:
            return
        label = f"公开 Canonical 端口:{node_id}.{port_id}"
        before = self._project_snapshot()
        self._begin_edit(label)
        try:
            updated = publish_internal_endpoint(
                definition,
                endpoint,
                interface_port_id=str(interface_port_id or "").strip(),
                display_name=endpoint.port_label,
            )
            applied = apply_canonical_interface_definition(
                self.project, updated, self.registry
            )
        except ValueError as exc:
            self._discard_noop_history_entry(label, before)
            QMessageBox.warning(self, "公开 Canonical 端口失败", str(exc))
            return
        multiplicity = "（multiple）" if endpoint.multiple else ""
        self._mark_dirty(
            f"已公开 {direction}：{applied.ports[-1].interface_port_id}{multiplicity}；保存后父实例需显式 repin"
        )
        self._refresh_project_views("已更新当前蓝图 Canonical Inputs / Outputs")

    def _bind_canonical_interface_endpoint(
        self, interface_port_id: str, node_id: str, port_id: str, direction: str
    ) -> None:
        definition = self.project.blueprint_interface
        if definition is None:
            QMessageBox.warning(self, "Canonical 绑定失败", "当前蓝图尚未声明 Canonical Interface。")
            return
        endpoint = self._canonical_interface_endpoint(node_id, port_id, direction)
        if endpoint is None:
            QMessageBox.warning(
                self, "Canonical 绑定失败", f"内部端口不存在或不可绑定：{node_id}.{port_id}"
            )
            return
        label = f"绑定 Canonical 端口:{interface_port_id}"
        before = self._project_snapshot()
        self._begin_edit(label)
        try:
            updated = bind_interface_port_to_internal_endpoint(
                definition, endpoint, interface_port_id=interface_port_id
            )
            apply_canonical_interface_definition(self.project, updated, self.registry)
        except ValueError as exc:
            self._discard_noop_history_entry(label, before)
            QMessageBox.warning(self, "Canonical 绑定失败", str(exc))
            return
        self._mark_dirty(
            f"已绑定 {interface_port_id} → {node_id}.{port_id}；保存后父实例需显式 repin"
        )
        self._refresh_project_views("已更新 Canonical endpoint 精确绑定")

    def manage_project_capabilities(self) -> None:
        """Edit exact ProjectCapability Export/Import records in normal Qt."""
        dialog = ProjectCapabilityManagerDialog(
            copy.deepcopy(self.project),
            self.registry,
            project_path=self.project_path,
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            exports, imports = dialog.result_capabilities()
        except ValueError as exc:
            QMessageBox.warning(self, "项目能力设置无效", str(exc))
            return
        self._begin_edit("管理项目能力导出 / 导入")
        self.project.project_capability_exports = copy.deepcopy(exports)
        self.project.project_capability_imports = copy.deepcopy(imports)
        self._mark_dirty(
            f"已更新项目能力：导出 {len(exports)} / 导入 {len(imports)}"
        )
        self._refresh_project_views("已更新 ProjectCapability Export / Import")

    def manage_subblueprint_interface(self) -> None:
        """Edit the canonical child boundary, not the legacy call interface.

        V4.314-C keeps this as a single-document authoring transaction.  Parent
        instances remain pinned to their old saved interface until the user
        saves the child and explicitly repins each parent instance.
        """

        dialog = CanonicalBlueprintInterfaceManagerDialog(
            copy.deepcopy(self.project),
            self.registry,
            self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            definition = dialog.result_definition()
        except ValueError as exc:
            QMessageBox.warning(self, "Canonical interface 设置无效", str(exc))
            return
        self._begin_edit("管理 Canonical Inputs / Outputs")
        try:
            applied = apply_canonical_interface_definition(
                self.project, definition, self.registry
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Canonical interface 设置无效", str(exc))
            return
        inputs = sum(1 for item in applied.ports if item.direction == "input")
        outputs = sum(1 for item in applied.ports if item.direction == "output")
        self._mark_dirty(
            f"已更新 Canonical gateway：Inputs {inputs} / Outputs {outputs}；保存后父实例需显式 repin"
        )
        self._refresh_project_views("已更新当前蓝图 Canonical Inputs / Outputs")

    def _subblueprint_call_usage(self) -> dict[str, int]:
        return collect_subblueprint_call_usage(self.project)

    def manage_subblueprint_references(self) -> None:
        if self.project_path is None:
            QMessageBox.information(
                self,
                "请先保存父蓝图",
                "子蓝图引用必须使用相对路径。请先保存当前父蓝图。",
            )
            return
        old_references = copy.deepcopy(self.project.subblueprints)
        old_ids = {ref.id for ref in old_references}
        usage = self._subblueprint_call_usage()
        dialog = SubBlueprintReferenceManagerDialog(
            old_references,
            parent_project_path=self.project_path,
            call_usage=usage,
            registry=self.registry,
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            references = dialog.result_references()
            rename_map = dialog.reference_renames()
        except ValueError as exc:
            QMessageBox.warning(self, "引用设置无效", str(exc))
            return
        new_ids = {ref.id for ref in references}
        removed = sorted(old_ids - set(rename_map) - new_ids)
        used_removed = {ref_id: usage.get(ref_id, 0) for ref_id in removed if usage.get(ref_id, 0)}
        if used_removed:
            detail = "\n".join(f"{ref_id}: {count} 个调用节点" for ref_id, count in used_removed.items())
            reply = QMessageBox.question(
                self,
                "引用仍被调用",
                "以下引用仍被调用，删除后相关调用节点会进入明确的未解析状态：\n"
                f"{detail}\n\n仍要应用吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
        self._begin_edit("管理子蓝图引用")
        self.project.subblueprints = references
        migrated = migrate_subblueprint_reference_ids(self.project, rename_map)
        self._mark_dirty(
            f"已更新子蓝图引用：{len(references)} 个；迁移调用节点 {migrated} 个"
        )
        self._refresh_project_views("已更新子蓝图引用")

    def edit_subblueprint_call_bindings(self, node_id: str, reference_override: str = "") -> None:
        node = self._find_node(str(node_id or ""))
        if node is None or node.spec != SUBBLUEPRINT_CALL_SPEC:
            self.status.showMessage("请选择一个“调用子蓝图”节点。", 5000)
            return
        reference_id = str(reference_override or node.params.get("reference_id", "") or "").strip()
        if not reference_id:
            QMessageBox.information(self, "尚未绑定引用", "请先为调用节点选择一个子蓝图引用。")
            return
        ref = next((item for item in self.project.subblueprints if item.id == reference_id), None)
        if ref is None:
            QMessageBox.warning(self, "引用不存在", f"找不到子蓝图引用：{reference_id}")
            return
        if not ref.enabled:
            QMessageBox.warning(self, "引用已禁用", f"子蓝图引用已禁用：{reference_id}")
            return
        if self.project_path is None:
            QMessageBox.information(self, "请先保存父蓝图", "可视化绑定需要解析项目相对子蓝图路径。")
            return
        child_path = (self.project_path.parent / ref.path).resolve(strict=False)
        try:
            child_project = load_blueprint_v2(child_path)
            validate_blueprint_authoring_document(child_project, self.registry, source_path=child_path).require_ok()
        except Exception as exc:
            QMessageBox.critical(self, "无法加载子蓝图接口", f"{child_path}\n\n{exc}")
            return
        dialog = SubBlueprintBindingDialog(
            child_project,
            input_bindings=node.params.get("input_bindings", {}),
            output_bindings=node.params.get("output_bindings", {}),
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            input_bindings, output_bindings = dialog.result_bindings()
        except ValueError as exc:
            QMessageBox.warning(self, "绑定设置无效", str(exc))
            return
        self._begin_edit(f"编辑子蓝图绑定:{node.id}")
        node.params["reference_id"] = reference_id
        node.params["input_bindings"] = input_bindings
        node.params["output_bindings"] = output_bindings
        self._mark_dirty(
            f"已更新调用绑定：{node.id}，输入 {len(input_bindings)} / 输出 {len(output_bindings)}"
        )
        self._refresh_project_views(f"已更新调用节点绑定：{node.id}")
        self.canvas.select_node(node.id, center=False)

    def _suggest_subblueprint_reference_id(self, child_path: Path) -> str:
        name = strip_blueprint_json_suffix(child_path.name)
        base = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_").lower() or "child_blueprint"
        if base[0].isdigit():
            base = f"child_{base}"
        existing = {ref.id.casefold() for ref in self.project.subblueprints}
        candidate = base
        index = 2
        while candidate.casefold() in existing:
            candidate = f"{base}_{index}"
            index += 1
        return candidate

    def add_subblueprint_reference_dialog(self) -> None:
        if self.project_path is None:
            QMessageBox.information(
                self,
                "请先保存父蓝图",
                "子蓝图引用必须使用相对路径。请先保存当前父蓝图，再添加引用。",
            )
            return
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "选择子蓝图",
            str(self.project_path.parent),
            "Blueprint v2 (*.blueprint_v2.json *.json);;所有文件 (*)",
        )
        if not selected:
            return
        child_path = Path(selected).resolve(strict=False)
        parent_path = self.project_path.resolve(strict=False)
        if child_path == parent_path:
            QMessageBox.warning(self, "不能引用自身", "当前蓝图不能把自己声明为子蓝图。")
            return
        try:
            child = load_blueprint_v2(child_path)
            validation = validate_blueprint_definition_document(
                child, self.registry, source_path=child_path
            )
            validation.require_ok()
        except Exception as exc:
            QMessageBox.critical(self, "子蓝图无效", f"无法加载或验证子蓝图：\n{child_path}\n\n{exc}")
            return
        try:
            relative_path = os.path.relpath(child_path, parent_path.parent).replace("\\", "/")
        except ValueError:
            QMessageBox.warning(
                self,
                "无法建立可移植引用",
                "父蓝图与子蓝图不在同一个磁盘卷，无法生成项目相对路径。",
            )
            return
        suggested_id = self._suggest_subblueprint_reference_id(child_path)
        reference_id, ok = QInputDialog.getText(
            self,
            "子蓝图引用 ID",
            "稳定引用 ID（ASCII 字母、数字、下划线）：",
            text=suggested_id,
        )
        if not ok:
            return
        reference_id = str(reference_id or "").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", reference_id):
            QMessageBox.warning(self, "引用 ID 无效", "引用 ID 必须以字母或下划线开头，只包含 ASCII 字母、数字和下划线。")
            return
        if any(ref.id.casefold() == reference_id.casefold() for ref in self.project.subblueprints):
            QMessageBox.warning(self, "引用 ID 重复", f"当前蓝图已经存在引用 ID：{reference_id}")
            return
        alias, ok = QInputDialog.getText(
            self,
            "子蓝图显示名称",
            "显示名称（可留空）：",
            text=child.name,
        )
        if not ok:
            return
        self._begin_edit("添加子蓝图引用")
        self.project.subblueprints.append(
            BlueprintV2SubBlueprintRef(
                id=reference_id,
                path=relative_path,
                alias=str(alias or "").strip(),
                enabled=True,
                note="V4.34.6.2.1 UI reference",
            )
        )
        self._mark_dirty(f"已添加子蓝图引用：{reference_id} -> {relative_path}")
        self._refresh_project_views(
            f"已添加子蓝图引用：{reference_id}", rebuild_canvas=False
        )

    def create_visual_target_click_module_dialog(self) -> None:
        """Create one expandable visual-control module through canonical authoring facts."""

        if self.project_path is None:
            QMessageBox.information(
                self,
                "请先保存父蓝图",
                "组合模块需要保存为项目相对子蓝图。请先保存当前父蓝图。",
            )
            return
        dialog = VisualTargetClickModuleDialog(
            window_service=self.window_service,
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        scene_pos = self.canvas.suggest_new_node_position(center_node=True)
        try:
            result = create_visual_target_click_module(
                self.project,
                parent_path=self.project_path,
                registry=self.registry,
                request=dialog.request(),
                position=Position(float(scene_pos.x()), float(scene_pos.y())),
            )
        except Exception as exc:
            QMessageBox.warning(self, "无法创建视觉目标点击模块", str(exc))
            return

        plan = result.parent_plan
        self._begin_edit(f"创建视觉目标点击模块:{plan.instance.instance_id}")
        try:
            instance = apply_canonical_parent_instance_creation(self.project, plan)
        except Exception as exc:
            try:
                result.child_path.unlink(missing_ok=True)
            except Exception:
                pass
            QMessageBox.critical(self, "模块提交失败", str(exc))
            return
        self._mark_dirty(
            f"已创建组合模块：{instance.instance_id}；定义文件 {result.child_path.name}。"
            "请连接开始/完成端口；双击实例可展开内部正式节点与资源。"
        )
        self._refresh_project_views(f"已创建视觉目标点击模块：{instance.instance_id}")
        self.canvas.select_instance(instance.instance_id)
        self.selected_instance_id = instance.instance_id
        self.selected_instance_ids = [instance.instance_id]
        self.selected_node_id = ""
        self.selected_node_ids = []
        self.selected_edge_id = ""
        self.selected_edge_ids = []
        self._on_canvas_instance_selected(instance)

    def _current_document_battle_report(self, document=None):
        target = document or self.active_document
        revision = BlueprintAuthoringRevision.capture(target.project).presentation_fingerprint
        binding = getattr(self, "_battle_document_binding", None)
        if (
            binding
            and binding.document_id == target.document_id
            and binding.authoring_fingerprint == revision
            and binding.definition_fingerprints == self._debug_definition_fingerprints(target)
        ):
            return self.runtime_debug.current_battle_report(binding.run_id)
        return None

    def _ensure_active_document_saved_for_task_workspace(self) -> bool:
        if self.project_path is not None:
            return True
        if not self._save_document(self.active_document):
            return False
        self._refresh_task_spatial_workspace(auto_fit=False)
        return self.project_path is not None

    def _commit_spatial_task_candidate(self, candidate) -> Any:
        if not self._allow_destructive_edit("活体任务空间"):
            raise ValueError("当前处于运行或只读状态，无法修改蓝图。")
        self._begin_edit("编辑任务空间")
        self.project = candidate
        self._mark_dirty("已通过任务空间应用修改。请保存蓝图。")
        self._refresh_project_views("已通过任务空间应用修改")
        return self.project

    def _refresh_task_spatial_workspace(self, *, auto_fit: bool = False) -> None:
        workspace = getattr(self, "task_spatial_workspace", None)
        if workspace is None:
            return
        document = self.active_document
        battle = self._current_document_battle_report(document)
        running = self._runtime_worker_is_running()
        binding = getattr(self, "_runtime_document_binding", None)
        live_for_doc = bool(running and binding is not None and binding.document_id == document.document_id)
        runtime_live = {
            "running": live_for_doc,
            "state": "running" if live_for_doc else "idle",
            "run_id": str(getattr(self, "_runtime_worker_run_id", "") or "") if live_for_doc else "",
            "current_node": "",
        }
        workspace.refresh_from_document(
            self.project,
            self.registry,
            self.project_path,
            battle_report=battle,
            runtime_live=runtime_live,
            auto_fit=auto_fit,
        )
        shell = getattr(self, "final_workbench_shell", None)
        if shell is not None:
            if (
                self._spatial_return_document_id
                and self._spatial_return_document_id == document.document_id
                and not shell.is_spatial_task_workspace_visible()
            ):
                self._spatial_return_document_id = ""
                shell.set_workspace_view_mode("spatial")
                shell.set_spatial_return_visible(False)
                return
            show_return = bool(
                self._spatial_return_document_id
                and self._spatial_return_document_id != document.document_id
                and self.document_manager.get(self._spatial_return_document_id) is not None
                and not shell.is_spatial_task_workspace_visible()
            )
            shell.set_spatial_return_visible(show_return)

    def _set_workbench_view_mode(self, mode: str) -> None:
        if mode == "spatial":
            self.enter_task_spatial_workspace()
        else:
            self.enter_node_canvas_workspace()

    def toggle_task_spatial_workspace(self) -> None:
        if self.final_workbench_shell.is_spatial_task_workspace_visible():
            self.enter_node_canvas_workspace()
        else:
            self.enter_task_spatial_workspace()

    def enter_task_spatial_workspace(self) -> None:
        self._spatial_return_document_id = ""
        self.final_workbench_shell.set_workspace_view_mode("spatial")
        self._refresh_task_spatial_workspace(auto_fit=True)
        self.final_workbench_shell.set_spatial_return_visible(False)

    def enter_node_canvas_workspace(self) -> None:
        self.final_workbench_shell.set_workspace_view_mode("canvas")
        self._refresh_task_spatial_workspace(auto_fit=False)

    def _locate_node_from_task_spatial_workspace(self, node_id: str) -> None:
        self._spatial_return_document_id = self.active_document.document_id
        self.enter_node_canvas_workspace()
        if node_id:
            self.canvas.select_node(node_id)

    def _locate_group_from_task_spatial_workspace(self, group_id: str) -> None:
        self.enter_node_canvas_workspace()
        self.canvas.select_group(group_id)

    def _open_subblueprint_from_task_spatial_workspace(self, instance_id: str) -> None:
        parent_doc_id = self.active_document.document_id
        self.final_workbench_shell.set_workspace_view_mode("canvas")
        self.open_subblueprint_from_instance(instance_id)
        if self.active_document.document_id != parent_doc_id:
            self._spatial_return_document_id = parent_doc_id
            self.final_workbench_shell.set_spatial_return_visible(True)

    def return_to_task_spatial_workspace(self) -> None:
        target_id = self._spatial_return_document_id
        if target_id and self.document_manager.get(target_id) is not None:
            if self.active_document.document_id != target_id:
                if not self.document_workspace.activate_document(target_id):
                    self._activate_document_from_workspace(target_id)
        self.enter_task_spatial_workspace()

    def edit_task_workspace_dialog(self) -> None:
        from automation_studio.task_workspace_authoring import TaskWorkspaceAuthoring
        from .dialogs.task_workspace_dialog import TaskWorkspaceDialog

        if not self._allow_destructive_edit("高层任务"):
            return
        if self.project_path is None:
            reply = QMessageBox.question(
                self,
                "编辑高层任务前需先保存蓝图",
                "「高层任务」需要以当前蓝图文件的保存路径为基准来解析和挂载子蓝图。\n\n"
                "是否先保存当前蓝图，保存完成后自动打开「高层任务」编辑器？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
            self.status.showMessage("请先选择蓝图保存位置，保存完成后将自动打开高层任务编辑器…", 5000)
            if not self._save_document(self.active_document):
                return
        document = self.active_document
        before = document_fingerprint(document.project)
        battle = self._current_document_battle_report(document)
        def commit(candidate):
            nonlocal before
            if (self.active_document is not document or document_fingerprint(self.project) != before
                    or not self._allow_destructive_edit("高层任务")):
                raise ValueError("蓝图已变更或不可编辑，请重新打开高层任务工作面。")
            self._begin_edit("编辑高层任务")
            self.project = candidate
            self._mark_dirty("已应用高层任务。请保存蓝图。")
            self._refresh_project_views("已应用高层任务")
            before = document_fingerprint(self.project)
            return self.project

        dialog = TaskWorkspaceDialog(TaskWorkspaceAuthoring(self.project, self.registry, self.project_path),
                                     commit=commit, battle_report=battle, parent=self)
        if dialog.exec() != QDialog.Accepted or self.active_document is not document:
            return
        if dialog.location:
            kind, identity = dialog.location
            if kind == "child":
                self.open_subblueprint_from_instance(identity)
            elif kind == "node":
                self.canvas.select_node(identity)
            elif kind == "create_child":
                self.create_blank_subblueprint_dialog()
            else:
                self._show_workbench_panel("self_authoring" if kind == "teaching" else "resources")

    def edit_conditional_task_dialog(self) -> None:
        if not self._allow_destructive_edit("条件任务卡片"):
            return
        if self.project_path is None:
            QMessageBox.information(self, "请先保存蓝图", "需要已保存的路径解析正式子蓝图。")
            return
        graph = ConditionalTaskAuthoring(self.project, self.registry, self.project_path)
        dialog = ConditionalTaskDialog(graph, self.selected_node_id, self)
        if dialog.exec() != QDialog.Accepted or not self._allow_destructive_edit("条件任务卡片"):
            return
        candidate = dialog.candidate
        if candidate is None or candidate.to_dict() == self.project.to_dict():
            return
        self._begin_edit("编辑条件任务卡片")
        self.project.nodes = candidate.nodes
        self.project.edges = candidate.edges
        self.project.watchers = candidate.watchers
        self.project.settings = candidate.settings
        self._mark_dirty("已应用条件任务卡片。请保存蓝图。")
        self._refresh_project_views("已应用条件任务卡片")

    def extract_group_to_subblueprint_dialog(self, group_id: str) -> None:
        """Encapsulate one existing BlueprintV2Group through the canonical extraction pipeline."""
        group = self._find_group(str(group_id or ""))
        if group is None:
            self.status.showMessage("未找到指定分组。", 5000)
            return
        if any(self._find_subblueprint_instance(member_id) is not None for member_id in group.node_ids):
            QMessageBox.warning(self, "无法封装分组", "分组包含子蓝图实例。请单独选中要封装的普通节点。")
            return
        member_ids = [nid for nid in group.node_ids if self._find_node(nid) is not None]
        if not member_ids:
            QMessageBox.warning(
                self,
                "无法封装分组",
                f"分组「{group.title or group.id}」内没有可封装的普通节点。",
            )
            return
        self.extract_selected_nodes_to_subblueprint_dialog(
            node_ids=member_ids,
            default_display_name=str(group.title or group.id),
            module_id_hint=str(group.id or ""),
        )

    def extract_selected_nodes_to_subblueprint_dialog(
        self,
        *,
        node_ids: object = None,
        default_display_name: str = "封装子蓝图",
        module_id_hint: str = "",
    ) -> None:
        """Explicitly replace selected ordinary nodes with one canonical child instance."""

        if not self._allow_destructive_edit("将选中节点封装为子蓝图"):
            return
        if self.project_path is None:
            QMessageBox.information(
                self,
                "请先保存父蓝图",
                "封装操作需要在项目 modules/ 目录创建正式子蓝图。请先保存当前父蓝图。",
            )
            return
        raw_ids = list(node_ids) if isinstance(node_ids, (list, tuple)) else list(self.selected_node_ids)
        selected = [str(item) for item in raw_ids if str(item)]
        if not selected:
            QMessageBox.information(
                self,
                "请选择节点",
                "请在父画布选择要封装的普通 Blueprint v2 节点。根入口节点必须留在父级。",
            )
            return

        # Canonical preflight using the exact same boundary & ownership rules (no bypass, no disk write)
        preflight = preflight_selected_graph_subblueprint_extraction(
            self.project,
            parent_path=self.project_path,
            registry=self.registry,
            selected_node_ids=selected,
        )
        if not preflight.eligible:
            QMessageBox.warning(self, "无法封装为子蓝图", preflight.reason_zh)
            return

        suggested_id = suggest_stable_module_id(
            default_display_name,
            hint_id=module_id_hint,
            parent_project=self.project,
            parent_path=self.project_path,
        )
        boundary_summary = (
            f"预检通过：包含 {len(preflight.selected_node_ids)} 个节点 · "
            f"跨边界输入 {preflight.incoming_boundary_count} 条 · "
            f"跨边界输出 {preflight.outgoing_boundary_count} 条 · "
            f"随迁私有资源 {preflight.moved_resource_count} 个。"
        )
        dialog = SelectedGraphSubBlueprintDialog(
            selected_count=len(preflight.selected_node_ids),
            suggested_module_id=suggested_id,
            suggested_display_name=default_display_name,
            boundary_summary=boundary_summary,
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        if not self._allow_destructive_edit("将选中节点封装为子蓝图"):
            return
        try:
            result = extract_selected_graph_to_subblueprint(
                self.project,
                parent_path=self.project_path,
                registry=self.registry,
                selected_node_ids=selected,
                request=dialog.request(),
            )
        except Exception as exc:
            QMessageBox.warning(self, "无法封装选中节点", format_extraction_error_zh(exc))
            return

        plan = result.parent_plan
        self._begin_edit(f"封装为子蓝图:{plan.instance.instance_id}（仅撤销父图，不删子文件）")
        try:
            apply_selected_graph_subblueprint_extraction(self.project, result)
        except Exception as exc:
            try:
                result.child_path.unlink(missing_ok=True)
            except Exception:
                pass
            if self.undo_stack:
                self.undo_stack.pop()
            QMessageBox.critical(self, "子蓝图封装提交失败", format_extraction_error_zh(exc))
            return

        self._mark_dirty(
            f"已封装 {len(result.selected_node_ids)} 个节点为 {plan.instance.instance_id}（定义文件：{result.child_path.name}）；"
            f"父蓝图 Ctrl+Z 仅恢复父图结构，不会自动删除已创建的子蓝图文件。"
        )
        self._refresh_project_views(
            f"已将选中节点封装为子蓝图：{plan.instance.instance_id}"
        )
        self.canvas.select_instance(plan.instance.instance_id)
        self.selected_instance_id = plan.instance.instance_id
        self.selected_instance_ids = [plan.instance.instance_id]
        self.selected_node_id = ""
        self.selected_node_ids = []
        self.selected_edge_id = ""
        self.selected_edge_ids = []
        self._on_canvas_instance_selected(plan.instance)

    def _apply_authored_subblueprint_plan(self, plan, *, open_child=False) -> None:
        self._begin_edit(f"添加子蓝图:{plan.instance.instance_id}")
        instance = apply_canonical_parent_instance_creation(self.project, plan)
        self._mark_dirty("已插入子蓝图；定义文件独立保存，撤销实例不会删除定义。")
        self._refresh_project_views("已插入子蓝图")
        self.canvas.select_instance(instance.instance_id)
        if open_child:
            self.open_subblueprint_from_instance(instance.instance_id)

    def _subblueprint_parent_ready(self) -> bool:
        if not self._allow_destructive_edit("编辑子蓝图组合"):
            return False
        if self.project_path is None or not Path(self.project_path).is_file():
            QMessageBox.information(self, "请先保存父蓝图", "请先保存父蓝图；子定义使用正式相对路径。")
            return False
        return True

    def create_blank_subblueprint_dialog(self) -> None:
        if not self._subblueprint_parent_ready():
            return
        document = self.active_document
        name, accepted = QInputDialog.getText(self, "创建子蓝图", "模块名称：")
        if not accepted or not name.strip():
            return
        if self.active_document is not document or not self._subblueprint_parent_ready():
            return
        position = self.canvas.suggest_new_node_position(center_node=True)
        try:
            child = new_blank_definition(name.strip(), self.registry)
            target = unique_definition_path(Path(self.project_path).parent / "modules", name)
            plan = publish_definition_and_plan(self.project, parent_path=self.project_path,
                target=target, child=child, registry=self.registry,
                position=Position(float(position.x()), float(position.y())))
        except Exception as exc:
            QMessageBox.warning(self, "无法创建子蓝图", str(exc))
            return
        self._apply_authored_subblueprint_plan(plan, open_child=True)
        self.status.showMessage("子蓝图草稿已保存。请连接开始 → 真实内部节点 → 完成；未补全时正式编译会拒绝。", 12000)

    def insert_existing_blueprint_dialog(self) -> None:
        if not self._subblueprint_parent_ready():
            return
        document = self.active_document
        filename, _ = QFileDialog.getOpenFileName(self, "插入已有蓝图", str(Path(self.project_path).parent),
                                                  "Blueprint v2 (*.blueprint_v2.json *.json)")
        if not filename or self.active_document is not document:
            return
        try:
            source = Path(filename).resolve()
            if source == Path(self.project_path).resolve():
                raise ValueError("不能把父蓝图插入自身。")
            try:
                os.path.relpath(source, Path(self.project_path).parent)
            except ValueError as exc:
                raise ValueError("跨磁盘引用不可用。请先用正式导入迁入同一磁盘并保留依赖，再插入。") from exc
            child = load_blueprint_v2(source)
            position = self.canvas.suggest_new_node_position(center_node=True)
            position = Position(float(position.x()), float(position.y()))
            if child.blueprint_interface is None:
                child, entry, outputs = adapt_ordinary_definition(source, self.registry)
                if len(outputs) > 1:
                    dialog = CanonicalBlueprintInterfaceManagerDialog(child, self.registry, self)
                    dialog.setWindowTitle("确认调用边界 · 保留原入口与全部执行出口")
                    if dialog.exec() != QDialog.Accepted:
                        return
                    child.blueprint_interface = dialog.result_definition()
                validate_adapted_boundary(child, self.registry, entry, outputs)
                target = unique_definition_path(source.parent, child.name)
                if QMessageBox.question(self, "生成可调用定义副本",
                    "原蓝图不会修改。将在原目录生成独立定义，保留嵌套引用和资源相对路径。\n"
                    f"副本：{target}\n执行入口及全部正常出口已校验；失败分支不会伪装成完成。是否创建并插入？"
                ) != QMessageBox.Yes:
                    return
                if self.active_document is not document or not self._subblueprint_parent_ready():
                    return
                plan = publish_definition_and_plan(self.project, parent_path=self.project_path,
                    target=target, child=child, registry=self.registry, position=position)
            else:
                validate_saved_definition_assets(source)
                plan = plan_canonical_parent_instance_creation(self.project, parent_path=self.project_path,
                    child_path=source, registry=self.registry, position=position)
                candidate = copy.deepcopy(self.project)
                apply_canonical_parent_instance_creation(candidate, plan)
                validate_blueprint_definition_document(candidate, self.registry, source_path=self.project_path).require_ok()
        except Exception as exc:
            QMessageBox.warning(self, "无法插入蓝图", str(exc))
            return
        if self.active_document is document and self._subblueprint_parent_ready():
            self._apply_authored_subblueprint_plan(plan)

    def create_canonical_subblueprint_instance_dialog(self) -> None:
        """Create one saved child reference + pinned instance in the active parent."""

        if self.project_path is None:
            QMessageBox.information(
                self,
                "请先保存父蓝图",
                "Canonical 子蓝图实例必须使用项目相对路径。请先保存当前父蓝图。",
            )
            return
        scene_pos = self.canvas.suggest_new_node_position(center_node=True)
        dialog = CanonicalSubBlueprintInstanceDialog(
            self.project,
            parent_project_path=self.project_path,
            registry=self.registry,
            suggested_position=Position(float(scene_pos.x()), float(scene_pos.y())),
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            plan = dialog.result_plan()
        except Exception as exc:
            QMessageBox.warning(self, "无法创建 Canonical 实例", str(exc))
            return

        label = f"添加 Canonical 子蓝图实例:{plan.instance.instance_id}"
        self._begin_edit(label)
        instance = apply_canonical_parent_instance_creation(self.project, plan)
        self._mark_dirty(
            f"已创建 Canonical 实例：{instance.instance_id}；"
            f"Inputs {len(plan.input_port_ids)} / Outputs {len(plan.output_port_ids)}。"
            "请使用普通端口拖线完成第二阶段父级连接。"
        )
        self._refresh_project_views(
            f"已创建 Canonical 子蓝图实例：{instance.instance_id}"
        )
        self.canvas.select_instance(instance.instance_id)
        self.selected_instance_id = instance.instance_id
        self.selected_instance_ids = [instance.instance_id]
        self.selected_node_id = ""
        self.selected_node_ids = []
        self.selected_edge_id = ""
        self.selected_edge_ids = []
        self._on_canvas_instance_selected(instance)

    def run_subblueprint_audit_current_project(self) -> None:
        if self.project_path is None:
            QMessageBox.information(self, "请先保存蓝图", "依赖审计需要一个已保存的父蓝图路径。")
            return
        if self.dirty and not self._save_document(self.active_document):
            return
        try:
            report = audit_subblueprint_graph(self.project_path, self.registry)
            output_dir = self._run_output_dir / "subblueprint"
            write_subblueprint_audit(report, output_dir)
            text = render_subblueprint_audit_text(report)
        except Exception as exc:
            QMessageBox.critical(self, "子蓝图审计失败", str(exc))
            return
        if report.ok:
            QMessageBox.information(self, "子蓝图审计通过", text[:5000])
            self.status.showMessage(
                f"子蓝图审计通过：{len(report.projects)} projects / {len(report.calls)} calls", 7000
            )
        else:
            QMessageBox.warning(self, "子蓝图审计发现问题", text[:5000])
            self.status.showMessage(f"子蓝图审计失败：{len(report.errors)} errors", 7000)


    def open_subblueprint_debug_location(self, project_path: str, node_id: str) -> None:
        """Open a cross-document debug target and select its exact node.

        The target comes from the read-only V4.35.2 failure/call trace.  This is
        editor navigation only: it does not mutate Blueprint v2, RuntimePlan or
        Runner state.
        """
        path = Path(str(project_path or "")).resolve(strict=False)
        target_node_id = str(node_id or "").strip()
        if not path.exists():
            QMessageBox.warning(self, "调试跳转失败", f"目标蓝图不存在：\n{path}")
            return
        document = self.load_project(path, activate=True, quiet=True)
        if document is None:
            return
        if not any(node.id == target_node_id for node in document.project.nodes):
            QMessageBox.warning(
                self,
                "调试跳转失败",
                f"目标节点不存在：\n{path}\n\nnode_id={target_node_id}",
            )
            return
        if document.canvas is not None:
            document.canvas.select_node(target_node_id)
        document.selected_node_id = target_node_id
        document.selected_node_ids = [target_node_id]
        self.status.showMessage(
            f"已跳转到跨文档调试位置：{path.name} / {target_node_id}",
            8000,
        )

    def open_selected_subblueprint(self) -> None:
        self.open_subblueprint_from_node(self.selected_node_id)

    def open_subblueprint_from_node(self, node_id: str = "") -> None:
        target_node_id = str(node_id or self.selected_node_id or "")
        if not target_node_id:
            self.status.showMessage("请先选择一个“调用子蓝图”节点。", 5000)
            return
        parent_document = self.active_document
        try:
            target = resolve_subblueprint_call_target(
                parent_document.project,
                parent_document.project_path,
                target_node_id,
            )
        except Exception as exc:
            QMessageBox.warning(self, "无法打开子蓝图", str(exc))
            return
        child_document = self.load_project(target.child_path, activate=True, quiet=True)
        if child_document is None:
            return
        self.subblueprint_navigation.push(
            SubBlueprintNavigationFrame(
                parent_document_id=parent_document.document_id,
                parent_node_id=target.parent_node_id,
                child_document_id=child_document.document_id,
                reference_id=target.reference_id,
                parent_path=Path(target.parent_project),
                child_path=target.child_path,
            )
        )
        self.status.showMessage(
            f"已进入子蓝图：{target.alias} | 双击调用节点进入，Alt+Left 返回调用点", 8000
        )

    def open_subblueprint_from_instance(self, instance_id: str = "", *, instance_path: str = "", fit_view: bool = True) -> BlueprintDocument | None:
        target_instance_id = str(instance_id or self.selected_instance_id or "").strip()
        if not target_instance_id:
            self.status.showMessage("请先选择一个子蓝图实例。", 5000)
            return
        parent_document = self.active_document
        projections = project_canonical_instances_for_authoring(
            parent_document.project,
            self.registry,
            source_path=parent_document.project_path,
            definition_overrides=self._open_definition_overrides(),
            previous_projections=(
                parent_document.canvas.instance_authoring_projections()
                if parent_document.canvas is not None
                else None
            ),
        )
        projection = projections.get(target_instance_id)
        if projection is None or projection.definition_path is None:
            detail = "\n".join(projection.issues) if projection is not None else "实例不存在"
            QMessageBox.warning(self, "无法打开子蓝图实例", detail)
            return
        self._close_other_clean_transient_dependency_tabs(projection.definition_path)
        existing_child = self.document_manager.find_by_path(projection.definition_path)
        child_document = self.load_project(projection.definition_path, activate=True, quiet=True, fit_view=fit_view)
        if child_document is None:
            return
        if existing_child is None:
            child_document.session_persistence = "transient_dependency"
            child_document.opened_from_parent_document_id = parent_document.document_id
            self._update_document_tab(child_document)
        self.subblueprint_navigation.push(
            SubBlueprintNavigationFrame(
                parent_document_id=parent_document.document_id,
                parent_node_id="",
                child_document_id=child_document.document_id,
                reference_id=str(projection.instance.definition_ref or target_instance_id),
                parent_path=Path(parent_document.project_path or projection.definition_path),
                child_path=projection.definition_path,
                parent_instance_id=target_instance_id,
                target_object_id="",
                target_object_kind="instance",
                instance_path=instance_path or target_instance_id,
            )
        )
        self.status.showMessage(
            f"已打开子蓝图实例定义：{target_instance_id} → {projection.definition_path.name}",
            8000,
        )
        return child_document

    def open_subblueprint_child_object(
        self,
        parent_instance_id: str,
        object_kind: str,
        source_object_id: str,
        hierarchical_id: str,
    ) -> None:
        parent_document = self.active_document
        projections = project_canonical_instances_for_authoring(
            parent_document.project,
            self.registry,
            source_path=parent_document.project_path,
            definition_overrides=self._open_definition_overrides(),
            previous_projections=(
                parent_document.canvas.instance_authoring_projections()
                if parent_document.canvas is not None
                else None
            ),
        )
        projection = projections.get(str(parent_instance_id or ""))
        if projection is None or projection.definition_path is None:
            QMessageBox.warning(self, "无法打开内部对象", "父实例定义已经失效。")
            return
        self._close_other_clean_transient_dependency_tabs(projection.definition_path)
        existing_child = self.document_manager.find_by_path(projection.definition_path)
        child_document = self.load_project(projection.definition_path, activate=True, quiet=True)
        if child_document is None:
            return
        if existing_child is None:
            child_document.session_persistence = "transient_dependency"
            child_document.opened_from_parent_document_id = parent_document.document_id
            self._update_document_tab(child_document)
        self.subblueprint_navigation.push(
            SubBlueprintNavigationFrame(
                parent_document_id=parent_document.document_id,
                parent_node_id="",
                child_document_id=child_document.document_id,
                reference_id=str(projection.instance.definition_ref or parent_instance_id),
                parent_path=Path(parent_document.project_path or projection.definition_path),
                child_path=projection.definition_path,
                parent_instance_id=str(parent_instance_id or ""),
                target_object_id=str(source_object_id or ""),
                target_object_kind=str(object_kind or ""),
                instance_path=str(hierarchical_id or parent_instance_id or ""),
            )
        )
        if child_document.canvas is not None:
            if object_kind == "instance":
                child_document.canvas.select_instance(source_object_id)
                child_document.selected_instance_id = str(source_object_id or "")
                child_document.selected_instance_ids = [str(source_object_id or "")]
                # A projected nested instance is a direct recursive navigation affordance.
                self.open_subblueprint_from_instance(source_object_id)
                return
            child_document.canvas.select_node(source_object_id)
            child_document.selected_node_id = str(source_object_id or "")
            child_document.selected_node_ids = [str(source_object_id or "")]
        self.status.showMessage(
            f"已定位真实子蓝图对象：{projection.definition_path.name} / {source_object_id}",
            8000,
        )

    def navigate_back_from_subblueprint(self) -> None:
        current = self.active_document
        frame = self.subblueprint_navigation.pop_for_child(current.document_id)
        if frame is None:
            self.status.showMessage("当前标签没有可返回的子蓝图调用点。", 5000)
            return
        parent = self.document_manager.get(frame.parent_document_id)
        if parent is None and frame.parent_path.exists():
            parent = self.load_project(frame.parent_path, activate=False, quiet=True)
        if parent is None:
            QMessageBox.warning(self, "无法返回调用点", f"父蓝图已经关闭且无法重新打开：\n{frame.parent_path}")
            return
        self.document_workspace.activate_document(parent.document_id)
        if parent.canvas is not None:
            if frame.parent_instance_id:
                parent.canvas.select_instance(frame.parent_instance_id)
                parent.selected_instance_id = frame.parent_instance_id
                parent.selected_instance_ids = [frame.parent_instance_id]
            elif frame.parent_node_id:
                parent.canvas.select_node(frame.parent_node_id)
                parent.selected_node_id = frame.parent_node_id
                parent.selected_node_ids = [frame.parent_node_id]
        target = frame.parent_instance_id or frame.parent_node_id
        self.status.showMessage(
            f"已返回精确调用点：{frame.reference_id} / {target}", 7000
        )

    def _compile_authoring_roots(
        self,
        root_document_ids: list[str],
        *,
        action_label: str,
    ) -> bool:
        self._rebuild_open_blueprint_dependency_index()
        roots = [str(item or "") for item in root_document_ids if str(item or "")]
        if not roots:
            self.status.showMessage(f"{action_label}：没有可编译的蓝图。", 6000)
            return False
        compiled_documents: set[str] = set()
        for root_id in roots:
            root = self.document_manager.get_blueprint(root_id)
            if root is None or root.project_path is None:
                QMessageBox.warning(self, action_label, "正式层级编译只消费已保存的 Blueprint v2。")
                return False
            closure = list(self.open_blueprint_dependencies.leaf_first_document_ids(root_id)) or [root_id]
            blockers: list[str] = []
            for document_id in closure:
                document = self.document_manager.get_blueprint(document_id)
                if document is None:
                    continue
                if document.project_path is None:
                    blockers.append(f"{document.display_name}: 尚未保存")
                elif document.has_unsaved_semantic_change:
                    blockers.append(f"{document.display_name}: 存在未保存的语义/接口修改")
                elif document.authoring_status == AUTHORING_INTERFACE_STALE:
                    blockers.append(f"{document.display_name}: INTERFACE_STALE，需显式 repin")
            if blockers:
                QMessageBox.warning(
                    self,
                    action_label,
                    "Saved Blueprint-only 编译已阻止：\n\n" + "\n".join(blockers),
                )
                return False
            try:
                saved_root = load_blueprint_v2(root.project_path)
                compile_blueprint_authoring_preview(
                    saved_root,
                    self.registry,
                    source_path=root.project_path,
                )
            except Exception as exc:
                root.mark_authoring_compile_error(f"{type(exc).__name__}: {exc}")
                self._update_document_tab(root)
                QMessageBox.critical(
                    self,
                    f"{action_label}失败",
                    f"{root.project_path}\n\n{type(exc).__name__}: {exc}",
                )
                return False
            for document_id in closure:
                document = self.document_manager.get_blueprint(document_id)
                if document is None or document.project_path is None:
                    continue
                try:
                    saved_project = load_blueprint_v2(document.project_path)
                except Exception:
                    continue
                document.mark_authoring_compiled(
                    BlueprintAuthoringRevision.capture(saved_project)
                )
                compiled_documents.add(document.document_id)
                self._update_document_tab(document)
        self.status.showMessage(
            f"{action_label}完成：{len(compiled_documents)} 个已打开文档；正式输入均来自磁盘上的 Saved Blueprint v2。",
            9000,
        )
        return True

    def compile_current_blueprint_authoring(self) -> None:
        self._compile_authoring_roots(
            [self.active_document.document_id],
            action_label="编译当前蓝图",
        )

    def compile_root_blueprint_authoring(self) -> None:
        self._rebuild_open_blueprint_dependency_index()
        root_ids = list(
            self.open_blueprint_dependencies.root_document_ids(
                self.active_document.document_id
            )
        )
        self._compile_authoring_roots(root_ids, action_label="编译根项目")

    def compile_hierarchical_dependencies(self) -> None:
        self._rebuild_open_blueprint_dependency_index()
        root_ids = list(
            self.open_blueprint_dependencies.root_document_ids(
                self.active_document.document_id
            )
        )
        self._compile_authoring_roots(root_ids, action_label="编译层级依赖")

    def detach_shared_child_definition_for_instance(self, instance_id: str) -> None:
        """Two-phase copy + current-instance rebind; never fake cross-doc Undo."""

        target_instance_id = str(instance_id or self.selected_instance_id or "").strip()
        parent_document = self.active_document
        parent_path = parent_document.project_path
        if not target_instance_id:
            QMessageBox.information(self, "分离共享子蓝图定义", "请先选择一个子蓝图实例。")
            return
        if parent_path is None:
            QMessageBox.warning(self, "分离共享子蓝图定义", "父 Blueprint 必须先保存。")
            return
        projections = self.canvas.instance_authoring_projections()
        projection = projections.get(target_instance_id)
        if projection is None or projection.definition_path is None or projection.issues:
            QMessageBox.warning(self, "分离共享子蓝图定义", "当前实例的已保存 child definition 无法可靠解析。")
            return
        source_path = Path(projection.definition_path).resolve(strict=False)
        open_child = self.document_manager.find_by_path(source_path)
        if open_child is not None and open_child.dirty:
            QMessageBox.warning(
                self,
                "分离共享子蓝图定义",
                "当前 child definition 在编辑器中有未保存修改。请先保存，E4 分离只复制磁盘上的 Saved Blueprint v2。",
            )
            return
        suffix = ".blueprint_v2.json"
        source_name = source_path.name
        base_name = source_name[:-len(suffix)] if source_name.endswith(suffix) else source_path.stem
        suggested = source_path.with_name(f"{base_name}_copy{suffix}")
        chosen, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "复制子蓝图定义并重新绑定当前实例",
            str(suggested),
            "Blueprint v2 (*.blueprint_v2.json *.json);;All files (*)",
        )
        if not chosen:
            return
        target_path = Path(chosen).resolve(strict=False)
        try:
            copied = copy_saved_child_definition(
                source_path,
                target_path,
                self.registry,
            )
        except Exception as exc:
            QMessageBox.critical(
                self,
                "复制子蓝图定义失败",
                f"第一阶段未修改父 Blueprint。\n\n{type(exc).__name__}: {exc}",
            )
            return

        try:
            plan = plan_instance_definition_rebind(
                parent_document.project,
                parent_path=parent_path,
                instance_id=target_instance_id,
                target_child_path=copied.target_path,
                registry=self.registry,
            )
        except Exception as exc:
            QMessageBox.critical(
                self,
                "重新绑定当前实例失败",
                "第一阶段副本已经成功写出，但第二阶段未修改父 Blueprint。\n"
                "副本会保留为明确的未引用文件：\n"
                f"{copied.target_path}\n\n{type(exc).__name__}: {exc}",
            )
            return

        label = f"分离共享子蓝图定义:{target_instance_id}"
        before = self._begin_document_edit(parent_document, label)
        try:
            rebound = apply_instance_definition_rebind(parent_document.project, plan)
        except Exception as exc:
            if (
                parent_document.undo_stack
                and parent_document.undo_stack[-1][0] == label
                and parent_document.undo_stack[-1][1] == before
                and self._document_snapshot(parent_document) == before
            ):
                parent_document.undo_stack.pop()
            QMessageBox.critical(
                self,
                "重新绑定当前实例失败",
                "副本已保留，父 Blueprint 未完成第二阶段：\n"
                f"{copied.target_path}\n\n{type(exc).__name__}: {exc}",
            )
            return

        parent_document.dirty = True
        change_kind = parent_document.refresh_authoring_revision()
        if change_kind != CHANGE_NONE:
            self._propagate_authoring_change(parent_document, change_kind)
        self.load_project(
            copied.target_path,
            replace_active=False,
            activate=False,
            quiet=True,
        )
        self.selected_instance_id = target_instance_id
        self.selected_instance_ids = [target_instance_id]
        self._refresh_project_views(
            f"已复制定义并只重新绑定当前实例：{target_instance_id} → {copied.target_path.name}"
        )
        self.canvas.select_instance(target_instance_id)
        QMessageBox.information(
            self,
            "共享子蓝图定义已分离",
            f"新 definition：{copied.definition_document_id}\n"
            f"新 project_uid：{copied.project_uid}\n"
            f"当前实例：{rebound.instance_id}\n"
            f"新文件：{copied.target_path}\n\n"
            "其他同定义实例仍引用原 child；兼容父边保持原样。",
        )

    def edit_inline_detail_offset_for_instance(self, instance_id: str) -> None:
        instance_id = str(instance_id or "").strip()
        instance = next(
            (item for item in self.project.subblueprint_instances if item.instance_id == instance_id),
            None,
        )
        if instance is None:
            QMessageBox.warning(self, "设置展开区偏移", "父 Blueprint 中找不到该实例。")
            return
        current_x = float(getattr(instance.inline_detail_offset, "x", 0.0) or 0.0)
        current_y = float(getattr(instance.inline_detail_offset, "y", 0.0) or 0.0)
        text, accepted = QInputDialog.getText(
            self,
            "设置当前实例展开区偏移",
            "输入 x, y（只改变当前实例的展示位置；输入 0, 0 可重置）：",
            text=f"{current_x:g}, {current_y:g}",
        )
        if not accepted:
            return
        parts = [part.strip() for part in str(text).replace("，", ",").split(",")]
        if len(parts) != 2:
            QMessageBox.warning(self, "设置展开区偏移", "请输入两个有限数字，例如：120, -40")
            return
        try:
            next_x, next_y = (float(parts[0]), float(parts[1]))
        except ValueError:
            QMessageBox.warning(self, "设置展开区偏移", "请输入两个有限数字，例如：120, -40")
            return
        if not math.isfinite(next_x) or not math.isfinite(next_y):
            QMessageBox.warning(self, "设置展开区偏移", "偏移必须是有限数字。")
            return
        if abs(next_x - current_x) <= 1e-9 and abs(next_y - current_y) <= 1e-9:
            return
        self._clear_inline_authoring_focus()
        self._begin_edit(f"设置实例展开区偏移:{instance_id}")
        instance.inline_detail_offset.x = next_x
        instance.inline_detail_offset.y = next_y
        self._mark_dirty(f"已设置实例展开区偏移：{instance_id} → ({next_x:g}, {next_y:g})")
        self._refresh_project_views("实例展开区偏移已更新")
        self.canvas.select_instance(instance_id)

    def reset_inline_detail_offset_for_instance(self, instance_id: str) -> None:
        instance_id = str(instance_id or "").strip()
        instance = next(
            (item for item in self.project.subblueprint_instances if item.instance_id == instance_id),
            None,
        )
        if instance is None:
            return
        current_x = float(getattr(instance.inline_detail_offset, "x", 0.0) or 0.0)
        current_y = float(getattr(instance.inline_detail_offset, "y", 0.0) or 0.0)
        if abs(current_x) <= 1e-9 and abs(current_y) <= 1e-9:
            self.status.showMessage(f"实例展开区偏移已为默认位置：{instance_id}", 3000)
            return
        self._clear_inline_authoring_focus()
        self._begin_edit(f"重置实例展开区偏移:{instance_id}")
        instance.inline_detail_offset.x = 0.0
        instance.inline_detail_offset.y = 0.0
        self._mark_dirty(f"已重置实例展开区偏移：{instance_id} → (0, 0)")
        self._refresh_project_views("实例展开区偏移已重置")
        self.canvas.select_instance(instance_id)

    def repin_instance_interface_from_canvas(self, instance_id: str) -> None:
        instance_id = str(instance_id or "").strip()
        if not instance_id:
            return
        self.selected_instance_id = instance_id
        self.selected_instance_ids = [instance_id]
        self.repin_selected_instance_interface()

    def repin_selected_instance_interface(self) -> None:
        instance_id = str(self.selected_instance_id or "").strip()
        if not instance_id:
            QMessageBox.information(self, "刷新实例接口", "请先选择一个子蓝图实例。")
            return
        if self.project_path is None:
            QMessageBox.warning(self, "刷新实例接口", "父 Blueprint 必须先保存。")
            return
        previous = (
            self.canvas.instance_authoring_projections()
            if self.active_document.canvas is not None
            else {}
        )
        projections = project_canonical_instances_for_authoring(
            self.project,
            self.registry,
            source_path=self.project_path,
            definition_overrides=self._open_definition_overrides(),
            previous_projections=previous,
        )
        projection = projections.get(instance_id)
        if projection is None or projection.definition_path is None:
            QMessageBox.warning(self, "刷新实例接口", "实例定义无法解析。")
            return
        try:
            saved_child = load_blueprint_v2(projection.definition_path)
        except Exception as exc:
            QMessageBox.warning(self, "刷新实例接口", f"无法读取已保存子蓝图：\n{exc}")
            return
        open_child_document = self.document_manager.find_by_path(projection.definition_path)
        if (
            open_child_document is not None
            and open_child_document.has_unsaved_semantic_change
        ):
            QMessageBox.warning(
                self,
                "刷新实例接口",
                "子蓝图仍有未保存的语义/接口修改。请先保存，再基于 Saved Blueprint v2 执行 repin。",
            )
            return
        new_interface = saved_child.blueprint_interface
        old_interface = projection.interface
        if new_interface is None or old_interface is None:
            QMessageBox.warning(self, "刷新实例接口", "旧或新 canonical interface 不存在，不能自动迁移。")
            return
        old_ports = {str(port.interface_port_id): port for port in old_interface.ports}
        new_ports = {str(port.interface_port_id): port for port in new_interface.ports}
        connected: set[tuple[str, str]] = set()
        for edge in self.project.edges:
            if str(edge.src_node) == instance_id:
                connected.add((str(edge.src_port), "output"))
            if str(edge.dst_node) == instance_id:
                connected.add((str(edge.dst_port), "input"))
        incompatible: list[str] = []
        for port_id, direction in sorted(connected):
            old = old_ports.get(port_id)
            new = new_ports.get(port_id)
            if old is None or new is None:
                incompatible.append(f"{direction} {port_id}: 端口已删除")
                continue
            facts = (old.direction, old.edge_kind, old.port_type)
            new_facts = (new.direction, new.edge_kind, new.port_type)
            if facts != new_facts:
                incompatible.append(
                    f"{direction} {port_id}: {facts} -> {new_facts}"
                )
        if incompatible:
            QMessageBox.warning(
                self,
                "刷新实例接口被阻止",
                "以下已连接端口不兼容；父边保持原样，未做任何修改：\n\n"
                + "\n".join(incompatible),
            )
            return
        answer = QMessageBox.question(
            self,
            "刷新/重新固定实例接口",
            f"实例：{instance_id}\n"
            f"旧 pin：{projection.interface_revision_or_hash}\n"
            f"新 pin：{new_interface.revision_or_hash}\n\n"
            "兼容的已连接端口将保留，父边不会被删除或改写。继续吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        instance = next(
            (item for item in self.project.subblueprint_instances if item.instance_id == instance_id),
            None,
        )
        if instance is None:
            QMessageBox.warning(self, "刷新实例接口", "父 Blueprint 中找不到该实例。")
            return
        self._begin_edit(f"刷新实例接口:{instance_id}")
        instance.resolved_definition_document_id = new_interface.definition_document_id
        instance.pinned_interface_revision_or_hash = new_interface.revision_or_hash
        instance.pinned_interface_snapshot = copy.deepcopy(new_interface)
        if (
            open_child_document is not None
            and self.active_document.authoring_compile is not None
        ):
            self.active_document.authoring_compile.clear_stale_source(
                open_child_document.document_id
            )
        self._mark_dirty(f"已显式 repin 实例接口：{instance_id}")
        self._refresh_project_views("实例接口已重新固定；父边保持不变")

    def open_project_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "打开 Blueprint v2",
            str(self.project_path.parent if self.project_path else Path.cwd()),
            "Blueprint v2 (*.blueprint_v2.json *.json);;所有文件 (*)",
        )
        if path:
            self.load_project(Path(path))

    def _save_document(self, document: BlueprintDocument, *, save_as: bool = False) -> bool:
        target_path = document.project_path
        if save_as or target_path is None:
            suggested = target_path or Path.cwd() / "projects" / f"{document.display_name}.blueprint_v2.json"
            path, _ = QFileDialog.getSaveFileName(
                self,
                "保存 Blueprint v2",
                str(suggested),
                "Blueprint v2 (*.blueprint_v2.json *.json);;所有文件 (*)",
            )
            if not path:
                return False
            target_path = Path(path)
            duplicate = self.document_manager.find_by_path(target_path)
            if duplicate is not None and duplicate.document_id != document.document_id:
                QMessageBox.warning(self, "保存失败", "该路径已经在另一个标签中打开，不能由当前标签覆盖。")
                return False
        formal_resource_errors = validate_project_authoring_resource_closure(document.project)
        if formal_resource_errors:
            QMessageBox.warning(
                self,
                "保存被阻止：正式资源无效",
                "当前 Blueprint 的正式资源身份或引用闭包无效，未写入磁盘。\n\n"
                + "\n".join(f"• {item}" for item in formal_resource_errors[:20]),
            )
            return False
        try:
            save_blueprint_v2(document.project, target_path)
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", f"无法保存 blueprint_v2 项目：\n{target_path}\n\n{exc}")
            return False
        self.document_manager.set_path(document.document_id, target_path)
        document.last_disk_sha256 = canonical_blueprint_sha256(document.project)
        document.external_disk_sha256 = document.ignored_disk_sha256 = ""
        document.dirty = False
        document.mark_authoring_saved()
        self._sync_workspace_project_path_for_document(document)
        overrides = self._rebuild_open_blueprint_dependency_index()
        if document.canvas is not None:
            state = document.canvas.export_view_state() if hasattr(document.canvas, "export_view_state") else {}
            document.canvas.set_project(
                document.project,
                document.project_path,
                self.registry,
                definition_overrides=overrides,
            )
            if state and hasattr(document.canvas, "restore_view_state"):
                document.canvas.restore_view_state(state)
        self._refresh_ancestor_definition_projections(document, overrides=overrides)
        self._update_document_tab(document)
        if document.document_id == self.document_manager.active_document_id:
            self._refresh_project_views(f"已保存：{target_path}", rebuild_canvas=False)
        self._refresh_project_navigation_views()
        self._save_document_workspace_session()
        return True

    def save_project(self) -> None:
        self._save_document(self.active_document)

    def save_project_as(self) -> None:
        self._save_document(self.active_document, save_as=True)

    def save_all_projects(self) -> None:
        dirty_documents = [document for document in self.document_manager.documents if document.dirty]
        if not dirty_documents:
            self.status.showMessage("没有需要保存的蓝图。", 4000)
            return
        for document in dirty_documents:
            if not self._save_document(document):
                self.status.showMessage(f"保存全部已中止：{document.display_name}", 7000)
                return
        self.status.showMessage(f"已保存全部蓝图：{len(dirty_documents)} 个", 7000)

    def _confirm_discard_unsaved(self, action_name: str) -> bool:
        document = self.active_document
        if not document.dirty:
            return True
        reply = QMessageBox.warning(
            self,
            action_name,
            f"“{document.display_name}”有未保存修改。\n\n保存后继续吗？",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save,
        )
        if reply == QMessageBox.Save:
            return self._save_document(document)
        return reply == QMessageBox.Discard

    def _confirm_close_document(self, document: BlueprintDocument, action_name: str = "关闭标签") -> bool:
        if not document.dirty:
            return True
        reply = QMessageBox.warning(
            self,
            action_name,
            f"“{document.display_name}”有未保存修改。",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save,
        )
        if reply == QMessageBox.Save:
            return self._save_document(document)
        return reply == QMessageBox.Discard

    def _confirm_close_workspace_document(
        self,
        document: WorkspaceDocument,
        action_name: str = "关闭工作区",
    ) -> bool:
        if self._workspace_projection_ephemeral or not document.dirty:
            return True
        reply = QMessageBox.warning(
            self,
            action_name,
            f"“{document.display_name}”有未保存的工作区修改。",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save,
        )
        if reply == QMessageBox.Save:
            return self._save_workspace_document(document)
        return reply == QMessageBox.Discard

    def close_document(self, document_id: str) -> bool:
        document = self.document_manager.get_blueprint(document_id)
        if document is None:
            return True
        binding = self._runtime_document_binding
        if binding is not None and binding.document_id == document.document_id and binding.active:
            QMessageBox.warning(
                self,
                "运行中的蓝图不能关闭",
                "该蓝图正在运行。请先停止或取消 Runtime Worker，再关闭标签。",
            )
            self.document_workspace.activate_document(document.document_id)
            return False
        if not self._confirm_close_document(document):
            return False
        self._capture_active_document_view_state()
        widget = self.document_workspace.remove_document(document.document_id)
        self.document_manager.close(document.document_id)
        overrides = self._rebuild_open_blueprint_dependency_index()
        self._project_run_summaries.pop(document.document_id, None)
        self._project_run_viewmodels.pop(document.document_id, None)
        self._project_runtime_overlays.pop(document.document_id, None)
        self.subblueprint_navigation.remove_document(document.document_id)
        if widget is not None:
            widget.deleteLater()
        for remaining in self.document_manager.documents:
            if remaining.canvas is not None and document.project_path is not None:
                remaining.canvas.refresh_child_definition_projection(
                    document.project_path,
                    definition_overrides=overrides,
                )
        if len(self.document_manager) == 0:
            self._create_document(
                make_blank_project(),
                project_path=None,
                dirty=False,
                message="已创建新的空白蓝图",
            )
        else:
            active = self.document_manager.active_document
            self.document_workspace.activate_document(active.document_id)
            self._refresh_project_views(f"已关闭：{document.display_name}", rebuild_canvas=False)
        self._save_document_workspace_session()
        return True

    def close_current_document(self) -> None:
        self.close_document(self.active_document.document_id)

    def close_other_documents(self) -> None:
        keep_id = self.active_document.document_id
        for document in list(self.document_manager.documents):
            if document.document_id != keep_id and not self.close_document(document.document_id):
                return

    def close_all_documents(self) -> bool:
        for document in list(self.document_manager.documents):
            if not self.close_document(document.document_id):
                return False
        return True


    def _project_path_for_resource_tools(self) -> Path:
        """Return a file path usable by V4.18.1 resource tools.

        Saved projects are audited in place so relative paths resolve exactly as
        the user expects. Unsaved/in-memory projects are copied to runs/latest as
        a temporary UI audit input; this keeps the Resource Manager surface
        read-only and avoids forcing a save.
        """
        if self.project_path is not None:
            return self.project_path
        out_dir = Path("runs/latest")
        out_dir.mkdir(parents=True, exist_ok=True)
        temp_project = out_dir / "ui_current_project_for_resource_surface.blueprint_v2.json"
        save_blueprint_v2(self.project, temp_project)
        return temp_project

    def organize_composition_resources(self) -> None:
        if not self._allow_destructive_edit("整理组合资源"):
            return
        document = self.active_document
        before = document_fingerprint(self.project)
        try:
            dialog = CompositionResourcesDialog(self.project, self.registry, self.project_path, self)
        except Exception as exc:
            QMessageBox.warning(self, "无法检查组合资源", "未修改蓝图。请检查当前定义及依赖：\n" + str(exc))
            return
        if dialog.exec() != QDialog.Accepted:
            if self.active_document is document and getattr(dialog, "open_resource_id", ""):
                self._on_resource_selected(dialog.open_resource_id)
                self._show_workbench_panel("resources")
            return
        if self.active_document is not document or document_fingerprint(self.project) != before:
            QMessageBox.warning(self, "配置已变化", "原文档已变化，未应用旧预览。请重新检查。")
            return
        if not self._allow_destructive_edit("整理组合资源"):
            return
        try:
            facts = inspect_composition_resources(dialog.candidate, self.registry, self.project_path)
        except Exception as exc:
            QMessageBox.warning(self, "依赖配置不可用", "旧预览未应用，请重新检查原定义：\n" + str(exc))
            return
        if getattr(dialog, "requires_unique_policy", False):
            if facts["issues"] or facts["policy_count"] != 1:
                QMessageBox.warning(self, "依赖配置已变化", "当前子定义资源不能形成唯一策略，旧预览未应用。请重新检查共享定义。")
                return
        self._begin_edit("整理组合资源")
        document.project = dialog.candidate
        self._mark_dirty("已明确整理资源配置；尚未产生任何输入授权。")
        self._refresh_project_views("组合资源已更新，可撤销；请正常保存后再运行。")

    def prepare_navigation_trials(self) -> None:
        if not self._allow_destructive_edit("准备独立观察 / 水平移动蓝图"):
            return
        from automation_studio.ui_qt.dialogs.navigation_trials_dialog import NavigationTrialsDialog
        dialog = NavigationTrialsDialog(parent=self)
        if dialog.exec() != QDialog.Accepted or not dialog.result_paths:
            return
        paths = dialog.result_paths
        self.load_project(Path(paths['readonly']['path']), activate=True, quiet=True)
        QMessageBox.information(self, "独立试验蓝图已保存，输入未武装",
            '两份蓝图通过标准编译；这不证明真实定位或移动成功。\n'
            f'只读检查：{paths["readonly"]["path"]}\n移动试验：{paths["movement"]["path"]}\n'
            f'定位声明缺口：{", ".join(paths["declaration_gaps"]) or "尚需实机帧证明"}\n'
            '未更换 Project、观察或模型，也没有执行输入。先通过正常只读观察核实身份、场景与20帧证据，再单独申请受控输入验收。')

    def author_blueprint_natural_language(self) -> None:
        from automation_studio.ui_qt.dialogs.natural_language_blueprint_dialog import NaturalLanguageBlueprintDialog
        from automation_studio.natural_language_blueprint_authoring import project_authoring_catalog
        from automation_studio.koyori_project_home import KoyoriProjectHomeStore
        from automation_studio.koyori_project_context import load_project_context_store
        if not self._allow_destructive_edit("自然语言编写蓝图"):
            return
        if self.project_path is None:
            QMessageBox.information(self,"请先选择保存位置","请先正常保存当前空白或已有蓝图，以确定相对资源和子蓝图的位置；然后打开自然语言编写。")
            return
        document=self.active_document
        before=document_fingerprint(document.project)
        session=None
        try:
            home=KoyoriProjectHomeStore(self.window_target_product_client.state_dir)
            state=home.load()
            entry=next((e for e in state.entries if e.project_id==state.active_project_id),None)
            identity={'display_name':document.project.name}
            definitions=[]
            selected_roles=[]
            if entry:
                facts=project_authoring_catalog(entry.manifest_path)
                current_path=Path(self.project_path).resolve()
                if not current_path.is_relative_to(facts['project_root']) and current_path not in {p.resolve() for p in facts['paths']}:
                    raise ValueError('当前蓝图未属于当前 Project 的目录或正式资产索引。请先在 Project Home 打开正确项目，或通过现有资产登记入口明确归属；没有切换项目或修改蓝图。')
                context=load_project_context_store(entry.manifest_path).load()
                selected_roles=[role for role,asset_id in context.selections.items()
                    if facts['asset_paths'].get(asset_id)==current_path and role in {'gameplay_blueprint','observation_blueprint'}]
                identity={k:facts[k] for k in ('project_id','display_name','revision')}
                identity['context_revision']=context.context_revision
                identity['available_project_assets']=facts['asset_summaries']
                definitions=[p for p in facts['paths'] if p.resolve()!=Path(self.project_path).resolve()]
                def guard():
                    current=home.load()
                    if current.active_project_id!=identity['project_id']:return False
                    facts_now=project_authoring_catalog(entry.manifest_path)
                    ctx_now=load_project_context_store(entry.manifest_path).load()
                    return facts_now['project_id']==identity['project_id'] and facts_now['revision']==identity['revision'] and ctx_now.context_revision==identity['context_revision']
            else:
                def guard():return home.load().active_project_id==state.active_project_id
            dialog=NaturalLanguageBlueprintDialog(document.project,self.project_path,self.registry,
                project_identity=identity,definitions=definitions,context_guard=guard,parent=self)
            if dialog.exec()!=QDialog.Accepted:return
            session=dialog.session
            if self.active_document is not document or document_fingerprint(document.project)!=before:
                raise ValueError('原文档已变化，旧预览未应用；请重新生成。')
            if not self._allow_destructive_edit("应用自然语言蓝图预览"):return
            pending_modules=session.pending_extracted_module_paths()
            candidate=session.finish()
            self._begin_edit("自然语言蓝图作者事务")
            document.project=candidate
            self._mark_dirty("已应用明确接受的作者预览；没有获得输入或运行授权。")
            self._refresh_project_views("自然语言编辑已应用，可撤销／重做；标准编译预览已通过。")
            if dialog.save_requested:
                # Reuse normal document serialization, recovery and failure UI.
                session.check_current()
                saved=self._save_document(document)
                if saved and entry and selected_roles:
                    from automation_studio.koyori_project_asset_adoption import preview_project_blueprint_authoring,commit_project_blueprint_authoring
                    try:
                        for role in selected_roles:
                            preview=preview_project_blueprint_authoring(entry.manifest_path,role)
                            if (preview.project_id!=identity['project_id'] or preview.index_revision!=identity['revision']
                                    or preview.context_revision!=identity['context_revision']
                                    or preview.selected_asset_id!=context.selections[role]
                                    or Path(preview.candidate_path).resolve()!=current_path):
                                raise ValueError('Project 或角色选择已发生并发变化；未接管其他 Owner 的配置。')
                            if preview.action=='ACCEPT_CONTENT':
                                reply=QMessageBox.question(self,'确认 Project 中同一蓝图的新内容',
                                    '蓝图已正常保存。是否通过正式 Project Owner 确认同一资产的新内容？\n'
                                    f'Project：{identity["display_name"]}\n角色：{role}\n资产：{preview.candidate.asset_id}\n'
                                    '不会更换所选资产、窗口、权限或启动运行。取消时保留已保存蓝图，Project 指纹待明确确认。',
                                    QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
                                if reply==QMessageBox.Yes:
                                    committed=commit_project_blueprint_authoring(entry.manifest_path,role,confirmed_preview=preview)
                                    identity['revision']=committed.index_revision
                                    identity['context_revision']=committed.context_revision
                                else:
                                    self.status.showMessage('蓝图已保存；Project 尚未确认此内容，请通过现有 Project 检查／修复入口确认。',10000)
                    except Exception as exc:
                        QMessageBox.warning(self,'蓝图已保存，Project 更新未完成',
                            '已保存内容没有自动回滚，未假报 Project 同步成功。请通过现有 Project 检查／修复入口核对：\n'+str(exc))
                if saved and entry and pending_modules:
                    reply=QMessageBox.question(
                        self,'确认将新子蓝图登记到当前 Project',
                        '蓝图已正常保存。是否把本次新封装的子蓝图登记为当前 Project 可复用资产？\n'
                        + '\n'.join(path.name for path in pending_modules)
                        + '\n\n仅登记 Saved Blueprint，不会改变当前所选 Gameplay 蓝图、'
                          '启动运行、授权输入或晋级 Verified Skill。',
                        QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
                    if reply==QMessageBox.Yes:
                        from automation_studio.koyori_project_asset_adoption import register_gameplay_blueprint_definition
                        try:
                            for module_path in pending_modules:
                                register_gameplay_blueprint_definition(entry.manifest_path,module_path)
                            self.status.showMessage('新子蓝图已登记到当前 Project；可在后续自然语言作者中发现并复用。',10000)
                        except Exception as exc:
                            QMessageBox.warning(self,'蓝图已保存，部分模块登记未完成',
                                '已保存文件不会自动回滚；请通过 Project 资产索引检查已登记与未登记的模块：\n'+str(exc))
                    else:
                        self.status.showMessage('子蓝图已保存，但未登记到 Project；可稍后通过正式资产入口登记。',10000)
        except Exception as exc:
            QMessageBox.warning(self,"自然语言作者未完成",str(exc))
        finally:
            if session is not None:
                session.close()
                if session.cleanup_preserved_files:
                    QMessageBox.warning(self,'预览副本已保留','这些副本发生变化或无法清理，未删除／覆盖；原蓝图保存结果独立保留：\n'+'\n'.join(session.cleanup_preserved_files))

    def _open_failed_run_model_admission(self) -> None:
        binding = self._critical_failure_binding
        document = self.active_document
        if binding is None or document is None or binding.document_id != document.document_id:
            self.status.showMessage("请切回该次运行的蓝图，再打开模型运行准入。", 7000)
            return
        self.open_runtime_model_admission()

    def open_runtime_model_admission(self, *, blueprint_path: Path | None = None) -> None:
        from automation_studio.runtime_model_admission_product import (
            inspect_runtime_model_admission_context, submit_runtime_model_admission,
        )

        document = (self.active_document if blueprint_path is None
                    else self.document_manager.find_by_path(blueprint_path))
        path = blueprint_path if blueprint_path is not None else (document.project_path if document else None)
        if path is None or (document is not None and document.dirty):
            QMessageBox.warning(self, "模型运行准入 (RM1)", "请先保存当前蓝图，再审核该文件的模型准入。")
            return
        try:
            context = inspect_runtime_model_admission_context(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "模型运行准入 (RM1)", str(exc))
            return

        dialog = QDialog(self)
        dialog.setObjectName("workbenchRuntimeModelAdmission")
        dialog.setWindowTitle("模型运行准入 (RM1)")
        dialog.resize(800, 430)
        layout = QVBoxLayout(dialog)
        summary = QPlainTextEdit(dialog)
        summary.setReadOnly(True)
        layout.addWidget(summary)
        slots = QComboBox(dialog)
        slots.setObjectName("workbenchAdmissionSlot")
        slots.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        layout.addWidget(slots)
        admit = QPushButton("确认放行 (Admit for Runtime)", dialog)
        admit.setObjectName("workbenchAdmitModel")
        admit.setAutoDefault(False)
        close = QPushButton("关闭", dialog)
        close.clicked.connect(dialog.reject)
        actions = QHBoxLayout()
        actions.addWidget(admit)
        actions.addWidget(close)
        layout.addLayout(actions)

        def refresh() -> None:
            slots.clear()
            lines = [
                f"蓝图文件：{context['target_blueprint_path']}",
                f"蓝图文件 SHA-256：{context['target_blueprint_sha256']}",
                "",
            ]
            pending = None
            for row in context["bindings"]:
                slot = f"{row['observer_profile_id']} / {row['observer_id']}"
                model_name = row["model_resource_name"]
                label = f"{slot} · {model_name}" if model_name else slot
                if pending is None and row["can_admit"]:
                    pending = slots.count()
                slots.addItem(label, row)
                approval = {"approved": "已批准", "draft": "草稿", "rejected": "已驳回",
                            "deprecated": "已停用"}.get(row["approval_status"], "未记录")
                binding = "绑定就绪" if row["binding_status"] == "ready" else "绑定受阻"
                admission = {"admitted": "已放行", "revoked": "已撤销"}.get(row["admission_state"], "待放行")
                lines.extend([
                    label,
                    f"  {approval} · {binding} · {admission}",
                    f"  模型 ID：{row['model_resource_id']}",
                    f"  模型版本：{row['resource_revision']}",
                    f"  模型权重文件：{row['artifact_path'] or '未记录'}",
                    f"  模型权重 SHA-256：{row['artifact_sha256']}",
                ])
                if row["training_job_id"]:
                    lines.append(f"  训练任务：{row['training_job_id']}")
                if row["binding_issue_codes"]:
                    lines.append("  问题码：" + "、".join(row["binding_issue_codes"]))
                lines.append("")
            if not context["bindings"]:
                lines.append("此文件没有可审核的模型绑定。")
                if context["readiness_issue_codes"]:
                    lines.append("问题码：" + "、".join(context["readiness_issue_codes"]))
            if slots.count():
                slots.setCurrentIndex(0 if pending is None else pending)
            summary.setPlainText("\n".join(lines))
            admit.setEnabled(bool((slots.currentData() or {}).get("can_admit")))

        def commit() -> None:
            nonlocal context
            row = slots.currentData()
            if not row or not row["can_admit"]:
                return
            try:
                submit_runtime_model_admission(
                    path, action="admit", observer_profile_id=row["observer_profile_id"],
                    observer_id=row["observer_id"], expected_target_blueprint_sha256=context["target_blueprint_sha256"],
                    expected_model_resource_id=row["model_resource_id"], expected_resource_revision=row["resource_revision"],
                    expected_artifact_sha256=row["artifact_sha256"], expected_admission_revision=row["admission_revision"],
                )
                context = inspect_runtime_model_admission_context(path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(dialog, "模型运行准入 (RM1)", str(exc))
                return
            refresh()

        slots.currentIndexChanged.connect(lambda: admit.setEnabled(bool((slots.currentData() or {}).get("can_admit"))))
        admit.clicked.connect(commit)
        refresh()
        dialog.exec()
        dialog.deleteLater()

    def edit_execution_budget(self) -> None:
        if self.project_path is None:
            QMessageBox.information(self, "请先保存蓝图", "预算分析需要正式保存位置以解析子定义。")
            return
        if not self._allow_destructive_edit("修改运行配置与预算"):
            return
        document = self.active_document
        before = document_fingerprint(self.project)
        dialog = ExecutionBudgetDialog(
            self.project, self.project_path, self, registry=self.registry,
            live_test_enabled=self.runtime_command_island.live_test_enabled(),
        )
        accepted = dialog.exec() == QDialog.Accepted
        if not accepted and not dialog.open_resource_id:
            return
        if self.active_document is not document or document_fingerprint(self.project) != before:
            QMessageBox.warning(self, "配置已变化", "原文档已变化，未应用预算。")
            return
        if not self._allow_destructive_edit("修改运行配置与预算"):
            return
        if not accepted:
            self._open_resource_details_inspector(dialog.open_resource_id)
            return
        if document_fingerprint(dialog.candidate) == before:
            return
        self._begin_edit("修改运行配置与预算")
        document.project = dialog.candidate
        self._mark_dirty("运行配置已更新，后续运行使用新快照；请保存以保留修改。")
        self._refresh_project_views("运行配置已更新，可撤销。")

    def run_resource_audit_current_project(self) -> None:
        """Run Resource Audit for the current Blueprint v2 project and show it in Qt."""
        try:
            project_path = self._project_path_for_resource_tools()
            report = audit_project_resources(project_path, strict_missing=False)
            write_resource_audit(report, output_dir="runs/latest")
            self.runtime_debug.load_debug_surface_from_dir("runs/latest", raise_tab=False)
            self.runtime_debug.resource_audit_text.setPlainText(render_resource_audit_text(report))
            self.project_diagnostics.focus_widget(self.runtime_debug.resource_audit_text)
            if report.ok:
                self.status.showMessage(
                    f"资源审计完成：errors={len(report.errors)} warnings={len(report.warnings)}",
                    6000,
                )
            else:
                self.status.showMessage(
                    f"资源审计发现错误：errors={len(report.errors)} warnings={len(report.warnings)}",
                    8000,
                )
        except Exception as exc:
            self.runtime_debug.show_error_report("资源审计失败", f"[ERROR] resource-audit failed:\n{exc}")
            self.status.showMessage("资源审计失败，详见底部调试 Dock", 8000)

    def run_project_bundle_self_test_ui(self) -> None:
        """Run the deterministic Project Bundle self-test and show the manifest surface."""
        try:
            manifest, issues = run_project_bundle_self_test(Path("."))
            self.runtime_debug.load_debug_surface_from_dir("runs/latest", raise_tab=False)
            self.project_diagnostics.focus_widget(self.runtime_debug.project_bundle_text)
            error_count = len([issue for issue in issues if getattr(issue, "severity", "") == "ERROR"])
            warning_count = len([issue for issue in issues if getattr(issue, "severity", "") == "WARN"])
            self.status.showMessage(
                f"Project Bundle 自检完成：files={len(manifest.get('files', []))} "
                f"missing_files={len(manifest.get('missing_files', []))} errors={error_count} warnings={warning_count}",
                8000,
            )
        except Exception as exc:
            self.runtime_debug.show_error_report("Project Bundle 自检失败", f"[ERROR] project-bundle --self-test failed:\n{exc}")
            self.status.showMessage("Project Bundle 自检失败，详见底部调试 Dock", 8000)

    def export_current_project_bundle_ui(self) -> None:
        """Export the current project into runs/latest/ui_project_bundle and show manifest."""
        try:
            project_path = self._project_path_for_resource_tools()
            output = Path("runs/latest") / "ui_project_bundle"
            manifest, audit = export_project_bundle(project_path, output, strict_missing=False)
            # Also keep the latest audit files at runs/latest root so the Resource
            # Audit tab and project-bundle manifest tab can be read together.
            write_resource_audit(audit, output_dir="runs/latest")
            self.runtime_debug.load_debug_surface_from_dir("runs/latest", raise_tab=False)
            self.project_diagnostics.focus_widget(self.runtime_debug.project_bundle_text)
            self.status.showMessage(
                f"当前蓝图 Bundle 已导出：files={len(manifest.get('files', []))} "
                f"missing_files={len(manifest.get('missing_files', []))} -> {output}",
                8000,
            )
        except Exception as exc:
            self.runtime_debug.show_error_report("导出 Project Bundle 失败", f"[ERROR] project-bundle export failed:\n{exc}")
            self.status.showMessage("导出 Project Bundle 失败，详见底部调试 Dock", 8000)


    def _open_local_path_for_resource_surface(self, path: Path, *, missing_title: str = "路径不存在") -> bool:
        """Open a local file/folder used by the V4.18.2 Resource Manager action surface."""
        path = Path(path)
        if not path.exists():
            self.runtime_debug.show_error_report(missing_title, f"[WARN] 路径不存在：{path}")
            self.status.showMessage(f"路径不存在：{path}", 8000)
            return False
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))
        self.status.showMessage(f"已打开：{path}", 6000)
        return True

    def _latest_project_bundle_manifest_for_ui(self) -> Path | None:
        base = Path("runs/latest")
        candidates = [
            base / "ui_project_bundle" / "project_bundle_manifest.json",
            base / "project_bundle_self_test" / "project_bundle_manifest.json",
            base / "project_bundle" / "project_bundle_manifest.json",
            base / "project_bundle_manifest.json",
        ]
        for path in candidates:
            if path.exists():
                return path
        try:
            matches = sorted(base.glob("**/project_bundle_manifest.json"), key=lambda item: str(item))
        except Exception:
            matches = []
        return matches[0] if matches else None

    def open_resource_audit_report_ui(self) -> None:
        """Open runs/latest/resource_audit.txt from the V4.18.2 action surface."""
        path = Path("runs/latest/resource_audit.txt")
        if not path.exists():
            self.run_resource_audit_current_project()
        self._open_local_path_for_resource_surface(path, missing_title="Resource Audit 报告不存在")

    def open_project_bundle_manifest_ui(self) -> None:
        """Open the latest project_bundle_manifest.json known to the Resource Manager surface."""
        manifest = self._latest_project_bundle_manifest_for_ui()
        if manifest is None:
            self.run_project_bundle_self_test_ui()
            manifest = self._latest_project_bundle_manifest_for_ui()
        if manifest is None:
            self.runtime_debug.show_error_report("Project Bundle Manifest 不存在", "[WARN] 未找到 project_bundle_manifest.json。请先运行 Bundle 自检或导出当前蓝图 Bundle。")
            self.status.showMessage("未找到 Project Bundle Manifest", 8000)
            return
        self._open_local_path_for_resource_surface(manifest, missing_title="Project Bundle Manifest 不存在")

    def open_project_bundle_output_dir_ui(self) -> None:
        """Open the latest Project Bundle output directory from the V4.18.2 action surface."""
        base = Path("runs/latest")
        candidates = [
            base / "ui_project_bundle",
            base / "project_bundle_self_test",
            base / "project_bundle",
        ]
        folder = next((path for path in candidates if path.exists()), None)
        if folder is None:
            self.export_current_project_bundle_ui()
            folder = next((path for path in candidates if path.exists()), None)
        if folder is None:
            self.runtime_debug.show_error_report("Project Bundle 输出目录不存在", "[WARN] 未找到 Bundle 输出目录。请先导出当前蓝图 Bundle。")
            self.status.showMessage("未找到 Project Bundle 输出目录", 8000)
            return
        self._open_local_path_for_resource_surface(folder, missing_title="Project Bundle 输出目录不存在")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "capture_preview_overlay"):
            self.capture_preview_overlay.update_position()


    def closeEvent(self, event) -> None:  # noqa: N802
        self.cancel_scheduled_run()
        replay = getattr(self, "_l2_replay_dialog", None)
        if replay is not None and replay.worker is not None:
            replay.close()
            self.status.showMessage("正在取消录像回放，清理完成后可关闭。", 5000)
            event.ignore()
            return
        if self._cancel_computer_use():
            self.status.showMessage("正在结束 Computer Use，等待终态后可关闭。", 5000)
            event.ignore()
            return
        if not self.runtime_debug.failure_repair.stop_proposal():
            event.ignore()
            return
        if self._runtime_worker_is_running():
            QMessageBox.warning(
                self,
                "运行中无法退出",
                "Runtime Worker 仍在运行。请先停止或取消运行，再退出 Automation Studio。",
            )
            event.ignore()
            return
        for document in self.document_manager.documents:
            if not self._confirm_close_document(document, "退出 Automation Studio"):
                event.ignore()
                return
        workspace_document = self._current_workspace_document()
        if (
            workspace_document is not None
            and not self._confirm_close_workspace_document(
                workspace_document,
                "退出 Automation Studio",
            )
        ):
            event.ignore()
            return
        self._save_workspace_layout()
        held_snapshot = getattr(self, "_repair_snapshot_path", "")
        if held_snapshot:
            Path(held_snapshot).unlink(missing_ok=True)
            self._repair_snapshot_path = ""
        if hasattr(self, "run_monitor"):
            self.run_monitor.set_main_window_hidden(False)
            self.run_monitor.hide()
        tray = getattr(self, "_system_tray", None)
        if tray is not None:
            tray.hide()
        hotkey_manager = getattr(self, "_global_hotkey_manager", None)
        if hotkey_manager is not None:
            hotkey_manager.close()
        for reader_attr in ("_task_continuity_reader", "_task_continuity_detail_reader"):
            reader = getattr(self, reader_attr, None)
            if reader is not None:
                reader.close()
        event.accept()

    def reload_project(self) -> None:
        document = self.active_document
        if self._blueprint_sync_run_active():
            self.status.showMessage("运行中不可重新加载蓝图，请先停止运行", 8000)
            return
        if document.external_disk_sha256:
            if document.dirty and QMessageBox.question(
                self, "重新加载当前标签", "从磁盘重新加载并丢弃当前画布的未保存编辑？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
        elif not self._confirm_discard_unsaved("重新加载当前标签"):
            return
        if document is not self.active_document or self._blueprint_sync_run_active():
            return
        if not self.project_path:
            self._refresh_project_views("内存项目已刷新")
            return
        path = self.project_path
        try:
            project = load_blueprint_v2(path)
        except Exception as exc:
            QMessageBox.critical(self, "重新加载失败", f"无法重新加载：\n{path}\n\n{exc}")
            return
        self._set_current_project(project, project_path=path, dirty=False, message=f"已重新加载：{path}")
        self._refresh_ancestor_definition_projections(document)
        self._check_external_blueprint_changes(refresh=True)

    def validate_current_project(self) -> None:
        result = validate_blueprint_authoring_document(
            self.project,
            self.registry,
            source_path=self.project_path,
            execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
        )
        self.runtime_debug.show_validation(result)
        if result.ok:
            self.status.showMessage("验证通过：结果已写入底部调试 Dock", 5000)
        else:
            self.status.showMessage(f"验证失败：{len(result.errors)} 个错误，详见底部调试 Dock", 8000)

    def compile_preview(self) -> None:
        try:
            has_subblueprint_calls = any(node.spec == "subblueprint.call" for node in self.project.nodes)
            plan = compile_blueprint_authoring_preview(
                self.project,
                self.registry,
                source_path=self.project_path,
                include_legacy_subblueprint_call_plan=has_subblueprint_calls,
                execution_context=EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
            )
        except Exception as exc:
            self.runtime_debug.show_error_report("编译预览失败", f"[ERROR] 编译失败：\n{exc}")
            self.status.showMessage("编译预览失败，详见底部调试 Dock", 8000)
            return
        self.runtime_debug.show_runtime_plan_summary(plan)
        project_resource_count = len(self.project.resources)
        runtime_resource_count = len(plan.resources)
        resource_node_count = sum(
            1 for resource in plan.resources
            if str(resource.source).startswith("blueprint_v2_resource_node")
        )
        self.status.showMessage(
            "RuntimePlan 预览："
            f"节点={len(plan.nodes)} 连线={len(plan.edges)} "
            f"运行资源={runtime_resource_count} 项目资源={project_resource_count} "
            f"资源节点={resource_node_count} 监视器={len(plan.watchers)} "
            f"子蓝图调用计划={len(plan.subblueprint_calls)}"
            + ("（仅计划，不可执行）" if plan.subblueprint_calls else ""),
            8000,
        )

    def _begin_runtime_document_binding(self, label: str = "运行") -> RunDocumentBinding:
        document = self.active_document
        binding = RunDocumentBinding(
            document_id=document.document_id,
            project_name=document.project.name,
            project_path=document.project_path,
            canvas=document.canvas,
            started_at_ms=int(time.time() * 1000),
            label=str(label or "运行"),
            active=True,
            authoring_fingerprint=BlueprintAuthoringRevision.capture(document.project).presentation_fingerprint,
            definition_fingerprints=self._debug_definition_fingerprints(document),
            run_id=str(getattr(self, '_runtime_worker_run_id', '') or ''),
        )
        self._runtime_document_binding = binding
        self.final_workbench_shell.run_failure_notice.hide()
        self.runtime_debug.clear_critical_failure()
        self._critical_failure_binding = None
        self.run_monitor.set_project_context(binding.project_name, binding.project_path_text)
        self._refresh_same_space_mode_projection()
        self._update_document_tab(document)
        return binding

    def _debug_definition_fingerprints(self, document: BlueprintDocument) -> dict[str, str]:
        """Bind saved child definitions at run start; navigation never compiles."""
        fingerprints = {}
        pending = [(document.project, document.project_path)]
        seen = set()
        while pending:
            project, path = pending.pop()
            key = normalize_blueprint_path(path)
            if key in seen: continue
            seen.add(key)
            for projection in project_canonical_instances_for_authoring(project, self.registry, source_path=path).values():
                if projection.saved_definition is None or projection.definition_path is None: continue
                key = normalize_blueprint_path(projection.definition_path)
                fingerprints[key] = BlueprintAuthoringRevision.capture(projection.saved_definition).presentation_fingerprint
                pending.append((projection.saved_definition, projection.definition_path))
        return fingerprints

    def _resolve_critical_failure_target(self, view, binding, info):
        """Read the same source identities both when offering and performing navigation."""
        if binding is None:
            return None, "运行来源未绑定", "UNRESOLVED"
        if view.run_id != binding.run_id:
            return None, "Run ID 不匹配", "UNRESOLVED"
        root = self.document_manager.get(binding.document_id)
        if root is None:
            return None, "原运行蓝图文档已关闭，无法安全跳转。", "UNRESOLVED"
        current_fingerprint = BlueprintAuthoringRevision.capture(root.project).presentation_fingerprint
        if current_fingerprint != binding.authoring_fingerprint:
            return (None, "当前蓝图与运行时版本不同，无法安全跳转。图中标记来自运行时版本。",
                f"UNRESOLVED expected={binding.authoring_fingerprint} current={current_fingerprint}")
        project, path = root.project, root.project_path
        steps = []
        for instance_id in filter(None, info['instance_path'].split('/')):
            projections = project_canonical_instances_for_authoring(project, self.registry, source_path=path,
                definition_overrides=self._open_definition_overrides())
            projection = projections.get(instance_id)
            if projection is None or not projection.resolved or projection.definition is None:
                return None, "子蓝图实例无法解析，不能安全跳转。", "UNRESOLVED"
            expected = binding.definition_fingerprints.get(normalize_blueprint_path(projection.definition_path))
            opened = self.document_manager.find_by_path(projection.definition_path)
            current = opened.project if opened is not None else projection.definition
            if expected != BlueprintAuthoringRevision.capture(current).presentation_fingerprint:
                return None, "子蓝图内容已改变或未绑定，无法安全跳转。", "UNRESOLVED"
            steps.append(instance_id)
            project, path = current, projection.definition_path
        if info['definition_document_id'] and steps and projection.definition_document_id != info['definition_document_id']:
            return None, "子蓝图身份与运行时不同，无法安全跳转。", "UNRESOLVED"
        source_node = next((node for node in project.nodes if node.id == info['node_id']), None)
        if source_node is None:
            return None, "该版本中找不到故障节点，无法安全跳转。", "UNRESOLVED"
        return (root, steps, source_node), "", "SOURCE_MATCHED"

    def locate_critical_failure(self) -> None:
        from automation_studio.same_canvas_runtime_projection import project_critical_failure
        view = self.runtime_debug._critical_failure_view
        if view is None:
            return
        binding = self._critical_failure_binding
        notice = self.final_workbench_shell.run_failure_notice

        def unresolved(reason, source_status="UNRESOLVED"):
            self.runtime_debug.show_critical_failure(view, source_status=source_status + '：' + reason,
                navigation_message=reason, navigation_allowed=False)
            if not notice.isHidden():
                notice.present(notice.title.text(), reason, can_locate=False)
            self.status.showMessage(f"关键故障定位：{reason}", 9000)

        info = project_critical_failure(view)
        if info['status'] != 'CONFIRMED':
            unresolved("未能确认故障节点")
            return
        target, error, source_status = self._resolve_critical_failure_target(view, binding, info)
        if target is None:
            unresolved(error, source_status)
            return
        root, steps, source_node = target
        node_name = source_node.title or self.registry.get(source_node.spec).label
        self.document_workspace.activate_document(root.document_id)
        prefix = []
        for instance_id in steps:
            scale = self.canvas.transform().m11()
            prefix.append(instance_id)
            opened = self.open_subblueprint_from_instance(instance_id, instance_path='/'.join(prefix), fit_view=False)
            if opened is None:
                unresolved('子蓝图文档未能打开'); return
            self.canvas.resetTransform(); self.canvas.scale(scale, scale)
        target = self.active_document
        from automation_studio.same_canvas_runtime_projection import build_same_canvas_runtime_projection
        projection = build_same_canvas_runtime_projection(view)
        if steps:
            # The same exact instance's readonly decorations in its definition
            # tab; other instances sharing that definition must not be merged.
            projection = replace(projection,
                object_decorations=tuple(replace(d, hierarchical_id=d.source_node_id)
                    for d in projection.object_decorations if d.instance_path == info['instance_path']),
                instance_decorations=(), edge_decorations=tuple(replace(e,
                    source_hierarchical_id=e.source_hierarchical_id[len(info['instance_path'])+1:],
                    target_hierarchical_id=e.target_hierarchical_id[len(info['instance_path'])+1:])
                    for e in projection.edge_decorations if
                    e.source_hierarchical_id.startswith(info['instance_path']+'/') and
                    e.target_hierarchical_id.startswith(info['instance_path']+'/')),
                fault_origin_hierarchical_id=info['node_id'])
        target.canvas.apply_same_canvas_runtime_projection(projection)
        target.canvas.select_node(info['node_id'], center=True)
        port = info.get('target_port') or (info.get('source_port') if info['kind'] == 'ROUTE_TERMINATED' else '')
        port_status = ''
        if port:
            located = target.canvas.focus_runtime_port(info['node_id'], port,
                'input' if info.get('target_port') else 'output')
            port_status = ' · 端口已定位' if located else ' · 端口无法确认'
        self.status.showMessage(f"已定位关键故障：{info['hierarchical_id']}{port_status}", 9000)
        self.runtime_debug.show_critical_failure(view, source_status='SOURCE_MATCHED',
            navigation_message=f"已定位到 {info['hierarchical_id']}（{node_name}）{port_status}")

    def _runtime_event_callback(
        self, label: str = "运行", binding: RunDocumentBinding | None = None
    ):
        owner = binding or self._begin_runtime_document_binding(label)

        def _callback(event: dict[str, Any]) -> None:
            event_name = str(event.get("event", "") or "")
            node_id = str(event.get("node_id", "") or "")
            run_id = str(event.get("run_id", "") or "")
            state = str(event.get("state", "") or "")
            detail = str(event.get("detail", "") or "")
            canvas = owner.canvas
            if event_name == "run_started":
                canvas.clear_runtime_highlights()
                self.runtime_debug.append_log(f"[RUN] {label}开始：run_id={run_id or '-'} state={state or '-'} {detail}".rstrip())
                self.status.showMessage(f"{label}中：{owner.project_name} run_id={run_id or '-'}", 2000)
            elif event_name == "node_enter" and node_id:
                canvas.mark_runtime_node_enter(node_id)
                self.runtime_debug.append_log(f"[NODE] enter {node_id}")
                self.status.showMessage(f"{label}中：{owner.project_name} / {node_id} run_state={state or '-'}", 2000)
            elif event_name == "node_wait" and node_id:
                self.runtime_debug.append_log(f"[NODE] wait {node_id} {detail}".rstrip())
                self.status.showMessage(f"{label}中：{node_id} 正在等待 {detail}", 2000)
            elif event_name == "state_transition" and node_id:
                self.runtime_debug.append_log(f"[STATE] transition {node_id} {detail}".rstrip())
                self.status.showMessage(f"{label}状态转移：{detail}", 3000)
            elif event_name == "state_assert" and node_id:
                self.runtime_debug.append_log(f"[STATE] assert {node_id} {detail}".rstrip())
                self.status.showMessage(f"{label}状态断言：{detail}", 3000)
            elif event_name == "run_finished":
                self.runtime_debug.append_log(f"[RUN] {label}结束：run_id={run_id or '-'} state={state or '-'} {detail}".rstrip())
                self.status.showMessage(f"{label}结束：{owner.project_name} run_state={state or '-'}", 5000)
            self.runtime_debug.show_overview(
                f"{label}概览",
                [
                    f"项目：{owner.project_name}",
                    f"状态：{state or event_name or '-'}",
                    f"当前节点：{node_id or '-'}",
                    f"Run ID：{run_id or '-'}",
                    f"最近事件：{event_name or '-'} {detail}".rstrip(),
                ],
                raise_tab=False,
            )
            if hasattr(self, "run_monitor"):
                self.run_monitor.handle_runtime_event(dict(event or {}), label=label)
            if hasattr(self, "runtime_command_island"):
                self.runtime_command_island.handle_runtime_event(dict(event or {}), label=label)
            if hasattr(self, "final_workbench_shell"):
                self.final_workbench_shell.set_runtime_summary(
                    running=event_name != "run_finished",
                    label=label,
                    state=state or event_name or "idle",
                    run_id=run_id,
                    current_node=node_id,
                )
            if (
                hasattr(self, "task_spatial_workspace")
                and self.final_workbench_shell.is_spatial_task_workspace_visible()
                and owner.document_id == self.active_document.document_id
            ):
                self.task_spatial_workspace.update_runtime_live(
                    running=event_name != "run_finished",
                    state=state or event_name or "idle",
                    run_id=run_id,
                    current_node=node_id,
                )
            QApplication.processEvents()
        return _callback

    def _mark_runtime_result_on_canvas(
        self, result: Any, binding: RunDocumentBinding | None = None
    ) -> None:
        owner = binding or self._runtime_document_binding
        canvas = owner.canvas if owner is not None else self.canvas
        state = str(getattr(result, "run_state", "") or ("completed" if getattr(result, "ok", False) else "failed"))
        visited = list(getattr(result, "visited", []) or [])
        canvas.mark_runtime_finished(visited, state)
        if hasattr(self, "runtime_command_island"):
            self.runtime_command_island.set_runtime_state(
                running=False,
                label=(owner.label if owner is not None else "运行"),
                state=state,
            )
        if hasattr(self, "final_workbench_shell"):
            self.final_workbench_shell.set_runtime_summary(
                running=False,
                label=(owner.label if owner is not None else "运行"),
                state=state,
                run_id=str(getattr(result, "run_id", "") or ""),
            )
        if hasattr(self, "task_spatial_workspace"):
            self.task_spatial_workspace.update_runtime_live(
                running=False,
                state=state,
                run_id=str(getattr(result, "run_id", "") or ""),
                current_node="",
                battle_report=self._current_document_battle_report(),
            )
        if owner is not None:
            owner.active = False
            document = self.document_manager.get(owner.document_id)
            if document is not None:
                self._update_document_tab(document)


    def _set_runtime_worker_busy_ui(
        self,
        *,
        running: bool,
        label: str = "",
        state: str = "",
        stop_requested: bool | None = None,
        cancel_requested: bool | None = None,
        pause_requested: bool | None = None,
    ) -> None:
        """Update Runtime Worker busy/control UI on the GUI thread.

        V4.19.3 Runtime Worker Pause / Resume Cooperative Controls v0.1.
        This method is UI state only: it disables duplicate worker starts and
        exposes stop/cancel/pause/resume request buttons, but never changes
        Runner or RuntimePlan semantics.
        """
        label = str(label or getattr(self, "_runtime_worker_label", "") or "-")
        if stop_requested is None:
            stop_requested = bool(getattr(self, "_runtime_worker_stop_requested", False))
        if cancel_requested is None:
            cancel_requested = bool(getattr(self, "_runtime_worker_cancel_requested", False))
        if pause_requested is None:
            pause_requested = bool(getattr(self, "_runtime_worker_pause_requested", False))
        self._runtime_worker_ui_state = str(state or ("running" if running else "idle"))
        if hasattr(self, "runtime_debug"):
            self.runtime_debug.failure_repair.setEnabled(not running)
            self.runtime_debug.skill_review.setEnabled(not running)
            try:
                self.runtime_debug.set_runtime_worker_state(
                    running=bool(running),
                    label=label,
                    state=str(state or ("running" if running else "idle")),
                    stop_requested=bool(stop_requested),
                    cancel_requested=bool(cancel_requested),
                    pause_requested=bool(pause_requested),
                )
            except Exception:
                pass
        if hasattr(self, "run_monitor"):
            self.run_monitor.set_runtime_state(
                running=bool(running),
                label=label,
                state=self._runtime_worker_ui_state,
            )
            if self._workspace_mode is WorkspaceMode.RUN:
                self.show_run_monitor_window()
        if hasattr(self, "runtime_command_island"):
            self.runtime_command_island.set_runtime_state(
                running=bool(running),
                label=label,
                state=self._runtime_worker_ui_state,
            )
        if hasattr(self, "final_workbench_shell"):
            view = getattr(self, "_runtime_worker_view_model", None)
            self.final_workbench_shell.set_runtime_summary(
                running=bool(running),
                label=label,
                state=self._runtime_worker_ui_state,
                run_id=str(
                    getattr(view, "run_id", "")
                    or getattr(self, "_runtime_worker_run_id", "")
                    or ""
                ),
            )
        finalizing = self._runtime_worker_ui_state.startswith("finalizing")
        if getattr(self, "stop_worker_action", None) is not None:
            self.stop_worker_action.setEnabled(bool(running and not finalizing and not stop_requested and not cancel_requested))
        if getattr(self, "cancel_worker_action", None) is not None:
            self.cancel_worker_action.setEnabled(bool(running and not finalizing and not cancel_requested))
        if getattr(self, "pause_worker_action", None) is not None:
            self.pause_worker_action.setEnabled(bool(running and not finalizing and not pause_requested and not stop_requested and not cancel_requested))
        if getattr(self, "resume_worker_action", None) is not None:
            self.resume_worker_action.setEnabled(bool(running and not finalizing and pause_requested and not stop_requested and not cancel_requested))
        self._refresh_same_space_mode_projection()

    def _runtime_worker_state_snapshot(self) -> dict[str, Any]:
        thread = getattr(self, "_runtime_worker_thread", None)
        request = getattr(self, "_runtime_worker_request", None)
        view = getattr(self, "_runtime_worker_view_model", None)
        lifecycle = str(getattr(view, "lifecycle_state", "") or "")
        return {
            "schema_version": "canonical_application_qt_worker_state_v0_1",
            "canonical_application_entry": True,
            "run_id": str(getattr(self, "_runtime_worker_run_id", "") or ""),
            "view_revision": int(getattr(view, "revision", -1) if view is not None else -1),
            "lifecycle_state": lifecycle,
            "terminal": bool(getattr(view, "terminal", False)) if view is not None else False,
            "terminal_reason": str(getattr(view, "terminal_reason", "") or "") if view is not None else "",
            "running": bool(thread is not None and thread.isRunning()),
            "label": str(getattr(self, "_runtime_worker_label", "") or ""),
            "state": str(getattr(self, "_runtime_worker_ui_state", "idle") or "idle"),
            "stop_requested": bool(getattr(self, "_runtime_worker_stop_requested", False)),
            "cancel_requested": bool(getattr(self, "_runtime_worker_cancel_requested", False)),
            "pause_requested": bool(getattr(self, "_runtime_worker_pause_requested", False)),
            "started_at_ms": int(getattr(self, "_runtime_worker_started_at_ms", 0) or 0),
            "source_run_path": str(getattr(request, "source_run_path", "") or "") if request is not None else "",
            "mutable_runcontrol_exposed": False,
            "direct_runner_fallback": False,
            "qt_service_materialization": False,
        }

    def _runtime_worker_is_running(self) -> bool:
        # The carrier remains owned until its queued Qt cleanup completes.
        # Starting a second Run at isRunning()==False let the previous cleanup
        # erase that new carrier before its Canonical execution was terminal.
        return getattr(self, "_runtime_worker_thread", None) is not None

    def _task_continuity_identity(self) -> dict[str, Any]:
        document = self.active_document
        source = str(Path(document.project_path).resolve()) if document.project_path is not None else ""
        return {"task_id": source or "unsaved:" + document.document_id,
            "goal_ref": str(document.project.meta.get("goal_ref", "")),
            "goal_revision": str(document.project.meta.get("goal_revision", "")),
            "task_source": {"document_path": source, "document_id": document.document_id,
                "document_name": document.project.name, "dirty": document.dirty,
                "identity_scope": "SAVED_PATH" if source else "UNSAVED_DOCUMENT_SESSION"}}

    def _open_run_health_replay(self) -> None:
        self.open_l2_replay_dialog()
        source = getattr(self, "_run_health_blueprint", "")
        if source and Path(source).is_file() and self._l2_replay_dialog.worker is None:
            self._l2_replay_dialog.blueprint.setText(source)

    def open_run_storage_dialog(self) -> None:
        from automation_studio.ui_qt.dialogs.run_storage_dialog import RunStorageDialog

        dialog = RunStorageDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def refresh_run_storage_settings(self) -> None:
        self._run_output_dir = resolve_canonical_run_output_dir()
        self._compress_canonical_evidence = load_run_storage_settings().compress_canonical_evidence
        self.runtime_debug.load_debug_surface_from_dir(self._run_output_dir, raise_tab=False)

    def open_l2_replay_dialog(self) -> None:
        from automation_studio.ui_qt.dialogs.l2_replay_dialog import L2ReplayDialog

        dialog = getattr(self, "_l2_replay_dialog", None)
        if dialog is None:
            dialog = self._l2_replay_dialog = L2ReplayDialog(self)
        dialog.sync_current_document()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def open_bandit_trial_blueprint(self, trial) -> bool:
        trial.arm.verify()
        document = self.load_project(trial.arm.blueprint)
        if document is None:
            return False
        if document.dirty:
            saved = load_blueprint_v2(trial.arm.blueprint).to_dict()
            opened = document.project.to_dict()
            # Workbench can assign an editing identity when opening a legacy file.
            for key in PROJECT_EDITING_IDENTITY_TOP_LEVEL_KEYS:
                if key not in saved:
                    opened.pop(key, None)
            if opened != saved:
                return False
        self._pending_bandit_trial = (document.document_id, trial, self._current_repair_revision())
        return True

    def open_mcp_registry_dialog(self) -> None:
        from automation_studio.ui_qt.dialogs.mcp_registry_dialog import McpRegistryDialog

        dialog = McpRegistryDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def open_computer_use_dialog(self) -> None:
        from automation_studio.ui_qt.computer_use_app import create_computer_use_dialog

        dialog = getattr(self, "_computer_use_dialog", None)
        if dialog is None:
            try:
                dialog = create_computer_use_dialog(self, application=get_canonical_application_run_service())
            except (OSError, ValueError) as exc:
                self.status.showMessage(f"无法打开 Computer Use：{exc}", 8000)
                return
            self._computer_use_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _cancel_computer_use(self) -> bool:
        dialog = getattr(self, "_computer_use_dialog", None)
        return bool(dialog is not None and dialog.cancel_active())

    def open_safety_recovery_dialog(self) -> None:
        from automation_studio.ui_qt.widgets.safety_recovery_dialog import create_canonical_safety_recovery_dialog

        dialog = create_canonical_safety_recovery_dialog(self, get_canonical_application_run_service())
        if dialog.exec():
            self.refresh_task_continuity(background=True)
            self.status.showMessage("已完成人工安全恢复；后续运行将按全新请求与授权启动。", 6000)

    def _apply_task_continuity_read(self, payload: object) -> None:
        if not isinstance(payload, tuple) or len(payload) != 2:
            return
        safety_snapshot, snapshot = payload
        self.runtime_debug.set_safety_quarantine_state(safety_snapshot)
        self.runtime_debug.show_task_continuity(snapshot)

    def _handle_task_continuity_read_failed(self, exc: object) -> None:
        self.runtime_debug.task_continuity_text.setPlainText(
            f"任务历史读取失败：{type(exc).__name__}: {exc}"
        )

    def _apply_task_continuity_step_detail(self, detail: object) -> None:
        self.runtime_debug.show_task_continuity_step_detail(detail if isinstance(detail, dict) else None)

    def _handle_task_continuity_step_detail_failed(self, exc: object) -> None:
        self.runtime_debug.show_task_continuity_step_detail({"error": f"{type(exc).__name__}: {exc}"})

    def refresh_task_continuity(self, query: dict[str, Any] | None = None, *, background: bool = False) -> None:
        from automation_studio.resident_run_journal import blueprint_document_sha256
        identity = self._task_continuity_identity()
        saved = bool(identity["task_source"]["document_path"])
        params = dict(query) if isinstance(query, dict) else self.runtime_debug.continuity_query_params()
        document_sha256 = blueprint_document_sha256(self.project) if saved else ""

        def _read() -> tuple[dict[str, Any], dict[str, Any]]:
            service = get_canonical_application_run_service()
            safety_snapshot = service.application_safety_snapshot()
            snapshot = service.task_continuity_page_snapshot(
                task_id=identity["task_id"] if saved else "",
                document_sha256=document_sha256,
                goal_revision=identity["goal_revision"] if saved else "",
                source_owner=str(params.get("source_owner", "") or ""),
                run_id=str(params.get("run_id", "") or ""),
                page=int(params.get("page", 1) or 1),
                page_size=int(params.get("page_size", 50) or 50),
                step_filter=str(params.get("step_filter", "all") or "all"),
                node_query=str(params.get("node_query", "") or ""),
            )
            snapshot["current_document"] = identity
            return safety_snapshot, snapshot

        if background and hasattr(self, "_task_continuity_reader"):
            self._task_continuity_reader.request(_read)
            return
        try:
            self._apply_task_continuity_read(_read())
        except Exception as exc:
            self._handle_task_continuity_read_failed(exc)

    def load_task_continuity_step_detail(self, payload: dict[str, Any], *, background: bool = False) -> None:
        if not isinstance(payload, dict):
            return
        request = dict(payload)

        def _read() -> dict[str, Any] | None:
            service = get_canonical_application_run_service()
            return service.task_continuity_step_detail(
                owner=str(request.get("owner", "") or ""),
                run_id=str(request.get("run_id", "") or ""),
                ordinal=request.get("ordinal"),
                tick_index=request.get("tick_index"),
                node_id=str(request.get("node_id", "") or ""),
            )

        if background and hasattr(self, "_task_continuity_detail_reader"):
            self._task_continuity_detail_reader.request(_read)
            return
        try:
            self._apply_task_continuity_step_detail(_read())
        except Exception as exc:
            self._handle_task_continuity_step_detail_failed(exc)

    def _prepare_canonical_product_run_path(self) -> tuple[Path, str]:
        """Return one saved Blueprint path for the canonical application entry.

        Clean saved documents run in place. Dirty or unsaved documents are
        snapshotted without compiling in Qt. Saved-project snapshots stay beside
        the original file so relative resource paths keep their normal base.
        """
        document = self.active_document
        if document.project_path is not None and not document.dirty:
            return Path(document.project_path).resolve(), ""
        base_dir = (
            Path(document.project_path).resolve().parent
            if document.project_path is not None
            else self._run_output_dir.resolve()
        )
        base_dir.mkdir(parents=True, exist_ok=True)
        stem = (
            Path(document.project_path).stem
            if document.project_path is not None
            else "unsaved_blueprint"
        )
        snapshot = base_dir / f".{stem}.canonical_run_{uuid.uuid4().hex[:12]}.blueprint_v2.json"
        save_blueprint_v2(document.project, snapshot)
        return snapshot, str(snapshot)

    @staticmethod
    def _finalizing_ui_state(lifecycle_state: str) -> str:
        normalized = str(lifecycle_state or "").strip().lower()
        return {
            "succeeded": "finalizing_succeeded",
            "completed": "finalizing_succeeded",
            "failed": "finalizing_failed",
            "cancelled": "finalizing_cancelled",
            "stopped": "finalizing_stopped",
        }.get(normalized, "finalizing")

    @Slot(object)
    def _handle_runtime_worker_view_model(self, view: Any) -> None:
        if not isinstance(view, ProductRunViewModel):
            return
        expected_run_id = str(getattr(self, "_runtime_worker_run_id", "") or "")
        if expected_run_id and view.run_id != expected_run_id:
            self.runtime_debug.append_log(
                f"[CANONICAL_APP] rejected foreign ViewModel run_id={view.run_id} expected={expected_run_id}"
            )
            return
        previous = getattr(self, "_runtime_worker_view_model", None)
        self._runtime_worker_view_model = view
        self.runtime_debug.show_live_battle_progress(view)
        binding = self._runtime_document_binding
        if binding is not None:
            binding.canvas.apply_product_run_view_model(view)
            request = self._runtime_worker_request
            if (request is not None and request.source_run_path == "qt_main_product_run"
                    and view.lifecycle_state == "RUNNING"
                    and (previous is None or not previous.runner_status.started_at)):
                self._publish_companion_event("run_started", {"blueprint_name": binding.project_name})
        self._record_project_run_summary(view)
        self._refresh_same_space_mode_projection()
        raw_state = str(view.lifecycle_state or "").lower() or "created"
        worker_alive = self._runtime_worker_is_running()
        if view.terminal and worker_alive:
            # Runner is terminal, but RuntimePlanWorker is still committing the
            # journal and generating reports. Keep run controls locked until
            # _handle_runtime_worker_finished / _cleanup_runtime_worker runs.
            state = self._finalizing_ui_state(raw_state)
            running = True
        else:
            state = raw_state
            running = not view.terminal and worker_alive
        self._runtime_worker_ui_state = state
        self._set_runtime_worker_busy_ui(
            running=running,
            label=str(getattr(self, "_runtime_worker_label", "") or "产品运行"),
            state=state,
            stop_requested=self._runtime_worker_stop_requested,
            cancel_requested=self._runtime_worker_cancel_requested,
            pause_requested=(view.lifecycle_state == "PAUSED"),
        )
        if previous is None or previous.lifecycle_state != view.lifecycle_state:
            self.runtime_debug.append_log(
                f"[CANONICAL_APP] run_id={view.run_id} revision={view.revision} "
                f"lifecycle={view.lifecycle_state} terminal_reason={view.terminal_reason or '-'}"
            )
        last_trace_sequence = int(getattr(self, "_runtime_worker_trace_sequence", 0) or 0)
        trace_lines: list[str] = []
        for entry in view.run_trace.entries:
            if entry.sequence <= last_trace_sequence:
                continue
            cause = (
                f" cause=#{entry.caused_by_sequence}"
                if entry.caused_by_sequence is not None
                else ""
            )
            entity = f" entity={entry.entity_id}" if entry.entity_id else ""
            trace_lines.append(
                (
                    f"[RUN_TRACE] #{entry.sequence} {entry.category} {entry.event} "
                    f"phase={entry.phase or '-'} state={entry.state or '-'}"
                    f"{entity}{cause} {entry.detail}"
                ).rstrip()
            )
            last_trace_sequence = max(last_trace_sequence, entry.sequence)
        if trace_lines:
            if hasattr(self.runtime_debug, "append_log_lines"):
                self.runtime_debug.append_log_lines(trace_lines)
            else:
                self.runtime_debug.append_log("\n".join(trace_lines))
            if hasattr(self, "run_monitor"):
                self.run_monitor.append_event("\n".join(trace_lines))
        self._runtime_worker_trace_sequence = last_trace_sequence
        topology = view.runtime_topology
        previous_topology_revision = int(
            getattr(self, "_runtime_worker_topology_revision", 0) or 0
        )
        if topology.revision > previous_topology_revision:
            topology_lines = [
                f"[RUNTIME_TOPOLOGY] revision={topology.revision} "
                f"nodes={len(topology.nodes)} edges={len(topology.edges)} "
                f"stale={topology.stale_subject_count} unknown={topology.unknown_subject_count} "
                f"active_leases={topology.active_frame_lease_count} "
                f"generation_consistent={topology.generation_consistent} "
                f"input_clean={topology.input_ownership_clean}"
            ]
            if view.terminal:
                for item in topology.freshness:
                    topology_lines.append(
                        f"[RUNTIME_FRESHNESS] {item.subject_id} status={item.status} "
                        f"frame={item.frame_id or '-'} age_ms={item.age_ms} "
                        f"max_age_ms={item.max_age_ms} reason={item.reason or '-'}"
                    )
            if hasattr(self.runtime_debug, "append_log_lines"):
                self.runtime_debug.append_log_lines(topology_lines)
            else:
                self.runtime_debug.append_log("\n".join(topology_lines))
            if hasattr(self, "run_monitor"):
                self.run_monitor.append_event("\n".join(topology_lines))
            self._runtime_worker_topology_revision = topology.revision
        if hasattr(self, "run_monitor"):
            self.run_monitor.set_runtime_state(
                running=running,
                label=str(getattr(self, "_runtime_worker_label", "") or "产品运行"),
                state=state,
                detail=str(view.terminal_reason or ""),
            )
        self._refresh_project_navigation_views()

    @Slot(str)
    def _handle_runtime_worker_log(self, message: str) -> None:
        text = str(message or "")
        self.runtime_debug.append_log(text)
        if hasattr(self, "run_monitor"):
            self.run_monitor.append_event(text)

    def _show_terminal_run_diagnostics(self, view: ProductRunViewModel, binding: RunDocumentBinding | None,
                                       *, error_code: str = "") -> dict[str, str]:
        from automation_studio.same_canvas_runtime_projection import project_critical_failure

        self._critical_failure_binding = binding
        notice = self.final_workbench_shell.run_failure_notice
        info = project_critical_failure(view)
        can_locate = False
        navigation_message = ""
        source_status = "已绑定运行文档" if binding is not None else "运行来源未绑定"
        if info["status"] == "CONFIRMED":
            target, navigation_message, source_status = self._resolve_critical_failure_target(view, binding, info)
            can_locate = target is not None
        summary = self.runtime_debug.show_critical_failure(view, source_status=source_status,
            navigation_message=navigation_message, navigation_allowed=can_locate)
        if view.lifecycle_state == "FAILED" and info["status"] != "NOT_FATAL":
            message = "\n".join(part for part in (summary["reason"], summary["suggestion"], navigation_message) if part)
            title = "运行未开始" if summary["conclusion"].startswith("运行未开始") else "运行失败"
            notice.present(f"{title} · {summary['title']}", message, can_locate=can_locate,
                can_open_model_admission=(binding is not None and error_code == "MODEL_RUNTIME_ADMISSION_REQUIRED"))
        else:
            notice.hide()
        return summary

    def _show_run_error_without_receipt(self, title: str, reason: str, detail: str) -> None:
        self._critical_failure_binding = None
        self.runtime_debug.clear_critical_failure()
        self.runtime_debug.show_overview(title, [reason], raise_tab=False)
        self.runtime_debug.show_error_report(title, detail, raise_tab=False)
        self.final_workbench_shell.run_failure_notice.present(title, reason, can_locate=False)

    @Slot(object)
    def _handle_runtime_worker_finished(self, outcome: Any) -> None:
        label = str(getattr(self, "_runtime_worker_label", "") or "产品运行")
        if not isinstance(outcome, CanonicalApplicationRunOutcome):
            self._handle_runtime_worker_failed(
                f"unexpected canonical application outcome: {type(outcome).__name__}"
            )
            return
        if self._runtime_worker_run_id and outcome.run_id != self._runtime_worker_run_id:
            return
        repair = self.runtime_debug.failure_repair
        request = self._runtime_worker_request
        repair.evidence_dir = self._run_output_dir / "repair_proposals"
        repair.set_outcome(outcome, get_canonical_application_run_service(),
            getattr(self, "_runtime_repair_revision", ""), self._current_repair_revision,
            proposal_store=self._blueprint_patch_store if request and not request.cleanup_project_snapshot else None)
        self.runtime_debug.skill_review.set_outcome(outcome, get_canonical_application_run_service())
        self.runtime_debug.task_agenda.accept_outcome(outcome)
        # The review panel remains disabled until the worker finishes cleanup.
        if (repair.snapshot is not None or self.runtime_debug.skill_review.exports.count()) and request is not None and request.cleanup_project_snapshot:
            self._repair_snapshot_path = request.cleanup_project_snapshot
        self._runtime_worker_view_model = outcome.view_model
        reports = getattr(self, "_runtime_worker_reports", {})
        diagnostics_path = str(reports.get("diagnostics_path", ""))
        if request is not None and request.source_run_path == "qt_main_product_run":
            health = reports.get("run_health")
            health_summary = "\n".join(format_run_health(health)[:2]) if health else ""
            lifecycle = outcome.view_model.lifecycle_state
            kind = ("run_stopped" if lifecycle == "CANCELLED" or outcome.receipt.run_state == "stopped"
                    else "run_completed" if outcome.receipt.ok else "run_failed")
            binding = self._runtime_document_binding
            recognition_health = outcome.result.recognition_health if outcome.result is not None else {}
            self._publish_companion_event(kind, {
                "blueprint_name": binding.project_name if binding is not None else self.project.name,
                "health_summary": health_summary,
                **companion_run_event_facts(outcome.receipt.to_dict(), recognition_health),
            })

        # OP3 read-only projection: surface canonical runtime facts without
        # inventing a second Qt execution/admission path.
        output_execution = dict(
            (outcome.service_diagnostics or {}).get("output_transport_execution", {}) or {}
        )
        if output_execution:
            bindings = list(output_execution.get("transport_bindings", []) or [])
            backend_ids = sorted({
                str(item.get("backend_id", "") or "")
                for item in bindings
                if isinstance(item, dict) and str(item.get("backend_id", "") or "")
            })
            output_line = (
                f"[OUTPUT_TRANSPORT] status={output_execution.get('status', '-')} "
                f"backends={','.join(backend_ids) or '-'} "
                f"dispatches={int(output_execution.get('dispatch_count', 0) or 0)} "
                f"success={int(output_execution.get('success_count', 0) or 0)} "
                f"failed={int(output_execution.get('failure_count', 0) or 0)} "
                f"ownership_clean={bool(output_execution.get('ownership_clean', False))} "
                f"terminal_release={bool(output_execution.get('terminal_input_release_confirmed', False))}"
            )
            self.runtime_debug.append_log(output_line)
            if hasattr(self, "run_monitor"):
                self.run_monitor.append_event(output_line)
            for dispatch in list(output_execution.get("dispatches", []) or []):
                if not isinstance(dispatch, dict):
                    continue
                provider_id = str(dispatch.get("external_provider_id", "") or "")
                capability_id = str(dispatch.get("external_capability_id", "") or "")
                if provider_id or capability_id:
                    external_line = (
                        f"[OUTPUT_EXTERNAL_NATIVE] provider={provider_id or '-'} "
                        f"capability={capability_id or '-'} "
                        f"adapter={dispatch.get('external_adapter_id', '') or '-'} "
                        f"phase={dispatch.get('phase', '') or '-'} "
                        f"ok={bool(dispatch.get('ok', False))}"
                    )
                    self.runtime_debug.append_log(external_line)
                    if hasattr(self, "run_monitor"):
                        self.run_monitor.append_event(external_line)
                    break
        binding = self._runtime_document_binding
        if binding is not None:
            binding.canvas.apply_product_run_view_model(outcome.view_model)
        summary = self._show_terminal_run_diagnostics(outcome.view_model, binding,
            error_code=str(outcome.receipt.failure_provenance.get("error_code", "")))
        self._record_project_run_summary(outcome.view_model)
        self._runtime_worker_ui_state = str(outcome.view_model.lifecycle_state or "").lower()
        self._set_runtime_worker_busy_ui(
            running=False,
            label=label,
            state=self._runtime_worker_ui_state,
            stop_requested=self._runtime_worker_stop_requested,
            cancel_requested=self._runtime_worker_cancel_requested,
            pause_requested=False,
        )
        binding = self._runtime_document_binding
        result = outcome.result
        if result is None:
            if binding is not None:
                binding.active = False
                document = self.document_manager.get(binding.document_id)
                if document is not None:
                    self._update_document_tab(document)
            payload = {
                "schema_version": "canonical_application_qt_result_v0_1",
                "run_id": outcome.run_id,
                "ok": outcome.receipt.ok,
                "receipt": outcome.receipt.to_dict(),
                "view_model": {
                    "revision": outcome.view_model.revision,
                    "lifecycle_state": outcome.view_model.lifecycle_state,
                    "terminal_reason": outcome.view_model.terminal_reason,
                    "compile_status": outcome.view_model.compile_status.status,
                    "materialization_status": outcome.view_model.materialization_status.status,
                    "runner_status": outcome.view_model.runner_status.status,
                    "run_trace": outcome.view_model.run_trace.to_dict(),
                    "runtime_topology": outcome.view_model.runtime_topology.to_dict(),
                },
                "direct_runner_fallback": False,
                "mutable_runcontrol_exposed": False,
                "timing_diagnostics_path": diagnostics_path,
                "service_diagnostics": dict(outcome.service_diagnostics or {}),
            }
            self.runtime_debug.show_input_result_json(
                "Canonical Product Run 结果", payload, raise_tab=False,
                evidence_path=reports.get("evidence_path"),
            )
            self.runtime_debug.show_error_report(
                f"{label}失败",
                render_product_failure_diagnostics(outcome.receipt),
                raise_tab=False,
            )
            self.status.showMessage(summary["conclusion"], 10000)
            return

        result.metadata = dict(getattr(result, "metadata", {}) or {})
        result.metadata.update(
            {
                "canonical_application_qt_u0": "qt_u0_atomic_canonical_application_entry_switch_v0_1",
                "canonical_application_view_revision": outcome.view_model.revision,
                "canonical_application_view_lifecycle": outcome.view_model.lifecycle_state,
                "canonical_application_receipt": outcome.receipt.to_dict(),
                "product_run_trace_contract": outcome.view_model.run_trace.contract,
                "product_run_trace_revision": outcome.view_model.run_trace.revision,
                "product_run_terminal_explanation": (
                    outcome.view_model.run_trace.terminal_explanation.to_dict()
                ),
                "runtime_topology_contract": outcome.view_model.runtime_topology.contract,
                "runtime_topology_revision": outcome.view_model.runtime_topology.revision,
                "runtime_topology_node_count": len(outcome.view_model.runtime_topology.nodes),
                "runtime_topology_edge_count": len(outcome.view_model.runtime_topology.edges),
                "runtime_topology_generation_consistent": (
                    outcome.view_model.runtime_topology.generation_consistent
                ),
                "runtime_topology_active_frame_lease_count": (
                    outcome.view_model.runtime_topology.active_frame_lease_count
                ),
                "runtime_worker_state_snapshot": self._runtime_worker_state_snapshot(),
                "runtime_worker_thread": True,
                "runtime_worker_mode": "canonical_application_entry",
                "runtime_worker_source_run_path": str(
                    getattr(self._runtime_worker_request, "source_run_path", "") or ""
                ),
                "runtime_worker_fallback_reason": "",
            }
        )
        self.runtime_debug.show_run_result(result, raise_tab=False)
        self._mark_runtime_result_on_canvas(result, binding)
        payload = {
            "schema_version": "canonical_application_qt_result_v0_1",
            "project": (binding.project_name if binding else self.project.name),
            "document_id": (binding.document_id if binding else self.active_document.document_id),
            "entry_node": outcome.view_model.entry_node,
            "label": label,
            "ok": bool(result.ok) and bool(outcome.receipt.ok),
            "run_id": outcome.run_id,
            "run_state": getattr(result, "run_state", ""),
            "run_elapsed_ms": getattr(result, "run_elapsed_ms", 0),
            # Product-facing result facts from the unique Runner.  Keep these
            # next to the canonical application envelope so copied diagnostics
            # do not hide the actual Recognition -> Target -> Input evidence.
            "visited": list(getattr(result, "visited", []) or []),
            "recognition_results": dict(getattr(result, "recognition_results", {}) or {}),
            "action_targets": dict(getattr(result, "action_targets", {}) or {}),
            "input_results": dict(getattr(result, "input_results", {}) or {}),
            "controller_task_results": dict(getattr(result, "controller_task_results", {}) or {}),
            "data_outputs": dict(getattr(result, "data_outputs", {}) or {}),
            "run_control": dict(getattr(result, "run_control", {}) or {}),
            "view_revision": outcome.view_model.revision,
            "view_lifecycle": outcome.view_model.lifecycle_state,
            "runtime_topology": outcome.view_model.runtime_topology.to_dict(),
            "terminal_reason": outcome.receipt.terminal_reason,
            "terminal_explanation": outcome.view_model.run_trace.terminal_explanation.to_dict(),
            "run_trace_entry_count": len(outcome.view_model.run_trace.entries),
            "run_trace_phase_spans": [
                item.to_dict() for item in outcome.view_model.run_trace.phase_spans
            ],
            "receipt": outcome.receipt.to_dict(),
            "canonical_application_entry": True,
            "direct_runner_fallback": False,
            "mutable_runcontrol_exposed": False,
            "timing_diagnostics_path": diagnostics_path,
            "service_diagnostics": dict(outcome.service_diagnostics or {}),
        }
        self.runtime_debug.show_input_result_json(
            "Canonical Product Run 结果", payload, raise_tab=False,
            evidence_path=reports.get("evidence_path"),
        )
        self.status.showMessage(f"{summary['conclusion']} · {summary['effect']}", 8000)
        if hasattr(self, "self_authoring_panel"):
            self.refresh_self_authoring_learning_status(show_status=False)

    @Slot(str)
    def _handle_runtime_worker_failed(self, message: str) -> None:
        label = str(getattr(self, "_runtime_worker_label", "") or "产品运行")
        self._set_runtime_worker_busy_ui(running=False, label=label, state="failed")
        self._show_run_error_without_receipt(
            "后台运行异常",
            "未收到正式运行结果。请查看技术详情。",
            f"[ERROR] Canonical application worker failed:\n{message}",
        )
        if hasattr(self, "run_monitor"):
            self.run_monitor.set_runtime_state(
                running=False,
                label=label,
                state="failed",
                detail=message,
            )
        binding = self._runtime_document_binding
        request = self._runtime_worker_request
        if request is not None and request.source_run_path == "qt_main_product_run":
            self._publish_companion_event("run_failed", {
                "blueprint_name": binding.project_name if binding is not None else self.project.name,
                "health_summary": "未收到正式运行回执。",
            })
        if binding is not None:
            binding.active = False
            document = self.document_manager.get(binding.document_id)
            if document is not None:
                self._update_document_tab(document)
        self.status.showMessage(f"{label}后台运行失败，详见底部调试 Dock", 10000)
        self._refresh_project_navigation_views()

    def _current_repair_revision(self) -> str:
        from automation_studio.resident_run_journal import blueprint_document_sha256
        return self.active_document.document_id + ":" + blueprint_document_sha256(self.project)

    def _test_reviewed_repair_candidate(self, artifact, review_ref, review_owner) -> None:
        from automation_studio.existing_skill_iterative_edit import reserve_existing_saved_skill_reuse
        if self._runtime_worker_is_running():
            self.runtime_debug.failure_repair.text.appendPlainText("当前仍有运行，不能启动候选验证")
            return
        try:
            ticket = reserve_existing_saved_skill_reuse(artifact,
                application_service=get_canonical_application_run_service(),
                candidate_review_ref=review_ref, review_owner=review_owner, skip_wait=False)
            self._start_runtime_worker(label="已审阅候选干运行", self_check=False, skip_wait=False, reserved_ticket=ticket)
        except Exception as exc:
            self.runtime_debug.failure_repair.text.appendPlainText(str(exc))

    def _start_runtime_worker(
        self,
        *,
        label: str,
        self_check: bool,
        skip_wait: bool,
        result_tab: str = "run",
        source_run_path: str = "qt_product_run",
        execution_mode: str = APPLICATION_MODE_DRY_RUN,
        operator_confirmed_real_input: bool = False,
        reserved_ticket: CanonicalApplicationRunTicket | None = None,
        scheduled_run: WorkbenchScheduledRun | None = None,
    ) -> None:
        """Atomically start one canonical application product run.

        Qt saves an editable snapshot and reserves an immutable ticket. It does
        not compile RuntimePlan, construct RunControl, select Provider/executor,
        or own a direct-Runner fallback.
        """
        del result_tab  # historical UI argument; execution has one product path.
        if self._runtime_worker_is_running():
            QMessageBox.warning(self, "运行中", f"产品运行正在进行：{self._runtime_worker_label or '-'}")
            self.status.showMessage("产品运行已取消：已有 canonical run 正在运行", 8000)
            return
        if self.runtime_debug.failure_repair.thread is not None:
            self.status.showMessage("Brain 修订提案尚未结束，请先完成或取消提案", 6000)
            return
        self._runtime_repair_revision = self._current_repair_revision()
        if reserved_ticket is None:
            old_snapshot = getattr(self, "_repair_snapshot_path", "")
            if old_snapshot:
                Path(old_snapshot).unlink(missing_ok=True)
                self._repair_snapshot_path = ""
        cleanup_snapshot = ""
        bandit_trial = None
        try:
            if scheduled_run is None:
                cleaned_params = self._normalize_strict_port_ui_params()
                if cleaned_params:
                    self.status.showMessage(f"已清理旧版自动连线残留参数 {cleaned_params} 个", 6000)
            request_options = {}
            pending = getattr(self, "_pending_bandit_trial", None)
            if (pending and scheduled_run is None and reserved_ticket is None and execution_mode == APPLICATION_MODE_LIVE_AUTO
                    and operator_confirmed_real_input and pending[0] == self.active_document.document_id):
                self._pending_bandit_trial = None
                bandit_trial = pending[1]
                current_path = self.active_document.project_path
                if (self._current_repair_revision() != pending[2] or current_path is None
                        or Path(current_path).resolve() != bandit_trial.arm.blueprint):
                    raise ValueError("BANDIT_TRIAL_DOCUMENT_CHANGED")
                request_options = bandit_trial.request_options()
            if scheduled_run is not None:
                project_path = scheduled_run.blueprint_path
                request_options = {"expected_source_sha256": scheduled_run.blueprint_sha256,
                                   "expected_dependency_closure": scheduled_run.dependency_closure}
            elif bandit_trial is not None:
                project_path = bandit_trial.arm.blueprint
            elif reserved_ticket is None:
                project_path, cleanup_snapshot = self._prepare_canonical_product_run_path()
            else:
                project_path = Path(reserved_ticket.request.project_path)
            app_request = reserved_ticket.request if reserved_ticket is not None else CanonicalApplicationRunRequest(
                project_path=project_path,
                max_steps=None,
                run_timeout_ms=None,
                self_check=bool(self_check),
                skip_wait=bool(skip_wait),
                execution_mode=str(execution_mode or APPLICATION_MODE_DRY_RUN),
                operator_confirmed_real_input=bool(operator_confirmed_real_input),
                player1_activity_takeover_enabled=bandit_trial is not None,
                **({"source_surface": str(source_run_path or "qt_product_run")} | request_options),
                **self._task_continuity_identity(),
            )
            if reserved_ticket is None and app_request.execution_mode == APPLICATION_MODE_LIVE_AUTO:
                self._refresh_live_run_target(project_path)
            ticket = reserved_ticket if reserved_ticket is not None else reserve_canonical_application_run(app_request)
        except Exception as exc:
            if cleanup_snapshot:
                try:
                    Path(cleanup_snapshot).unlink(missing_ok=True)
                except Exception:
                    pass
            try:
                self.runtime_debug.set_safety_quarantine_state(
                    get_canonical_application_run_service().application_safety_snapshot()
                )
            except Exception:
                pass
            reason = {
                "APPLICATION_RUN_BUSY": "另一项运行仍在进行。请等它结束后再运行。",
                "APPLICATION_SAFETY_QUARANTINED": "上一次运行的清理尚未确认。请检查安全恢复状态。",
                "APPLICATION_RESIDENT_UNAVAILABLE": "运行服务暂不可用。请检查运行环境。",
                "APPLICATION_TASK_JOURNAL_BUSY": "另一个 Workbench 正在写入任务记录。请在对应窗口操作。",
            }.get(getattr(exc, "code", ""), "运行准备或准入检查未通过。请查看技术详情。")
            self._show_run_error_without_receipt("运行未开始", reason,
                f"[ERROR] Canonical application reservation failed:\n{exc}")
            self.status.showMessage(f"{label}准备失败，详见错误通知。", 8000)
            return

        thread = None
        worker = None
        try:
            request = RuntimeWorkerRequest(
                label=label,
                ticket=ticket,
                source_run_path=str(source_run_path or "qt_product_run"),
                cleanup_project_snapshot=cleanup_snapshot,
                report_output_dir=str(self._run_output_dir),
                report_project_path=str(self.project_path or "ui_memory_project.blueprint_v2.json"),
                bandit_trial=bandit_trial,
                compress_evidence=self._compress_canonical_evidence,
            )
            thread = QThread(self)
            worker = RuntimePlanWorker(request)
            worker.moveToThread(thread)

            self._runtime_worker_thread = thread
            self._runtime_worker = worker
            self._runtime_worker_label = label
            self._runtime_worker_request = request
            self._runtime_worker_ticket = ticket
            self.runtime_debug.task_agenda.bind_run(ticket)
            self._runtime_worker_run_id = ticket.run_id
            self._runtime_worker_view_model = None
            self._runtime_worker_reports = {}
            self._runtime_worker_trace_sequence = 0
            self._runtime_worker_topology_revision = 0
            self._runtime_worker_stop_requested = False
            self._runtime_worker_cancel_requested = False
            self._runtime_worker_pause_requested = False
            self._runtime_worker_started_at_ms = int(time.time() * 1000)
            binding = self._begin_runtime_document_binding(label)
            self._set_runtime_worker_busy_ui(running=True, label=label, state="queued")
            binding.canvas.clear_runtime_highlights()
            self.runtime_debug.append_log(
                f"[CANONICAL_APP] queued label={label} run_id={ticket.run_id} "
                f"mode={app_request.execution_mode} source={source_run_path}"
            )
            self.status.showMessage(f"{label}运行中：Canonical Application Entry", 8000)

            thread.started.connect(worker.run)
            worker.view_model_emitted.connect(self._handle_runtime_worker_view_model, Qt.QueuedConnection)
            worker.log_emitted.connect(self._handle_runtime_worker_log, Qt.QueuedConnection)
            worker.reports_ready.connect(self._handle_runtime_worker_reports_ready, Qt.QueuedConnection)
            worker.finished.connect(self._handle_runtime_worker_finished, Qt.QueuedConnection)
            worker.failed.connect(self._handle_runtime_worker_failed, Qt.QueuedConnection)
            worker.finished.connect(worker.deleteLater)
            worker.failed.connect(worker.deleteLater)
            worker.finished.connect(thread.quit)
            worker.failed.connect(thread.quit)
            thread.finished.connect(thread.deleteLater)
            thread.finished.connect(self._cleanup_runtime_worker, Qt.QueuedConnection)
            thread.start()
        except Exception as exc:
            get_canonical_application_run_service().abort_reservation(ticket, reason=f"QT_WORKER_START_FAILED:{type(exc).__name__}:{exc}")
            if cleanup_snapshot:
                Path(cleanup_snapshot).unlink(missing_ok=True)
            if worker is not None:
                worker.deleteLater()
            if thread is not None:
                thread.deleteLater()
            self._handle_runtime_worker_failed(f"{type(exc).__name__}: {exc}")
            self._cleanup_runtime_worker()

    @Slot()
    def _cleanup_runtime_worker(self) -> None:
        request = self._runtime_worker_request
        cleanup = str(request.cleanup_project_snapshot or "") if request is not None else ""
        if cleanup and cleanup != getattr(self, "_repair_snapshot_path", ""):
            Path(cleanup).unlink(missing_ok=True)
        previous_label = str(getattr(self, "_runtime_worker_label", "") or "产品运行")
        self._set_runtime_worker_busy_ui(
            running=False,
            label=previous_label,
            state="idle",
            stop_requested=self._runtime_worker_stop_requested,
            cancel_requested=self._runtime_worker_cancel_requested,
            pause_requested=False,
        )
        self._runtime_worker_thread = None
        self._runtime_worker = None
        self._runtime_worker_label = ""
        self._runtime_worker_request = None
        self._runtime_worker_ticket = None
        self._runtime_worker_run_id = ""
        self._runtime_worker_view_model = None
        self._runtime_worker_reports = {}
        self._runtime_worker_trace_sequence = 0
        self._runtime_worker_topology_revision = 0
        self._runtime_worker_stop_requested = False
        self._runtime_worker_cancel_requested = False
        self._runtime_worker_pause_requested = False
        self._runtime_worker_started_at_ms = 0
        self._runtime_worker_ui_state = "idle"
        binding = self._runtime_document_binding
        if binding is not None:
            binding.active = False
            document = self.document_manager.get(binding.document_id)
            if document is not None:
                self._update_document_tab(document)
        self._runtime_document_binding = None
        self._refresh_same_space_mode_projection()
        self._refresh_project_navigation_views()

    def _invoke_runtime_worker_control(self, method_name: str) -> bool:
        command_map = {
            "request_stop": COMMAND_STOP,
            "request_cancel": COMMAND_CANCEL,
            "request_pause": COMMAND_PAUSE,
            "request_resume": COMMAND_RESUME,
        }
        command = command_map.get(str(method_name or ""))
        run_id = str(getattr(self, "_runtime_worker_run_id", "") or "")
        if not command or not run_id:
            return False
        result = request_canonical_application_command(
            run_id,
            command,
            reason=f"Qt requested {command}",
        )
        self.runtime_debug.append_log(
            f"[CANONICAL_APP_COMMAND] run_id={run_id} command={command} "
            f"accepted={result.accepted} {result.previous_state}->{result.current_state} reason={result.reason}"
        )
        return bool(result.accepted)

    @Slot()
    def request_runtime_worker_stop(self) -> None:
        if self._cancel_computer_use():
            return
        if not self._runtime_worker_is_running() or not self._runtime_worker_run_id:
            self.status.showMessage("没有正在运行的 canonical product run", 5000)
            return
        label = str(getattr(self, "_runtime_worker_label", "") or "产品运行")
        accepted = self._invoke_runtime_worker_control("request_stop")
        if accepted:
            self._runtime_worker_stop_requested = True
            self._runtime_worker_pause_requested = False
            self._set_runtime_worker_busy_ui(running=True, label=label, state="stopping", stop_requested=True)
        self.status.showMessage(
            f"{'已请求' if accepted else '无法请求'}停止 {label}" + ("；等待正式终态回执。" if accepted else "；运行状态未据此改变。"),
            8000,
        )

    @Slot()
    def request_runtime_worker_cancel(self) -> None:
        if self._cancel_computer_use():
            return
        if not self._runtime_worker_is_running() or not self._runtime_worker_run_id:
            self.status.showMessage("没有正在运行的 canonical product run", 5000)
            return
        label = str(getattr(self, "_runtime_worker_label", "") or "产品运行")
        accepted = self._invoke_runtime_worker_control("request_cancel")
        if accepted:
            self._runtime_worker_cancel_requested = True
            self._runtime_worker_pause_requested = False
            self._set_runtime_worker_busy_ui(running=True, label=label, state="cancel_requested", cancel_requested=True)
        self.status.showMessage(
            f"{'已请求' if accepted else '无法请求'}取消 {label}" + ("；等待正式终态回执。" if accepted else "；运行状态未据此改变。"),
            8000,
        )

    @Slot()
    def request_runtime_worker_pause(self) -> None:
        if not self._runtime_worker_is_running() or not self._runtime_worker_run_id:
            self.status.showMessage("没有正在运行的 canonical product run", 5000)
            return
        if self._runtime_worker_stop_requested or self._runtime_worker_cancel_requested:
            self.status.showMessage("运行已在停止/取消中，不能暂停", 5000)
            return
        label = str(getattr(self, "_runtime_worker_label", "") or "产品运行")
        accepted = self._invoke_runtime_worker_control("request_pause")
        if accepted:
            self._runtime_worker_pause_requested = True
        self.status.showMessage(
            f"{'已请求' if accepted else '无法请求'}暂停 {label}",
            8000,
        )

    @Slot()
    def request_runtime_worker_resume(self) -> None:
        if not self._runtime_worker_is_running() or not self._runtime_worker_run_id:
            self.status.showMessage("没有正在运行的 canonical product run", 5000)
            return
        if self._runtime_worker_stop_requested or self._runtime_worker_cancel_requested:
            self.status.showMessage("运行已在停止/取消中，不能继续", 5000)
            return
        label = str(getattr(self, "_runtime_worker_label", "") or "产品运行")
        accepted = self._invoke_runtime_worker_control("request_resume")
        if accepted:
            self._runtime_worker_pause_requested = False
        self.status.showMessage(
            f"{'已请求' if accepted else '无法请求'}继续 {label}",
            8000,
        )

    def self_check_run_worker(self) -> None:
        self._start_runtime_worker(
            label="后台自检",
            self_check=True,
            skip_wait=True,
            source_run_path="qt_self_check",
            execution_mode=APPLICATION_MODE_DRY_RUN,
        )

    def run_background_dry_run_runtime_plan(self) -> None:
        self._start_runtime_worker(
            label="后台Dry-run",
            self_check=False,
            skip_wait=False,
            source_run_path="qt_background_dry_run",
            execution_mode=APPLICATION_MODE_DRY_RUN,
        )

    def self_check_run(self) -> None:
        self.self_check_run_worker()

    def _self_check_run_sync(self) -> None:
        # Historical method name retained as a compatibility redirect. There is
        # no synchronous direct-Runner fallback after the Qt U0 atomic switch.
        self.self_check_run_worker()


    def _refresh_live_run_target(self, project_path: Path | None = None, *, show_detail: bool = False) -> None:
        from pathlib import PureWindowsPath

        from PySide6.QtWidgets import QToolTip

        from automation_studio.canonical_application_run_service import CanonicalApplicationRunService

        island = self.runtime_command_island
        if not island.live_test_enabled():
            return
        snapshot = ""
        try:
            if project_path is None:
                project_path, snapshot = self._prepare_canonical_product_run_path()
            report = CanonicalApplicationRunService.preview_input_target(
                project_path, window_service=self.window_service,
                window_target_status=self.window_target_product_client.window_target_status,
            )
            preview = report.get("input_target_preview") or {"status": report.get("status"), "reason": report.get("reason")}
        except Exception as exc:
            preview = {"status": "UNRESOLVED", "reason": str(exc)}
        finally:
            if snapshot:
                Path(snapshot).unlink(missing_ok=True)
        status = preview.get("status") or "UNRESOLVED"
        title = preview.get("title") or "（无标题或未解析）"
        if status == "DECLARED_SCOPE":
            scope_title = (
                f"显示器 {preview['monitor_index']}"
                if preview["execution_scope"] == "DISPLAY" else "整个虚拟桌面"
            )
            label = f"目标预览 · {scope_title}"
            details = [f"运行配置的作用域 · {preview['execution_scope']} · {scope_title}",
                       "输入前核验显示拓扑。实测启动时等待人工空闲，运行中人工键鼠会接管。"]
        elif status in {"RESOLVED", "BOUND_RESOLVED"}:
            label = f"目标预览 · {title}"
        elif status == "NO_FIXED_TARGET":
            label = "目标预览 · 无固定窗口"
        else:
            label = "目标预览 · 未解析"
        if status != "DECLARED_SCOPE":
            details = [
                "运行前目标预览", f"窗口：{title}",
                f"进程：{PureWindowsPath(preview['process']).name if preview.get('process') else '未知'}",
                f"来源：{preview.get('source') or '未确定'}", f"解析状态：{status}",
            ]
            if preview.get("hwnd"):
                details.append(f"HWND：0x{int(preview['hwnd']):X}")
            if preview.get("reason"):
                details.append(str(preview["reason"])[:400])
            details.append("输入前由正式运行链重新核验窗口和授权。")
        detail = "\n".join(details)
        island.set_target_preview(label, detail)
        if show_detail:
            button = island.target_preview_button
            QToolTip.showText(button.mapToGlobal(button.rect().bottomLeft()), detail, button)

    def open_scheduled_run_dialog(self) -> None:
        from automation_studio.ui_qt.dialogs.workbench_scheduled_run_dialog import WorkbenchScheduledRunDialog

        if self._scheduled_run is not None:
            return
        document = self.active_document
        if document.project_path is None or document.dirty:
            self.status.showMessage("请先保存当前蓝图，再设定定时运行。")
            return
        if get_canonical_application_run_service().application_safety_snapshot().get("quarantined"):
            choice = QMessageBox.warning(
                self,
                "当前处于安全隔离",
                "检测到上一次运行存在未确认释放的安全隔离，此时设定的定时任务到点后会被拦截而无法启动。\n\n"
                "是否现在打开「安全恢复」处理？",
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if choice == QMessageBox.Yes:
                self.open_safety_recovery_dialog()
            if get_canonical_application_run_service().application_safety_snapshot().get("quarantined"):
                self.status.showMessage("运行处于安全隔离，请先完成安全恢复后再设定定时运行。")
                return
        path = document.project_path.resolve()
        from automation_studio.learned_capability_dependency_closure import build_learned_capability_dependency_closure
        try:
            closure = build_learned_capability_dependency_closure(path)
            digest = closure["root_blueprint_sha256"]
        except (OSError, ValueError) as exc:
            self.status.showMessage(f"无法锁定蓝图及依赖 · {exc}")
            return
        if self._disk_blueprint_sha256(path) != document.last_disk_sha256:
            self.status.showMessage("磁盘蓝图与当前画布不同，请先重新加载，再设定计划。")
            return
        dialog = WorkbenchScheduledRunDialog(
            self, blueprint_name=document.project.name, blueprint_path=path, blueprint_sha256=digest,
        )
        try:
            if dialog.exec() != QDialog.Accepted:
                return
            plan = replace(dialog.plan, dependency_closure=closure)
        finally:
            dialog.deleteLater()
        reason = scheduled_document_rejection(plan, current_path=self.project_path, dirty=self.dirty)
        if reason:
            self.status.showMessage(f"定时计划未设定 · {reason}")
            return
        if get_canonical_application_run_service().application_safety_snapshot().get("quarantined"):
            self.status.showMessage("定时计划未设定 · 运行处于安全隔离，请先完成安全恢复。")
            return
        if plan.scheduled_at_epoch_s <= time.time():
            self.status.showMessage("选定的启动时刻已过，请重新设定计划。")
            return
        if plan.prevent_system_sleep:
            try:
                set_scheduled_run_sleep_prevention(True)
            except OSError:
                self.status.showMessage("Windows 防休眠启用失败，计划未设定。")
                return
        self._scheduled_run = plan
        self._scheduled_run_action.setEnabled(False)
        self._scheduled_run_bar.show()
        self._scheduled_run_timer.start()
        self._tick_scheduled_run()

    def _clear_scheduled_run(self) -> bool:
        plan, self._scheduled_run = self._scheduled_run, None
        self._scheduled_run_timer.stop()
        self._scheduled_run_bar.hide()
        self._scheduled_run_action.setEnabled(True)
        if plan.prevent_system_sleep:
            try:
                set_scheduled_run_sleep_prevention(False)
            except OSError:
                self.status.showMessage("Windows 防休眠请求释放失败，请退出 Studio 结束该请求。")
                return False
        return True

    def cancel_scheduled_run(self) -> None:
        if self._scheduled_run is not None and self._clear_scheduled_run():
            self.status.showMessage("已取消计划定时运行。", 8000)

    def _tick_scheduled_run(self) -> None:
        plan = self._scheduled_run
        if plan is None:
            return
        now = time.time()
        remaining = plan.scheduled_at_epoch_s - now
        if remaining > 0:
            hours, seconds = divmod(math.ceil(remaining), 3600)
            minutes, seconds = divmod(seconds, 60)
            waiting = (f"{hours} 小时 " if hours else "") + f"{minutes} 分 {seconds} 秒"
            mode = "输入实测" if plan.approved_real_input else "干跑"
            clock = datetime.fromtimestamp(plan.scheduled_at_epoch_s).strftime("%H:%M")
            self._scheduled_run_label.setText(f"⏰ 定时运行 · {clock}（{waiting}后）· {mode}")
            self._scheduled_run_label.setToolTip(
                f"{scheduled_time_text(plan.scheduled_at_epoch_s, now)}\n{plan.blueprint_path}"
            )
            return
        if not self._clear_scheduled_run():
            return
        safety = get_canonical_application_run_service().application_safety_snapshot()
        reason = scheduled_run_rejection(
            plan, now_epoch_s=now, current_path=self.project_path, dirty=self.dirty,
            run_active=bool(safety["active_run_ids"]) or self._runtime_worker_is_running(),
            quarantined=safety["quarantined"],
        )
        if reason:
            self.status.showMessage(f"定时运行未启动 · {reason}")
            return
        self.run_runtime_plan(scheduled_run=plan)

    def run_runtime_plan(self, *, scheduled_run: WorkbenchScheduledRun | None = None) -> None:
        """Run the current Saved Blueprint through the canonical product entry.

        Manual runs read the session's ``输入实测`` toggle. Scheduled
        runs carry their own one-shot approval and pinned Saved Blueprint.
        For real input, Qt submits ``live_auto`` and the
        canonical application layer resolves bounded-window versus supervised
        broad-desktop execution from the Saved Blueprint policy family. Qt
        never selects an input backend, target, action, budget or second
        confirmation layer.
        """
        live_test = scheduled_run.approved_real_input if scheduled_run is not None else bool(
            hasattr(self, "runtime_command_island")
            and self.runtime_command_island.live_test_enabled()
        )
        self._start_runtime_worker(
            label=("定时运行" if scheduled_run is not None else "主运行")
            + ("（输入实测）" if live_test else "（只读/Dry-run）"),
            self_check=False,
            skip_wait=False,
            source_run_path="qt_main_product_run",
            execution_mode=(
                APPLICATION_MODE_LIVE_AUTO
                if live_test
                else APPLICATION_MODE_DRY_RUN
            ),
            operator_confirmed_real_input=live_test,
            scheduled_run=scheduled_run,
        )

    def run_vision_runtime_plan(self) -> None:
        """Run canonical read-only live perception with input kept dry-run.

        Vision/capture capabilities are materialized from saved product
        resources. Qt selects no capture backend and injects no probe executor;
        the product host attaches the canonical real-perception service while
        mouse/keyboard dispatch remains disabled.
        """
        self._start_runtime_worker(
            label="识别调试（真实画面/只读）",
            self_check=False,
            skip_wait=False,
            source_run_path="qt_vision_product_run",
            execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
        )

    def _update_input_target_preview_after_run(self, payload: dict[str, Any]) -> None:
        """Overlay the latest input target/status on the capture preview.

        V4.13.5.1 keeps keyboard input diagnostics in the Input tab/log.
        Mouse actions still draw a target marker on the capture preview, but
        key_press/key_down/key_up no longer switch the dock to Screenshot / Window
        just to show KEY DRY-RUN / KEY REAL INPUT EXECUTED.
        """
        input_results = payload.get("input_results") if isinstance(payload, dict) else None
        if not isinstance(input_results, dict) or not input_results:
            return
        node_id, input_result = next(reversed(input_results.items()))
        if not isinstance(input_result, dict):
            return
        action = str(input_result.get("action", "") or "")
        if action not in {"mouse_click", "mouse_move", "key_press", "key_down", "key_up"}:
            return
        metadata = input_result.get("metadata")
        action_target: dict[str, Any] = {}
        keyboard_action: dict[str, Any] = {}
        if isinstance(metadata, dict):
            raw_target = metadata.get("action_target")
            if isinstance(raw_target, dict):
                action_target = raw_target
            raw_keyboard = metadata.get("keyboard_action") or metadata.get("keyboard_validation")
            if isinstance(raw_keyboard, dict):
                keyboard_action = raw_keyboard

        blocked = not bool(input_result.get("ok", False))
        dry_run = bool(input_result.get("dry_run", True))
        is_keyboard = action in {"key_press", "key_down", "key_up"}
        is_expired = bool(action_target.get("expired", False))

        if is_keyboard:
            key = str(input_result.get("key", "") or keyboard_action.get("normalized_key", "") or "-")
            if blocked:
                headline = "KEY INPUT BLOCKED"
            elif dry_run:
                headline = "KEY DRY-RUN"
            else:
                headline = "KEY REAL INPUT EXECUTED"
            err = str(input_result.get("error", "") or "")
            err_suffix = f" error={err}" if err else ""
            self.runtime_debug.append_log(
                f"键盘输入状态：{node_id} {action} key={key} backend={input_result.get('backend', '-')} {headline}{err_suffix}"
            )
            return

        base = getattr(self.runtime_debug, "_latest_capture_pixmap", None)
        if base is None or base.isNull():
            self.runtime_debug.append_log(f"输入目标预览跳过：{node_id} {action} 没有可用截图。")
            return

        annotated = QPixmap(base)
        color = QColor("#FF453A") if (blocked or is_expired) else QColor("#00C7BE")
        painter = QPainter(annotated)
        try:
            pen_width = max(3, min(8, int(round(max(annotated.width(), annotated.height()) / 420))))
            painter.setPen(QPen(color, pen_width))
            font = QFont()
            font.setPointSize(max(10, min(18, annotated.width() // 110)))
            font.setBold(True)
            painter.setFont(font)

            lines: list[str] = []
            if is_keyboard:
                key = str(input_result.get("key", "") or keyboard_action.get("normalized_key", "") or "-")
                duration = keyboard_action.get("duration")
                if blocked:
                    headline = "KEY INPUT BLOCKED"
                elif dry_run:
                    headline = "KEY DRY-RUN"
                else:
                    headline = "KEY REAL INPUT EXECUTED"
                detail = f"{action}: key={key}"
                try:
                    if duration is not None and float(duration) > 0:
                        detail += f" hold={float(duration):.2f}s"
                except Exception:
                    pass
                lines = [headline, detail, f"backend={input_result.get('backend', '-')}"]
                err = str(input_result.get("error", "") or "")
                if err:
                    lines.append(err[:120])
            else:
                xy = input_result.get("resolved_xy")
                if not isinstance(xy, dict) and isinstance(action_target.get("resolved_xy"), dict):
                    xy = action_target.get("resolved_xy")
                if not isinstance(xy, dict) and bool(action_target.get("expired", False)):
                    recognition_node_id = str(action_target.get("recognition_node_id", "") or "")
                    recognition_results = payload.get("recognition_results") if isinstance(payload, dict) else None
                    if recognition_node_id and isinstance(recognition_results, dict):
                        recognition = recognition_results.get(recognition_node_id)
                        if isinstance(recognition, dict):
                            center = recognition.get("center")
                            if isinstance(center, dict):
                                xy = {"x": center.get("x"), "y": center.get("y")}
                            elif isinstance(recognition.get("box"), dict):
                                box = recognition["box"]
                                try:
                                    xy = {
                                        "x": int(box.get("x", 0)) + int(box.get("w", 0)) // 2,
                                        "y": int(box.get("y", 0)) + int(box.get("h", 0)) // 2,
                                    }
                                except Exception:
                                    xy = None
                x = y = None
                if isinstance(xy, dict):
                    try:
                        x = int(round(float(xy.get("x", 0))))
                        y = int(round(float(xy.get("y", 0))))
                    except Exception:
                        x = y = None
                if x is not None and y is not None:
                    radius = max(12, min(38, int(round(max(annotated.width(), annotated.height()) / 80))))
                    painter.drawEllipse(x - radius, y - radius, radius * 2, radius * 2)
                    painter.drawLine(x - radius * 2, y, x + radius * 2, y)
                    painter.drawLine(x, y - radius * 2, x, y + radius * 2)
                    painter.setBrush(QColor(color.red(), color.green(), color.blue(), 52))
                    painter.drawEllipse(x - radius // 2, y - radius // 2, radius, radius)
                    painter.setBrush(Qt.NoBrush)
                age = action_target.get("recognition_age_ms")
                max_age = action_target.get("max_age_ms")
                source = str(action_target.get("source", "") or input_result.get("target_mode", "") or "-")
                if is_expired:
                    headline = "stale target blocked"
                elif dry_run:
                    headline = f"{action} DRY-RUN TARGET"
                else:
                    headline = f"{action} REAL INPUT EXECUTED"
                xy_text = f"x={x} y={y}" if x is not None and y is not None else "x=- y=-"
                age_text = ""
                try:
                    if age is not None and max_age is not None:
                        age_text = f" age={float(age):.1f}/{float(max_age):.0f}ms"
                except Exception:
                    age_text = ""
                lines = [f"{headline}: {xy_text}", f"source={source}{age_text}"]
                if blocked or is_expired:
                    err = str(input_result.get("error", "") or action_target.get("error", "") or "blocked")
                    if err:
                        lines.append(err[:120])

            margin = max(12, annotated.width() // 90)
            line_h = painter.fontMetrics().height() + 4
            box_w = max(painter.fontMetrics().horizontalAdvance(line) for line in lines) + margin * 2
            box_h = line_h * len(lines) + margin
            painter.fillRect(10, 10, box_w, box_h, QColor(5, 8, 13, 205))
            painter.setPen(QPen(color, 2))
            painter.drawRect(10, 10, box_w, box_h)
            painter.setPen(color)
            text_y = 10 + margin // 2 + painter.fontMetrics().ascent()
            for line in lines:
                painter.drawText(10 + margin, text_y, line)
                text_y += line_h
        finally:
            painter.end()
        self.runtime_debug._latest_capture_pixmap = annotated
        if is_keyboard:
            title = "input key blocked" if blocked else "input key preview"
        else:
            title = "input target blocked" if (blocked or action_target.get("expired")) else "input target preview"
        self.capture_preview_overlay.set_pixmap(annotated, title=title)
        if is_keyboard:
            key = str(input_result.get("key", "") or keyboard_action.get("normalized_key", "") or "-")
            state = "键盘输入已阻止" if blocked else ("已执行真实键盘输入" if not dry_run else "已记录键盘 dry-run")
            self.runtime_debug.append_log(f"{state}：{node_id} {action} key={key}")
        else:
            xy = input_result.get("resolved_xy") or action_target.get("resolved_xy")
            if isinstance(xy, dict):
                state = "已阻止过期目标" if (blocked or action_target.get("expired")) else ("已执行真实输入" if not dry_run else "已标出 dry-run 输入目标")
                self.runtime_debug.append_log(f"{state}：{node_id} {action} -> ({xy.get('x')},{xy.get('y')})")

    def show_ocr_environment_readiness(self) -> None:
        manifest = self.ocr_host_service.backend_manifest()
        self.runtime_debug.set_ocr_backend_status(manifest)
        lines = [
            "OCR 环境状态",
            "",
            f"可用后端：{', '.join(manifest.get('available_backends', []) or []) or '无'}",
            f"英语就绪：{bool(manifest.get('english_ready', False))}",
            f"简体中文就绪：{bool(manifest.get('simplified_chinese_ready', False))}",
            f"中英组合就绪：{bool(manifest.get('english_simplified_chinese_ready', False))}",
            "",
        ]
        for item in manifest.get("backends", []) or []:
            if not isinstance(item, dict):
                continue
            languages = ", ".join(str(value) for value in item.get("languages", []) or []) or "-"
            lines.extend([
                f"[{item.get('backend_id', '-')}] available={item.get('available')}",
                f"languages={languages}",
                str(item.get("detail", "") or ""),
                "",
            ])
        setup_path = Path(__file__).resolve().parents[2] / str(manifest.get("setup_script", "setup_ocr_environment.bat") or "setup_ocr_environment.bat")
        lines.extend([
            "推荐：双击项目根目录 setup_ocr_environment.bat，安装 RapidOCR 中英环境；",
            "Tesseract 用户可再下载 eng + chi_sim 到项目本地 ocr_env/tessdata。",
            f"环境脚本：{setup_path}",
            "",
            "OCR 仍保持只读、默认关闭，不会因此开放真实输入或 Global Watcher OCR。",
        ])
        QMessageBox.information(self, "OCR 环境准备", "\n".join(lines))

    def _refresh_bound_window_for_ocr(self) -> None:
        if self.bound_window is None:
            return
        latest = self.window_service.window_info(self.bound_window.hwnd)
        if latest is not None:
            self.bound_window = latest

    def _execute_runtime_ocr_preview(self, request):
        self._refresh_bound_window_for_ocr()
        return self.ocr_host_service.execute_with_preview(request)

    def _execute_runtime_yolo_preview(self, request):
        self._refresh_bound_window_for_ocr()
        return self.yolo_host_service.execute_with_preview(request)

    def _single_color_points_value_for_node(self, node: BlueprintV2Node, params: dict[str, Any], *, note: str = "single color probe") -> tuple[dict[str, Any], bool]:
        """Return a one-point color_point_set value for color_match / wait_color_match.

        V4.23.2.1 resource priority: if a resource.color_point_set is connected
        to the color_points port, the first enabled point becomes the single
        sample point.  This keeps color_match and wait_color_match consistent
        with the resource editor while preserving node params as a quick-test
        fallback.
        """
        color_resource = self._connected_resource_for_node(node.id, "color_points", "color_point_set")
        if color_resource is not None:
            value = copy.deepcopy(color_resource.value if isinstance(color_resource.value, dict) else {})
            raw_points = value.get("points") if isinstance(value.get("points"), list) else []
            selected: dict[str, Any] | None = None
            for raw in raw_points:
                if not isinstance(raw, dict):
                    continue
                if raw.get("enabled", True) is False:
                    continue
                selected = copy.deepcopy(raw)
                break
            if selected is not None:
                tolerance = self._float_param(params, "tolerance", self._float_param(selected, "tolerance", self._float_param(value, "tolerance", 20.0)))
                selected.setdefault("tolerance", tolerance)
                selected.setdefault("enabled", True)
                selected.setdefault("note", note + " resource first enabled point")
                value["points"] = [selected]
                value["tolerance"] = tolerance
                value["coordinate_space"] = str(value.get("coordinate_space", value.get("space", params.get("coordinate_space", "screen"))) or "screen")
                return value, True

        x = self._int_param(params, "x", self._int_param(params, "mock_x", 0))
        y = self._int_param(params, "y", self._int_param(params, "mock_y", 0))
        tolerance = self._float_param(params, "tolerance", 20.0)
        color_value = str(params.get("color", "#FFFFFF") or "#FFFFFF")
        coordinate_space = str(params.get("coordinate_space", params.get("space", "screen")) or "screen")
        return {
            "coordinate_space": coordinate_space,
            "tolerance": tolerance,
            "points": [
                {
                    "x": x,
                    "y": y,
                    "color": color_value,
                    "tolerance": tolerance,
                    "enabled": True,
                    "note": note + " params fallback",
                }
            ],
        }, False

    def _project_snapshot(self) -> dict[str, Any]:
        return copy.deepcopy(self.project.to_dict())

    def _reset_history(self) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()

    def _begin_edit(self, label: str) -> None:
        if self._history_restoring:
            return
        snapshot = self._project_snapshot()
        if self.undo_stack and self.undo_stack[-1][1] == snapshot:
            return
        # Dragging emits many position updates. Coalesce continuous movement of
        # the same node into one undo step, so Ctrl+Z feels useful rather than
        # stepping through every mouse event.
        if (
            (label.startswith("移动节点:") or label.startswith("批量移动节点:") or label.startswith("移动分组:"))
            and self.undo_stack
            and self.undo_stack[-1][0] == label
        ):
            return
        self.undo_stack.append((label, snapshot))
        if len(self.undo_stack) > self.history_limit:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def _discard_noop_history_entry(
        self, label: str, before_snapshot: dict[str, Any]
    ) -> None:
        """Remove the edit checkpoint when a validated authoring command fails."""

        if (
            self.undo_stack
            and self.undo_stack[-1][0] == label
            and self.undo_stack[-1][1] == before_snapshot
            and self._project_snapshot() == before_snapshot
        ):
            self.undo_stack.pop()

    def _restore_project_snapshot(self, snapshot: dict[str, Any], message: str) -> None:
        self._history_restoring = True
        try:
            self.project = BlueprintV2Project.from_dict(copy.deepcopy(snapshot))
            change_kind = self.active_document.refresh_authoring_revision()
            if change_kind != CHANGE_NONE:
                self._propagate_authoring_change(self.active_document, change_kind)
            self.selected_node_id = ""
            self.selected_instance_id = ""
            self.selected_edge_id = ""
            self.selected_node_ids = []
            self.selected_instance_ids = []
            self.selected_edge_ids = []
            self.selected_group_id = ""
            self.selected_resource_id = ""
            self.dirty = self.active_document.has_unsaved_authoring_change
            self._refresh_project_views(message)
        finally:
            self._history_restoring = False

    def undo(self) -> None:
        inline_document = self._inline_history_document()
        if (
            inline_document is not None
            and inline_document.document_id != self.active_document.document_id
        ):
            if not inline_document.undo_stack:
                self.status.showMessage(
                    f"{inline_document.display_name} 没有可撤销的内联操作。",
                    5000,
                )
                return
            label, snapshot = inline_document.undo_stack.pop()
            inline_document.redo_stack.append(
                (label, self._document_snapshot(inline_document))
            )
            self._restore_nonactive_document_snapshot(
                inline_document,
                snapshot,
                f"已撤销 {inline_document.display_name}：{label}",
            )
            return
        if not self.undo_stack:
            self.status.showMessage("没有可撤销的操作。", 5000)
            return
        label, snapshot = self.undo_stack.pop()
        self.redo_stack.append((label, self._project_snapshot()))
        self._restore_project_snapshot(snapshot, f"已撤销：{label}")
        self.status.showMessage(f"已撤销：{label}", 6000)

    def redo(self) -> None:
        inline_document = self._inline_history_document()
        if (
            inline_document is not None
            and inline_document.document_id != self.active_document.document_id
        ):
            if not inline_document.redo_stack:
                self.status.showMessage(
                    f"{inline_document.display_name} 没有可重做的内联操作。",
                    5000,
                )
                return
            label, snapshot = inline_document.redo_stack.pop()
            inline_document.undo_stack.append(
                (label, self._document_snapshot(inline_document))
            )
            self._restore_nonactive_document_snapshot(
                inline_document,
                snapshot,
                f"已重做 {inline_document.display_name}：{label}",
            )
            return
        if not self.redo_stack:
            self.status.showMessage("没有可重做的操作。", 5000)
            return
        label, snapshot = self.redo_stack.pop()
        self.undo_stack.append((label, self._project_snapshot()))
        self._restore_project_snapshot(snapshot, f"已重做：{label}")
        self.status.showMessage(f"已重做：{label}", 6000)

    def _update_window_title(self) -> None:
        dirty_mark = " *" if self.dirty else ""
        self.setWindowTitle(
            f"{APP_NAME} {APP_VERSION} - {self.active_document.display_name}{dirty_mark} "
            f"| Blueprint v2 Workbench ({len(self.document_manager)} tabs)"
        )

    def _mark_dirty(self, message: str = "") -> None:
        document = self.active_document
        change_kind = document.refresh_authoring_revision()
        self.dirty = True
        if change_kind != CHANGE_NONE:
            self._propagate_authoring_change(document, change_kind)
        self._update_document_tab()
        self._update_window_title()
        if document.external_disk_sha256:
            self._render_blueprint_disk_change()
        if self._running_document_edit_context():
            suffix = "changes apply next run"
            message = f"{message} · {suffix}" if message else suffix
            self._refresh_same_space_mode_projection()
        if message:
            self.status.showMessage(message, 5000)

    def _refresh_active_document_inspector(self) -> None:
        """Restore the Inspector to the active document's own selection."""
        self._refresh_unified_inspector_projection()
        if self.selected_instance_id:
            instance = self._find_subblueprint_instance(self.selected_instance_id)
            if instance is not None:
                self._on_canvas_instance_selected(instance)
                return
        if self.selected_node_id:
            node = self._find_node(self.selected_node_id)
            if node is not None:
                try:
                    spec = self.registry.get(node.spec)
                except Exception:
                    spec = None
                self.details.show_node(
                    node,
                    spec,
                    self.project.resources,
                    self.project.nodes,
                    self.project.edges,
                    self.project.subblueprints,
                )
                return
        if self.selected_edge_id:
            edge = self._find_edge(self.selected_edge_id)
            if edge is not None:
                self.details.show_edge(edge)
                return
        if self.selected_group_id:
            group = self._find_group(self.selected_group_id)
            if group is not None:
                self.details.show_group(group)
                return
        if self.selected_resource_id:
            resource = self._find_resource(self.selected_resource_id)
            if resource is not None:
                self.details.show_resource(
                    resource,
                    self._collect_resource_refs(resource.id),
                    self.project_path,
                    self.project.resources,
                )
                return
        self.details.show_project(self.project, self.project_path)

    def _refresh_runtime_capability_context(self) -> None:
        """Expose current Blueprint requirements to project-aware runtime gates."""
        if not hasattr(self, "runtime_debug"):
            return
        runtime_count = 0
        watcher_count = 0
        for node in list(getattr(self.project, "nodes", []) or []):
            if not bool(getattr(node, "enabled", True)):
                continue
            spec_id = str(getattr(node, "spec", "") or "")
            if spec_id == "vision.yolo_detect":
                runtime_count += 1
            elif spec_id == "watcher.yolo_detect":
                watcher_count += 1
        self.runtime_debug.set_yolo_project_requirements(
            runtime_node_count=runtime_count,
            watcher_node_count=watcher_count,
        )

    def _refresh_project_views(self, message: str, *, rebuild_canvas: bool = True) -> None:
        for action in self._bulk_group_actions:
            action.setEnabled(bool(self.project.groups))
        view_state = None
        if rebuild_canvas and hasattr(self.canvas, "export_view_state"):
            view_state = self.canvas.export_view_state()
        if rebuild_canvas:
            # Same-document authoring refresh must not perform a transient fit_all.
            # The existing camera/selection state remains the sole viewport fact.
            self.canvas.set_project(
                self.project,
                self.project_path,
                self.registry,
                fit_view=False,
                definition_overrides=self._open_definition_overrides(),
            )
            if view_state and hasattr(self.canvas, "restore_view_state"):
                self.canvas.restore_view_state(view_state)
        if hasattr(self, "graph_canvas_minimap"):
            self.graph_canvas_minimap.set_canvas(self.canvas)
        self.resource_panel.set_project(self.project)
        self.global_watcher_panel.set_project(self.project, self.registry)
        self._refresh_runtime_capability_context()
        self._refresh_active_document_inspector()
        path_text = str(self.project_path) if self.project_path else "<内存>"
        if hasattr(self, "run_monitor") and not self._runtime_worker_is_running():
            self.run_monitor.set_project_context(self.project.name, path_text)
        self._update_document_tab()
        self._update_window_title()
        self.status.showMessage(
            f"{message} | 标签={len(self.document_manager)} | 项目={self.project.name} | 路径={path_text} "
            f"| 节点={len(self.project.nodes)} 实例={len(self.project.subblueprint_instances)} "
            f"连线={len(self.project.edges)} 资源={len(self.project.resources)}",
            8000,
        )
        self._refresh_project_navigation_views()
        self._refresh_task_spatial_workspace(auto_fit=False)
        self._render_blueprint_disk_change()




    def _set_input_profile(self, profile_id: str) -> None:
        self.input_profile = get_preset(profile_id)
        self.input_profile_store.save(self.input_profile)
        for document in self.document_manager.documents:
            if document.canvas is not None:
                document.canvas.set_input_profile(self.input_profile)
        for action_id, action in self.input_profile_actions.items():
            action.setChecked(action_id == self.input_profile.profile_id)
        self.status.showMessage(
            f"已统一切换全部 Blueprint 画布输入方案：{self.input_profile.label}", 7000
        )

    def _set_reduced_motion(self, enabled: bool) -> None:
        current = self.spatial_display_preferences
        self.spatial_display_preferences = SpatialDisplayPreferences(
            reduced_motion=bool(enabled),
            runtime_animation_interval_ms=current.runtime_animation_interval_ms,
            overlay_coalesce_ms=current.overlay_coalesce_ms,
            status_coalesce_ms=current.status_coalesce_ms,
            hud_refresh_coalesce_ms=current.hud_refresh_coalesce_ms,
            max_animated_runtime_paths=current.max_animated_runtime_paths,
        ).normalized()
        self.spatial_display_preference_store.save(self.spatial_display_preferences)
        if hasattr(self, "task_spatial_workspace"):
            self.task_spatial_workspace.set_reduced_motion(bool(enabled))
        state = "已开启" if enabled else "已关闭"
        self.status.showMessage(f"减少空间动效：{state}", 6000)

    def _on_input_profile_changed(self) -> None:
        # Kept for compatibility with older builds that used a toolbar combo box.
        if not self.input_profile_combo:
            return
        profile_id = str(self.input_profile_combo.currentData())
        self._set_input_profile(profile_id)

    def focus_node_search(self) -> None:
        self._show_workbench_panel("node_palette")
        self.node_palette.focus_search()
        self.status.showMessage("已聚焦节点搜索。", 4000)

    def duplicate_selected_node(self) -> None:
        node_id = self.selected_node_id or (self.selected_node_ids[0] if len(self.selected_node_ids) == 1 else "")
        if not node_id:
            self.status.showMessage("请选择单个节点后再复制。", 5000)
            return
        self._duplicate_node(node_id)

    def _make_unique_node_id_by_base(self, base: str) -> str:
        base = re.sub(r"[^A-Za-z0-9_]+", "_", base).strip("_") or "node"
        existing = {node.id for node in self.project.nodes}
        candidate = f"{base}_copy"
        if candidate not in existing:
            return candidate
        index = 2
        while f"{base}_copy_{index}" in existing:
            index += 1
        return f"{base}_copy_{index}"

    def _duplicate_node(self, node_id: str) -> None:
        source = self._find_node(node_id)
        if source is None:
            self.status.showMessage(f"复制失败：节点不存在 {node_id}", 6000)
            return
        try:
            spec = self.registry.get(source.spec)
        except Exception:
            spec = None
        base_label = source.title or source.id
        new_id = self._make_unique_node_id_by_base(source.id)
        self._begin_edit(f"复制节点:{source.id}")
        new_node = BlueprintV2Node(
            id=new_id,
            spec=source.spec,
            title=f"{base_label} 副本",
            position=Position(source.position.x + 36, source.position.y + 36),
            enabled=source.enabled,
            note=source.note,
            params=dict(source.params),
        )
        self.project.nodes.append(new_node)
        self.dirty = True
        self._refresh_project_views(f"已复制节点：{source.id} -> {new_node.id}")
        self.canvas.select_node(new_node.id, center=False)
        self.selected_node_id = new_node.id
        self.selected_edge_id = ""
        self.selected_node_ids = [new_node.id]
        self.selected_edge_ids = []
        self.details.show_node(new_node, spec, self.project.resources, self.project.nodes, self.project.edges, self.project.subblueprints)
        self.status.showMessage(f"已复制节点：{new_node.id}", 6000)



    def _make_unique_edge_id_by_base(self, base: str) -> str:
        base = re.sub(r"[^A-Za-z0-9_]+", "_", base).strip("_") or "edge"
        existing = {edge.id for edge in self.project.edges}
        candidate = f"{base}_copy"
        if candidate not in existing:
            return candidate
        index = 2
        while f"{base}_copy_{index}" in existing:
            index += 1
        return f"{base}_copy_{index}"

    def _make_unique_group_id_by_base(self, base: str) -> str:
        base = re.sub(r"[^A-Za-z0-9_]+", "_", base).strip("_") or "group"
        existing = {group.id for group in self.project.groups}
        candidate = f"{base}_copy"
        if candidate not in existing:
            return candidate
        index = 2
        while f"{base}_copy_{index}" in existing:
            index += 1
        return f"{base}_copy_{index}"

    def _copy_candidate_node_ids(self) -> list[str]:
        ids = list(self.selected_node_ids)
        if not ids and self.selected_node_id:
            ids = [self.selected_node_id]

        # V4.10.4：如果选中的是分组，则复制分组内节点。
        if not ids and self.selected_group_id:
            group = self._find_group(self.selected_group_id)
            if group:
                ids = list(group.node_ids)

        seen: set[str] = set()
        result: list[str] = []
        for node_id in ids:
            if node_id in seen:
                continue
            if self._find_node(node_id) is None:
                continue
            seen.add(node_id)
            result.append(node_id)
        return result

    def _copy_candidate_groups(self, node_ids: list[str]) -> list[BlueprintV2Group]:
        node_set = set(node_ids)
        groups: list[BlueprintV2Group] = []
        seen: set[str] = set()

        # 直接选中分组时，必定复制该分组。
        if self.selected_group_id:
            group = self._find_group(self.selected_group_id)
            if group and group.id not in seen:
                groups.append(group)
                seen.add(group.id)

        # 如果当前选中节点完整覆盖某个分组，也复制这个分组框。
        for group in self.project.groups:
            group_nodes = set(group.node_ids)
            if not group_nodes:
                continue
            if group.id in seen:
                continue
            if group_nodes.issubset(node_set):
                groups.append(group)
                seen.add(group.id)

        return groups

    def copy_selected_nodes(self) -> None:
        node_ids = self._copy_candidate_node_ids()
        instance_ids = list(self.selected_instance_ids)
        if not instance_ids and self.selected_instance_id:
            instance_ids = [self.selected_instance_id]
        if not node_ids and not instance_ids:
            self.status.showMessage(
                "请先选择一个或多个节点、Canonical 子蓝图实例，或选择一个分组后再复制。",
                6000,
            )
            return

        groups = self._copy_candidate_groups(node_ids)
        try:
            payload = build_dependency_closed_clipboard(
                self.project,
                selected_node_ids=node_ids,
                selected_instance_ids=instance_ids,
                selected_groups=groups,
                registry=self.registry,
                source_document_id=self.active_document.document_id,
                source_project_path=self.project_path,
            )
        except Exception as exc:
            QMessageBox.warning(self, "无法复制选中内容", str(exc))
            return

        self._clipboard_payload = payload.to_dict()
        # Keep the historical fields populated for compatibility tests and any
        # external UI helpers that only inspect the basic graph fragment.
        self._clipboard_nodes = [copy.deepcopy(item) for item in payload.nodes]
        self._clipboard_edges = [copy.deepcopy(item) for item in payload.edges]
        self._clipboard_groups = [copy.deepcopy(item) for item in payload.groups]
        self._clipboard_paste_count = 0

        self.status.showMessage(
            "已复制依赖闭合图："
            f"节点 {len(payload.nodes)}、实例 {len(payload.instances)}、"
            f"资源 {len(payload.resources)}、内部连线 {len(payload.edges)}、"
            f"监视器 {len(payload.watchers)}、子蓝图定义 {len(payload.subblueprints)}",
            9000,
        )

    def paste_clipboard(self) -> None:
        pos = self._suggest_new_node_position_for_current_workspace(center_node=False)
        self._paste_clipboard_at(float(pos.x()), float(pos.y()))

    def _paste_clipboard_at(self, x: float, y: float) -> None:
        if self._clipboard_payload is None:
            # Backward-compatible in-memory fallback for a clipboard populated
            # by older code during one running session.  It intentionally has no
            # resource closure and therefore remains suitable only for ordinary
            # non-resource nodes.
            if not self._clipboard_nodes:
                self.status.showMessage("剪贴板为空，请先复制节点、实例或分组。", 6000)
                return
            self._clipboard_payload = BlueprintClipboardPayload(
                source_document_id=self.active_document.document_id,
                source_project_path=str(self.project_path or ""),
                nodes=tuple(copy.deepcopy(self._clipboard_nodes)),
                edges=tuple(copy.deepcopy(self._clipboard_edges)),
                groups=tuple(copy.deepcopy(self._clipboard_groups)),
            ).to_dict()

        try:
            result = paste_dependency_closed_clipboard(
                self.project,
                self._clipboard_payload,
                target_x=float(x),
                target_y=float(y),
                paste_index=self._clipboard_paste_count,
                target_project_path=self.project_path,
                registry=self.registry,
            )
        except Exception as exc:
            QMessageBox.warning(self, "无法粘贴依赖闭合图", str(exc))
            return

        label = (
            "粘贴依赖闭合图:"
            f"节点{len(result.node_ids)} 实例{len(result.instance_ids)} "
            f"资源{len(result.resource_ids)}"
        )
        self._begin_edit(label)
        self.project = result.project
        self._clipboard_paste_count += 1
        self.dirty = True

        self._refresh_project_views(
            "已粘贴依赖闭合图："
            f"节点 {len(result.node_ids)}、实例 {len(result.instance_ids)}、"
            f"新增资源 {len(result.resource_ids)}、复用资源 {result.reused_resource_count}、"
            f"监视器 {len(result.watcher_ids)}、子蓝图定义 {len(result.subblueprint_ref_ids)}"
        )

        if result.group_ids:
            self.canvas.select_group(result.group_ids[0], center=False)
            self.selected_group_id = result.group_ids[0]
            self.selected_node_ids = []
            self.selected_node_id = ""
            self.selected_instance_ids = []
            self.selected_instance_id = ""
            self.selected_edge_ids = []
            self.selected_edge_id = ""
            group = self._find_group(result.group_ids[0])
            if group is not None:
                self.details.show_group(group)
            return

        if result.node_ids:
            self.canvas.select_nodes(list(result.node_ids), center=False)
        elif result.instance_ids:
            self.canvas.select_instance(result.instance_ids[0])

        self.selected_node_ids = list(result.node_ids)
        self.selected_node_id = result.node_ids[0] if len(result.node_ids) == 1 else ""
        self.selected_instance_ids = list(result.instance_ids)
        self.selected_instance_id = (
            result.instance_ids[0] if len(result.instance_ids) == 1 else ""
        )
        self.selected_edge_ids = []
        self.selected_edge_id = ""
        self.selected_group_id = ""

        if len(result.node_ids) == 1 and not result.instance_ids:
            node = self._find_node(result.node_ids[0])
            if node is not None:
                try:
                    spec = self.registry.get(node.spec)
                except Exception:
                    spec = None
                self.details.show_node(
                    node,
                    spec,
                    self.project.resources,
                    self.project.nodes,
                    self.project.edges,
                    self.project.subblueprints,
                )

    def _make_unique_node_id(self, spec: NodeSpec) -> str:
        base = spec.spec_id.split(".")[-1].replace("-", "_")
        base = re.sub(r"[^A-Za-z0-9_]+", "_", base).strip("_") or "node"
        existing = {node.id for node in self.project.nodes}
        if base not in existing:
            return base
        index = 2
        while f"{base}_{index}" in existing:
            index += 1
        return f"{base}_{index}"

    def _add_node_at_position(self, spec: NodeSpec, x: float, y: float) -> BlueprintV2Node:
        self._begin_edit(f"添加节点:{spec.spec_id}")
        node_id = self._make_unique_node_id(spec)
        node = BlueprintV2Node(
            id=node_id,
            spec=spec.spec_id,
            title=spec.label,
            position=Position(x, y),
            params=spec.param_defaults(),
        )
        self.project.nodes.append(node)
        self.dirty = True
        return node

    def _suggest_new_node_position_for_current_workspace(
        self,
        *,
        center_node: bool = True,
    ) -> QPointF:
        viewport_pos = None
        shell = getattr(self, "final_workbench_shell", None)
        if shell is not None and hasattr(shell, "suggest_canvas_creation_viewport_point"):
            viewport_pos = shell.suggest_canvas_creation_viewport_point(self.canvas)
        return self.canvas.suggest_new_node_position(
            viewport_pos,
            center_node=center_node,
        )

    def _add_node_from_spec(self, spec: NodeSpec) -> None:
        pos = self._suggest_new_node_position_for_current_workspace()
        node = self._add_node_at_position(spec, pos.x(), pos.y())
        self._refresh_project_views(f"已添加节点：{node.title} ({node.id})")
        self.canvas.select_node(node.id, center=False)
        self.selected_node_id = node.id
        self.selected_edge_id = ""
        self.selected_node_ids = [node.id]
        self.selected_edge_ids = []
        self.details.show_node(node, spec, self.project.resources, self.project.nodes, self.project.edges, self.project.subblueprints)
        self.status.showMessage(f"已添加节点：{node.id} | spec={spec.spec_id}", 6000)

    def _open_add_node_dialog_at_current_workspace_position(self) -> None:
        pos = self._suggest_new_node_position_for_current_workspace()
        self._open_add_node_dialog_at(float(pos.x()), float(pos.y()))

    def _open_add_node_dialog_at(self, x: float, y: float) -> None:
        dialog = NodeSearchDialog(
            self.registry,
            title="添加节点",
            hint="从 NodeSpec 注册表中搜索并添加节点。",
            parent=self,
        )
        if dialog.exec() != NodeSearchDialog.Accepted:
            return
        spec = dialog.selected_spec()
        node = self._add_node_at_position(spec, x, y)
        self._refresh_project_views(f"已添加节点：{node.title} ({node.id})")
        self.canvas.select_node(node.id, center=False)
        self.selected_node_id = node.id
        self.selected_edge_id = ""
        self.selected_node_ids = [node.id]
        self.selected_edge_ids = []
        self.details.show_node(node, spec, self.project.resources, self.project.nodes, self.project.edges, self.project.subblueprints)
        self.status.showMessage(f"已添加节点：{node.id} | spec={spec.spec_id}", 6000)


    def _make_unique_resource_id(self, resource_type: str = "template_image") -> str:
        prefix = re.sub(r"[^A-Za-z0-9_]+", "_", resource_type).strip("_") or "resource"
        existing = {resource.id for resource in self.project.resources}
        if prefix not in existing:
            return prefix
        index = 2
        while f"{prefix}_{index}" in existing:
            index += 1
        return f"{prefix}_{index}"

    def _find_resource(self, resource_id: str) -> BlueprintV2Resource | None:
        return next((resource for resource in self.project.resources if resource.id == resource_id), None)

    def _collect_resource_refs(self, resource_id: str) -> list[str]:
        refs: list[str] = []

        def scan(value: Any, path: str) -> None:
            if isinstance(value, str):
                if value == resource_id:
                    refs.append(path)
            elif isinstance(value, dict):
                for key, child in value.items():
                    scan(child, f"{path}.{key}")
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    scan(child, f"{path}[{index}]")

        for node in self.project.nodes:
            scan(node.params, f"node:{node.id}.params")
            scan(node.ui, f"node:{node.id}.ui")
        for edge in self.project.edges:
            if edge.label == resource_id:
                refs.append(f"edge:{edge.id}.label")
            if edge.note == resource_id:
                refs.append(f"edge:{edge.id}.note")
        for watcher in self.project.watchers:
            if watcher.watch_node == resource_id:
                refs.append(f"watcher:{watcher.id}.watch_node")
            if watcher.target_node == resource_id:
                refs.append(f"watcher:{watcher.id}.target_node")
            if watcher.note == resource_id:
                refs.append(f"watcher:{watcher.id}.note")
        return refs

    def _replace_resource_refs(self, old_id: str, new_id: str) -> None:
        def replace(value: Any) -> Any:
            if isinstance(value, str):
                return new_id if value == old_id else value
            if isinstance(value, dict):
                return {key: replace(child) for key, child in value.items()}
            if isinstance(value, list):
                return [replace(child) for child in value]
            return value

        for node in self.project.nodes:
            node.params = replace(node.params)
            node.ui = replace(node.ui)
        for edge in self.project.edges:
            if edge.label == old_id:
                edge.label = new_id
            if edge.note == old_id:
                edge.note = new_id
        for watcher in self.project.watchers:
            if watcher.watch_node == old_id:
                watcher.watch_node = new_id
            if watcher.target_node == old_id:
                watcher.target_node = new_id
            if watcher.note == old_id:
                watcher.note = new_id

    def _on_resource_selected(self, resource_id: str) -> None:
        resource = self._find_resource(resource_id)
        if resource is None:
            return
        self.selected_resource_id = resource_id
        self.selected_node_id = ""
        self.selected_edge_id = ""
        self.selected_instance_id = ""
        self.selected_instance_ids = []
        self.selected_group_id = ""
        self.selected_node_ids = []
        self.selected_edge_ids = []
        self.details.show_resource(resource, self._collect_resource_refs(resource_id), self.project_path, self.project.resources)
        self._show_workbench_panel("details")
        self._refresh_unified_inspector_projection()
        self.status.showMessage(f"已选中资源：{resource.id} | type={resource.resource_type}", 6000)

    def _existing_resource_reference_node(
        self,
        resource: BlueprintV2Resource,
    ) -> BlueprintV2Node | None:
        spec_id = self._resource_node_spec_id_for_type(resource.resource_type)
        if not spec_id:
            return None
        return next(
            (
                node
                for node in self.project.nodes
                if node.spec == spec_id
                and str(node.params.get("resource_id", "") or "") == resource.id
            ),
            None,
        )

    def _build_resource_reference_node_at(
        self,
        resource: BlueprintV2Resource,
        *,
        x: float,
        y: float,
    ) -> tuple[BlueprintV2Node, NodeSpec]:
        spec_id = self._resource_node_spec_id_for_type(resource.resource_type)
        if not spec_id:
            raise ValueError(
                f"资源类型 {resource.resource_type!r} 没有正式 Resource NodeSpec"
            )
        spec = self.registry.get(spec_id)
        node_id = self._make_unique_node_id_by_base(f"{resource.id}_ref")
        params = spec.param_defaults()
        params["resource_id"] = resource.id
        return (
            BlueprintV2Node(
                id=node_id,
                spec=spec.spec_id,
                title=spec.label,
                position=Position(float(x), float(y)),
                params=params,
                note=f"引用资源：{resource.name or resource.id or spec.label}",
            ),
            spec,
        )

    def _find_existing_scene_capture_assembly(
        self,
        capture_source_resource_id: str,
        capture_transport_resource_id: str,
    ) -> BlueprintV2Node | None:
        for node in self.project.nodes:
            if node.spec != "orchestrator.scene_state_source":
                continue
            source = self._connected_resource_for_node(
                node.id,
                "capture_source",
                "capture_source",
            )
            transport = self._connected_resource_for_node(
                node.id,
                "capture_transport",
                "capture_transport",
            )
            if (
                source is not None
                and transport is not None
                and source.id == capture_source_resource_id
                and transport.id == capture_transport_resource_id
            ):
                return node
        return None

    def assemble_scene_capture_authoring(self, seed_resource_id: str = "") -> None:
        """Create the normal Blueprint v2 perception fragment for one valid pair.

        This is authoring sugar only: it creates ordinary Resource NodeSpecs,
        ordinary resource edges, and one orchestrator.scene_state_source node.
        RuntimePlan compilation and the unique Runner remain the only execution
        path.
        """

        catalog = build_scene_capture_authoring_catalog(self.project)
        candidates = catalog.for_seed_resource(str(seed_resource_id or ""))
        if not candidates:
            capture_sources = [
                item.id
                for item in self.project.resources
                if item.resource_type == "capture_source"
            ]
            capture_transports = [
                item.id
                for item in self.project.resources
                if item.resource_type == "capture_transport"
            ]
            detail = (
                "需要至少一个正式 CaptureSource 与一个兼容 CaptureTransport。\n\n"
                f"CaptureSource: {', '.join(capture_sources) or '<none>'}\n"
                f"CaptureTransport: {', '.join(capture_transports) or '<none>'}"
            )
            if seed_resource_id:
                detail += (
                    f"\n\n当前资源 {seed_resource_id!r} 没有可用的兼容配对。"
                    "请检查 source_kind / coordinate_space 与 Provider。"
                )
            QMessageBox.information(self, "没有可装配的场景感知组合", detail)
            return

        candidate = candidates[0]
        if len(candidates) > 1:
            labels = [item.label() for item in candidates]
            selected, accepted = QInputDialog.getItem(
                self,
                "装配场景感知",
                (
                    "选择 CaptureSource + CaptureTransport：\n"
                    "这里只生成正常 Blueprint v2 节点与资源连线，不会自动改后端或建立 fallback。"
                ),
                labels,
                0,
                False,
            )
            if not accepted or not selected:
                self.status.showMessage("已取消场景感知装配。", 3000)
                return
            candidate = candidates[labels.index(selected)]

        existing_scene = self._find_existing_scene_capture_assembly(
            candidate.capture_source_resource_id,
            candidate.capture_transport_resource_id,
        )
        if existing_scene is not None:
            try:
                scene_spec = self.registry.get(existing_scene.spec)
            except Exception:
                scene_spec = None
            self.canvas.select_node(existing_scene.id, center=False)
            self.selected_node_id = existing_scene.id
            self.selected_node_ids = [existing_scene.id]
            self.selected_edge_id = ""
            self.selected_edge_ids = []
            self.selected_resource_id = ""
            self.details.show_node(
                existing_scene,
                scene_spec,
                self.project.resources,
                self.project.nodes,
                self.project.edges,
                self.project.subblueprints,
            )
            self._show_workbench_panel("details")
            self.status.showMessage(
                "该 CaptureSource + CaptureTransport 已经装配到场景状态源，已定位现有节点。",
                8000,
            )
            return

        capture_source = self._find_resource(candidate.capture_source_resource_id)
        capture_transport = self._find_resource(candidate.capture_transport_resource_id)
        if capture_source is None or capture_transport is None:
            QMessageBox.warning(
                self,
                "场景感知装配失败",
                "资源在选择后发生变化；请刷新资源面板后重试。",
            )
            return

        scene_spec = self.registry.get("orchestrator.scene_state_source")
        center = self._suggest_new_node_position_for_current_workspace()
        scene_x = float(center.x())
        scene_y = float(center.y())

        source_ref = self._existing_resource_reference_node(capture_source)
        source_ref_new = False
        if source_ref is None:
            source_ref, source_ref_spec = self._build_resource_reference_node_at(
                capture_source,
                x=scene_x - 360.0,
                y=scene_y - 90.0,
            )
            source_ref_new = True
        else:
            source_ref_spec = self.registry.get(source_ref.spec)

        transport_ref = self._existing_resource_reference_node(capture_transport)
        transport_ref_new = False
        if transport_ref is None:
            transport_ref, transport_ref_spec = self._build_resource_reference_node_at(
                capture_transport,
                x=scene_x - 360.0,
                y=scene_y + 90.0,
            )
            transport_ref_new = True
        else:
            transport_ref_spec = self.registry.get(transport_ref.spec)

        scene_params = scene_spec.param_defaults()
        perception_profile = dict(scene_params.get("perception_profile", {}) or {})
        perception_profile["coordinate_space"] = candidate.coordinate_space
        scene_params["perception_profile"] = perception_profile
        scene_node = BlueprintV2Node(
            id=self._make_unique_node_id(scene_spec),
            spec=scene_spec.spec_id,
            title=scene_spec.label,
            position=Position(scene_x, scene_y),
            params=scene_params,
            note=(
                "由场景感知装配器创建："
                f"{candidate.capture_source_resource_id} + "
                f"{candidate.capture_transport_resource_id}"
            ),
        )

        source_output = next(
            (
                port
                for port in source_ref_spec.outputs
                if port.layer == "resource" and port.port_type == "capture_source"
            ),
            None,
        )
        transport_output = next(
            (
                port
                for port in transport_ref_spec.outputs
                if port.layer == "resource" and port.port_type == "capture_transport"
            ),
            None,
        )
        scene_source_input = next(
            (port for port in scene_spec.inputs if port.name == "capture_source"),
            None,
        )
        scene_transport_input = next(
            (port for port in scene_spec.inputs if port.name == "capture_transport"),
            None,
        )
        if (
            source_output is None
            or transport_output is None
            or scene_source_input is None
            or scene_transport_input is None
        ):
            QMessageBox.warning(
                self,
                "场景感知装配失败",
                "NodeSpec 端口契约不完整；没有修改当前 Blueprint。",
            )
            return

        source_compat = validate_new_authoring_connection(
            source_output,
            scene_source_input,
        )
        transport_compat = validate_new_authoring_connection(
            transport_output,
            scene_transport_input,
        )
        if not source_compat.ok or not transport_compat.ok:
            QMessageBox.warning(
                self,
                "场景感知装配失败",
                (
                    "正式 PortSpec 拒绝资源连线；没有修改当前 Blueprint。\n\n"
                    f"CaptureSource: {source_compat.message}\n"
                    f"CaptureTransport: {transport_compat.message}"
                ),
            )
            return

        source_edge = BlueprintV2Edge(
            id=self._make_unique_edge_id(
                source_ref.id,
                source_output.name,
                scene_node.id,
                scene_source_input.name,
            ),
            kind="resource",
            src_node=source_ref.id,
            src_port=source_output.name,
            dst_node=scene_node.id,
            dst_port=scene_source_input.name,
        )
        transport_edge = BlueprintV2Edge(
            id=self._make_unique_edge_id(
                transport_ref.id,
                transport_output.name,
                scene_node.id,
                scene_transport_input.name,
            ),
            kind="resource",
            src_node=transport_ref.id,
            src_port=transport_output.name,
            dst_node=scene_node.id,
            dst_port=scene_transport_input.name,
        )

        self._begin_edit(
            "装配场景感知:"
            f"{candidate.capture_source_resource_id}+"
            f"{candidate.capture_transport_resource_id}"
        )
        if source_ref_new:
            self.project.nodes.append(source_ref)
        if transport_ref_new:
            self.project.nodes.append(transport_ref)
        self.project.nodes.append(scene_node)
        self.project.edges.extend([source_edge, transport_edge])
        if not str(self.project.entry_node or "").strip():
            self.project.entry_node = scene_node.id
        self.dirty = True

        self._refresh_project_views(
            "已装配场景感知："
            f"{candidate.capture_source_resource_id} + "
            f"{candidate.capture_transport_resource_id} -> {scene_node.id}"
        )
        self.canvas.select_node(scene_node.id, center=False)
        self.selected_node_id = scene_node.id
        self.selected_node_ids = [scene_node.id]
        self.selected_edge_id = ""
        self.selected_edge_ids = []
        self.selected_resource_id = ""
        self.details.show_node(
            scene_node,
            scene_spec,
            self.project.resources,
            self.project.nodes,
            self.project.edges,
            self.project.subblueprints,
        )
        self.details.activate_edit_tab(focus_primary=False)
        self._show_workbench_panel("details")
        self.status.showMessage(
            "场景感知已装配："
            f"{candidate.provider_id} / {candidate.source_kind} / "
            f"{candidate.coordinate_space}。"
            "保存后会继续走 Blueprint v2 -> RuntimePlan -> 唯一 Runner。",
            10000,
        )

    def attach_scene_state_resource_authoring(self, resource_id: str = "") -> None:
        """Attach one saved perception/profile resource to a SceneStateSource.

        The operation creates only a normal Resource NodeSpec reference and one
        ordinary resource edge. PortSpec compatibility remains the authoring
        truth; compiler/RuntimePlan/Runner semantics are untouched.
        """

        allowed_types = {
            "observer_profile",
            "evidence_resolution_profile",
            "evidence_fusion_profile",
            "temporal_scene_profile",
            "scene_context_classifier_profile",
        }
        resource = self._find_resource(str(resource_id or "")) if resource_id else None
        if resource is None:
            candidates = [
                item
                for item in self.project.resources
                if item.resource_type in allowed_types
            ]
            if not candidates:
                QMessageBox.information(
                    self,
                    "没有可挂接的场景配置",
                    (
                        "当前 Blueprint 尚未创建 Observer/Profile 资源。\n\n"
                        "请先从资源面板“新增”创建 observer_profile，"
                        "或 Evidence / Temporal / SceneContext 配置，然后再挂接到场景状态源。"
                    ),
                )
                return
            labels = [
                f"{item.name or item.id}  ·  {item.id}  [{item.resource_type}]"
                for item in candidates
            ]
            selected, accepted = QInputDialog.getItem(
                self,
                "挂接场景配置",
                "选择要挂接到 SceneStateSource 的资源：",
                labels,
                0,
                False,
            )
            if not accepted or not selected:
                return
            resource = candidates[labels.index(selected)]

        if resource.resource_type not in allowed_types:
            QMessageBox.information(
                self,
                "资源类型不支持",
                f"{resource.resource_type} 不是 SceneStateSource 的观察/证据/时序配置资源。",
            )
            return

        scene_nodes = [
            node
            for node in self.project.nodes
            if node.spec == "orchestrator.scene_state_source"
        ]
        if not scene_nodes:
            QMessageBox.information(
                self,
                "还没有场景状态源",
                (
                    "请先使用“装配场景感知...”把 CaptureSource + CaptureTransport "
                    "装配成 SceneStateSource，再挂接观察器与证据配置。"
                ),
            )
            return

        scene_node = scene_nodes[0]
        if len(scene_nodes) > 1:
            labels = [
                f"{node.title or '场景状态源'}  ·  {node.id}"
                for node in scene_nodes
            ]
            selected, accepted = QInputDialog.getItem(
                self,
                "选择场景状态源",
                f"将 {resource.name or resource.id} 挂接到哪个 SceneStateSource：",
                labels,
                0,
                False,
            )
            if not accepted or not selected:
                return
            scene_node = scene_nodes[labels.index(selected)]

        try:
            scene_spec = self.registry.get(scene_node.spec)
            resource_spec_id = self._resource_node_spec_id_for_type(resource.resource_type)
            if not resource_spec_id:
                raise ValueError(
                    f"资源类型 {resource.resource_type!r} 没有正式 Resource NodeSpec"
                )
            resource_spec = self.registry.get(resource_spec_id)
        except Exception as exc:
            QMessageBox.warning(self, "NodeSpec 缺失", str(exc))
            return

        output_candidates = [
            port
            for port in resource_spec.outputs
            if port.layer == "resource"
        ]
        compatible_pairs = []
        for output_port in output_candidates:
            for input_port in scene_spec.inputs:
                if input_port.layer != "resource":
                    continue
                compatibility = validate_new_authoring_connection(
                    output_port,
                    input_port,
                )
                if compatibility.ok:
                    compatible_pairs.append((output_port, input_port))
        if len(compatible_pairs) != 1:
            QMessageBox.warning(
                self,
                "场景配置端口不明确",
                (
                    f"资源 {resource.id} 与 SceneStateSource 的正式 PortSpec "
                    f"得到 {len(compatible_pairs)} 个兼容端口；没有修改 Blueprint。"
                ),
            )
            return
        output_port, input_port = compatible_pairs[0]

        existing_same = None
        occupied_edges = []
        for edge in self.project.edges:
            if (
                edge.enabled
                and edge.dst_node == scene_node.id
                and edge.dst_port == input_port.name
            ):
                occupied_edges.append(edge)
                source_node = self._find_node(edge.src_node)
                if (
                    source_node is not None
                    and source_node.spec == resource_spec.spec_id
                    and str(source_node.params.get("resource_id", "") or "") == resource.id
                ):
                    existing_same = edge

        if existing_same is not None:
            self.canvas.select_node(scene_node.id, center=False)
            self.selected_node_id = scene_node.id
            self.selected_node_ids = [scene_node.id]
            self.selected_edge_id = ""
            self.selected_edge_ids = []
            self.selected_resource_id = ""
            self.details.show_node(
                scene_node,
                scene_spec,
                self.project.resources,
                self.project.nodes,
                self.project.edges,
                self.project.subblueprints,
            )
            self._show_workbench_panel("details")
            self.status.showMessage(
                f"{resource.id} 已挂接到 {scene_node.id}.{input_port.name}，已定位现有场景状态源。",
                8000,
            )
            return

        if occupied_edges:
            answer = QMessageBox.question(
                self,
                "替换已有场景配置？",
                (
                    f"{scene_node.id}.{input_port.name} 已有资源输入。\n\n"
                    f"是否显式替换为 {resource.name or resource.id} ({resource.id})？"
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        reference_node = self._existing_resource_reference_node(resource)
        reference_new = False
        if reference_node is None:
            scene_x = float(scene_node.position.x)
            scene_y = float(scene_node.position.y)
            index = [
                "observer_profile",
                "evidence_resolution_profile",
                "evidence_fusion_profile",
                "temporal_scene_profile",
                "scene_context_classifier_profile",
            ].index(resource.resource_type)
            reference_node, _spec = self._build_resource_reference_node_at(
                resource,
                x=scene_x - 360.0,
                y=scene_y + 210.0 + index * 100.0,
            )
            reference_new = True

        edge = BlueprintV2Edge(
            id=self._make_unique_edge_id(
                reference_node.id,
                output_port.name,
                scene_node.id,
                input_port.name,
            ),
            kind="resource",
            src_node=reference_node.id,
            src_port=output_port.name,
            dst_node=scene_node.id,
            dst_port=input_port.name,
        )

        self._begin_edit(
            f"挂接场景配置:{resource.id}->{scene_node.id}.{input_port.name}"
        )
        if occupied_edges:
            occupied_ids = {item.id for item in occupied_edges}
            self.project.edges = [
                item for item in self.project.edges if item.id not in occupied_ids
            ]
        if reference_new:
            self.project.nodes.append(reference_node)
        self.project.edges.append(edge)
        self.dirty = True

        self._refresh_project_views(
            f"已挂接场景配置：{resource.id} -> {scene_node.id}.{input_port.name}"
        )
        self.canvas.select_node(scene_node.id, center=False)
        self.selected_node_id = scene_node.id
        self.selected_node_ids = [scene_node.id]
        self.selected_edge_id = ""
        self.selected_edge_ids = []
        self.selected_resource_id = ""
        self.details.show_node(
            scene_node,
            scene_spec,
            self.project.resources,
            self.project.nodes,
            self.project.edges,
            self.project.subblueprints,
        )
        self._show_workbench_panel("details")
        self.status.showMessage(
            (
                f"已挂接 {resource.resource_type}: {resource.id} -> "
                f"{scene_node.id}.{input_port.name}。"
                "保存/编译仍走 canonical Blueprint v2 -> RuntimePlan -> 唯一 Runner。"
            ),
            10000,
        )

    def _resource_node_spec_id_for_type(self, resource_type: str) -> str:
        return self.RESOURCE_NODE_SPEC_BY_TYPE.get(normalize_resource_type(resource_type), "")

    def _build_reference_node_for_resource(self, resource: BlueprintV2Resource) -> tuple[BlueprintV2Node, NodeSpec] | None:
        """Build one normal Resource NodeSpec reference without mutating the project."""

        spec_id = self._resource_node_spec_id_for_type(resource.resource_type)
        if not spec_id:
            return None
        spec = self.registry.get(spec_id)
        pos = self._suggest_new_node_position_for_current_workspace()
        base_id = f"{resource.id}_ref"
        node_id = self._make_unique_node_id_by_base(base_id)
        params = spec.param_defaults()
        params["resource_id"] = resource.id
        node = BlueprintV2Node(
            id=node_id,
            spec=spec.spec_id,
            title=spec.label,
            position=Position(float(pos.x()), float(pos.y())),
            params=params,
            note=f"引用资源：{resource.name or resource.id or spec.label}",
        )
        return node, spec

    def _create_reference_node_for_resource(self, resource_id: str) -> None:
        resource = self._find_resource(resource_id)
        if resource is None:
            self.status.showMessage(f"创建引用节点失败：资源不存在 {resource_id}", 7000)
            return
        try:
            appended = self._build_reference_node_for_resource(resource)
        except Exception as exc:
            QMessageBox.warning(self, "NodeSpec 缺失", f"无法创建引用节点：{exc}")
            return
        if appended is None:
            QMessageBox.information(
                self,
                "暂不支持",
                (
                    f"资源类型 {resource.resource_type} 暂时没有对应的资源节点。\n\n"
                    "当前仅对具有正式 Resource NodeSpec 的资源类型提供引用节点。"
                ),
            )
            return
        node, spec = appended
        self._begin_edit(f"创建资源引用节点:{resource.id}")
        self.project.nodes.append(node)
        self.dirty = True

        self._refresh_project_views(f"已创建资源引用节点：{resource.id} -> {node.id}")
        self.canvas.select_node(node.id, center=False)
        self.selected_node_id = node.id
        self.selected_edge_id = ""
        self.selected_group_id = ""
        self.selected_resource_id = ""
        self.selected_node_ids = [node.id]
        self.selected_edge_ids = []
        self.details.show_node(node, spec, self.project.resources, self.project.nodes, self.project.edges, self.project.subblueprints)
        self.details.activate_edit_tab(focus_primary=True)
        self._show_workbench_panel("details")
        self.status.showMessage(
            f"已创建引用节点：{node.id} | resource_id={resource.id}",
            8000,
        )

    def _add_resource_of_type(
        self,
        resource_type: str,
        *,
        create_reference_node: bool = False,
        copy_from: BlueprintV2Resource | None = None,
    ) -> BlueprintV2Resource | None:
        resource_type = normalize_resource_type(resource_type)
        if resource_type not in RESOURCE_TYPE_IDS:
            QMessageBox.warning(self, "资源类型无效", f"未知资源类型：{resource_type}")
            return None
        if resource_type not in RESOURCE_CREATABLE_TYPE_IDS:
            QMessageBox.information(
                self,
                "兼容资源仅可迁移",
                (
                    f"{resource_type} 仅保留用于旧 Blueprint 兼容与显式迁移。\n\n"
                    "新产品作者入口请使用 Product Window Target Binding，并在截图/输入资源中声明 target_role=primary。"
                ),
            )
            return None
        resource_id = self._make_unique_resource_id(resource_type)
        default_name = default_resource_name(resource_type)
        default_value = default_resource_value(resource_type, resource_id)
        if copy_from is not None:
            default_name = f"{copy_from.name}（副本）"
            default_value = copy.deepcopy(copy_from.value)

        descriptor = descriptor_for_resource_type(resource_type)
        calibration_resources = []
        if descriptor is not None:
            dialog = GuidedResourceCreationDialog(
                resource_type,
                resource_id,
                default_name,
                default_value,
                self.project.resources,
                window_service=self.window_service,
                capture_frame=self._capture_bound_authoring_frame,
                project_path=self.project_path,
                parent=self,
            )
            if dialog.exec() != QDialog.Accepted:
                self.status.showMessage("已取消创建资源；项目未修改。", 4000)
                return None
            payload = dialog.payload()
            if not isinstance(payload, dict):
                return None
            value = payload.get("value")
            if not isinstance(value, dict):
                return None
            calibration_resources = payload["calibration_resources"]
            resource = BlueprintV2Resource(
                id=str(payload.get("id", resource_id)),
                resource_type=resource_type,
                name=str(payload.get("name", default_name)),
                value=dict(value),
                note=str(payload.get("note", "")),
            )
        else:
            resource = BlueprintV2Resource(
                id=resource_id,
                resource_type=resource_type,
                name=default_name,
                value=default_value,
                note="",
            )

        reference: tuple[BlueprintV2Node, NodeSpec] | None = None
        if create_reference_node:
            try:
                reference = self._build_reference_node_for_resource(resource)
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    "Resource NodeSpec 缺失",
                    f"无法为 {resource_type} 创建正式 Resource Node：{exc}",
                )
                return None
            if reference is None:
                QMessageBox.warning(
                    self,
                    "Resource NodeSpec 缺失",
                    f"资源类型 {resource_type} 没有正式 Resource NodeSpec，Self-Authoring Seed 设置未提交。",
                )
                return None

        self._begin_edit(f"新增资源:{resource.id}")
        self.project.resources.extend(calibration_resources)
        self.project.resources.append(resource)
        node = None
        spec = None
        if reference is not None:
            node, spec = reference
            self.project.nodes.append(node)
        self.dirty = True
        suffix = f" + Resource Node {node.id}" if node is not None else ""
        self._refresh_project_views(
            f"已新增资源：{resource.id}{suffix}",
            rebuild_canvas=bool(node is not None),
        )

        if node is not None and spec is not None:
            self.canvas.select_node(node.id, center=False)
            self.selected_node_id = node.id
            self.selected_node_ids = [node.id]
            self.selected_resource_id = ""
            self.selected_edge_id = ""
            self.selected_edge_ids = []
            self.details.show_node(
                node, spec, self.project.resources, self.project.nodes, self.project.edges, self.project.subblueprints
            )
            self.details.activate_edit_tab(focus_primary=True)
            self._show_workbench_panel("details")
        else:
            self.resource_panel.select_resource(resource.id)
            self.details.show_resource(
                resource,
                [],
                self.project_path,
                self.project.resources,
                prefer_edit=True,
            )
            self._show_workbench_panel("details")
            self.selected_resource_id = resource.id
        return resource

    def _duplicate_action_pool(self, resource_id: str) -> None:
        resource = self._find_resource(resource_id)
        if resource is not None:
            self._add_resource_of_type(resource.resource_type, copy_from=resource)

    def _add_resource(self) -> None:
        labels = [label_for_resource_type(type_id) for type_id in RESOURCE_CREATABLE_TYPE_IDS]
        label, ok = QInputDialog.getItem(
            self,
            "新增资源",
            "选择资源类型：",
            labels,
            0,
            False,
        )
        if not ok:
            return
        index = labels.index(label) if label in labels else 0
        resource_type = RESOURCE_CREATABLE_TYPE_IDS[index]
        resource_id = self._make_unique_resource_id(resource_type)
        default_name = default_resource_name(resource_type)
        default_value = default_resource_value(resource_type, resource_id)

        descriptor = descriptor_for_resource_type(resource_type)
        calibration_resources = []
        if descriptor is not None:
            dialog = GuidedResourceCreationDialog(
                resource_type,
                resource_id,
                default_name,
                default_value,
                self.project.resources,
                window_service=self.window_service,
                capture_frame=self._capture_bound_authoring_frame,
                project_path=self.project_path,
                parent=self,
            )
            if dialog.exec() != QDialog.Accepted:
                self.status.showMessage("已取消创建资源；项目未修改。", 4000)
                return
            payload = dialog.payload()
            if not isinstance(payload, dict):
                return
            value = payload.get("value")
            if not isinstance(value, dict):
                return
            calibration_resources = payload["calibration_resources"]
            resource = BlueprintV2Resource(
                id=str(payload.get("id", resource_id)),
                resource_type=resource_type,
                name=str(payload.get("name", default_name)),
                value=dict(value),
                note=str(payload.get("note", "")),
            )
        else:
            resource = BlueprintV2Resource(
                id=resource_id,
                resource_type=resource_type,
                name=default_name,
                value=default_value,
                note="",
            )

        self._begin_edit(f"新增资源:{resource.id}")
        self.project.resources.extend(calibration_resources)
        self.project.resources.append(resource)
        self.dirty = True
        self._refresh_project_views(f"已新增资源：{resource.id}", rebuild_canvas=False)
        self.resource_panel.select_resource(resource.id)
        self.details.show_resource(
            resource,
            [],
            self.project_path,
            self.project.resources,
            prefer_edit=True,
        )
        self._show_workbench_panel("details")
        self.selected_resource_id = resource.id

    def _apply_resource_update(self, old_resource_id: str, payload: object) -> None:
        resource = self._find_resource(old_resource_id)
        if resource is None or not isinstance(payload, dict):
            return

        new_id = str(payload.get("id", old_resource_id)).strip() or old_resource_id
        if new_id != old_resource_id and self._find_resource(new_id) is not None:
            QMessageBox.warning(self, "资源 ID 冲突", f"资源 ID 已存在：{new_id}")
            return

        new_type = normalize_resource_type(
            str(payload.get("resource_type", resource.resource_type)).strip() or resource.resource_type
        )
        raw_value = payload.get("value")
        if not isinstance(raw_value, dict):
            QMessageBox.warning(self, "资源内容无效", "资源 value 必须是 JSON 对象。")
            return
        candidate_value = copy.deepcopy(raw_value)

        identity_issues = validate_formal_resource_identity_stability(
            resource.resource_type,
            resource.value,
            candidate_value,
        )
        if identity_issues:
            QMessageBox.warning(
                self,
                "资源身份不可修改",
                "无法应用；正式资源身份必须稳定，项目、dirty 与 undo 均未修改。\n\n"
                + "\n".join(f"• {issue.as_text()}" for issue in identity_issues),
            )
            return

        # Validate the immutable candidate before opening an undo transaction or
        # touching the live model.  Include a candidate copy in the resource
        # index so cross-resource references are checked against the final ID.
        candidate_resources = [
            copy.deepcopy(item)
            for item in self.project.resources
            if item is not resource and item.id not in {old_resource_id, new_id}
        ]
        calibration_resources = payload.get("calibration_resources", [])
        if any(item.id == new_id or self._find_resource(item.id) is not None for item in calibration_resources):
            QMessageBox.warning(self, "资源 ID 冲突", "从截图创建的资源 ID 已在蓝图中使用。")
            return
        candidate_resources.extend(calibration_resources)
        candidate_resources.append(
            BlueprintV2Resource(
                id=new_id,
                resource_type=new_type,
                name=str(payload.get("name", resource.name)),
                value=copy.deepcopy(candidate_value),
                note=str(payload.get("note", resource.note)),
            )
        )
        synced_yolo = {}
        old_model_id = resource.value.get("model_resource_id")
        if (resource.resource_type == new_type == "model_resource" and old_model_id
                and get_path(candidate_value, "artifact_descriptor.kind") == "yolo_local_artifact_v0_1"):
            binding = {
                "model_resource_id": candidate_value.get("model_resource_id"),
                "path": get_path(candidate_value, "artifact_descriptor.path", ""),
            }
            for item in candidate_resources:
                if (item.resource_type == "yolo_model" and item.value.get("model_resource_id") == old_model_id
                        and any(item.value.get(key) != value for key, value in binding.items())):
                    item.value.update(binding)
                    synced_yolo[item.id] = item.value
        issues = validate_formal_resource_candidate(
            new_type,
            new_id,
            candidate_value,
            candidate_resources,
        )
        if issues:
            QMessageBox.warning(
                self,
                "资源校验失败",
                "无法应用；项目、dirty 与 undo 均未修改。\n\n"
                + "\n".join(f"• {issue.as_text()}" for issue in issues),
            )
            return

        candidate_project = copy.copy(self.project)
        candidate_project.resources = candidate_resources
        project_resource_errors = validate_project_authoring_resource_closure(candidate_project)
        if project_resource_errors:
            QMessageBox.warning(
                self,
                "资源引用闭包校验失败",
                "无法应用；候选资源集合存在悬空引用或无效正式资源，项目、dirty 与 undo 均未修改。\n\n"
                + "\n".join(f"• {item}" for item in project_resource_errors[:20]),
            )
            return

        self._begin_edit(f"修改资源:{old_resource_id}")
        self.project.resources.extend(calibration_resources)
        if new_id != old_resource_id:
            self._replace_resource_refs(old_resource_id, new_id)
            resource.id = new_id

        resource.resource_type = new_type
        resource.name = str(payload.get("name", resource.name))
        resource.note = str(payload.get("note", resource.note))
        resource.value = copy.deepcopy(candidate_value)
        for item in self.project.resources:
            if item.id in synced_yolo:
                item.value = synced_yolo[item.id]

        self.selected_resource_id = resource.id
        self.dirty = True
        self._refresh_project_views(f"已应用资源修改：{resource.id}")
        self.resource_panel.select_resource(resource.id)
        self.details.show_resource(
            resource,
            self._collect_resource_refs(resource.id),
            self.project_path,
            self.project.resources,
        )
        self._show_workbench_panel("details")
        message = f"已应用资源修改：{resource.id}"
        if synced_yolo:
            message += "；已同步 YOLO 模型引用：" + "、".join(synced_yolo)
        self.status.showMessage(message, 6000)

    def _delete_resource(self, resource_id: str) -> None:
        if not self._allow_destructive_edit("删除运行项目资源"):
            return
        resource = self._find_resource(resource_id)
        if resource is None:
            return
        refs = self._collect_resource_refs(resource_id)
        if refs:
            preview = "\\n".join(refs[:12])
            more = f"\\n... 还有 {len(refs) - 12} 项" if len(refs) > 12 else ""
            message = (
                f"资源 {resource_id} 仍被引用：\\n{preview}{more}\\n\\n"
                "确定仍要删除吗？删除后这些引用不会自动清空。"
            )
        else:
            message = f"确定删除资源 {resource_id} 吗？"
        reply = QMessageBox.question(
            self,
            "删除资源",
            message,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        self._begin_edit(f"删除资源:{resource_id}")
        self.project.resources = [item for item in self.project.resources if item.id != resource_id]
        self.selected_resource_id = ""
        self.dirty = True
        self._refresh_project_views(f"已删除资源：{resource_id}")
        self._show_workbench_panel("resources")

    def _find_node(self, node_id: str) -> BlueprintV2Node | None:
        return next((node for node in self.project.nodes if node.id == node_id), None)

    def _find_subblueprint_instance(self, instance_id: str):
        return next(
            (
                instance
                for instance in self.project.subblueprint_instances
                if str(instance.instance_id) == str(instance_id)
            ),
            None,
        )

    def _instance_authoring_projections(self):
        canvas = self.active_document.canvas
        if canvas is not None and hasattr(canvas, "instance_authoring_projections"):
            cached = canvas.instance_authoring_projections()
            if cached or not self.project.subblueprint_instances:
                return cached
        return project_canonical_instances_for_authoring(
            self.project,
            self.registry,
            source_path=self.project_path,
        )

    def _apply_node_update(self, node_id: str, payload: object) -> None:
        node = self._find_node(node_id)
        if node is None or not isinstance(payload, dict):
            return
        params = payload.get("params")
        if node.spec == "resource.goal_adapter_profile" and isinstance(params, dict):
            issues = validate_goal_adapter_profile_for_authoring(params)
            if issues:
                QMessageBox.warning(
                    self,
                    "GoalAdapterProfile 校验失败",
                    "无法应用；正式目标适配配置无效，节点、dirty 与 undo 均未修改。\n\n"
                    + "\n".join(f"• {item}" for item in issues[:20]),
                )
                return
        self._begin_edit(f"修改节点:{node_id}")
        node.title = str(payload.get("title", node.title))
        node.note = str(payload.get("note", node.note))
        node.enabled = bool(payload.get("enabled", node.enabled))
        params = payload.get("params")
        if isinstance(params, dict):
            node.params = dict(params)
        self.dirty = True
        self._refresh_project_views(f"已应用节点修改：{node.id}")
        try:
            spec = self.registry.get(node.spec)
        except Exception:
            spec = None
        self.canvas.select_node(node.id, center=False)
        self.selected_node_id = node.id
        self.selected_edge_id = ""
        self.selected_node_ids = [node.id]
        self.selected_edge_ids = []
        self.details.show_node(node, spec, self.project.resources, self.project.nodes, self.project.edges, self.project.subblueprints)
        self.status.showMessage(f"已应用节点修改：{node.id}", 6000)




    def _compatible_target_candidates(self, source) -> list[NodeSearchCandidate]:
        candidates: list[NodeSearchCandidate] = []
        source_port = self._port_spec(source.node_id, source.port_name, "output")
        if source_port is None or not port_allows_new_authoring_edge(source_port):
            return candidates
        for spec in self.registry.authoring_all():
            for port in spec.inputs:
                if not port_allows_new_authoring_edge(port):
                    continue
                if port.layer != source_port.layer:
                    continue
                if not ports_type_compatible(source_port, port):
                    continue
                reason = f"连接到输入端口 {port.name} ({port.layer}/{port.port_type})"
                candidates.append(NodeSearchCandidate(spec=spec, target_port=port.name, reason=reason))
        return candidates

    def _create_node_from_wire(self, source, x: float, y: float) -> None:
        candidates = self._compatible_target_candidates(source)
        if not candidates:
            self.status.showMessage(f"没有兼容输入节点：{source.layer}/{source.port_type}", 8000)
            return

        dialog = NodeSearchDialog(
            self.registry,
            title="创建并连接节点",
            hint=(
                f"从 {source.node_id}.{source.port_name} ({source.layer}/{source.port_type}) 拖到了空白处。\\n"
                "请选择一个带有兼容输入端口的节点，创建后会自动连接。"
            ),
            candidates=candidates,
            parent=self,
        )
        if dialog.exec() != NodeSearchDialog.Accepted:
            self.status.showMessage("已取消创建节点。", 5000)
            return

        spec = dialog.selected_spec()
        target_port = dialog.selected_target_port
        node = self._add_node_at_position(spec, x, y)

        target = SimpleNamespace(node_id=node.id, port_name=target_port)
        ok, reason = self._validate_new_edge(source, target)
        if not ok:
            # Roll back the new node because auto-connect failed.
            self.project.nodes = [item for item in self.project.nodes if item.id != node.id]
            self.dirty = True
            self._refresh_project_views(f"创建节点后自动连接失败：{reason}")
            self.status.showMessage(f"自动连接失败：{reason}", 8000)
            return

        edge_id = self._make_unique_edge_id(source.node_id, source.port_name, node.id, target_port)
        edge = BlueprintV2Edge(
            id=edge_id,
            kind=source.layer,
            src_node=source.node_id,
            src_port=source.port_name,
            dst_node=node.id,
            dst_port=target_port,
        )
        self.project.edges.append(edge)
        self.dirty = True
        self._refresh_project_views(f"已创建节点并连接：{node.id}")
        self.canvas.select_edge(edge_id)
        self.selected_edge_id = edge_id
        self.selected_node_id = ""
        self.selected_instance_id = ""
        self.selected_node_ids = []
        self.selected_instance_ids = []
        self.selected_edge_ids = [edge_id]
        self.details.show_edge(edge)
        self.status.showMessage(
            f"已创建节点并连接：{source.node_id}.{source.port_name} -> {node.id}.{target_port}",
            9000,
        )

    def _on_port_hovered(self, message: str) -> None:
        if message:
            self.status.showMessage(message, 5000)

    def _make_unique_edge_id(self, src_node: str, src_port: str, dst_node: str, dst_port: str) -> str:
        def clean(text: str) -> str:
            return re.sub(r"[^A-Za-z0-9_]+", "_", text).strip("_") or "port"
        base = f"e_{clean(src_node)}_{clean(src_port)}_{clean(dst_node)}_{clean(dst_port)}"
        existing = {edge.id for edge in self.project.edges}
        if base not in existing:
            return base
        index = 2
        while f"{base}_{index}" in existing:
            index += 1
        return f"{base}_{index}"

    def _port_spec(self, node_id: str, port_name: str, direction: str):
        node = self._find_node(node_id)
        if node is not None:
            try:
                spec = self.registry.get(node.spec)
            except Exception:
                return None
            ports = spec.outputs if direction == "output" else spec.inputs
            return next((port for port in ports if port.name == port_name), None)
        return instance_port_spec(
            self._instance_authoring_projections(),
            node_id,
            port_name,
            direction,
        )

    def _validate_new_edge(self, source, target) -> tuple[bool, str]:
        if source.node_id == target.node_id:
            return False, "不能把节点连接到自己。"
        src_port = self._port_spec(source.node_id, source.port_name, "output")
        dst_port = self._port_spec(target.node_id, target.port_name, "input")
        if src_port is None:
            return False, f"来源端口不存在：{source.node_id}.{source.port_name}"
        if dst_port is None:
            return False, f"目标端口不存在：{target.node_id}.{target.port_name}"
        compatibility = validate_new_authoring_connection(src_port, dst_port)
        if not compatibility.ok:
            hint = ""
            if compatibility.code == "PORT_TYPE_MISMATCH":
                if src_port.port_type == "recognition_result" and dst_port.port_type == "action_target":
                    hint = "；请插入 target.from_recognition：识别结果 → ActionTarget → 输入动作。"
                elif src_port.port_type == "action_target" and dst_port.port_type == "recognition_result":
                    hint = "；目标端口需要 RecognitionResult，不接受 ActionTarget。请确认节点方向。"
                elif src_port.port_type == "recognition_result" and str(target.node_id).startswith("mouse"):
                    hint = "；鼠标动作只接 data/action_target，请先插入 target.from_recognition。"
            return False, f"{compatibility.message}{hint}"
        for edge in self.project.edges:
            if (
                edge.src_node == source.node_id
                and edge.src_port == source.port_name
                and edge.dst_node == target.node_id
                and edge.dst_port == target.port_name
            ):
                return False, "这条连线已经存在。"
        if not input_port_accepts_multiple_edges(dst_port):
            for edge in self.project.edges:
                if edge.dst_node == target.node_id and edge.dst_port == target.port_name:
                    return False, f"目标端口只允许一条输入：{target.node_id}.{target.port_name}"
        return True, ""

    def _is_vision_result_node(self, node_id: str) -> bool:
        node = self._find_node(node_id)
        return bool(
            node
            and node.spec
            in {
                "vision.template_match",
                "vision.wait_template_match",
                "vision.color_match",
                "vision.wait_color_match",
                "vision.multi_color_match",
                "vision.wait_multi_color_match",
                "vision.multi_template_match",
                "vision.wait_multi_template_match",
                "watcher.template_match",
                "watcher.color_match",
                "watcher.multi_color_match",
                "watcher.multi_template_match",
                "monitor.poll_once",
                "monitor.wait_event",
            }
        )

    def _is_mouse_target_node(self, node_id: str) -> bool:
        node = self._find_node(node_id)
        return bool(node and node.spec in {"input.mouse_click", "input.mouse_move", "input.click_target", "input.move_to_target"})

    def _is_action_target_node(self, node_id: str) -> bool:
        node = self._find_node(node_id)
        return bool(
            node
            and node.spec
            in {
                "target.point",
                "target.from_resource_point",
                "target.from_recognition",
                "target.from_watcher_event",
                "target.offset",
                "target.convert_space",
                "target.debug_log",
            }
        )

    def _edge_exists(self, src_node: str, src_port: str, dst_node: str, dst_port: str) -> bool:
        return any(
            edge.src_node == src_node
            and edge.src_port == src_port
            and edge.dst_node == dst_node
            and edge.dst_port == dst_port
            for edge in self.project.edges
        )

    def _append_edge_if_valid(self, src_node: str, src_port: str, dst_node: str, dst_port: str, *, label: str = "", note: str = "") -> BlueprintV2Edge | None:
        source = SimpleNamespace(node_id=src_node, port_name=src_port)
        target = SimpleNamespace(node_id=dst_node, port_name=dst_port)
        ok, _reason = self._validate_new_edge(source, target)
        if not ok:
            return None
        edge = BlueprintV2Edge(
            id=self._make_unique_edge_id(src_node, src_port, dst_node, dst_port),
            kind=self._port_spec(src_node, src_port, "output").layer,
            src_node=src_node,
            src_port=src_port,
            dst_node=dst_node,
            dst_port=dst_port,
            label=label,
            note=note,
        )
        self.project.edges.append(edge)
        return edge

    def _declared_param_names_for_node(self, node_id: str) -> set[str]:
        node = self._find_node(node_id)
        if node is None:
            return set()
        try:
            spec = self.registry.get(str(node.spec))
        except Exception:
            return set()
        return {str(param.name) for param in getattr(spec, "params", [])}

    def _remove_stale_action_target_consumer_params(self, node_id: str) -> int:
        """Remove UI-generated stale target-mode params from pure ActionTarget consumers.

        V4.15.8.3/8.4 could promote input.click_target/input.move_to_target by
        writing target_mode=connected_action_target.  Those specs intentionally do
        not declare target_mode because their target input is already explicit
        data/action_target.  Keeping the param breaks strict Blueprint v2
        validation, so this is a narrow migration cleanup, not an implicit data
        compatibility path.
        """
        node = self._find_node(node_id)
        if node is None:
            return 0
        if str(node.spec) not in {"input.click_target", "input.move_to_target"}:
            return 0
        removed = 0
        for key in ("target_mode",):
            if key in node.params:
                node.params.pop(key, None)
                removed += 1
        return removed

    def _normalize_strict_port_ui_params(self) -> int:
        removed = 0
        for node in list(getattr(self.project, "nodes", []) or []):
            if str(node.spec) in {"input.click_target", "input.move_to_target"}:
                for key in ("target_mode",):
                    if key in node.params:
                        node.params.pop(key, None)
                        removed += 1
        if removed:
            self.dirty = True
        return removed

    def _promote_mouse_target_mode_for_connected_target(self, node_id: str) -> bool:
        node = self._find_node(node_id)
        if node is None or not self._is_mouse_target_node(node_id):
            return False
        # input.click_target / input.move_to_target are already pure
        # ActionTarget consumers.  They must not get target_mode injected,
        # otherwise Blueprint v2 validation fails with an undeclared param.
        if str(node.spec) in {"input.click_target", "input.move_to_target"}:
            self._remove_stale_action_target_consumer_params(node_id)
            return False
        declared = self._declared_param_names_for_node(node_id)
        if "target_mode" not in declared:
            self._remove_stale_action_target_consumer_params(node_id)
            return False
        current = str(node.params.get("target_mode", "") or "explicit")
        if current in {"", "explicit", "fixed_xy"}:
            node.params["target_mode"] = "connected_action_target"
            return True
        return False

    def _mouse_target_has_data_input(self, node_id: str) -> bool:
        return any(edge.dst_node == node_id and edge.dst_port == "target" for edge in self.project.edges)

    def _bridge_spec_for_recognition_source(self, node_id: str) -> tuple[str, str, str]:
        node = self._find_node(node_id)
        spec_id = str(node.spec if node is not None else "")
        if spec_id.startswith("watcher.") or spec_id.startswith("monitor."):
            return "target.from_watcher_event", "watcher_result", "Watcher事件转目标"
        return "target.from_recognition", "recognition", "识别结果转目标"

    def _maybe_create_recognition_to_mouse_bridge(self, source, target) -> tuple[bool, list[str], str]:
        """Insert a visible conversion node for the common Recognition -> Mouse exec gesture.

        Strict Port Contract still holds: this does not make recognition_result
        compatible with action_target.  It materializes an explicit bridge node and
        four visible wires, replacing the direct exec edge that would otherwise
        run the mouse node without an ActionTarget.
        """
        if str(getattr(source, "layer", "")) != "exec" or str(getattr(target, "layer", "")) != "exec":
            return False, [], ""
        if str(source.port_name) != "success" or str(target.port_name) != "exec_in":
            return False, [], ""
        if not self._is_vision_result_node(str(source.node_id)) or not self._is_mouse_target_node(str(target.node_id)):
            return False, [], ""
        if self._mouse_target_has_data_input(str(target.node_id)):
            return False, [], ""

        bridge_spec_id, recognition_port, title = self._bridge_spec_for_recognition_source(str(source.node_id))
        try:
            bridge_spec = self.registry.get(bridge_spec_id)
        except Exception:
            return False, [], ""

        src_node = self._find_node(str(source.node_id))
        dst_node = self._find_node(str(target.node_id))
        if src_node is None or dst_node is None:
            return False, [], ""
        bridge_id = self._make_unique_node_id(bridge_spec)
        bridge_x = (float(src_node.position.x) + float(dst_node.position.x)) / 2.0
        bridge_y = (float(src_node.position.y) + float(dst_node.position.y)) / 2.0 + 96.0
        bridge = BlueprintV2Node(
            id=bridge_id,
            spec=bridge_spec.spec_id,
            title=title,
            position=Position(bridge_x, bridge_y),
            params=bridge_spec.param_defaults(),
            note=(
                "Auto Converter Bridge：连接 RecognitionResult 流程到鼠标输入时自动插入；"
                "仍然是显式转换节点，可删除或改线。"
            ),
        )
        self.project.nodes.append(bridge)

        added_edges: list[str] = []
        for src_node_id, src_port, dst_node_id, dst_port, label, note in (
            (str(source.node_id), str(source.port_name), bridge_id, "exec_in", "自动转换执行", "自动插入转换节点：识别成功后先生成 ActionTarget。"),
            (str(source.node_id), "result", bridge_id, recognition_port, "自动识别数据", "自动插入转换节点：RecognitionResult 输入转换节点。"),
            (bridge_id, "success", str(target.node_id), str(target.port_name), "自动目标执行", "转换成功后执行鼠标输入。"),
            (bridge_id, "target", str(target.node_id), "target", "自动动作目标", "转换节点输出 ActionTarget 给鼠标输入。"),
        ):
            edge = self._append_edge_if_valid(src_node_id, src_port, dst_node_id, dst_port, label=label, note=note)
            if edge is not None:
                added_edges.append(edge.id)

        promoted = self._promote_mouse_target_mode_for_connected_target(str(target.node_id))
        self.dirty = True
        suffix = "；目标来源已切换为‘已连接动作目标’" if promoted else ""
        message = f"已自动插入转换节点：{source.node_id}.result -> {bridge_id} -> {target.node_id}{suffix}"
        return True, added_edges, message

    def _maybe_add_auto_data_links_for_exec(self, source, target) -> list[str]:
        """Auto-create visible compatible data/resource/event wires after an exec wire.

        This is editor UX sugar, not implicit data transport: the returned edges are
        real BlueprintV2Edge objects and can be deleted/undone like any manual wire.
        """
        if str(getattr(source, "layer", "")) != "exec" or str(getattr(target, "layer", "")) != "exec":
            return []
        proposals = propose_auto_data_links(self.project, self.registry, str(source.node_id), str(target.node_id))
        added: list[str] = []
        for proposal in proposals:
            edge = self._append_edge_if_valid(
                proposal.src_node,
                proposal.src_port,
                proposal.dst_node,
                proposal.dst_port,
                label="自动数据",
                note=(
                    "Auto Data-Link on Exec Connect：连接流程线时自动补齐的显式数据线；"
                    "数据线不触发执行，可手动删除。"
                ),
            )
            if edge is not None:
                added.append(edge.id)
                if proposal.port_type == "action_target" and self._is_mouse_target_node(proposal.dst_node):
                    self._promote_mouse_target_mode_for_connected_target(proposal.dst_node)
        return added

    def _maybe_add_action_target_pair(self, source, target) -> tuple[list[str], bool]:
        """Auto-pair exec/data edges for the common 'recognize then click' pattern.

        The graph still keeps exec and data as separate layers, but the editor can
        reduce friction by creating the sibling edge when the user's intent is clear:
        vision.success -> mouse.exec pairs with vision.result -> mouse.target, and
        vice versa.
        """
        added: list[str] = []
        promoted = False
        src_node = str(source.node_id)
        src_port = str(source.port_name)
        dst_node = str(target.node_id)
        dst_port = str(target.port_name)

        if (
            self._is_action_target_node(src_node)
            and self._is_mouse_target_node(dst_node)
            and src_port == "success"
            and dst_port == "exec_in"
        ):
            pair = self._append_edge_if_valid(
                src_node,
                "target",
                dst_node,
                "target",
                label="自动目标",
                note="Strict Port Contract 自动配对：ActionTarget 成功后输入节点消费同一个 ActionTarget。",
            )
            if pair is not None:
                added.append(pair.id)
                promoted = self._promote_mouse_target_mode_for_connected_target(dst_node) or promoted

        if (
            self._is_action_target_node(src_node)
            and self._is_mouse_target_node(dst_node)
            and src_port == "target"
            and dst_port == "target"
        ):
            pair = self._append_edge_if_valid(
                src_node,
                "success",
                dst_node,
                "exec_in",
                label="自动执行",
                note="Strict Port Contract 自动配对：ActionTarget 数据线配套执行线。",
            )
            if pair is not None:
                added.append(pair.id)
            promoted = self._promote_mouse_target_mode_for_connected_target(dst_node) or promoted
        return added, promoted

    def _create_edge_from_ports(self, source, target) -> None:
        ok, reason = self._validate_new_edge(source, target)
        if not ok:
            self.status.showMessage(f"连接失败：{reason}", 8000)
            return
        self._begin_edit(f"创建连线:{source.node_id}.{source.port_name}->{target.node_id}.{target.port_name}")

        bridged, bridge_edges, bridge_message = self._maybe_create_recognition_to_mouse_bridge(source, target)
        if bridged:
            self._refresh_project_views(bridge_message)
            if bridge_edges:
                self.canvas.select_edge(bridge_edges[-1])
                self.selected_edge_id = bridge_edges[-1]
                self.selected_edge_ids = [bridge_edges[-1]]
            self.selected_node_id = ""
            self.selected_instance_id = ""
            self.selected_node_ids = []
            self.selected_instance_ids = []
            self.status.showMessage(bridge_message, 9000)
            return

        edge_id = self._make_unique_edge_id(source.node_id, source.port_name, target.node_id, target.port_name)
        edge = BlueprintV2Edge(
            id=edge_id,
            kind=source.layer,
            src_node=source.node_id,
            src_port=source.port_name,
            dst_node=target.node_id,
            dst_port=target.port_name,
        )
        self.project.edges.append(edge)
        auto_data_edges = self._maybe_add_auto_data_links_for_exec(source, target)
        paired_edges, promoted = self._maybe_add_action_target_pair(source, target)
        self.dirty = True
        extra_parts: list[str] = []
        if auto_data_edges:
            extra_parts.append(f"已自动补齐兼容数据线 {len(auto_data_edges)} 条")
        if paired_edges:
            extra_parts.append(f"已自动补齐目标/执行配对线 {len(paired_edges)} 条")
        if promoted:
            extra_parts.append("目标来源已切换为‘已连接动作目标’")
        extra = "；" + "；".join(extra_parts) if extra_parts else ""
        self._refresh_project_views(f"已创建连线：{edge_id}{extra}")
        self.canvas.select_edge(edge_id)
        self.selected_edge_id = edge_id
        self.selected_node_id = ""
        self.selected_instance_id = ""
        self.selected_node_ids = []
        self.selected_instance_ids = []
        self.selected_edge_ids = [edge_id]
        self.details.show_edge(edge)
        self.status.showMessage(
            f"已创建连线：{source.node_id}.{source.port_name} -> {target.node_id}.{target.port_name}{extra}",
            8000,
        )

    def _on_connect_failed(self, message: str) -> None:
        self.status.showMessage(message, 6000)


    def _set_entry_node(self, node_id: str) -> None:
        node = self._find_node(node_id)
        if node is None:
            self.status.showMessage(f"设为入口失败：节点不存在 {node_id}", 6000)
            return
        self._begin_edit(f"设为入口:{node_id}")
        self.project.entry_node = node_id
        self.dirty = True
        self._refresh_project_views(f"已设为入口节点：{node_id}")
        self.canvas.select_node(node_id, center=False)
        self.selected_node_id = node_id
        self.selected_instance_id = ""
        self.selected_instance_ids = []
        self.selected_edge_id = ""
        try:
            spec = self.registry.get(node.spec)
        except Exception:
            spec = None
        self.details.show_node(node, spec, self.project.resources, self.project.nodes, self.project.edges, self.project.subblueprints)
        self.status.showMessage(f"已设为入口节点：{node_id}", 6000)


    def _on_canvas_selection_changed(self, node_ids: object, edge_ids: object) -> None:
        started = self._active_canvas_performance_begin()
        self._active_canvas_performance_increment("selection_summary_dispatches")
        self.selected_node_ids = list(node_ids) if isinstance(node_ids, list) else []
        self.selected_edge_ids = list(edge_ids) if isinstance(edge_ids, list) else []
        if self.selected_node_ids or self.selected_edge_ids:
            self.selected_instance_id = ""
            self.selected_instance_ids = []
            self.selected_group_id = ""
            self.selected_resource_id = ""
        if len(self.selected_node_ids) == 1 and not self.selected_edge_ids:
            self.selected_node_id = self.selected_node_ids[0]
            self.selected_edge_id = ""
            self._active_canvas_performance_increment(
                "selection_summary_single_typed_deferred"
            )
            self._active_canvas_performance_end("selection_summary_dispatch", started)
            return
        if len(self.selected_edge_ids) == 1 and not self.selected_node_ids:
            self.selected_edge_id = self.selected_edge_ids[0]
            self.selected_node_id = ""
            self._active_canvas_performance_increment(
                "selection_summary_single_typed_deferred"
            )
            self._active_canvas_performance_end("selection_summary_dispatch", started)
            return
        total = len(self.selected_node_ids) + len(self.selected_edge_ids)
        if total == 0:
            # A typed instance/group/child callback or the explicit blank-selection
            # callback owns the final Details/Inspector dispatch.
            self._active_canvas_performance_end("selection_summary_dispatch", started)
            return
        self.selected_node_id = ""
        self.selected_edge_id = ""
        self._refresh_unified_inspector_projection()
        self._complete_canvas_selection_interaction()
        self._active_canvas_performance_end("selection_summary_dispatch", started)
        self.status.showMessage(
            f"已多选：节点 {len(self.selected_node_ids)} 个，连线 {len(self.selected_edge_ids)} 条",
            5000,
        )

    def _reconcile_group_membership_after_node_move(
        self,
        project: BlueprintV2Project,
        moved_object_ids: Iterable[str],
        *,
        canvas: BlueprintCanvasView | None = None,
    ) -> bool:
        """Detach objects that left their frame, then place unowned drops by center."""
        if not project.groups:
            return False
        moved = self._group_object_rects(project, moved_object_ids, canvas=canvas)
        expanded = [(group, self._group_frame_rect(group)) for group in project.groups if not group.collapsed]
        changed_ids = set()
        for group, frame in expanded:
            kept = [member_id for member_id in group.node_ids
                    if member_id not in moved or frame.intersects(moved[member_id])]
            if kept != group.node_ids:
                group.node_ids = kept
                changed_ids.add(group.id)
        owned = {member_id for group in project.groups for member_id in group.node_ids}
        for object_id, rect in moved.items():
            if object_id in owned:
                continue
            center = rect.center()
            # A stable minimum in reverse document order gives later groups priority on ties.
            hit = min(((group, frame) for group, frame in reversed(expanded) if frame.contains(center)),
                      key=lambda candidate: candidate[0].width * candidate[0].height, default=None)
            if hit is not None:
                group, _ = hit
                group.node_ids.append(object_id)
                changed_ids.add(group.id)
        if changed_ids:
            self._refresh_group_membership(project, canvas, changed_ids)
        return bool(changed_ids)

    def _refresh_group_membership(self, project, canvas, changed_ids) -> None:
        if canvas is not None:
            canvas._apply_group_collapse_presentation()
            canvas._update_connection_selection()
            for group_id in changed_ids:
                if item := canvas._group_items.get(group_id):
                    item.update()
            canvas.viewport().update()
        if project is self.project and self.selected_group_id in changed_ids:
            self.details.show_group(self._find_group(self.selected_group_id))

    def _on_canvas_node_move_begin(self, node_ids: object) -> None:
        ids = list(node_ids) if isinstance(node_ids, list) else []
        if not ids:
            return
        label = f"批量移动节点:{len(ids)}" if len(ids) > 1 else f"移动节点:{ids[0]}"
        self._begin_document_edit(self.active_document, label)
        self._move_history_active = True
        self._moved_object_ids_during_drag.clear()

    def _on_canvas_node_move_end(self) -> None:
        self._move_history_active = False
        if self._moved_object_ids_during_drag:
            if self._reconcile_group_membership_after_node_move(
                self.project, self._moved_object_ids_during_drag, canvas=self.canvas,
            ):
                self._mark_dirty()
            self._moved_object_ids_during_drag.clear()

    def _record_group_object_move(self, object_id: str) -> None:
        if self._move_history_active:
            self._moved_object_ids_during_drag.add(object_id)
        else:
            self._reconcile_group_membership_after_node_move(self.project, [object_id], canvas=self.canvas)

    def set_canvas_edge_display_mode(self, mode: str) -> None:
        next_mode = str(mode or EDGE_DISPLAY_MODE_ALL)
        if next_mode not in EDGE_DISPLAY_MODES:
            next_mode = EDGE_DISPLAY_MODE_ALL
        self._edge_display_mode = next_mode
        self._workspace_settings.setValue("canvas/edge_display_mode", next_mode)
        for key, act in self._edge_display_mode_actions.items():
            act.blockSignals(True)
            act.setChecked(key == next_mode)
            act.blockSignals(False)
        for doc in self.document_manager.documents:
            if doc.canvas is not None:
                doc.canvas.set_edge_display_mode(next_mode, emit_signal=False)
        labels = {
            EDGE_DISPLAY_MODE_ALL: "全部连线",
            EDGE_DISPLAY_MODE_DIM_RESOURCES: "淡化资源线",
            EDGE_DISPLAY_MODE_SELECTED_ONLY: "仅显示选中对象相关连线",
        }
        self.status.showMessage(f"画布连线显示模式：{labels.get(next_mode, next_mode)}（仅视觉过滤，不修改正式连接）", 4000)

    def set_canvas_edge_routing_style(self, style: str) -> None:
        next_style = str(style or EDGE_ROUTING_BEZIER)
        if next_style not in EDGE_ROUTING_STYLES:
            next_style = EDGE_ROUTING_BEZIER
        self._edge_routing_style = next_style
        self._workspace_settings.setValue("canvas/edge_routing_style", next_style)
        for key, act in self._edge_routing_style_actions.items():
            act.blockSignals(True)
            act.setChecked(key == next_style)
            act.blockSignals(False)
        for doc in self.document_manager.documents:
            if doc.canvas is not None:
                doc.canvas.set_edge_routing_style(next_style, emit_signal=False)
        labels = {
            EDGE_ROUTING_BEZIER: "贝塞尔曲线",
            EDGE_ROUTING_ORTHOGONAL: "正交折线",
        }
        self.status.showMessage(f"画布走线样式：{labels.get(next_style, next_style)}", 4000)

    def _on_canvas_edge_display_mode_changed(self, mode: str) -> None:
        self.set_canvas_edge_display_mode(mode)

    def _on_canvas_edge_routing_style_changed(self, style: str) -> None:
        self.set_canvas_edge_routing_style(style)

    def clear_selected_edge_waypoints(self) -> None:
        edge_ids = self.canvas.selected_edge_ids()
        if not edge_ids:
            self.status.showMessage("请先选中至少一条连线再清除转接点。", 3000)
            return
        cleared = 0
        for eid in edge_ids:
            if self.canvas.clear_edge_waypoints(eid):
                cleared += 1
        if cleared:
            self.status.showMessage(f"已清除 {cleared} 条连线的转接点。", 3000)
        else:
            self.status.showMessage("选中的连线没有转接点。", 3000)

    def _on_canvas_edge_waypoints_begin(self, edge_id: str) -> None:
        if self._find_edge(edge_id) is None:
            return
        self._begin_edit(f"调整连线转接点:{edge_id}")
        self._waypoint_history_active = True

    def _on_canvas_edge_waypoints_changed(self, edge_id: str, points: object) -> None:
        edge = self._find_edge(edge_id)
        if edge is None:
            return
        pts = list(points) if isinstance(points, (list, tuple)) else []
        if not self._waypoint_history_active:
            self._begin_edit(f"调整连线转接点:{edge_id}")
        set_edge_waypoints(edge, pts)
        self._mark_dirty(f"连线转接点已更新：{edge_id}（{len(pts)} 个）")

    def _on_canvas_edge_waypoints_end(self, _edge_id: str) -> None:
        self._waypoint_history_active = False

    def _delete_many_graph_objects(
        self,
        node_ids: object,
        instance_ids: object,
        edge_ids: object,
    ) -> None:
        if not self._allow_destructive_edit("批量删除运行项目节点、子蓝图实例或连线"):
            return
        nodes = list(node_ids) if isinstance(node_ids, list) else []
        instances = list(instance_ids) if isinstance(instance_ids, list) else []
        edges = list(edge_ids) if isinstance(edge_ids, list) else []
        nodes = [node_id for node_id in nodes if self._find_node(node_id) is not None]
        instances = [
            instance_id
            for instance_id in instances
            if self._find_subblueprint_instance(instance_id) is not None
        ]
        edges = [edge_id for edge_id in edges if self._find_edge(edge_id) is not None]
        if not nodes and not instances and not edges:
            return

        protected_entry = self.project.entry_node if self.project.entry_node in nodes else ""
        deletable_nodes = [node_id for node_id in nodes if node_id != self.project.entry_node]
        if protected_entry and not deletable_nodes and not instances and not edges:
            QMessageBox.warning(
                self,
                "无法删除入口节点",
                "当前多选只包含入口节点。请先更换入口节点后再删除。",
            )
            return

        summary = []
        if deletable_nodes:
            summary.append(f"节点 {len(deletable_nodes)} 个")
        if instances:
            summary.append(f"子蓝图实例 {len(instances)} 个")
        if edges:
            summary.append(f"连线 {len(edges)} 条")
        if protected_entry:
            summary.append("入口节点将跳过")
        reply = QMessageBox.question(
            self,
            "批量删除",
            "确定删除选中内容吗？\n"
            + "，".join(summary)
            + "\n子蓝图定义引用和定义文件不会自动删除。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        self._begin_edit(
            f"批量删除:节点{len(deletable_nodes)}_实例{len(instances)}_连线{len(edges)}"
        )
        node_set = set(deletable_nodes)
        instance_set = set(instances)
        graph_object_set = node_set | instance_set
        edge_set = set(edges)
        self.project.nodes = [node for node in self.project.nodes if node.id not in node_set]
        self.project.subblueprint_instances = [
            instance
            for instance in self.project.subblueprint_instances
            if instance.instance_id not in instance_set
        ]
        self.project.edges = [
            edge
            for edge in self.project.edges
            if edge.id not in edge_set
            and edge.src_node not in graph_object_set
            and edge.dst_node not in graph_object_set
        ]
        for group in self.project.groups:
            group.node_ids = [
                object_id for object_id in group.node_ids if object_id not in graph_object_set
            ]
        self.project.watchers = [
            watcher
            for watcher in self.project.watchers
            if watcher.watch_node not in graph_object_set
            and watcher.target_node not in graph_object_set
        ]
        self.selected_node_id = ""
        self.selected_instance_id = ""
        self.selected_edge_id = ""
        self.selected_node_ids = []
        self.selected_instance_ids = []
        self.selected_edge_ids = []
        self.dirty = True
        self._refresh_project_views(
            "已批量删除："
            f"节点 {len(deletable_nodes)} 个，子蓝图实例 {len(instances)} 个，连线 {len(edges)} 条"
        )

    def _delete_many(self, node_ids: object, edge_ids: object) -> None:
        if not self._allow_destructive_edit("批量删除运行项目节点或连线"):
            return
        nodes = list(node_ids) if isinstance(node_ids, list) else []
        edges = list(edge_ids) if isinstance(edge_ids, list) else []
        nodes = [node_id for node_id in nodes if self._find_node(node_id) is not None]
        edges = [edge_id for edge_id in edges if self._find_edge(edge_id) is not None]
        if not nodes and not edges:
            return

        protected_entry = self.project.entry_node if self.project.entry_node in nodes else ""
        deletable_nodes = [node_id for node_id in nodes if node_id != self.project.entry_node]
        if protected_entry and not deletable_nodes and not edges:
            QMessageBox.warning(self, "无法删除入口节点", "当前多选只包含入口节点。请先更换入口节点后再删除。")
            return

        summary = []
        if deletable_nodes:
            summary.append(f"节点 {len(deletable_nodes)} 个")
        if edges:
            summary.append(f"连线 {len(edges)} 条")
        if protected_entry:
            summary.append("入口节点将跳过")
        reply = QMessageBox.question(
            self,
            "批量删除",
            "确定删除选中内容吗？\n" + "，".join(summary),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        self._begin_edit(f"批量删除:节点{len(deletable_nodes)}_连线{len(edges)}")
        node_set = set(deletable_nodes)
        edge_set = set(edges)
        self.project.nodes = [node for node in self.project.nodes if node.id not in node_set]
        self.project.edges = [
            edge for edge in self.project.edges
            if edge.id not in edge_set and edge.src_node not in node_set and edge.dst_node not in node_set
        ]
        for group in self.project.groups:
            group.node_ids = [node_id for node_id in group.node_ids if node_id not in node_set]
        self.project.watchers = [
            watcher for watcher in self.project.watchers
            if watcher.watch_node not in node_set and watcher.target_node not in node_set
        ]
        self.selected_node_id = ""
        self.selected_instance_id = ""
        self.selected_edge_id = ""
        self.selected_node_ids = []
        self.selected_instance_ids = []
        self.selected_edge_ids = []
        self.dirty = True
        self._refresh_project_views(f"已批量删除：节点 {len(deletable_nodes)} 个，连线 {len(edges)} 条")



    def _active_arrange_node_ids(self) -> list[str]:
        ids = list(self.selected_node_ids)
        if not ids and self.selected_node_id:
            ids = [self.selected_node_id]
        if not ids and self.selected_group_id:
            group = self._find_group(self.selected_group_id)
            if group:
                ids = list(group.node_ids)
        # Preserve order and remove missing/duplicates.
        seen: set[str] = set()
        result: list[str] = []
        for node_id in ids:
            if node_id in seen:
                continue
            if self._find_node(node_id) is None:
                continue
            seen.add(node_id)
            result.append(node_id)
        return result

    def _active_arrange_nodes(self) -> list[BlueprintV2Node]:
        id_set = set(self._active_arrange_node_ids())
        return [node for node in self.project.nodes if node.id in id_set]

    def _preserve_node_selection_after_arrange(self, node_ids: list[str]) -> None:
        self.selected_node_ids = list(node_ids)
        self.selected_node_id = node_ids[0] if len(node_ids) == 1 else ""
        self.selected_edge_ids = []
        self.selected_edge_id = ""
        self.selected_group_id = ""
        try:
            self.canvas.select_nodes(node_ids)
        except Exception:
            pass

    def _commit_arrange(self, label: str, node_ids: list[str], message: str) -> None:
        self.dirty = True
        self._refresh_project_views(message)
        self._preserve_node_selection_after_arrange(node_ids)
        self.status.showMessage(message, 7000)

    def _align_selected_nodes(self, mode: str) -> None:
        nodes = self._active_arrange_nodes()
        if len(nodes) < 2:
            self.status.showMessage("请至少选择 2 个节点再执行对齐。", 6000)
            return
        node_ids = [node.id for node in nodes]
        self._begin_edit(f"对齐节点:{mode}:{len(nodes)}")

        node_w = 224.0
        node_h = 130.0
        if mode == "left":
            target = min(node.position.x for node in nodes)
            for node in nodes:
                node.position.x = target
            msg = f"已左对齐 {len(nodes)} 个节点"
        elif mode == "right":
            target = max(node.position.x + node_w for node in nodes)
            for node in nodes:
                node.position.x = target - node_w
            msg = f"已右对齐 {len(nodes)} 个节点"
        elif mode == "top":
            target = min(node.position.y for node in nodes)
            for node in nodes:
                node.position.y = target
            msg = f"已顶对齐 {len(nodes)} 个节点"
        elif mode == "bottom":
            target = max(node.position.y + node_h for node in nodes)
            for node in nodes:
                node.position.y = target - node_h
            msg = f"已底对齐 {len(nodes)} 个节点"
        else:
            self.status.showMessage(f"未知对齐模式：{mode}", 6000)
            return

        self._commit_arrange(f"对齐节点:{mode}", node_ids, msg)

    def _auto_arrange_canvas(self) -> None:
        objects = self.project.node_map() | self.project.subblueprint_instance_map()
        rects = self._group_object_rects(self.project, canvas=self.canvas)
        bounds = {
            key: (rect.x() - objects[key].position.x, rect.y() - objects[key].position.y, rect.width(), rect.height())
            for key, rect in rects.items()
        }
        positions, group_positions = arrange_blueprint(self.project, bounds)
        updates = [
            *((obj, positions[key]) for key, obj in objects.items()),
            *((group, group_positions[group.id]) for group in self.project.groups),
        ]
        if any(obj.position != position for obj, position in updates):
            self._begin_edit("自动整理排版")
            for obj, position in updates:
                obj.position = position
            self._mark_dirty()
            self._refresh_project_views("已自动整理排版")
        self.canvas.fit_all()

    def align_left(self) -> None:
        self._align_selected_nodes("left")

    def align_right(self) -> None:
        self._align_selected_nodes("right")

    def align_top(self) -> None:
        self._align_selected_nodes("top")

    def align_bottom(self) -> None:
        self._align_selected_nodes("bottom")

    def _distribute_selected_nodes(self, axis: str) -> None:
        nodes = self._active_arrange_nodes()
        if len(nodes) < 3:
            self.status.showMessage("请至少选择 3 个节点再执行等距分布。", 6000)
            return
        node_ids = [node.id for node in nodes]
        self._begin_edit(f"等距分布:{axis}:{len(nodes)}")

        if axis == "horizontal":
            ordered = sorted(nodes, key=lambda node: node.position.x)
            first = ordered[0].position.x
            last = ordered[-1].position.x
            if abs(last - first) < 0.01:
                self.status.showMessage("水平等距失败：节点横向距离过小。", 6000)
                return
            step = (last - first) / (len(ordered) - 1)
            for index, node in enumerate(ordered):
                node.position.x = first + step * index
            msg = f"已水平等距分布 {len(nodes)} 个节点"
        elif axis == "vertical":
            ordered = sorted(nodes, key=lambda node: node.position.y)
            first = ordered[0].position.y
            last = ordered[-1].position.y
            if abs(last - first) < 0.01:
                self.status.showMessage("垂直等距失败：节点纵向距离过小。", 6000)
                return
            step = (last - first) / (len(ordered) - 1)
            for index, node in enumerate(ordered):
                node.position.y = first + step * index
            msg = f"已垂直等距分布 {len(nodes)} 个节点"
        else:
            self.status.showMessage(f"未知分布模式：{axis}", 6000)
            return

        self._commit_arrange(f"等距分布:{axis}", node_ids, msg)

    def distribute_horizontal(self) -> None:
        self._distribute_selected_nodes("horizontal")

    def distribute_vertical(self) -> None:
        self._distribute_selected_nodes("vertical")

    def snap_selected_to_grid(self) -> None:
        nodes = self._active_arrange_nodes()
        if not nodes:
            self.status.showMessage("请先选择节点再执行网格吸附。", 6000)
            return
        node_ids = [node.id for node in nodes]
        self._begin_edit(f"网格吸附:{len(nodes)}")
        grid = 24.0
        for node in nodes:
            node.position.x = round(node.position.x / grid) * grid
            node.position.y = round(node.position.y / grid) * grid
        self._commit_arrange("网格吸附", node_ids, f"已将 {len(nodes)} 个节点吸附到网格")

    def _make_unique_group_id(self) -> str:
        existing = {group.id for group in self.project.groups}
        base = "group"
        if base not in existing:
            return base
        index = 2
        while f"group_{index}" in existing:
            index += 1
        return f"group_{index}"

    def _find_group(self, group_id: str) -> BlueprintV2Group | None:
        return next((group for group in self.project.groups if group.id == group_id), None)

    @staticmethod
    def _group_frame_rect(group: BlueprintV2Group) -> QRectF:
        return QRectF(group.position.x, group.position.y, max(80.0, group.width), max(60.0, group.height))

    @staticmethod
    def _group_object_rects(
        project: BlueprintV2Project,
        object_ids: Iterable[str] | None = None,
        *,
        canvas: BlueprintCanvasView | None,
    ) -> dict[str, QRectF]:
        objects = project.node_map() | project.subblueprint_instance_map()
        ids = objects.keys() if object_ids is None else set(object_ids)
        rects = {}
        for object_id, obj in objects.items():
            if object_id not in ids:
                continue
            item = (canvas._node_items.get(object_id) or canvas._instance_items.get(object_id)
                    if canvas is not None else None)
            # An inline-edited definition may not have a canvas of its own.
            bounds = item.boundingRect() if item is not None else QRectF(0, 0, 224, 130)
            rects[object_id] = bounds.translated(obj.position.x, obj.position.y)
        return rects

    def _node_bounds(self, object_ids: list[str]) -> tuple[float, float, float, float] | None:
        rects = self._group_object_rects(self.project, object_ids, canvas=self.canvas).values()
        if not rects:
            return None
        return (min(rect.left() for rect in rects), min(rect.top() for rect in rects),
                max(rect.right() for rect in rects), max(rect.bottom() for rect in rects))

    def _create_empty_stage_group_at_view_center(self) -> None:
        point = self.canvas.mapToScene(self.canvas.viewport().rect().center())
        self._create_empty_stage_group(point.x(), point.y())

    def _create_empty_stage_group(self, x: float, y: float) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("新建空白阶段分组")
        form = QFormLayout(dialog)
        title_edit = QLineEdit()
        brief_edit = QPlainTextEdit()
        brief_edit.setMaximumHeight(76)
        form.addRow("分组名称", title_edit)
        form.addRow("阶段目标说明（可选）", brief_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        create_button = buttons.button(QDialogButtonBox.Ok)
        create_button.setText("创建")
        create_button.setEnabled(False)
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        title_edit.textChanged.connect(lambda title: create_button.setEnabled(bool(title.strip())))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return

        group_id = self._make_unique_group_id()
        self._begin_edit(f"新建空白阶段分组:{group_id}")
        group = BlueprintV2Group(
            id=group_id,
            title=title_edit.text().strip(),
            position=Position(x, y),
            width=440,
            height=280,
            node_ids=[],
            ui={"stage_brief": brief_edit.toPlainText().strip()},
        )
        self.project.groups.append(group)
        self.dirty = True
        self._refresh_project_views(f"已创建阶段分组：{group.title}")
        self.canvas.select_group(group_id, center=False)

    def _create_group_from_selection(self, node_ids: object = None) -> None:
        ids = (node_ids if isinstance(node_ids, list)
               else self.canvas.selected_node_ids() + self.canvas.selected_instance_ids())
        valid = self.project.node_map().keys() | self.project.subblueprint_instance_map().keys()
        ids = [object_id for object_id in dict.fromkeys(ids) if object_id in valid]
        if not ids:
            self.status.showMessage("请先选择节点或子蓝图实例再创建分组。", 6000)
            return
        bounds = self._node_bounds(ids)
        if bounds is None:
            self.status.showMessage("创建分组失败：没有有效成员。", 6000)
            return
        min_x, min_y, max_x, max_y = bounds
        pad_x = 40.0
        pad_top = 52.0
        pad_bottom = 44.0
        group_id = self._make_unique_group_id()
        self._begin_edit(f"创建分组:{group_id}")
        group = BlueprintV2Group(
            id=group_id,
            title=f"分组 {len(self.project.groups) + 1}",
            position=Position(min_x - pad_x, min_y - pad_top),
            width=max(260.0, max_x - min_x + pad_x * 2),
            height=max(160.0, max_y - min_y + pad_top + pad_bottom),
            color="#2D6CDF",
            node_ids=list(ids),
            ui={
                "scope_contract_v1": True,
                "scope_role": "visual_group",
                "scope_type": "visual_group",
                "lifecycle": "none",
                "runtime_semantics": "ui_contract_only",
            },
        )
        self.project.groups.append(group)
        self.dirty = True
        self._refresh_project_views(f"已创建分组：{group.id}")
        self.canvas.select_group(group.id)
        self.selected_group_id = group.id
        self.details.show_group(group)
        self.status.showMessage(f"已创建分组：{group.id}，包含 {len(ids)} 个成员（Ctrl+G）", 8000)

    def _apply_edge_update(self, edge_id: str, payload: object) -> None:
        edge = self._find_edge(edge_id)
        if edge is None or not isinstance(payload, dict):
            return
        options = payload.get("binding_options")
        if not isinstance(options, dict):
            return
        self._begin_edit(f"修改连线订阅参数:{edge_id}")
        edge.binding_options = dict(options)
        self.dirty = True
        self._refresh_project_views(f"已应用连线订阅参数：{edge.id}")
        self.canvas.select_edge(edge.id)
        self.selected_edge_id = edge.id
        self.selected_node_id = ""
        self.selected_node_ids = []
        self.selected_edge_ids = [edge.id]
        self.details.show_edge(edge)
        self.details.activate_edit_tab(focus_primary=False)
        self.status.showMessage(
            f"已应用连线订阅参数：{edge.id} | {edge.binding_options}",
            7000,
        )


    def _apply_group_update(self, group_id: str, payload: object) -> None:
        group = self._find_group(group_id)
        if group is None or not isinstance(payload, dict):
            return
        self._begin_edit(f"修改分组:{group_id}")
        group.title = str(payload.get("title", group.title))
        group.color = str(payload.get("color", group.color or "#2D3A4A"))
        try:
            group.width = max(80.0, float(payload.get("width", group.width)))
        except (TypeError, ValueError):
            pass
        try:
            group.height = max(60.0, float(payload.get("height", group.height)))
        except (TypeError, ValueError):
            pass
        if isinstance(payload.get("ui"), dict):
            current_ui = dict(getattr(group, "ui", {}) or {})
            current_ui.update(dict(payload.get("ui") or {}))
            group.ui = current_ui
        self.dirty = True
        self._refresh_project_views(f"已应用分组修改：{group.id}")
        self.canvas.select_group(group.id)
        self.selected_group_id = group.id
        self.details.show_group(group)
        self.status.showMessage(f"已应用分组修改：{group.id}", 6000)

    def _delete_group(self, group_id: str) -> None:
        if not self._allow_destructive_edit("删除运行项目分组"):
            return
        group = self._find_group(group_id)
        if group is None:
            return
        reply = QMessageBox.question(
            self,
            "删除分组",
            f"确定删除分组 {group_id} 吗？\\n内部节点不会被删除。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self._begin_edit(f"删除分组:{group_id}")
        self.project.groups = [item for item in self.project.groups if item.id != group_id]
        self.selected_group_id = ""
        self.dirty = True
        self._refresh_project_views(f"已删除分组：{group_id}")

    def _on_canvas_group_selected(self, group: BlueprintV2Group) -> None:
        started = self._active_canvas_performance_begin()
        self._active_canvas_performance_increment("typed_selection_dispatches")
        self._clear_inline_authoring_focus()
        self.selected_group_id = group.id
        self.selected_node_id = ""
        self.selected_edge_id = ""
        self.selected_instance_id = ""
        self.selected_instance_ids = []
        self.selected_node_ids = []
        self.selected_edge_ids = []
        self.selected_resource_id = ""
        details_started = self._active_canvas_performance_begin()
        self.details.show_group(group)
        self._active_canvas_performance_end("details_refresh", details_started)
        self._refresh_unified_inspector_projection()
        self.status.showMessage(f"已选中分组：{group.id} | {len(group.node_ids)} 个成员", 6000)
        self._complete_canvas_selection_interaction()
        self._active_canvas_performance_end("selection_dispatch", started)

    def _on_canvas_group_move_begin(self, group_id: str) -> None:
        if self._find_group(group_id) is None:
            return
        self._begin_document_edit(self.active_document, f"移动分组:{group_id}")
        self._group_move_history_active = True

    def _on_canvas_group_move_end(self, _group_id: str) -> None:
        self._group_move_history_active = False

    def _on_canvas_group_moved(self, group_id: str, x: float, y: float, dx: float, dy: float, node_ids: object) -> None:
        group = self._find_group(group_id)
        if group is None:
            return
        if not self._group_move_history_active:
            self._begin_edit(f"移动分组:{group_id}")

        group.position.x = x
        group.position.y = y
        ids = list(node_ids) if isinstance(node_ids, list) else list(group.node_ids)
        id_set = set(ids)
        objects = self.project.node_map() | self.project.subblueprint_instance_map()
        for object_id in id_set.intersection(objects):
            position = objects[object_id].position
            position.x += dx
            position.y += dy
        self._mark_dirty(f"分组位置已更新：{group_id} ({x:.0f}, {y:.0f})")
        self.selected_group_id = group_id

    def _on_canvas_group_resize_begin(self, group_id: str) -> None:
        if self._find_group(group_id) is None:
            return
        self._begin_edit(f"调整分组区域:{group_id}")
        self._group_resize_history_active = True

    def _on_canvas_group_resized(self, group_id: str, width: float, height: float) -> None:
        group = self._find_group(group_id)
        if group is None:
            return
        if not self._group_resize_history_active:
            self._begin_edit(f"调整分组区域:{group_id}")
        group.width = max(220.0, float(width))
        group.height = max(120.0, float(height))
        self._mark_dirty(f"分组区域已调整：{group_id} ({group.width:.0f} × {group.height:.0f})")
        self.selected_group_id = group_id

    def _on_canvas_group_resize_end(self, _group_id: str) -> None:
        self._group_resize_history_active = False

    def _rename_group_dialog(self, group_id: str) -> None:
        group = self._find_group(group_id)
        if group is None:
            return
        title, accepted = QInputDialog.getText(
            self,
            "重命名分组",
            "分组标题：",
            text=str(group.title or group.id),
        )
        if not accepted:
            return
        cleaned = str(title or "").strip()
        if not cleaned or cleaned == group.title:
            return
        self._begin_edit(f"重命名分组:{group_id}")
        group.title = cleaned
        self.dirty = True
        self._refresh_project_views(f"已重命名分组：{cleaned}")
        self.canvas.select_group(group.id, center=False)
        self.details.show_group(group)

    def _fit_group_to_members(self, group_id: str) -> None:
        group = self._find_group(group_id)
        if group is None:
            return
        bounds = self._node_bounds(group.node_ids)
        if bounds is None:
            self.status.showMessage("分组内没有可适配的有效成员。", 4000)
            return
        min_x, min_y, max_x, max_y = bounds
        pad_x, pad_top, pad_bottom = 40.0, 52.0, 44.0
        self._begin_edit(f"自适应包紧分组:{group_id}")
        group.position.x = min_x - pad_x
        group.position.y = min_y - pad_top
        group.width = max(260.0, max_x - min_x + pad_x * 2)
        group.height = max(160.0, max_y - min_y + pad_top + pad_bottom)
        self.dirty = True
        self._refresh_project_views(f"已自适应包紧分组：{group.title or group.id}")
        self.canvas.select_group(group.id, center=False)
        self.details.show_group(group)

    def _absorb_inside_objects_into_group(self, group_id: str) -> None:
        group = self._find_group(group_id)
        if group is None or group.collapsed:
            return
        owned = {member_id for existing in self.project.groups for member_id in existing.node_ids}
        frame = self._group_frame_rect(group)
        rects = self._group_object_rects(self.project, canvas=self.canvas)
        members = [object_id for object_id, rect in rects.items()
                   if object_id not in owned and frame.contains(rect.center())]
        if not members:
            self.status.showMessage("框内无未分组对象。", 5000)
            return
        self._begin_edit(f"吸纳框内未分组对象:{group_id}")
        group.node_ids.extend(members)
        self._refresh_group_membership(self.project, self.canvas, {group_id})
        self._mark_dirty(f"已吸纳 {len(members)} 个对象。")

    def _toggle_all_groups_collapsed(self, collapsed: bool) -> None:
        group_ids = [group.id for group in self.project.groups if group.collapsed != collapsed]
        if not group_ids:
            return
        label = "全部折叠分组" if collapsed else "全部展开分组"
        self._begin_edit(label)
        self.canvas.set_groups_collapsed(group_ids, collapsed)
        self._mark_dirty(label)

    def _toggle_group_collapsed(self, group_id: str, collapsed: bool) -> None:
        group = self._find_group(group_id)
        if group is None:
            return
        next_state = bool(collapsed)
        if bool(group.collapsed) == next_state:
            return
        self._begin_edit(f"{'折叠' if next_state else '展开'}分组:{group_id}")
        group.collapsed = next_state
        self.canvas.set_group_collapsed(group_id, next_state)
        self._mark_dirty(f"已{'折叠' if next_state else '展开'}分组：{group.title or group.id}（纯视觉，不改变连接语义）")
        self.selected_group_id = group_id

    def _find_edge(self, edge_id: str) -> BlueprintV2Edge | None:
        return next((edge for edge in self.project.edges if edge.id == edge_id), None)

    def _on_canvas_node_moved(self, node_id: str, x: float, y: float) -> None:
        node = self._find_node(node_id)
        if node is None:
            return
        if not self._move_history_active:
            self._begin_edit(f"移动节点:{node_id}")
        node.position.x = x
        node.position.y = y
        self._record_group_object_move(node_id)
        self._mark_dirty(f"节点位置已更新：{node_id} ({x:.0f}, {y:.0f})")

    def _on_canvas_instance_selection_changed(self, instance_ids: object) -> None:
        started = self._active_canvas_performance_begin()
        ids = [str(item) for item in instance_ids] if isinstance(instance_ids, list) else []
        self.selected_instance_ids = ids
        if not ids:
            if not self.selected_node_ids and not self.selected_edge_ids:
                self.selected_instance_id = ""
            self._active_canvas_performance_end(
                "instance_selection_summary_dispatch", started
            )
            return
        self.selected_node_id = ""
        self.selected_node_ids = []
        self.selected_edge_id = ""
        self.selected_edge_ids = []
        self.selected_group_id = ""
        self.selected_resource_id = ""
        if len(ids) > 1:
            self.selected_instance_id = ""
            self._refresh_unified_inspector_projection()
            self._complete_canvas_selection_interaction()
            self.status.showMessage(f"已多选子蓝图实例：{len(ids)} 个", 5000)
        self._active_canvas_performance_end(
            "instance_selection_summary_dispatch", started
        )

    def _on_canvas_instance_selected(self, instance) -> None:
        started = self._active_canvas_performance_begin()
        self._active_canvas_performance_increment("typed_selection_dispatches")
        self._clear_inline_authoring_focus()
        instance_id = str(getattr(instance, "instance_id", "") or "")
        if not instance_id:
            self._complete_canvas_selection_interaction()
            self._active_canvas_performance_end("selection_dispatch", started)
            return
        self.selected_instance_id = instance_id
        self.selected_instance_ids = [instance_id]
        self.selected_node_id = ""
        self.selected_node_ids = []
        self.selected_edge_id = ""
        self.selected_edge_ids = []
        self.selected_group_id = ""
        self.selected_resource_id = ""
        projection = self._instance_authoring_projections().get(instance_id)
        lines = [
            f"instance_id: {instance_id}",
            f"definition_ref: {getattr(instance, 'definition_ref', '')}",
            f"definition_document_id: {getattr(instance, 'resolved_definition_document_id', '')}",
            f"pinned_interface: {getattr(instance, 'pinned_interface_revision_or_hash', '')}",
            f"position: ({getattr(instance.position, 'x', 0):.0f}, {getattr(instance.position, 'y', 0):.0f})",
            (
                "inline_detail_offset: "
                f"({getattr(instance.inline_detail_offset, 'x', 0):.0f}, "
                f"{getattr(instance.inline_detail_offset, 'y', 0):.0f})"
            ),
        ]
        if projection is not None:
            lines.extend(
                [
                    f"interface_id: {projection.interface_id or '-'}",
                    f"ports: {len(projection.input_ports)} input / {len(projection.output_ports)} output",
                    f"semantic_role: {projection.semantic_role or '-'}",
                    f"module_projection: {projection.module.module_id if projection.module else '-'}",
                    (
                        "shared_definition_instances: "
                        + str(
                            max(
                                1,
                                len(self.canvas.shared_definition_instance_ids(instance_id)),
                            )
                        )
                    ),
                ]
            )
            if projection.issues:
                lines.append("issues:\n" + "\n".join(f"- {item}" for item in projection.issues))
        details_started = self._active_canvas_performance_begin()
        self.details.show_text("子蓝图实例", "\n".join(lines))
        self._active_canvas_performance_end("details_refresh", details_started)
        self._refresh_unified_inspector_projection()
        self.status.showMessage(f"已选中子蓝图实例：{instance_id} | 双击展开/收起 · Ctrl+双击打开定义", 7000)
        self._complete_canvas_selection_interaction()
        self._active_canvas_performance_end("selection_dispatch", started)

    def _on_canvas_instance_move_begin(self, instance_id: str) -> None:
        target = str(instance_id or "")
        if not target:
            return
        self._begin_document_edit(self.active_document, f"移动子蓝图实例:{target}")
        self._move_history_active = True
        self._moved_object_ids_during_drag.clear()

    def _on_canvas_instance_moved(self, instance_id: str, x: float, y: float) -> None:
        instance = self._find_subblueprint_instance(instance_id)
        if instance is None:
            return
        if not self._move_history_active:
            self._begin_edit(f"移动子蓝图实例:{instance_id}")
        instance.position.x = x
        instance.position.y = y
        self._record_group_object_move(instance_id)
        self._mark_dirty(f"子蓝图实例位置已更新：{instance_id} ({x:.0f}, {y:.0f})")
        self.selected_instance_id = str(instance_id)
        self.selected_instance_ids = [str(instance_id)]

    def _on_canvas_edge_selected(self, edge: BlueprintV2Edge) -> None:
        started = self._active_canvas_performance_begin()
        self._active_canvas_performance_increment("typed_selection_dispatches")
        self._clear_inline_authoring_focus()
        self.selected_edge_id = edge.id
        self.selected_node_id = ""
        self.selected_instance_id = ""
        self.selected_instance_ids = []
        self.selected_node_ids = []
        self.selected_edge_ids = [edge.id]
        self.selected_resource_id = ""
        details_started = self._active_canvas_performance_begin()
        self.details.show_edge(edge)
        self._active_canvas_performance_end("details_refresh", details_started)
        self._refresh_unified_inspector_projection()
        self.status.showMessage(f"已选中连线：{edge.id} | {edge.src_node}.{edge.src_port} -> {edge.dst_node}.{edge.dst_port}", 5000)
        self._complete_canvas_selection_interaction()
        self._active_canvas_performance_end("selection_dispatch", started)

    def _delete_edge(self, edge_id: str) -> None:
        if not self._allow_destructive_edit("删除运行项目连线"):
            return
        edge = self._find_edge(edge_id)
        if edge is None:
            return
        self._begin_edit(f"删除连线:{edge_id}")
        self.project.edges = [item for item in self.project.edges if item.id != edge_id]
        self.selected_edge_id = ""
        self.selected_edge_ids = []
        self.dirty = True
        self._refresh_project_views(f"已删除连线：{edge_id}")

    def _delete_subblueprint_instance(self, instance_id: str) -> None:
        if not self._allow_destructive_edit("删除运行项目子蓝图实例"):
            return
        instance = self._find_subblueprint_instance(instance_id)
        if instance is None:
            return
        connected_edges = [
            edge.id
            for edge in self.project.edges
            if edge.src_node == instance_id or edge.dst_node == instance_id
        ]
        reply = QMessageBox.question(
            self,
            "删除子蓝图实例",
            f"确定删除子蓝图实例 {instance_id} 吗？\n"
            "相关连线会一起删除；子蓝图定义引用和定义文件会保留。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self._begin_edit(f"删除子蓝图实例:{instance_id}")
        self.project.subblueprint_instances = [
            item
            for item in self.project.subblueprint_instances
            if item.instance_id != instance_id
        ]
        self.project.edges = [
            edge
            for edge in self.project.edges
            if edge.src_node != instance_id and edge.dst_node != instance_id
        ]
        for group in self.project.groups:
            group.node_ids = [item for item in group.node_ids if item != instance_id]
        self.project.watchers = [
            watcher
            for watcher in self.project.watchers
            if watcher.watch_node != instance_id and watcher.target_node != instance_id
        ]
        self.selected_node_id = ""
        self.selected_instance_id = ""
        self.selected_edge_id = ""
        self.selected_node_ids = []
        self.selected_instance_ids = []
        self.selected_edge_ids = []
        self.dirty = True
        suffix = (
            f"，同时删除关联连线 {len(connected_edges)} 条" if connected_edges else ""
        )
        self._refresh_project_views(f"已删除子蓝图实例：{instance_id}{suffix}")

    def _delete_node(self, node_id: str) -> None:
        if not self._allow_destructive_edit("删除运行项目节点"):
            return
        node = self._find_node(node_id)
        if node is None:
            return
        if node.id == self.project.entry_node:
            QMessageBox.warning(self, "无法删除入口节点", "当前节点是项目入口。请先更换入口节点后再删除。")
            return
        reply = QMessageBox.question(
            self,
            "删除节点",
            f"确定删除节点 {node_id} 吗？\\n相关连线也会一起删除。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self._begin_edit(f"删除节点:{node_id}")
        removed_edges = [edge.id for edge in self.project.edges if edge.src_node == node_id or edge.dst_node == node_id]
        self.project.nodes = [item for item in self.project.nodes if item.id != node_id]
        self.project.edges = [edge for edge in self.project.edges if edge.src_node != node_id and edge.dst_node != node_id]
        self.selected_node_id = ""
        self.selected_instance_id = ""
        self.selected_edge_id = ""
        self.selected_node_ids = []
        self.selected_instance_ids = []
        self.selected_edge_ids = []
        for group in self.project.groups:
            group.node_ids = [item for item in group.node_ids if item != node_id]
        self.project.watchers = [
            watcher for watcher in self.project.watchers
            if watcher.watch_node != node_id and watcher.target_node != node_id
        ]
        self.dirty = True
        suffix = f"，同时删除关联连线 {len(removed_edges)} 条" if removed_edges else ""
        self._refresh_project_views(f"已删除节点：{node_id}{suffix}")

    def _on_spec_selected(self, spec: NodeSpec) -> None:
        self._refresh_unified_inspector_projection()
        self.details.show_spec(spec)

    def _on_canvas_node_selected(self, node: BlueprintV2Node) -> None:
        started = self._active_canvas_performance_begin()
        self._active_canvas_performance_increment("typed_selection_dispatches")
        self._clear_inline_authoring_focus()
        self.selected_instance_id = ""
        self.selected_instance_ids = []
        self.selected_node_id = node.id
        self.selected_edge_id = ""
        self.selected_node_ids = [node.id]
        self.selected_edge_ids = []
        spec = None
        try:
            spec = self.registry.get(node.spec)
        except Exception:
            pass
        details_started = self._active_canvas_performance_begin()
        self.details.show_node(
            node,
            spec,
            self.project.resources,
            self.project.nodes,
            self.project.edges,
            self.project.subblueprints,
        )
        self._active_canvas_performance_end("details_refresh", details_started)
        self._refresh_unified_inspector_projection()
        self.status.showMessage(f"已选中节点：{node.id} | spec={node.spec}", 5000)
        self._complete_canvas_selection_interaction()
        self._active_canvas_performance_end("selection_dispatch", started)

    def _open_canvas_node_details(self, node_id: str) -> None:
        node = self._find_node(str(node_id or ""))
        if node is None:
            return
        # Single click continues to own the follow-selection Details panel.
        # Double click opens a persistent inspector so examining another object
        # cannot overwrite this one.
        self._on_canvas_node_selected(node)
        self._open_persistent_details_inspector("node", node.id)
        self.status.showMessage(
            f"已打开独立节点详情：{node.id} | spec={node.spec}",
            5000,
        )

    def _open_canvas_edge_details(self, edge_id: str) -> None:
        edge = self._find_edge(str(edge_id or ""))
        if edge is None:
            return
        self._on_canvas_edge_selected(edge)
        self._open_persistent_details_inspector("edge", edge.id)
        self.status.showMessage(
            f"已打开独立连线详情：{edge.id}",
            5000,
        )
