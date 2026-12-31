from __future__ import annotations

from automation_studio.background_work_diagnostics import observe_background_work

"""Minimal detachable top-level Koyori desktop shell.

The shell is a human product surface only. It owns Resident lifecycle/status,
launches existing surfaces, and exposes bounded manual-learning plus read-only
Ambient Learning controls. All learning mutations are routed through existing
authenticated Resident typed control; the shell owns no observation producer,
Blueprint/RuntimePlan execution, input dispatch, Registry, or model authority.
"""

import argparse
from copy import deepcopy
import json
import logging
import os
from pathlib import Path
import sys
import time
import uuid
from typing import Any, Mapping

from automation_studio import APP_NAME, APP_VERSION
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController, KoyoriDesktopStatus
from automation_studio.desktop_shell_navigation_request import (
    consume_learning_review_navigation_request,
)
from automation_studio.learning_workflow_ui_model import build_learning_workflow_ui_model
from automation_studio.learning_workflow_authoring_forms import (
    PRIMITIVE_KEYBOARD_PRESS,
    PRIMITIVE_MOUSE_CLICK_EXACT_POINT,
    build_ambient_primitive_params,
    build_candidate_authoring_prefill,
    find_exact_ambient_realization_candidate,
    inspect_project_learning_environment_contract,
    scalar_edit_text,
)
from automation_studio.semantic_observation_product_contract import (
    project_semantic_transition_choices,
    semantic_fact_human_label,
)
from automation_studio.learning_workflow_orchestration import exact_workflow_subject
from automation_studio.manual_learning_control_input import MANUAL_LEARNING_COMPLETE_HOTKEY
from automation_studio.learning_workflow_resume_clarity import is_ambiguous_learning_mutation_exception

DESKTOP_SHELL_SCHEMA = "koyori_desktop_shell_v0_22"
DESKTOP_SHELL_CONTRACT = (
    "detachable_top_level_human_product_shell_unified_startup_resident_lifecycle_tray_status_existing_surface_launcher_"
    "plus_manual_learning_target_selection_and_system_wide_foreground_safe_completion_"
    "plus_readonly_ambient_learning_allowlist_idle_pause_resume_status_and_explicit_stop_product_surface_"
    "plus_unified_manual_and_ambient_grounding_review_product_surface_"
    "plus_complete_human_demonstration_learning_grounding_candidate_verification_admission_and_semantic_reuse_test_surface_"
    "plus_lwx2_normal_user_learning_workflow_stepper_next_action_and_collapsed_technical_details_"
    "plus_lwx3_deterministic_candidate_prefill_and_structured_explicit_human_ambient_primitive_forms_"
    "plus_lwx4_safe_exact_subject_mechanical_preparation_and_inspector_handoff_"
    "plus_lwx5_restart_safe_durable_resume_and_ambiguous_mutation_result_clarity_no_automatic_retry_"
    "plus_lwx6_normal_user_primary_learning_workflow_entry_and_section_closure_acceptance_guidance_"
    "plus_oc4_single_slot_ephemeral_explicit_conversation_click_exact_subject_navigation_consumed_by_shell_"
    "and_revalidated_through_existing_lwx2_inspector_router_no_review_or_execution_authority_"
    "plus_oc5_project_context_default_observation_and_formal_environment_reuse_plus_explicit_before_after_"
    "fresh_scenestate_transition_choice_confirmation_with_engineering_fields_kept_advanced_"
    "plus_viewport_safe_scrollable_advanced_inspector_pages_for_grounding_candidate_verification_and_reuse_"
    "plus_g3_normal_user_autonomous_practice_control_center_over_existing_pp1_ap1_ap2_lf1_cp1_typed_controls_"
    "plus_tw1_training_models_product_surface_over_existing_dataset_replay_training_job_and_draft_model_resource_facts_"
    "plus_tw2_explicit_human_snapshot_freeze_and_training_start_via_existing_layer5h_training_runner_"
    "plus_tw3_explicit_human_modelresource_review_surface_delegated_to_dedicated_review_service_"
    "plus_tw4_explicit_approved_modelresource_observerprofile_saved_blueprint_binding_surface_delegated_to_dedicated_binding_service_"
    "plus_tw5_explicit_existing_binding_replace_or_unbind_lifecycle_surface_delegated_to_dedicated_lifecycle_service_"
    "plus_tw6_readonly_restart_safe_binding_readiness_and_typed_failure_diagnostics_surface_delegated_to_dedicated_diagnostics_service_"
    "plus_rm1_explicit_human_runtime_model_admit_revoke_surface_delegated_to_dedicated_admission_service_"
    "plus_oc9_project_home_explicit_player2_prepare_over_existing_project_context_process_session_permission_and_windowtarget_authority_"
    "canonical_submission_only_no_runtimeplan_no_direct_product_runner_no_capture_no_direct_input_no_runtime_registry_mutation_no_local_model_approval_authority_no_local_observer_binding_authority_no_local_binding_lifecycle_authority_no_local_runtime_model_admission_authority_no_runtime_enforcement_v0_23"
)
SHELL_LOCK_FILENAME = "koyori_desktop_shell.lock"
SHELL_AUX_SURFACE_ID = "koyori.desktop_shell.main"


def _dr3_mapping_not_ready_summary(result: Mapping[str, Any]) -> str:
    reason = str(result.get("reason", "") or "DR3_PRIMITIVE_MAPPING_NOT_READY")
    mapping = result.get("primitive_mapping")
    if not isinstance(mapping, Mapping):
        return reason
    parts = [
        reason,
        f"mapped={int(mapping.get('mapped_count', 0) or 0)}",
        f"ambiguous={int(mapping.get('ambiguous_count', 0) or 0)}",
        f"unmapped={int(mapping.get('unmapped_count', 0) or 0)}",
    ]
    diagnostics: list[str] = []
    for raw in list(mapping.get("mappings", []) or []):
        if not isinstance(raw, Mapping):
            continue
        requirement_id = str(raw.get("requirement_id", "") or "").strip()
        status = str(raw.get("mapping_status", "") or "").strip()
        for diagnostic in list(raw.get("diagnostics", []) or []):
            code = str(diagnostic or "").strip()
            if code:
                diagnostics.append(
                    ":".join(item for item in (requirement_id, status, code) if item)
                )
    if diagnostics:
        parts.append("diagnostics=" + ", ".join(diagnostics[:8]))
    return " | ".join(parts)


