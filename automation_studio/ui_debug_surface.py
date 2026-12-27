from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

UI_DEBUG_SURFACE_SCHEMA_VERSION = "ui_debug_surface_v1"
RUNTIME_PANEL = Path("automation_studio/ui_qt/panels/runtime_debug_panel.py")
PROJECT_DIAGNOSTICS_PANEL = Path("automation_studio/ui_qt/panels/project_diagnostics_panel.py")
MAIN_WINDOW = Path("automation_studio/ui_qt/main_window.py")
FINAL_WORKBENCH_SHELL = Path("automation_studio/ui_qt/widgets/final_workbench_shell.py")
RUNTIME_WORKER = Path("automation_studio/ui_qt/runtime_worker.py")

REQUIRED_PANEL_MARKERS: tuple[str, ...] = (
    "debug_surface_refresh_requested",
    "刷新报告",
    "load_debug_surface_from_dir",
    "run_summary.txt",
    "failure_report.txt",
    "preview_index.txt",
    "运行报告",
    "失败报告",
    "预览索引",
    "调试产物",
    "UI Debug Surface v1",
    "Watcher / Monitor",
    "watcher_monitor_summary.txt",
    "debug_surface_summary.txt",
    "debug_surface_summary.json",
    "Debug Surface Summary v1",
    "Scope / 范围",
    "Watcher / Monitor Scope Contract v1",
    "scope_focus",
    "watcher_scope",
    "owner_monitor",
    "matched_template",
    "final_target",
    "connected_templates",
    "resource_binding",
    "templates [多输入]",
    "watcher_events.json",
    "monitor_events.json",
    "Watcher / Monitor UI Surface v1",
    "Resource Manager UI Surface v1",
    "Project Bundle UI Surface v1",
    "Resource Manager Action Surface v1",
    "Project Bundle Action Surface v1",
    "导出Bundle",
    "打开Manifest",
    "打开Bundle目录",
    "Repair suggestions",
    "Action hints",
    "resource_audit.txt",
    "resource_audit.json",
    "project_bundle_manifest.json",
    "资源审计",
    "Project Bundle",
    "Runtime Toolbar Layout Pass v1",
    "Debug Dock Button Groups v1",
    "Top Runtime Toolbar compact mode",
    "运行组",
    "测试组",
    "报告组",
    "Runtime Worker Thread v0.1",
    "后台Dry-run",
    "worker_self_check_requested",
    "worker_dry_run_requested",
    "worker_stop_requested",
    "worker_cancel_requested",
    "worker_pause_requested",
    "worker_resume_requested",
    "Runtime Worker Stop / Busy Guard v0.1",
    "Runtime Worker State / Busy Guard v0.1",
    "Runtime Worker Pause / Resume v0.1",
    "Worker Run Report / Lifecycle Trace Polish v0.1",
    "Safe UI Run Path Migration v0.1",
    "safe_ui_run_migration_v0_1",
    "worker_run_lifecycle_trace_v0_1",
    "runtime_worker_focus",
    "last_runtime_worker_focus",
    "Capture / Vision Worker Boundary Contract v0.1",
    "runtime_service_requirement_audit_v0_1",
    "worker_eligibility_analysis_v0_1",
    "capture_vision_worker_boundary_contract_v0_1",
    "worker_eligibility_focus",
    "last_worker_eligibility_focus",
    "Worker Eligibility",
    "runtime_service_requirements.txt",
    "runtime_service_requirements.json",
    "Capture Provider Split / Headless Frame Contract v0.1",
    "capture_provider_split_headless_frame_contract_v0_1",
    "capture_provider_audit_v0_1",
    "headless_frame_snapshot_v0_1",
    "capture_provider_focus",
    "last_capture_provider_focus",
    "capture_provider_audit.txt",
    "capture_provider_audit.json",
    "TemplateMatch Headless Probe Prototype v0.1",
    "template_match_headless_probe_prototype_v0_1",
    "headless_template_probe_v0_1",
    "headless_template_probe.txt",
    "headless_template_probe.json",
    "headless_template_probe_candidate_nodes",
    "TemplateMatch Headless Probe Prototype v0.1",
    "template_match_headless_probe_prototype_v0_1",
    "headless_template_probe_v0_1",
    "headless_template_probe.txt",
    "headless_template_probe.json",
    "headless_template_probe_candidate_nodes",
    "TemplateMatch Headless Probe Prototype v0.1",
    "template_match_headless_probe_prototype_v0_1",
    "headless_template_probe_v0_1",
    "headless_template_probe.txt",
    "headless_template_probe.json",
    "headless_template_probe_candidate_nodes",
    "TemplateMatch Headless Node Adapter v0.1",
    "template_match_headless_node_adapter_v0_1",
    "headless_template_probe_request_v0_1",
    "headless_template_candidates.txt",
    "headless_template_candidates.json",
    "Screen MSS Headless Capture Smoke v0.1",
    "screen_mss_headless_capture_smoke_v0_1",
    "screen_mss_headless_capture_contract_v0_1",
    "screen_headless_capture_smoke.txt",
    "screen_headless_capture_smoke.json",
    "RuntimeWorkerStateLabel",
    "runtime_worker_stop_busy_guard_v0_1",
    "runtime_worker_pause_resume_v0_1",
    "停止后台",
    "取消后台",
    "暂停后台",
    "继续后台",
    "RuntimeWorkerStateLabel",
    "RuntimeWorkerStopButton",
    "RuntimeWorkerCancelButton",
    "RuntimeWorkerPauseButton",
    "RuntimeWorkerResumeButton",
    "Headless TemplateMatch Coordinate / Parity Guard v0.1",
    "headless_template_coordinate_parity_guard_v0_1",
    "headless_template_parity.txt",
    "headless_template_parity.json",
    "headless_template_coordinate_focus",
    "last_headless_template_coordinate_focus",
    "Headless TemplateMatch ActionTarget Dry-run Integration v0.1",
    "headless_template_action_target_dry_run_integration_v0_1",
    "headless_template_action_target_focus",
    "last_headless_template_action_target_focus",
    "headless_template_action_target_dry_run.txt",
    "headless_template_action_target_dry_run.json",
    'debug_surface_summary.get("headless_template_coordinate_focus", [])',
)


