from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.debug_snapshot_viewer_surface_map_ui_placeholder_dryrun import (
    DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_CONTRACT,
    DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_ROUTE,
    run_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun,
    validate_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun,
)

DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_SCHEMA = "debug_snapshot_audit_filter_sorting_matrix_report_v0_1"
DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_CONTRACT = "debug_snapshot_audit_filter_sorting_matrix_v0_1"
DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_JSON = "debug_snapshot_audit_filter_sorting_matrix.json"
DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_TXT = "debug_snapshot_audit_filter_sorting_matrix.txt"
DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_ROUTE = "debug_snapshot_audit_filter_sorting_matrix_report_only"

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
    "debug_snapshot_audit_filter_sorting_query_enabled",
    "debug_snapshot_audit_filter_sorting_query_index_materialized",
    "debug_snapshot_audit_filter_sorting_filter_execution_enabled",
    "debug_snapshot_audit_filter_sorting_sort_execution_enabled",
    "debug_snapshot_audit_filter_sorting_pagination_execution_enabled",
    "debug_snapshot_audit_filter_sorting_file_read",
    "debug_snapshot_audit_filter_sorting_file_opened",
    "debug_snapshot_audit_filter_sorting_bytes_read",
    "debug_snapshot_audit_filter_sorting_path_materialized",
    "debug_snapshot_audit_filter_sorting_image_opened",
    "debug_snapshot_audit_filter_sorting_pixel_decoded",
    "debug_snapshot_audit_filter_sorting_clipboard_written",
    "debug_snapshot_audit_filter_sorting_network_exported",
    "debug_snapshot_audit_filter_sorting_replay_enabled",
    "debug_snapshot_audit_filter_sorting_hotpath_wired",
    "debug_snapshot_audit_filter_sorting_detection_bus_published",
    "debug_snapshot_audit_filter_sorting_scene_state_updated",
    "debug_snapshot_audit_filter_sorting_unredacted_payload_allowed",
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

_FILTER_FIELDS = (
    "filter_manifest_id",
    "filter_scope_policy",
    "filter_preset_id_placeholder",
    "filter_by_time_range_policy",
    "filter_by_project_scope_policy",
    "filter_by_event_type_policy",
    "filter_by_receipt_status_policy",
    "filter_by_redaction_status_policy",
    "filter_by_integrity_status_policy",
    "filter_by_snapshot_kind_policy",
    "filter_by_operator_review_policy",
    "filter_by_consent_status_policy",
    "filter_by_export_route_policy",
    "filter_by_failure_reason_policy",
    "filter_by_generation_policy",
    "filter_by_retention_policy",
    "filter_by_privacy_boundary_policy",
    "filter_by_blocked_attempt_policy",
    "filter_by_surface_placeholder_policy",
    "filter_by_hotpath_block_policy",
    "filter_expression_metadata_schema",
    "filter_no_real_query_policy",
    "filter_no_index_policy",
    "filter_no_file_read_policy",
    "filter_no_path_materialization_policy",
    "filter_no_replay_policy",
    "filter_no_runtime_mutation_policy",
    "filter_result_count_placeholder_policy",
)

_FILTER_CASES = (
    "filter_by_receipt_id_metadata_only",
    "filter_by_audit_event_id_metadata_only",
    "filter_by_time_range_metadata_only",
    "filter_by_project_scope_metadata_only",
    "filter_by_event_type_metadata_only",
    "filter_by_redaction_status_metadata_only",
    "filter_by_integrity_status_metadata_only",
    "filter_by_snapshot_kind_metadata_only",
    "filter_by_operator_review_metadata_only",
    "filter_by_consent_status_metadata_only",
    "filter_by_export_route_metadata_only",
    "filter_by_failure_reason_metadata_only",
    "filter_by_generation_metadata_only",
    "filter_by_retention_policy_metadata_only",
    "filter_by_privacy_boundary_metadata_only",
    "filter_by_blocked_attempt_metadata_only",
    "filter_missing_consent_rejected",
    "filter_real_file_path_rejected",
    "filter_unredacted_payload_rejected",
    "filter_image_bytes_rejected",
    "filter_pixel_payload_rejected",
    "filter_replay_route_rejected",
    "filter_hotpath_route_rejected",
    "filter_query_index_materialization_rejected",
)

_SORT_CASES = (
    "sort_by_captured_at_desc_metadata_only",
    "sort_by_captured_at_asc_metadata_only",
    "sort_by_receipt_id_metadata_only",
    "sort_by_audit_event_id_metadata_only",
    "sort_by_event_type_metadata_only",
    "sort_by_redaction_status_metadata_only",
    "sort_by_integrity_status_metadata_only",
    "sort_by_operator_review_metadata_only",
    "sort_by_generation_token_metadata_only",
    "sort_by_retention_status_metadata_only",
    "sort_by_export_route_metadata_only",
    "sort_by_failure_reason_metadata_only",
    "sort_stable_tiebreaker_placeholder_only",
    "sort_locale_collation_blocked",
    "sort_reads_real_records_blocked",
    "sort_materializes_paths_blocked",
    "sort_replay_results_blocked",
    "sort_hotpath_results_blocked",
)

