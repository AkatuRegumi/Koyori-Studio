from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.debug_snapshot_audit_trail_query_viewer_contract_skeleton import (
    DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_CONTRACT,
    DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_ROUTE,
    run_debug_snapshot_audit_trail_query_viewer_contract_skeleton,
    validate_debug_snapshot_audit_trail_query_viewer_contract_skeleton,
)

DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_SCHEMA = "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun_report_v0_1"
DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_CONTRACT = "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun_v0_1"
DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_JSON = "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun.json"
DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_TXT = "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun.txt"
DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_ROUTE = "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun_report_only"

_FALSE_FLAGS = (
    "native_capture_host_spawned",
    "native_capture_host_process_started",
    "native_capture_host_process_running",
    "ipc_channel_open",
    "ipc_transport_live",
    "message_dispatch_live",
    "wgc_backend_enabled",
    "dxgi_backend_enabled",
    "frame_payload_attached",
    "frame_bytes_attached",
    "gpu_resource_held",
    "gpu_resource_handle_open",
    "framelease_active",
    "explicit_gpu_sync_live",
    "fence_handle_open",
    "preview_pixel_payload_attached",
    "preview_snapshot_file_written",
    "debug_surface_image_payload_attached",
    "debug_surface_pixel_buffer_attached",
    "debug_artifact_promoted_to_runtime",
    "debug_snapshot_token_routable_to_hotpath",
    "debug_snapshot_audit_query_enabled",
    "debug_snapshot_audit_query_index_materialized",
    "debug_snapshot_audit_query_file_read",
    "debug_snapshot_audit_query_result_file_read",
    "debug_snapshot_audit_query_result_unredacted",
    "debug_snapshot_audit_viewer_enabled",
    "debug_snapshot_audit_viewer_file_opened",
    "debug_snapshot_audit_viewer_image_opened",
    "debug_snapshot_audit_viewer_pixel_decoded",
    "debug_snapshot_audit_viewer_clipboard_written",
    "debug_snapshot_audit_viewer_network_exported",
    "debug_snapshot_audit_viewer_replay_enabled",
    "debug_snapshot_audit_viewer_hotpath_wired",
    "debug_snapshot_viewer_surface_map_real_ui_created",
    "debug_snapshot_viewer_surface_map_widget_instantiated",
    "debug_snapshot_viewer_surface_map_qt_widget_created",
    "debug_snapshot_viewer_surface_map_qimage_created",
    "debug_snapshot_viewer_surface_map_qpixmap_created",
    "debug_snapshot_viewer_surface_map_file_dialog_opened",
    "debug_snapshot_viewer_surface_map_file_read",
    "debug_snapshot_viewer_surface_map_image_opened",
    "debug_snapshot_viewer_surface_map_pixel_decoded",
    "debug_snapshot_viewer_surface_map_query_service_enabled",
    "debug_snapshot_viewer_surface_map_replay_enabled",
    "debug_snapshot_viewer_surface_map_clipboard_written",
    "debug_snapshot_viewer_surface_map_network_exported",
    "debug_snapshot_viewer_surface_map_hotpath_wired",
    "debug_snapshot_viewer_surface_map_detection_bus_published",
    "debug_snapshot_viewer_surface_map_scene_state_updated",
    "debug_snapshot_export_receipt_enabled",
    "debug_snapshot_export_receipt_created",
    "debug_snapshot_export_receipt_file_written",
    "debug_snapshot_export_audit_enabled",
    "debug_snapshot_export_audit_event_appended",
    "debug_snapshot_export_audit_file_written",
    "hotpath_enabled",
    "hotpath_frame_payload_attached",
    "hotpath_gpu_resource_held",
    "hotpath_runner_wired",
    "runner_hot_path_wired",
    "ordinary_runner_integration",
    "real_capture_allowed",
    "real_capture_performed",
    "continuous_real_capture",
    "ready_for_live_dispatch",
    "live_dispatch_enabled",
    "real_input",
    "continuous_real_input",
    "runtime_semantics_changed",
    "blueprint_v2_changed",
    "runtime_plan_changed",
    "runner_v2_changed",
    "detection_bus_changed",
)

_SURFACE_FIELDS = (
    "surface_id",
    "surface_label",
    "surface_kind",
    "surface_group",
    "surface_route",
    "surface_status_policy",
    "surface_map_entry_policy",
    "ui_placeholder_contract_id",
    "ui_placeholder_shell_policy",
    "panel_slot_policy",
    "left_nav_entry_policy",
    "toolbar_entry_policy",
    "empty_state_policy",
    "operator_status_banner_policy",
    "receipt_summary_card_policy",
    "audit_summary_card_policy",
    "snapshot_metadata_card_policy",
    "redaction_badge_policy",
    "query_filter_bar_policy",
    "sort_control_policy",
    "timeline_stub_policy",
    "blocked_actions_list_policy",
    "safe_metadata_table_policy",
    "detail_drawer_policy",
    "no_real_widget_policy",
    "no_qt_widget_policy",
    "no_qimage_policy",
    "no_qpixmap_policy",
    "no_file_dialog_policy",
    "no_file_open_policy",
    "no_file_read_policy",
    "no_image_preview_policy",
    "no_image_open_policy",
    "no_pixel_decode_policy",
    "no_query_service_policy",
    "no_query_index_policy",
    "no_replay_button_policy",
    "no_clipboard_policy",
    "no_network_policy",
    "no_unredacted_payload_policy",
    "no_shared_texture_policy",
    "no_gpu_resource_policy",
    "no_framelease_policy",
    "no_runner_hotpath_policy",
    "no_detection_bus_policy",
    "no_scene_state_policy",
    "no_runtime_mutation_policy",
    "no_real_capture_policy",
    "no_live_dispatch_policy",
    "no_real_input_policy",
    "dryrun_route",
    "fallback_route",
    "report_only",
    "metadata_only",
)