REQUIRED_PROJECT_DIAGNOSTICS_MARKERS: tuple[str, ...] = (
    "project_diagnostics_panel_v0_1",
    "ProjectDiagnosticsPanel",
    "ProjectDiagnosticsPanel",
    "focus_requested",
    "ProjectDiagnosticsTabs",
    "验证",
    "编译",
    "RuntimePlan",
    "自检",
    "原始产物",
    "资源审计",
    "Project Bundle",
    "Worker Eligibility",
    "资源操作",
    "审计当前蓝图",
    "导出Bundle",
    "打开审计报告",
    "打开Manifest",
    "打开Bundle目录",
)

REQUIRED_MAIN_WINDOW_MARKERS: tuple[str, ...] = (
    "global_watcher_contract_v0_1",
    "watcher_service_plan_v0_1",
    "global_watcher_panel_v0_1",
    "GlobalWatcherPanel",
    "show_global_watcher_panel",
    "global_watcher_scheduler_enabled=False",
    "auto_hide_overlay_workbench_v0_1",
    "overlay_edge_rail_v0_1",
    "overlay_drawer_v0_1",
    "runtime_command_island_v0_1",
    "overlay_placement_manager_v0_1",
    "runtime_island_collision_avoidance_v0_1",
    "global_watcher_sidebar_navigation_v0_1",
    "runtime_island_avoids_right_drawer=True",
    "runtime_island_compact_fallback=True",
    "global_watcher_list_editor_pages=True",
    "global_watcher_list_scrollable=True",
    "global_watcher_editor_scrollable=True",
    "capture_preview_behavior_changed=False",
    "capture_preview_stable_owner_canvas_anchor_v0_1",
    "capture_preview_survives_document_canvas_delete=True",
    "WorkbenchOverlayHost",
    "RuntimeCommandIsland",
    "workspace/overlay_workbench",
    "canvas_remains_full_size=True",
    "multi_blueprint_document_workspace_v0_1",
    "BlueprintDocument",
    "DocumentManager",
    "DocumentWorkspace",
    "_save_document_workspace_session",
    "_restore_document_workspace_session",
    "_begin_runtime_document_binding",
    "RunDocumentBinding",
    "WorkspaceMode",
    "WorkspaceMode.EDIT",
    "WorkspaceMode.RUN",
    "WorkspaceMode.DEBUG",
    "resolve_workspace_visibility",
    "FinalWorkbenchShell",
    "self.final_workbench_shell = FinalWorkbenchShell(",
    "self.final_workbench_shell.set_runtime_island(self.runtime_command_island)",
    "self.overlay_workbench = self.final_workbench_shell",
    "self.setCentralWidget(self.final_workbench_shell)",
    "RunMonitorWindow",
    "隐藏主窗口（保留运行监视器）",
    "_setup_system_tray",
    "hide_main_workbench",
    "show_run_monitor_window",
    "workspace/main_geometry",
    "workspace/run_monitor_geometry",
    "write_debug_artifacts",
    "write_run_reports",
    "write_debug_preview",
    "write_debug_surface_summary",
    "write_watcher_monitor_report",
    "refresh_ui_debug_surface",
    "_write_and_refresh_debug_surface_after_run",
    "debug_surface_refresh_requested.connect",
    "刷新调试报告 Surface",
    "run_resource_audit_current_project",
    "run_project_bundle_self_test_ui",
    "export_current_project_bundle_ui",
    "open_resource_audit_report_ui",
    "open_project_bundle_manifest_ui",
    "open_project_bundle_output_dir_ui",
    "打开 Resource Audit 报告",
    "打开 Project Bundle Manifest",
    "打开 Project Bundle 输出目录",
    "刷新 Resource Manager Surface",
    "RuntimePlanWorker",
    "RuntimeWorkerRequest",
    "CanonicalApplicationRunRequest",
    "reserve_canonical_application_run",
    "ticket=ticket",
    "self._runtime_worker_run_id = ticket.run_id",
    "request_canonical_application_command",
    "_handle_runtime_worker_view_model",
    '"direct_runner_fallback": False',
    "_start_runtime_worker",
    "self_check_run_worker",
    "run_background_dry_run_runtime_plan",
    "_handle_runtime_worker_finished",
    "_handle_runtime_worker_failed",
    "_handle_runtime_worker_log",
    "_cleanup_runtime_worker",
    "Qt.QueuedConnection",
    "RuntimeCommandIsland",
    "request_runtime_worker_stop",
    "request_runtime_worker_cancel",
    "request_runtime_worker_pause",
    "request_runtime_worker_resume",
    "_set_runtime_worker_busy_ui",
    "_runtime_worker_state_snapshot",
    "停止后台 Worker",
    "取消后台 Worker",
    "暂停后台 Worker",
    "继续后台 Worker",
    "self.stop_worker_action = QAction",
    "self.cancel_worker_action = QAction",
    "self.pause_worker_action = QAction",
    "self.resume_worker_action = QAction",
)