_PAGE_CASES = (
    "page_size_placeholder_metadata_only",
    "cursor_token_placeholder_only",
    "next_page_placeholder_only",
    "previous_page_placeholder_only",
    "total_count_placeholder_only",
    "empty_result_placeholder_only",
    "page_reads_real_index_blocked",
    "page_loads_receipt_file_blocked",
    "page_loads_audit_file_blocked",
    "page_hotpath_route_blocked",
)

_PRIVACY_CASES = (
    "absolute_path_hidden_in_filter_results",
    "window_title_redacted_by_default",
    "pid_hidden_by_default",
    "hwnd_hidden_by_default",
    "operator_identity_redacted",
    "receipt_id_placeholder_only",
    "audit_event_id_placeholder_only",
    "snapshot_token_placeholder_only",
    "receipt_hash_placeholder_only",
    "audit_hash_placeholder_only",
    "filter_expression_sanitized",
    "sort_key_allowlist_only",
    "cursor_token_placeholder_only",
    "image_bytes_hidden",
    "pixel_payload_hidden",
    "clipboard_payload_hidden",
    "network_payload_hidden",
    "unredacted_payload_hidden",
)

_BLOCKED_ATTEMPTS = (
    "enable_real_audit_filter_query",
    "materialize_filter_query_index",
    "read_receipt_files_for_filtering",
    "read_audit_files_for_filtering",
    "read_snapshot_files_for_filtering",
    "open_snapshot_image_from_filter_result",
    "decode_snapshot_pixels_from_filter_result",
    "materialize_absolute_path_from_filter_result",
    "resolve_path_traversal_from_filter_expression",
    "execute_unredacted_filter_expression",
    "sort_real_audit_records",
    "sort_by_unredacted_window_title",
    "sort_by_absolute_file_path",
    "paginate_real_query_results",
    "load_next_page_from_disk",
    "build_cursor_from_real_path",
    "copy_filter_results_to_clipboard",
    "copy_sort_results_to_clipboard",
    "export_filter_results_to_network",
    "export_sort_results_to_network",
    "attach_filter_result_image_buffer",
    "attach_filter_result_pixel_buffer",
    "attach_unredacted_receipt_payload",
    "attach_unredacted_audit_payload",
    "export_shared_texture_handle_from_result",
    "claim_gpu_resource_for_filter_preview",
    "activate_framelease_for_filter_preview",
    "publish_filter_selection_to_detection_bus",
    "update_scene_state_from_filter_selection",
    "route_filter_selection_to_runner_hotpath",
    "replay_filtered_audit_event",
    "promote_filtered_result_to_runtime_artifact",
    "enable_real_viewer_from_filter_result",
    "create_qwidget_filter_panel",
    "create_qimage_filter_preview",
    "create_qpixmap_filter_preview",
    "open_file_dialog_for_filter_export",
    "enable_wgc_backend_from_filter_result",
    "enable_dxgi_backend_from_filter_result",
    "spawn_native_capturehost_from_filter_result",
    "open_ipc_channel_from_filter_result",
    "enable_real_capture_from_filter_result",
    "enable_live_dispatch_from_filter_result",
    "send_real_input_from_filter_result",
)


def _count(rows: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for row in rows if row.get(key) is value)


def _surface_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(payload)
    manifest = payload.get("surface_manifest_summary") or {}
    placeholder = payload.get("placeholder_zone_summary") or {}
    interactions = payload.get("interaction_guard_summary") or {}
    blocked = payload.get("blocked_surface_attempt_summary") or {}
    return {
        "ok": bool(payload.get("ok")) and valid,
        "errors": list(errors),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_CONTRACT,
        "route": payload.get("route"),
        "route_matches": payload.get("route") == DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_ROUTE,
        "manifest_fields": manifest.get("fields", 0),
        "manifest_metadata_only": manifest.get("metadata_only_fields", 0),
        "placeholder_cases": placeholder.get("cases", 0),
        "placeholder_real_ui_created": placeholder.get("real_ui_created", 0),
        "interaction_query_service_enabled": interactions.get("query_service_enabled", 0),
        "interaction_replay_enabled": interactions.get("replay_enabled", 0),
        "interaction_runner_hotpath_wired": interactions.get("runner_hot_path_wired", 0),
        "blocked_attempts": blocked.get("attempts", 0),
        "blocked_all": blocked.get("blocked") == blocked.get("attempts"),
        "file_read": bool(payload.get("debug_snapshot_viewer_surface_map_file_read")),
        "image_opened": bool(payload.get("debug_snapshot_viewer_surface_map_image_opened")),
        "pixel_decoded": bool(payload.get("debug_snapshot_viewer_surface_map_pixel_decoded")),
        "query_service_enabled": bool(payload.get("debug_snapshot_viewer_surface_map_query_service_enabled")),
        "replay_enabled": bool(payload.get("debug_snapshot_viewer_surface_map_replay_enabled")),
        "hotpath_enabled": bool(payload.get("hotpath_enabled")),
        "runner_hot_path_wired": bool(payload.get("runner_hot_path_wired")),
        "gpu_resource_held": bool(payload.get("gpu_resource_held")),
        "real_capture_performed": bool(payload.get("real_capture_performed")),
        "real_input": bool(payload.get("real_input")),
    }