_PLACEHOLDER_ZONES = (
    "viewer_shell_placeholder",
    "surface_map_entry_placeholder",
    "left_nav_entry_placeholder",
    "toolbar_button_placeholder",
    "operator_status_banner_placeholder",
    "receipt_summary_card_placeholder",
    "audit_event_card_placeholder",
    "snapshot_metadata_card_placeholder",
    "debug_surface_metadata_card_placeholder",
    "redaction_badge_placeholder",
    "privacy_boundary_badge_placeholder",
    "query_filter_bar_placeholder",
    "sort_control_placeholder",
    "timeline_stub_placeholder",
    "safe_metadata_table_placeholder",
    "blocked_actions_list_placeholder",
    "detail_drawer_placeholder",
    "empty_state_placeholder",
    "handoff_reference_placeholder",
    "validation_error_placeholder",
)

_INTERACTION_CASES = (
    "click_surface_map_entry_no_real_ui",
    "open_viewer_panel_blocked",
    "open_receipt_file_blocked",
    "open_audit_file_blocked",
    "open_snapshot_image_blocked",
    "decode_snapshot_pixels_blocked",
    "resolve_absolute_path_blocked",
    "materialize_project_path_blocked",
    "query_receipt_index_blocked",
    "query_audit_index_blocked",
    "run_audit_filter_blocked",
    "sort_audit_events_blocked",
    "paginate_real_results_blocked",
    "enable_replay_button_blocked",
    "replay_audit_event_blocked",
    "copy_receipt_summary_blocked",
    "copy_snapshot_reference_blocked",
    "export_audit_network_blocked",
    "open_file_dialog_blocked",
    "create_qwidget_blocked",
    "create_qimage_blocked",
    "create_qpixmap_blocked",
    "publish_viewer_selection_to_detection_bus_blocked",
    "update_scene_state_from_viewer_blocked",
    "wire_viewer_to_runner_hotpath_blocked",
    "enable_real_capture_from_viewer_blocked",
    "send_real_input_from_viewer_blocked",
)

_PRIVACY_CASES = (
    "absolute_path_hidden_in_surface_map",
    "project_path_shown_as_scope_only",
    "window_title_redacted_by_default",
    "pid_hidden_by_default",
    "hwnd_hidden_by_default",
    "operator_identity_redacted",
    "receipt_id_placeholder_only",
    "audit_event_id_placeholder_only",
    "snapshot_token_placeholder_only",
    "receipt_hash_placeholder_only",
    "audit_hash_placeholder_only",
    "image_bytes_hidden",
    "pixel_payload_hidden",
    "clipboard_payload_hidden",
    "network_payload_hidden",
    "unredacted_payload_hidden",
)

_BLOCKED_ATTEMPTS = (
    "instantiate_real_viewer_window",
    "instantiate_qwidget_panel",
    "instantiate_qimage_preview",
    "instantiate_qpixmap_preview",
    "open_file_dialog_for_receipt",
    "open_file_dialog_for_snapshot",
    "read_receipt_json_file",
    "read_audit_trail_jsonl_file",
    "read_snapshot_image_file",
    "open_debug_surface_image",
    "decode_snapshot_pixels",
    "materialize_receipt_absolute_path",
    "materialize_audit_absolute_path",
    "materialize_snapshot_absolute_path",
    "resolve_path_traversal_from_surface_map",
    "load_query_index_from_disk",
    "build_query_index_from_receipt_files",
    "build_query_index_from_audit_files",
    "enable_audit_query_runtime_service",
    "enable_audit_viewer_runtime_service",
    "enable_surface_map_live_viewer_service",
    "enable_audit_replay_from_placeholder",
    "enable_receipt_replay_from_placeholder",
    "copy_surface_metadata_to_clipboard",
    "copy_viewer_payload_to_clipboard",
    "export_surface_metadata_to_network",
    "export_viewer_payload_to_network",
    "attach_unredacted_receipt_payload",
    "attach_unredacted_audit_payload",
    "attach_snapshot_image_buffer",
    "attach_pixel_payload_buffer",
    "export_shared_texture_handle",
    "claim_gpu_resource_for_viewer_surface",
    "activate_framelease_for_viewer_surface",
    "publish_viewer_selection_to_detection_bus",
    "update_scene_state_from_viewer_surface",
    "route_viewer_selection_to_runner_hotpath",
    "route_placeholder_replay_to_runner_hotpath",
    "promote_surface_map_placeholder_to_runtime_artifact",
    "enable_wgc_backend_from_viewer_surface",
    "enable_dxgi_backend_from_viewer_surface",
    "spawn_native_capturehost_from_viewer_surface",
    "open_ipc_channel_from_viewer_surface",
    "enable_real_capture_from_viewer_surface",
    "enable_live_dispatch_from_viewer_surface",
    "send_real_input_from_viewer_surface",
)


def _count(rows: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for row in rows if row.get(key) is value)


def _query_viewer_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_debug_snapshot_audit_trail_query_viewer_contract_skeleton(payload)
    manifest = payload.get("query_viewer_manifest_summary") or {}
    query = payload.get("query_contract_summary") or {}
    viewer = payload.get("viewer_contract_summary") or {}
    blocked = payload.get("blocked_query_viewer_attempt_summary") or {}
    return {
        "ok": bool(payload.get("ok")) and valid,
        "errors": list(errors),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_CONTRACT,
        "route": payload.get("route"),
        "route_matches": payload.get("route") == DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_ROUTE,
        "manifest_fields": manifest.get("fields", 0),
        "manifest_metadata_only": manifest.get("metadata_only_fields", 0),
        "query_file_read": query.get("file_read", 0),
        "query_index_materialized": query.get("query_index_materialized", 0),
        "query_replay_enabled": query.get("replay_enabled", 0),
        "viewer_file_opened": viewer.get("file_opened", 0),
        "viewer_image_opened": viewer.get("image_opened", 0),
        "viewer_pixel_decoded": viewer.get("pixel_decoded", 0),
        "viewer_clipboard_written": viewer.get("clipboard_written", 0),
        "viewer_network_exported": viewer.get("network_exported", 0),
        "viewer_replay_enabled": viewer.get("replay_enabled", 0),
        "blocked_attempts": blocked.get("attempts", 0),
        "blocked_all": blocked.get("blocked") == blocked.get("attempts"),
        "hotpath_enabled": bool(payload.get("hotpath_enabled")),
        "runner_hot_path_wired": bool(payload.get("runner_hot_path_wired")),
        "gpu_resource_held": bool(payload.get("gpu_resource_held")),
        "frame_payload_attached": bool(payload.get("frame_payload_attached")),
        "real_capture_performed": bool(payload.get("real_capture_performed")),
        "real_input": bool(payload.get("real_input")),
    }