REQUIRED_FINAL_WORKBENCH_SHELL_MARKERS: tuple[str, ...] = (
    "FINAL_WORKBENCH_SHELL_CONTRACT",
    "final_living_cell_workbench_shell_v0_2",
    "ContextualSurfaceHost",
    "ContextualWorkbenchTargetStore",
    "LEGACY_DEFAULT_ROUTE_RETIREMENT_CONTRACT",
    "legacy_card_detail_dual_canvas_default_route_retired_v0_1",
    "class FinalWorkbenchShell",
    'self.setObjectName("FinalWorkbenchShell")',
    "self.top_bar",
    "self.left_region",
    "self.center_region",
    "base_widget.setParent(self.center_region)",
    "self.right_region",
    "self.bottom_region",
    "self.runtime_island_layout.addWidget(widget, 0)",
    '"legacy_default_routes_retired": True',
)


REQUIRED_RUNTIME_WORKER_MARKERS: tuple[str, ...] = (
    "CanonicalApplicationRunTicket",
    "ProductRunViewModel",
    "execute_canonical_application_run",
    "ticket: CanonicalApplicationRunTicket",
    "request.ticket",
    "view_model_emitted",
)

FORBIDDEN_QT_PRODUCT_RUNTIME_MARKERS: tuple[str, ...] = (
    "run_minimal_runtime_plan(",
    "ocr_executor=",
    "yolo_executor=",
    "watcher_probe_executor=",
    "create_run_control(",
    "RuntimeServiceBundle(",
)