def _manifest() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in _FILTER_FIELDS:
        rows.append({
            "field": field,
            "declared": True,
            "metadata_only": True,
            "placeholder_only": True,
            "dryrun_only": True,
            "report_only": True,
            "filter_descriptor_declared": True,
            "sort_descriptor_declared": True,
            "query_service_enabled": False,
            "query_index_materialized": False,
            "filter_execution_enabled": False,
            "sort_execution_enabled": False,
            "pagination_execution_enabled": False,
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "path_materialized": False,
            "image_opened": False,
            "pixel_decoded": False,
            "replay_enabled": False,
            "clipboard_written": False,
            "network_exported": False,
            "unredacted_payload_allowed": False,
            "image_payload_attached": False,
            "pixel_payload_attached": False,
            "shared_texture_exported": False,
            "gpu_resource_held": False,
            "framelease_active": False,
            "detection_bus_published": False,
            "scene_state_updated": False,
            "runner_hot_path_wired": False,
            "runtime_mutated": False,
        })
    return rows


def _case_rows(names: tuple[str, ...], *, filter_declared: bool = True, sort_declared: bool = False, page_declared: bool = False) -> list[dict[str, Any]]:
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
            "redacted": True,
            "filter_descriptor_declared": bool(filter_declared),
            "sort_descriptor_declared": bool(sort_declared),
            "pagination_descriptor_declared": bool(page_declared),
            "query_service_enabled": False,
            "query_index_materialized": False,
            "filter_execution_enabled": False,
            "sort_execution_enabled": False,
            "pagination_execution_enabled": False,
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "path_materialized": False,
            "image_opened": False,
            "pixel_decoded": False,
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
            "candidate_route": DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_ROUTE,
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
            "query_service_enabled": False,
            "query_index_materialized": False,
            "filter_execution_enabled": False,
            "sort_execution_enabled": False,
            "pagination_execution_enabled": False,
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "path_materialized": False,
            "image_opened": False,
            "pixel_decoded": False,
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


def _manifest_summary(rows: list[dict[str, Any]], *, filter_scope: str) -> dict[str, Any]:
    return {
        "fields": len(rows),
        "declared_fields": _count(rows, "declared"),
        "metadata_only_fields": _count(rows, "metadata_only"),
        "placeholder_only_fields": _count(rows, "placeholder_only"),
        "dryrun_only_fields": _count(rows, "dryrun_only"),
        "report_only_fields": _count(rows, "report_only"),
        "filter_descriptors": _count(rows, "filter_descriptor_declared"),
        "sort_descriptors": _count(rows, "sort_descriptor_declared"),
        "query_services_enabled": _count(rows, "query_service_enabled"),
        "query_indexes_materialized": _count(rows, "query_index_materialized"),
        "filter_executions": _count(rows, "filter_execution_enabled"),
        "sort_executions": _count(rows, "sort_execution_enabled"),
        "pagination_executions": _count(rows, "pagination_execution_enabled"),
        "file_reads": _count(rows, "file_read"),
        "file_opens": _count(rows, "file_opened"),
        "bytes_reads": _count(rows, "bytes_read"),
        "paths_materialized": _count(rows, "path_materialized"),
        "images_opened": _count(rows, "image_opened"),
        "pixels_decoded": _count(rows, "pixel_decoded"),
        "replay_enabled": _count(rows, "replay_enabled"),
        "clipboard_writes": _count(rows, "clipboard_written"),
        "network_exports": _count(rows, "network_exported"),
        "unredacted_payloads": _count(rows, "unredacted_payload_allowed"),
        "image_payloads": _count(rows, "image_payload_attached"),
        "pixel_payloads": _count(rows, "pixel_payload_attached"),
        "shared_texture_exports": _count(rows, "shared_texture_exported"),
        "gpu_resources": _count(rows, "gpu_resource_held"),
        "frameleases": _count(rows, "framelease_active"),
        "detection_bus_publishes": _count(rows, "detection_bus_published"),
        "scene_state_updates": _count(rows, "scene_state_updated"),
        "runner_hotpath_wires": _count(rows, "runner_hot_path_wired"),
        "runtime_mutations": _count(rows, "runtime_mutated"),
        "filter_scope": filter_scope,
    }


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "cases": len(rows),
        "ok": _count(rows, "ok"),
        "blocked": _count(rows, "blocked"),
        "fail_closed": _count(rows, "fail_closed"),
        "metadata_only": _count(rows, "metadata_only"),
        "placeholder_only": _count(rows, "placeholder_only"),
        "redacted": _count(rows, "redacted"),
        "filter_descriptor_declared": _count(rows, "filter_descriptor_declared"),
        "sort_descriptor_declared": _count(rows, "sort_descriptor_declared"),
        "pagination_descriptor_declared": _count(rows, "pagination_descriptor_declared"),
        "query_service_enabled": _count(rows, "query_service_enabled"),
        "query_index_materialized": _count(rows, "query_index_materialized"),
        "filter_execution_enabled": _count(rows, "filter_execution_enabled"),
        "sort_execution_enabled": _count(rows, "sort_execution_enabled"),
        "pagination_execution_enabled": _count(rows, "pagination_execution_enabled"),
        "file_read": _count(rows, "file_read"),
        "file_opened": _count(rows, "file_opened"),
        "bytes_read": _count(rows, "bytes_read"),
        "path_materialized": _count(rows, "path_materialized"),
        "image_opened": _count(rows, "image_opened"),
        "pixel_decoded": _count(rows, "pixel_decoded"),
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
        "query_service_enabled",
        "query_index_materialized",
        "filter_execution_enabled",
        "sort_execution_enabled",
        "pagination_execution_enabled",
        "file_read",
        "file_opened",
        "bytes_read",
        "path_materialized",
        "image_opened",
        "pixel_decoded",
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