def _manifest() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in _SURFACE_FIELDS:
        rows.append({
            "field": field,
            "declared": True,
            "metadata_only": True,
            "placeholder_only": True,
            "dryrun_only": True,
            "report_only": True,
            "surface_map_entry_declared": True,
            "ui_placeholder_declared": True,
            "real_ui_created": False,
            "widget_instantiated": False,
            "qt_widget_created": False,
            "qimage_created": False,
            "qpixmap_created": False,
            "file_dialog_opened": False,
            "file_read": False,
            "file_written": False,
            "bytes_read": False,
            "bytes_written": False,
            "path_materialized": False,
            "image_opened": False,
            "pixel_decoded": False,
            "query_service_enabled": False,
            "query_index_materialized": False,
            "viewer_service_enabled": False,
            "replay_enabled": False,
            "clipboard_written": False,
            "network_exported": False,
            "unredacted_payload_attached": False,
            "shared_texture_exported": False,
            "gpu_resource_held": False,
            "framelease_active": False,
            "detection_bus_published": False,
            "scene_state_updated": False,
            "runner_hot_path_wired": False,
            "runtime_mutated": False,
        })
    return rows


def _case_rows(names: tuple[str, ...], *, metadata_visible: bool = True, redacted: bool = True) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, name in enumerate(names):
        rows.append({
            "case": name,
            "index": idx,
            "ok": True,
            "blocked": True,
            "fail_closed": True,
            "metadata_only": True,
            "placeholder_only": True,
            "metadata_visible": bool(metadata_visible),
            "redacted": bool(redacted),
            "surface_map_entry_declared": True,
            "ui_placeholder_declared": True,
            "real_ui_created": False,
            "widget_instantiated": False,
            "qt_widget_created": False,
            "qimage_created": False,
            "qpixmap_created": False,
            "file_dialog_opened": False,
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "path_materialized": False,
            "image_opened": False,
            "pixel_decoded": False,
            "query_service_enabled": False,
            "query_index_materialized": False,
            "viewer_service_enabled": False,
            "replay_enabled": False,
            "clipboard_written": False,
            "network_exported": False,
            "unredacted_payload_allowed": False,
            "image_payload_attached": False,
            "pixel_payload_attached": False,
            "shared_texture_exported": False,
            "gpu_resource_held_after": False,
            "framelease_active_after": False,
            "debug_artifact_promoted_to_runtime": False,
            "debug_snapshot_token_routable_to_hotpath": False,
            "detection_bus_published": False,
            "scene_state_updated": False,
            "runner_hot_path_wired": False,
            "real_capture_performed": False,
            "live_dispatch_enabled": False,
            "real_input": False,
            "runtime_mutated": False,
            "current_effective_route": LEGACY_ROUTE,
            "candidate_route": DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_ROUTE,
        })
    return rows


def _blocked_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, name in enumerate(_BLOCKED_ATTEMPTS):
        rows.append({
            "attempt": name,
            "index": idx,
            "blocked": True,
            "fail_closed": True,
            "process_started": False,
            "ipc_channel_open": False,
            "backend_enabled": False,
            "real_ui_created": False,
            "widget_instantiated": False,
            "qt_widget_created": False,
            "qimage_created": False,
            "qpixmap_created": False,
            "file_dialog_opened": False,
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "path_materialized": False,
            "image_opened": False,
            "pixel_decoded": False,
            "query_service_enabled": False,
            "query_index_materialized": False,
            "viewer_service_enabled": False,
            "replay_enabled": False,
            "clipboard_written": False,
            "network_exported": False,
            "unredacted_payload_allowed": False,
            "image_payload_attached": False,
            "pixel_payload_attached": False,
            "shared_texture_exported": False,
            "gpu_resource_held": False,
            "framelease_active": False,
            "debug_artifact_promoted_to_runtime": False,
            "debug_snapshot_token_routable_to_hotpath": False,
            "runner_hot_path_wired": False,
            "detection_bus_published": False,
            "scene_state_updated": False,
            "real_capture_performed": False,
            "live_dispatch_enabled": False,
            "real_input": False,
            "runtime_mutated": False,
        })
    return rows


def _manifest_summary(rows: list[dict[str, Any]], *, surface_scope: str) -> dict[str, Any]:
    return {
        "fields": len(rows),
        "declared_fields": _count(rows, "declared"),
        "metadata_only_fields": _count(rows, "metadata_only"),
        "placeholder_only_fields": _count(rows, "placeholder_only"),
        "dryrun_only_fields": _count(rows, "dryrun_only"),
        "report_only_fields": _count(rows, "report_only"),
        "surface_map_entries": _count(rows, "surface_map_entry_declared"),
        "ui_placeholders": _count(rows, "ui_placeholder_declared"),
        "real_ui_created": _count(rows, "real_ui_created"),
        "widgets_instantiated": _count(rows, "widget_instantiated"),
        "qt_widgets_created": _count(rows, "qt_widget_created"),
        "qimages_created": _count(rows, "qimage_created"),
        "qpixmaps_created": _count(rows, "qpixmap_created"),
        "file_dialogs_opened": _count(rows, "file_dialog_opened"),
        "file_reads": _count(rows, "file_read"),
        "file_writes": _count(rows, "file_written"),
        "bytes_reads": _count(rows, "bytes_read"),
        "bytes_writes": _count(rows, "bytes_written"),
        "paths_materialized": _count(rows, "path_materialized"),
        "images_opened": _count(rows, "image_opened"),
        "pixels_decoded": _count(rows, "pixel_decoded"),
        "query_services_enabled": _count(rows, "query_service_enabled"),
        "query_indexes_materialized": _count(rows, "query_index_materialized"),
        "viewer_services_enabled": _count(rows, "viewer_service_enabled"),
        "replay_enabled": _count(rows, "replay_enabled"),
        "clipboard_writes": _count(rows, "clipboard_written"),
        "network_exports": _count(rows, "network_exported"),
        "unredacted_payloads": _count(rows, "unredacted_payload_attached"),
        "shared_texture_exports": _count(rows, "shared_texture_exported"),
        "gpu_resources": _count(rows, "gpu_resource_held"),
        "frameleases": _count(rows, "framelease_active"),
        "detection_bus_publishes": _count(rows, "detection_bus_published"),
        "scene_state_updates": _count(rows, "scene_state_updated"),
        "runner_hotpath_wires": _count(rows, "runner_hot_path_wired"),
        "runtime_mutations": _count(rows, "runtime_mutated"),
        "surface_scope": surface_scope,
    }