def _format_uptime(started_at_ms: int, now_ms: int) -> str:
    if not started_at_ms or now_ms <= started_at_ms:
        return "—"
    seconds = max(0, (now_ms - started_at_ms) // 1000)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        return f"{hours:d}h {minutes:02d}m"
    if minutes:
        return f"{minutes:d}m {seconds:02d}s"
    return f"{seconds:d}s"


def _parse_scope_items(text: str) -> list[str]:
    normalized = str(text or "").replace("；", ";").replace("，", ",")
    items: list[str] = []
    for chunk in normalized.replace(";", ",").split(","):
        item = chunk.strip()
        if item and item not in items:
            items.append(item)
    return items


def _bounded_learning_control_center_size(available_width: int, available_height: int) -> tuple[int, int]:
    """Return a DPI-safe dialog size that never exceeds the available desktop.

    Qt reports screen geometry in the same logical coordinate space used by
    ``QWidget.resize``.  Keep a small edge margin and let the Advanced/Inspector
    pages scroll instead of requiring a taller monitor.
    """

    width = max(320, int(available_width or 0) - 48)
    height = max(320, int(available_height or 0) - 48)
    return min(1100, width), min(820, height)



def _grounding_review_submission_fields(
    disposition: str,
    *,
    semantic_label: str = "",
    transition_description: str = "",
    before_description: str = "",
    after_description: str = "",
    notes: str = "",
) -> dict[str, str]:
    """Normalize human review fields to the strict GR1/GR2 decision contract.

    Reject is a non-semantic decision: stale Grounded form text must never be
    reinterpreted as part of a rejection.  Defer carries no human text at all.
    This helper is UI hygiene only; Resident remains the final validator.
    """

    disposition = str(disposition or "").strip().lower()
    if disposition == "reject":
        clean_notes = str(notes or "").strip()
        if not clean_notes:
            raise ValueError("KOYORI_GROUNDING_REVIEW_REJECT_NOTES_REQUIRED")
        return {
            "human_semantic_label": "",
            "human_transition_description": "",
            "human_before_state_description": "",
            "human_after_state_description": "",
            "human_notes": clean_notes,
        }
    if disposition == "defer":
        return {
            "human_semantic_label": "",
            "human_transition_description": "",
            "human_before_state_description": "",
            "human_after_state_description": "",
            "human_notes": "",
        }
    return {
        "human_semantic_label": str(semantic_label or "").strip(),
        "human_transition_description": str(transition_description or "").strip(),
        "human_before_state_description": str(before_description or "").strip(),
        "human_after_state_description": str(after_description or "").strip(),
        "human_notes": str(notes or "").strip(),
    }

def _grounding_review_candidates(pending: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Normalize manual-HD and Ambient-LS4 pending review shapes for one human UI.

    The Resident typed-control surface is intentionally unified, but manual GR1 requests
    carry ``review_items`` while Ambient GR2 requests are one direct review subject.
    The detachable shell must preserve that source distinction instead of silently
    treating the Ambient request as an empty manual request.
    """

    candidates: list[dict[str, Any]] = []
    for raw_request in list(pending.get("pending_requests", []) or []):
        if not isinstance(raw_request, Mapping):
            continue
        request = dict(raw_request)
        request_id = str(request.get("request_id", "") or "").strip()
        if not request_id:
            continue
        source_kind = str(request.get("review_source_kind", "") or "").strip()
        created_at_ms = int(request.get("created_at_ms", 0) or 0)

        if source_kind == "ambient_stable_recurrence_pattern" or request_id.startswith("gr2.ambient.request."):
            disposition = str(request.get("review_disposition", "") or "").lower()
            if disposition not in {"", "pending", "item_pending"}:
                continue
            subject_id = str(request.get("review_subject_id", "") or request.get("source_pattern_candidate_id", "") or "").strip()
            if not subject_id:
                continue
            candidates.append({
                "request_id": request_id,
                "subject_id": subject_id,
                "source_kind": "ambient_stable_recurrence_pattern",
                "source_label": "Ambient LS4",
                "created_at_ms": created_at_ms,
                "context": {
                    "review_source_kind": "ambient_stable_recurrence_pattern",
                    "source_pattern_hash": request.get("source_pattern_hash", ""),
                    "source_pattern_candidate_id": request.get("source_pattern_candidate_id", ""),
                    "transition_support_signature_hash": (
                        request.get("review_context", {}).get("transition_support_signature_hash", "")
                        if isinstance(request.get("review_context"), Mapping) else ""
                    ),
                    "review_context": request.get("review_context", {}),
                },
            })
            continue

        items = request.get("review_items", [])
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, Mapping):
                continue
            disposition = str(item.get("review_disposition", "") or "").lower()
            if disposition not in {"", "pending", "item_pending"}:
                continue
            subject_id = str(item.get("stable_recurrence_core_candidate_id", "") or "").strip()
            if not subject_id:
                continue
            candidates.append({
                "request_id": request_id,
                "subject_id": subject_id,
                "source_kind": source_kind or "manual_hd9a_stable_recurrence_core",
                "source_label": "Human Demonstration GR1",
                "created_at_ms": created_at_ms,
                "context": {
                    "review_source_kind": source_kind or "manual_hd9a_stable_recurrence_core",
                    "stable_recurrence_core_candidate_id": subject_id,
                    "transition_support_signature_hash": item.get("transition_support_signature_hash", ""),
                    "review_context": item.get("review_context", {}),
                    "learning_provenance": request.get("learning_provenance", {}),
                },
            })

    candidates.sort(
        key=lambda item: (int(item.get("created_at_ms", 0) or 0), str(item.get("request_id", "") or ""), str(item.get("subject_id", "") or "")),
        reverse=True,
    )
    return candidates


def _save_reviewed_project_plan(proposal, select):
    owner, result = proposal
    owner.check_review(result["draft"])
    saved = owner.service.save(result["draft"], expected_revision=0, expected_content_hash="")
    if select:
        owner.service.select("task.plan." + saved.payload["plan_id"],
                             expected_context_revision=owner.context_revision)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori detachable desktop shell")
    parser.add_argument("--project-root", default="")
    parser.add_argument("--state-dir", default="")
    parser.add_argument(
        "--koyori-project",
        default="",
        help="Optional Koyori Project manifest/root to activate in Home on startup",
    )
    parser.add_argument("--no-autostart-resident", action="store_true")
    parser.add_argument("--poll-ms", type=int, default=1000)
    return parser


def run_desktop_shell(args: argparse.Namespace) -> int:
    try:
        from PySide6.QtCore import QLockFile, QPoint, QSignalBlocker, QTimer, Qt, QUrl
        from automation_studio.ui_qt.single_flight_read import SingleFlightRead
        from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QPainter, QPixmap, QPolygon
        from PySide6.QtWidgets import (
            QApplication,
            QFrame,
            QGridLayout,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QLayout,
            QMainWindow,
            QMenu,
            QDialog,
            QPlainTextEdit,
            QScrollArea,
            QMessageBox,
            QPushButton,
            QSystemTrayIcon,
            QVBoxLayout,
            QWidget,
            QTabWidget,
            QComboBox,
            QFileDialog,
            QInputDialog,
            QDoubleSpinBox,
            QSpinBox,
        )
    except Exception as exc:
        print(f"[FAIL] PySide6 is required for Koyori Desktop Shell: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4

    from automation_studio.ui_qt.dialogs.product_window_picker import choose_product_window
    from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
    from automation_studio.companion_task_awareness import read_companion_task_context
    from automation_studio.external_computer_use_grant import (
        load_active_external_computer_use_grant, revoke_external_computer_use_grant,
    )
    from automation_studio.ui_qt.koyori_companion_host import KoyoriCompanionHost
    from automation_studio.ui_qt.widgets.pinned_capability_shortcuts import PinnedCapabilityShortcuts
    from automation_studio.ui_qt.global_hotkeys import (
        GlobalHotkeyBinding,
        GlobalRuntimeHotkeyManager,
        MOD_ALT,
        MOD_CONTROL,
        MOD_SHIFT,
    )
    from automation_studio.ui_qt.styles import apply_modern_theme

    from automation_studio.services.environment_check import run_environment_check
    from automation_studio.services.window_service import WindowService
    from automation_studio.gameplay_trial_workbench import open_gameplay_trial_workbench
    from automation_studio.practice_control_center import open_practice_control_center
    from automation_studio.ui_qt.workbench_windows import existing_workbench, show_workbench, workbench_windows
    from automation_studio.training_models_product_surface import open_training_models_control_center
    from automation_studio.koyori_project_home import (
        KoyoriProjectHomeError,
        KoyoriProjectHomeStore,
        RECENT_AVAILABLE,
    )

    from automation_studio.koyori_task_guide import (
        ROUTE_GAMEPLAY,
        ROUTE_LEARNING,
        ROUTE_PROJECT_REPAIR,
        ROUTE_START_RESIDENT,
        ROUTE_TRAINING_MODELS,
        ROUTE_WINDOW_TARGET,
        TASK_ACTION,
        TASK_CONTINUE,
        TASK_RECOGNIZE,
        load_task_oriented_teach_guide,
    )

    from automation_studio.koyori_project_asset_adoption import (
        KoyoriProjectAssetAdoptionError,
        adopt_window_target_profile,
        commit_project_blueprint_authoring,
        preview_project_blueprint_authoring,
        resolve_project_blueprint_editor_path,
    )
    from automation_studio.koyori_project_context import (
        load_project_context_store,
        ROLE_GAMEPLAY_BLUEPRINT,
        ROLE_OBSERVATION_BLUEPRINT,
        ROLE_WINDOW_TARGET,
    )
    from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context

    from automation_studio.koyori_project_recovery import (
        RECOVERY_HEALTHY,
        commit_project_asset_relink,
        diagnose_project_recovery,
        preview_project_asset_relink,
        recover_recent_project_location,
    )

    project_root = Path(args.project_root).expanduser().resolve(strict=False) if args.project_root else Path.cwd().resolve(strict=False)
    state_dir = Path(args.state_dir).expanduser().resolve(strict=False) if args.state_dir else None
    controller = KoyoriDesktopShellController(project_root=project_root, state_dir=state_dir)
    controller.state_dir.mkdir(parents=True, exist_ok=True)
    project_home = KoyoriProjectHomeStore(controller.state_dir)

    startup_project = None
    startup_project_error = ""
    try:
        if str(args.koyori_project or "").strip():
            startup_project = project_home.open_project(args.koyori_project)
        else:
            try:
                startup_project = project_home.continue_project()
            except KoyoriProjectHomeError as exc:
                if "NO_ACTIVE_PROJECT" not in str(exc):
                    startup_project_error = str(exc)
        if startup_project is not None:
            controller.activate_koyori_project(startup_project.manifest_path)
    except Exception as exc:
        startup_project = None
        startup_project_error = f"{type(exc).__name__}: {exc}"
        controller.clear_koyori_project()

    app = QApplication.instance() or QApplication(sys.argv[:1])
    from .ui_qt.background_responsiveness import install_background_responsiveness_probe
    install_background_responsiveness_probe(app)
    app.setApplicationName("Koyori")
    app.setApplicationVersion(APP_VERSION)
    app.setQuitOnLastWindowClosed(False)
    apply_modern_theme(app)

    lock = QLockFile(str(controller.state_dir / SHELL_LOCK_FILENAME))
    lock.setStaleLockTime(0)
    if not lock.tryLock(50):
        recovered = bool(lock.removeStaleLockFile()) and bool(lock.tryLock(50))
        if not recovered:
            QMessageBox.information(None, "コヨリ", "Koyori Desktop Shell 已经在运行。\n请从系统托盘重新打开。")
            return 5

    def make_icon(connected: bool = False, warning: bool = False) -> QIcon:
        pix = QPixmap(64, 64)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        body = QColor("#e9eef6")
        accent = QColor("#f1b94f") if warning else QColor("#4fd18b") if connected else QColor("#7b8798")
        painter.setBrush(body)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(10, 13, 44, 40)
        painter.drawPolygon(QPolygon([QPoint(16, 19), QPoint(20, 5), QPoint(30, 17)]))
        painter.drawPolygon(QPolygon([QPoint(34, 17), QPoint(44, 5), QPoint(48, 19)]))
        painter.setBrush(QColor("#26303d"))
        painter.drawEllipse(22, 29, 5, 7)
        painter.drawEllipse(37, 29, 5, 7)
        painter.setBrush(accent)
        painter.drawEllipse(42, 43, 14, 14)
        painter.end()
        return QIcon(pix)

    class ShellWindow(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self._allow_close = False
            self._last_connected: bool | None = None
            self._aux_registered_resident_pid = 0
            self._selected_target: dict[str, Any] = {}
            self._hotkey_system_wide = False
            self._learning_review_navigation_opening = False
            self._active_home_project = startup_project
            self.setWindowTitle(f"コヨリ · {APP_NAME}")
            self.setMinimumSize(760, 680)
            self.resize(980, 780)
            self.setWindowIcon(make_icon(False))

            central = QWidget(self)
            central.setObjectName("KoyoriShellRoot")
            central.setStyleSheet(
                """
                QWidget#KoyoriShellRoot {
                    background: #0b0f16;
                    color: #e6edf7;
                }
                QWidget#KoyoriShellRoot QLabel {
                    background: transparent;
                    color: #dce6f4;
                }
                QWidget#KoyoriShellRoot QPushButton {
                    background: #17202e;
                    color: #e4ecf7;
                    border: 1px solid #29374c;
                    border-radius: 9px;
                    padding: 7px 14px;
                    font-weight: 600;
                    min-height: 20px;
                }
                QWidget#KoyoriShellRoot QPushButton:hover {
                    background: #202c3f;
                    border-color: #445a7a;
                    color: #ffffff;
                }
                QWidget#KoyoriShellRoot QPushButton:pressed {
                    background: #131b28;
                    border-color: #f472b6;
                }
                QWidget#KoyoriShellRoot QPushButton:disabled {
                    background: #111722;
                    color: #54647a;
                    border-color: #1c2534;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="primary"] {
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #db2777, stop:1 #f472b6);
                    color: #ffffff;
                    border: 1px solid #f472b6;
                    font-weight: 700;
                    padding: 8px 18px;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="primary"]:hover {
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #ec4899, stop:1 #fb7185);
                    border-color: #fda4af;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="primary"]:pressed {
                    background: #be185d;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="primary"]:disabled {
                    background: #2a1d28;
                    color: #7d6272;
                    border-color: #3d2838;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="feature"] {
                    background: #161f2d;
                    color: #eef4fc;
                    border: 1px solid #2e4059;
                    border-radius: 10px;
                    padding: 10px 16px;
                    font-weight: 700;
                    text-align: left;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="feature"]:hover {
                    background: #1e2b3e;
                    border-color: #f472b6;
                    color: #ffffff;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="ghost"] {
                    background: #111824;
                    color: #9cb0c9;
                    border: 1px solid #202c3e;
                    border-radius: 8px;
                    padding: 6px 11px;
                    font-weight: 500;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="ghost"]:hover {
                    background: #1a2434;
                    color: #e6effa;
                    border-color: #384b66;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="danger"] {
                    background: #23151d;
                    color: #f8a8bc;
                    border: 1px solid #59293d;
                    border-radius: 8px;
                    padding: 6px 12px;
                    font-weight: 600;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="danger"]:hover {
                    background: #341b28;
                    color: #ffd0dc;
                    border-color: #e11d48;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="danger"]:disabled {
                    background: #141720;
                    color: #546072;
                    border-color: #202634;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="nav"] {
                    background: transparent;
                    color: #8fa3bd;
                    border: 1px solid transparent;
                    border-radius: 8px;
                    padding: 7px 15px;
                    font-weight: 600;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="nav"]:hover {
                    background: #172130;
                    color: #e8f0fa;
                }
                QWidget#KoyoriShellRoot QPushButton[variant="nav"]:checked {
                    background: #221a28;
                    color: #fbcfe8;
                    border: 1px solid #83385d;
                }
                QWidget#KoyoriShellRoot QComboBox {
                    background: #0f1520;
                    color: #eaf2fc;
                    border: 1px solid #29384e;
                    border-radius: 8px;
                    padding: 6px 12px;
                    min-height: 22px;
                }
                QWidget#KoyoriShellRoot QComboBox:hover {
                    border-color: #465e80;
                }
                QWidget#KoyoriShellRoot QComboBox:focus {
                    border-color: #f472b6;
                }
                QWidget#KoyoriShellRoot QComboBox::drop-down {
                    border: 0;
                    width: 26px;
                }
                QWidget#KoyoriShellRoot QComboBox QAbstractItemView {
                    background: #131b27;
                    color: #e6edf7;
                    border: 1px solid #30415a;
                    selection-background-color: #831843;
                    selection-color: #ffffff;
                    outline: 0;
                    padding: 4px;
                }
                QWidget#KoyoriShellRoot QLineEdit {
                    background: #0f1520;
                    color: #eaf2fc;
                    border: 1px solid #29384e;
                    border-radius: 8px;
                    padding: 7px 11px;
                }
                QWidget#KoyoriShellRoot QLineEdit:focus {
                    border-color: #f472b6;
                }
                QWidget#KoyoriShellRoot QScrollBar:vertical {
                    background: transparent;
                    width: 8px;
                    margin: 4px 2px 4px 2px;
                }
                QWidget#KoyoriShellRoot QScrollBar::handle:vertical {
                    background: #273449;
                    border-radius: 4px;
                    min-height: 32px;
                }
                QWidget#KoyoriShellRoot QScrollBar::handle:vertical:hover {
                    background: #f472b6;
                }
                QWidget#KoyoriShellRoot QScrollBar::add-line:vertical,
                QWidget#KoyoriShellRoot QScrollBar::sub-line:vertical,
                QWidget#KoyoriShellRoot QScrollBar::add-page:vertical,
                QWidget#KoyoriShellRoot QScrollBar::sub-page:vertical {
                    background: transparent;
                    height: 0px;
                }
                QWidget#KoyoriShellRoot QScrollBar:horizontal {
                    background: transparent;
                    height: 8px;
                    margin: 2px 4px 2px 4px;
                }
                QWidget#KoyoriShellRoot QScrollBar::handle:horizontal {
                    background: #273449;
                    border-radius: 4px;
                    min-width: 32px;
                }
                QWidget#KoyoriShellRoot QScrollBar::add-line:horizontal,
                QWidget#KoyoriShellRoot QScrollBar::sub-line:horizontal {
                    background: transparent;
                    width: 0px;
                }
                """
            )
            self.setCentralWidget(central)
            outer_root = QVBoxLayout(central)
            outer_root.setContentsMargins(24, 20, 24, 18)
            outer_root.setSpacing(14)

            def _style_button(button: QPushButton, variant: str = "") -> QPushButton:
                if variant:
                    button.setProperty("variant", variant)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                return button

            header = QHBoxLayout()
            header.setSpacing(12)
            brand_accent = QFrame(central)
            brand_accent.setFixedSize(4, 38)
            brand_accent.setStyleSheet(
                "background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #f472b6, stop:1 #38bdf8);"
                "border-radius: 2px;"
            )
            header.addWidget(brand_accent)
            title = QLabel("コヨリ", central)
            title.setStyleSheet("font-size: 20pt; font-weight: 800; color: #f8fafc; letter-spacing: 1px;")
            subtitle = QLabel("コヨリ 主页 · 项目中心", central)
            subtitle.setStyleSheet("color: #8b9db6; font-size: 9pt;")
            left = QVBoxLayout()
            left.setSpacing(1)
            left.addWidget(title)
            left.addWidget(subtitle)
            header.addLayout(left)
            header.addStretch(1)
            self.header_workbench_button = _style_button(QPushButton("⚡ 蓝图工作台", central), "ghost")
            self.header_workbench_button.setObjectName("KoyoriHeaderWorkbenchButton")
            self.header_workbench_button.setMinimumHeight(34)
            self.header_workbench_button.setToolTip("随时打开蓝图编辑器，编排或检查自动化流程。")
            header.addWidget(self.header_workbench_button)
            self.connection_badge = QLabel("● 启动中", central)
            self.connection_badge.setStyleSheet(
                "font-weight: 700; padding: 7px 14px; border-radius: 17px; "
                "background: #192231; border: 1px solid #2d3c54; color: #cbd5e1;"
            )
            header.addWidget(self.connection_badge)
            outer_root.addLayout(header)

            nav_bar = QFrame(central)
            nav_bar.setObjectName("KoyoriHomeNavBar")
            nav_bar.setStyleSheet(
                "QFrame#KoyoriHomeNavBar { background: #121823; border: 1px solid #202c3f; border-radius: 12px; }"
            )
            nav_layout = QHBoxLayout(nav_bar)
            nav_layout.setContentsMargins(6, 6, 6, 6)
            nav_layout.setSpacing(6)
            self.home_nav_buttons: dict[str, QPushButton] = {}
            for section_key, section_label in (
                ("home", "项目主页"),
                ("companion", "陪伴与桌宠"),
                ("target", "窗口与感知"),
                ("system", "系统与维护"),
            ):
                nav_btn = _style_button(QPushButton(section_label, nav_bar), "nav")
                nav_btn.setObjectName(f"KoyoriHomeNav_{section_key}")
                nav_btn.setCheckable(True)
                nav_layout.addWidget(nav_btn)
                self.home_nav_buttons[section_key] = nav_btn
            nav_layout.addStretch(1)
            self.home_nav_summary = QLabel("聚焦视图 · 项目 / 陪伴 / 感知 / 系统", nav_bar)
            self.home_nav_summary.setStyleSheet("color: #6b7d96; font-size: 8.5pt; padding-right: 8px;")
            nav_layout.addWidget(self.home_nav_summary)
            outer_root.addWidget(nav_bar)

            # The Home surface intentionally contains many durable product sections.
            # Never make Qt compress those sections to fit the current viewport: that
            # turns labels/buttons into overlapping slivers at common Windows/DPI
            # combinations. Keep the compact brand/status header fixed and let the
            # entire product body scroll at its natural minimum layout size.
            self.home_scroll = QScrollArea(central)
            self.home_scroll.setObjectName("KoyoriHomeBodyScroll")
            self.home_scroll.setWidgetResizable(True)
            self.home_scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.home_scroll.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAsNeeded
            )
            self.home_scroll.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAsNeeded
            )
            self.home_scroll.setStyleSheet(
                "QScrollArea#KoyoriHomeBodyScroll { border: 0; background: transparent; }"
                "QWidget#KoyoriHomeScrollContent { background: transparent; }"
            )
            scroll_content = QWidget(self.home_scroll)
            scroll_content.setObjectName("KoyoriHomeScrollContent")
            root = QVBoxLayout(scroll_content)
            root.setContentsMargins(0, 0, 4, 0)
            root.setSpacing(14)
            root.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
            self.home_scroll.setWidget(scroll_content)
            outer_root.addWidget(self.home_scroll, 1)

            home_frame = QFrame(scroll_content)
            home_frame.setObjectName("KoyoriProjectHomeCard")
            home_frame.setStyleSheet(
                "QFrame#KoyoriProjectHomeCard { background: #121823; border: 1px solid #243146; border-radius: 16px; }"
                "QFrame#KoyoriHomeHeroBanner { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #1a1728, stop:1 #131d2c); border: 1px solid #352b47; border-radius: 13px; }"
                "QFrame#KoyoriHomeSubCard { background: #0f1520; border: 1px solid #1f2b3e; border-radius: 12px; }"
                "QLabel#HomeTitle { color: #f472b6; font-weight: 700; font-size: 9pt; letter-spacing: 0.6px; }"
                "QLabel#HomeProjectName { color: #f8fafc; font-weight: 800; font-size: 14pt; }"
                "QLabel#HomeSectionLabel { color: #7e92ad; font-weight: 700; font-size: 8.5pt; }"
                "QLabel#HomeMuted { color: #8da1bb; font-size: 9pt; }"
            )
            home = QVBoxLayout(home_frame)
            home.setContentsMargins(20, 18, 20, 18)
            home.setSpacing(14)

            # Zone 1: Active Project Hero Banner (Blueprint Studio as primary CTA)
            hero_card = QFrame(home_frame)
            hero_card.setObjectName("KoyoriHomeHeroBanner")
            hero_layout = QVBoxLayout(hero_card)
            hero_layout.setContentsMargins(18, 16, 18, 16)
            hero_layout.setSpacing(10)

            home_title = QLabel("项目主页", hero_card)
            home_title.setObjectName("HomeTitle")
            hero_layout.addWidget(home_title)

            self.project_home_active = QLabel("当前没有打开 Koyori Project", hero_card)
            self.project_home_active.setObjectName("HomeProjectName")
            self.project_home_active.setWordWrap(True)
            self.project_home_active.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            hero_layout.addWidget(self.project_home_active)

            self.project_home_path = QLabel("", hero_card)
            self.project_home_path.setObjectName("HomeMuted")
            self.project_home_path.setWordWrap(True)
            self.project_home_path.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            hero_layout.addWidget(self.project_home_path)

            hero_cta_row = QHBoxLayout()
            hero_cta_row.setSpacing(10)
            self.home_primary_workbench_button = _style_button(QPushButton("▶ 打开 Blueprint 工作台", home_frame), "primary")
            self.home_primary_workbench_button.setObjectName("KoyoriHomePrimaryWorkbenchButton")
            self.home_primary_workbench_button.setMinimumHeight(44)
            self.home_primary_workbench_button.setToolTip("打开 Blueprint Studio 编排、标定单位卡与实机运行。")
            self.project_home_teach_button = _style_button(QPushButton("我想教 Koyori…", home_frame), "feature")
            self.project_home_teach_button.setMinimumHeight(44)
            self.project_home_teach_button.setToolTip(
                "从“用模型识别目标 / 教一个动作 / 继续学习”开始，Koyori 会根据当前 Project Context 告诉你下一步。"
            )
            self.project_home_player2_button = _style_button(QPushButton("第二玩家 · 自动准备", home_frame), "feature")
            self.project_home_player2_button.setMinimumHeight(44)
            self.project_home_player2_button.setToolTip(
                "使用当前 Project 已选观察、游戏窗口和已安装技能准备第二玩家；"
                "真实输入许可只对这一次 Resident 进程有效，你的键盘和鼠标始终优先。"
            )
            self.home_quick_chat_button = _style_button(QPushButton("💬 对话", home_frame), "ghost")
            self.home_quick_chat_button.setMinimumHeight(44)
            self.home_quick_chat_button.setToolTip("打开 Koyori 对话窗口。")
            self.home_quick_hud_button = _style_button(QPushButton("📡 状态浮窗", home_frame), "ghost")
            self.home_quick_hud_button.setMinimumHeight(44)
            self.home_quick_hud_button.setToolTip("打开紧凑悬浮状态浮窗（HUD），实时观察运行与接管状态。")
            hero_cta_row.addWidget(self.home_primary_workbench_button, 3)
            hero_cta_row.addWidget(self.project_home_teach_button, 2)
            hero_cta_row.addWidget(self.project_home_player2_button, 2)
            hero_cta_row.addWidget(self.home_quick_chat_button, 1)
            hero_cta_row.addWidget(self.home_quick_hud_button, 1)
            hero_layout.addLayout(hero_cta_row)
            home.addWidget(hero_card)

            # Zone 2: Core Workbenches & Environment (2x2 Feature Grid)
            workspace_section = QLabel("工作台与运行环境", home_frame)
            workspace_section.setObjectName("HomeSectionLabel")
            home.addWidget(workspace_section)

            workspace_grid = QGridLayout()
            workspace_grid.setHorizontalSpacing(10)
            workspace_grid.setVerticalSpacing(10)
            self.project_home_training_button = _style_button(QPushButton("训练与模型", home_frame), "feature")
            self.project_home_gameplay_button = _style_button(QPushButton("实机试跑与动作教学", home_frame), "feature")
            self.runtime_resources_button = _style_button(QPushButton("运行环境与资源绑定…", home_frame), "feature")
            self.runtime_resources_button.setObjectName("OpenRuntimeResources")
            self.project_home_task_plan_button = _style_button(QPushButton("跨运行任务计划…", home_frame), "feature")
            self.project_home_task_plan_button.setObjectName("OpenProjectTaskPlans")
            self.project_agenda_button = _style_button(QPushButton("任务议程与授权推进…", home_frame), "feature")
            self.project_agenda_button.setObjectName("OpenProjectTaskAgenda")
            self.project_home_task_plan_button.setToolTip(
                "管理项目里程碑、子任务与完成条件。蓝图内部的目标、动作与路由在 Blueprint Studio 编辑。"
            )
            self.project_home_training_button.setToolTip(
                "打开当前项目的数据集与回放，准备训练快照、审核和部署模型。"
            )
            self.project_home_gameplay_button.setToolTip(
                "使用当前项目绑定窗口、录制画面或冻结标定，预检后再试跑。"
            )
            for tile in (
                self.project_home_training_button,
                self.project_home_gameplay_button,
                self.runtime_resources_button,
                self.project_home_task_plan_button,
            ):
                tile.setMinimumHeight(44)
            workspace_grid.addWidget(self.project_home_training_button, 0, 0)
            workspace_grid.addWidget(self.project_home_gameplay_button, 0, 1)
            workspace_grid.addWidget(self.runtime_resources_button, 1, 0)
            workspace_grid.addWidget(self.project_home_task_plan_button, 1, 1)
            workspace_grid.addWidget(self.project_agenda_button, 2, 0, 1, 2)
            home.addLayout(workspace_grid)

            # Zone 3: Slim Project Switcher & Maintenance Bar
            recent_card = QFrame(home_frame)
            recent_card.setObjectName("KoyoriHomeSubCard")
            recent_layout = QVBoxLayout(recent_card)
            recent_layout.setContentsMargins(14, 12, 14, 12)
            recent_layout.setSpacing(10)

            recent_header_row = QHBoxLayout()
            recent_section = QLabel("项目切换与管理", recent_card)
            recent_section.setObjectName("HomeSectionLabel")
            recent_header_row.addWidget(recent_section)
            recent_header_row.addStretch(1)
            self.project_home_quick_button = _style_button(QPushButton("无项目 · 快速体验", home_frame), "ghost")
            self.project_home_quick_button.setObjectName("KoyoriHomeProjectless")
            self.project_home_quick_button.setToolTip(
                "保留当前 Resident 窗口授权，独立观察与回放；保存项目资源时再显式选择 Project。"
            )
            recent_header_row.addWidget(self.project_home_quick_button)
            recent_layout.addLayout(recent_header_row)

            picker_row = QHBoxLayout()
            picker_row.setSpacing(8)
            self.project_home_recent = QComboBox(home_frame)
            self.project_home_recent.setMinimumWidth(280)
            self.project_home_recent.setToolTip(
                "主动选择会尝试打开项目；运行中或有编辑窗口未关闭时不会切换。这里只保存本机最近记录。"
            )
            self.project_home_continue_button = _style_button(QPushButton("继续上次项目", home_frame))
            self.project_home_continue_button.hide()
            self.project_home_open_recent_button = _style_button(QPushButton("切换项目", home_frame))
            self.project_home_new_button = _style_button(QPushButton("新建项目…", home_frame))
            self.project_home_open_button = _style_button(QPushButton("打开项目…", home_frame))
            self.project_home_import_button = _style_button(QPushButton("导入现有项目…", home_frame))
            self.project_home_import_button.hide()
            self.project_home_import_button.setToolTip(
                "当前阶段只登记/打开一个已有 koyori.project.json；不会复制、解包或重写资产。完整打包/导入留给 PJF11。"
            )
            picker_row.addWidget(self.project_home_recent, 4)
            picker_row.addWidget(self.project_home_open_recent_button)
            picker_row.addWidget(self.project_home_new_button)
            picker_row.addWidget(self.project_home_open_button)
            recent_layout.addLayout(picker_row)

            self.project_home_selection_status = QLabel(home_frame)
            self.project_home_selection_status.setObjectName("HomeMuted")
            self.project_home_selection_status.setWordWrap(True)
            self.project_home_selection_status.setToolTip(
                "切换项目只更新 Home 选择，不会自动绑定窗口、切换观察来源或恢复输入许可；进入工作台后仍须核对。"
            )
            recent_layout.addWidget(self.project_home_selection_status)

            # Zone 4: Quiet Maintenance Utility Strip
            maint_row = QHBoxLayout()
            maint_row.setSpacing(8)
            self.project_home_folder_button = _style_button(QPushButton("打开所在文件夹", home_frame), "ghost")
            self.project_home_recover_recent_button = _style_button(QPushButton("修复项目位置…", home_frame), "ghost")
            self.project_home_health_button = _style_button(QPushButton("检查 / 修复 Project…", home_frame), "ghost")
            self.project_home_blueprint_button = _style_button(QPushButton("项目蓝图…", home_frame), "ghost")
            self.project_home_blueprint_button.hide()
            self.project_home_remove_button = _style_button(QPushButton("从最近列表移除", home_frame), "danger")
            self.project_home_recover_recent_button.setToolTip(
                "当最近项目整体搬家后，选择同一个 Project 的新 koyori.project.json；必须匹配原 project_id。"
            )
            self.project_home_health_button.setToolTip(
                "查看当前 Project 已选素材的 RESOLVED / MISSING / DRIFTED / AMBIGUOUS 状态；外部素材可显式验证后一次 Relink。"
            )
            maint_row.addWidget(self.project_home_folder_button)
            maint_row.addWidget(self.project_home_recover_recent_button)
            maint_row.addWidget(self.project_home_health_button)
            maint_row.addStretch(1)
            maint_row.addWidget(self.project_home_remove_button)
            recent_layout.addLayout(maint_row)
            home.addWidget(recent_card)

            if startup_project_error:
                self.project_home_path.setText(
                    "上次项目暂时不可用：" + startup_project_error
                )

            root.addWidget(home_frame)

            status_frame = QFrame(central)
            status_frame.setObjectName("KoyoriStatusCard")
            status_frame.setStyleSheet(
                "QFrame#KoyoriStatusCard { background: #121823; border: 1px solid #243146; border-radius: 16px; }"
                "QLabel#StatusHeader { color: #f472b6; font-weight: 700; font-size: 9.5pt; }"
                "QLabel#Key { color: #7f93ae; } QLabel#Value { color: #edf4fc; font-weight: 600; }"
            )
            grid = QGridLayout(status_frame)
            grid.setContentsMargins(20, 16, 20, 16)
            grid.setHorizontalSpacing(18)
            grid.setVerticalSpacing(8)
            status_header = QLabel("Resident 运行态指标", status_frame)
            status_header.setObjectName("StatusHeader")
            grid.addWidget(status_header, 0, 0, 1, 4)
            labels = [
                ("常驻服务", "resident"),
                ("进程 PID", "pid"),
                ("运行时长", "uptime"),
                ("感知状态", "observation"),
                ("学习状态", "learning"),
                ("学习会话", "session"),
                ("目标窗口句柄", "target"),
                ("最近错误", "error"),
            ]
            self.values: dict[str, QLabel] = {}
            for idx, (key, ident) in enumerate(labels):
                row = 1 + (idx // 2)
                col_base = (idx % 2) * 2
                key_label = QLabel(key, status_frame)
                key_label.setObjectName("Key")
                value = QLabel("—", status_frame)
                value.setObjectName("Value")
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                value.setWordWrap(True)
                grid.addWidget(key_label, row, col_base)
                grid.addWidget(value, row, col_base + 1)
                self.values[ident] = value
            grid.setColumnStretch(1, 1)
            grid.setColumnStretch(3, 1)
            root.addWidget(status_frame)

            system_tools_frame = QFrame(scroll_content)
            system_tools_frame.setObjectName("KoyoriHomeSystemToolsCard")
            system_tools_frame.setStyleSheet(
                "QFrame#KoyoriHomeSystemToolsCard { background: #121823; border: 1px solid #243146; border-radius: 16px; }"
                "QLabel#SystemToolsTitle { color: #f8fafc; font-weight: 800; font-size: 11.5pt; }"
            )
            system_tools = QGridLayout(system_tools_frame)
            system_tools.setContentsMargins(20, 18, 20, 18)
            system_tools.setSpacing(10)
            system_tools_title = QLabel("系统工具与全局运维", system_tools_frame)
            system_tools_title.setObjectName("SystemToolsTitle")
            system_tools.addWidget(system_tools_title, 0, 0, 1, 2)
            for index, (label, name, tooltip, callback) in enumerate((
                ("MCP 服务器与工具管理…", "KoyoriHomeMcpRegistryButton", "配置外部 MCP 服务器连接与工具权限。", self.open_mcp_registry_dialog),
                ("运行日志存储与优化…", "KoyoriHomeRunStorageButton", "查看或修改运行记录目录并压缩历史日志空间。", self.open_run_storage_dialog),
                ("环境检测…", "KoyoriHomeEnvCheckButton", "检查 Python、图形捕获、输入后端及模型环境状态。", self.check_environment),
                ("桌面操作代理 (Computer Use)…", "KoyoriHomeComputerUseButton", "打开独立受控桌面操作代理窗口（每步操作需人工确认）。",
                 lambda: self._launch_surface("Computer Use", controller.launch_computer_use)),
            )):
                button = _style_button(QPushButton(label, system_tools_frame), "feature")
                button.setObjectName(name)
                button.setToolTip(tooltip)
                button.clicked.connect(callback)
                system_tools.addWidget(button, 1 + index // 2, index % 2)
            self.external_grant_status = QLabel("外部 Computer Use · 未授权", system_tools_frame)
            self.external_grant_status.setObjectName("KoyoriHomeExternalGrantStatus")
            self.external_grant_status.setWordWrap(True)
            system_tools.addWidget(self.external_grant_status, 3, 0, 1, 2)
            external_grant_button = _style_button(QPushButton("外部接管授权…", system_tools_frame), "feature")
            external_grant_button.setObjectName("KoyoriHomeExternalGrantButton")
            external_grant_button.setToolTip("为外部 MCP 客户端配置有界、可随时撤销的桌面接管授权。")
            external_grant_button.clicked.connect(self.open_external_computer_use_grant)
            system_tools.addWidget(external_grant_button, 4, 0)
            self.external_grant_revoke = _style_button(QPushButton("一键撤销授权", system_tools_frame), "feature")
            self.external_grant_revoke.setObjectName("KoyoriHomeExternalGrantRevokeButton")
            self.external_grant_revoke.setToolTip("立即撤销当前生效的外部接管授权。")
            self.external_grant_revoke.setEnabled(False)
            self.external_grant_revoke.clicked.connect(self.revoke_external_computer_use)
            system_tools.addWidget(self.external_grant_revoke, 4, 1)
            self._proposal_store = BlueprintPatchProposalStore(controller.state_dir)
            self._proposal_stamp = None
            self.proposal_review_button = _style_button(QPushButton("待审蓝图与补丁（0）…", system_tools_frame), "feature")
            self.proposal_review_button.setObjectName("KoyoriHomeBlueprintProposalsButton")
            self.proposal_review_button.setToolTip("审阅外部大脑或自动流程提交的新蓝图与补丁提案，确认后才会保存。")
            self.proposal_review_button.clicked.connect(self.open_blueprint_proposals)
            system_tools.addWidget(self.proposal_review_button, 5, 0)
            capability_library_button = _style_button(QPushButton("能力库管理…", system_tools_frame), "feature")
            capability_library_button.setObjectName("KoyoriHomeCapabilityLibraryButton")
            capability_library_button.setToolTip("查看、启停或管理已审核入库的全部已学能力。")
            capability_library_button.clicked.connect(self.open_capability_library)
            system_tools.addWidget(capability_library_button, 5, 1)
            run_history_button = _style_button(QPushButton("运行记录与实时控制…", system_tools_frame), "feature")
            run_history_button.setObjectName("KoyoriHomeRunHistoryButton")
            run_history_button.setToolTip("查看所有运行历史、效果回执，并实时控制运行中的任务。")
            run_history_button.clicked.connect(self.open_run_history)
            system_tools.addWidget(run_history_button, 6, 0, 1, 2)
            system_tools.setColumnStretch(0, 1)
            system_tools.setColumnStretch(1, 1)
            root.addWidget(system_tools_frame)

            target_frame = QFrame(central)
            target_frame.setObjectName("KoyoriWindowTargetCard")
            target_frame.setStyleSheet(
                "QFrame#KoyoriWindowTargetCard { background: #121823; border: 1px solid #243146; border-radius: 16px; }"
                "QLabel#TargetHeader { color: #f8fafc; font-weight: 800; font-size: 11.5pt; }"
                "QLabel#TargetKey { color: #7f93ae; } QLabel#TargetValue { color: #e8f0fa; font-weight: 600; }"
            )
            target_layout = QGridLayout(target_frame)
            target_layout.setContentsMargins(20, 18, 20, 18)
            target_layout.setHorizontalSpacing(14)
            target_layout.setVerticalSpacing(9)
            target_header = QLabel("Product Window Target · 产品级窗口绑定", target_frame)
            target_header.setObjectName("TargetHeader")
            target_layout.addWidget(target_header, 0, 0, 1, 2)

            target_rows = [
                ("绑定状态", "status"),
                ("当前窗口", "window"),
                ("观察来源", "observation_source"),
                ("捕获后端", "observation_backend"),
                ("观察模式", "observation_mode"),
                ("来源 / 目标状态", "observation_status"),
                ("配置档案", "profile"),
                ("所属应用", "application"),
                ("运行时句柄 (Runtime HWND)", "hwnd"),
                ("绑定代数 (Generations)", "generations"),
                ("最近重绑 (Last Rebind)", "rebind"),
            ]
            self.window_target_values: dict[str, QLabel] = {}
            for row, (key, ident) in enumerate(target_rows, start=1):
                key_label = QLabel(key, target_frame)
                key_label.setObjectName("TargetKey")
                value = QLabel("—", target_frame)
                value.setObjectName("TargetValue")
                value.setWordWrap(True)
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                target_layout.addWidget(key_label, row, 0)
                target_layout.addWidget(value, row, 1, 1, 3)
                self.window_target_values[ident] = value

            action_row = len(target_rows) + 1
            self.bind_product_window_button = _style_button(QPushButton("绑定目标窗口…", target_frame), "primary")
            self.bind_product_window_button.setToolTip("从当前运行中的桌面窗口里选择要绑定的目标应用（仅绑定，不自动截图或按键）。")
            self.configure_observation_source_button = _style_button(QPushButton("切换捕获后端（WGC / MSS）…", target_frame))
            self.configure_observation_source_button.setToolTip("在 WGC 窗口级捕获与 MSS 屏幕区域捕获之间切换观察来源。")
            self.reresolve_product_window_button = _style_button(QPushButton("重新解析窗口", target_frame))
            self.reresolve_product_window_button.setToolTip("游戏重启或窗口句柄变更后，按已保存匹配规则重新定位目标窗口。")
            self.unbind_product_window_button = _style_button(QPushButton("解除绑定", target_frame), "danger")
            self.unbind_product_window_button.setToolTip("清空当前目标窗口绑定关系。")
            self.refresh_observation_source_button = _style_button(QPushButton("刷新观察来源", target_frame), "ghost")
            self.refresh_observation_source_button.setToolTip("从 Resident 重新读取当前窗口捕获后端与观察来源状态。")
            self.show_product_window_status_button = _style_button(QPushButton("查看窗口状态详情", target_frame), "ghost")
            self.show_product_window_status_button.setToolTip("弹窗查看当前绑定窗口的详细句柄、代次和观察来源诊断。")
            for column, button in enumerate((
                self.bind_product_window_button,
                self.configure_observation_source_button,
                self.reresolve_product_window_button,
                self.unbind_product_window_button,
            )):
                button.setMinimumHeight(36)
                target_layout.addWidget(button, action_row, column)
            self.refresh_observation_source_button.setMinimumHeight(34)
            self.show_product_window_status_button.setMinimumHeight(34)
            target_layout.addWidget(self.refresh_observation_source_button, action_row + 1, 0, 1, 2)
            target_layout.addWidget(self.show_product_window_status_button, action_row + 1, 2, 1, 2)
            target_note = QLabel(
                "绑定和来源配置不授权截图。返回 Conversation 点击‘查看当前绑定窗口’，预览并确认后才获取新帧；真实输入仍需独立授权。",
                target_frame,
            )
            target_note.setObjectName("TargetKey")
            target_note.setWordWrap(True)
            target_layout.addWidget(target_note, action_row + 2, 0, 1, 4)
            root.addWidget(target_frame)

            self._window_service = WindowService()
            self._last_window_target_snapshot: dict[str, Any] = {}

            # Manual Learning and Ambient Learning are mutually exclusive product modes.
            # Keep both real product surfaces, but do not stack both large control cards
            # vertically in the compact Desktop Shell.  Tabs reduce visual density without
            # moving any learning authority into the shell.
            self.learning_mode_tabs = QTabWidget(central)
            self.learning_mode_tabs.setObjectName("KoyoriLearningModeTabs")
            self.learning_mode_tabs.setDocumentMode(True)
            self.learning_mode_tabs.setMovable(False)
            self.learning_mode_tabs.setStyleSheet(
                "QTabWidget#KoyoriLearningModeTabs::pane { border: 0; background: transparent; margin-top: 8px; }"
                "QTabWidget#KoyoriLearningModeTabs QTabBar::tab { background: #131a26; color: #8fa3bd; "
                "border: 1px solid #233045; border-radius: 8px; padding: 7px 16px; margin-right: 6px; font-weight: 600; }"
                "QTabWidget#KoyoriLearningModeTabs QTabBar::tab:selected { background: #221a28; color: #fbcfe8; border-color: #83385d; }"
                "QTabWidget#KoyoriLearningModeTabs QTabBar::tab:hover { color: #ffffff; border-color: #445a7a; }"
            )

            learning_frame = QFrame(self.learning_mode_tabs)
            learning_frame.setObjectName("KoyoriManualLearningCard")
            learning_frame.setStyleSheet(
                "QFrame#KoyoriManualLearningCard { background: #121823; border: 1px solid #243146; border-radius: 16px; }"
                "QLabel#LearningHeader { color: #f8fafc; font-weight: 700; font-size: 11pt; }"
                "QLabel#LearningMuted { color: #8598b2; }"
            )
            learning = QGridLayout(learning_frame)
            learning.setContentsMargins(20, 18, 20, 18)
            learning.setSpacing(10)
            learning_header = QLabel("Manual Learning · 功能测试", learning_frame)
            learning_header.setObjectName("LearningHeader")
            learning.addWidget(learning_header, 0, 0, 1, 3)

            self.learning_state_value = QLabel("未开始 · 当前没有手动学习 session", learning_frame)
            self.learning_state_value.setObjectName("LearningHeader")
            self.learning_state_value.setWordWrap(True)
            learning.addWidget(self.learning_state_value, 1, 0, 1, 3)

            self.learning_detail_value = QLabel("先选择目标，再点击开始手动学习。", learning_frame)
            self.learning_detail_value.setObjectName("LearningMuted")
            self.learning_detail_value.setWordWrap(True)
            self.learning_detail_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            learning.addWidget(self.learning_detail_value, 2, 0, 1, 3)

            self.target_value = QLabel("先切到要教学的窗口，再回到这里读取最近外部目标。", learning_frame)
            self.target_value.setObjectName("LearningMuted")
            self.target_value.setWordWrap(True)
            self.target_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            learning.addWidget(self.target_value, 3, 0, 1, 3)

            self.refresh_target_button = _style_button(QPushButton("读取最近前台目标", learning_frame))
            self.intent_edit = QLineEdit(learning_frame)
            self.intent_edit.setPlaceholderText("演示意图（产品学习必填，例如 open_panel）")
            self.begin_learning_button = _style_button(QPushButton("开始手动学习", learning_frame), "primary")
            self.cancel_learning_button = _style_button(QPushButton("取消 / 清理当前学习", learning_frame), "danger")
            self.refresh_target_button.setMinimumHeight(36)
            self.begin_learning_button.setMinimumHeight(36)
            self.cancel_learning_button.setMinimumHeight(36)
            learning.addWidget(self.refresh_target_button, 4, 0)
            learning.addWidget(self.intent_edit, 4, 1)
            learning.addWidget(self.begin_learning_button, 4, 2)
            learning.addWidget(self.cancel_learning_button, 5, 0, 1, 3)

            self.hotkey_value = QLabel(f"完成并提交：{MANUAL_LEARNING_COMPLETE_HOTKEY} · 正在注册…", learning_frame)
            self.hotkey_value.setObjectName("LearningMuted")
            self.hotkey_value.setWordWrap(True)
            learning.addWidget(self.hotkey_value, 6, 0, 1, 3)
            instruction = QLabel(
                "流程：选目标 → 开始学习 → 切回目标完成演示 → 保持目标前台并按完成热键。"
                "不要切回本窗口点击“完成”；热键会在不改变前台的情况下让 Resident 按正常 LS1/LS2/HD2 边界提交。",
                learning_frame,
            )
            instruction.setObjectName("LearningMuted")
            instruction.setWordWrap(True)
            learning.addWidget(instruction, 7, 0, 1, 3)
            self.learning_mode_tabs.addTab(learning_frame, "手动学习")

            ambient_frame = QFrame(self.learning_mode_tabs)
            ambient_frame.setObjectName("KoyoriAmbientLearningCard")
            ambient_frame.setStyleSheet(
                "QFrame#KoyoriAmbientLearningCard { background: #121b1f; border: 1px solid #243b42; border-radius: 16px; }"
                "QLabel#AmbientLearningHeader { color: #e8fbf6; font-weight: 700; font-size: 11pt; }"
                "QLabel#AmbientLearningMuted { color: #83a19a; }"
            )
            ambient = QGridLayout(ambient_frame)
            ambient.setContentsMargins(20, 18, 20, 18)
            ambient.setSpacing(10)
            ambient_header = QLabel("Ambient Learning · 只读自动环境观察", ambient_frame)
            ambient_header.setObjectName("AmbientLearningHeader")
            ambient.addWidget(ambient_header, 0, 0, 1, 3)

            self.ambient_state_value = QLabel("未开始 · 当前没有只读自动环境观察 session", ambient_frame)
            self.ambient_state_value.setObjectName("AmbientLearningHeader")
            self.ambient_state_value.setWordWrap(True)
            ambient.addWidget(self.ambient_state_value, 1, 0, 1, 3)

            self.ambient_detail_value = QLabel(
                "配置明确的进程 allowlist 与空闲阈值后开始；不满足条件时保持 ARMED_PAUSED。", ambient_frame
            )
            self.ambient_detail_value.setObjectName("AmbientLearningMuted")
            self.ambient_detail_value.setWordWrap(True)
            self.ambient_detail_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            ambient.addWidget(self.ambient_detail_value, 2, 0, 1, 3)

            ambient.addWidget(QLabel("允许进程", ambient_frame), 3, 0)
            self.ambient_allow_edit = QLineEdit(ambient_frame)
            self.ambient_allow_edit.setPlaceholderText("必填；逗号分隔，例如 game.exe")
            ambient.addWidget(self.ambient_allow_edit, 3, 1, 1, 2)

            ambient.addWidget(QLabel("空闲阈值（秒）", ambient_frame), 4, 0)
            self.ambient_idle_seconds_edit = QLineEdit("600", ambient_frame)
            self.ambient_idle_seconds_edit.setPlaceholderText("60～86400；默认 600")
            ambient.addWidget(self.ambient_idle_seconds_edit, 4, 1, 1, 2)

            ambient.addWidget(QLabel("排除进程", ambient_frame), 5, 0)
            self.ambient_exclude_edit = QLineEdit(ambient_frame)
            self.ambient_exclude_edit.setPlaceholderText("可选；逗号分隔")
            ambient.addWidget(self.ambient_exclude_edit, 5, 1, 1, 2)

            ambient.addWidget(QLabel("排除 scope tags", ambient_frame), 6, 0)
            self.ambient_exclude_tags_edit = QLineEdit(ambient_frame)
            self.ambient_exclude_tags_edit.setPlaceholderText("可选；逗号分隔")
            ambient.addWidget(self.ambient_exclude_tags_edit, 6, 1, 1, 2)

            self.begin_ambient_button = _style_button(QPushButton("开始只读自动观察", ambient_frame), "primary")
            self.stop_ambient_button = _style_button(QPushButton("停止自动观察", ambient_frame), "danger")
            self.open_ambient_review_button = _style_button(QPushButton("打开学习审核中心", ambient_frame))
            self.begin_ambient_button.setMinimumHeight(36)
            self.stop_ambient_button.setMinimumHeight(36)
            self.open_ambient_review_button.setMinimumHeight(36)
            ambient.addWidget(self.begin_ambient_button, 7, 0)
            ambient.addWidget(self.stop_ambient_button, 7, 1)
            ambient.addWidget(self.open_ambient_review_button, 7, 2)

            ambient_note = QLabel(
                "Ambient Learning 只接收 Resident 已有只读视觉证据：不会启动应用、不会发输入、不会调用 Runner，也不会自动准入。"
                "稳定 recurrence 只会进入现有统一 Grounding Review，且来源继续标记为 autonomous_ambient。",
                ambient_frame,
            )
            ambient_note.setObjectName("AmbientLearningMuted")
            ambient_note.setWordWrap(True)
            ambient.addWidget(ambient_note, 8, 0, 1, 3)
            self.learning_mode_tabs.addTab(ambient_frame, "自动环境观察")
            self.learning_mode_tabs.setCurrentIndex(0)

            actions_frame = QFrame(central)
            actions_frame.setObjectName("KoyoriActionsCard")
            actions_frame.setStyleSheet(
                "QFrame#KoyoriActionsCard { background: #121823; border: 1px solid #243146; border-radius: 16px; }"
                "QLabel#ActionsTitle { color: #f472b6; font-weight: 700; font-size: 9.5pt; }"
            )
            actions = QGridLayout(actions_frame)
            actions.setContentsMargins(20, 18, 20, 18)
            actions.setSpacing(10)
            actions_title = QLabel("Resident 进程与安全控制", actions_frame)
            actions_title.setObjectName("ActionsTitle")
            actions.addWidget(actions_title, 0, 0, 1, 3)

            self.start_button = _style_button(QPushButton("启动 Resident", actions_frame), "primary")
            self.start_button.setToolTip("启动常驻后台控制进程（Resident），供所有工作台与对话窗共用。")
            self.restart_button = _style_button(QPushButton("重启 Resident", actions_frame))
            self.restart_button.setToolTip("重启常驻后台进程以重新加载配置或清理会话状态。")
            self.stop_button = _style_button(QPushButton("停止 Resident", actions_frame), "danger")
            self.stop_button.setToolTip("安全停止常驻后台进程并确认释放所有输入。")
            self.blueprint_button = _style_button(QPushButton("蓝图工作台", actions_frame), "feature")
            self.blueprint_button.setToolTip("打开蓝图编辑器（Blueprint Studio），编排、校验和运行蓝图。")
            self.chat_button = _style_button(QPushButton("对话", actions_frame), "feature")
            self.chat_button.setToolTip("打开 コヨリ 常驻对话窗口。")
            self.hud_button = _style_button(QPushButton("状态浮窗", actions_frame), "feature")
            self.hud_button.setToolTip("打开紧凑悬浮状态 HUD。")
            self.grounding_button = _style_button(QPushButton("人工示教 · 审核与能力入库", actions_frame), "ghost")
            self.grounding_button.setToolTip("查看学习进度、确认动作含义、审核草稿，实跑验证后决定是否入库。")
            self.gameplay_trial_button = _style_button(QPushButton("实机试跑 · 动作教学与验证", actions_frame), "ghost")
            self.gameplay_trial_button.setToolTip("绑定窗口，录制或冻结标定画面，选择输入方式并预检试跑。")
            self.practice_button = _style_button(QPushButton("自主练习控制中心 · 许可与策略回放", actions_frame), "ghost")
            self.practice_button.setToolTip("管理练习许可、查看自主练习和学习反馈。")
            self.training_models_button = _style_button(QPushButton("训练与模型 · 数据、审核与部署", actions_frame), "ghost")
            self.training_models_button.setToolTip("管理数据集与回放，准备训练快照、审核模型并在项目中单次验证。")
            self.refresh_button = _style_button(QPushButton("刷新状态", actions_frame), "ghost")
            self.refresh_button.setToolTip("立即从 Resident 重新拉取当前运行与窗口状态。")
            self.body_status_button = _style_button(QPushButton("身体状态…", actions_frame), "ghost")
            self.body_status_button.setToolTip("查看当前感知、输入、模型与任务能力的整体健康自检。")
            self.recover_safety_button = _style_button(QPushButton("安全恢复（确认释放）…", actions_frame), "danger")
            self.recover_safety_button.setToolTip("当发生未确认释键或安全隔离时，经人工确认后恢复系统。")
            self.recover_safety_button.setObjectName("DesktopShellRecoverSafetyButton")
            self.recover_safety_button.setEnabled(False)
            for button in (
                self.start_button,
                self.restart_button,
                self.stop_button,
                self.blueprint_button,
                self.chat_button,
                self.hud_button,
                self.grounding_button,
                self.gameplay_trial_button,
                self.practice_button,
                self.training_models_button,
                self.refresh_button,
                self.body_status_button,
                self.recover_safety_button,
            ):
                button.setMinimumHeight(36)
            for duplicate_button in (
                self.blueprint_button,
                self.chat_button,
                self.hud_button,
                self.gameplay_trial_button,
                self.training_models_button,
            ):
                duplicate_button.hide()
            actions.addWidget(self.start_button, 1, 0)
            actions.addWidget(self.restart_button, 1, 1)
            actions.addWidget(self.stop_button, 1, 2)
            actions.addWidget(self.refresh_button, 2, 0)
            actions.addWidget(self.body_status_button, 2, 1)
            actions.addWidget(self.recover_safety_button, 2, 2)
            actions.addWidget(self.grounding_button, 3, 0, 1, 3)
            actions.addWidget(self.practice_button, 4, 0, 1, 3)
            root.addWidget(actions_frame)

            self.experimental_tools_toggle = _style_button(
                QPushButton("▸ 展开实验性学习与高级工具（手动演示 / 自动观察 / 学习审核 / 自主练习）", central),
                "ghost",
            )
            self.experimental_tools_toggle.setObjectName("KoyoriExperimentalToolsToggle")
            self.experimental_tools_toggle.setCheckable(True)
            self.experimental_tools_toggle.setChecked(False)
            self.experimental_tools_toggle.setMinimumHeight(36)
            root.addWidget(self.experimental_tools_toggle)

            advanced_header = QLabel(
                "Advanced / Developer Tools · 直接工作台与 Resident 控制",
                central,
            )
            advanced_header.setStyleSheet(
                "color: #8b9db6; font-weight: 700; font-size: 9pt; padding-top: 2px;"
            )
            advanced_header.setToolTip(
                "收拢历史演示录制、自动环境观察、学习审核与自主练习控制中心。正常用户优先从项目主页进入。"
            )
            root.addWidget(advanced_header)
            root.addWidget(self.learning_mode_tabs)

            note = QLabel(
                "Project Home 只负责选择/继续用户 Project，并把同一份 Project Context 交给已有工作台。"
                "Advanced / Developer Tools 继续保留原直接入口。这个 Shell 不编译 Blueprint、不构造 RuntimePlan、"
                "不调用 Runner，也不拥有 Capture/Input/Registry/Model 权限。",
                central,
            )
            note.setWordWrap(True)
            note.setStyleSheet("color: #64748b; font-size: 8.5pt; padding: 4px 2px;")
            root.addWidget(note)
            self.companion_host = KoyoriCompanionHost(
                parent=self, visual_fetcher=lambda: controller.visual_current(refresh_observation=True),
                visual_state_dir=controller.state_dir,
                capability_submit=controller.submit_saved_blueprint, capability_run_snapshot=controller.run_snapshot,
                task_context_provider=lambda: read_companion_task_context(
                    controller, registry=self.companion_host.panel.capability_registry, proposals=self._proposal_store,
                ),
                proposal_store=self._proposal_store,
                draft_target_dir=self._companion_draft_target_dir,
                open_blueprint_studio=lambda path: self._launch_surface(
                    "Blueprint Studio", lambda: controller.launch_blueprint_studio(path),
                ),
                review_run_for_library=self._open_companion_run_skill_review,
                proposals_changed=self.refresh_blueprint_proposals,
            )
            self.companion_host.panel.plan_review_requested.connect(self._queue_capability_plan)
            self.companion_host.panel.agenda_requested.connect(self.open_project_task_agenda)
            self.companion_host.panel.configure_project_plans(controller.state_dir,
                lambda: project_home.load().active_project_id, self._review_companion_plan, self._save_companion_plan)
            self.pinned_capabilities = PinnedCapabilityShortcuts(
                self.companion_host.panel.capability_registry,
                lambda: self.companion_host.service.settings, controller.submit_saved_blueprint, home_frame,
            )
            self.pinned_capabilities.status_changed.connect(self.companion_host.panel.show_capability_status)
            home.insertWidget(1, self.pinned_capabilities)
            companion_frame = QFrame(scroll_content)
            companion_frame.setObjectName("KoyoriHomeCompanionCard")
            companion_frame.setStyleSheet(
                "QFrame#KoyoriHomeCompanionCard { background: #121823; border: 1px solid #243146; border-radius: 16px; }"
            )
            companion_layout = QVBoxLayout(companion_frame)
            companion_layout.setContentsMargins(14, 14, 14, 14)
            self.companion_host.panel.setMinimumHeight(550)
            companion_layout.addWidget(self.companion_host.panel)
            root.addWidget(companion_frame, 1)
            root.addStretch()

            self._home_section_widgets: dict[str, tuple[QWidget, ...]] = {
                "home": (home_frame,),
                "companion": (companion_frame,),
                "target": (target_frame,),
                "system": (status_frame, system_tools_frame, actions_frame, self.experimental_tools_toggle),
            }
            self._experimental_drawer_widgets: tuple[QWidget, ...] = (
                advanced_header,
                self.learning_mode_tabs,
                self.grounding_button,
                self.practice_button,
                note,
            )
            for key, nav_btn in self.home_nav_buttons.items():
                nav_btn.clicked.connect(lambda _checked=False, k=key: self.select_home_section(k))
            self.experimental_tools_toggle.toggled.connect(self._set_experimental_tools_expanded)
            self.header_workbench_button.clicked.connect(self.blueprint_button.click)
            self.home_primary_workbench_button.clicked.connect(self.blueprint_button.click)
            self.home_quick_chat_button.clicked.connect(self.chat_button.click)
            self.home_quick_hud_button.clicked.connect(self.hud_button.click)
            self.select_home_section("home")

            self.project_home_continue_button.clicked.connect(self.continue_home_project)
            self.project_home_open_recent_button.clicked.connect(self.open_recent_home_project)
            self.project_home_recent.activated.connect(lambda _index: self.open_recent_home_project())
            self.project_home_recent.currentIndexChanged.connect(self._update_recent_selection_status)
            self.project_home_folder_button.clicked.connect(self.open_recent_project_folder)
            self.project_home_remove_button.clicked.connect(self.remove_recent_home_project)
            self.project_home_new_button.clicked.connect(self.create_home_project)
            self.project_home_quick_button.clicked.connect(self.enter_projectless_home)
            self.project_home_open_button.clicked.connect(self.open_home_project)
            self.project_home_import_button.clicked.connect(self.import_home_project)
            self.project_home_training_button.clicked.connect(self.open_training_models_control_center)
            self.project_home_gameplay_button.clicked.connect(self.open_gameplay_trial_workbench)
            self.project_home_recover_recent_button.clicked.connect(
                lambda: self.recover_recent_home_project_location()
            )
            self.project_home_health_button.clicked.connect(
                lambda: self.open_project_recovery_dialog()
            )
            self.project_home_teach_button.clicked.connect(self.open_task_guide_dialog)
            self.project_home_blueprint_button.setText("仅 Project 蓝图关联…")
            self.project_home_blueprint_button.setToolTip("仅修改 Project；不读取或应用 Resident。完整管理请使用运行环境与资源绑定。")
            self.project_home_blueprint_button.clicked.connect(lambda: self._advanced_project_blueprint_dialog())
            self.runtime_resources_button.clicked.connect(lambda: self.open_runtime_resources_dialog())
            self.project_home_task_plan_button.clicked.connect(self.open_project_task_plans)
            self.project_agenda_button.clicked.connect(self.open_project_task_agenda)
            self.project_home_player2_button.clicked.connect(self.prepare_player2_from_project)

            self.start_button.clicked.connect(lambda: self._run_action("启动 Resident", controller.ensure_resident_running))
            self.restart_button.clicked.connect(lambda: self._run_action("重启 Resident", controller.restart_resident))
            self.stop_button.clicked.connect(lambda: self._run_action("停止 Resident", controller.stop_resident))
            self.blueprint_button.clicked.connect(lambda: self._launch_surface("Blueprint Studio", controller.launch_blueprint_studio))
            self.chat_button.clicked.connect(lambda: self._launch_surface("对话", controller.launch_conversation))
            self.hud_button.clicked.connect(lambda: self._launch_surface("状态 HUD", controller.launch_status_hud))
            self.grounding_button.clicked.connect(self.open_learning_control_center)
            self.gameplay_trial_button.clicked.connect(self.open_gameplay_trial_workbench)
            self.practice_button.clicked.connect(self.open_practice_control_center)
            self.training_models_button.clicked.connect(self.open_training_models_control_center)
            self._status_reader = SingleFlightRead(self)
            self._status_reader.ready.connect(self._apply_status_bundle)
            self._status_reader.failed.connect(self._status_read_failed)
            QApplication.instance().aboutToQuit.connect(self._status_reader.close)
            self._environment_reader = SingleFlightRead(self)
            self._environment_reader.ready.connect(self._show_environment_report)
            self._environment_reader.failed.connect(self._environment_check_failed)
            QApplication.instance().aboutToQuit.connect(self._environment_reader.close)
            self.refresh_button.clicked.connect(self.refresh_status)
            self.body_status_button.clicked.connect(self.open_body_status)
            self.recover_safety_button.clicked.connect(self.open_safety_recovery_dialog)
            self.bind_product_window_button.clicked.connect(self.bind_product_window_dialog)
            self.unbind_product_window_button.clicked.connect(self.unbind_product_window_target)
            self.reresolve_product_window_button.clicked.connect(self.reresolve_product_window_target)
            self.show_product_window_status_button.clicked.connect(self.show_product_window_target_status)
            self.configure_observation_source_button.clicked.connect(self.configure_observation_source_dialog)
            self.refresh_observation_source_button.clicked.connect(
                lambda: self.refresh_observation_source(force_refresh=True, show_error=True))
            self.refresh_target_button.clicked.connect(lambda: self.refresh_external_target(show_error=True))
            self.begin_learning_button.clicked.connect(self.begin_manual_learning)
            self.cancel_learning_button.clicked.connect(self.cancel_manual_learning)
            self.begin_ambient_button.clicked.connect(self.begin_ambient_learning)
            self.stop_ambient_button.clicked.connect(self.stop_ambient_learning)
            self.open_ambient_review_button.clicked.connect(self.open_learning_control_center)
            self.refresh_project_home()

        def select_home_section(self, section: str) -> None:
            key = section if section in self._home_section_widgets else "home"
            self._current_home_section = key
            for candidate, nav_btn in self.home_nav_buttons.items():
                nav_btn.setChecked(candidate == key)
            for candidate, widgets in self._home_section_widgets.items():
                visible = candidate == key
                for widget in widgets:
                    widget.setVisible(visible)
            self._apply_experimental_drawer_visibility()
            if key == "system":
                self.refresh_external_computer_use_grant()
                self.refresh_blueprint_proposals()
            elif key == "home":
                self.pinned_capabilities.refresh()
            self.home_scroll.verticalScrollBar().setValue(0)

        def _set_experimental_tools_expanded(self, expanded: bool) -> None:
            self.experimental_tools_toggle.setText(
                "▾ 收起实验性学习与高级工具"
                if expanded
                else "▸ 展开实验性学习与高级工具（手动演示 / 自动观察 / 学习审核 / 自主练习）"
            )
            self._apply_experimental_drawer_visibility()

        def _apply_experimental_drawer_visibility(self) -> None:
            show_drawer = (
                getattr(self, "_current_home_section", "home") == "system"
                and self.experimental_tools_toggle.isChecked()
            )
            for widget in self._experimental_drawer_widgets:
                widget.setVisible(show_drawer)

        def open_body_status(self) -> None:
            from automation_studio.ui_qt.body_proprioception_dialog import BodyProprioceptionDialog
            dialog = BodyProprioceptionDialog(controller.body_proprioception, self)
            dialog.exec()

        def open_mcp_registry_dialog(self) -> None:
            from automation_studio.ui_qt.dialogs.mcp_registry_dialog import McpRegistryDialog

            dialog = McpRegistryDialog(self)
            dialog.exec()
            dialog.deleteLater()
            self.refresh_external_computer_use_grant()

        def refresh_external_computer_use_grant(self) -> None:
            now_ms = int(time.time() * 1000)
            grant, _reason = load_active_external_computer_use_grant(controller.state_dir, now_ms=now_ms)
            status = "未授权"
            if grant is not None:
                remaining = (grant.expires_at_ms - now_ms + 59_999) // 60_000
                mode = "含真实键鼠输入" if grant.confirmed_real_input else "仅观察"
                status = f"授权有效 · 剩余约 {remaining} 分钟 · {mode}"
            self.external_grant_status.setText(f"外部 Computer Use · {status}")
            self.external_grant_revoke.setEnabled(grant is not None)

        def refresh_blueprint_proposals(self) -> None:
            try:
                stamp = self._proposal_store.directory.stat().st_mtime_ns
            except FileNotFoundError:
                stamp = None
            if stamp != self._proposal_stamp:
                count = self._proposal_store.count_pending()
                self.proposal_review_button.setText(f"待审蓝图与补丁（{count}）…")
                self._proposal_stamp = stamp

        def _queue_capability_plan(self, draft):
            from automation_studio.learned_capability_composition import propose_capability_plan

            target, _ = QFileDialog.getSaveFileName(
                self, "选择待审目标 · 审阅通过后才会保存", str(controller.project_root / "plan.blueprint_v2.json"),
                "Saved Blueprint v2 (*.blueprint_v2.json)",
            )
            if not target:
                return
            panel = self.companion_host.panel
            try:
                propose_capability_plan(Path(target), draft, panel.capability_registry,
                                        self._proposal_store)
            except (OSError, ValueError) as exc:
                panel.show_capability_status(f"未送审 · {exc}")
                return
            panel.chat_input.clear()
            panel.show_capability_status("计划已送交「待审蓝图与补丁」，尚未保存或执行。")
            self.refresh_blueprint_proposals()

        def _companion_draft_target_dir(self) -> Path:
            active = getattr(self, "_active_home_project", None)
            if active is not None and getattr(active, "manifest_path", ""):
                return Path(active.manifest_path).resolve().parent / "blueprints"
            return controller.project_root / "blueprints"

        def _open_companion_run_skill_review(self, run_id: str) -> None:
            from automation_studio.ui_qt.widgets.authored_skill_review_panel import show_authored_skill_run_review

            show_authored_skill_run_review(controller, run_id, self)
            self.pinned_capabilities.refresh()

        def open_blueprint_proposals(self) -> None:
            from automation_studio.ui_qt.dialogs.home_blueprint_proposals_dialog import HomeBlueprintProposalsDialog

            dialog = HomeBlueprintProposalsDialog(self._proposal_store, controller.launch_blueprint_studio, self)
            dialog.exec()
            dialog.deleteLater()
            self.refresh_blueprint_proposals()

        def open_capability_library(self) -> None:
            from automation_studio.ui_qt.dialogs.home_capability_library_dialog import HomeCapabilityLibraryDialog

            dialog = HomeCapabilityLibraryDialog(controller, self, companion_service=self.companion_host.service)
            dialog.shortcuts_changed.connect(self.pinned_capabilities.refresh)
            dialog.exec()
            dialog.deleteLater()

        def open_navigation_exam(self) -> None:
            from automation_studio.ui_qt.dialogs.navigation_exam_dialog import NavigationExamDialog

            dialog = NavigationExamDialog(controller, self._window_service, self._proposal_store, self)
            dialog.bound.connect(self._apply_product_window_target_snapshot)
            dialog.exec()
            dialog.deleteLater()

        def open_run_history(self) -> None:
            from automation_studio.ui_qt.dialogs.home_run_history_dialog import HomeRunHistoryDialog

            dialog = HomeRunHistoryDialog(controller, self, proposal_store=self._proposal_store)
            dialog.exec()
            dialog.deleteLater()

        def open_external_computer_use_grant(self) -> None:
            from automation_studio.ui_qt.dialogs.mcp_registry_dialog import ExternalComputerUseGrantDialog

            dialog = ExternalComputerUseGrantDialog(self, state_dir=controller.state_dir)
            dialog.exec()
            dialog.deleteLater()
            self.refresh_external_computer_use_grant()

        def revoke_external_computer_use(self) -> None:
            try:
                revoke_external_computer_use_grant(controller.state_dir)
            except OSError as exc:
                QMessageBox.warning(self, "撤销外部接管授权", str(exc))
            self.refresh_external_computer_use_grant()

        def open_run_storage_dialog(self) -> None:
            from automation_studio.ui_qt.dialogs.run_storage_dialog import RunStorageDialog

            dialog = RunStorageDialog(self)
            dialog.exec()
            dialog.deleteLater()

        def check_environment(self) -> None:
            self._environment_reader.request(run_environment_check)

        def _environment_check_failed(self, error: Exception) -> None:
            QMessageBox.warning(self, "环境检测", str(error))

        def _show_environment_report(self, result: Any) -> None:
            dialog = QDialog(self)
            dialog.setObjectName("KoyoriHomeEnvironmentReport")
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.setWindowTitle("环境检测")
            dialog.resize(660, 460)
            dialog.setStyleSheet(
                "QDialog#KoyoriHomeEnvironmentReport { background: #121823; }"
                "QPlainTextEdit { background: #0b0f16; color: #e8f0fa; border: 1px solid #34455f; }"
            )
            layout = QVBoxLayout(dialog)
            report = QPlainTextEdit(result.to_text(), dialog)
            report.setReadOnly(True)
            layout.addWidget(report, 1)
            buttons = QHBoxLayout()
            buttons.addStretch(1)
            copy = QPushButton("复制报告", dialog)
            copy.clicked.connect(lambda: app.clipboard().setText(report.toPlainText()))
            buttons.addWidget(copy)
            close = QPushButton("关闭", dialog)
            close.clicked.connect(dialog.reject)
            buttons.addWidget(close)
            layout.addLayout(buttons)
            dialog.show()

        def open_safety_recovery_dialog(self) -> None:
            from automation_studio.ui_qt.widgets.safety_recovery_dialog import (
                OperatorSafetyRecoveryDialog,
            )

            dialog = OperatorSafetyRecoveryDialog(
                status_loader=controller.safety_recovery_status,
                recover_submitter=lambda payload: controller.recover_safety_quarantine(
                    operator_confirmed=bool(payload.get("operator_confirmed", False)),
                    expected_blocked_run_id=str(
                        payload.get("expected_blocked_run_id", "") or ""
                    ),
                    expected_host_epoch=str(payload.get("expected_host_epoch", "") or ""),
                    operator_note=str(payload.get("operator_note", "") or ""),
                ),
                parent=self,
            )
            if dialog.exec():
                self.refresh_status()

        def _run_action(self, label: str, callback: Any) -> None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                callback()
                self.refresh_status()
            except Exception as exc:
                QMessageBox.critical(self, label, f"{type(exc).__name__}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()

        def _launch_surface(self, label: str, callback: Any) -> None:
            try:
                callback()
            except Exception as exc:
                QMessageBox.critical(self, label, f"{type(exc).__name__}: {exc}")

        def _activate_home_project(self, project: Any, *, expected_home_revision: int | None = None) -> None:
            previous_path = controller.koyori_project_manifest_path
            try:
                controller.activate_koyori_project(project.manifest_path)
                if expected_home_revision is not None:
                    project_home.open_project(
                        project.manifest_path, expected_revision=expected_home_revision,
                        expected_project_id=project.project_id,
                    )
            except Exception:
                # Restore only this shell's consumer pointer; never roll back a
                # concurrent Home/Project Owner write or restore runtime permission.
                controller.koyori_project_manifest_path = previous_path
                raise
            self._active_home_project = project
            self.refresh_project_home()

        def _allow_home_project_change(self) -> bool:
            reason = ""
            # Existing modeless workbenches retain authoring drafts and a shared
            # context. Leave them intact and require their normal save/close path.
            if workbench_windows(self).live() or any(dialog.isVisible() for dialog in self.findChildren(QDialog)):
                reason = "请先保存并关闭已打开的项目工作台或编辑窗口，再切换或关闭当前项目。"
            for surface in app.topLevelWidgets():
                manager = getattr(surface, "document_manager", None)
                # Qt retains closed top-level widgets until deferred deletion.
                # Their stale documents are not an open editor and must not
                # block Project Home after the window has been closed.
                if manager is not None and surface.isVisible() and any(
                    document.dirty or getattr(document, "has_unsaved_authoring_change", False)
                    for document in manager.all_documents
                ):
                    reason = "Blueprint / Workspace 还有未保存内容，请先保存并关闭编辑窗口。"
                running = getattr(surface, "_runtime_worker_is_running", None)
                if callable(running) and running():
                    reason = "当前编辑器任务仍在运行，请先完成或停止任务，再切换项目。"
            if not reason:
                try:
                    reason = controller.project_change_block_reason()
                except Exception:
                    reason = "无法确认当前运行状态，请刷新状态后再切换或关闭项目。"
            if reason:
                QMessageBox.warning(self, "暂时无法切换项目", reason)
                return False
            return True

        def _selected_recent_entry(self) -> tuple[Any, Any]:
            state = project_home.load()
            path = str(self.project_home_recent.currentData() or "")
            ident = str(self.project_home_recent.currentData(int(Qt.ItemDataRole.UserRole) + 1) or "")
            entry = next((item for item in state.entries
                          if item.project_id == ident and item.manifest_path == path), None)
            if entry is None:
                raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_RECENT_CHANGED")
            return state, entry

        def _update_recent_selection_status(self, *_args: Any) -> None:
            selected = self.project_home_recent.currentText()
            selected_id = self.project_home_recent.currentData(int(Qt.ItemDataRole.UserRole) + 1)
            active = self._active_home_project
            current = active.display_name if active is not None else "无项目"
            pending = bool(selected_id and (active is None or selected_id != active.project_id))
            self.project_home_selection_status.setText(
                f"当前打开：{current}"
                + (f"；准备选择：{selected}（尚未打开）" if pending else "")
                + ("；最近记录已由其他窗口改变，请重新打开所需项目。"
                   if active is not None and getattr(self, "_home_record_active_id", active.project_id) != active.project_id
                   else "")
            )
            self.project_home_folder_button.setEnabled(bool(selected_id))
            self.project_home_remove_button.setEnabled(bool(selected_id))

        def _show_recent_project_error(self, exc: Exception) -> None:
            logging.getLogger(__name__).error("Project Home recent operation failed", exc_info=(type(exc), exc, exc.__traceback__))
            message = "项目可能已移动、不可访问或身份已变化。请使用“修复项目位置…”或重新打开项目。"
            changed = isinstance(exc, KoyoriProjectHomeError) and str(exc) in {
                "KOYORI_PROJECT_HOME_REVISION_CONFLICT", "KOYORI_PROJECT_HOME_RECENT_CHANGED",
            }
            if changed:
                message = "最近项目记录已经变化，本次操作未完成。请刷新并重新选择，不会自动重试或覆盖其他更改。"
            QMessageBox.warning(self, "项目操作未完成", message)
            if changed:
                self.refresh_project_home()
            else:
                self._update_recent_selection_status()

        def _open_home_project(self, path: str, *, expected_id: str | None = None,
                               expected_revision: int | None = None) -> None:
            try:
                state = project_home.load()
                project = project_home.inspect_project(path)
                if expected_id is not None and project.project_id != expected_id:
                    raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_PROJECT_ID_MISMATCH")
                if (self._active_home_project is not None
                        and self._active_home_project.project_id == project.project_id
                        and state.active_project_id == project.project_id
                        and controller.koyori_project_manifest_path == Path(project.manifest_path)):
                    self.refresh_project_home()
                    return
                if not self._allow_home_project_change():
                    self._update_recent_selection_status()
                    return
                self._activate_home_project(
                    project, expected_home_revision=(state.home_revision if expected_revision is None else expected_revision),
                )
            except Exception as exc:
                self._show_recent_project_error(exc)

        def open_recent_project_folder(self) -> None:
            try:
                _state, entry = self._selected_recent_entry()
                project = project_home.inspect_recent_project(
                    entry.project_id, expected_manifest_path=entry.manifest_path,
                )
                root = Path(project.project_root)
                if not root.is_dir():
                    raise FileNotFoundError("Project directory unavailable")
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(root.resolve()))):
                    QMessageBox.warning(self, "无法打开文件夹", "系统文件管理器未能打开项目文件夹，请稍后重试。")
            except Exception as exc:
                self._show_recent_project_error(exc)

        def remove_recent_home_project(self) -> None:
            try:
                state, entry = self._selected_recent_entry()
                active = self._active_home_project
                if active is not None and active.project_id != state.active_project_id:
                    raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_RECENT_CHANGED")
                closing = state.active_project_id == entry.project_id
                if closing and not self._allow_home_project_change():
                    return
                answer = QMessageBox.question(
                    self, "从最近列表移除",
                    f"将从本机最近列表移除“{entry.display_name}”。\n"
                    + ("这会关闭当前 Home 项目归属。\n" if closing else "")
                    + "不会删除磁盘上的项目文件、蓝图、模型或 Dataset。\n"
                    "以后可通过“打开项目…”或“导入现有项目…”重新登记。",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                if closing and not self._allow_home_project_change():
                    return
                project_home.remove_recent_project(
                    entry.project_id, expected_revision=state.home_revision,
                    expected_manifest_path=entry.manifest_path, close_active_project=closing,
                )
                if closing:
                    controller.clear_koyori_project()
                    self._active_home_project = None
                    self.project_home_path.clear()
                self.refresh_project_home()
            except Exception as exc:
                self._show_recent_project_error(exc)

        def enter_projectless_home(self) -> None:
            if not self._allow_home_project_change():
                return
            try:
                state = project_home.load()
                project_home.clear_active_project(expected_revision=state.home_revision)
                controller.clear_koyori_project()
                self._active_home_project = None
                self.project_home_path.clear()
                self.refresh_project_home()
            except Exception as exc:
                QMessageBox.critical(self, "无项目 · 快速体验", f"{type(exc).__name__}: {exc}")

        @observe_background_work('koyori_desktop_shell.run_desktop_shell.ShellWindow.refresh_project_home', counter='')
        def refresh_project_home(self) -> None:
            try:
                recents = project_home.recent_projects()
                state = project_home.load()
                self._home_record_active_id = state.active_project_id
            except Exception as exc:
                self.project_home_active.setText("Project Home 状态不可用")
                self.project_home_path.setText(f"{type(exc).__name__}: {exc}")
                self.project_home_continue_button.setEnabled(False)
                self.project_home_open_recent_button.setEnabled(False)
                self.project_home_folder_button.setEnabled(False)
                self.project_home_remove_button.setEnabled(False)
                self.project_home_recover_recent_button.setEnabled(False)
                self.project_home_training_button.setEnabled(False)
                self.project_home_gameplay_button.setEnabled(True)
                self.project_home_health_button.setEnabled(False)
                self.project_home_teach_button.setEnabled(False)
                self.project_home_blueprint_button.setEnabled(False)
                self.project_home_task_plan_button.setEnabled(False)
                self.project_agenda_button.setEnabled(False)
                self.companion_host.panel.refresh_agenda(None)
                self.project_home_player2_button.setEnabled(False)
                return

            active = self._active_home_project
            if active is not None:
                try:
                    refreshed = project_home.inspect_project(active.manifest_path)
                    if refreshed.project_id != active.project_id:
                        raise KoyoriProjectHomeError("KOYORI_PROJECT_HOME_PROJECT_ID_MISMATCH")
                    active = refreshed
                    self._active_home_project = active
                except Exception as exc:
                    active = None
                    logging.getLogger(__name__).warning("Active Home project unavailable", exc_info=(type(exc), exc, exc.__traceback__))
                    self.project_home_path.setText(
                        "当前项目暂时不可用，请修复项目位置或重新打开。"
                    )

            active_available = False
            with QSignalBlocker(self.project_home_recent):
                self.project_home_recent.clear()
                active_index = -1
                active_id = (self._active_home_project.project_id
                             if self._active_home_project is not None else state.active_project_id)
                for recent in recents:
                    prefix = "" if recent.status == RECENT_AVAILABLE else "[不可用] "
                    self.project_home_recent.addItem(
                        prefix + recent.entry.display_name + " · " + recent.entry.project_id[-8:],
                        recent.entry.manifest_path,
                    )
                    index = self.project_home_recent.count() - 1
                    self.project_home_recent.setItemData(index, recent.entry.project_id, int(Qt.ItemDataRole.UserRole) + 1)
                    if recent.entry.project_id == active_id:
                        active_index = index
                        active_available = recent.status == RECENT_AVAILABLE
                self.project_home_recent.setCurrentIndex(active_index)

            if active is not None:
                self.project_home_active.setText(
                    f"当前项目：{active.display_name} · {active.project_id.removeprefix('kproj_')[:8]}"
                )
                self.project_home_active.setToolTip(
                    f"Project ID：{active.project_id}\nManifest：{active.manifest_path}"
                )
                self.project_home_path.setText(
                    f"{active.project_root} · assets {active.asset_count} · "
                    f"relations {active.relationship_count} · "
                    f"context selections {active.context_selection_count}"
                )
                self.setWindowTitle(
                    f"コヨリ · {active.display_name} · {APP_NAME}"
                )
                from automation_studio.project_task_agenda import read_active_project_task_summary
                cap_reg = getattr(getattr(getattr(self, "companion_host", None), "panel", None), "capability_registry", None)
                task_summary = read_active_project_task_summary(project_home.state_dir, registry=cap_reg)
                self._active_task_agenda_summary = task_summary
                if task_summary.get("available"):
                    verified = int(task_summary.get("verified_count", 0))
                    total = int(task_summary.get("total_subtasks", 0))
                    plan_title = str(task_summary.get("plan_title", "") or "")
                    cur = task_summary.get("current_item")
                    cur_title = str(cur.get("title", "") or "") if isinstance(cur, dict) else ""
                    stop = str(task_summary.get("stop_reason", "") or "")
                    missing_caps = list(task_summary.get("missing_capabilities") or [])
                    summary_parts = [f"任务 {plan_title} ({verified}/{total})"]
                    if cur_title:
                        summary_parts.append(f"当前：{cur_title}")
                    elif task_summary.get("all_subtasks_verified"):
                        summary_parts.append("子任务已全部验证")
                    if stop:
                        summary_parts.append(f"停止：{stop}")
                    if task_summary.get("manual_confirmation_required"):
                        summary_parts.append("需人工确认")
                    elif task_summary.get("regressed_items"):
                        summary_parts.append(f"回退待修 {len(task_summary['regressed_items'])} 项")
                    if missing_caps:
                        summary_parts.append(f"缺能力 {len(missing_caps)} 项")
                    self.project_home_path.setText(
                        f"{self.project_home_path.text()} · {' · '.join(summary_parts)}"
                    )
                    self.project_home_task_plan_button.setToolTip(
                        "只读任务进度：" + " · ".join(summary_parts) + "（不授予运行或审批权限）"
                    )
                else:
                    self.project_home_task_plan_button.setToolTip(
                        "管理项目里程碑、子任务与完成条件。蓝图内部的目标、动作与路由在 Blueprint Studio 编辑。"
                    )
            else:
                self._active_task_agenda_summary = None
                self.project_home_task_plan_button.setToolTip(
                    "管理项目里程碑、子任务与完成条件。蓝图内部的目标、动作与路由在 Blueprint Studio 编辑。"
                )
                self.project_home_active.setText(
                    f"当前项目：{self._active_home_project.display_name}（暂不可用）"
                    if self._active_home_project is not None else "无项目 · 快速体验"
                )
                self.project_home_active.setToolTip("")
                if not self.project_home_path.text().strip():
                    self.project_home_path.setText(
                        "先 Bind Window 选择当前窗口，再打开 Gameplay 只读观察；Replay 可显式打开已有 Dataset。保存项目资源时请选择 Project。"
                    )
                self.setWindowTitle(f"コヨリ · {APP_NAME}")

            self.project_home_continue_button.setEnabled(
                bool(state.active_project_id) and active_available
            )
            recent_available = self.project_home_recent.count() > 0
            self.project_home_open_recent_button.setEnabled(recent_available)
            self.project_home_recover_recent_button.setEnabled(recent_available)
            project_active = active is not None
            self.project_home_training_button.setEnabled(project_active)
            self.project_home_gameplay_button.setEnabled(True)
            self.project_home_health_button.setEnabled(project_active)
            self.project_home_teach_button.setEnabled(project_active)
            self.project_home_blueprint_button.setEnabled(project_active)
            self.project_home_task_plan_button.setEnabled(project_active)
            self.project_agenda_button.setEnabled(project_active)
            self.companion_host.panel.refresh_agenda(active.manifest_path if active else None,
                                                      self._active_task_agenda_summary)
            self.project_home_player2_button.setEnabled(project_active)
            self._update_recent_selection_status()

        def open_project_blueprint_dialog(self, role: str = "") -> None:
            self.open_runtime_resources_dialog(tab=1)

        def open_project_task_agenda(self) -> None:
            from automation_studio.ui_qt.widgets.task_agenda_panel import TaskAgendaPanel

            dialog = QDialog(self)
            dialog.setWindowTitle("任务议程与授权推进")
            dialog.resize(840, 620)
            panel = TaskAgendaPanel(dialog, controller=controller)
            QVBoxLayout(dialog).addWidget(panel)
            panel.perform(panel.load_plan)
            panel.perform(panel.read_permissions)
            dialog.exec()
            dialog.deleteLater()
            self.refresh_project_home()

        def open_project_task_plans(self) -> None:
            self._review_companion_plan(None)

        def _review_companion_plan(self, proposal):
            from automation_studio.ui_qt.dialogs.task_plan_dialog import TaskPlanDialog

            dialog = TaskPlanDialog(
                self, controller.koyori_project_manifest_path,
                current_project_id=lambda: project_home.load().active_project_id,
                registry=self.companion_host.panel.capability_registry,
            )
            if proposal:
                owner, result = proposal
                try:
                    if result["saved"]:
                        asset = "task.plan." + result["draft"]["plan_id"]
                        dialog.reload_plans(asset)
                        dialog._load(asset)
                    else:
                        dialog.review_draft(owner, result["draft"])
                except (OSError, ValueError) as exc:
                    QMessageBox.warning(self, "无法打开计划", str(exc))
                    return
            dialog.exec()
            if proposal and dialog.draft["revision"]:
                self.companion_host.panel.dismiss_task()
            self.refresh_project_home()

        def _save_companion_plan(self, proposal, select):
            panel = self.companion_host.panel
            try:
                _save_reviewed_project_plan(proposal, select)
                panel.dismiss_task()
                panel.chat_status.setText("计划已保存，未启动执行。")
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "保存或选择计划未完成", str(exc))
            self.refresh_project_home()

        def open_runtime_resources_dialog(self, tab: int = 0) -> None:
            from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog
            dialog = RuntimeResourcesDialog(self, controller, bind_window=self.bind_product_window_dialog)
            dialog.project_changed.connect(self.refresh_project_home)
            dialog.tabs.setCurrentIndex(tab)
            dialog.exec()
            self.refresh_project_home()
            self.refresh_product_window_target()

        def _advanced_project_blueprint_dialog(self, role: str = "") -> None:
            if controller.koyori_project_manifest_path is None:
                QMessageBox.information(self, "项目蓝图", "先打开一个 Koyori Project。")
                return
            manifest_path = Path(controller.koyori_project_manifest_path).resolve()
            dialog = QDialog(self)
            dialog.setWindowTitle("コヨリ · 项目蓝图")
            dialog.resize(700, 400)
            layout = QVBoxLayout(dialog)
            selector = QComboBox(dialog)
            selector.addItem("动作 / Gameplay Blueprint", ROLE_GAMEPLAY_BLUEPRINT)
            selector.addItem("观察配置", ROLE_OBSERVATION_BLUEPRINT)
            if role:
                selector.setCurrentIndex(max(0, selector.findData(role)))
            layout.addWidget(selector)
            status = QLabel(dialog)
            status.setWordWrap(True)
            status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(status, 1)
            row = QHBoxLayout()
            choose_button = QPushButton("选择已保存蓝图…", dialog)
            edit_button = QPushButton("打开编辑器", dialog)
            accept_button = QPushButton("接受已保存修改…", dialog)
            row.addWidget(choose_button)
            row.addWidget(edit_button)
            row.addWidget(accept_button)
            layout.addLayout(row)
            close_button = QPushButton("关闭", dialog)
            close_button.clicked.connect(dialog.accept)
            layout.addWidget(close_button)

            def require_owner() -> None:
                current = controller.koyori_project_manifest_path
                if current is None or Path(current).resolve() != manifest_path:
                    raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_WINDOW_OWNER_CHANGED")

            def render() -> None:
                edit_button.setEnabled(False)
                accept_button.setEnabled(False)
                try:
                    require_owner()
                    context = load_koyori_project_workbench_context(manifest_path)
                    item = context.role(str(selector.currentData()))
                    store = load_project_context_store(manifest_path)
                    name = store.manifest_document.manifest.display_name
                    index = store.asset_index_store.load().index
                    asset = next((a for a in index.assets if a.asset_id == item.asset_id), None)
                    ownership = {"internal": "项目内部资产（随项目目录移动）", "external": "外部引用（项目移动不会搬走原文件）"}.get(asset.ownership if asset else "", "尚未登记")
                    status.setText(
                        f"所属 Project：{name} · {context.project_id.removeprefix('kproj_')[:8]}\n"
                        f"项目目录：{context.project_root}\n"
                        f"资产：{item.asset_id or '尚未选择蓝图'}\n"
                        f"归属：{ownership}\n"
                        f"文件实际位置：{item.resolved_path or '当前不可解析'}\n"
                        f"状态：{item.status}。外部引用的迁移请使用现有“修复项目引用”/显式 Relink；选择文件不会自动复制。"
                    )
                    status.setToolTip(item.resolved_path)
                    if item.configured:
                        resolve_project_blueprint_editor_path(manifest_path, item.role)
                        edit_button.setEnabled(True)
                        accept_button.setEnabled(item.status == "DRIFTED")
                except Exception as exc:
                    status.setText(f"{type(exc).__name__}: {exc}")

            def confirm_candidate(candidate_path: str | None = None) -> None:
                selected_role = str(selector.currentData())
                try:
                    require_owner()
                    preview = preview_project_blueprint_authoring(manifest_path, selected_role, candidate_path)
                    name = load_project_context_store(manifest_path).manifest_document.manifest.display_name
                    answer = QMessageBox.question(
                        dialog, "确认项目蓝图",
                        f"{selector.currentText()}：{preview.candidate.display_name}\n"
                        f"所属 Project：{name} · {preview.project_id.removeprefix('kproj_')[:8]}\n"
                        f"资产：{preview.candidate.asset_id}\n"
                        + ("项目内部资产；随项目目录移动。\n" if preview.candidate.ownership == "internal" else "外部引用；不会复制文件或随项目目录搬迁。\n")
                        +
                        f"文件：{preview.candidate_path}\n\n"
                        "标准编译已通过。确认后更新 Project 的蓝图选择或已保存内容记录。"
                        "共享此资产的 Project 角色会使用同一份新内容；不会运行蓝图或批准 Skill。",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    if answer != QMessageBox.StandardButton.Yes:
                        return
                    require_owner()
                    if str(selector.currentData()) != selected_role:
                        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_WINDOW_ROLE_CHANGED")
                    commit_project_blueprint_authoring(manifest_path, selected_role, confirmed_preview=preview)
                except Exception as exc:
                    QMessageBox.warning(dialog, "蓝图未被接受", f"{type(exc).__name__}: {exc}")
                render()
                self.refresh_project_home()

            def choose() -> None:
                selected_role = str(selector.currentData())
                path, _filter = QFileDialog.getOpenFileName(
                    dialog, "选择已保存 Blueprint v2", str(manifest_path.parent),
                    "Blueprint v2 (*.blueprint_v2.json *.json)",
                )
                if path:
                    if str(selector.currentData()) != selected_role:
                        QMessageBox.warning(dialog, "蓝图未被接受", "选择期间项目蓝图角色已变化，请重新选择。")
                        render()
                        return
                    confirm_candidate(path)

            def edit() -> None:
                try:
                    require_owner()
                    path = resolve_project_blueprint_editor_path(manifest_path, str(selector.currentData()))
                    controller.launch_blueprint_studio(path)
                except Exception as exc:
                    QMessageBox.warning(dialog, "编辑器未打开", f"{type(exc).__name__}: {exc}")

            selector.currentIndexChanged.connect(lambda _index: render())
            choose_button.clicked.connect(lambda: choose())
            accept_button.clicked.connect(lambda: confirm_candidate())
            edit_button.clicked.connect(lambda: edit())
            render()
            dialog.exec()

        def recover_recent_home_project_location(self) -> None:
            old_manifest = str(
                self.project_home_recent.currentData() or ""
            ).strip()
            if not old_manifest:
                QMessageBox.information(
                    self,
                    "修复项目位置",
                    "当前没有可修复的最近项目。",
                )
                return
            state = project_home.load()
            entry = next(
                (
                    item
                    for item in state.entries
                    if Path(item.manifest_path).resolve(strict=False)
                    == Path(old_manifest).resolve(strict=False)
                ),
                None,
            )
            if entry is None:
                QMessageBox.warning(
                    self,
                    "修复项目位置",
                    "最近项目记录已经变化，请先刷新 Project Home。",
                )
                return
            candidate, _selected_filter = QFileDialog.getOpenFileName(
                self,
                f"找到「{entry.display_name}」的新 koyori.project.json",
                str(Path(old_manifest).parent),
                "Koyori Project (koyori.project.json);;JSON (*.json)",
            )
            if not candidate:
                return
            if not self._allow_home_project_change():
                return
            try:
                project = recover_recent_project_location(
                    project_home,
                    entry.project_id,
                    candidate,
                )
                self._activate_home_project(project)
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    "修复项目位置",
                    "选择的文件没有通过 Project 身份验证，因此没有修改最近项目记录。\n"
                    + f"{type(exc).__name__}: {exc}",
                )
                self.refresh_project_home()
                return
            QMessageBox.information(
                self,
                "项目位置已修复",
                "已确认这是同一个 Koyori Project。之后“继续上次项目”会使用新位置。",
            )

        def open_project_recovery_dialog(self, role: str = "") -> None:
            if (
                self._active_home_project is None
                or controller.koyori_project_manifest_path is None
            ):
                QMessageBox.information(
                    self,
                    "检查 / 修复 Project",
                    "先在 Project Home 打开一个 Koyori Project。",
                )
                return

            manifest_path = str(controller.koyori_project_manifest_path)
            try:
                initial_items = diagnose_project_recovery(manifest_path)
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    "检查 / 修复 Project",
                    f"{type(exc).__name__}: {exc}",
                )
                return
            if not initial_items:
                QMessageBox.information(
                    self,
                    "检查 / 修复 Project",
                    "当前 Project 还没有选择任何需要检查的素材。",
                )
                return

            dialog = QDialog(self)
            dialog.setWindowTitle("コヨリ · Project 检查与修复")
            dialog.resize(760, 560)
            layout = QVBoxLayout(dialog)

            intro = QLabel(
                "素材位置引用与蓝图内容修改需要分别确认。"
                "Koyori 不会扫描硬盘、不按文件名猜替代品，也不会修改素材本身。"
                "外部素材必须先验证为同一个资产；Project 内部素材缺失时则要求恢复原文件或显式选择新素材。",
                dialog,
            )
            intro.setWordWrap(True)
            intro.setStyleSheet("color: #9babb9;")
            layout.addWidget(intro)

            selector = QComboBox(dialog)
            layout.addWidget(selector)

            details = QPlainTextEdit(dialog)
            details.setReadOnly(True)
            details.setMinimumHeight(270)
            layout.addWidget(details, 1)

            action_row = QHBoxLayout()
            relink_button = QPushButton("找到它的新位置…", dialog)
            blueprint_button = QPushButton("检查蓝图修改…", dialog)
            refresh_button = QPushButton("重新检查", dialog)
            close_button = QPushButton("关闭", dialog)
            action_row.addWidget(relink_button)
            action_row.addWidget(blueprint_button)
            action_row.addStretch(1)
            action_row.addWidget(refresh_button)
            action_row.addWidget(close_button)
            layout.addLayout(action_row)

            item_by_role: dict[str, Any] = {}

            def load_items(*, keep_role: str = "") -> None:
                nonlocal item_by_role
                items = diagnose_project_recovery(manifest_path)
                item_by_role = {item.role: item for item in items}
                previous = keep_role or str(selector.currentData() or "")
                selector.blockSignals(True)
                selector.clear()
                for item in items:
                    prefix = "✓" if item.healthy else "⚠"
                    selector.addItem(
                        f"{prefix} {item.label} · {item.status}",
                        item.role,
                    )
                selector.blockSignals(False)
                target = role or previous
                if target:
                    for index in range(selector.count()):
                        if str(selector.itemData(index) or "") == target:
                            selector.setCurrentIndex(index)
                            break
                render_current()

            def render_current() -> None:
                selected_role = str(selector.currentData() or "")
                item = item_by_role.get(selected_role)
                if item is None:
                    details.setPlainText("没有可显示的 Project 素材。")
                    relink_button.setEnabled(False)
                    blueprint_button.setEnabled(False)
                    return
                lines = [
                    item.title,
                    "",
                    item.summary,
                    "",
                    f"Project 角色：{item.label}",
                    f"状态：{item.status}",
                    f"原因：{item.resolution_reason or '—'}",
                    f"资产：{item.asset_id}",
                    f"当前位置：{item.current_locator or '—'}",
                ]
                if item.healthy:
                    lines.extend(["", "这项素材目前不需要修复。"])
                elif item.relink_supported:
                    lines.extend([
                        "",
                        "修复方式：显式选择新位置 → 验证同一资产 → 只更新 Project locator。",
                    ])
                else:
                    lines.extend([
                        "",
                        "这项素材不能通过通用 Relink 安全修复。"
                        "请按上面的说明恢复 Project 内文件，或在对应工作台显式选择新素材。",
                    ])
                details.setPlainText("\n".join(lines))
                relink_button.setText(item.next_label or "找到它的新位置…")
                relink_button.setEnabled(
                    bool(item.relink_supported and not item.healthy)
                )
                blueprint_button.setEnabled(item.asset_kind == "saved_blueprint" and item.status == "DRIFTED")

            def choose_and_relink() -> None:
                selected_role = str(selector.currentData() or "")
                item = item_by_role.get(selected_role)
                if item is None or not item.relink_supported:
                    return
                if item.candidate_mode == "directory":
                    candidate = QFileDialog.getExistingDirectory(
                        dialog,
                        f"找到「{item.label}」的新位置",
                        str(Path(item.current_locator).parent)
                        if item.current_locator
                        else str(project_root),
                    )
                else:
                    candidate, _selected_filter = QFileDialog.getOpenFileName(
                        dialog,
                        f"找到「{item.label}」的新位置",
                        str(Path(item.current_locator).parent)
                        if item.current_locator
                        else str(project_root),
                        "All files (*)",
                    )
                if not candidate:
                    return
                try:
                    preview = preview_project_asset_relink(
                        manifest_path,
                        selected_role,
                        candidate,
                    )
                except Exception as exc:
                    QMessageBox.warning(
                        dialog,
                        "候选素材无法验证",
                        "Project 没有发生变化。\n"
                        + f"{type(exc).__name__}: {exc}",
                    )
                    return
                if not preview.can_commit:
                    QMessageBox.warning(
                        dialog,
                        "这不是原来的素材",
                        "候选位置没有通过同一资产验证，因此 Project 没有发生变化。\n\n"
                        f"状态：{preview.status}\n原因：{preview.reason}",
                    )
                    return
                answer = QMessageBox.question(
                    dialog,
                    "确认修复 Project 引用",
                    "验证通过：候选位置对应同一个 Project 资产。\n\n"
                    f"旧位置：{preview.item.current_locator}\n"
                    f"新位置：{preview.candidate_path}\n\n"
                    "确认后只会更新 Project Asset Index 的 locator；"
                    "所有工作台继续通过同一个 asset_id 使用它。",
                    QMessageBox.StandardButton.Yes
                    | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                try:
                    committed = commit_project_asset_relink(
                        manifest_path,
                        selected_role,
                        candidate,
                        confirmed_preview=preview,
                    )
                except Exception as exc:
                    QMessageBox.warning(
                        dialog,
                        "修复没有完成",
                        "候选验证通过后，Project locator 更新失败。"
                        "不会自动尝试其他位置。\n"
                        + f"{type(exc).__name__}: {exc}",
                    )
                    return
                QMessageBox.information(
                    dialog,
                    "Project 已修复",
                    "这一条 Project 引用已经修复。"
                    "Training / Vision / Gameplay 等所有 Project-aware 工作台都会复用同一个 repaired asset。\n\n"
                    f"{committed.new_locator}",
                )
                self.refresh_project_home()
                load_items(keep_role=selected_role)

            selector.currentIndexChanged.connect(
                lambda _index: render_current()
            )
            relink_button.clicked.connect(lambda: choose_and_relink())
            blueprint_button.clicked.connect(lambda: self.open_project_blueprint_dialog(str(selector.currentData() or "")))
            refresh_button.clicked.connect(
                lambda: load_items(
                    keep_role=str(selector.currentData() or "")
                )
            )
            close_button.clicked.connect(dialog.accept)
            load_items(keep_role=role)
            dialog.exec()

        def continue_home_project(self) -> None:
            try:
                state = project_home.load()
                entry = next(item for item in state.entries if item.project_id == state.active_project_id)
                self._open_home_project(entry.manifest_path, expected_id=entry.project_id,
                                        expected_revision=state.home_revision)
            except Exception as exc:
                self._show_recent_project_error(exc)

        def open_recent_home_project(self) -> None:
            manifest_path = str(
                self.project_home_recent.currentData() or ""
            ).strip()
            if not manifest_path:
                QMessageBox.information(
                    self,
                    "打开最近项目",
                    "当前没有可选择的最近项目。",
                )
                return
            try:
                state, entry = self._selected_recent_entry()
                self._open_home_project(entry.manifest_path, expected_id=entry.project_id,
                                        expected_revision=state.home_revision)
            except Exception as exc:
                self._show_recent_project_error(exc)

        def _show_new_project_error(self, exc: Exception) -> None:
            if (
                isinstance(exc, KoyoriProjectHomeError)
                and str(exc).partition(":")[0]
                == "KOYORI_PROJECT_HOME_NEW_ROOT_NOT_EMPTY"
            ):
                QMessageBox.warning(
                    self,
                    "目录已有文件",
                    "这个目录已有文件，新建项目需要空文件夹。\n\n"
                    "请选择或创建一个空文件夹后再新建项目。\n"
                    "如果已有 Koyori 项目，请使用首页的“打开项目…”"
                    "或“导入现有项目…”。\n"
                    "普通素材文件夹不能直接作为 Koyori 项目打开。",
                )
            else:
                logging.getLogger(__name__).error(
                    "Project Home new-project operation failed",
                    exc_info=(type(exc), exc, exc.__traceback__),
                )
                QMessageBox.warning(
                    self,
                    "新建项目未完成",
                    "未能完成新建项目，请检查所选目录和当前项目状态后重试。\n"
                    "如果问题持续，请保留运行错误诊断供排查。",
                )
            self.refresh_project_home()

        def create_home_project(self) -> None:
            root_text = QFileDialog.getExistingDirectory(
                self,
                "选择或新建空文件夹（用于新 Koyori 项目）",
                str(project_root),
            )
            if not root_text:
                return
            try:
                project_home.validate_new_project_root(root_text)
            except Exception as exc:
                self._show_new_project_error(exc)
                return
            if not self._allow_home_project_change():
                return
            default_name = Path(root_text).name or "Koyori Project"
            display_name, accepted = QInputDialog.getText(
                self,
                "新建 Koyori Project",
                "项目名称",
                QLineEdit.EchoMode.Normal,
                default_name,
            )
            if not accepted:
                return
            if not self._allow_home_project_change():
                return
            try:
                project = project_home.create_project(
                    root_text,
                    display_name=display_name,
                )
                self._activate_home_project(project)
            except Exception as exc:
                self._show_new_project_error(exc)

        def open_home_project(self) -> None:
            manifest_path, _selected_filter = QFileDialog.getOpenFileName(
                self,
                "打开 Koyori Project",
                str(project_root),
                "Koyori Project (koyori.project.json);;JSON (*.json)",
            )
            if not manifest_path:
                return
            try:
                self._open_home_project(manifest_path)
            except Exception as exc:
                self._show_recent_project_error(exc)

        def import_home_project(self) -> None:
            project_dir = QFileDialog.getExistingDirectory(
                self,
                "导入现有 Koyori Project（选择包含 koyori.project.json 的文件夹）",
                str(project_root),
            )
            if not project_dir:
                return
            try:
                self._open_home_project(project_dir)
            except Exception as exc:
                self._show_recent_project_error(exc)

        def open_task_guide_dialog(self) -> None:
            if (
                self._active_home_project is None
                or controller.koyori_project_manifest_path is None
            ):
                QMessageBox.information(
                    self,
                    "教 Koyori",
                    "先在 Project Home 新建或打开一个 Koyori Project。",
                )
                return

            snapshot = controller.status()
            learning_projection: dict[str, Any] | None = None
            learning_read_error = ""
            if snapshot.connected:
                try:
                    learning_projection = controller.learning_workflow_projection()
                except Exception as exc:
                    learning_read_error = f"{type(exc).__name__}: {exc}"

            try:
                guide = load_task_oriented_teach_guide(
                    str(controller.koyori_project_manifest_path),
                    learning_projection=learning_projection,
                    learning_read_error=learning_read_error,
                    resident_connected=bool(snapshot.connected),
                )
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    "教 Koyori",
                    f"{type(exc).__name__}: {exc}",
                )
                return

            dialog = QDialog(self)
            dialog.setWindowTitle("コヨリ · 你想教我什么？")
            dialog.resize(760, 620)
            outer = QVBoxLayout(dialog)

            title = QLabel("你想让 Koyori 学会什么？", dialog)
            title.setStyleSheet(
                "font-size: 20px; font-weight: 800; color: #eef7f2;"
            )
            outer.addWidget(title)
            intro = QLabel(
                "从你要完成的任务开始。"
                "这里显示当前项目还缺哪些准备，"
                "实际训练、验证、审核和执行仍然交给现有正式工作台。",
                dialog,
            )
            intro.setWordWrap(True)
            intro.setStyleSheet("color: #9babb9;")
            outer.addWidget(intro)

            observation_hint = QLabel(
                "只想准备窗口、实时画面或颜色量表？这不需要训练识别模型。"
                "「用模型识别目标」会引导你训练、审核和部署。只需画面时，请进入实机试跑，"
                "登记项目窗口、选择观察配置，需要读数时点击「制作数值条观察器」。",
                dialog,
            )
            observation_hint.setWordWrap(True)
            outer.addWidget(observation_hint)
            prepare_observation = QPushButton("只准备窗口 / 画面 / 量表…", dialog)
            prepare_observation.setObjectName("taskGuidePrepareObservation")
            outer.addWidget(prepare_observation)

            tabs = QTabWidget(dialog)
            outer.addWidget(tabs, 1)

            def route_task(route: str, task: Any) -> None:
                if route == ROUTE_PROJECT_REPAIR:
                    blocked_role = str(
                        dict(task.details or {}).get("blocked_role", "") or ""
                    )
                    dialog.accept()
                    QTimer.singleShot(
                        0,
                        lambda role=blocked_role: self.open_project_recovery_dialog(
                            role
                        ),
                    )
                    return
                dialog.accept()
                if route == ROUTE_TRAINING_MODELS:
                    guide_step = str(
                        dict(task.details or {}).get("next_requirement", "") or ""
                    )
                    def open_guided_training() -> None:
                        try:
                            guided = open_training_models_control_center(
                                self,
                                controller,
                                initial_guide_step=guide_step,
                            )
                            self._training_models_control_center_dialog = guided
                        except Exception as exc:
                            QMessageBox.critical(
                                self,
                                "训练与模型工作台",
                                f"{type(exc).__name__}: {exc}",
                            )
                    QTimer.singleShot(0, open_guided_training)
                elif route == ROUTE_GAMEPLAY:
                    QTimer.singleShot(0, self.open_gameplay_trial_workbench)
                elif route == ROUTE_LEARNING:
                    workflow_subject_id = str(
                        dict(task.details or {}).get("workflow_subject_id", "") or ""
                    ).strip()
                    QTimer.singleShot(
                        0,
                        lambda subject_id=workflow_subject_id: self.open_learning_control_center(
                            initial_workflow_subject_id=subject_id,
                            route_initial_subject=bool(subject_id),
                        ),
                    )
                elif route == ROUTE_WINDOW_TARGET:
                    QTimer.singleShot(0, self.bind_project_window_target_for_guide)
                elif route == ROUTE_START_RESIDENT:
                    def start_and_reopen() -> None:
                        self._run_action(
                            "启动 Resident",
                            controller.ensure_resident_running,
                        )
                        QTimer.singleShot(0, self.open_task_guide_dialog)
                    QTimer.singleShot(0, start_and_reopen)

            prepare_observation.clicked.connect(lambda: route_task(ROUTE_GAMEPLAY, None))
            task_specs = (
                (TASK_RECOGNIZE, "用模型识别目标"),
                (TASK_ACTION, "学会一个动作"),
                (TASK_CONTINUE, "继续学习"),
            )
            for task_id, tab_label in task_specs:
                task = guide.task(task_id)
                page = QWidget(tabs)
                layout = QVBoxLayout(page)
                layout.setContentsMargins(18, 18, 18, 18)
                layout.setSpacing(12)

                task_title = QLabel(task.title, page)
                task_title.setStyleSheet(
                    "font-size: 18px; font-weight: 800; color: #edf6ff;"
                )
                layout.addWidget(task_title)

                status = QLabel(f"当前状态：{task.status}", page)
                status.setStyleSheet("color: #8fb6d9; font-weight: 700;")
                layout.addWidget(status)

                summary = QLabel(task.summary, page)
                summary.setWordWrap(True)
                summary.setStyleSheet(
                    "color: #d5dee8; background: #171f27; "
                    "border: 1px solid #2d3a49; border-radius: 9px; padding: 10px;"
                )
                layout.addWidget(summary)

                if task.prerequisites:
                    prereq_title = QLabel("Project 当前准备情况", page)
                    prereq_title.setStyleSheet(
                        "font-weight: 700; color: #aab9c8;"
                    )
                    layout.addWidget(prereq_title)
                    prereq_frame = QFrame(page)
                    prereq_layout = QVBoxLayout(prereq_frame)
                    prereq_layout.setContentsMargins(10, 8, 10, 8)
                    prereq_layout.setSpacing(5)
                    for item in task.prerequisites:
                        if item.ready:
                            prefix = "✓"
                            detail = "已准备"
                        elif item.configured:
                            prefix = "⚠"
                            detail = item.status
                        else:
                            prefix = "○"
                            detail = "还没有设置"
                        line = QLabel(
                            f"{prefix} {item.label} · {detail}",
                            prereq_frame,
                        )
                        line.setWordWrap(True)
                        prereq_layout.addWidget(line)
                    layout.addWidget(prereq_frame)

                if task_id == TASK_CONTINUE and task.details:
                    workflow_name = str(
                        task.details.get("display_name", "") or ""
                    ).strip()
                    stage = str(
                        task.details.get("current_stage", "") or ""
                    ).strip()
                    if workflow_name or stage:
                        resume = QLabel(
                            "上次学习："
                            + (workflow_name or "未命名能力")
                            + (f" · 当前阶段 {stage}" if stage else ""),
                            page,
                        )
                        resume.setWordWrap(True)
                        resume.setStyleSheet("color: #99bfa8;")
                        layout.addWidget(resume)

                layout.addStretch(1)

                next_button = QPushButton(task.next_label, page)
                next_button.setMinimumHeight(44)
                next_button.setEnabled(
                    task.actionable or task.next_route == ROUTE_PROJECT_REPAIR
                )
                if task.next_route == ROUTE_PROJECT_REPAIR:
                    next_button.setToolTip(
                        "打开 Project 检查与修复。外部资产只在验证为同一个资产后更新一次 locator；"
                        "内部资产不会被偷偷改成外部绝对路径。"
                    )
                else:
                    next_button.setToolTip(
                        f"只导航到现有产品入口：{task.next_route}"
                    )
                next_button.clicked.connect(
                    lambda _checked=False, route=task.next_route, current_task=task: route_task(
                        route, current_task
                    )
                )
                layout.addWidget(next_button)
                tabs.addTab(page, tab_label)

            footer = QLabel(
                "Advanced / Developer Tools 仍然保留完整内部术语与直接入口；"
                "这个引导层只负责减少“下一步到底点什么”的探索成本。",
                dialog,
            )
            footer.setWordWrap(True)
            footer.setStyleSheet("color: #7f8f9e;")
            outer.addWidget(footer)

            dialog.exec()

        def open_grounding_review_dialog(self) -> None:
            # Backward-compatible alias kept for older focused tests and callers.
            self.open_learning_control_center()

        def open_gameplay_trial_workbench(self) -> None:
            try:
                snapshot = self.refresh_product_window_target(show_error=False)
                record = getattr(controller, "record_window_target_diagnostic", None)
                if callable(record):
                    record("home.open_gameplay", snapshot, always=True)
                dialog = open_gameplay_trial_workbench(self, controller)
                # RG0 is a detachable product projection; keep it modeless and alive.
                self._gameplay_trial_workbench_dialog = dialog
            except Exception as exc:
                QMessageBox.critical(self, "Real Gameplay Trial", f"{type(exc).__name__}: {exc}")

        def prepare_player2_from_project(self) -> None:
            """Explicit normal-user preparation over existing Project/P2 owners."""

            if self._active_home_project is None:
                QMessageBox.information(
                    self,
                    "第二玩家",
                    "先在 Project Home 打开一个 Koyori Project。",
                )
                return
            try:
                preview = controller.player2_normal_product_setup_preview()
            except Exception as exc:
                QMessageBox.critical(
                    self,
                    "第二玩家准备检查失败",
                    f"{type(exc).__name__}: {exc}",
                )
                return

            if not bool(preview.get("ready_to_prepare", False)):
                QMessageBox.warning(
                    self,
                    "第二玩家尚未就绪",
                    str(
                        preview.get(
                            "human_summary",
                            "当前 Project 还不能安全进入第二玩家状态。",
                        )
                    )
                    + "\n\n请先确认 Project 已选择观察配置和游戏窗口，并至少安装一个可用技能。",
                )
                return

            skills = [
                str(item.get("display_name", "") or "").strip()
                for item in list(preview.get("available_skills", []) or [])
                if isinstance(item, Mapping)
                and str(item.get("display_name", "") or "").strip()
            ]
            skill_text = "、".join(skills[:5]) if skills else "启动后重新核验"
            if len(skills) > 5:
                skill_text += f" 等 {len(skills)} 个"
            resident_action = (
                "重启当前 Resident"
                if bool(preview.get("resident_connected", False))
                else "启动新的 Resident"
            )
            answer = QMessageBox.question(
                self,
                "准备第二玩家",
                f"将使用当前 Project：{preview.get('project_name', '当前项目')}\n"
                f"观察：{preview.get('observation_name', 'Project 已选观察')}\n"
                f"游戏窗口：{preview.get('window_target_name', 'Project 已选窗口')}\n"
                f"已安装技能：{skill_text}\n\n"
                f"接下来会{resident_action}，并只为这一轮 Resident 进程显式开启第二玩家真实输入许可。"
                "启动后会重新核验并绑定 Project 选择的游戏窗口。\n\n"
                "你的键盘和鼠标始终拥有优先权；检测到玩家操作或状态不确定时，Koyori 必须让位。"
                "这个操作不会创建新的 Runner、输入后端或自动重试。\n\n继续吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                result = controller.restart_resident_for_player2()
            except Exception as exc:
                QMessageBox.critical(
                    self,
                    "第二玩家准备失败",
                    "Koyori 没有进入第二玩家就绪状态；不会静默换窗口、换技能或降级到其他输入路径。\n\n"
                    + f"{type(exc).__name__}: {exc}",
                )
                return
            finally:
                QApplication.restoreOverrideCursor()

            result_skills = [
                str(item.get("display_name", "") or "").strip()
                for item in list(result.get("available_skills", []) or [])
                if isinstance(item, Mapping)
                and str(item.get("display_name", "") or "").strip()
            ]
            QMessageBox.information(
                self,
                "第二玩家已准备好",
                "Koyori 已进入当前 Resident 进程的第二玩家就绪状态。\n"
                f"Project：{result.get('project_name', '当前项目')}\n"
                f"游戏窗口：{result.get('window_target_name', '当前窗口')}\n"
                f"可用技能：{len(result_skills)} 个\n\n"
                "之后的每次动作仍必须先取得 fresh SceneState，并走现有 canonical 执行链。"
                "你随时操作键盘/鼠标都会获得优先权；重启 Resident 后这次真实输入许可会自动消失。",
            )
            self.refresh_status()
            self.refresh_product_window_target(show_error=False)

        def open_practice_control_center(self) -> None:
            try:
                dialog = open_practice_control_center(self, controller)
                # Keep an explicit Python reference while the modeless center is open.
                self._practice_control_center_dialog = dialog
            except Exception as exc:
                QMessageBox.critical(self, "自主练习控制中心", f"{type(exc).__name__}: {exc}")

        def open_training_models_control_center(self) -> None:
            try:
                dialog = open_training_models_control_center(self, controller)
                # Keep an explicit Python reference while the modeless center is open.
                self._training_models_control_center_dialog = dialog
            except Exception as exc:
                QMessageBox.critical(self, "训练与模型工作台", f"{type(exc).__name__}: {exc}")

        def _poll_exact_learning_review_navigation(self, request=None) -> None:
            """Consume one explicit Conversation click and reuse the existing LWX2 router.

            The rendezvous is ephemeral UI state only.  The exact subject is
            re-resolved inside Learning Control Center before any Inspector page
            is selected; this method owns no review, run, input, or admission.
            """

            if self._learning_review_navigation_opening:
                return
            if request is None:
                request = consume_learning_review_navigation_request(state_dir=controller.state_dir)
            if not request:
                return
            subject_id = str(request.get("workflow_subject_id", "") or "").strip()
            if not subject_id:
                return
            self._learning_review_navigation_opening = True

            def open_requested_subject() -> None:
                try:
                    self.showNormal()
                    self.raise_()
                    self.activateWindow()
                    self.open_learning_control_center(
                        initial_workflow_subject_id=subject_id,
                        route_initial_subject=True,
                    )
                finally:
                    self._learning_review_navigation_opening = False

            QTimer.singleShot(0, open_requested_subject)

        def open_learning_control_center(
            self,
            *,
            initial_workflow_subject_id: str = "",
            route_initial_subject: bool = False,
        ) -> None:
            existing = existing_workbench(self, "learning_control")
            if existing is not None:
                existing._select_learning_subject(initial_workflow_subject_id, route_initial_subject)
                return
            dialog = QDialog(self)
            dialog.setWindowTitle("コヨリ · 人工示教学习控制中心")
            screen = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
            if screen is not None:
                available = screen.availableGeometry()
                dialog.resize(*_bounded_learning_control_center_size(available.width(), available.height()))
            else:
                dialog.resize(980, 780)
            outer = QVBoxLayout(dialog)
            intro = QLabel(
                "先查看学习进度，逐步确认动作含义、成功条件和蓝图草稿，再授权实跑验证。通过验证后，由你决定是否安装到能力库。",
                dialog,
            )
            intro.setWordWrap(True)
            intro.setStyleSheet("color: #8f9cad;")
            outer.addWidget(intro)

            tabs = QTabWidget(dialog)
            outer.addWidget(tabs, 1)

            def make_scrollable_inspector_page() -> tuple[QWidget, QVBoxLayout]:
                page = QWidget(tabs)
                page_outer = QVBoxLayout(page)
                page_outer.setContentsMargins(0, 0, 0, 0)
                scroll = QScrollArea(page)
                scroll.setWidgetResizable(True)
                scroll.setFrameShape(QFrame.Shape.NoFrame)
                scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
                scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
                content = QWidget(scroll)
                content_layout = QVBoxLayout(content)
                scroll.setWidget(content)
                page_outer.addWidget(scroll)
                return page, content_layout

            def json_text(payload: Any) -> str:
                return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)

            def parse_json_object(editor: QPlainTextEdit, title: str) -> dict[str, Any] | None:
                text = editor.toPlainText().strip()
                try:
                    value = json.loads(text or "{}")
                except Exception as exc:
                    QMessageBox.warning(dialog, title, f"JSON 解析失败：{type(exc).__name__}: {exc}")
                    return None
                if not isinstance(value, Mapping):
                    QMessageBox.warning(dialog, title, "这里必须是一个 JSON object。")
                    return None
                return dict(value)

            def parse_scalar(text: str) -> Any:
                raw = str(text or "").strip()
                if not raw:
                    return ""
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    return raw

            def current_project_learning_context() -> dict[str, Any]:
                manifest_path = getattr(controller, "koyori_project_manifest_path", None)
                if manifest_path is None:
                    return {
                        "available": False,
                        "reason": "PROJECT_CONTEXT_NOT_ACTIVE",
                        "observation_blueprint_path": "",
                        "gameplay_blueprint_path": "",
                        "window_target_ready": False,
                        "environment": {
                            "status": "MISSING",
                            "environment_contract_id": "",
                            "contract_invented": False,
                        },
                    }
                try:
                    context = load_koyori_project_workbench_context(
                        manifest_path,
                        roles=(
                            ROLE_OBSERVATION_BLUEPRINT,
                            ROLE_GAMEPLAY_BLUEPRINT,
                            ROLE_WINDOW_TARGET,
                        ),
                    )
                except Exception as exc:
                    return {
                        "available": False,
                        "reason": f"{type(exc).__name__}:{exc}",
                        "observation_blueprint_path": "",
                        "gameplay_blueprint_path": "",
                        "window_target_ready": False,
                        "environment": {
                            "status": "MISSING",
                            "environment_contract_id": "",
                            "contract_invented": False,
                        },
                    }

                def resolved_path(role_name: str) -> str:
                    role = context.role(role_name)
                    if role.configured and role.status == "RESOLVED" and role.resolved_path:
                        return str(role.resolved_path)
                    return ""

                observation_path = resolved_path(ROLE_OBSERVATION_BLUEPRINT)
                gameplay_path = resolved_path(ROLE_GAMEPLAY_BLUEPRINT)
                target = context.role(ROLE_WINDOW_TARGET)
                environment = inspect_project_learning_environment_contract(
                    [gameplay_path, observation_path]
                )
                return {
                    "available": True,
                    "reason": "PROJECT_CONTEXT_READY",
                    "project_id": context.project_id,
                    "context_revision": int(context.context_revision),
                    "observation_blueprint_path": observation_path,
                    "gameplay_blueprint_path": gameplay_path,
                    "window_target_ready": bool(
                        target.configured
                        and target.status == "RESOLVED"
                        and target.resolved_path
                    ),
                    "window_target_status": target.status,
                    "environment": environment,
                }

            learning_project_context = current_project_learning_context()

            # ------------------------------------------------------------------
            # LWX2) Normal-user Learning Workflow / Next Action
            # ------------------------------------------------------------------
            workflow_tab = QWidget(tabs)
            workflow_layout = QVBoxLayout(workflow_tab)

            workflow_title = QLabel("学习工作流", workflow_tab)
            workflow_title.setStyleSheet("font-size: 20px; font-weight: 800; color: #eef6ff;")
            workflow_layout.addWidget(workflow_title)
            workflow_intro = QLabel(
                "选择一项能力，查看当前阶段和需要你决定的下一步。刷新只读取记录，不会批准、运行或安装能力。",
                workflow_tab,
            )
            workflow_intro.setWordWrap(True)
            workflow_intro.setStyleSheet("color: #9eacbd;")
            workflow_layout.addWidget(workflow_intro)

            workflow_primary_note = QLabel(
                "点击「前往处理」打开对应页面。"
                "涉及审核、授权或入库时，需要你亲自确认。",
                workflow_tab,
            )
            workflow_primary_note.setWordWrap(True)
            workflow_primary_note.setStyleSheet(
                "color: #b9d9c0; background: #172019; border: 1px solid #36513c; "
                "border-radius: 8px; padding: 7px;"
            )
            workflow_layout.addWidget(workflow_primary_note)

            workflow_subject_row = QHBoxLayout()
            workflow_subject_row.addWidget(QLabel("当前能力", workflow_tab))
            workflow_subject_combo = QComboBox(workflow_tab)
            workflow_subject_combo.setToolTip("可切换要查看的能力，不改变保存的学习进度。")
            workflow_subject_row.addWidget(workflow_subject_combo, 1)
            workflow_refresh = QPushButton("刷新工作流", workflow_tab)
            workflow_subject_row.addWidget(workflow_refresh)
            workflow_layout.addLayout(workflow_subject_row)

            workflow_identity = QLabel("正在读取…", workflow_tab)
            workflow_identity.setWordWrap(True)
            workflow_identity.setStyleSheet("font-weight: 700; color: #d9e7f5;")
            workflow_layout.addWidget(workflow_identity)

            workflow_resume_note = QLabel("", workflow_tab)
            workflow_resume_note.setWordWrap(True)
            workflow_resume_note.setStyleSheet("color: #8fb6d9;")
            workflow_layout.addWidget(workflow_resume_note)

            workflow_stage_frame = QFrame(workflow_tab)
            workflow_stage_frame.setObjectName("KoyoriLearningWorkflowStepper")
            workflow_stage_frame.setStyleSheet(
                "QFrame#KoyoriLearningWorkflowStepper { background: #141b23; border: 1px solid #2a3747; border-radius: 12px; }"
            )
            workflow_stage_layout = QGridLayout(workflow_stage_frame)
            workflow_stage_layout.addWidget(QLabel("阶段", workflow_stage_frame), 0, 0)
            workflow_stage_layout.addWidget(QLabel("状态", workflow_stage_frame), 0, 1)
            workflow_stage_layout.addWidget(QLabel("说明", workflow_stage_frame), 0, 2)
            workflow_stage_widgets: list[tuple[QLabel, QLabel, QLabel]] = []
            for row_index in range(1, 7):
                name_label = QLabel("—", workflow_stage_frame)
                status_label = QLabel("—", workflow_stage_frame)
                summary_label = QLabel("", workflow_stage_frame)
                summary_label.setWordWrap(True)
                workflow_stage_layout.addWidget(name_label, row_index, 0)
                workflow_stage_layout.addWidget(status_label, row_index, 1)
                workflow_stage_layout.addWidget(summary_label, row_index, 2)
                workflow_stage_widgets.append((name_label, status_label, summary_label))
            workflow_stage_layout.setColumnStretch(2, 1)
            workflow_layout.addWidget(workflow_stage_frame)

            workflow_action_frame = QFrame(workflow_tab)
            workflow_action_frame.setObjectName("KoyoriLearningWorkflowNextAction")
            workflow_action_frame.setStyleSheet(
                "QFrame#KoyoriLearningWorkflowNextAction { background: #172019; border: 1px solid #36513c; border-radius: 12px; }"
            )
            workflow_action_layout = QVBoxLayout(workflow_action_frame)
            workflow_action_header = QLabel("下一步", workflow_action_frame)
            workflow_action_header.setStyleSheet("font-size: 16px; font-weight: 800; color: #e6f4e8;")
            workflow_action_layout.addWidget(workflow_action_header)
            workflow_action_summary = QLabel("—", workflow_action_frame)
            workflow_action_summary.setWordWrap(True)
            workflow_action_layout.addWidget(workflow_action_summary)
            workflow_mechanical_summary = QLabel("", workflow_action_frame)
            workflow_mechanical_summary.setWordWrap(True)
            workflow_mechanical_summary.setStyleSheet("color: #a9b8aa;")
            workflow_action_layout.addWidget(workflow_mechanical_summary)
            workflow_blockers = QLabel("", workflow_action_frame)
            workflow_blockers.setWordWrap(True)
            workflow_blockers.setStyleSheet("color: #d9b27a;")
            workflow_action_layout.addWidget(workflow_blockers)
            workflow_action_buttons = QHBoxLayout()
            workflow_prepare_button = QPushButton("自动准备并前往", workflow_action_frame)
            workflow_next_button = QPushButton("前往处理", workflow_action_frame)
            workflow_technical_button = QPushButton("技术详情", workflow_action_frame)
            workflow_action_buttons.addWidget(workflow_prepare_button)
            workflow_action_buttons.addWidget(workflow_next_button)
            workflow_action_buttons.addWidget(workflow_technical_button)
            workflow_action_buttons.addStretch(1)
            workflow_action_layout.addLayout(workflow_action_buttons)
            workflow_layout.addWidget(workflow_action_frame)

            workflow_read_warning = QLabel("", workflow_tab)
            workflow_read_warning.setWordWrap(True)
            workflow_read_warning.setStyleSheet("color: #d9b27a;")
            workflow_layout.addWidget(workflow_read_warning)

            workflow_technical_details = QPlainTextEdit(workflow_tab)
            workflow_technical_details.setReadOnly(True)
            workflow_technical_details.setMaximumBlockCount(1600)
            workflow_technical_details.setVisible(False)
            workflow_layout.addWidget(workflow_technical_details, 1)
            tabs.addTab(workflow_tab, "学习工作流")

            workflow_state: dict[str, Any] = {"projection": {}, "ui_model": {}, "mutation_outcome_unclear_subject_id": ""}

            def _render_learning_workflow(*, selected_subject_id: str = "") -> None:
                projection = workflow_state.get("projection", {})
                if not isinstance(projection, Mapping):
                    projection = {}
                ui_model = build_learning_workflow_ui_model(
                    projection,
                    selected_subject_id=selected_subject_id,
                )
                workflow_state["ui_model"] = ui_model

                selected = ui_model.get("selected_subject", {})
                if not isinstance(selected, Mapping):
                    selected = {}
                display_name = str(selected.get("display_name", "") or "")
                stage_rows = ui_model.get("stage_rows", [])
                if not isinstance(stage_rows, list):
                    stage_rows = []
                current_stage = next((row for row in stage_rows if isinstance(row, Mapping) and row.get("is_current")), {})
                if display_name:
                    workflow_identity.setText(" · ".join(filter(None, (display_name, current_stage.get("title"), current_stage.get("badge")))))
                    workflow_identity.setToolTip(f"{selected.get('current_stage', '—')} · {selected.get('workflow_state', '—')}")
                else:
                    workflow_identity.setText(str(ui_model.get("empty_summary", "") or "目前没有待处理的学习工作流。"))

                resume = ui_model.get("resume", {})
                if not isinstance(resume, Mapping):
                    resume = {}
                resume_stage = str(resume.get("resume_stage_id", "") or "")
                resume_reason = str(resume.get("selection_reason", "") or "")
                if resume_stage and resume_reason == "derived_restart_safe_resume_target":
                    workflow_resume_note.setText("已根据保存的学习记录定位到第一个未完成的阶段。")
                elif resume_stage:
                    workflow_resume_note.setText("已从学习记录中定位到当前阶段。")
                else:
                    workflow_resume_note.setText("")

                for index, widgets in enumerate(workflow_stage_widgets):
                    name_label, status_label, summary_label = widgets
                    if index < len(stage_rows) and isinstance(stage_rows[index], Mapping):
                        row = stage_rows[index]
                        prefix = "▶ " if bool(row.get("is_current", False)) else ""
                        name_label.setText(prefix + str(row.get("title", "") or "—"))
                        status_label.setText(str(row.get("badge", "") or "—"))
                        summary_label.setText(str(row.get("summary", "") or ""))
                        if bool(row.get("human_authority_required", False)):
                            status_label.setToolTip("这一阶段需要显式人工判断/授权；本页不会自动替你完成。")
                        else:
                            status_label.setToolTip("")
                    else:
                        name_label.setText("—")
                        status_label.setText("—")
                        summary_label.setText("")
                        status_label.setToolTip("")

                next_action = ui_model.get("next_action", {})
                if not isinstance(next_action, Mapping):
                    next_action = {}
                action_summary = str(next_action.get("summary", "") or "")
                authority_kind = str(next_action.get("authority_kind", "") or "")
                if action_summary:
                    suffix = " · 需要显式人工决定" if authority_kind == "human_judgment" else ""
                    workflow_action_summary.setText(action_summary + suffix)
                else:
                    workflow_action_summary.setText("目前没有需要你确认的操作。")
                workflow_next_button.setEnabled(bool(next_action.get("enabled", False)))
                workflow_next_button.setToolTip(
                    "前往当前能力对应的处理页面，保留人工审核与运行授权。"
                )
                mechanical_preparation = ui_model.get("mechanical_preparation", {})
                if not isinstance(mechanical_preparation, Mapping):
                    mechanical_preparation = {}
                unclear_subject_id = str(workflow_state.get("mutation_outcome_unclear_subject_id", "") or "")
                selected_subject_id_now = str(selected.get("workflow_subject_id", "") or "")
                mutation_outcome_unclear = bool(unclear_subject_id and unclear_subject_id == selected_subject_id_now)
                workflow_prepare_button.setVisible(bool(mechanical_preparation.get("enabled", False)))
                workflow_prepare_button.setEnabled(bool(mechanical_preparation.get("enabled", False)) and not mutation_outcome_unclear)
                if mutation_outcome_unclear:
                    workflow_next_button.setEnabled(False)
                    workflow_read_warning.setText(
                        "上次操作尚未确认，未自动重试。请稍候点击「刷新工作流」核对结果。"
                    )
                workflow_prepare_button.setText(
                    str(mechanical_preparation.get("button_label", "") or "自动准备并前往")
                )
                workflow_prepare_button.setToolTip(
                    "只完成当前阶段允许的准备工作，"
                    "不会代你判断动作含义、审核蓝图、发送真实输入或批准入库。"
                )

                mechanical = ui_model.get("mechanical_steps_before_human_action", [])
                if isinstance(mechanical, list) and mechanical:
                    labels = [str(item.get("label", "") or "") for item in mechanical if isinstance(item, Mapping)]
                    labels = [item for item in labels if item]
                    workflow_mechanical_summary.setText(
                        "下一步可准备：" + "；".join(labels)
                        if labels else ""
                    )
                else:
                    workflow_mechanical_summary.setText("")

                blockers = ui_model.get("blocking_reasons", [])
                if isinstance(blockers, list) and blockers:
                    workflow_blockers.setText(f"还有 {len(blockers)} 项条件未满足，展开技术详情可查看原因。")
                else:
                    workflow_blockers.setText("")

                read_failures = ui_model.get("read_failures", [])
                if isinstance(read_failures, list) and read_failures:
                    workflow_read_warning.setText("部分学习记录读取失败，暂时无法确认进度。请展开技术详情查看。")
                elif not mutation_outcome_unclear:
                    workflow_read_warning.setText("")

                workflow_technical_details.setPlainText(json_text(ui_model.get("technical_details", {})))

            def refresh_learning_workflow(*, explicit_user_refresh: bool = False) -> None:
                previous_id = str(workflow_subject_combo.currentData() or "")
                try:
                    projection = controller.learning_workflow_projection()
                except Exception as exc:
                    workflow_state["projection"] = {}
                    workflow_state["ui_model"] = {}
                    workflow_subject_combo.clear()
                    workflow_identity.setText(f"工作流读取失败：{type(exc).__name__}: {exc}")
                    workflow_action_summary.setText("不会根据读取失败猜测下一步。")
                    workflow_next_button.setEnabled(False)
                    workflow_technical_details.setPlainText("")
                    return
                workflow_state["projection"] = dict(projection)
                if explicit_user_refresh:
                    workflow_state["mutation_outcome_unclear_subject_id"] = ""
                ui_model = build_learning_workflow_ui_model(projection, selected_subject_id=previous_id)
                options = ui_model.get("subject_options", [])
                if not isinstance(options, list):
                    options = []
                selected = ui_model.get("selected_subject", {})
                selected_id = str(selected.get("workflow_subject_id", "") or "") if isinstance(selected, Mapping) else ""

                workflow_subject_combo.blockSignals(True)
                workflow_subject_combo.clear()
                selected_index = -1
                for index, option in enumerate(options):
                    if not isinstance(option, Mapping):
                        continue
                    subject_id = str(option.get("workflow_subject_id", "") or "")
                    workflow_subject_combo.addItem(str(option.get("label", "") or subject_id), subject_id)
                    if subject_id == selected_id:
                        selected_index = index
                workflow_subject_combo.blockSignals(False)
                if selected_index >= 0:
                    workflow_subject_combo.setCurrentIndex(selected_index)
                _render_learning_workflow(selected_subject_id=selected_id)

            def select_learning_workflow_subject() -> None:
                selected_id = str(workflow_subject_combo.currentData() or "")
                _render_learning_workflow(selected_subject_id=selected_id)

            def route_learning_workflow_next_action() -> None:
                subject_id = str(workflow_subject_combo.currentData() or "")
                if not subject_id:
                    return
                refresh_learning_workflow()
                _route_exact_workflow_subject_to_inspector(subject_id)

            def prepare_learning_workflow_mechanical_step() -> None:
                subject_id = str(workflow_subject_combo.currentData() or "")
                if not subject_id:
                    QMessageBox.information(dialog, "学习工作流", "当前没有可自动准备的能力。")
                    return
                try:
                    result = controller.prepare_learning_workflow_mechanical_step(
                        workflow_subject_id=subject_id
                    )
                except Exception as exc:
                    QMessageBox.critical(
                        dialog,
                        "准备失败",
                        f"{type(exc).__name__}: {exc}\n\n请展开技术详情核对记录，再决定下一步。",
                    )
                    refresh_learning_workflow()
                    return
                workflow_technical_details.setPlainText(json_text(result))
                executed = result.get("executed_step", {})
                step_id = str(executed.get("step_id", "") or "") if isinstance(executed, Mapping) else ""
                clarity = str(result.get("outcome_clarity", "") or "")
                if clarity == "OUTCOME_UNCLEAR":
                    workflow_state["mutation_outcome_unclear_subject_id"] = subject_id
                    refresh_learning_workflow()
                    QMessageBox.warning(
                        dialog,
                        "准备结果尚未确认",
                        "暂未收到后台确认，没有自动重试。\n\n"
                        "重新读取学习记录后，仍无法确认本次提交结果。"
                        "请稍后点击「刷新工作流」，避免重复提交。",
                    )
                    return
                if step_id:
                    if bool(result.get("recovered_from_durable_truth", False)):
                        tray.showMessage(
                            "コヨリ · 已核对记录并确认提交",
                            "上次回复中断，但已核实操作成功，没有重复提交。",
                            QSystemTrayIcon.MessageIcon.Information,
                            3400,
                        )
                    else:
                        tray.showMessage(
                            "コヨリ · 学习准备完成",
                            "准备完成。审核、真实输入与入库仍需你确认。",
                            QSystemTrayIcon.MessageIcon.Information,
                            2800,
                        )
                workflow_state["mutation_outcome_unclear_subject_id"] = ""
                refresh_learning_workflow()
                _route_exact_workflow_subject_to_inspector(subject_id)

            def toggle_learning_workflow_technical_details() -> None:
                visible = not workflow_technical_details.isVisible()
                workflow_technical_details.setVisible(visible)
                workflow_technical_button.setText("收起技术详情" if visible else "技术详情")

            def show_learning_mutation_exception(title: str, exc: Exception) -> None:
                """Never turn an ambiguous transport failure into a false durable failure claim."""
                if not is_ambiguous_learning_mutation_exception(exc):
                    QMessageBox.critical(dialog, title, f"{type(exc).__name__}: {exc}")
                    return
                subject_id = str(workflow_subject_combo.currentData() or "")
                if subject_id:
                    workflow_state["mutation_outcome_unclear_subject_id"] = subject_id
                refresh_learning_workflow()
                QMessageBox.warning(
                    dialog,
                    title.replace("失败", "结果未确认"),
                    "没有收到后台确认，无法判断提交是否成功。\n\n"
                    "不会自动重试需要人工授权的动作。已刷新学习进度，请先核对当前阶段。"
                    "如果仍无法确认，请稍后点击「刷新工作流」，避免重复提交。\n\n"
                    f"通信详情：{type(exc).__name__}: {exc}",
                )

            workflow_refresh.clicked.connect(lambda: refresh_learning_workflow(explicit_user_refresh=True))
            workflow_subject_combo.currentIndexChanged.connect(select_learning_workflow_subject)
            workflow_prepare_button.clicked.connect(prepare_learning_workflow_mechanical_step)
            workflow_next_button.clicked.connect(route_learning_workflow_next_action)
            workflow_technical_button.clicked.connect(toggle_learning_workflow_technical_details)

            # ------------------------------------------------------------------
            # 1) Overview / progress
            # ------------------------------------------------------------------
            overview, overview_layout = make_scrollable_inspector_page()
            overview_summary = QLabel("正在读取学习进度…", overview)
            overview_summary.setWordWrap(True)
            overview_summary.setStyleSheet("font-weight: 700; color: #dce8f5;")
            overview_layout.addWidget(overview_summary)
            overview_json = QPlainTextEdit(overview)
            overview_json.setReadOnly(True)
            overview_json.setMaximumBlockCount(1200)
            overview_json.setMinimumHeight(180)
            overview_json.setMaximumHeight(420)
            overview_details = QPushButton("显示技术详情", overview)
            overview_details.setCheckable(True)
            overview_json.hide()
            overview_details.toggled.connect(overview_json.setVisible)
            overview_layout.addWidget(overview_json)
            overview_buttons = QHBoxLayout()
            overview_refresh = QPushButton("刷新全部状态", overview)
            overview_blueprint = QPushButton("打开蓝图工作台", overview)
            overview_buttons.addWidget(overview_refresh)
            overview_buttons.addWidget(overview_blueprint)
            overview_buttons.addWidget(overview_details)
            overview_buttons.addStretch(1)
            overview_layout.addLayout(overview_buttons)
            overview_layout.addStretch(1)
            tabs.addTab(overview, "① 总览 / 下一步")

            def refresh_pipeline() -> dict[str, Any]:
                try:
                    snapshot = controller.graduation_pipeline_snapshot()
                except Exception as exc:
                    overview_summary.setText(f"读取失败：{type(exc).__name__}: {exc}")
                    overview_json.setPlainText("")
                    return {}
                overview_json.setPlainText(json_text(snapshot))
                facets = snapshot.get("facets", {}) if isinstance(snapshot, Mapping) else {}

                def result(name: str) -> dict[str, Any]:
                    item = facets.get(name, {}) if isinstance(facets, Mapping) else {}
                    if isinstance(item, Mapping) and item.get("ok") and isinstance(item.get("result"), Mapping):
                        return dict(item["result"])
                    return {}

                projection = result("learning_projection")
                reviews = result("grounding_reviews")
                candidate_status = result("candidate_status")
                pending_candidate = result("candidate_pending")
                admission_status = result("admission_status")
                pending_admission = result("admission_pending")

                source_count = int(projection.get("source_count", 0) or 0)
                batch_size = int(projection.get("automatic_batch_size", 3) or 3)
                largest_ready_cohort = int(projection.get("largest_ready_cohort_size", 0) or 0)
                projection_failed_count = int(projection.get("projection_failed_count", 0) or 0)
                pending_review_count = int(reviews.get("pending_request_count", 0) or 0)
                candidate_count = int(pending_candidate.get("candidate_count", 0) or 0)
                ready_admission = int(pending_admission.get("undecided_admission_ready_count", 0) or 0)
                installed = int(admission_status.get("library_membership_install_count", 0) or 0)
                armed = int(candidate_status.get("armed_verification_count", 0) or 0)
                complete = int(candidate_status.get("evidence_complete_arm_count", 0) or 0)

                if installed > 0:
                    next_text = "已有能力安装到能力库。可在第 ⑤ 步检查能否用于当前目标。"
                elif ready_admission > 0:
                    next_text = "有通过验证的候选能力。请到第 ④ 步核对证据并决定是否入库。"
                elif candidate_count > 0:
                    next_text = (
                        f"已有 {candidate_count} 个候选动作。请到第 ③ 步确认动作和审核草稿，再到第 ④ 步验证。"
                        f" 已授权验证 {armed} 项，证据齐备 {complete} 项。"
                    )
                elif pending_review_count > 0:
                    next_text = f"还有 {pending_review_count} 项动作含义等待确认，请到第 ② 步处理。"
                elif largest_ready_cohort < batch_size:
                    failure_suffix = (
                        f" 另有 {projection_failed_count} 条证据未能读取，不计入示教次数。"
                        if projection_failed_count > 0 else ""
                    )
                    next_text = (
                        f"相同意图的示教最多已有 {largest_ready_cohort}/{batch_size} 次，共 {source_count} 条证据。"
                        "请保持示教意图一致，等界面显示「正在录制」再操作，结束后提交。"
                        + failure_suffix
                    )
                else:
                    next_text = (
                        f"相同意图的示教已有 {largest_ready_cohort}/{batch_size} 次，暂时没有可处理的候选。"
                        "请稍后刷新，仍无变化时可查看技术详情。"
                    )
                overview_summary.setText(next_text)
                return snapshot

            overview_refresh.clicked.connect(refresh_pipeline)
            overview_blueprint.clicked.connect(lambda: self._launch_surface("Blueprint Studio", controller.launch_blueprint_studio))

            # ------------------------------------------------------------------
            # 2) GR1 Human Grounding Review
            # ------------------------------------------------------------------
            grounding, grounding_layout = make_scrollable_inspector_page()
            queue_state = QLabel("正在读取示教与旁观学习的待审核记录…", grounding)
            queue_state.setWordWrap(True)
            queue_state.setStyleSheet("font-weight: 700; color: #d9e5f3;")
            grounding_layout.addWidget(queue_state)
            request_picker = QComboBox(grounding)
            request_picker.setToolTip("统一显示 Human Demonstration GR1 与 Ambient LS4 待审核请求；默认最新请求。")
            grounding_layout.addWidget(request_picker)
            context_view = QPlainTextEdit(grounding)
            context_view.setReadOnly(True)
            context_view.setPlaceholderText("待审核证据上下文")
            context_view.setMinimumHeight(180)
            context_view.setMaximumHeight(320)
            grounding_layout.addWidget(context_view)
            gr_form = QGridLayout()
            label_edit = QLineEdit(grounding)
            transition_edit = QLineEdit(grounding)
            before_edit = QLineEdit(grounding)
            after_edit = QLineEdit(grounding)
            notes_edit = QLineEdit(grounding)
            label_edit.setPlaceholderText("用简短的名称说明动作，例如打开面板")
            transition_edit.setPlaceholderText("说明操作前后发生的变化")
            before_edit.setPlaceholderText("动作前的状态（可选）")
            after_edit.setPlaceholderText("动作后的状态（可选）")
            notes_edit.setPlaceholderText("人工备注（拒绝时必填）")
            for row, (name, widget) in enumerate((
                ("动作含义", label_edit), ("动作描述", transition_edit),
                ("操作前", before_edit), ("操作后", after_edit), ("备注", notes_edit),
            )):
                gr_form.addWidget(QLabel(name, grounding), row, 0)
                gr_form.addWidget(widget, row, 1)
            grounding_layout.addLayout(gr_form)
            gr_buttons = QHBoxLayout()
            gr_refresh = QPushButton("刷新队列", grounding)
            gr_grounded = QPushButton("确认动作含义", grounding)
            gr_defer = QPushButton("稍后处理", grounding)
            gr_reject = QPushButton("拒绝并注明原因", grounding)
            gr_reject.setToolTip("Reject 只提交人工 Notes；Semantic/Transition/Before/After 会自动清空。")
            gr_defer.setToolTip("Defer 不提交任何语义或备注文本。")
            gr_buttons.addWidget(gr_refresh)
            gr_buttons.addStretch(1)
            gr_buttons.addWidget(gr_defer)
            gr_buttons.addWidget(gr_reject)
            gr_buttons.addWidget(gr_grounded)
            grounding_layout.addLayout(gr_buttons)
            tabs.addTab(grounding, "② 确认动作含义")
            current_review: dict[str, Any] = {}
            review_candidates: list[dict[str, Any]] = []

            def apply_grounding_selection(index: int) -> None:
                nonlocal current_review
                previous_request_id = str(current_review.get("request_id", "") or "")
                if index < 0 or index >= len(review_candidates):
                    current_review = {}
                    context_view.setPlainText("")
                    return
                selected = review_candidates[index]
                selected_request_id = str(selected.get("request_id", "") or "")
                if previous_request_id and selected_request_id != previous_request_id:
                    # Never leak text entered for one human decision into another
                    # request (especially Grounded text into a later Reject).
                    label_edit.clear(); transition_edit.clear(); before_edit.clear(); after_edit.clear(); notes_edit.clear()
                current_review = {
                    "request_id": str(selected.get("request_id", "") or ""),
                    "core_id": str(selected.get("subject_id", "") or ""),
                    "source_kind": str(selected.get("source_kind", "") or ""),
                }
                queue_state.setText(
                    f"待审核 {len(review_candidates)} 项 · {request_picker.currentText()} · "
                    "请核对动作前后的变化。"
                )
                context_view.setPlainText(json_text(selected.get("context", {})))

            def refresh_grounding_queue() -> None:
                nonlocal current_review, review_candidates
                previous_request_id = str(current_review.get("request_id", "") or "")
                try:
                    pending = controller.grounding_review_pending(limit=100)
                except Exception as exc:
                    current_review = {}
                    review_candidates = []
                    request_picker.clear()
                    queue_state.setText(f"读取失败：{type(exc).__name__}: {exc}")
                    context_view.setPlainText("")
                    return
                review_candidates = _grounding_review_candidates(pending)
                request_picker.blockSignals(True)
                request_picker.clear()
                for candidate in review_candidates:
                    request_picker.addItem(
                        f"{'旁观学习' if candidate['source_kind'] == 'ambient_stable_recurrence_pattern' else '人工示教'} · {candidate['request_id']}",
                        candidate.get("request_id", ""),
                    )
                request_picker.blockSignals(False)
                if not review_candidates:
                    current_review = {}
                    projection = {}
                    try:
                        projection = controller.learning_projection_status()
                    except Exception:
                        pass
                    queue_state.setText(
                        f"待审核：0 · 后台待处理 {int(pending.get('pending_request_count', 0) or 0)} · "
                        f"已收集演示 {int(projection.get('source_count', 0) or 0)}/{int(projection.get('automatic_batch_size', 3) or 3)}。"
                        "当前统一队列没有可提交项。"
                    )
                    context_view.setPlainText("")
                    return
                selected_index = 0
                if previous_request_id:
                    for idx, candidate in enumerate(review_candidates):
                        if str(candidate.get("request_id", "") or "") == previous_request_id:
                            selected_index = idx
                            break
                request_picker.setCurrentIndex(selected_index)
                apply_grounding_selection(selected_index)

            def submit_grounding_review(disposition: str) -> None:
                if not current_review.get("request_id") or not current_review.get("core_id"):
                    QMessageBox.information(dialog, "没有待审核项", "当前没有可提交的动作审核记录。")
                    return
                try:
                    fields = _grounding_review_submission_fields(
                        disposition,
                        semantic_label=label_edit.text(),
                        transition_description=transition_edit.text(),
                        before_description=before_edit.text(),
                        after_description=after_edit.text(),
                        notes=notes_edit.text(),
                    )
                    controller.submit_grounding_review(
                        request_id=current_review["request_id"],
                        stable_recurrence_core_candidate_id=current_review["core_id"],
                        review_disposition=disposition,
                        **fields,
                    )
                except ValueError as exc:
                    if str(exc) == "KOYORI_GROUNDING_REVIEW_REJECT_NOTES_REQUIRED":
                        QMessageBox.information(dialog, "请填写拒绝原因", "拒绝前请填写备注，动作含义等字段会被忽略并清空。")
                        return
                    QMessageBox.critical(dialog, "动作审核提交失败", f"{type(exc).__name__}: {exc}")
                    return
                except Exception as exc:
                    show_learning_mutation_exception("动作审核提交失败", exc)
                    return
                tray.showMessage("コヨリ · 动作审核", "已提交本次审核决定。", QSystemTrayIcon.MessageIcon.Information, 2500)
                label_edit.clear(); transition_edit.clear(); before_edit.clear(); after_edit.clear(); notes_edit.clear()
                refresh_grounding_queue(); refresh_pipeline(); refresh_learning_workflow()

            request_picker.currentIndexChanged.connect(apply_grounding_selection)
            gr_refresh.clicked.connect(refresh_grounding_queue)
            gr_grounded.clicked.connect(lambda: submit_grounding_review("grounded"))
            gr_defer.clicked.connect(lambda: submit_grounding_review("defer"))
            gr_reject.clicked.connect(lambda: submit_grounding_review("reject"))

            # ------------------------------------------------------------------
            # 3) HD10C Grounding + HD10D explicit review
            # ------------------------------------------------------------------
            candidate_tab, candidate_layout = make_scrollable_inspector_page()
            candidate_header = QLabel("如果没有候选动作，请先回第 ② 步确认动作含义。", candidate_tab)
            candidate_header.setWordWrap(True)
            candidate_header.setStyleSheet("font-weight: 700; color: #d9e5f3;")
            candidate_layout.addWidget(candidate_header)

            candidate_combo_row = QHBoxLayout()
            candidate_combo = QComboBox(candidate_tab)
            candidate_refresh = QPushButton("刷新候选动作", candidate_tab)
            candidate_combo_row.addWidget(candidate_combo, 1)
            candidate_combo_row.addWidget(candidate_refresh)
            candidate_layout.addLayout(candidate_combo_row)

            candidate_prefill_note = QLabel(
                "请确认哪个可观察到的变化代表动作成功。详细条件可在高级设置中核对。",
                candidate_tab,
            )
            candidate_prefill_note.setWordWrap(True)
            candidate_prefill_note.setStyleSheet("color: #8493a6;")
            candidate_layout.addWidget(candidate_prefill_note)

            project_context_note = QLabel("正在读取项目的观察配置、窗口和适用环境…", candidate_tab)
            project_context_note.setWordWrap(True)
            project_context_note.setStyleSheet(
                "color: #b8d8c4; background: #172019; border: 1px solid #36513c; "
                "border-radius: 8px; padding: 7px;"
            )
            candidate_layout.addWidget(project_context_note)

            transition_frame = QFrame(candidate_tab)
            transition_frame.setObjectName("KoyoriLearningSemanticTransitionPicker")
            transition_frame.setStyleSheet(
                "QFrame#KoyoriLearningSemanticTransitionPicker { background: #141b23; "
                "border: 1px solid #2a3747; border-radius: 10px; }"
            )
            transition_layout = QVBoxLayout(transition_frame)
            transition_title = QLabel("确认成功变化", transition_frame)
            transition_title.setStyleSheet("font-weight: 800; color: #edf6ff;")
            transition_layout.addWidget(transition_title)
            transition_help = QLabel(
                "1）把游戏恢复到动作前状态并读取；2）做一次这个动作；3）读取动作后状态；"
                "这里只列出项目同一观察配置下的实际变化。请选择能证明动作成功的变化。",
                transition_frame,
            )
            transition_help.setWordWrap(True)
            transition_help.setStyleSheet("color: #9eacbd;")
            transition_layout.addWidget(transition_help)
            transition_capture_row = QHBoxLayout()
            capture_before = QPushButton("① 读取动作前状态", transition_frame)
            capture_after = QPushButton("② 读取动作后状态", transition_frame)
            transition_capture_row.addWidget(capture_before)
            transition_capture_row.addWidget(capture_after)
            transition_layout.addLayout(transition_capture_row)
            transition_combo = QComboBox(transition_frame)
            transition_combo.setPlaceholderText("读取前后状态后，这里会列出发生变化的正式事实")
            transition_layout.addWidget(transition_combo)
            transition_apply = QPushButton("确认：这个变化代表动作成功", transition_frame)
            transition_apply.setEnabled(False)
            transition_layout.addWidget(transition_apply)
            transition_status = QLabel("尚未读取前后状态。", transition_frame)
            transition_status.setWordWrap(True)
            transition_status.setStyleSheet("color: #8fb6d9;")
            transition_layout.addWidget(transition_status)
            candidate_layout.addWidget(transition_frame)

            ordinary_candidate_actions = QHBoxLayout()
            make_grounding = QPushButton("准备语义审核", candidate_tab)
            submit_hd10c = QPushButton("确认并提交语义", candidate_tab)
            make_review = QPushButton("准备实现审核", candidate_tab)
            submit_hd10d = QPushButton("确认实现审核", candidate_tab)
            ordinary_candidate_actions.addWidget(make_grounding)
            ordinary_candidate_actions.addWidget(submit_hd10c)
            ordinary_candidate_actions.addWidget(make_review)
            ordinary_candidate_actions.addWidget(submit_hd10d)
            candidate_layout.addLayout(ordinary_candidate_actions)

            candidate_advanced_toggle = QPushButton("高级 / 技术字段", candidate_tab)
            candidate_advanced_toggle.setCheckable(True)
            candidate_layout.addWidget(candidate_advanced_toggle)

            candidate_advanced_frame = QFrame(candidate_tab)
            candidate_advanced_layout = QVBoxLayout(candidate_advanced_frame)
            candidate_context = QPlainTextEdit(candidate_advanced_frame)
            candidate_context.setReadOnly(True)
            candidate_context.setMaximumHeight(150)
            candidate_advanced_layout.addWidget(candidate_context)
            candidate_observation = QPlainTextEdit(candidate_advanced_frame)
            candidate_observation.setReadOnly(True)
            candidate_observation.setMaximumHeight(140)
            candidate_observation.setPlaceholderText("技术详情：最近一次 Candidate observation / SceneState")
            candidate_advanced_layout.addWidget(candidate_observation)

            quick = QGridLayout()
            capability_id_edit = QLineEdit(candidate_advanced_frame)
            intent_family_edit = QLineEdit(candidate_advanced_frame)
            env_contract_edit = QLineEdit(candidate_advanced_frame)
            learning_scope_edit = QLineEdit(candidate_advanced_frame)
            learning_scope_edit.setPlaceholderText("可选；毕业复用建议留空，避免把能力锁死到某个旧 Goal scope")
            composition_family_edit = QLineEdit(candidate_advanced_frame); composition_family_edit.setText("ui_interaction")
            scene_path_edit = QLineEdit(candidate_advanced_frame)
            before_expected_edit = QLineEdit(candidate_advanced_frame)
            after_expected_edit = QLineEdit(candidate_advanced_frame)
            side_policy_combo = QComboBox(candidate_advanced_frame); side_policy_combo.addItems(["SEND_INPUT", "OBSERVE"])
            for row, (name, widget) in enumerate((
                ("Capability ID", capability_id_edit), ("Intent family", intent_family_edit),
                ("Environment contract", env_contract_edit), ("Learning scope", learning_scope_edit),
                ("Composition family", composition_family_edit), ("Scene path", scene_path_edit),
                ("Before expected", before_expected_edit), ("After expected", after_expected_edit),
                ("Side-effect policy", side_policy_combo),
            )):
                quick.addWidget(QLabel(name, candidate_advanced_frame), row // 2, (row % 2) * 2)
                quick.addWidget(widget, row // 2, (row % 2) * 2 + 1)
            candidate_advanced_layout.addLayout(quick)

            advanced_candidate_actions = QHBoxLayout()
            candidate_observe = QPushButton("读取当前场景状态", candidate_advanced_frame)
            reset_authoring = QPushButton("重置动作含义与实现审核…", candidate_advanced_frame)
            advanced_candidate_actions.addWidget(candidate_observe)
            advanced_candidate_actions.addWidget(reset_authoring)
            candidate_advanced_layout.addLayout(advanced_candidate_actions)

            editors = QHBoxLayout()
            grounding_editor = QPlainTextEdit(candidate_advanced_frame)
            grounding_editor.setPlaceholderText("Advanced · HD10C resolutions JSON")
            review_editor = QPlainTextEdit(candidate_advanced_frame)
            review_editor.setPlaceholderText("Advanced · HD10D reviews JSON")
            editors.addWidget(grounding_editor, 1)
            editors.addWidget(review_editor, 1)
            candidate_advanced_layout.addLayout(editors, 1)
            candidate_advanced_frame.setVisible(False)
            candidate_layout.addWidget(candidate_advanced_frame)

            candidate_advanced_toggle.toggled.connect(candidate_advanced_frame.setVisible)

            tabs.addTab(candidate_tab, "③ 审核动作与蓝图草稿")
            candidate_state: dict[str, Any] = {
                "source_set_hash": "",
                "candidates": [],
                "ambient_realization_candidates": [],
                "selected_proposal_id": "",
                "before_observation": {},
                "after_observation": {},
                "declared_scene_paths": [],
                "transition_choices": [],
            }

            def selected_candidate() -> dict[str, Any]:
                items = candidate_state.get("candidates", [])
                index = candidate_combo.currentIndex()
                if isinstance(items, list) and 0 <= index < len(items) and isinstance(items[index], Mapping):
                    return dict(items[index])
                return {}

            def render_project_learning_context() -> None:
                observation_path = str(
                    learning_project_context.get("observation_blueprint_path", "") or ""
                ).strip()
                window_ready = bool(
                    learning_project_context.get("window_target_ready", False)
                )
                environment = (
                    dict(learning_project_context.get("environment", {}) or {})
                    if isinstance(learning_project_context.get("environment"), Mapping)
                    else {}
                )
                env_status = str(environment.get("status", "MISSING") or "MISSING")
                if not learning_project_context.get("available", False):
                    text = "无法读取当前项目。请核对观察配置、窗口和适用环境。"
                else:
                    bits = [
                        "观察配置已复用" if observation_path else "缺少观察配置",
                        "游戏窗口已准备" if window_ready else "游戏窗口未准备",
                    ]
                    if env_status == "READY":
                        bits.append("已沿用蓝图声明的适用环境")
                    elif env_status == "CONFLICT":
                        bits.append("适用环境存在冲突，需要处理")
                    else:
                        bits.append("尚未找到正式适用环境契约")
                    text = "当前项目：" + " · ".join(bits)
                project_context_note.setText(text)

            def render_candidate_selection() -> None:
                item = selected_candidate()
                candidate_context.setPlainText(json_text(item) if item else "")
                render_project_learning_context()
                if not item:
                    candidate_prefill_note.setText(
                        "请先完成演示并确认动作含义，再从实际变化中选择成功条件。"
                    )
                    transition_combo.clear()
                    transition_apply.setEnabled(False)
                    return

                proposal_id = str(item.get("source_capability_candidate_proposal_id", "") or "")
                resolution_id = str(item.get("hd10c_resolution_id", "") or "")
                ambient_candidate = find_exact_ambient_realization_candidate(
                    candidate_state.get("ambient_realization_candidates", []),
                    proposal_id=proposal_id,
                    resolution_id=resolution_id,
                )
                prefill = build_candidate_authoring_prefill(
                    item, ambient_realization_candidate=ambient_candidate
                )
                previous_proposal_id = str(candidate_state.get("selected_proposal_id", "") or "")
                candidate_changed = proposal_id != previous_proposal_id
                if candidate_changed:
                    candidate_state["selected_proposal_id"] = proposal_id
                    candidate_state["before_observation"] = {}
                    candidate_state["after_observation"] = {}
                    candidate_state["declared_scene_paths"] = []
                    candidate_state["transition_choices"] = []
                    transition_combo.clear()
                    transition_apply.setEnabled(False)
                    transition_status.setText("尚未读取此候选动作的动作前 / 动作后状态。")
                    capability_id_edit.setText(str(prefill.get("capability_id", "") or ""))
                    intent_family_edit.setText(str(prefill.get("intent_family", "") or ""))

                    existing_environment = str(
                        prefill.get("environment_contract_id", "") or ""
                    ).strip()
                    project_environment = (
                        dict(learning_project_context.get("environment", {}) or {})
                        if isinstance(learning_project_context.get("environment"), Mapping)
                        else {}
                    )
                    if (
                        not existing_environment
                        and str(project_environment.get("status", "") or "") == "READY"
                    ):
                        existing_environment = str(
                            project_environment.get("environment_contract_id", "") or ""
                        ).strip()
                    env_contract_edit.setText(existing_environment)

                    learning_scope_edit.clear()
                    composition_family_edit.setText(str(prefill.get("composition_family", "ui_interaction") or "ui_interaction"))
                    scene_path_edit.setText(str(prefill.get("scene_path", "") or ""))
                    before_expected_edit.setText(str(prefill.get("before_expected_text", "") or ""))
                    after_expected_edit.setText(str(prefill.get("after_expected_text", "") or ""))
                    side_policy = str(prefill.get("side_effect_policy", "SEND_INPUT") or "SEND_INPUT")
                    side_index = side_policy_combo.findText(side_policy)
                    if side_index >= 0:
                        side_policy_combo.setCurrentIndex(side_index)

                grounded_flag = bool(item.get("hd10c_grounded", False))
                before_literal = str(item.get("candidate_precondition_normalized_human_literal", "") or "")
                after_literal = str(item.get("candidate_post_effect_normalized_human_literal", "") or "")
                human_intent = str(prefill.get("intent_family", "") or "").strip()
                candidate_header.setText(
                    (
                        f"当前动作候选：{human_intent}"
                        if human_intent
                        else "当前动作候选：等待确认动作含义"
                    )
                    + (" · 语义已确认" if grounded_flag else " · 还需要你确认成功变化")
                )

                typed = bool(prefill.get("typed_transition_prefill_available", False))
                env_ready = bool(env_contract_edit.text().strip())
                source_bits: list[str] = []
                if human_intent:
                    source_bits.append(f"动作含义：{human_intent}")
                if env_ready:
                    source_bits.append("适用环境：已准备")
                if typed and scene_path_edit.text().strip():
                    source_bits.append(
                        "已有可信 typed transition："
                        + semantic_fact_human_label(scene_path_edit.text().strip())
                        + " "
                        + before_expected_edit.text().strip()
                        + " → "
                        + after_expected_edit.text().strip()
                    )
                if not typed:
                    source_bits.append(
                        "动作前后的文字描述只作参考，请手动选择成功条件"
                    )
                candidate_prefill_note.setText("；".join(source_bits) + "。")

                if before_literal or after_literal:
                    candidate_context.appendPlainText(
                        "\nHuman reference: "
                        + repr(before_literal)
                        + " -> "
                        + repr(after_literal)
                    )

            def refresh_candidates() -> None:
                nonlocal candidate_state
                try:
                    pending = controller.candidate_pending_grounding()
                except Exception as exc:
                    candidate_state = {
                        "source_set_hash": "",
                        "candidates": [],
                        "ambient_realization_candidates": [],
                        "selected_proposal_id": "",
                        "before_observation": {},
                        "after_observation": {},
                        "declared_scene_paths": [],
                        "transition_choices": [],
                    }
                    candidate_combo.clear(); candidate_context.setPlainText("")
                    candidate_header.setText(f"候选动作状态读取失败：{type(exc).__name__}: {exc}")
                    return
                candidates = pending.get("candidates", [])
                if not isinstance(candidates, list):
                    candidates = []
                try:
                    ambient_payload = controller.ambient_realization_candidates()
                    ambient_candidates = ambient_payload.get("candidates", [])
                    if not isinstance(ambient_candidates, list):
                        ambient_candidates = []
                except Exception:
                    ambient_candidates = []
                preserved = {
                    "selected_proposal_id": str(candidate_state.get("selected_proposal_id", "") or ""),
                    "before_observation": dict(candidate_state.get("before_observation", {}) or {}),
                    "after_observation": dict(candidate_state.get("after_observation", {}) or {}),
                    "declared_scene_paths": list(candidate_state.get("declared_scene_paths", []) or []),
                    "transition_choices": list(candidate_state.get("transition_choices", []) or []),
                }
                candidate_state = {
                    "source_set_hash": str(pending.get("source_set_hash", "") or ""),
                    "candidates": candidates,
                    "ambient_realization_candidates": ambient_candidates,
                    **preserved,
                }
                candidate_combo.blockSignals(True)
                candidate_combo.clear()
                for index, item in enumerate(candidates):
                    if not isinstance(item, Mapping):
                        continue
                    proposal = str(item.get("source_capability_candidate_proposal_id", "") or "")
                    label = str(
                        (list(item.get("human_semantic_labels", []) or []) or ["动作候选"])[0]
                    )
                    candidate_combo.addItem(
                        f"#{index + 1} {label} · "
                        + ("语义已确认" if bool(item.get("hd10c_grounded", False)) else "待确认")
                    )
                candidate_combo.blockSignals(False)
                if not candidates:
                    candidate_header.setText("当前没有候选动作。请继续示教并确认动作含义，然后刷新。")
                    candidate_context.setPlainText("")
                else:
                    candidate_combo.setCurrentIndex(0)
                    render_candidate_selection()

            def refresh_candidate_observation() -> None:
                try:
                    observed = controller.observe_fresh_once()
                except Exception as exc:
                    candidate_observation.setPlainText(f"读取失败：{type(exc).__name__}: {exc}")
                    return
                candidate_observation.setPlainText(json_text(observed))

            def _prepare_project_semantic_observation() -> tuple[str, list[str]]:
                observation_path = str(
                    learning_project_context.get("observation_blueprint_path", "") or ""
                ).strip()
                if not observation_path:
                    raise RuntimeError(
                        "当前项目缺少观察蓝图，请先在项目中准备观察配置。"
                    )
                if not bool(learning_project_context.get("window_target_ready", False)):
                    raise RuntimeError(
                        "当前项目的游戏窗口尚未就绪，请先在项目中登记并绑定窗口。"
                    )
                inspection = controller.inspect_gameplay_observation_blueprint(
                    source_blueprint_path=observation_path,
                )
                declared = [
                    str(value or "").strip()
                    for value in list(
                        inspection.get("declared_semantic_scene_paths", []) or []
                    )
                    if str(value or "").strip()
                ]
                if not declared:
                    raise RuntimeError(
                        "当前项目没有可用来确认动作结果的观察项。"
                    )
                controller.configure_observation(
                    source_blueprint_path=observation_path,
                    mode="ON_DEMAND",
                )
                candidate_state["declared_scene_paths"] = declared
                return observation_path, declared

            def _render_transition_choices(observation_path: str) -> None:
                before = dict(candidate_state.get("before_observation", {}) or {})
                after = dict(candidate_state.get("after_observation", {}) or {})
                projection = project_semantic_transition_choices(
                    declared_scene_paths=list(
                        candidate_state.get("declared_scene_paths", []) or []
                    ),
                    before_observation=before,
                    after_observation=after,
                    expected_source_blueprint_path=observation_path,
                )
                choices = [
                    dict(item)
                    for item in list(projection.get("choices", []) or [])
                    if isinstance(item, Mapping)
                ]
                candidate_state["transition_choices"] = choices
                transition_combo.clear()
                for item in choices:
                    transition_combo.addItem(
                        f"{str(item.get('label', '') or '可观察事实')}："
                        f"{scalar_edit_text(item.get('before_expected'))} → "
                        f"{scalar_edit_text(item.get('after_expected'))}",
                        item,
                    )
                transition_apply.setEnabled(bool(choices))
                if choices:
                    transition_status.setText(
                        f"有 {len(choices)} 项观察结果发生变化。请亲自选择并确认成功条件，Koyori 不会自动替你决定。"
                    )
                elif projection.get("ready") is True:
                    transition_status.setText(
                        "两次读取都成功，但观察项没有可用变化。请核实动作是否发生，或先补充观察项。"
                    )
                else:
                    transition_status.setText(
                        "前后观察的来源或时效不符合要求，无法比较。请重新读取。"
                    )

            def capture_candidate_transition(which: str) -> None:
                try:
                    observation_path, _declared = _prepare_project_semantic_observation()
                    observed = controller.observe_fresh_once()
                except Exception as exc:
                    QMessageBox.warning(
                        dialog,
                        "读取动作状态",
                        f"{type(exc).__name__}: {exc}",
                    )
                    return
                if observed.get("ok") is not True:
                    QMessageBox.warning(
                        dialog,
                        "读取动作状态",
                        str(observed.get("reason", "OBSERVATION_FAILED") or "OBSERVATION_FAILED"),
                    )
                    return
                if which == "before":
                    candidate_state["before_observation"] = dict(observed)
                    candidate_state["after_observation"] = {}
                    candidate_state["transition_choices"] = []
                    transition_combo.clear()
                    transition_apply.setEnabled(False)
                    transition_status.setText(
                        "动作前状态已读取。现在在游戏里做一次要教的动作，然后点击“读取动作后状态”。"
                    )
                elif which == "after":
                    if not candidate_state.get("before_observation"):
                        QMessageBox.information(
                            dialog,
                            "读取动作状态",
                            "请先读取动作前状态。",
                        )
                        return
                    candidate_state["after_observation"] = dict(observed)
                    _render_transition_choices(observation_path)
                candidate_observation.setPlainText(
                    json_text(
                        {
                            "before": candidate_state.get("before_observation", {}),
                            "after": candidate_state.get("after_observation", {}),
                        }
                    )
                )

            def apply_selected_transition_choice() -> None:
                data = transition_combo.currentData()
                choice = dict(data) if isinstance(data, Mapping) else {}
                if not choice:
                    QMessageBox.information(dialog, "确认成功变化", "请先选择一个变化。")
                    return
                scene_path_edit.setText(str(choice.get("scene_path", "") or ""))
                before_expected_edit.setText(
                    scalar_edit_text(choice.get("before_expected"))
                )
                after_expected_edit.setText(
                    scalar_edit_text(choice.get("after_expected"))
                )
                transition_status.setText(
                    "已由你确认：“"
                    + str(choice.get("label", "这个事实") or "这个事实")
                    + "”的变化代表动作成功。对应条件已填入高级设置，请核对后提交。"
                )

            def generate_grounding_template() -> None:
                item = selected_candidate()
                if not item:
                    QMessageBox.information(dialog, "没有候选动作", "请先刷新候选动作。如果列表仍为空，请继续示教和审核。")
                    return
                intent = intent_family_edit.text().strip()
                capability = capability_id_edit.text().strip()
                environment_contract = env_contract_edit.text().strip()
                scene_path = scene_path_edit.text().strip()
                if not intent:
                    QMessageBox.warning(
                        dialog,
                        "语义审核",
                        "请先到第 ② 步确认这个动作的含义。",
                    )
                    return
                if not environment_contract:
                    environment = (
                        dict(learning_project_context.get("environment", {}) or {})
                        if isinstance(learning_project_context.get("environment"), Mapping)
                        else {}
                    )
                    status_name = str(environment.get("status", "MISSING") or "MISSING")
                    detail = (
                        "当前项目有多个不同的适用环境。"
                        if status_name == "CONFLICT"
                        else "当前项目的试跑或观察蓝图还没有明确唯一的适用环境。"
                    )
                    QMessageBox.warning(
                        dialog,
                        "适用环境还没准备好",
                        detail
                        + "系统不会自动填写缺失的环境编号。请核对项目配置，或展开「高级 / 技术字段」手动选择。",
                    )
                    return
                if not scene_path:
                    QMessageBox.warning(
                        dialog,
                        "还没有确认成功变化",
                        "请先读取动作前状态和动作后状态，然后选择“哪个变化代表动作成功”。",
                    )
                    return
                if not capability and intent:
                    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in intent)
                    capability = f"learned.capability.{safe}"
                    capability_id_edit.setText(capability)
                try:
                    template = controller.build_hd10c_grounding_template(
                        candidate=item,
                        capability_id=capability,
                        intent_family=intent,
                        environment_contract_id=environment_contract,
                        learning_scope_id=learning_scope_edit.text().strip(),
                        composition_family=composition_family_edit.text().strip(),
                        scene_path=scene_path,
                        before_expected=parse_scalar(before_expected_edit.text()),
                        after_expected=parse_scalar(after_expected_edit.text()),
                        side_effect_policy=side_policy_combo.currentText().strip(),
                    )
                except Exception as exc:
                    show_learning_mutation_exception("语义审核准备失败", exc)
                    return
                grounding_editor.setPlainText(json_text(template))
                transition_status.setText(
                    "已根据你确认的变化准备审核内容。点击「确认并提交语义」才会保存。"
                )

            def do_submit_hd10c() -> None:
                item = selected_candidate(); resolutions = parse_json_object(grounding_editor, "HD10C Grounding")
                if not item:
                    return
                if resolutions is None or not grounding_editor.toPlainText().strip():
                    QMessageBox.information(
                        dialog,
                        "确认语义",
                        "请先点击“准备语义审核”。",
                    )
                    return
                try:
                    result = controller.submit_candidate_grounding(
                        source_set_hash=str(candidate_state.get("source_set_hash", "") or ""),
                        source_capability_candidate_admission_assessment_id=str(item.get("source_capability_candidate_admission_assessment_id", "") or ""),
                        source_capability_candidate_proposal_id=str(item.get("source_capability_candidate_proposal_id", "") or ""),
                        resolutions=resolutions,
                        evidence_refs=("human:desktop_shell:hd10c",),
                    )
                except Exception as exc:
                    show_learning_mutation_exception("动作含义提交失败", exc)
                    return
                QMessageBox.information(
                    dialog,
                    "语义已确认",
                    "已提交动作含义。实现审核与实跑验证仍需你确认。",
                )
                review_editor.setPlainText(json_text(result))
                refresh_candidates(); refresh_pipeline(); refresh_learning_workflow()

            def do_reset_authoring() -> None:
                source_set_hash = str(candidate_state.get("source_set_hash", "") or "")
                if not source_set_hash:
                    QMessageBox.information(dialog, "验证前重置", "当前没有可重置的候选动作。")
                    return
                answer = QMessageBox.question(
                    dialog,
                    "重置动作含义与实现审核",
                    "只重置当前候选动作的含义和实现审核。原始示教、已确认的重复记录、候选动作和历史文件都会保留。\n"
                    "如果已授权验证或已有运行证据，系统会拒绝重置。继续吗？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                try:
                    result = controller.reset_candidate_authoring(source_set_hash=source_set_hash)
                except Exception as exc:
                    show_learning_mutation_exception("验证前重置失败", exc)
                    return
                grounding_editor.clear()
                review_editor.setPlainText(json_text(result))
                QMessageBox.information(dialog, "验证前重置", "已重置审核内容，保留了学习证据和候选动作。")
                refresh_candidates(); refresh_pipeline(); refresh_learning_workflow()

            def generate_review_template() -> None:
                item = selected_candidate()
                if not item or not bool(item.get("hd10c_grounded", False)):
                    QMessageBox.information(dialog, "实现审核", "请先提交动作含义，再刷新候选动作。")
                    return
                try:
                    reviews = controller.build_hd10d_review_template(item)
                except Exception as exc:
                    QMessageBox.warning(dialog, "实现审核", f"模板生成失败：{type(exc).__name__}: {exc}")
                    return
                review_editor.setPlainText(json_text(reviews))

            def do_submit_hd10d() -> None:
                item = selected_candidate(); reviews = parse_json_object(review_editor, "HD10D Review")
                if not item or reviews is None:
                    return
                resolution_id = str(item.get("hd10c_resolution_id", "") or "")
                if not resolution_id:
                    QMessageBox.information(dialog, "实现审核", "请先提交候选动作的含义。")
                    return
                try:
                    result = controller.submit_candidate_review(
                        source_set_hash=str(candidate_state.get("source_set_hash", "") or ""),
                        source_capability_candidate_grounding_resolution_id=resolution_id,
                        reviews=reviews,
                        evidence_refs=("human:desktop_shell:hd10d-review",),
                    )
                except Exception as exc:
                    show_learning_mutation_exception("实现审核提交失败", exc)
                    return
                QMessageBox.information(dialog, "实现审核", "已提交能力适用范围与动作划分的审核结果。")
                review_editor.setPlainText(json_text(result))
                refresh_candidates(); refresh_pipeline(); refresh_learning_workflow()

            candidate_combo.currentIndexChanged.connect(render_candidate_selection)
            candidate_refresh.clicked.connect(refresh_candidates)
            candidate_observe.clicked.connect(refresh_candidate_observation)
            capture_before.clicked.connect(lambda: capture_candidate_transition("before"))
            capture_after.clicked.connect(lambda: capture_candidate_transition("after"))
            transition_apply.clicked.connect(apply_selected_transition_choice)
            make_grounding.clicked.connect(generate_grounding_template)
            submit_hd10c.clicked.connect(do_submit_hd10c)
            make_review.clicked.connect(generate_review_template)
            submit_hd10d.clicked.connect(do_submit_hd10d)
            reset_authoring.clicked.connect(do_reset_authoring)

            # DR3/DR4/DR5 stays inside the existing Candidate product surface so
            # the sealed Graduation tab numbering remains stable.  DR5 only hands
            # an explicitly approved normal draft to the existing HD12B arm path.
            realization_frame = QFrame(candidate_tab)
            realization_frame.setObjectName("KoyoriDemonstrationRealizationReview")
            realization_layout = QVBoxLayout(realization_frame)
            realization_note = QLabel(
                "可从示教记录生成蓝图草稿。旁观学习只记录画面变化，请先指出对应的按键或鼠标操作。"
                "生成后请打开草稿检查、保存并人工审核，然后单独授权验证。",
                realization_frame,
            )
            realization_note.setWordWrap(True)
            realization_note.setStyleSheet("font-weight: 700; color: #d9e5f3;")
            realization_layout.addWidget(realization_note)

            realization_path_row = QHBoxLayout()
            realization_path_edit = QLineEdit(realization_frame)
            realization_path_edit.setPlaceholderText("草稿保存路径（新的 .blueprint_v2.json；不会覆盖已有文件）")
            realization_browse = QPushButton("选择草稿路径…", realization_frame)
            realization_generate = QPushButton("从示教生成草稿", realization_frame)
            realization_generate.setToolTip("根据已确认的演示生成待审草稿（DR3）。")
            realization_path_row.addWidget(realization_path_edit, 1)
            realization_path_row.addWidget(realization_browse)
            realization_path_row.addWidget(realization_generate)
            realization_layout.addLayout(realization_path_row)

            ambient_correction_row = QHBoxLayout()
            ambient_primitive_combo = QComboBox(realization_frame)
            ambient_primitive_combo.addItem("键盘按键", PRIMITIVE_KEYBOARD_PRESS)
            ambient_primitive_combo.addItem("定点点击鼠标", PRIMITIVE_MOUSE_CLICK_EXACT_POINT)
            ambient_generate = QPushButton("确认旁观动作并生成草稿", realization_frame)
            ambient_generate.setToolTip("仅在你明确指定操作后生成旁观学习草稿（AL2）。")
            ambient_generate.setToolTip("根据选定的键鼠基础动作生成待人工审核的蓝图草稿，不会自动执行。")
            ambient_correction_row.addWidget(QLabel("对应操作", realization_frame))
            ambient_correction_row.addWidget(ambient_primitive_combo)
            ambient_correction_row.addStretch(1)
            ambient_correction_row.addWidget(ambient_generate)
            realization_layout.addLayout(ambient_correction_row)

            ambient_keyboard_row = QHBoxLayout()
            ambient_keyboard_key_edit = QLineEdit(realization_frame)
            ambient_keyboard_key_edit.setPlaceholderText("例如 enter / l / space")
            ambient_keyboard_duration = QDoubleSpinBox(realization_frame)
            ambient_keyboard_duration.setRange(0.0, 60.0)
            ambient_keyboard_duration.setDecimals(3)
            ambient_keyboard_duration.setSingleStep(0.05)
            ambient_keyboard_duration.setValue(0.0)
            ambient_keyboard_row.addWidget(QLabel("按键", realization_frame))
            ambient_keyboard_row.addWidget(ambient_keyboard_key_edit, 1)
            ambient_keyboard_row.addWidget(QLabel("按住时长 (秒)", realization_frame))
            ambient_keyboard_row.addWidget(ambient_keyboard_duration)
            realization_layout.addLayout(ambient_keyboard_row)

            ambient_mouse_row = QHBoxLayout()
            ambient_mouse_button = QComboBox(realization_frame)
            ambient_mouse_button.addItem("左键", "left")
            ambient_mouse_button.addItem("右键", "right")
            ambient_mouse_button.addItem("中键", "middle")
            ambient_mouse_x = QSpinBox(realization_frame)
            ambient_mouse_y = QSpinBox(realization_frame)
            for spin in (ambient_mouse_x, ambient_mouse_y):
                spin.setRange(-100000, 100000)
            ambient_mouse_coordinate_space = QComboBox(realization_frame)
            ambient_mouse_coordinate_space.addItem("窗口内容区", "window_client")
            ambient_mouse_coordinate_space.addItem("整个屏幕", "screen")
            ambient_mouse_row.addWidget(QLabel("鼠标键", realization_frame))
            ambient_mouse_row.addWidget(ambient_mouse_button)
            ambient_mouse_row.addWidget(QLabel("X", realization_frame))
            ambient_mouse_row.addWidget(ambient_mouse_x)
            ambient_mouse_row.addWidget(QLabel("Y", realization_frame))
            ambient_mouse_row.addWidget(ambient_mouse_y)
            ambient_mouse_row.addWidget(QLabel("坐标系", realization_frame))
            ambient_mouse_row.addWidget(ambient_mouse_coordinate_space)
            realization_layout.addLayout(ambient_mouse_row)

            ambient_advanced_row = QHBoxLayout()
            ambient_json_toggle = QPushButton("高级：JSON 参数", realization_frame)
            ambient_json_toggle.setCheckable(True)
            ambient_params_edit = QLineEdit(realization_frame)
            ambient_params_edit.setPlaceholderText("可选高级覆盖；常用键盘/鼠标不需要手写 JSON")
            ambient_params_edit.setVisible(False)
            ambient_advanced_row.addWidget(ambient_json_toggle)
            ambient_advanced_row.addWidget(ambient_params_edit, 1)
            realization_layout.addLayout(ambient_advanced_row)

            def update_ambient_primitive_form() -> None:
                keyboard_mode = ambient_primitive_combo.currentData() == PRIMITIVE_KEYBOARD_PRESS
                for index in range(ambient_keyboard_row.count()):
                    widget = ambient_keyboard_row.itemAt(index).widget()
                    if widget is not None:
                        widget.setVisible(keyboard_mode)
                for index in range(ambient_mouse_row.count()):
                    widget = ambient_mouse_row.itemAt(index).widget()
                    if widget is not None:
                        widget.setVisible(not keyboard_mode)

            def toggle_ambient_json_editor(checked: bool) -> None:
                ambient_params_edit.setVisible(bool(checked))
                ambient_json_toggle.setText("收起高级 JSON" if checked else "高级：JSON 参数")

            ambient_primitive_combo.currentIndexChanged.connect(update_ambient_primitive_form)
            ambient_json_toggle.toggled.connect(toggle_ambient_json_editor)
            update_ambient_primitive_form()

            realization_review_combo = QComboBox(realization_frame)
            realization_layout.addWidget(realization_review_combo)
            realization_notes = QLineEdit(realization_frame)
            realization_notes.setPlaceholderText("人工审核备注（可选，生成稿和审核稿分别保留）")
            realization_layout.addWidget(realization_notes)
            realization_actions = QHBoxLayout()
            realization_refresh = QPushButton("刷新草稿审核", realization_frame)
            realization_refresh.setToolTip("核对草稿状态和人工审核结果（DR4）。")
            realization_open = QPushButton("打开蓝图工作台", realization_frame)
            realization_reject = QPushButton("拒绝草稿", realization_frame)
            realization_approve = QPushButton("批准草稿", realization_frame)
            realization_verify = QPushButton("授权验证已批准草稿…", realization_frame)
            realization_verify.setToolTip("核对批准版本并开启验证授权（DR5 → HD12B），不会自动运行。")
            realization_actions.addWidget(realization_refresh)
            realization_actions.addWidget(realization_open)
            realization_actions.addStretch(1)
            realization_actions.addWidget(realization_reject)
            realization_actions.addWidget(realization_approve)
            realization_actions.addWidget(realization_verify)
            realization_layout.addLayout(realization_actions)
            realization_output = QPlainTextEdit(realization_frame)
            realization_output.setReadOnly(True)
            realization_output.setMaximumHeight(180)
            realization_layout.addWidget(realization_output)
            candidate_layout.addWidget(realization_frame)
            realization_review_state: dict[str, Any] = {"records": []}

            def selected_realization_review() -> dict[str, Any]:
                records = realization_review_state.get("records", [])
                index = realization_review_combo.currentIndex()
                if isinstance(records, list) and 0 <= index < len(records) and isinstance(records[index], Mapping):
                    return dict(records[index])
                return {}

            def refresh_realization_reviews(*, update_output: bool = True) -> None:
                nonlocal realization_review_state
                try:
                    payload = controller.demonstration_realization_review_status()
                except Exception as exc:
                    realization_review_state = {"records": []}
                    realization_review_combo.clear()
                    if update_output:
                        realization_output.setPlainText(f"草稿审核状态读取失败：{type(exc).__name__}: {exc}")
                    return
                records = payload.get("records", [])
                if not isinstance(records, list):
                    records = []
                realization_review_state = {**dict(payload), "records": records}
                realization_review_combo.clear()
                for index, item in enumerate(records):
                    if not isinstance(item, Mapping):
                        continue
                    realization_review_combo.addItem(
                        f"#{index + 1} {str(item.get('status',''))} · {str(item.get('review_id',''))[:42]} · "
                        f"{Path(str(item.get('target_path','') or '')).name}"
                    )
                if records:
                    realization_review_combo.setCurrentIndex(len(records) - 1)
                if update_output:
                    realization_output.setPlainText(json_text(payload))

            def browse_realization_target() -> None:
                initial = realization_path_edit.text().strip() or str(controller.project_root)
                path, _ = QFileDialog.getSaveFileName(
                    dialog,
                    "保存机器生成 Blueprint 草稿",
                    initial,
                    "Blueprint v2 (*.json);;All files (*)",
                )
                if path:
                    realization_path_edit.setText(path)

            def generate_realization_draft() -> None:
                item = selected_candidate()
                resolution_id = str(item.get("hd10c_resolution_id", "") or "")
                target_path = realization_path_edit.text().strip()
                if not resolution_id:
                    QMessageBox.information(dialog, "生成蓝图草稿", "请先确认动作含义，再刷新候选动作。")
                    return
                if not target_path:
                    QMessageBox.warning(dialog, "生成蓝图草稿", "请选择新的蓝图草稿路径。")
                    return
                try:
                    result = controller.author_demonstration_realization_draft(
                        source_set_hash=str(candidate_state.get("source_set_hash", "") or ""),
                        source_capability_candidate_grounding_resolution_id=resolution_id,
                        target_path=target_path,
                    )
                except Exception as exc:
                    show_learning_mutation_exception("蓝图草稿生成失败", exc)
                    return
                realization_output.setPlainText(json_text(result))
                if bool(result.get("materialized", False)):
                    QMessageBox.information(
                        dialog,
                        "已生成待审草稿",
                        "请打开蓝图工作台检查草稿，修改后保存，再决定批准或拒绝。",
                    )
                    refresh_realization_reviews(update_output=False); refresh_learning_workflow()
                else:
                    QMessageBox.warning(
                        dialog,
                        "尚未生成可保存的草稿",
                        _dr3_mapping_not_ready_summary(result),
                    )
                    refresh_realization_reviews(update_output=False)

            def generate_ambient_realization_draft() -> None:
                item = selected_candidate()
                resolution_id = str(item.get("hd10c_resolution_id", "") or "")
                target_path = realization_path_edit.text().strip()
                if not resolution_id:
                    QMessageBox.information(dialog, "旁观学习", "请先确认旁观记录的动作含义，再刷新候选动作。")
                    return
                if not target_path:
                    QMessageBox.warning(dialog, "旁观学习", "请选择新的蓝图草稿路径。")
                    return
                family = ambient_primitive_combo.currentData()
                raw = ambient_params_edit.text().strip() if ambient_json_toggle.isChecked() else ""
                try:
                    if raw:
                        params = json.loads(raw)
                        if not isinstance(params, Mapping):
                            raise ValueError("高级 Primitive JSON 必须是 object")
                        params = dict(params)
                    else:
                        params = build_ambient_primitive_params(
                            family,
                            key=ambient_keyboard_key_edit.text().strip(),
                            duration=ambient_keyboard_duration.value(),
                            button=ambient_mouse_button.currentData(),
                            x=ambient_mouse_x.value(),
                            y=ambient_mouse_y.value(),
                            coordinate_space=ambient_mouse_coordinate_space.currentData(),
                        )
                except Exception as exc:
                    QMessageBox.warning(
                        dialog,
                        "旁观学习",
                        "旁观学习不会从画面变化猜测键鼠动作。请填写上方的操作参数。\n"
                        f"{type(exc).__name__}: {exc}",
                    )
                    return
                try:
                    result = controller.author_ambient_realization_draft(
                        source_set_hash=str(candidate_state.get("source_set_hash", "") or ""),
                        source_capability_candidate_grounding_resolution_id=resolution_id,
                        target_path=target_path,
                        primitive_family=family,
                        primitive_params=dict(params),
                        human_reference="koyori.desktop_shell.explicit_human_ambient_primitive_correction",
                        human_notes="Explicit human realization correction; Ambient observation did not infer causal input.",
                    )
                except Exception as exc:
                    show_learning_mutation_exception("旁观学习草稿生成失败", exc)
                    return
                realization_output.setPlainText(json_text(result))
                if bool(result.get("materialized", False)):
                    QMessageBox.information(
                        dialog,
                        "旁观学习草稿已生成",
                        "已将你确认的操作写入待审蓝图草稿，保留了旁观记录来源。未授权验证、执行或入库。",
                    )
                    refresh_realization_reviews(update_output=False); refresh_learning_workflow()
                else:
                    QMessageBox.warning(
                        dialog,
                        "旁观学习尚未生成草稿",
                        _dr3_mapping_not_ready_summary(result),
                    )
                    refresh_realization_reviews(update_output=False)

            def open_realization_draft() -> None:
                item = selected_realization_review()
                path = str(item.get("target_path", "") or "").strip()
                if not path:
                    path = realization_path_edit.text().strip()
                if not path:
                    QMessageBox.information(dialog, "Blueprint Studio", "当前没有可打开的机器草稿。")
                    return
                try:
                    controller.launch_blueprint_studio(path)
                except Exception as exc:
                    QMessageBox.critical(dialog, "Blueprint Studio", f"{type(exc).__name__}: {exc}")

            def submit_realization_review(decision: str) -> None:
                item = selected_realization_review()
                review_id = str(item.get("review_id", "") or "")
                if not review_id:
                    QMessageBox.information(dialog, "草稿审核", "当前没有可审核的草稿。")
                    return
                if str(item.get("status", "")) != "PENDING_REVIEW":
                    QMessageBox.information(dialog, "草稿审核", "此草稿已经完成审核，不能重复提交。")
                    return
                if decision == "approve":
                    answer = QMessageBox.question(
                        dialog,
                        "Approve 机器草稿",
                        "Resident 会重新打开当前 Saved Blueprint，执行 standard validation + compile preview，"
                        "并保存 machine/reviewed snapshots 与 correction provenance。不会执行或 Arm Verification。继续吗？",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    if answer != QMessageBox.StandardButton.Yes:
                        return
                try:
                    result = controller.submit_demonstration_realization_review(
                        review_id=review_id,
                        decision=decision,
                        human_notes=realization_notes.text().strip(),
                    )
                except Exception as exc:
                    show_learning_mutation_exception("草稿审核提交失败", exc)
                    return
                realization_output.setPlainText(json_text(result))
                realization_notes.clear()
                tray.showMessage(
                    "コヨリ · 草稿审核",
                    "决定已记录。未授权验证、执行或发布能力。",
                    QSystemTrayIcon.MessageIcon.Information,
                    2800,
                )
                refresh_realization_reviews()
                refresh_pipeline(); refresh_learning_workflow()

            def arm_realization_verification() -> None:
                item = selected_realization_review()
                review_id = str(item.get("review_id", "") or "")
                if not review_id:
                    QMessageBox.information(dialog, "验证草稿", "当前没有可用的草稿审核记录。")
                    return
                if str(item.get("status", "")) != "APPROVED":
                    QMessageBox.information(
                        dialog,
                        "验证草稿",
                        "只有明确批准的草稿才能开启验证授权。",
                    )
                    return
                answer = QMessageBox.question(
                    dialog,
                    "开启草稿验证授权",
                    "系统会核对当前蓝图是否与最后批准的版本完全一致，然后开启单次实跑验证授权。"
                    "本次只授权，不会运行蓝图或安装能力。继续吗？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                try:
                    result = controller.arm_approved_demonstration_realization_verification(
                        review_id=review_id,
                        blueprint_root=controller.project_root,
                    )
                except Exception as exc:
                    show_learning_mutation_exception("开启验证授权失败", exc)
                    return
                realization_output.setPlainText(json_text(result))
                target_path = str(item.get("target_path", "") or "").strip()
                if target_path:
                    blueprint_path_edit.setText(target_path)
                refresh_verification(); refresh_learning_workflow()
                tabs.setCurrentWidget(verification)
                tray.showMessage(
                    "コヨリ · 已开启验证授权",
                    "草稿版本核对通过。仍需单独确认实跑、核对验证结果并人工批准入库。",
                    QSystemTrayIcon.MessageIcon.Information,
                    3500,
                )

            realization_browse.clicked.connect(browse_realization_target)
            realization_generate.clicked.connect(generate_realization_draft)
            ambient_generate.clicked.connect(generate_ambient_realization_draft)
            realization_refresh.clicked.connect(refresh_realization_reviews)
            realization_open.clicked.connect(open_realization_draft)
            realization_approve.clicked.connect(lambda: submit_realization_review("approve"))
            realization_reject.clicked.connect(lambda: submit_realization_review("reject"))
            realization_verify.clicked.connect(arm_realization_verification)

            # ------------------------------------------------------------------
            # 4) Saved Blueprint verification + HD10E admission
            # ------------------------------------------------------------------
            verification, verification_layout = make_scrollable_inspector_page()
            verification_note = QLabel(
                "默认沿用项目的观察配置与目标窗口。选择已审核的蓝图并开启单次验证授权后，还需单独确认真实输入。",
                verification,
            )
            verification_note.setWordWrap(True)
            verification_layout.addWidget(verification_note)

            verification_project_context = QLabel("", verification)
            verification_project_context.setWordWrap(True)
            verification_project_context.setStyleSheet(
                "color: #b8d8c4; background: #172019; border: 1px solid #36513c; "
                "border-radius: 8px; padding: 7px;"
            )
            project_observation_path = str(
                learning_project_context.get("observation_blueprint_path", "") or ""
            ).strip()
            if project_observation_path and bool(
                learning_project_context.get("window_target_ready", False)
            ):
                verification_project_context.setText(
                    "项目观察配置和窗口已就绪。开启验证授权时将沿用这份配置。"
                )
            elif not project_observation_path:
                verification_project_context.setText(
                    "项目缺少观察蓝图。请先在项目中准备观察配置，再进行验证。"
                )
            else:
                verification_project_context.setText(
                    "项目已有观察配置，请先绑定并登记项目窗口。"
                )
            verification_layout.addWidget(verification_project_context)

            verification_candidate = QComboBox(verification)
            verification_layout.addWidget(verification_candidate)
            blueprint_row = QHBoxLayout()
            blueprint_path_edit = QLineEdit(verification)
            blueprint_path_edit.setPlaceholderText("选择本次要验证的已审核蓝图")
            browse_blueprint = QPushButton("选择要验证的蓝图…", verification)
            blueprint_row.addWidget(blueprint_path_edit, 1); blueprint_row.addWidget(browse_blueprint)
            verification_layout.addLayout(blueprint_row)

            verification_observation_advanced_toggle = QPushButton(
                "高级 · 手动选择观察配置",
                verification,
            )
            verification_observation_advanced_toggle.setCheckable(True)
            verification_layout.addWidget(verification_observation_advanced_toggle)
            verification_observation_advanced = QFrame(verification)
            verification_observation_advanced_layout = QVBoxLayout(
                verification_observation_advanced
            )
            observation_row = QHBoxLayout()
            verification_observation_edit = QLineEdit(verification_observation_advanced)
            verification_observation_edit.setPlaceholderText(
                "手动选择只读观察蓝图"
            )
            verification_observation_edit.setText(project_observation_path)
            browse_verification_observation = QPushButton(
                "选择观察蓝图…",
                verification_observation_advanced,
            )
            configure_verification_observation = QPushButton(
                "配置只读观察",
                verification_observation_advanced,
            )
            observe_verification_scene = QPushButton(
                "读取场景状态",
                verification_observation_advanced,
            )
            observation_row.addWidget(verification_observation_edit, 1)
            observation_row.addWidget(browse_verification_observation)
            observation_row.addWidget(configure_verification_observation)
            observation_row.addWidget(observe_verification_scene)
            verification_observation_advanced_layout.addLayout(observation_row)
            verification_observation_advanced.setVisible(False)
            verification_layout.addWidget(verification_observation_advanced)
            verification_observation_advanced_toggle.toggled.connect(
                verification_observation_advanced.setVisible
            )

            verification_buttons = QHBoxLayout()
            verification_refresh = QPushButton("刷新候选与入库状态", verification)
            verification_refresh.setToolTip("重新读取待验证候选能力与入库审核列表。")
            arm_button = QPushButton("开启单次实跑验证授权", verification)
            arm_button.setToolTip("为当前候选能力临时开启单次实跑验证授权（Arm Verification）。")
            disarm_button = QPushButton("撤回验证授权", verification)
            disarm_button.setToolTip("立即取消当前单次实跑验证授权（Disarm Verification）。")
            run_once_button = QPushButton("确认实跑一次（真实输入）…", verification)
            run_once_button.setToolTip("在已授权前提下执行一次真实输入验证并采集因果效果证据。")
            open_studio_button = QPushButton("打开蓝图工作台", verification)
            open_studio_button.setToolTip("在蓝图编辑器中打开当前候选蓝图进行人工审阅或修改。")
            verification_buttons.addWidget(verification_refresh); verification_buttons.addWidget(arm_button)
            verification_buttons.addWidget(disarm_button); verification_buttons.addWidget(run_once_button); verification_buttons.addWidget(open_studio_button)
            verification_layout.addLayout(verification_buttons)
            verification_output = QPlainTextEdit(verification); verification_output.setReadOnly(True)
            verification_output.setMinimumHeight(180)
            verification_output.setMaximumHeight(360)
            verification_layout.addWidget(QLabel("验证与入库记录（技术详情）", verification))
            verification_layout.addWidget(verification_output)
            admission_combo = QComboBox(verification)
            verification_layout.addWidget(admission_combo)
            admission_note_edit = QLineEdit(verification); admission_note_edit.setPlaceholderText("人工入库审核备注（可选）")
            verification_layout.addWidget(admission_note_edit)
            admission_buttons = QHBoxLayout()
            approve_button = QPushButton("批准并安装到能力库", verification)
            approve_button.setToolTip("人工批准当前已通过实跑验证的能力，正式写入已学能力库。")
            reject_button = QPushButton("拒绝入库", verification)
            reject_button.setToolTip("拒绝当前候选能力，不写入已学能力库。")
            admission_buttons.addStretch(1); admission_buttons.addWidget(reject_button); admission_buttons.addWidget(approve_button)
            verification_layout.addLayout(admission_buttons)
            tabs.addTab(verification, "④ 验证与能力入库")
            verification_candidates: list[dict[str, Any]] = []
            admission_state: dict[str, Any] = {"candidates": []}
            current_arm_id = ""

            def refresh_verification() -> None:
                nonlocal verification_candidates, admission_state, current_arm_id
                try:
                    pending = controller.candidate_pending_grounding()
                except Exception as exc:
                    verification_output.setPlainText(f"候选动作刷新失败：{type(exc).__name__}: {exc}")
                    return
                items = pending.get("candidates", [])
                verification_candidates = [dict(item) for item in items if isinstance(item, Mapping)] if isinstance(items, list) else []
                verification_candidate.clear()
                for index, item in enumerate(verification_candidates):
                    verification_candidate.addItem(
                        f"#{index + 1} resolution={str(item.get('hd10c_resolution_id',''))[:58]} · grounded={bool(item.get('hd10c_grounded',False))}"
                    )

                admission_error = ""
                try:
                    admission = controller.pending_admission(
                        source_set_hash=str(pending.get("source_set_hash", "") or "")
                    )
                    admission_state = dict(admission)
                except Exception as exc:
                    # Keep the already-valid HD10C candidate visible/usable even if
                    # the admission facet is temporarily unavailable.  Verification
                    # arm is upstream of admission and must not be blocked by a
                    # downstream read-only facet.
                    admission_state = {
                        "source_set_hash": str(pending.get("source_set_hash", "") or ""),
                        "hd10d_projection_hash": "",
                        "candidate_count": 0,
                        "candidates": [],
                        "lifecycle_ready": False,
                        "reason": "ADMISSION_READ_FAILED",
                    }
                    admission_error = f"{type(exc).__name__}: {exc}"
                admission_combo.clear()
                for index, item in enumerate(
                    admission_state.get("candidates", [])
                    if isinstance(admission_state.get("candidates", []), list)
                    else []
                ):
                    if not isinstance(item, Mapping):
                        continue
                    admission_combo.addItem(
                        f"#{index + 1} ready={bool(item.get('admission_ready',False))} · decided={bool(item.get('explicit_admission_decided',False))} · binding={str(item.get('source_capability_candidate_verified_evidence_binding_id',''))[:50]}"
                    )

                try:
                    candidate_status = controller.learned_candidate_status()
                except Exception as exc:
                    candidate_status = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                armed_details = (
                    candidate_status.get("armed_verifications", [])
                    if isinstance(candidate_status, Mapping)
                    else []
                )
                if isinstance(armed_details, list):
                    active = [dict(item) for item in armed_details if isinstance(item, Mapping)]
                    active_ids = {str(item.get("arm_id", "") or "") for item in active}
                    if current_arm_id and current_arm_id not in active_ids:
                        current_arm_id = ""
                    if not current_arm_id and len(active) == 1:
                        current_arm_id = str(active[0].get("arm_id", "") or "")
                        if not blueprint_path_edit.text().strip():
                            blueprint_path_edit.setText(str(active[0].get("blueprint_path", "") or ""))
                try:
                    admission_status = controller.admission_status()
                except Exception as exc:
                    admission_status = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                payload = {
                    "candidate_status": candidate_status,
                    "candidate_pending": pending,
                    "admission_pending": admission_state,
                    "admission_status": admission_status,
                }
                if admission_error:
                    payload["admission_read_error"] = admission_error
                verification_output.setPlainText(json_text(payload))

            def _route_exact_workflow_subject_to_inspector(workflow_subject_id: str) -> None:
                """Refresh Inspector caches and select the exact durable workflow subject.

                This is UI orchestration only: exact IDs/hashes drive selection; no
                review, real-input run, or admission mutation is submitted here.
                """
                projection = workflow_state.get("projection", {})
                if not isinstance(projection, Mapping):
                    projection = {}
                try:
                    subject = exact_workflow_subject(projection, workflow_subject_id)
                except Exception:
                    refresh_learning_workflow()
                    projection = workflow_state.get("projection", {})
                    if not isinstance(projection, Mapping):
                        projection = {}
                    try:
                        subject = exact_workflow_subject(projection, workflow_subject_id)
                    except Exception as exc:
                        QMessageBox.warning(
                            dialog,
                            "学习工作流定位失败",
                            f"无法重新定位到所选能力：{type(exc).__name__}: {exc}",
                        )
                        return

                ui_model = build_learning_workflow_ui_model(
                    projection, selected_subject_id=workflow_subject_id
                )
                workflow_state["ui_model"] = ui_model
                action = ui_model.get("next_action", {})
                if not isinstance(action, Mapping):
                    action = {}
                route = str(action.get("recommended_inspector_route", "") or "")
                linked = subject.get("linked_durable_facts", {})
                if not isinstance(linked, Mapping):
                    linked = {}

                if route == "grounding_review":
                    refresh_grounding_queue()
                    request_id = str(linked.get("grounding_request_id", "") or "")
                    if request_id:
                        for idx, item in enumerate(review_candidates):
                            if str(item.get("request_id", "") or "") == request_id:
                                request_picker.setCurrentIndex(idx)
                                apply_grounding_selection(idx)
                                break
                    tabs.setCurrentWidget(grounding)
                    return

                if route == "candidate_review":
                    refresh_candidates()
                    proposal_id = str(linked.get("proposal_id", "") or "")
                    if proposal_id:
                        items = candidate_state.get("candidates", [])
                        if isinstance(items, list):
                            for idx, item in enumerate(items):
                                if isinstance(item, Mapping) and str(
                                    item.get("source_capability_candidate_proposal_id", "") or ""
                                ) == proposal_id:
                                    candidate_combo.setCurrentIndex(idx)
                                    render_candidate_selection()
                                    selected = selected_candidate()
                                    if bool(selected.get("hd10c_grounded", False)) and not review_editor.toPlainText().strip():
                                        try:
                                            review_editor.setPlainText(
                                                json_text(controller.build_hd10d_review_template(selected))
                                            )
                                        except Exception:
                                            pass
                                    break
                    refresh_realization_reviews(update_output=False)
                    review_id = str(linked.get("review_id", "") or "")
                    if review_id:
                        records = realization_review_state.get("records", [])
                        if isinstance(records, list):
                            for idx, item in enumerate(records):
                                if isinstance(item, Mapping) and str(item.get("review_id", "") or "") == review_id:
                                    realization_review_combo.setCurrentIndex(idx)
                                    target_path = str(item.get("target_path", "") or "")
                                    if target_path:
                                        realization_path_edit.setText(target_path)
                                    break
                    tabs.setCurrentWidget(candidate_tab)
                    return

                if route == "verification_admission":
                    refresh_verification()
                    resolution_id = str(linked.get("resolution_id", "") or "")
                    if resolution_id:
                        for idx, item in enumerate(verification_candidates):
                            if str(item.get("hd10c_resolution_id", "") or "") == resolution_id:
                                verification_candidate.setCurrentIndex(idx)
                                break
                    binding_id = str(linked.get("verified_evidence_binding_id", "") or "")
                    candidates = admission_state.get("candidates", [])
                    if binding_id and isinstance(candidates, list):
                        for idx, item in enumerate(candidates):
                            if isinstance(item, Mapping) and str(
                                item.get("source_capability_candidate_verified_evidence_binding_id", "") or ""
                            ) == binding_id:
                                admission_combo.setCurrentIndex(idx)
                                break
                    for stage in list(subject.get("stages", []) or []):
                        if not isinstance(stage, Mapping) or str(stage.get("stage_id", "") or "") != "verification":
                            continue
                        details = stage.get("details", {})
                        if isinstance(details, Mapping):
                            path = str(details.get("blueprint_path", "") or "")
                            if path:
                                blueprint_path_edit.setText(path)
                        break
                    tabs.setCurrentWidget(verification)
                    return

                if route == "technical_details":
                    workflow_technical_details.setVisible(True)
                    workflow_technical_button.setText("收起技术详情")
                    tabs.setCurrentWidget(workflow_tab)
                    return

            def browse_saved_blueprint() -> None:
                path, _ = QFileDialog.getOpenFileName(dialog, "选择已保存的蓝图", str(controller.project_root), "Blueprint v2 (*.json);;All files (*)")
                if path:
                    blueprint_path_edit.setText(path)

            def browse_verification_observation_blueprint() -> None:
                initial = verification_observation_edit.text().strip() or str(controller.project_root)
                path, _ = QFileDialog.getOpenFileName(
                    dialog,
                    "选择只读观察蓝图",
                    initial,
                    "Blueprint v2 (*.json);;All files (*)",
                )
                if path:
                    verification_observation_edit.setText(path)

            def configure_verification_observation_source(*, observe_after: bool = False) -> bool:
                path = verification_observation_edit.text().strip() or project_observation_path
                if not path:
                    QMessageBox.warning(
                        dialog,
                        "观察配置还没准备好",
                        "项目缺少可复用的观察蓝图，请修复项目配置，或展开「高级 · 手动选择观察配置」。",
                    )
                    return False
                if not bool(learning_project_context.get("window_target_ready", False)):
                    QMessageBox.warning(
                        dialog,
                        "游戏窗口还没准备好",
                        "项目窗口尚未就绪。请先完成项目窗口绑定，验证时不会临时切换到其他窗口。",
                    )
                    return False
                try:
                    configured = controller.configure_observation(
                        source_blueprint_path=path,
                        mode="ON_DEMAND",
                    )
                    verification_observation_edit.setText(path)
                    if observe_after:
                        observed = controller.observe_fresh_once()
                        verification_output.setPlainText(
                            json_text(
                                {
                                    "configured_observation": configured,
                                    "fresh_observation": observed,
                                    "project_context_reused": path == project_observation_path,
                                }
                            )
                        )
                    else:
                        verification_output.setPlainText(
                            json_text(
                                {
                                    "configured_observation": configured,
                                    "project_context_reused": path == project_observation_path,
                                }
                            )
                        )
                except Exception as exc:
                    QMessageBox.critical(
                        dialog,
                        "只读观察配置失败",
                        f"{type(exc).__name__}: {exc}",
                    )
                    return False
                return True

            def arm_verification() -> None:
                nonlocal current_arm_id
                index = verification_candidate.currentIndex()
                if not (0 <= index < len(verification_candidates)):
                    QMessageBox.information(dialog, "实跑验证", "没有可选的候选动作。")
                    return
                item = verification_candidates[index]
                resolution_id = str(item.get("hd10c_resolution_id", "") or "")
                path = blueprint_path_edit.text().strip()
                if not resolution_id or not path:
                    QMessageBox.warning(
                        dialog,
                        "Verification",
                        "尚未找到可验证的已审核蓝图。",
                    )
                    return

                # OC5: ordinary verification inherits the active Project's existing
                # Observation + WindowTarget context. This is still an explicit Arm
                # click and reuses the existing Observation owner; no run/input occurs.
                if not configure_verification_observation_source(observe_after=False):
                    return

                source_set_hash = str(candidate_state.get("source_set_hash", "") or "")
                if not source_set_hash:
                    try:
                        source_set_hash = str(controller.candidate_pending_grounding().get("source_set_hash", "") or "")
                    except Exception:
                        pass
                try:
                    result = controller.arm_candidate_verification(
                        source_set_hash=source_set_hash,
                        source_capability_candidate_grounding_resolution_id=resolution_id,
                        blueprint_path=path,
                        blueprint_root=controller.project_root,
                    )
                except Exception as exc:
                    show_learning_mutation_exception("开启验证授权失败", exc)
                    return
                current_arm_id = str(result.get("arm_id", "") or "")
                verification_output.setPlainText(json_text(result))
                observation_path = verification_observation_edit.text().strip()
                QMessageBox.information(
                    dialog,
                    "已开启单次验证授权",
                    (
                        "已沿用当前项目的观察配置和窗口，并绑定已审核的蓝图。"
                        if observation_path == project_observation_path
                        else "已使用你手动选择的观察配置，并绑定已审核的蓝图。"
                    )
                    + " 这里仍没有发送任何真实输入；下一次真实运行仍需要你单独确认。",
                )
                refresh_pipeline()

            def disarm_verification() -> None:
                nonlocal current_arm_id
                if not current_arm_id:
                    refresh_verification()
                if not current_arm_id:
                    QMessageBox.information(
                        dialog,
                        "Disarm Verification",
                        "无法确定唯一的验证授权。请先刷新，若有多项授权请先停止并检查状态。",
                    )
                    return
                answer = QMessageBox.question(
                    dialog,
                    "确认撤回验证授权",
                    "将停止本次验证的证据收集。若尚无成功证据，也会撤销本次绑定的执行引用。\n"
                    "历史版本、原始示教与审核记录会保留，可修改蓝图后重新授权。此操作不会停止正在运行的任务。继续吗？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                try:
                    result = controller.disarm_candidate_verification(arm_id=current_arm_id)
                except Exception as exc:
                    show_learning_mutation_exception("撤回验证授权失败", exc)
                    return
                current_arm_id = ""
                verification_output.setPlainText(json_text(result))
                if bool(result.get("pre_success_disarm", False)):
                    QMessageBox.information(
                        dialog,
                        "已撤回验证授权",
                        "本次授权尚未产生成功证据。请修正并保存蓝图后重新授权。",
                    )
                else:
                    QMessageBox.information(
                        dialog,
                        "已撤回验证授权",
                        "已停止收集，保留原有的成功验证证据。",
                    )
                refresh_verification(); refresh_pipeline(); refresh_learning_workflow()

            def run_saved_blueprint_real_input(path_override: str = "") -> dict[str, Any] | None:
                path = str(path_override or blueprint_path_edit.text()).strip()
                if not path:
                    QMessageBox.warning(dialog, "真实输入提交", "请先选择已保存的蓝图。")
                    return None
                answer = QMessageBox.question(
                    dialog,
                    "确认真实输入运行",
                    f"本次将实际操作目标窗口的键盘或鼠标。\n蓝图：{path}\n"
                    "请核对目标窗口与起始画面，保持随时可以人工接管。确认运行一次吗？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return None
                try:
                    result = controller.submit_saved_blueprint(project_path=path, approved_real_input=True)
                except Exception as exc:
                    show_learning_mutation_exception("真实输入提交失败", exc)
                    return None
                verification_output.setPlainText(json_text(result))
                tray.showMessage("コヨリ · 已提交实跑", "请等待运行结果并核对验证证据。", QSystemTrayIcon.MessageIcon.Information, 3000)
                return result

            def submit_hd10e(decision: str) -> None:
                candidates = admission_state.get("candidates", [])
                index = admission_combo.currentIndex()
                if not isinstance(candidates, list) or not (0 <= index < len(candidates)) or not isinstance(candidates[index], Mapping):
                    QMessageBox.information(dialog, "能力入库", "当前没有可处理的入库候选。")
                    return
                item = dict(candidates[index])
                if decision == "approve" and not bool(item.get("admission_ready", False)):
                    QMessageBox.warning(dialog, "能力入库", "尚未达到入库条件，请先完成审核和两次正式实跑验证。")
                    return
                try:
                    result = controller.submit_admission(
                        source_set_hash=str(admission_state.get("source_set_hash", "") or ""),
                        source_hd10d_projection_hash=str(admission_state.get("hd10d_projection_hash", "") or ""),
                        source_capability_candidate_verified_evidence_binding_id=str(item.get("source_capability_candidate_verified_evidence_binding_id", "") or ""),
                        decision=decision,
                        evidence_refs=(f"human:desktop_shell:hd10e:{decision}",),
                        note=admission_note_edit.text().strip(),
                    )
                except Exception as exc:
                    show_learning_mutation_exception("能力入库失败", exc)
                    return
                verification_output.setPlainText(json_text(result))
                if decision == "approve" and bool(result.get("learned_behavior_library_membership_installed", False)):
                    tray.showMessage("コヨリ · 能力已安装", "已批准并加入能力库。", QSystemTrayIcon.MessageIcon.Information, 3500)
                refresh_verification(); refresh_pipeline(); refresh_learning_workflow()

            browse_blueprint.clicked.connect(browse_saved_blueprint)
            browse_verification_observation.clicked.connect(browse_verification_observation_blueprint)
            configure_verification_observation.clicked.connect(
                lambda: configure_verification_observation_source(observe_after=False)
            )
            observe_verification_scene.clicked.connect(
                lambda: configure_verification_observation_source(observe_after=True)
            )
            verification_refresh.clicked.connect(refresh_verification)
            arm_button.clicked.connect(arm_verification)
            disarm_button.clicked.connect(disarm_verification)
            run_once_button.clicked.connect(run_saved_blueprint_real_input)
            open_studio_button.clicked.connect(lambda: self._launch_surface("Blueprint Studio", controller.launch_blueprint_studio))
            approve_button.clicked.connect(lambda: submit_hd10e("approve"))
            reject_button.clicked.connect(lambda: submit_hd10e("reject"))

            # ------------------------------------------------------------------
            # 5) Restart-safe semantic reuse (Scene B + negative lookalike)
            # ------------------------------------------------------------------
            reuse, reuse_layout = make_scrollable_inspector_page()
            reuse_note = QLabel(
                "先配置只读观察，填写目标并查找适用能力。确认匹配后再生成蓝图，实际运行需另行确认。若当前场景不符，请停止。",
                reuse,
            )
            reuse_note.setWordWrap(True)
            reuse_layout.addWidget(reuse_note)
            reuse_form = QGridLayout()
            reuse_observation_blueprint = QLineEdit(reuse)
            reuse_observation_blueprint.setPlaceholderText("选择用于读取场景和识别环境的观察蓝图")
            reuse_intent = QLineEdit(reuse)
            reuse_intent.setPlaceholderText("留空下方路径时，填写已批准能力名称或「到达目的地」（水平导航）")
            reuse_scene_path = QLineEdit(reuse)
            reuse_operator = QComboBox(reuse)
            for caption, operator in (("等于", "eq"), ("大于等于", "gte"), ("小于等于", "lte"), ("大于", "gt"), ("小于", "lt")):
                reuse_operator.addItem(caption, operator)
            reuse_expected = QLineEdit(reuse); reuse_expected.setText("true")
            reuse_family = QLineEdit(reuse); reuse_family.setText("ui_interaction")
            reuse_policy = QComboBox(reuse)
            reuse_policy.addItem("允许键鼠操作", "SEND_INPUT")
            reuse_policy.addItem("只读观察", "OBSERVE")
            for row, (name, widget) in enumerate((
                ("观察蓝图", reuse_observation_blueprint),
                ("目标意图", reuse_intent), ("目标状态路径", reuse_scene_path),
                ("目标比较", reuse_operator),
                ("期望值（JSON）", reuse_expected), ("组合类别", reuse_family),
                ("操作范围", reuse_policy),
            )):
                reuse_form.addWidget(QLabel(name, reuse), row, 0); reuse_form.addWidget(widget, row, 1)
            reuse_layout.addLayout(reuse_form)
            reuse_buttons = QGridLayout()
            reuse_browse = QPushButton("选择观察蓝图", reuse)
            reuse_browse.setToolTip("选择提供只读画面观察的已保存蓝图。")
            reuse_configure = QPushButton("配置只读观察", reuse)
            reuse_configure.setToolTip("让 Resident 挂载所选观察蓝图用于只读感知。")
            reuse_observe = QPushButton("读取当前场景", reuse)
            reuse_observe.setToolTip("读取 Resident 当前最新的只读 SceneState 快照。")
            reuse_activate = QPushButton("查找并评估适用能力", reuse)
            reuse_activate.setToolTip("根据当前场景检索已学能力并评估组合适配度（不执行输入）。")
            reuse_admit = QPushButton("核准方案并生成蓝图", reuse)
            reuse_admit.setToolTip("将通过评估的组合方案物化为待审的正式 Saved Blueprint v2 文件。")
            reuse_submit = QPushButton("确认运行蓝图（真实输入）…", reuse)
            reuse_submit.setToolTip("经人工确认后，将物化出的正式蓝图提交给 Resident 唯一 Runner 执行。")
            reuse_chat = QPushButton("打开对话窗口", reuse)
            reuse_chat.setToolTip("打开 コヨリ 常驻对话窗口。")
            reuse_admit.setEnabled(False)
            reuse_submit.setEnabled(False)
            for column, button in enumerate((reuse_browse, reuse_configure, reuse_observe, reuse_chat)):
                reuse_buttons.addWidget(button, 0, column)
            reuse_buttons.addWidget(reuse_activate, 1, 0)
            reuse_buttons.addWidget(reuse_admit, 1, 1)
            reuse_buttons.addWidget(reuse_submit, 1, 2, 1, 2)
            reuse_layout.addLayout(reuse_buttons)
            roles_row = QHBoxLayout()
            roles = QLineEdit(reuse)
            roles.setPlaceholderText("到达终点并收集所有〈实体名称〉，或填写逗号分隔的角色")
            compose_roles = QPushButton("从独立能力模板生成待审导航蓝图…", reuse)
            roles_row.addWidget(roles, 1)
            roles_row.addWidget(compose_roles)
            revise_roles = QPushButton("根据失败归档修订…", reuse)
            roles_row.addWidget(revise_roles)
            reuse_layout.addLayout(roles_row)
            reuse_goal_context = QLabel("尚未建立目标。查找适用能力时会根据当前场景建立新目标。", reuse)
            reuse_goal_context.setWordWrap(True)
            reuse_goal_context.setStyleSheet("color: #9fb5cc;")
            reuse_layout.addWidget(reuse_goal_context)
            reuse_output = QPlainTextEdit(reuse); reuse_output.setReadOnly(True)
            reuse_output.setMinimumHeight(180)
            reuse_output.setMaximumHeight(360)
            reuse_layout.addWidget(reuse_output)
            tabs.addTab(reuse, "⑤ 复用已学能力")
            materialized_reuse_path = ""

            def browse_reuse_observation_blueprint() -> None:
                initial = reuse_observation_blueprint.text().strip() or blueprint_edit.text().strip() or str(controller.project_root)
                path, _ = QFileDialog.getOpenFileName(
                    dialog, "选择已保存的观察蓝图", initial,
                    "Blueprint v2 (*.json);;All files (*)"
                )
                if path:
                    reuse_observation_blueprint.setText(path)

            def configure_reuse_observation(*, silent: bool = False) -> bool:
                path = reuse_observation_blueprint.text().strip()
                if not path:
                    inherited = blueprint_edit.text().strip()
                    if inherited:
                        path = inherited
                        reuse_observation_blueprint.setText(path)
                if not path:
                    if not silent:
                        QMessageBox.warning(
                            dialog, "未配置观察",
                            "请先选择已保存的观察蓝图，这一步只配置观察，不会运行蓝图。"
                        )
                    return False
                try:
                    result = controller.configure_observation(
                        source_blueprint_path=path, mode="ON_DEMAND"
                    )
                except Exception as exc:
                    if not silent:
                        QMessageBox.critical(dialog, "配置观察失败", f"{type(exc).__name__}: {exc}")
                    reuse_output.setPlainText(f"配置观察失败：{type(exc).__name__}: {exc}")
                    return False
                reuse_output.setPlainText(json_text(result))
                return True

            def observe_reuse_scene() -> None:
                if not configure_reuse_observation(silent=True):
                    QMessageBox.warning(dialog, "未配置观察", "请先选择并配置观察蓝图。")
                    return
                try:
                    result = controller.observe_once()
                except Exception as exc:
                    reuse_output.setPlainText(f"读取失败：{type(exc).__name__}: {exc}")
                    return
                reuse_output.setPlainText(json_text(result))

            def propose_goal(candidate=None, *, revise=False) -> None:
                from automation_studio.continuous_navigation_authoring import propose_navigation_goal
                from automation_studio.run_reports import read_canonical_run_evidence

                title = "选择单目标决策栈" if candidate else "选择含独立接近、交互和小地图导航入口的模板"
                path, _ = QFileDialog.getOpenFileName(
                    dialog, title + "（生成待审新蓝图）", str(controller.project_root), "Blueprint v2 (*.blueprint_v2.json)",
                )
                if not path:
                    return
                evidence = None
                if revise:
                    evidence, _ = QFileDialog.getOpenFileName(
                        dialog, "选择同一目标的失败归档", "", "运行证据 (canonical_run_evidence.json*)")
                    if not evidence:
                        return
                try:
                    record = propose_navigation_goal(
                        path, self._proposal_store, candidate=candidate, goal_text=roles.text(),
                        failure=read_canonical_run_evidence(evidence) if evidence else None)
                except (ValueError, OSError, KeyError) as exc:
                    QMessageBox.warning(dialog, "无法绑定导航模板", str(exc))
                    return
                reuse_output.appendPlainText(f"已提交至「待审蓝图与补丁」：{record['blueprint_path']}")
                reuse_output.appendPlainText(record["reason"])

            def activate_reuse() -> None:
                nonlocal materialized_reuse_path
                materialized_reuse_path = ""
                reuse_admit.setEnabled(False)
                reuse_submit.setEnabled(False)
                intent = reuse_intent.text().strip(); scene_path = reuse_scene_path.text().strip()
                if not intent:
                    QMessageBox.warning(dialog, "查找适用能力", "请填写目标。")
                    return
                try:
                    if scene_path:
                        request = dict(goal_intent=intent, composition_family=reuse_family.text().strip(),
                                       goal_predicate=dict(kind="scene_state_predicate", scene_path=scene_path,
                                                           operator=reuse_operator.currentData(),
                                                           expected=parse_scalar(reuse_expected.text()), require_fresh=True))
                    else:
                        from automation_studio.learned_capability_composition import resolve_goal_request
                        request = resolve_goal_request(intent, self.companion_host.panel.capability_registry)
                    if not configure_reuse_observation(silent=False):
                        return
                    result = controller.activate_semantic_reuse(**request, side_effect_policy=reuse_policy.currentData())
                except Exception as exc:
                    QMessageBox.critical(dialog, "查找适用能力 失败", f"{type(exc).__name__}: {exc}")
                    return
                reuse_output.setPlainText(json_text(result))
                context = result.get("product_goal_context", {}) if isinstance(result, Mapping) else {}
                if isinstance(context, Mapping) and str(context.get("goal_id", "") or ""):
                    reuse_goal_context.setText(
                        f"当前目标 {context.get('goal_id')} · 环境 {context.get('environment_contract_id')} · "
                        f"适用范围 {context.get('learning_scope_id')}"
                    )
                candidate = result.get("planning_result", {}).get("runtime_candidate")
                if candidate:
                    reuse_goal_context.setText(
                        f"移动候选 · 目标 X={candidate['target_x']} · 需要单目标决策栈模板，未授权运行。"
                    )
                    propose_goal(candidate)
                    return
                if not bool(result.get("activated", False)):
                    reuse_goal_context.setText(reuse_goal_context.text() + " · 没有匹配方案，未执行")
                    QMessageBox.information(dialog, "尚未生成方案", f"未提交运行。{result['reason']}\n请核对观测、目标条件和可用能力。")
                    return
                reuse_admit.setEnabled(True)

            def admit_reuse() -> None:
                nonlocal materialized_reuse_path
                reuse_submit.setEnabled(False)
                try:
                    result = controller.admit_semantic_reuse()
                except Exception as exc:
                    QMessageBox.critical(dialog, "核准方案 失败", f"{type(exc).__name__}: {exc}")
                    return
                reuse_output.setPlainText(json_text(result))
                materialization = result.get("materialization", {}) if isinstance(result, Mapping) else {}
                if isinstance(materialization, Mapping):
                    materialized_reuse_path = str(materialization.get("saved_blueprint_path", "") or "")
                reuse_admit.setEnabled(False)
                if materialized_reuse_path:
                    reuse_submit.setToolTip(materialized_reuse_path)
                    reuse_submit.setEnabled(True)
                    QMessageBox.information(dialog, "已生成蓝图", f"蓝图已保存至\n{materialized_reuse_path}\n\n尚未提交运行。")

            def submit_reuse() -> None:
                if not materialized_reuse_path:
                    QMessageBox.warning(dialog, "复用已学能力", "请先查找适用能力并核准方案，生成蓝图后再提交。")
                    return
                run_saved_blueprint_real_input(materialized_reuse_path)

            reuse_browse.clicked.connect(browse_reuse_observation_blueprint)
            reuse_configure.clicked.connect(lambda: configure_reuse_observation(silent=False))
            reuse_observe.clicked.connect(observe_reuse_scene)
            reuse_activate.clicked.connect(activate_reuse)
            compose_roles.clicked.connect(lambda: propose_goal())
            revise_roles.clicked.connect(lambda: propose_goal(revise=True))
            reuse_admit.clicked.connect(admit_reuse)
            reuse_submit.clicked.connect(submit_reuse)
            reuse_chat.clicked.connect(lambda: self._launch_surface("对话", controller.launch_conversation))

            # Initial refreshes.  Failures are shown in their own panes and never
            # mutate learning state just because this dialog opened.
            refresh_learning_workflow()
            refresh_pipeline()
            refresh_grounding_queue()
            refresh_candidates()
            refresh_verification()
            tabs.setCurrentWidget(workflow_tab)
            def select_learning_subject(subject_id, route=False):
                initial_subject = str(subject_id or "").strip()
                if initial_subject:
                    tabs.setCurrentWidget(workflow_tab)
                    if route:
                        _route_exact_workflow_subject_to_inspector(initial_subject)
                    else:
                        _render_learning_workflow(selected_subject_id=initial_subject)
            dialog._select_learning_subject = select_learning_subject
            select_learning_subject(initial_workflow_subject_id, route_initial_subject)
            self._learning_control_center_dialog = show_workbench(self, "learning_control", dialog)

        def _ensure_auxiliary_registered(self, resident_pid: int) -> None:
            if resident_pid <= 0 or self._aux_registered_resident_pid == resident_pid:
                return
            controller.register_auxiliary_surface(
                surface_id=SHELL_AUX_SURFACE_ID,
                hwnd=int(self.winId()),
                process_id=os.getpid(),
                role="desktop_shell",
            )
            self._aux_registered_resident_pid = resident_pid

        def _apply_product_window_target_snapshot(self, snapshot: Mapping[str, Any] | None) -> None:
            payload = dict(snapshot or {})
            self._last_window_target_snapshot = payload
            record = getattr(controller, "record_window_target_diagnostic", None)
            if callable(record):
                record("home.display", payload)
            status = str(payload.get("status", "UNBOUND") or "UNBOUND")
            profile = payload.get("active_profile", {})
            if not isinstance(profile, Mapping):
                profile = {}
            lease = payload.get("runtime_lease", {})
            if not isinstance(lease, Mapping):
                lease = {}

            active_profile_id = str(payload.get("active_profile_id", "") or "")
            display_name = str(profile.get("display_name", "") or "")
            self.window_target_values["status"].setText(
                status + (f" · {str(payload.get('reason', '') or '')}" if str(payload.get("reason", "") or "") else "")
            )
            self.window_target_values["profile"].setText(
                (display_name + (f" · {active_profile_id}" if active_profile_id and active_profile_id != display_name else ""))
                if (display_name or active_profile_id) else "—"
            )

            app_identity = profile.get("application_identity", {})
            if not isinstance(app_identity, Mapping):
                app_identity = {}
            process_executable = str(
                lease.get("process_executable", "")
                or app_identity.get("process_executable", "")
                or ""
            )
            self.window_target_values["application"].setText(process_executable or "—")

            title_identity = profile.get("title_identity", {})
            if not isinstance(title_identity, Mapping):
                title_identity = {}
            current_title = str(lease.get("current_title", "") or title_identity.get("value", "") or "")
            window_class = str(lease.get("window_class", "") or app_identity.get("window_class", "") or "")
            window_text = current_title or "—"
            if window_class:
                window_text += f" · class={window_class}"
            self.window_target_values["window"].setText(window_text)

            runtime_hwnd = int(lease.get("runtime_hwnd", 0) or 0)
            runtime_pid = int(lease.get("runtime_pid", 0) or 0)
            hwnd_text = f"{runtime_hwnd} / 0x{runtime_hwnd:X}" if runtime_hwnd else "—"
            if runtime_pid:
                hwnd_text += f" · PID={runtime_pid}"
            self.window_target_values["hwnd"].setText(hwnd_text)
            self.window_target_values["generations"].setText(
                f"binding={int(payload.get('binding_generation', 0) or 0)} · "
                f"window={int(payload.get('window_generation', 0) or 0)}"
            )
            rebind = str(payload.get("last_rebind_reason", "") or "")
            self.window_target_values["rebind"].setText(rebind or "—")

            # Reaching this point means the authenticated Resident target control
            # request succeeded; avoid a second health round-trip just to enable UI.
            connected = True
            is_bound = bool(active_profile_id)
            self.bind_product_window_button.setEnabled(connected)
            self.unbind_product_window_button.setEnabled(connected and is_bound)
            self.reresolve_product_window_button.setEnabled(connected and is_bound)
            self.show_product_window_status_button.setEnabled(connected)

        def _apply_observation_source_status(self, status: Mapping[str, Any]) -> None:
            policy = dict(status.get("capture_policy", {}) or {})
            descriptor = dict(status.get("provider_descriptor", {}) or {})
            path = str(status.get("source_blueprint_path", "") or "")
            source = Path(path).name if path else "未配置"
            layers = len(status.get("observation_layer_paths", []) or [])
            self.window_target_values["observation_source"].setText(source + (f" · {layers} 个观察层" if layers else ""))
            self.window_target_values["observation_source"].setToolTip(path)
            backend = str(policy.get("provider_id", "UNKNOWN"))
            backend += f" / {policy.get('source_kind', 'UNKNOWN')} / {policy.get('coordinate_space', 'UNKNOWN')}"
            if policy.get("pixel_source") == "SCREEN_COMPOSITE":
                backend += " · 屏幕合成捕获，可能受到遮挡"
            elif policy.get("pixel_source") == "WINDOW_SURFACE":
                backend += " · 窗口级捕获；实际兼容性仍需捕获验证"
            self.window_target_values["observation_backend"].setText(backend)
            self.window_target_values["observation_mode"].setText(
                f"{status.get('configured_mode', 'UNKNOWN')} · 当前 {status.get('effective_mode', 'UNKNOWN')} · "
                f"配置修订 {status.get('configuration_revision', 'UNKNOWN')}")
            readiness = dict(descriptor.get("readiness", {}) or {})
            message = f"依赖 {readiness.get('status', 'UNKNOWN')} · {readiness.get('reason', '')}"
            message += f" · 目标 {status.get('target_match', 'UNKNOWN')}"
            error = str(status.get("capture_policy_error") or status.get("last_error") or "")
            if error:
                message += f" · 未就绪：{error}"
            elif policy:
                message += " · 配置已回读；本页未抓屏，捕获可用性待实际观察验证"
            if descriptor and not descriptor.get("cpu_visual_evidence"):
                message += " · 此后端未提供 Conversation 所需的 CPU 图像证据"
            if status.get("effective_mode") not in {"ON_DEMAND", "LOW_FREQUENCY"}:
                message += " · 当前观察未启用或已让位给执行任务"
            self.window_target_values["observation_status"].setText(message)
            bound = status.get("window_target", {}).get("status") == "BOUND_RESOLVED"
            self.configure_observation_source_button.setEnabled(bound)
            self.configure_observation_source_button.setToolTip("" if bound else "请先绑定并解析产品窗口目标")
            self.refresh_observation_source_button.setEnabled(True)

        def refresh_observation_source(self, *, force_refresh: bool = False, show_error: bool = False) -> dict[str, Any]:
            try:
                status = controller.observation_source_status(
                    window_target=self._last_window_target_snapshot, force_refresh=force_refresh)
                self._apply_observation_source_status(status)
                return status
            except Exception as exc:
                for ident in ("observation_source", "observation_backend", "observation_mode"):
                    self.window_target_values[ident].setText("UNKNOWN")
                self.window_target_values["observation_status"].setText(f"读取失败：{type(exc).__name__}: {exc}")
                self.configure_observation_source_button.setEnabled(False)
                if show_error:
                    QMessageBox.warning(self, "读取观察来源失败", str(exc))
                return {}

        def configure_observation_source_dialog(self) -> None:
            try:
                target = self.refresh_product_window_target(show_error=True)
                status = controller.observation_source_status(window_target=target, force_refresh=True)
                if target.get("status") != "BOUND_RESOLVED" or not target.get("runtime_lease"):
                    raise RuntimeError("请先绑定窗口并重新解析为 BOUND_RESOLVED")
                catalog = controller.gameplay_io_catalog()
            except Exception as exc:
                QMessageBox.warning(self, "无法配置观察来源", str(exc))
                return
            dialog = QDialog(self)
            dialog.setWindowTitle("コヨリ · 配置观察来源")
            dialog.resize(690, 440)
            layout = QVBoxLayout(dialog)
            note = QLabel("使用正式资源模板生成并编译观察来源，应用至现有 Resident。\n"
                          "模式：ON_DEMAND（按需）。配置不抓屏、不输入，也不保存会话语义。", dialog)
            note.setWordWrap(True)
            layout.addWidget(note)
            choices = QComboBox(dialog)
            choices.setObjectName("ObservationSourceChoices")
            rows = sorted(catalog.get("capture_providers", []),
                          key=lambda row: not row.get("recommended_for_bound_window", False))
            for row in rows:
                for kind in row.get("observation_profile_source_kinds", []):
                    recommendation = " · 推荐窗口级捕获" if row.get("recommended_for_bound_window") else ""
                    choices.addItem(f"{row.get('display_label', row['provider_id'])} / {kind}{recommendation}",
                                    {"descriptor": row, "source_kind": kind})
            layout.addWidget(choices)
            details = QPlainTextEdit(dialog)
            details.setObjectName("ObservationSourceDetails")
            details.setReadOnly(True)
            layout.addWidget(details)
            apply_button = QPushButton("应用观察来源…", dialog)
            apply_button.setObjectName("ApplyObservationSource")
            layout.addWidget(apply_button)
            close_button = QPushButton("返回", dialog)
            close_button.clicked.connect(dialog.reject)
            layout.addWidget(close_button)

            def selected() -> None:
                choice = choices.currentData() or {}
                row = choice.get("descriptor", {})
                readiness = row.get("readiness", {})
                text = (f"目标：{target['runtime_lease'].get('current_title', '')}\n"
                        f"当前正式来源：{status.get('capture_policy', {}).get('provider_id', 'UNKNOWN')}\n"
                        f"选择：{row.get('provider_id', '未选择')} / {choice.get('source_kind', '')}\n"
                        f"依赖检查：{readiness.get('status', 'UNKNOWN')} · {readiness.get('reason', '')}\n")
                if row.get("pixel_source") == "SCREEN_COMPOSITE":
                    text += "屏幕合成捕获，可能受到遮挡；不保证是无遮挡的独立窗口画面。\n"
                elif row.get("pixel_source") == "WINDOW_SURFACE":
                    text += "窗口级捕获；最小化、受保护内容和应用兼容性仍需实际验证。不静默降级。\n"
                if not row.get("cpu_visual_evidence"):
                    text += "此后端未提供 Conversation 所需的 CPU 图像证据，配置成功也不代表视觉咨询可用。\n"
                text += ("依赖 READY 仅表示检查通过，本页不会启动 Capture。\n"
                         f"完整替换：原蓝图 {status.get('source_blueprint_path')}，原 ObserverProfile 及 Layers {status.get('observation_layer_paths', [])} 将被替代为 capture-only。\n"
                         "影响：Resident、Conversation、练习等使用同一观察源的功能；现有观察预览需重新确认。\n"
                         "执行任务或咨询占用时会拒绝切换。高级 AP1 入口操作的是同一配置。")
                details.setPlainText(text)
                apply_button.setEnabled(bool(row) and readiness.get("status") != "UNAVAILABLE")

            def apply() -> None:
                choice = deepcopy(choices.currentData() or {})
                row = choice.get("descriptor", {})
                if not row or row.get("readiness", {}).get("status") == "UNAVAILABLE":
                    return
                answer = QMessageBox.question(dialog, "确认切换共享观察来源", details.toPlainText()
                    + "\n\n确认应用以上选择？不会自动观察或授予输入权限。",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
                try:
                    result = controller.apply_observation_source(
                        provider_id=str(row["provider_id"]), source_kind=str(choice["source_kind"]),
                        replace_semantic_configuration=True,
                        expected_configuration_revision=int(status["configuration_revision"]),
                        expected_window_lease=target["runtime_lease"])
                    self._apply_observation_source_status(result["actual"])
                    if result.get("ok") is not True:
                        raise RuntimeError(str(result.get("reason", "OBSERVATION_SOURCE_READBACK_MISMATCH")))
                    QMessageBox.information(dialog, "观察来源配置已回读",
                        "正式配置已生效，尚未抓屏。请返回 Conversation，重新预览并确认‘查看当前绑定窗口’。")
                    dialog.accept()
                except Exception as exc:
                    self.refresh_observation_source(force_refresh=True)
                    QMessageBox.warning(dialog, "未确认配置生效", f"{exc}\n请重新打开配置窗口核对当前状态。")

            choices.currentIndexChanged.connect(selected)
            apply_button.clicked.connect(apply)
            current_provider = status.get("capture_policy", {}).get("provider_id")
            for i in range(choices.count()):
                if choices.itemData(i)["descriptor"]["provider_id"] == current_provider:
                    choices.setCurrentIndex(i)
                    break
            selected()
            dialog.exec()

        def refresh_product_window_target(self, *, show_error: bool = False) -> dict[str, Any]:
            try:
                snapshot = controller.window_target_status()
                self._apply_product_window_target_snapshot(snapshot)
                self.refresh_observation_source()
                return dict(snapshot)
            except Exception as exc:
                self._last_window_target_snapshot = {}
                self.window_target_values["status"].setText("UNAVAILABLE · Resident control unavailable")
                for ident in ("profile", "application", "window", "hwnd", "generations", "rebind"):
                    self.window_target_values[ident].setText("—")
                self.bind_product_window_button.setEnabled(False)
                self.unbind_product_window_button.setEnabled(False)
                self.reresolve_product_window_button.setEnabled(False)
                self.show_product_window_status_button.setEnabled(False)
                self.configure_observation_source_button.setEnabled(False)
                self.refresh_observation_source_button.setEnabled(False)
                if show_error:
                    QMessageBox.warning(self, "读取产品窗口目标失败", f"{type(exc).__name__}: {exc}")
                return {}

        def bind_product_window_dialog(self, *, register_project: bool = False) -> dict[str, Any]:
            try:
                exclude = {int(self.winId())}
            except Exception:
                exclude = set()
            windows = self._window_service.list_windows(exclude_hwnds=exclude, include_noise=False)

            # A visible untitled/special window may intentionally be absent from
            # the conservative normal enumeration.  Resident foreground context
            # already keeps the user's most recent external foreground HWND while
            # this registered shell surface has focus.  Surface that HWND only as
            # an explicit candidate; selecting it still goes through Resident
            # ProductWindowTargetAuthority and never becomes a foreground fallback.
            recent_hwnd = 0
            try:
                context = controller.foreground_context(refresh=True)
                target = context.get("target", {}) if isinstance(context, Mapping) else {}
                if isinstance(target, Mapping):
                    recent_hwnd = int(target.get("hwnd", 0) or 0)
            except Exception:
                recent_hwnd = 0
            if recent_hwnd > 0 and recent_hwnd not in exclude:
                recent_info = self._window_service.window_info(recent_hwnd)
                if recent_info is not None and all(int(item.hwnd) != recent_hwnd for item in windows):
                    windows = [recent_info, *windows]

            if not windows:
                windows = self._window_service.list_windows(exclude_hwnds=exclude, include_noise=True)
            if not windows:
                QMessageBox.information(
                    self,
                    "Bind Window",
                    "没有可绑定窗口。请确认目标应用窗口可见且未最小化。",
                )
                return {}
            snapshot = self._last_window_target_snapshot
            global_title = (snapshot.get("runtime_lease") or {}).get("current_title") or "—"
            status = snapshot.get("status", "不可用")
            project_window = "未选择 Project"
            manifest = controller.koyori_project_manifest_path
            if manifest is not None:
                try:
                    context = load_koyori_project_workbench_context(manifest, roles=(ROLE_WINDOW_TARGET,))
                    target = context.role(ROLE_WINDOW_TARGET)
                    project_window = f"{target.asset_id} · {target.status}" if target.configured else "未登记"
                    if target.status == "RESOLVED" and status == "BOUND_RESOLVED":
                        matches = target.stable_identity.get("profile_id") == snapshot.get("active_profile_id")
                        project_window += " · 与当前绑定一致" if matches else " · 与当前绑定不一致"
                except (OSError, ValueError) as exc:
                    project_window = f"读取失败（{exc}）"
            selected = choose_product_window(
                self,
                "Bind Window · Product Target",
                f"全局 Resident 当前绑定窗口：{global_title} · {status}\n"
                f"当前 Project 已登记的 WindowTarget：{project_window}\n"
                + ("选定后绑定窗口并登记到当前 Project。" if register_project else
                   "此处只绑定全局窗口。项目登记请用「运行环境与资源绑定」→「当前 Project 资源关联」。"),
                windows,
                recent_hwnd=recent_hwnd,
            )
            if selected is None:
                return {}
            try:
                snapshot = controller.bind_window_target_selected(
                    hwnd=int(selected.hwnd),
                    display_name=str(selected.title or ""),
                )
            except Exception as exc:
                QMessageBox.critical(self, "Bind Window 失败", f"{type(exc).__name__}: {exc}")
                self.refresh_product_window_target(show_error=False)
                return
            self._apply_product_window_target_snapshot(snapshot)
            tray.showMessage(
                "コヨリ · Product Window Target",
                f"已绑定 primary：{selected.title or selected.display_label()}",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )

            return dict(snapshot)

        def bind_project_window_target_for_guide(self) -> None:
            """Explicit guided binding + Project role bookkeeping.

            The ProductWindowTarget itself remains Resident-owned.  Only after the
            user explicitly chooses a window do we index/select the resulting
            durable profile for the current Koyori Project.
            """

            if (
                self._active_home_project is None
                or controller.koyori_project_manifest_path is None
            ):
                QMessageBox.information(
                    self,
                    "选择游戏窗口",
                    "先在 Project Home 打开一个 Koyori Project。",
                )
                return
            snapshot = self.bind_product_window_dialog(register_project=True)
            if not snapshot:
                return
            profile_raw = snapshot.get("active_profile", {})
            profile = (
                dict(profile_raw)
                if isinstance(profile_raw, Mapping)
                else {}
            )
            if not profile:
                QMessageBox.warning(
                    self,
                    "选择游戏窗口",
                    "窗口已经绑定，但 Resident 没有返回 durable WindowTarget profile；"
                    "Project Context 未改变。",
                )
                return
            try:
                adoption = adopt_window_target_profile(
                    controller.koyori_project_manifest_path,
                    profile,
                    replace_selection=True,
                )
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    "保存 Project 游戏窗口",
                    "窗口绑定本身已经完成，但 Project Context 没有更新。"
                    "\n不会把已成功绑定误报成绑定失败，也不会猜测替代窗口。\n"
                    + f"{type(exc).__name__}: {exc}",
                )
                return
            self.refresh_project_home()
            tray.showMessage(
                "コヨリ · Project Window Target",
                "游戏窗口已经绑定，并保存为当前 Project 的窗口目标。"
                f"\n{adoption.asset_id}",
                QSystemTrayIcon.MessageIcon.Information,
                3500,
            )
            QTimer.singleShot(0, self.open_task_guide_dialog)

        def unbind_product_window_target(self) -> None:
            try:
                snapshot = controller.unbind_window_target()
            except Exception as exc:
                QMessageBox.critical(self, "Unbind 失败", f"{type(exc).__name__}: {exc}")
                return
            self._apply_product_window_target_snapshot(snapshot)

        def reresolve_product_window_target(self) -> None:
            try:
                snapshot = controller.reresolve_window_target()
            except Exception as exc:
                QMessageBox.critical(self, "Re-resolve 失败", f"{type(exc).__name__}: {exc}")
                self.refresh_product_window_target(show_error=False)
                return
            self._apply_product_window_target_snapshot(snapshot)

        def show_product_window_target_status(self) -> None:
            snapshot = self.refresh_product_window_target(show_error=True)
            if not snapshot:
                return
            profile = snapshot.get("active_profile", {}) if isinstance(snapshot.get("active_profile"), Mapping) else {}
            lease = snapshot.get("runtime_lease", {}) if isinstance(snapshot.get("runtime_lease"), Mapping) else {}
            lines = [
                f"Resident PID: {snapshot.get('resident_pid') or '—'}",
                f"Status: {snapshot.get('status', 'UNBOUND')}",
                f"Reason: {snapshot.get('reason', '')}",
                f"Profile: {snapshot.get('active_profile_id', '') or '—'}",
                f"Display name: {profile.get('display_name', '') or '—'}",
                f"Process: {lease.get('process_executable', '') or (profile.get('application_identity', {}) or {}).get('process_executable', '') or '—'}",
                f"Title: {lease.get('current_title', '') or '—'}",
                f"Class: {lease.get('window_class', '') or '—'}",
                f"Runtime HWND: {lease.get('runtime_hwnd', 0) or '—'}",
                f"Runtime PID: {lease.get('runtime_pid', 0) or '—'}",
                f"Binding generation: {snapshot.get('binding_generation', 0)}",
                f"Window generation: {snapshot.get('window_generation', 0)}",
                f"Last rebind reason: {snapshot.get('last_rebind_reason', '') or '—'}",
                "",
                "Qt/Shell 仅显示并请求绑定；durable profile 与 active runtime lease 均由 Resident Product Window Target Authority 持有。",
            ]
            QMessageBox.information(self, "Product Window Target Status", "\n".join(str(item) for item in lines))

        def _apply_external_target_context(self, context) -> dict[str, Any]:
            target = context.get("target", {})
            if not isinstance(target, Mapping) or int(target.get("hwnd", 0) or 0) <= 0:
                self._selected_target = {}
                self.target_value.setText("没有可用的最近外部前台目标。先点一下目标窗口，再回到コヨリ。")
                return {}
            self._selected_target = dict(target)
            title = str(target.get("title", "") or "").strip() or "(无标题窗口)"
            hwnd = int(target.get("hwnd", 0) or 0)
            exe = str(target.get("process_executable", "") or "").strip()
            age_ms = int(target.get("age_ms", 0) or 0)
            suffix = f" · {Path(exe).name}" if exe else ""
            self.target_value.setText(f"目标：{title} · HWND={hwnd}{suffix} · age={age_ms}ms")
            return dict(target)

        def refresh_external_target(self, *, show_error: bool = False) -> dict[str, Any]:
            try:
                return self._apply_external_target_context(controller.foreground_context(refresh=True))
            except Exception as exc:
                if show_error:
                    QMessageBox.warning(self, "读取目标失败", f"{type(exc).__name__}: {exc}")
                return {}

        def _apply_learning_ui(self, live: Mapping[str, Any] | None) -> None:
            payload = dict(live or {})
            mode = str(payload.get("mode", "") or "")
            phase = str(payload.get("phase", "STOPPED") or "STOPPED")
            display = str(payload.get("display", "未开始 · 当前没有手动学习 session") or "")
            session_id = str(payload.get("session_id", "") or "")
            target_hwnd = int(payload.get("target_hwnd", 0) or 0)
            reason = str(payload.get("eligibility_reason", "") or "")
            armed = bool(payload.get("armed", False))
            recording_active = bool(payload.get("recording_active", False))

            if armed and mode == "autonomous_ambient":
                self.learning_state_value.setText("当前学习通道由 Ambient Learning 占用 · 手动学习入口暂停")
                self.learning_state_value.setStyleSheet("color: #f0cc83; font-weight: 700;")
                self.learning_detail_value.setText(
                    f"Session={session_id or '—'} · Ambient phase={phase} · Reason={reason or '—'}"
                )
                return

            self.learning_state_value.setText(display)
            if recording_active:
                self.learning_state_value.setStyleSheet("color: #8ed9b4; font-weight: 700;")
            elif armed:
                self.learning_state_value.setStyleSheet("color: #f0cc83; font-weight: 700;")
            else:
                self.learning_state_value.setStyleSheet("color: #aab4c2; font-weight: 700;")

            detail = []
            if session_id:
                detail.append(f"Session={session_id}")
            if target_hwnd:
                detail.append(f"Target HWND={target_hwnd}")
            if phase:
                detail.append(f"Phase={phase}")
            if reason and armed and not recording_active:
                detail.append(f"Reason={reason}")
            self.learning_detail_value.setText(" · ".join(detail) if detail else "先选择目标，再点击开始手动学习。")

        def _apply_ambient_learning_ui(self, live: Mapping[str, Any] | None) -> None:
            payload = dict(live or {})
            mode = str(payload.get("mode", "") or "")
            armed = bool(payload.get("armed", False))
            phase = str(payload.get("phase", "STOPPED") or "STOPPED")
            session_id = str(payload.get("session_id", "") or "")
            reason = str(payload.get("eligibility_reason", "") or "")
            samples = int(payload.get("ambient_sample_count", 0) or 0)
            stable = int(payload.get("stable_pattern_count", 0) or 0)
            submitted = int(payload.get("grounding_review_submitted_pattern_count", 0) or 0)
            idle_ms = payload.get("user_idle_ms")
            threshold_ms = int(payload.get("idle_threshold_ms", 0) or 0)
            foreground_exe = str(payload.get("foreground_process_executable", "") or "")

            if armed and mode == "manual_supervised":
                if hasattr(self, "learning_mode_tabs"):
                    self.learning_mode_tabs.setCurrentIndex(0)
                self.ambient_state_value.setText("当前学习通道由 Manual Learning 占用 · Ambient Learning 未启动")
                self.ambient_state_value.setStyleSheet("color: #f0cc83; font-weight: 700;")
                self.ambient_detail_value.setText(f"Session={session_id or '—'} · 等待当前手动学习结束。")
                return

            if mode != "autonomous_ambient":
                self.ambient_state_value.setText("未开始 · 当前没有只读自动环境观察 session")
                self.ambient_state_value.setStyleSheet("color: #86a19b; font-weight: 700;")
                self.ambient_detail_value.setText(
                    "配置明确的进程 allowlist 与空闲阈值后开始；不满足条件时保持 ARMED_PAUSED。"
                )
                return

            display = str(payload.get("display", "未开始 · 当前没有只读自动环境观察 session") or "")
            if armed and hasattr(self, "learning_mode_tabs"):
                self.learning_mode_tabs.setCurrentIndex(1)
            self.ambient_state_value.setText(display)
            if armed and phase == "ACTIVE":
                self.ambient_state_value.setStyleSheet("color: #8ed9b4; font-weight: 700;")
            elif armed:
                self.ambient_state_value.setStyleSheet("color: #f0cc83; font-weight: 700;")
            else:
                self.ambient_state_value.setStyleSheet("color: #86a19b; font-weight: 700;")

            detail = []
            if session_id:
                detail.append(f"Session={session_id}")
            detail.append(f"Phase={phase}")
            if reason:
                detail.append(f"Reason={reason}")
            if foreground_exe:
                detail.append(f"Foreground={Path(foreground_exe).name or foreground_exe}")
            if idle_ms is not None:
                detail.append(f"Idle={int(idle_ms) // 1000}s")
            if threshold_ms:
                detail.append(f"Threshold={threshold_ms // 1000}s")
            detail.append(f"Samples={samples}")
            detail.append(f"StablePatterns={stable}")
            detail.append(f"ReviewSubmitted={submitted}")
            self.ambient_detail_value.setText(" · ".join(detail))

        def refresh_learning_ui(self, *, show_error: bool = False) -> dict[str, Any]:
            try:
                live = controller.learning_status_for_ui(refresh=True)
                self._apply_learning_ui(live)
                self._apply_ambient_learning_ui(live)
                return dict(live)
            except Exception as exc:
                if show_error:
                    QMessageBox.warning(self, "读取学习状态失败", f"{type(exc).__name__}: {exc}")
                self.learning_state_value.setText("学习状态不可用")
                self.learning_state_value.setStyleSheet("color: #ef9d9d; font-weight: 700;")
                self.ambient_state_value.setText("Ambient Learning 状态不可用")
                self.ambient_state_value.setStyleSheet("color: #ef9d9d; font-weight: 700;")
                return {}

        def begin_manual_learning(self) -> None:
            target = dict(self._selected_target or {})
            if int(target.get("hwnd", 0) or 0) <= 0:
                target = self.refresh_external_target(show_error=True)
            if int(target.get("hwnd", 0) or 0) <= 0:
                self.learning_state_value.setText("未开始 · 没有有效目标窗口")
                self.learning_state_value.setStyleSheet("color: #ef9d9d; font-weight: 700;")
                QMessageBox.warning(
                    self,
                    "还没有选择学习目标",
                    "请先点一下要教学的外部窗口，再回到コヨリ点击“读取最近前台目标”。\n确认目标信息出现后，再点击“开始手动学习”。",
                )
                return
            session_id = f"desktop.manual.{time.strftime('%Y%m%d-%H%M%S')}.{uuid.uuid4().hex[:6]}"
            intent = self.intent_edit.text().strip()
            if not intent:
                self.learning_state_value.setText("未开始 · 产品学习需要演示意图")
                self.learning_state_value.setStyleSheet("color: #ef9d9d; font-weight: 700;")
                self.intent_edit.setFocus()
                QMessageBox.warning(
                    self,
                    "需要演示意图",
                    "当前 Desktop Shell 的手动学习会进入产品学习 / recurrence 归组链。\n"
                    "请先填写一个稳定的演示意图（例如 open_panel），再开始手动学习。",
                )
                return
            self.learning_state_value.setText("正在武装手动学习…")
            self.learning_state_value.setStyleSheet("color: #f0cc83; font-weight: 700;")
            self.begin_learning_button.setEnabled(False)
            try:
                result = controller.begin_manual_learning(
                    session_id=session_id,
                    target=target,
                    demonstration_intent=intent,
                )
                if not bool(result.get("armed", False)):
                    raise RuntimeError("KOYORI_MANUAL_LEARNING_ARM_NOT_CONFIRMED")
                live = controller.learning_status_for_ui(refresh=True)
                if not bool(live.get("armed", False)):
                    raise RuntimeError("KOYORI_MANUAL_LEARNING_ARM_LOST_IMMEDIATELY")
                self._apply_learning_ui(live)
                self.refresh_status()
                tray.showMessage(
                    "コヨリ · Manual Learning",
                    f"学习已武装。切回目标窗口；UI 会显示录制状态。完成后保持目标前台并按 {MANUAL_LEARNING_COMPLETE_HOTKEY}。",
                    QSystemTrayIcon.MessageIcon.Information,
                    4500,
                )
            except Exception as exc:
                self.learning_state_value.setText("开始失败 · 手动学习没有武装")
                self.learning_state_value.setStyleSheet("color: #ef9d9d; font-weight: 700;")
                QMessageBox.critical(self, "开始手动学习失败", f"{type(exc).__name__}: {exc}")
            finally:
                try:
                    live = controller.learning_status_for_ui(refresh=True)
                    self._apply_learning_ui(live)
                except Exception:
                    pass

        def begin_ambient_learning(self) -> None:
            allowlist = _parse_scope_items(self.ambient_allow_edit.text())
            if not allowlist:
                self.ambient_allow_edit.setFocus()
                QMessageBox.warning(
                    self,
                    "需要 Ambient allowlist",
                    "自动环境观察必须明确允许的进程名。可以填写例如 game.exe；多个项目用逗号分隔。",
                )
                return
            try:
                idle_seconds = int(self.ambient_idle_seconds_edit.text().strip() or "600")
            except ValueError:
                QMessageBox.warning(self, "空闲阈值无效", "空闲阈值必须是 60～86400 秒之间的整数。")
                return
            if idle_seconds < 60 or idle_seconds > 86400:
                QMessageBox.warning(self, "空闲阈值无效", "空闲阈值必须是 60～86400 秒。")
                return

            session_id = f"desktop.ambient.{time.strftime('%Y%m%d-%H%M%S')}.{uuid.uuid4().hex[:6]}"
            self.ambient_state_value.setText("正在武装只读 Ambient Learning…")
            self.ambient_state_value.setStyleSheet("color: #f0cc83; font-weight: 700;")
            self.begin_ambient_button.setEnabled(False)
            try:
                result = controller.begin_ambient_learning(
                    session_id=session_id,
                    allowed_process_executables=allowlist,
                    excluded_process_executables=_parse_scope_items(self.ambient_exclude_edit.text()),
                    excluded_scope_tags=_parse_scope_items(self.ambient_exclude_tags_edit.text()),
                    idle_threshold_ms=idle_seconds * 1000,
                )
                if not bool(result.get("armed", False)):
                    raise RuntimeError("KOYORI_AMBIENT_LEARNING_ARM_NOT_CONFIRMED")
                live = controller.learning_status_for_ui(refresh=True)
                if not bool(live.get("armed", False)) or str(live.get("mode", "") or "") != "autonomous_ambient":
                    raise RuntimeError("KOYORI_AMBIENT_LEARNING_ARM_LOST_IMMEDIATELY")
                self._apply_learning_ui(live)
                self._apply_ambient_learning_ui(live)
                self.refresh_status()
                tray.showMessage(
                    "コヨリ · Ambient Learning",
                    "只读自动环境观察已武装。只有空闲阈值和 allowlist 同时满足时才会进入 ACTIVE；用户活动会自动暂停证据接收。",
                    QSystemTrayIcon.MessageIcon.Information,
                    5000,
                )
            except Exception as exc:
                self.ambient_state_value.setText("开始失败 · Ambient Learning 没有武装")
                self.ambient_state_value.setStyleSheet("color: #ef9d9d; font-weight: 700;")
                QMessageBox.critical(self, "开始 Ambient Learning 失败", f"{type(exc).__name__}: {exc}")
            finally:
                try:
                    live = controller.learning_status_for_ui(refresh=True)
                    self._apply_learning_ui(live)
                    self._apply_ambient_learning_ui(live)
                except Exception:
                    pass

        def stop_ambient_learning(self) -> None:
            try:
                live = controller.learning_status_for_ui(refresh=True)
            except Exception as exc:
                QMessageBox.critical(self, "停止 Ambient Learning 失败", f"{type(exc).__name__}: {exc}")
                return
            self._apply_learning_ui(live)
            self._apply_ambient_learning_ui(live)
            if not bool(live.get("armed", False)):
                self.refresh_status()
                return
            if str(live.get("mode", "") or "") != "autonomous_ambient":
                QMessageBox.information(self, "Ambient Learning 未运行", "当前活动的是手动学习；请使用手动学习的取消/完成入口。")
                return
            answer = QMessageBox.question(
                self,
                "停止只读自动观察",
                "停止后 Resident 会结束当前 Ambient Learning session。已经持久化的只读 observation / recurrence 证据不会被改写成 Human Demonstration，也不会自动准入。\n\n继续吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            try:
                controller.stop_learning(reason="desktop_shell_explicit_ambient_stop")
            except Exception as exc:
                QMessageBox.critical(self, "停止 Ambient Learning 失败", f"{type(exc).__name__}: {exc}")
            finally:
                try:
                    live = controller.learning_status_for_ui(refresh=True)
                    self._apply_learning_ui(live)
                    self._apply_ambient_learning_ui(live)
                except Exception:
                    pass
                self.refresh_status()

        def cancel_manual_learning(self) -> None:
            # The resident status JSON is a process-lifecycle snapshot and is not
            # rewritten for every LS1/LS2 transition.  Cancellation therefore
            # must gate on the authenticated live learning control surface, not
            # the cached lifecycle-derived session id from that file.
            try:
                live = controller.learning_status_for_ui(refresh=True)
            except Exception as exc:
                QMessageBox.critical(self, "取消学习失败", f"{type(exc).__name__}: {exc}")
                return

            self._apply_learning_ui(live)
            self._apply_ambient_learning_ui(live)
            live_armed = bool(live.get("armed", False))
            live_recording = bool(live.get("recording_active", False))
            if live_armed and str(live.get("mode", "") or "") != "manual_supervised":
                QMessageBox.information(self, "手动学习未运行", "当前活动的是 Ambient Learning；请使用‘停止自动观察’。")
                return
            if not live_armed and not live_recording:
                self.refresh_status()
                return

            answer = QMessageBox.question(
                self,
                "取消当前学习",
                "这里会停止/清理当前学习。若当前演示已经在录制，由于本窗口现在是前台，Resident 会按安全规则放弃该次演示而不是错误提交。\n\n继续吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            try:
                controller.stop_learning(reason="desktop_shell_explicit_cancel")
            except Exception as exc:
                QMessageBox.critical(self, "取消学习失败", f"{type(exc).__name__}: {exc}")
            finally:
                # Always converge the card back to Resident-owned live truth,
                # including fail-closed terminal paths and already-stopped races.
                try:
                    live = controller.learning_status_for_ui(refresh=True)
                    self._apply_learning_ui(live)
                    self._apply_ambient_learning_ui(live)
                except Exception:
                    pass
                self.refresh_status()

        def set_hotkey_status(self, snapshot: Mapping[str, Any] | None) -> None:
            payload = dict(snapshot or {})
            system_count = int(payload.get("system_wide_count", 0) or 0)
            self._hotkey_system_wide = system_count > 0
            if self._hotkey_system_wide:
                self.hotkey_value.setText(
                    f"完成并提交：{MANUAL_LEARNING_COMPLETE_HOTKEY} · 系统级热键已注册（目标保持前台）"
                )
                self.hotkey_value.setStyleSheet("color: #8ed9b4;")
            else:
                self.hotkey_value.setText(
                    f"完成并提交：{MANUAL_LEARNING_COMPLETE_HOTKEY} · 系统级注册失败；应用内 fallback 不能用于外部目标提交"
                )
                self.hotkey_value.setStyleSheet("color: #e8bd7b;")

        def complete_learning_from_global_hotkey(self) -> None:
            if not self._hotkey_system_wide:
                tray.showMessage(
                    "コヨリ · 学习完成热键不可用",
                    "系统级热键没有成功注册；为避免破坏前台边界，本次不会提交。",
                    QSystemTrayIcon.MessageIcon.Warning,
                    3500,
                )
                return
            try:
                controller.complete_manual_learning_foreground_safe()
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                if "KOYORI_MANUAL_LEARNING_NOT_ARMED" in message:
                    message = "当前没有已武装的手动学习。请回到コヨリ，确认学习面板显示‘已武装’或‘正在录制’后再按完成热键。"
                elif "KOYORI_MANUAL_RECORDING_NOT_ACTIVE" in message:
                    message = "学习已武装但录制尚未启动。请让目标窗口保持前台，等待学习面板进入‘正在录制’后再完成。"
                tray.showMessage(
                    "コヨリ · 学习未提交",
                    message,
                    QSystemTrayIcon.MessageIcon.Warning,
                    5000,
                )
            else:
                tray.showMessage(
                    "コヨリ · 学习已提交",
                    "目标保持前台完成了正常 HD2 commit；学习 session 已停止。",
                    QSystemTrayIcon.MessageIcon.Information,
                    3500,
                )
            QTimer.singleShot(100, self.refresh_status)

        @observe_background_work('koyori_desktop_shell.run_desktop_shell.ShellWindow.refresh_status', counter='')
        def refresh_status(self) -> None:
            if self.companion_host.panel.isVisible():
                self.companion_host.panel.poll_agenda()
            if self._current_home_section == "system":
                self.refresh_external_computer_use_grant()
                self.refresh_blueprint_proposals()
            hwnd = int(self.winId())
            registered_pid = self._aux_registered_resident_pid
            self._status_reader.request(lambda: controller.collect_home_status(
                auxiliary_hwnd=hwnd, registered_pid=registered_pid))

        def _status_read_failed(self, exc) -> None:
            # Never retain an online badge or usable target after an unreadable
            # snapshot. This projection grants no lifecycle or input authority.
            self._selected_target = {}
            self.target_value.setText("目标状态 UNKNOWN · 状态读取失败")
            snapshot = KoyoriDesktopStatus(
                connected=False, process_state="CONTROL_UNRESPONSIVE", process_id=0,
                started_at_ms=0, updated_at_ms=0, learning_state="UNKNOWN", learning_mode="",
                learning_session_id="", learning_target_hwnd=0, observation_state="UNKNOWN",
                last_error="状态读取失败：" + type(exc).__name__, status_age_ms=0,
                process_alive=None, control_state="UNKNOWN")
            self._apply_status_bundle({"status": snapshot,
                "project_key": str(controller.koyori_project_manifest_path or "")})

        @observe_background_work('desktop_shell.status_apply')
        def _apply_status_bundle(self, bundle) -> None:
            if bundle.get("project_key", "") != str(controller.koyori_project_manifest_path or ""):
                return
            snapshot = bundle["status"]
            connected = bool(snapshot.connected)
            safety_info = dict(bundle.get("safety", {}) or {})
            quarantined = bool(connected and safety_info.get("quarantined", False))
            if quarantined:
                blocked_reason = str(safety_info.get("blocked_reason", "") or "HOST_RESTART_INPUT_SAFETY_UNCERTAIN")
                blocked_run = str(safety_info.get("blocked_run_id", "") or "-")
                blocked_epoch = str(safety_info.get("blocked_host_epoch", "") or "-")
                self.connection_badge.setText("● Resident 安全隔离（需人工确认恢复）")
                self.connection_badge.setStyleSheet(
                    "font-weight: 700; color: #fecdd3; padding: 7px 14px; border-radius: 17px; "
                    "background: #4c1322; border: 1px solid #e11d48;"
                )
            elif connected:
                self.connection_badge.setText("● Resident 在线")
                self.connection_badge.setStyleSheet(
                    "font-weight: 700; color: #a7f3d0; padding: 7px 14px; border-radius: 17px; "
                    "background: #102a22; border: 1px solid #1f5c48;"
                )
            elif snapshot.process_state in {"UNREACHABLE", "CONTROL_UNRESPONSIVE", "IDENTITY_MISMATCH"}:
                self.connection_badge.setText("● Resident 控制面暂未响应（未判定进程死亡）" if snapshot.process_state == "CONTROL_UNRESPONSIVE" else "● Resident 身份记录不一致" if snapshot.process_state == "IDENTITY_MISMATCH" else "● Resident 不可达")
                self.connection_badge.setStyleSheet(
                    "font-weight: 700; color: #fde68a; padding: 7px 14px; border-radius: 17px; "
                    "background: #332411; border: 1px solid #78521b;"
                )
            else:
                self.connection_badge.setText("● Resident 离线")
                self.connection_badge.setStyleSheet(
                    "font-weight: 700; color: #94a3b8; padding: 7px 14px; border-radius: 17px; "
                    "background: #18202d; border: 1px solid #2b384d;"
                )
            self.values["resident"].setText(snapshot.process_state)
            self.values["pid"].setText(str(snapshot.process_id) if snapshot.process_id else "—")
            self.values["uptime"].setText(_format_uptime(snapshot.started_at_ms, int(time.time() * 1000)))
            self.values["observation"].setText(snapshot.observation_state or "—")
            learning_text = snapshot.learning_state
            if snapshot.learning_mode:
                learning_text += f" · {snapshot.learning_mode}"
            live_learning = dict(bundle.get("learning", {}) or {})
            if connected and live_learning:
                self._apply_learning_ui(live_learning)
                self._apply_ambient_learning_ui(live_learning)
            if live_learning:
                live_state = str(live_learning.get("state", "") or live_learning.get("phase", "") or "IDLE")
                live_mode = str(live_learning.get("mode", "") or "")
                learning_text = live_state + (f" · {live_mode}" if live_mode else "")
                live_session = str(live_learning.get("session_id", "") or "")
                live_target = int(live_learning.get("target_hwnd", 0) or 0)
                live_armed = bool(live_learning.get("armed", False))
            else:
                live_session = snapshot.learning_session_id
                live_target = snapshot.learning_target_hwnd
                live_armed = bool(live_session)
            self.values["learning"].setText(learning_text or "IDLE")
            self.values["session"].setText(live_session or "—")
            self.values["target"].setText(str(live_target) if live_target else "—")
            error_text = snapshot.last_error or "None"
            if quarantined:
                error_text = (
                    f"[安全阻断] reason={blocked_reason} | run_id={blocked_run} | "
                    f"host_epoch={blocked_epoch} | 输入释放未确认={bool(safety_info.get('input_safety_uncertain', True))}"
                )
            self.values["error"].setText(error_text)
            self.recover_safety_button.setEnabled(quarantined)
            self.start_button.setEnabled(snapshot.process_state in {"OFFLINE", "STOPPED"} and snapshot.process_alive is False)
            self.restart_button.setEnabled(connected)
            self.stop_button.setEnabled(connected)
            self.refresh_target_button.setEnabled(connected and not live_armed)
            has_target = int((self._selected_target or {}).get("hwnd", 0) or 0) > 0
            live_mode = str(live_learning.get("mode", "") or "") if live_learning else snapshot.learning_mode
            self.begin_learning_button.setEnabled(connected and has_target and not live_armed)
            self.cancel_learning_button.setEnabled(connected and live_armed and live_mode == "manual_supervised")
            self.begin_ambient_button.setEnabled(connected and not live_armed)
            self.stop_ambient_button.setEnabled(connected and live_armed and live_mode == "autonomous_ambient")
            self.open_ambient_review_button.setEnabled(connected)
            if connected:
                self._aux_registered_resident_pid = int(bundle.get("registered_pid", 0))
                self._apply_external_target_context(bundle.get("foreground", {}))
                self._apply_product_window_target_snapshot(bundle.get("window_target", {}))
                self._apply_observation_source_status(bundle.get("observation", {}))
                self._poll_exact_learning_review_navigation(bundle.get("navigation") or {})
            else:
                self._aux_registered_resident_pid = 0
                self._last_window_target_snapshot = {}
                self.window_target_values["status"].setText("UNAVAILABLE · Resident control unavailable")
                for ident in ("profile", "application", "window", "hwnd", "generations", "rebind"):
                    self.window_target_values[ident].setText("—")
                self.bind_product_window_button.setEnabled(False)
                self.unbind_product_window_button.setEnabled(False)
                self.reresolve_product_window_button.setEnabled(False)
                self.show_product_window_status_button.setEnabled(False)
                self.configure_observation_source_button.setEnabled(False)
                self.refresh_observation_source_button.setEnabled(False)
                for ident in ("observation_source", "observation_backend", "observation_mode", "observation_status"):
                    self.window_target_values[ident].setText("UNKNOWN · Resident control unavailable")
            icon = make_icon(connected=connected, warning=(snapshot.process_state in {"UNREACHABLE", "CONTROL_UNRESPONSIVE", "IDENTITY_MISMATCH"} or bool(snapshot.last_error)))
            self.setWindowIcon(icon)
            tray.setIcon(icon)
            tray.setToolTip(
                f"コヨリ · {'Resident 在线' if connected else snapshot.process_state}"
                + (f" · {snapshot.learning_state}" if snapshot.learning_state else "")
            )
            self._last_connected = connected

        def unregister_auxiliary_surface(self) -> None:
            if self._aux_registered_resident_pid <= 0:
                return
            try:
                controller.unregister_auxiliary_surface(SHELL_AUX_SURFACE_ID)
            except Exception:
                pass
            self._aux_registered_resident_pid = 0

        def _companion_can_close(self) -> bool:
            if self.companion_host.can_close():
                return True
            QMessageBox.information(self, "陪伴与桌宠", "伴侣设置正在生效，请等待当前操作完成。")
            return False

        def request_real_close(self) -> bool:
            if not self._companion_can_close():
                return False
            if not workbench_windows(self).close_all():
                return False
            self._allow_close = True
            return self.close()

        def closeEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
            if self._allow_close:
                event.accept()
                return
            if not tray.isVisible():
                if not self._companion_can_close() or not workbench_windows(self).close_all():
                    event.ignore()
                    return
                self.companion_host.close()
                event.accept()
                app.quit()
                return
            event.ignore()
            self.hide()
            tray.showMessage("コヨリ", "主界面已缩到系统托盘；Resident 继续运行。", QSystemTrayIcon.MessageIcon.Information, 1800)

    window = ShellWindow()
    tray = QSystemTrayIcon(make_icon(False), app)
    menu = QMenu()
    open_action = QAction("打开コヨリ", menu)
    blueprint_action = QAction("蓝图工作台", menu)
    refresh_action = QAction("刷新状态", menu)
    background_work_action = QAction("复制后台工作诊断 JSON", menu)
    restart_action = QAction("重启 Resident", menu)
    stop_action = QAction("停止 Resident", menu)
    quit_action = QAction("退出外壳（Resident 保持运行）", menu)
    stop_quit_action = QAction("停止 Resident 并退出", menu)
    menu.addAction(open_action)
    menu.addAction(blueprint_action)
    window.companion_host.attach_tray_menu(menu)
    window.pinned_capabilities.attach_tray_menu(menu)
    window.pinned_capabilities.status_changed.connect(
        lambda message: tray.showMessage("Koyori · 常用能力", message) if not window.isVisible() else None,
    )
    workbenches_menu = menu.addMenu("已打开工作台")
    workbenches_menu.aboutToShow.connect(lambda: workbench_windows(window).populate_menu(workbenches_menu))
    menu.addSeparator()
    menu.addAction(refresh_action)
    menu.addAction(background_work_action)
    menu.addAction(restart_action)
    menu.addAction(stop_action)
    menu.addSeparator()
    menu.addAction(quit_action)
    menu.addAction(stop_quit_action)
    tray.setContextMenu(menu)
    tray.setToolTip("コヨリ · 启动中")
    tray.show()

    learning_hotkey_binding = GlobalHotkeyBinding(
        action_id="learning.complete_manual",
        label="完成并提交手动学习",
        sequence=MANUAL_LEARNING_COMPLETE_HOTKEY,
        native_id=0xAB10,
        native_modifiers=MOD_CONTROL | MOD_ALT | MOD_SHIFT,
        native_virtual_key=0x79,  # VK_F10
    )
    hotkey_manager = GlobalRuntimeHotkeyManager(
        app,
        window,
        bindings=(learning_hotkey_binding,),
        prefer_system_wide=True,
    )
    hotkey_manager.triggered.connect(
        lambda action_id: window.complete_learning_from_global_hotkey()
        if action_id == "learning.complete_manual"
        else None
    )
    hotkey_manager.status_changed.connect(window.set_hotkey_status)
    window.set_hotkey_status(hotkey_manager.register())

    def show_window() -> None:
        window.showNormal()
        window.raise_()
        window.activateWindow()

    def show_companion(tab: int) -> None:
        show_window()
        window.select_home_section("companion")
        window.companion_host.panel.tabs.setCurrentIndex(tab)

    window.companion_host.open_companion_requested.connect(show_companion)
    window.companion_host.show_main_window_requested.connect(show_window)

    def _finish_quit(*, skip_guard: bool = False, skip_unregister: bool = False) -> None:
        if skip_guard:
            window._allow_close = True
            window.close()
        elif not window.request_real_close():
            return
        window._status_refresh_lifetime.close()
        window._status_reader.close()
        window._environment_reader.close()
        tray.hide()
        try:
            try:
                window.companion_host.close()
            finally:
                try:
                    if not skip_unregister:
                        window.unregister_auxiliary_surface()
                    else:
                        window._aux_registered_resident_pid = 0
                finally:
                    hotkey_manager.close()
        finally:
            tray.hide()
            app.quit()

    def quit_shell_only() -> None:
        _finish_quit(skip_guard=False, skip_unregister=False)

    def stop_and_quit() -> None:
        # Draft guards must run before any explicit Resident shutdown.
        if not window._companion_can_close() or not workbench_windows(window).close_all():
            return
        resident_stopped = False
        try:
            controller.stop_resident(timeout_s=8.0, reason="desktop_shell_stop_and_quit")
            resident_stopped = True
        except Exception as exc:
            timed_out = isinstance(exc, TimeoutError)
            message = (
                "等待超时，尚未确认 Resident 已停止并释放进程锁。请稍后在 Home 查看状态。"
                if timed_out else f"{type(exc).__name__}: {str(exc)[:240]}"
            )
            answer = QMessageBox.question(
                window,
                "尚未确认 Resident 停止" if timed_out else "停止 Resident 失败",
                f"{message}\n\n仍然只退出 Home 吗？这不会强制结束 Resident。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        _finish_quit(skip_guard=True, skip_unregister=resident_stopped)

    def copy_background_work_diagnostics() -> None:
        from automation_studio.background_work_diagnostics import background_work
        payload = {"desktop": background_work.snapshot()}
        try:
            payload["resident"] = controller.background_work_diagnostics()
        except Exception as exc:
            payload["resident_error"] = f"{type(exc).__name__}: {exc}"
        app.clipboard().setText(json.dumps(payload, ensure_ascii=False, indent=2))

    background_work_action.triggered.connect(copy_background_work_diagnostics)
    open_action.triggered.connect(show_window)
    blueprint_action.triggered.connect(lambda: window._launch_surface("Blueprint Studio", controller.launch_blueprint_studio))
    refresh_action.triggered.connect(window.refresh_status)
    restart_action.triggered.connect(lambda: window._run_action("重启 Resident", controller.restart_resident))
    stop_action.triggered.connect(lambda: window._run_action("停止 Resident", controller.stop_resident))
    quit_action.triggered.connect(quit_shell_only)
    stop_quit_action.triggered.connect(stop_and_quit)
    tray.activated.connect(lambda reason: show_window() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)

    window.show()
    if not bool(args.no_autostart_resident):
        QTimer.singleShot(50, lambda: window._run_action("启动 Resident", controller.ensure_resident_running))
    else:
        QTimer.singleShot(50, window.refresh_status)

    timer = QTimer(window)
    timer.setInterval(max(400, int(args.poll_ms)))
    timer.timeout.connect(window.refresh_status)
    from automation_studio.ui_qt.visible_refresh_timer import bind_visible_refresh
    window._status_refresh_lifetime = bind_visible_refresh(window, timer)
    rc = int(app.exec())
    try:
        try:
            window._environment_reader.close()
        finally:
            try:
                window.companion_host.close()
            finally:
                try:
                    window.unregister_auxiliary_surface()
                finally:
                    hotkey_manager.close()
    finally:
        tray.hide()
        lock.unlock()
    return rc


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_desktop_shell(args)


if __name__ == "__main__":
    raise SystemExit(main())