@dataclass(frozen=True)
class UIDebugSurfaceIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class UIDebugSurfaceReport:
    issues: list[UIDebugSurfaceIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[UIDebugSurfaceIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[UIDebugSurfaceIssue]:
        return [issue for issue in self.issues if issue.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(UIDebugSurfaceIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(UIDebugSurfaceIssue("WARN", code, message, str(path)))

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


def _read(path: Path, report: UIDebugSurfaceReport) -> str:
    if not path.exists():
        report.error("UI_DEBUG_SURFACE_FILE_MISSING", "required source/doc file missing", path)
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except Exception as exc:
        report.error("UI_DEBUG_SURFACE_FILE_READ_FAILED", f"failed to read file: {exc}", path)
        return ""


def _check_markers(text: str, markers: Iterable[str], *, path: Path, report: UIDebugSurfaceReport, code: str) -> None:
    for marker in markers:
        if marker not in text:
            report.error(code, f"required marker missing: {marker!r}", path)


def check_ui_debug_surface(root: str | Path = ".") -> UIDebugSurfaceReport:
    root = Path(root)
    report = UIDebugSurfaceReport()
    panel_path = root / RUNTIME_PANEL
    project_diagnostics_path = root / PROJECT_DIAGNOSTICS_PANEL
    main_path = root / MAIN_WINDOW
    final_shell_path = root / FINAL_WORKBENCH_SHELL
    runtime_worker_path = root / RUNTIME_WORKER
    panel_text = _read(panel_path, report)
    project_diagnostics_text = _read(project_diagnostics_path, report)
    main_text = _read(main_path, report)
    final_shell_text = _read(final_shell_path, report)
    runtime_worker_text = _read(runtime_worker_path, report)
    if panel_text:
        _check_markers(
            panel_text,
            REQUIRED_PANEL_MARKERS,
            path=panel_path,
            report=report,
            code="UI_DEBUG_SURFACE_PANEL_MARKER_MISSING",
        )
    if project_diagnostics_text:
        _check_markers(
            project_diagnostics_text,
            REQUIRED_PROJECT_DIAGNOSTICS_MARKERS,
            path=project_diagnostics_path,
            report=report,
            code="UI_DEBUG_SURFACE_PROJECT_DIAGNOSTICS_MARKER_MISSING",
        )
    if main_text:
        _check_markers(
            main_text,
            REQUIRED_MAIN_WINDOW_MARKERS,
            path=main_path,
            report=report,
            code="UI_DEBUG_SURFACE_MAIN_WINDOW_MARKER_MISSING",
        )
    if final_shell_text:
        _check_markers(
            final_shell_text,
            REQUIRED_FINAL_WORKBENCH_SHELL_MARKERS,
            path=final_shell_path,
            report=report,
            code="UI_DEBUG_SURFACE_FINAL_SHELL_MARKER_MISSING",
        )
    if runtime_worker_text:
        _check_markers(
            runtime_worker_text,
            REQUIRED_RUNTIME_WORKER_MARKERS,
            path=runtime_worker_path,
            report=report,
            code="UI_DEBUG_SURFACE_CANONICAL_WORKER_MARKER_MISSING",
        )
    for runtime_path, runtime_text in ((main_path, main_text), (runtime_worker_path, runtime_worker_text)):
        for marker in FORBIDDEN_QT_PRODUCT_RUNTIME_MARKERS:
            if marker in runtime_text:
                report.error(
                    "UI_DEBUG_SURFACE_DIRECT_RUNTIME_REENTRY",
                    f"forbidden retired Qt product-runtime marker present: {marker!r}",
                    runtime_path,
                )
    return report


def describe_ui_debug_surface() -> str:
    lines = [
        "UI Debug Surface Contract v1",
        "============================",
        f"schema_version={UI_DEBUG_SURFACE_SCHEMA_VERSION}",
        "",
        "Required Qt UI surface:",
        "  - Debug Center groups runtime information into overview / timeline / recognition / event-state / routing / input / errors.",
        "  - ProjectDiagnosticsPanel owns validation / compile / RuntimePlan / self-check / artifacts / resource audit / bundle / worker eligibility.",
        "  - RuntimeDebugPanel has a Watcher / Monitor tab for watcher_events / monitor_events / watcher_monitor_summary.",
        "  - RuntimeDebugPanel reads debug_surface_summary.txt for matched_template / candidates / connected_templates / consumed target / final_target focus.",
        "  - MultiTemplate templates [多输入] resource_binding details are exposed in Details / Debug Surface.",
        "  - RuntimeDebugPanel has a Scope / 范围 tab for watcher_scope / owner_monitor / consumed target visibility.",
        "  - RuntimeDebugPanel can refresh reports from runs/latest without changing RuntimePlan semantics.",
        "  - ModularShellWindow writes debug_artifacts / run_reports / debug_preview after UI runs.",
        "  - FinalWorkbenchShell mounts RuntimeCommandIsland in its top region while EDIT / RUN / DEBUG remain same-space projections.",
        "  - ProjectDiagnosticsPanel has Resource Audit / Project Bundle tabs for resource_audit.txt/json and project_bundle_manifest.json.",
        "  - ProjectDiagnosticsPanel exposes Resource Manager actions: audit, bundle self-test, export, open report, open manifest and open bundle directory.",
        "  - ModularShellWindow exposes resource-audit, project-bundle self-test/export and open-file/folder UI commands without changing Runner semantics.",
        "  - Runtime Worker Thread v0.1 exposes safe background self-check / minimal dry-run actions without moving real screenshot/QPixmap or real foreground input into a worker.",
        "  - Capture Provider Split / Headless Frame Contract v0.1 exposes capture_provider_audit / FrameSnapshot markers without workerizing template_match.",
        "  - TemplateMatch Headless Probe Prototype v0.1 exposes template_match_headless_probe_prototype_v0_1 and headless_template_probe artifacts for pure FrameSnapshot matching self-test.",
        "  - TemplateMatch Headless Node Adapter v0.1 exposes template_match_headless_node_adapter_v0_1, headless_template_probe_request_v0_1 and headless_template_candidates artifacts for node-to-request adaptation.",
        "  - Headless TemplateMatch ActionTarget Dry-run Integration v0.1 exposes headless_template_action_target_focus and headless_template_action_target_dry_run artifacts without real input.",
        "",
        "Required panel markers:",
    ]
    lines.extend(f"  - {marker}" for marker in REQUIRED_PANEL_MARKERS)
    lines.extend(["", "Required project-diagnostics markers:"])
    lines.extend(f"  - {marker}" for marker in REQUIRED_PROJECT_DIAGNOSTICS_MARKERS)
    lines.extend(["", "Required main-window markers:"])
    lines.extend(f"  - {marker}" for marker in REQUIRED_MAIN_WINDOW_MARKERS)
    lines.extend(["", "Required final-workbench-shell markers:"])
    lines.extend(f"  - {marker}" for marker in REQUIRED_FINAL_WORKBENCH_SHELL_MARKERS)
    return "\n".join(lines)


def print_ui_debug_surface(root: str | Path = ".", *, check: bool = False, print_text: bool = False) -> int:
    del print_text
    print(describe_ui_debug_surface())
    if not check:
        return 0
    report = check_ui_debug_surface(root)
    for issue in report.issues:
        print(issue.format())
    if report.ok:
        print(f"[OK] ui debug surface passed: {report.summary_line()}")
        return 0
    print(f"[ERROR] ui debug surface failed: {report.summary_line()}")
    return 1