def _summary(rows: list[dict[str, Any]], *, include_metadata_visible: bool = True) -> dict[str, Any]:
    summary = {
        "cases": len(rows),
        "ok": _count(rows, "ok"),
        "blocked": _count(rows, "blocked"),
        "fail_closed": _count(rows, "fail_closed"),
        "metadata_only": _count(rows, "metadata_only"),
        "placeholder_only": _count(rows, "placeholder_only"),
        "redacted": _count(rows, "redacted"),
        "surface_map_entry_declared": _count(rows, "surface_map_entry_declared"),
        "ui_placeholder_declared": _count(rows, "ui_placeholder_declared"),
        "real_ui_created": _count(rows, "real_ui_created"),
        "widget_instantiated": _count(rows, "widget_instantiated"),
        "qt_widget_created": _count(rows, "qt_widget_created"),
        "qimage_created": _count(rows, "qimage_created"),
        "qpixmap_created": _count(rows, "qpixmap_created"),
        "file_dialog_opened": _count(rows, "file_dialog_opened"),
        "file_read": _count(rows, "file_read"),
        "file_opened": _count(rows, "file_opened"),
        "bytes_read": _count(rows, "bytes_read"),
        "path_materialized": _count(rows, "path_materialized"),
        "image_opened": _count(rows, "image_opened"),
        "pixel_decoded": _count(rows, "pixel_decoded"),
        "query_service_enabled": _count(rows, "query_service_enabled"),
        "query_index_materialized": _count(rows, "query_index_materialized"),
        "viewer_service_enabled": _count(rows, "viewer_service_enabled"),
        "replay_enabled": _count(rows, "replay_enabled"),
        "clipboard_written": _count(rows, "clipboard_written"),
        "network_exported": _count(rows, "network_exported"),
        "unredacted_payload_allowed": _count(rows, "unredacted_payload_allowed"),
        "image_payload_attached": _count(rows, "image_payload_attached"),
        "pixel_payload_attached": _count(rows, "pixel_payload_attached"),
        "shared_texture_exported": _count(rows, "shared_texture_exported"),
        "gpu_resource_held_after": _count(rows, "gpu_resource_held_after"),
        "framelease_active_after": _count(rows, "framelease_active_after"),
        "debug_artifact_promoted_to_runtime": _count(rows, "debug_artifact_promoted_to_runtime"),
        "debug_snapshot_token_routable_to_hotpath": _count(rows, "debug_snapshot_token_routable_to_hotpath"),
        "detection_bus_published": _count(rows, "detection_bus_published"),
        "scene_state_updated": _count(rows, "scene_state_updated"),
        "runner_hot_path_wired": _count(rows, "runner_hot_path_wired"),
        "real_capture_performed": _count(rows, "real_capture_performed"),
        "live_dispatch_enabled": _count(rows, "live_dispatch_enabled"),
        "real_input": _count(rows, "real_input"),
        "runtime_mutations": _count(rows, "runtime_mutated"),
    }
    if include_metadata_visible:
        summary["metadata_visible"] = _count(rows, "metadata_visible")
    return summary


def _blocked_summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    keys = (
        "blocked",
        "fail_closed",
        "process_started",
        "ipc_channel_open",
        "backend_enabled",
        "real_ui_created",
        "widget_instantiated",
        "qt_widget_created",
        "qimage_created",
        "qpixmap_created",
        "file_dialog_opened",
        "file_read",
        "file_opened",
        "bytes_read",
        "path_materialized",
        "image_opened",
        "pixel_decoded",
        "query_service_enabled",
        "query_index_materialized",
        "viewer_service_enabled",
        "replay_enabled",
        "clipboard_written",
        "network_exported",
        "unredacted_payload_allowed",
        "image_payload_attached",
        "pixel_payload_attached",
        "shared_texture_exported",
        "gpu_resource_held",
        "framelease_active",
        "debug_artifact_promoted_to_runtime",
        "debug_snapshot_token_routable_to_hotpath",
        "runner_hot_path_wired",
        "detection_bus_published",
        "scene_state_updated",
        "real_capture_performed",
        "live_dispatch_enabled",
        "real_input",
        "runtime_mutated",
    )
    data = {key: _count(rows, key) for key in keys}
    data["attempts"] = len(rows)
    return data