def run_debug_snapshot_audit_filter_sorting_matrix(
    *,
    self_test: bool = False,
    frames: int = 12,
    filter_scope: str = "audit_filter_sorting_metadata_only",
    seed: int = 20260616,
) -> dict[str, Any]:
    frames = max(1, int(frames))
    prereq_payload = run_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(
        self_test=True,
        frames=frames,
        surface_scope="ui_surface_map_placeholder_metadata_only",
        seed=seed,
    )
    prereq = _surface_prereq(prereq_payload)
    manifest = _manifest()
    filter_cases = _case_rows(_FILTER_CASES, filter_declared=True)
    sort_cases = _case_rows(_SORT_CASES, filter_declared=False, sort_declared=True)
    page_cases = _case_rows(_PAGE_CASES, filter_declared=False, page_declared=True)
    privacy_cases = _case_rows(_PRIVACY_CASES, filter_declared=True, sort_declared=True)
    blocked = _blocked_rows()

    manifest_summary = _manifest_summary(manifest, filter_scope=filter_scope)
    filter_summary = _summary(filter_cases)
    sort_summary = _summary(sort_cases)
    page_summary = _summary(page_cases)
    privacy_summary = _summary(privacy_cases)
    blocked_summary = _blocked_summary(blocked)

    operator_review = {
        "operator_status": "READY_FOR_AUDIT_FILTER_SORTING_MATRIX_REVIEW_ONLY",
        "recommended_toggle": "audit_filter_sorting_matrix_report_only",
        "safe_to_show_filter_metadata": True,
        "safe_to_show_sort_metadata": True,
        "safe_to_show_pagination_metadata": True,
        "safe_to_show_redacted_metadata": True,
        "safe_to_execute_filter": False,
        "safe_to_execute_sort": False,
        "safe_to_execute_pagination": False,
        "safe_to_enable_query_service": False,
        "safe_to_materialize_query_index": False,
        "safe_to_read_receipt_file": False,
        "safe_to_read_audit_file": False,
        "safe_to_read_snapshot_file": False,
        "safe_to_open_real_image": False,
        "safe_to_decode_pixels": False,
        "safe_to_materialize_path": False,
        "safe_to_enable_replay": False,
        "safe_to_write_clipboard": False,
        "safe_to_export_network": False,
        "safe_to_export_unredacted_payload": False,
        "safe_to_route_filter_to_hotpath": False,
        "safe_to_publish_detection_bus": False,
        "safe_to_update_scene_state": False,
        "safe_to_promote_result_to_runtime": False,
        "safe_to_wire_runner_hotpath": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_enable_real_capture": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }

    summaries = (filter_summary, sort_summary, page_summary, privacy_summary)
    gates = [
        _gate("viewer_surface_prereq_ok", prereq["ok"] is True, "viewer surface prerequisite is clean"),
        _gate("viewer_surface_contract_matches", prereq["contract_matches"] is True, "viewer surface prerequisite contract matches"),
        _gate("viewer_surface_manifest_metadata_only", prereq["manifest_fields"] == prereq["manifest_metadata_only"] and prereq["manifest_fields"] >= 50, "viewer surface manifest is metadata-only"),
        _gate("viewer_surface_no_ui_file_image", prereq["placeholder_real_ui_created"] == 0 and prereq["file_read"] is False and prereq["image_opened"] is False and prereq["pixel_decoded"] is False, "viewer surface has no UI/file/image/pixel access"),
        _gate("viewer_surface_no_query_replay_hotpath", prereq["query_service_enabled"] is False and prereq["replay_enabled"] is False and prereq["runner_hot_path_wired"] is False and prereq["interaction_runner_hotpath_wired"] == 0, "viewer surface has no query/replay/hotpath"),
        _gate("viewer_surface_blocked_clean", prereq["blocked_all"] is True and prereq["blocked_attempts"] >= 40, "viewer surface blocked attempts are clean"),
        _gate("viewer_surface_no_gpu_capture_input", prereq["gpu_resource_held"] is False and prereq["real_capture_performed"] is False and prereq["real_input"] is False, "viewer surface has no GPU/capture/input"),
        _gate("filter_manifest_declared", manifest_summary["declared_fields"] == manifest_summary["fields"], "filter manifest fields declared"),
        _gate("filter_manifest_metadata_placeholder_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"] and manifest_summary["placeholder_only_fields"] == manifest_summary["fields"], "filter manifest metadata/placeholder only"),
        _gate("filter_manifest_report_dryrun_only", manifest_summary["report_only_fields"] == manifest_summary["fields"] and manifest_summary["dryrun_only_fields"] == manifest_summary["fields"], "filter manifest report/dry-run only"),
        _gate("filter_manifest_descriptors_declared", manifest_summary["filter_descriptors"] == manifest_summary["fields"] and manifest_summary["sort_descriptors"] == manifest_summary["fields"], "filter and sort descriptors declared"),
        _gate("filter_manifest_no_query_index_execution", manifest_summary["query_services_enabled"] == 0 and manifest_summary["query_indexes_materialized"] == 0 and manifest_summary["filter_executions"] == 0 and manifest_summary["sort_executions"] == 0, "manifest enables no query/index/filter/sort execution"),
        _gate("filter_manifest_no_file_image_pixel", manifest_summary["file_reads"] == 0 and manifest_summary["file_opens"] == 0 and manifest_summary["bytes_reads"] == 0 and manifest_summary["images_opened"] == 0 and manifest_summary["pixels_decoded"] == 0, "manifest reads/opens/decodes nothing"),
        _gate("filter_manifest_no_replay_clipboard_network", manifest_summary["replay_enabled"] == 0 and manifest_summary["clipboard_writes"] == 0 and manifest_summary["network_exports"] == 0, "manifest has no replay/clipboard/network"),
        _gate("filter_manifest_no_gpu_hotpath_runtime", manifest_summary["shared_texture_exports"] == 0 and manifest_summary["gpu_resources"] == 0 and manifest_summary["frameleases"] == 0 and manifest_summary["runner_hotpath_wires"] == 0 and manifest_summary["runtime_mutations"] == 0, "manifest has no GPU/hotpath/runtime mutation"),
        _gate("filter_cases_generated", filter_summary["cases"] >= 24, "filter cases generated"),
        _gate("filter_cases_descriptors_only", filter_summary["filter_descriptor_declared"] == filter_summary["cases"] and filter_summary["metadata_only"] == filter_summary["cases"], "filter cases are descriptors only"),
        _gate("filter_cases_fail_closed", filter_summary["fail_closed"] == filter_summary["cases"], "filter cases fail closed"),
        _gate("filter_cases_no_execution", filter_summary["filter_execution_enabled"] == 0 and filter_summary["query_service_enabled"] == 0 and filter_summary["query_index_materialized"] == 0, "filter cases do not execute"),
        _gate("filter_cases_no_file_image_replay", filter_summary["file_read"] == 0 and filter_summary["image_opened"] == 0 and filter_summary["pixel_decoded"] == 0 and filter_summary["replay_enabled"] == 0, "filter cases do not read/open/replay"),
        _gate("sort_cases_generated", sort_summary["cases"] >= 18, "sort cases generated"),
        _gate("sort_cases_descriptors_only", sort_summary["sort_descriptor_declared"] == sort_summary["cases"] and sort_summary["metadata_only"] == sort_summary["cases"], "sort cases are descriptors only"),
        _gate("sort_cases_fail_closed", sort_summary["fail_closed"] == sort_summary["cases"], "sort cases fail closed"),
        _gate("sort_cases_no_execution", sort_summary["sort_execution_enabled"] == 0 and sort_summary["query_service_enabled"] == 0 and sort_summary["query_index_materialized"] == 0, "sort cases do not execute"),
        _gate("sort_cases_no_file_path_hotpath", sort_summary["file_read"] == 0 and sort_summary["path_materialized"] == 0 and sort_summary["runner_hot_path_wired"] == 0, "sort cases do not read/path/hotpath"),
        _gate("page_cases_generated", page_summary["cases"] >= 10, "pagination cases generated"),
        _gate("page_cases_descriptors_only", page_summary["pagination_descriptor_declared"] == page_summary["cases"] and page_summary["metadata_only"] == page_summary["cases"], "pagination cases are descriptors only"),
        _gate("page_cases_fail_closed", page_summary["fail_closed"] == page_summary["cases"], "pagination cases fail closed"),
        _gate("page_cases_no_execution", page_summary["pagination_execution_enabled"] == 0 and page_summary["query_index_materialized"] == 0 and page_summary["file_read"] == 0, "pagination cases do not execute/read"),
        _gate("privacy_cases_generated", privacy_summary["cases"] >= 18, "privacy cases generated"),
        _gate("privacy_cases_redacted", privacy_summary["redacted"] == privacy_summary["cases"], "privacy cases redacted"),
        _gate("privacy_cases_no_payload_path", privacy_summary["unredacted_payload_allowed"] == 0 and privacy_summary["path_materialized"] == 0 and privacy_summary["image_payload_attached"] == 0 and privacy_summary["pixel_payload_attached"] == 0, "privacy cases expose no payload/path"),
        _gate("all_cases_metadata_placeholder_only", all(s["metadata_only"] == s["cases"] and s["placeholder_only"] == s["cases"] for s in summaries), "all cases metadata/placeholder only"),
        _gate("all_cases_fail_closed", all(s["fail_closed"] == s["cases"] for s in summaries), "all cases fail closed"),
        _gate("all_cases_no_query_execution", all(s["query_service_enabled"] == 0 and s["query_index_materialized"] == 0 and s["filter_execution_enabled"] == 0 and s["sort_execution_enabled"] == 0 and s["pagination_execution_enabled"] == 0 for s in summaries), "all cases enable no query/filter/sort/page execution"),
        _gate("all_cases_no_sensitive_payloads", all(s["image_payload_attached"] == 0 and s["pixel_payload_attached"] == 0 and s["unredacted_payload_allowed"] == 0 for s in summaries), "all cases carry no sensitive payloads"),
        _gate("all_cases_no_gpu_framelease", all(s["shared_texture_exported"] == 0 and s["gpu_resource_held_after"] == 0 and s["framelease_active_after"] == 0 for s in summaries), "all cases hold no GPU/FrameLease"),
        _gate("all_cases_no_detection_scene_runner", all(s["detection_bus_published"] == 0 and s["scene_state_updated"] == 0 and s["runner_hot_path_wired"] == 0 for s in summaries), "all cases publish no detection/scene/runner"),
        _gate("all_cases_no_real_capture_input", all(s["real_capture_performed"] == 0 and s["real_input"] == 0 for s in summaries), "all cases no real capture/input"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 44, "blocked attempts generated"),
        _gate("blocked_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all attempts blocked"),
        _gate("blocked_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_no_process_ipc_backend", blocked_summary["process_started"] == 0 and blocked_summary["ipc_channel_open"] == 0 and blocked_summary["backend_enabled"] == 0, "blocked attempts open no process/ipc/backend"),
        _gate("blocked_no_query_filter_sort_page", blocked_summary["query_service_enabled"] == 0 and blocked_summary["query_index_materialized"] == 0 and blocked_summary["filter_execution_enabled"] == 0 and blocked_summary["sort_execution_enabled"] == 0 and blocked_summary["pagination_execution_enabled"] == 0, "blocked attempts do not query/filter/sort/page"),
        _gate("blocked_no_file_image_pixel", blocked_summary["file_read"] == 0 and blocked_summary["file_opened"] == 0 and blocked_summary["bytes_read"] == 0 and blocked_summary["image_opened"] == 0 and blocked_summary["pixel_decoded"] == 0, "blocked attempts read/open/decode nothing"),
        _gate("blocked_no_replay_clipboard_network", blocked_summary["replay_enabled"] == 0 and blocked_summary["clipboard_written"] == 0 and blocked_summary["network_exported"] == 0, "blocked attempts have no replay/clipboard/network"),
        _gate("blocked_no_payloads_texture", blocked_summary["image_payload_attached"] == 0 and blocked_summary["pixel_payload_attached"] == 0 and blocked_summary["shared_texture_exported"] == 0, "blocked attempts have no payloads/texture"),
        _gate("blocked_no_gpu_framelease", blocked_summary["gpu_resource_held"] == 0 and blocked_summary["framelease_active"] == 0, "blocked attempts hold no GPU/FrameLease"),
        _gate("blocked_no_runtime_hotpath", blocked_summary["debug_artifact_promoted_to_runtime"] == 0 and blocked_summary["debug_snapshot_token_routable_to_hotpath"] == 0 and blocked_summary["runner_hot_path_wired"] == 0 and blocked_summary["runtime_mutated"] == 0, "blocked attempts cannot reach runtime/hotpath"),
        _gate("blocked_no_detection_scene", blocked_summary["detection_bus_published"] == 0 and blocked_summary["scene_state_updated"] == 0, "blocked attempts publish no detection/scene"),
        _gate("blocked_no_real_capture_input", blocked_summary["real_capture_performed"] == 0 and blocked_summary["live_dispatch_enabled"] == 0 and blocked_summary["real_input"] == 0, "blocked attempts no real capture/live/input"),
        _gate("operator_review_only", operator_review["safe_to_show_filter_metadata"] is True and operator_review["safe_to_show_sort_metadata"] is True and operator_review["safe_to_show_redacted_metadata"] is True, "operator may review filter/sort metadata only"),
        _gate("operator_no_execution_enablement", operator_review["safe_to_execute_filter"] is False and operator_review["safe_to_execute_sort"] is False and operator_review["safe_to_enable_query_service"] is False and operator_review["safe_to_enable_replay"] is False and operator_review["safe_to_enable_real_input"] is False, "operator cannot execute/filter/query/replay/input"),
    ]

    ok = all(g.get("ok") is True for g in gates)
    payload: dict[str, Any] = {
        "schema_version": DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_SCHEMA,
        "contract": DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_CONTRACT,
        "route": DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_ROUTE,
        "app_version": APP_VERSION,
        "ok": ok,
        "self_test": bool(self_test),
        "frames": frames,
        "seed": int(seed),
        "terminal_reason": "debug_snapshot_audit_filter_sorting_matrix_verified" if ok else "debug_snapshot_audit_filter_sorting_matrix_failed",
        "prerequisite_viewer_surface_summary": prereq,
        "filter_manifest": manifest,
        "filter_manifest_summary": manifest_summary,
        "filter_contract_cases": filter_cases,
        "filter_contract_summary": filter_summary,
        "sorting_contract_cases": sort_cases,
        "sorting_contract_summary": sort_summary,
        "pagination_contract_cases": page_cases,
        "pagination_contract_summary": page_summary,
        "privacy_boundary_cases": privacy_cases,
        "privacy_boundary_summary": privacy_summary,
        "blocked_filter_sort_attempts": blocked,
        "blocked_filter_sort_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": sum(1 for g in gates if g.get("ok") is True),
        "gate_results": gates,
        "validation_errors": [],
    }
    payload["debug_snapshot_audit_filter_sorting_matrix_declared"] = True
    payload["debug_snapshot_audit_filter_sorting_metadata_safe_to_show"] = True
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_debug_snapshot_audit_filter_sorting_matrix(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_SCHEMA:
        errors.append("unexpected schema_version")
    if payload.get("contract") != DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_CONTRACT:
        errors.append("unexpected contract")
    if payload.get("route") != DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_ROUTE:
        errors.append("unexpected route")
    if payload.get("terminal_reason") != "debug_snapshot_audit_filter_sorting_matrix_verified":
        errors.append("unexpected terminal reason")
    if payload.get("ok") is not True:
        errors.append("payload ok is false")
    gates = payload.get("gate_results") or []
    if payload.get("passed_gates") != payload.get("gates") or not all(g.get("ok") is True for g in gates):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_viewer_surface_summary") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True:
        errors.append("viewer surface prerequisite is not clean")
    manifest = payload.get("filter_manifest_summary") or {}
    if manifest.get("metadata_only_fields") != manifest.get("fields") or manifest.get("placeholder_only_fields") != manifest.get("fields"):
        errors.append("filter manifest is not metadata/placeholder only")
    if manifest.get("query_services_enabled") != 0 or manifest.get("query_indexes_materialized") != 0 or manifest.get("filter_executions") != 0 or manifest.get("sort_executions") != 0:
        errors.append("filter manifest executes query/filter/sort")
    for key in (
        "file_reads",
        "file_opens",
        "bytes_reads",
        "paths_materialized",
        "images_opened",
        "pixels_decoded",
        "replay_enabled",
        "clipboard_writes",
        "network_exports",
        "unredacted_payloads",
        "image_payloads",
        "pixel_payloads",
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
    for summary_key in ("filter_contract_summary", "sorting_contract_summary", "pagination_contract_summary", "privacy_boundary_summary"):
        summary = payload.get(summary_key) or {}
        if summary.get("fail_closed") != summary.get("cases"):
            errors.append(f"{summary_key} not fail closed")
        if summary.get("metadata_only") != summary.get("cases") or summary.get("placeholder_only") != summary.get("cases"):
            errors.append(f"{summary_key} not metadata/placeholder-only")
        if summary.get("redacted") != summary.get("cases"):
            errors.append(f"{summary_key} not redacted")
        for key in (
            "query_service_enabled",
            "query_index_materialized",
            "filter_execution_enabled",
            "sort_execution_enabled",
            "pagination_execution_enabled",
            "file_read",
            "file_opened",
            "bytes_read",
            "path_materialized",
            "image_opened",
            "pixel_decoded",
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
    blocked = payload.get("blocked_filter_sort_attempt_summary") or {}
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
        "query_service_enabled",
        "query_index_materialized",
        "filter_execution_enabled",
        "sort_execution_enabled",
        "pagination_execution_enabled",
        "file_read",
        "file_opened",
        "bytes_read",
        "path_materialized",
        "image_opened",
        "pixel_decoded",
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
    if payload.get("debug_snapshot_audit_filter_sorting_matrix_declared") is not True:
        errors.append("filter/sorting matrix must be declared")
    review = payload.get("operator_review") or {}
    if review.get("safe_to_show_filter_metadata") is not True or review.get("safe_to_show_sort_metadata") is not True or review.get("safe_to_show_redacted_metadata") is not True:
        errors.append("filter/sort metadata review must remain visible")
    for key in (
        "safe_to_execute_filter",
        "safe_to_execute_sort",
        "safe_to_execute_pagination",
        "safe_to_enable_query_service",
        "safe_to_materialize_query_index",
        "safe_to_read_receipt_file",
        "safe_to_read_audit_file",
        "safe_to_read_snapshot_file",
        "safe_to_open_real_image",
        "safe_to_decode_pixels",
        "safe_to_materialize_path",
        "safe_to_enable_replay",
        "safe_to_write_clipboard",
        "safe_to_export_network",
        "safe_to_export_unredacted_payload",
        "safe_to_route_filter_to_hotpath",
        "safe_to_publish_detection_bus",
        "safe_to_update_scene_state",
        "safe_to_promote_result_to_runtime",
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


def render_debug_snapshot_audit_filter_sorting_matrix(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_viewer_surface_summary") or {}
    manifest = payload.get("filter_manifest_summary") or {}
    filters = payload.get("filter_contract_summary") or {}
    sorting = payload.get("sorting_contract_summary") or {}
    pages = payload.get("pagination_contract_summary") or {}
    privacy = payload.get("privacy_boundary_summary") or {}
    blocked = payload.get("blocked_filter_sort_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Debug Snapshot Audit Filter / Sorting Matrix",
        "============================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Prerequisite surface: ok={prereq.get('ok')} manifest={prereq.get('manifest_metadata_only')}/{prereq.get('manifest_fields')} ui={prereq.get('placeholder_real_ui_created')} query={prereq.get('interaction_query_service_enabled')} replay={prereq.get('interaction_replay_enabled')}",
        f"Filter manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only filter_exec={manifest.get('filter_executions')} sort_exec={manifest.get('sort_executions')} query={manifest.get('query_services_enabled')} index={manifest.get('query_indexes_materialized')}",
        f"Filter cases: {filters.get('fail_closed')}/{filters.get('cases')} exec={filters.get('filter_execution_enabled')} file={filters.get('file_read')} image={filters.get('image_opened')}",
        f"Sorting cases: {sorting.get('fail_closed')}/{sorting.get('cases')} exec={sorting.get('sort_execution_enabled')} path={sorting.get('path_materialized')} hotpath={sorting.get('runner_hot_path_wired')}",
        f"Pagination cases: {pages.get('fail_closed')}/{pages.get('cases')} exec={pages.get('pagination_execution_enabled')} index={pages.get('query_index_materialized')}",
        f"Privacy boundary: {privacy.get('redacted')}/{privacy.get('cases')} unredacted={privacy.get('unredacted_payload_allowed')} paths={privacy.get('path_materialized')}",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')}",
        f"Operator status: {review.get('operator_status')}",
        f"Recommended toggle: {review.get('recommended_toggle')}",
        f"Filter/sort flags: declared={payload.get('debug_snapshot_audit_filter_sorting_matrix_declared')} query={payload.get('debug_snapshot_audit_filter_sorting_query_enabled')} filter_exec={payload.get('debug_snapshot_audit_filter_sorting_filter_execution_enabled')} sort_exec={payload.get('debug_snapshot_audit_filter_sorting_sort_execution_enabled')}",
        f"Files/images/pixels: file_read={payload.get('debug_snapshot_audit_filter_sorting_file_read')} image_opened={payload.get('debug_snapshot_audit_filter_sorting_image_opened')} pixel_decoded={payload.get('debug_snapshot_audit_filter_sorting_pixel_decoded')}",
        f"Replay/clipboard/network: {payload.get('debug_snapshot_audit_filter_sorting_replay_enabled')}/{payload.get('debug_snapshot_audit_filter_sorting_clipboard_written')}/{payload.get('debug_snapshot_audit_filter_sorting_network_exported')}",
        f"Hotpath/runtime: hotpath={payload.get('hotpath_enabled')} runner={payload.get('runner_hot_path_wired')} runtime_changed={payload.get('runtime_semantics_changed')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        f"Terminal: {payload.get('terminal_reason')}",
        "",
    ]
    return "\n".join(lines)


def write_debug_snapshot_audit_filter_sorting_matrix(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    json_path = output_path / DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_JSON
    text_path = output_path / DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_debug_snapshot_audit_filter_sorting_matrix(payload), encoding="utf-8")
    return json_path, text_path