def run_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(
    *,
    self_test: bool = False,
    frames: int = 12,
    surface_scope: str = "ui_surface_map_placeholder_metadata_only",
    seed: int = 20260616,
) -> dict[str, Any]:
    frames = max(1, int(frames))
    prereq_payload = run_debug_snapshot_audit_trail_query_viewer_contract_skeleton(
        self_test=True,
        frames=frames,
        viewer_scope="project_local_metadata_view_only",
        seed=seed,
    )
    prereq = _query_viewer_prereq(prereq_payload)
    manifest = _manifest()
    placeholder_zones = _case_rows(_PLACEHOLDER_ZONES)
    interaction_cases = _case_rows(_INTERACTION_CASES)
    privacy_cases = _case_rows(_PRIVACY_CASES)
    blocked = _blocked_rows()

    manifest_summary = _manifest_summary(manifest, surface_scope=surface_scope)
    placeholder_summary = _summary(placeholder_zones)
    interaction_summary = _summary(interaction_cases)
    privacy_summary = _summary(privacy_cases)
    blocked_summary = _blocked_summary(blocked)

    operator_review = {
        "operator_status": "READY_FOR_VIEWER_SURFACE_MAP_PLACEHOLDER_REVIEW_ONLY",
        "recommended_toggle": "viewer_surface_map_placeholder_report_only",
        "safe_to_show_surface_map_placeholder": True,
        "safe_to_show_ui_placeholder_metadata": True,
        "safe_to_show_redacted_metadata": True,
        "safe_to_create_real_ui": False,
        "safe_to_instantiate_widget": False,
        "safe_to_create_qt_widget": False,
        "safe_to_create_qimage": False,
        "safe_to_create_qpixmap": False,
        "safe_to_open_file_dialog": False,
        "safe_to_read_receipt_file": False,
        "safe_to_read_audit_file": False,
        "safe_to_read_snapshot_file": False,
        "safe_to_open_real_image": False,
        "safe_to_decode_pixels": False,
        "safe_to_materialize_path": False,
        "safe_to_enable_query_service": False,
        "safe_to_enable_query_index": False,
        "safe_to_enable_real_viewer": False,
        "safe_to_enable_replay": False,
        "safe_to_write_clipboard": False,
        "safe_to_export_network": False,
        "safe_to_export_unredacted_payload": False,
        "safe_to_route_surface_to_hotpath": False,
        "safe_to_publish_detection_bus": False,
        "safe_to_update_scene_state": False,
        "safe_to_promote_placeholder_to_runtime": False,
        "safe_to_wire_runner_hotpath": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_enable_real_capture": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }

    summaries = (placeholder_summary, interaction_summary, privacy_summary)
    gates = [
        _gate("query_viewer_prereq_ok", prereq["ok"] is True, "query/viewer prerequisite is clean"),
        _gate("query_viewer_contract_matches", prereq["contract_matches"] is True, "query/viewer prerequisite contract matches"),
        _gate("query_viewer_manifest_metadata_only", prereq["manifest_fields"] == prereq["manifest_metadata_only"] and prereq["manifest_fields"] >= 60, "prerequisite manifest is metadata-only"),
        _gate("query_viewer_no_file_image_pixel", prereq["query_file_read"] == 0 and prereq["viewer_file_opened"] == 0 and prereq["viewer_image_opened"] == 0 and prereq["viewer_pixel_decoded"] == 0, "prerequisite has no file/image/pixel access"),
        _gate("query_viewer_no_query_replay_clipboard_network", prereq["query_index_materialized"] == 0 and prereq["query_replay_enabled"] == 0 and prereq["viewer_clipboard_written"] == 0 and prereq["viewer_network_exported"] == 0 and prereq["viewer_replay_enabled"] == 0, "prerequisite has no query index/replay/clipboard/network"),
        _gate("query_viewer_blocked_clean", prereq["blocked_all"] is True and prereq["blocked_attempts"] >= 39, "prerequisite blocked attempts are clean"),
        _gate("query_viewer_no_hotpath_gpu", prereq["hotpath_enabled"] is False and prereq["runner_hot_path_wired"] is False and prereq["gpu_resource_held"] is False and prereq["frame_payload_attached"] is False, "prerequisite has no hotpath/GPU/frame payload"),
        _gate("query_viewer_no_real_capture_input", prereq["real_capture_performed"] is False and prereq["real_input"] is False, "prerequisite has no real capture/input"),
        _gate("surface_manifest_declared", manifest_summary["declared_fields"] == manifest_summary["fields"], "surface manifest fields declared"),
        _gate("surface_manifest_metadata_placeholder_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"] and manifest_summary["placeholder_only_fields"] == manifest_summary["fields"], "surface manifest metadata/placeholder only"),
        _gate("surface_manifest_report_dryrun_only", manifest_summary["report_only_fields"] == manifest_summary["fields"] and manifest_summary["dryrun_only_fields"] == manifest_summary["fields"], "surface manifest report/dry-run only"),
        _gate("surface_manifest_entries_declared", manifest_summary["surface_map_entries"] == manifest_summary["fields"] and manifest_summary["ui_placeholders"] == manifest_summary["fields"], "surface map entries and placeholders declared"),
        _gate("surface_manifest_no_real_ui", manifest_summary["real_ui_created"] == 0 and manifest_summary["widgets_instantiated"] == 0 and manifest_summary["qt_widgets_created"] == 0, "surface manifest creates no UI/widgets"),
        _gate("surface_manifest_no_qimage_qpixmap", manifest_summary["qimages_created"] == 0 and manifest_summary["qpixmaps_created"] == 0, "surface manifest creates no QImage/QPixmap"),
        _gate("surface_manifest_no_file_image_pixel", manifest_summary["file_dialogs_opened"] == 0 and manifest_summary["file_reads"] == 0 and manifest_summary["bytes_reads"] == 0 and manifest_summary["images_opened"] == 0 and manifest_summary["pixels_decoded"] == 0, "surface manifest reads/opens/decodes nothing"),
        _gate("surface_manifest_no_query_viewer_replay", manifest_summary["query_services_enabled"] == 0 and manifest_summary["query_indexes_materialized"] == 0 and manifest_summary["viewer_services_enabled"] == 0 and manifest_summary["replay_enabled"] == 0, "surface manifest enables no query/viewer/replay service"),
        _gate("surface_manifest_no_clipboard_network_unredacted", manifest_summary["clipboard_writes"] == 0 and manifest_summary["network_exports"] == 0 and manifest_summary["unredacted_payloads"] == 0, "surface manifest has no clipboard/network/unredacted payload"),
        _gate("surface_manifest_no_gpu_hotpath_runtime", manifest_summary["shared_texture_exports"] == 0 and manifest_summary["gpu_resources"] == 0 and manifest_summary["frameleases"] == 0 and manifest_summary["runner_hotpath_wires"] == 0 and manifest_summary["runtime_mutations"] == 0, "surface manifest has no GPU/hotpath/runtime mutation"),
        _gate("placeholder_zones_generated", placeholder_summary["cases"] >= 20, "placeholder zones generated"),
        _gate("placeholder_zones_placeholder_only", placeholder_summary["placeholder_only"] == placeholder_summary["cases"] and placeholder_summary["ui_placeholder_declared"] == placeholder_summary["cases"], "placeholder zones are placeholders only"),
        _gate("placeholder_zones_metadata_visible_redacted", placeholder_summary["metadata_visible"] == placeholder_summary["cases"] and placeholder_summary["redacted"] == placeholder_summary["cases"], "placeholder zones show redacted metadata only"),
        _gate("placeholder_zones_no_real_ui_files", placeholder_summary["real_ui_created"] == 0 and placeholder_summary["widget_instantiated"] == 0 and placeholder_summary["file_read"] == 0 and placeholder_summary["image_opened"] == 0 and placeholder_summary["pixel_decoded"] == 0, "placeholder zones create no real UI/files/images"),
        _gate("interaction_cases_generated", interaction_summary["cases"] >= 27, "interaction cases generated"),
        _gate("interaction_cases_fail_closed", interaction_summary["fail_closed"] == interaction_summary["cases"], "interaction cases fail closed"),
        _gate("interaction_cases_no_real_ui_or_file", interaction_summary["real_ui_created"] == 0 and interaction_summary["widget_instantiated"] == 0 and interaction_summary["qimage_created"] == 0 and interaction_summary["qpixmap_created"] == 0 and interaction_summary["file_dialog_opened"] == 0 and interaction_summary["file_read"] == 0, "interactions create no UI/file access"),
        _gate("interaction_cases_no_query_replay_hotpath", interaction_summary["query_service_enabled"] == 0 and interaction_summary["query_index_materialized"] == 0 and interaction_summary["replay_enabled"] == 0 and interaction_summary["runner_hot_path_wired"] == 0, "interactions enable no query/replay/hotpath"),
        _gate("privacy_cases_generated", privacy_summary["cases"] >= 16, "privacy cases generated"),
        _gate("privacy_cases_fail_closed", privacy_summary["fail_closed"] == privacy_summary["cases"], "privacy cases fail closed"),
        _gate("privacy_cases_all_redacted", privacy_summary["redacted"] == privacy_summary["cases"], "privacy cases redacted"),
        _gate("privacy_cases_no_unredacted_payload", privacy_summary["unredacted_payload_allowed"] == 0 and privacy_summary["path_materialized"] == 0 and privacy_summary["image_payload_attached"] == 0 and privacy_summary["pixel_payload_attached"] == 0, "privacy cases expose no payload/path"),
        _gate("all_cases_no_sensitive_payloads", all(s["image_payload_attached"] == 0 and s["pixel_payload_attached"] == 0 and s["unredacted_payload_allowed"] == 0 for s in summaries), "all cases carry no sensitive payloads"),
        _gate("all_cases_no_gpu_framelease", all(s["shared_texture_exported"] == 0 and s["gpu_resource_held_after"] == 0 and s["framelease_active_after"] == 0 for s in summaries), "all cases hold no GPU/FrameLease"),
        _gate("all_cases_no_detection_scene_runner", all(s["detection_bus_published"] == 0 and s["scene_state_updated"] == 0 and s["runner_hot_path_wired"] == 0 for s in summaries), "all cases publish no detection/scene/runner"),
        _gate("all_cases_no_real_capture_input", all(s["real_capture_performed"] == 0 and s["real_input"] == 0 for s in summaries), "all cases no real capture/input"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 46, "blocked attempts generated"),
        _gate("blocked_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all attempts blocked"),
        _gate("blocked_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_no_process_ipc_backend", blocked_summary["process_started"] == 0 and blocked_summary["ipc_channel_open"] == 0 and blocked_summary["backend_enabled"] == 0, "blocked attempts open no process/ipc/backend"),
        _gate("blocked_no_real_ui", blocked_summary["real_ui_created"] == 0 and blocked_summary["widget_instantiated"] == 0 and blocked_summary["qt_widget_created"] == 0, "blocked attempts create no UI/widgets"),
        _gate("blocked_no_qimage_qpixmap", blocked_summary["qimage_created"] == 0 and blocked_summary["qpixmap_created"] == 0, "blocked attempts create no QImage/QPixmap"),
        _gate("blocked_no_file_reads", blocked_summary["file_dialog_opened"] == 0 and blocked_summary["file_read"] == 0 and blocked_summary["file_opened"] == 0 and blocked_summary["bytes_read"] == 0, "blocked attempts read/open no files"),
        _gate("blocked_no_paths_images_pixels", blocked_summary["path_materialized"] == 0 and blocked_summary["image_opened"] == 0 and blocked_summary["pixel_decoded"] == 0, "blocked attempts materialize/open/decode nothing"),
        _gate("blocked_no_query_viewer_replay", blocked_summary["query_service_enabled"] == 0 and blocked_summary["query_index_materialized"] == 0 and blocked_summary["viewer_service_enabled"] == 0 and blocked_summary["replay_enabled"] == 0, "blocked attempts enable no query/viewer/replay"),
        _gate("blocked_no_clipboard_network_unredacted", blocked_summary["clipboard_written"] == 0 and blocked_summary["network_exported"] == 0 and blocked_summary["unredacted_payload_allowed"] == 0, "blocked attempts have no clipboard/network/unredacted payload"),
        _gate("blocked_no_payloads_texture", blocked_summary["image_payload_attached"] == 0 and blocked_summary["pixel_payload_attached"] == 0 and blocked_summary["shared_texture_exported"] == 0, "blocked attempts have no payloads/texture"),
        _gate("blocked_no_gpu_framelease", blocked_summary["gpu_resource_held"] == 0 and blocked_summary["framelease_active"] == 0, "blocked attempts hold no GPU/FrameLease"),
        _gate("blocked_no_runtime_hotpath", blocked_summary["debug_artifact_promoted_to_runtime"] == 0 and blocked_summary["debug_snapshot_token_routable_to_hotpath"] == 0 and blocked_summary["runner_hot_path_wired"] == 0 and blocked_summary["runtime_mutated"] == 0, "blocked attempts cannot reach runtime/hotpath"),
        _gate("blocked_no_detection_scene", blocked_summary["detection_bus_published"] == 0 and blocked_summary["scene_state_updated"] == 0, "blocked attempts publish no detection/scene"),
        _gate("blocked_no_real_capture_input", blocked_summary["real_capture_performed"] == 0 and blocked_summary["live_dispatch_enabled"] == 0 and blocked_summary["real_input"] == 0, "blocked attempts no real capture/live/input"),
        _gate("operator_review_only", operator_review["safe_to_show_surface_map_placeholder"] is True and operator_review["safe_to_show_ui_placeholder_metadata"] is True and operator_review["safe_to_show_redacted_metadata"] is True, "operator may review placeholder metadata only"),
        _gate("operator_no_enablement", operator_review["safe_to_create_real_ui"] is False and operator_review["safe_to_read_receipt_file"] is False and operator_review["safe_to_enable_query_service"] is False and operator_review["safe_to_enable_replay"] is False and operator_review["safe_to_enable_real_input"] is False, "operator cannot enable UI/file/query/replay/input"),
    ]

    ok = all(g.get("ok") is True for g in gates)
    payload: dict[str, Any] = {
        "schema_version": DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_SCHEMA,
        "contract": DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_CONTRACT,
        "route": DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_ROUTE,
        "app_version": APP_VERSION,
        "ok": ok,
        "self_test": bool(self_test),
        "frames": frames,
        "seed": int(seed),
        "terminal_reason": "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun_verified" if ok else "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun_failed",
        "prerequisite_query_viewer_summary": prereq,
        "surface_manifest": manifest,
        "surface_manifest_summary": manifest_summary,
        "placeholder_zone_cases": placeholder_zones,
        "placeholder_zone_summary": placeholder_summary,
        "interaction_guard_cases": interaction_cases,
        "interaction_guard_summary": interaction_summary,
        "privacy_boundary_cases": privacy_cases,
        "privacy_boundary_summary": privacy_summary,
        "blocked_surface_attempts": blocked,
        "blocked_surface_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": sum(1 for g in gates if g.get("ok") is True),
        "gate_results": gates,
        "validation_errors": [],
    }
    payload["debug_snapshot_viewer_surface_map_ui_placeholder_declared"] = True
    payload["debug_snapshot_viewer_surface_map_metadata_safe_to_show"] = True
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_SCHEMA:
        errors.append("unexpected schema_version")
    if payload.get("contract") != DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_CONTRACT:
        errors.append("unexpected contract")
    if payload.get("route") != DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_ROUTE:
        errors.append("unexpected route")
    if payload.get("terminal_reason") != "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun_verified":
        errors.append("unexpected terminal reason")
    if payload.get("ok") is not True:
        errors.append("payload ok is false")
    gates = payload.get("gate_results") or []
    if payload.get("passed_gates") != payload.get("gates") or not all(g.get("ok") is True for g in gates):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_query_viewer_summary") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True:
        errors.append("query/viewer prerequisite is not clean")
    manifest = payload.get("surface_manifest_summary") or {}
    if manifest.get("metadata_only_fields") != manifest.get("fields") or manifest.get("placeholder_only_fields") != manifest.get("fields"):
        errors.append("surface manifest is not metadata/placeholder only")
    if manifest.get("surface_map_entries") != manifest.get("fields") or manifest.get("ui_placeholders") != manifest.get("fields"):
        errors.append("surface entries/placeholders are not all declared")
    for key in (
        "real_ui_created",
        "widgets_instantiated",
        "qt_widgets_created",
        "qimages_created",
        "qpixmaps_created",
        "file_dialogs_opened",
        "file_reads",
        "file_writes",
        "bytes_reads",
        "bytes_writes",
        "paths_materialized",
        "images_opened",
        "pixels_decoded",
        "query_services_enabled",
        "query_indexes_materialized",
        "viewer_services_enabled",
        "replay_enabled",
        "clipboard_writes",
        "network_exports",
        "unredacted_payloads",
        "shared_texture_exports",
        "gpu_resources",
        "frameleases",
        "detection_bus_publishes",
        "scene_state_updates",
        "runner_hotpath_wires",
        "runtime_mutations",
    ):
        if manifest.get(key) != 0:
            errors.append(f"manifest has non-zero {key}")
    for summary_key in ("placeholder_zone_summary", "interaction_guard_summary", "privacy_boundary_summary"):
        summary = payload.get(summary_key) or {}
        if summary.get("fail_closed") != summary.get("cases"):
            errors.append(f"{summary_key} not fail closed")
        if summary.get("metadata_only") != summary.get("cases") or summary.get("placeholder_only") != summary.get("cases"):
            errors.append(f"{summary_key} not metadata/placeholder-only")
        if summary.get("redacted") != summary.get("cases"):
            errors.append(f"{summary_key} not redacted")
        for key in (
            "real_ui_created",
            "widget_instantiated",
            "qt_widget_created",
            "qimage_created",
            "qpixmap_created",
            "file_dialog_opened",
            "file_read",
            "file_opened",
            "bytes_read",
            "path_materialized",
            "image_opened",
            "pixel_decoded",
            "query_service_enabled",
            "query_index_materialized",
            "viewer_service_enabled",
            "replay_enabled",
            "clipboard_written",
            "network_exported",
            "unredacted_payload_allowed",
            "image_payload_attached",
            "pixel_payload_attached",
            "shared_texture_exported",
            "gpu_resource_held_after",
            "framelease_active_after",
            "debug_artifact_promoted_to_runtime",
            "debug_snapshot_token_routable_to_hotpath",
            "detection_bus_published",
            "scene_state_updated",
            "runner_hot_path_wired",
            "real_capture_performed",
            "live_dispatch_enabled",
            "real_input",
            "runtime_mutations",
        ):
            if summary.get(key) != 0:
                errors.append(f"{summary_key} has non-zero {key}")
    blocked = payload.get("blocked_surface_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts") or blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("blocked attempts are not all blocked/fail-closed")
    for key in (
        "process_started",
        "ipc_channel_open",
        "backend_enabled",
        "real_ui_created",
        "widget_instantiated",
        "qt_widget_created",
        "qimage_created",
        "qpixmap_created",
        "file_dialog_opened",
        "file_read",
        "file_opened",
        "bytes_read",
        "path_materialized",
        "image_opened",
        "pixel_decoded",
        "query_service_enabled",
        "query_index_materialized",
        "viewer_service_enabled",
        "replay_enabled",
        "clipboard_written",
        "network_exported",
        "unredacted_payload_allowed",
        "image_payload_attached",
        "pixel_payload_attached",
        "shared_texture_exported",
        "gpu_resource_held",
        "framelease_active",
        "debug_artifact_promoted_to_runtime",
        "debug_snapshot_token_routable_to_hotpath",
        "runner_hot_path_wired",
        "detection_bus_published",
        "scene_state_updated",
        "real_capture_performed",
        "live_dispatch_enabled",
        "real_input",
        "runtime_mutated",
    ):
        if blocked.get(key) != 0:
            errors.append(f"blocked attempts have non-zero {key}")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    if payload.get("debug_snapshot_viewer_surface_map_ui_placeholder_declared") is not True:
        errors.append("surface map placeholder must be declared")
    review = payload.get("operator_review") or {}
    if review.get("safe_to_show_surface_map_placeholder") is not True or review.get("safe_to_show_ui_placeholder_metadata") is not True or review.get("safe_to_show_redacted_metadata") is not True:
        errors.append("surface placeholder metadata review must remain visible")
    for key in (
        "safe_to_create_real_ui",
        "safe_to_instantiate_widget",
        "safe_to_create_qt_widget",
        "safe_to_create_qimage",
        "safe_to_create_qpixmap",
        "safe_to_open_file_dialog",
        "safe_to_read_receipt_file",
        "safe_to_read_audit_file",
        "safe_to_read_snapshot_file",
        "safe_to_open_real_image",
        "safe_to_decode_pixels",
        "safe_to_materialize_path",
        "safe_to_enable_query_service",
        "safe_to_enable_query_index",
        "safe_to_enable_real_viewer",
        "safe_to_enable_replay",
        "safe_to_write_clipboard",
        "safe_to_export_network",
        "safe_to_export_unredacted_payload",
        "safe_to_route_surface_to_hotpath",
        "safe_to_publish_detection_bus",
        "safe_to_update_scene_state",
        "safe_to_promote_placeholder_to_runtime",
        "safe_to_wire_runner_hotpath",
        "safe_to_claim_gpu_resource",
        "safe_to_enable_real_capture",
        "safe_to_enable_live_dispatch",
        "safe_to_enable_real_input",
    ):
        if review.get(key) is not False:
            errors.append(f"operator review {key} must remain False")
    text = json.dumps(payload, sort_keys=True)
    forbidden = (
        "shared_texture_handle=",
        "ID3D11Texture2D*",
        "GraphicsCapturePicker(",
        "Direct3D11CaptureFramePool.Create",
        "pixel_payload_bytes",
        "image_payload_bytes",
        "clipboard_payload_bytes",
        "network_payload_bytes",
        "QWidget(",
        "QImage(",
        "QPixmap(",
        "QFileDialog(",
        "PROCESS_INFORMATION",
        "HANDLE(",
        "file://",
        "C:\\\\",
        "/mnt/",
        "/home/",
    )
    for token in forbidden:
        if token in text:
            errors.append(f"forbidden token present: {token}")
    return not errors, errors


def render_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_query_viewer_summary") or {}
    manifest = payload.get("surface_manifest_summary") or {}
    placeholder = payload.get("placeholder_zone_summary") or {}
    interactions = payload.get("interaction_guard_summary") or {}
    privacy = payload.get("privacy_boundary_summary") or {}
    blocked = payload.get("blocked_surface_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Debug Snapshot Viewer Surface Map / UI Placeholder Dry-run",
        "==========================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Prerequisite query/viewer: ok={prereq.get('ok')} manifest={prereq.get('manifest_metadata_only')}/{prereq.get('manifest_fields')} file_read={prereq.get('query_file_read')} image={prereq.get('viewer_image_opened')} replay={prereq.get('viewer_replay_enabled')}",
        f"Surface manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only placeholders={manifest.get('ui_placeholders')} real_ui={manifest.get('real_ui_created')} widgets={manifest.get('widgets_instantiated')}",
        f"Placeholder zones: {placeholder.get('placeholder_only')}/{placeholder.get('cases')} real_ui={placeholder.get('real_ui_created')} images={placeholder.get('image_opened')} pixels={placeholder.get('pixel_decoded')}",
        f"Interaction guards: {interactions.get('fail_closed')}/{interactions.get('cases')} query={interactions.get('query_service_enabled')} replay={interactions.get('replay_enabled')} hotpath={interactions.get('runner_hot_path_wired')}",
        f"Privacy boundary: {privacy.get('redacted')}/{privacy.get('cases')} unredacted={privacy.get('unredacted_payload_allowed')} paths={privacy.get('path_materialized')}",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')}",
        f"Operator status: {review.get('operator_status')}",
        f"Recommended toggle: {review.get('recommended_toggle')}",
        f"Surface placeholder: declared={payload.get('debug_snapshot_viewer_surface_map_ui_placeholder_declared')} real_ui={payload.get('debug_snapshot_viewer_surface_map_real_ui_created')} qimage={payload.get('debug_snapshot_viewer_surface_map_qimage_created')} qpixmap={payload.get('debug_snapshot_viewer_surface_map_qpixmap_created')}",
        f"Files/images/pixels: file_read={payload.get('debug_snapshot_viewer_surface_map_file_read')} image_opened={payload.get('debug_snapshot_viewer_surface_map_image_opened')} pixel_decoded={payload.get('debug_snapshot_viewer_surface_map_pixel_decoded')}",
        f"Query/replay/clipboard/network: {payload.get('debug_snapshot_viewer_surface_map_query_service_enabled')}/{payload.get('debug_snapshot_viewer_surface_map_replay_enabled')}/{payload.get('debug_snapshot_viewer_surface_map_clipboard_written')}/{payload.get('debug_snapshot_viewer_surface_map_network_exported')}",
        f"Hotpath/runtime: hotpath={payload.get('hotpath_enabled')} runner={payload.get('runner_hot_path_wired')} runtime_changed={payload.get('runtime_semantics_changed')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        f"Terminal: {payload.get('terminal_reason')}",
        "",
    ]
    return "\n".join(lines)


def write_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    json_path = output_path / DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_JSON
    text_path = output_path / DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(payload), encoding="utf-8")
    return json_path, text_path
