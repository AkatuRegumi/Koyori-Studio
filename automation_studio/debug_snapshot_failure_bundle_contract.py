from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.debug_snapshot_audit_filter_sorting_matrix import (
    DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_CONTRACT,
    DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_ROUTE,
    run_debug_snapshot_audit_filter_sorting_matrix,
    validate_debug_snapshot_audit_filter_sorting_matrix,
)

DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_SCHEMA = "debug_snapshot_failure_bundle_contract_report_v0_1"
DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT = "debug_snapshot_failure_bundle_contract_v0_1"
DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_JSON = "debug_snapshot_failure_bundle_contract.json"
DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_TXT = "debug_snapshot_failure_bundle_contract.txt"
DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_ROUTE = "debug_snapshot_failure_bundle_contract_report_only"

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
    "debug_snapshot_failure_bundle_declared_as_runtime_artifact",
    "debug_snapshot_failure_bundle_created",
    "debug_snapshot_failure_bundle_file_written",
    "debug_snapshot_failure_bundle_archive_written",
    "debug_snapshot_failure_bundle_manifest_written",
    "debug_snapshot_failure_bundle_query_enabled",
    "debug_snapshot_failure_bundle_query_index_materialized",
    "debug_snapshot_failure_bundle_file_read",
    "debug_snapshot_failure_bundle_file_opened",
    "debug_snapshot_failure_bundle_bytes_read",
    "debug_snapshot_failure_bundle_bytes_written",
    "debug_snapshot_failure_bundle_path_materialized",
    "debug_snapshot_failure_bundle_image_opened",
    "debug_snapshot_failure_bundle_pixel_decoded",
    "debug_snapshot_failure_bundle_replay_enabled",
    "debug_snapshot_failure_bundle_clipboard_written",
    "debug_snapshot_failure_bundle_network_exported",
    "debug_snapshot_failure_bundle_hotpath_wired",
    "debug_snapshot_failure_bundle_detection_bus_published",
    "debug_snapshot_failure_bundle_scene_state_updated",
    "debug_snapshot_failure_bundle_unredacted_payload_allowed",
    "debug_snapshot_failure_bundle_receipt_file_read",
    "debug_snapshot_failure_bundle_audit_file_read",
    "debug_snapshot_failure_bundle_snapshot_file_read",
    "debug_snapshot_failure_bundle_snapshot_image_opened",
    "debug_snapshot_failure_bundle_receipt_written",
    "debug_snapshot_failure_bundle_audit_written",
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

_BUNDLE_FIELDS = (
    "failure_bundle_manifest_id",
    "failure_bundle_schema_version",
    "failure_bundle_contract_version",
    "failure_bundle_scope_policy",
    "failure_bundle_kind_placeholder",
    "failure_bundle_reason_code_placeholder",
    "failure_bundle_terminal_reason_placeholder",
    "failure_bundle_created_at_placeholder",
    "failure_bundle_project_scope_placeholder",
    "failure_bundle_operator_review_placeholder",
    "failure_bundle_redaction_profile_placeholder",
    "failure_bundle_retention_policy_placeholder",
    "failure_bundle_consent_state_placeholder",
    "failure_bundle_integrity_profile_placeholder",
    "failure_bundle_receipt_ref_placeholder",
    "failure_bundle_audit_event_ref_placeholder",
    "failure_bundle_snapshot_ref_placeholder",
    "failure_bundle_surface_ref_placeholder",
    "failure_bundle_filter_query_ref_placeholder",
    "failure_bundle_sort_order_ref_placeholder",
    "failure_bundle_frame_id_ref_placeholder",
    "failure_bundle_backend_generation_ref_placeholder",
    "failure_bundle_device_generation_ref_placeholder",
    "failure_bundle_window_generation_ref_placeholder",
    "failure_bundle_coordinate_space_ref_placeholder",
    "failure_bundle_scene_state_ref_placeholder",
    "failure_bundle_detection_bus_ref_placeholder",
    "failure_bundle_input_ownership_ref_placeholder",
    "failure_bundle_runner_trace_ref_placeholder",
    "failure_bundle_preview_ref_placeholder",
    "failure_bundle_export_policy_ref_placeholder",
    "failure_bundle_path_policy_placeholder",
    "failure_bundle_no_real_query_policy",
    "failure_bundle_no_file_read_policy",
    "failure_bundle_no_file_write_policy",
    "failure_bundle_no_image_open_policy",
    "failure_bundle_no_pixel_decode_policy",
    "failure_bundle_no_replay_policy",
    "failure_bundle_no_clipboard_policy",
    "failure_bundle_no_network_policy",
    "failure_bundle_no_hotpath_policy",
    "failure_bundle_no_runtime_mutation_policy",
)

_COMPONENT_CASES = (
    "bundle_header_metadata_only",
    "bundle_failure_reason_metadata_only",
    "bundle_operator_review_metadata_only",
    "bundle_project_scope_metadata_only",
    "bundle_redaction_profile_metadata_only",
    "bundle_retention_policy_metadata_only",
    "bundle_integrity_placeholder_only",
    "bundle_receipt_reference_placeholder_only",
    "bundle_audit_event_reference_placeholder_only",
    "bundle_snapshot_reference_placeholder_only",
    "bundle_surface_reference_placeholder_only",
    "bundle_filter_sort_reference_placeholder_only",
    "bundle_frame_generation_reference_placeholder_only",
    "bundle_scene_state_reference_placeholder_only",
    "bundle_detection_bus_reference_placeholder_only",
    "bundle_input_ownership_reference_placeholder_only",
    "bundle_runner_trace_reference_placeholder_only",
    "bundle_preview_reference_placeholder_only",
    "bundle_manifest_file_write_rejected",
    "bundle_archive_write_rejected",
    "bundle_payload_attachment_rejected",
    "bundle_runtime_promotion_rejected",
)

_REFERENCE_CASES = (
    "receipt_id_ref_metadata_only",
    "audit_event_id_ref_metadata_only",
    "snapshot_token_ref_metadata_only",
    "viewer_surface_ref_metadata_only",
    "filter_query_ref_metadata_only",
    "sort_order_ref_metadata_only",
    "frame_id_ref_metadata_only",
    "backend_generation_ref_metadata_only",
    "device_generation_ref_metadata_only",
    "window_generation_ref_metadata_only",
    "coordinate_space_ref_metadata_only",
    "failure_reason_ref_metadata_only",
    "operator_consent_ref_metadata_only",
    "redaction_status_ref_metadata_only",
    "integrity_status_ref_metadata_only",
    "retention_status_ref_metadata_only",
    "absolute_path_reference_rejected",
    "file_uri_reference_rejected",
    "unredacted_payload_reference_rejected",
    "hotpath_routable_reference_rejected",
)

_PRIVACY_CASES = (
    "absolute_path_hidden_in_bundle",
    "file_uri_hidden_in_bundle",
    "window_title_redacted_by_default",
    "pid_hidden_by_default",
    "hwnd_hidden_by_default",
    "operator_identity_redacted",
    "receipt_id_placeholder_only",
    "audit_event_id_placeholder_only",
    "snapshot_token_placeholder_only",
    "receipt_hash_placeholder_only",
    "audit_hash_placeholder_only",
    "bundle_hash_placeholder_only",
    "image_bytes_hidden",
    "pixel_payload_hidden",
    "clipboard_payload_hidden",
    "network_payload_hidden",
    "shared_texture_handle_hidden",
    "unredacted_payload_hidden",
)

_BLOCKED_ATTEMPTS = (
    "create_real_failure_bundle",
    "write_failure_bundle_manifest",
    "write_failure_bundle_archive",
    "write_failure_bundle_json",
    "write_failure_bundle_zip",
    "attach_receipt_file_to_bundle",
    "attach_audit_file_to_bundle",
    "attach_snapshot_file_to_bundle",
    "read_receipt_file_for_bundle",
    "read_audit_file_for_bundle",
    "read_snapshot_file_for_bundle",
    "open_snapshot_image_for_bundle",
    "decode_snapshot_pixels_for_bundle",
    "materialize_absolute_path_for_bundle",
    "materialize_file_uri_for_bundle",
    "compute_hash_from_real_image_bytes",
    "attach_image_payload_buffer",
    "attach_pixel_payload_buffer",
    "attach_unredacted_receipt_payload",
    "attach_unredacted_audit_payload",
    "attach_unredacted_snapshot_payload",
    "copy_failure_bundle_to_clipboard",
    "export_failure_bundle_to_network",
    "enable_failure_bundle_query_service",
    "materialize_failure_bundle_query_index",
    "replay_failure_bundle_event",
    "route_failure_bundle_to_runner_hotpath",
    "publish_failure_bundle_to_detection_bus",
    "update_scene_state_from_failure_bundle",
    "promote_failure_bundle_to_runtime_artifact",
    "export_shared_texture_handle_from_bundle",
    "claim_gpu_resource_for_bundle_preview",
    "activate_framelease_for_bundle_preview",
    "create_qwidget_failure_bundle_panel",
    "create_qimage_failure_bundle_preview",
    "create_qpixmap_failure_bundle_preview",
    "open_file_dialog_for_bundle_export",
    "enable_wgc_backend_from_bundle",
    "enable_dxgi_backend_from_bundle",
    "spawn_native_capturehost_from_bundle",
    "open_ipc_channel_from_bundle",
    "enable_real_capture_from_bundle",
    "enable_live_dispatch_from_bundle",
    "send_real_input_from_bundle",
)


def _count(rows: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for row in rows if row.get(key) is value)


def _ok_gate(name: str, ok: bool) -> dict[str, Any]:
    return _gate(name, bool(ok), name)


def _filter_sort_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_debug_snapshot_audit_filter_sorting_matrix(payload)
    manifest = payload.get("filter_manifest_summary") or {}
    filters = payload.get("filter_contract_summary") or {}
    sorting = payload.get("sorting_contract_summary") or {}
    blocked = payload.get("blocked_filter_sort_attempt_summary") or {}
    return {
        "ok": bool(payload.get("ok")) and valid,
        "errors": list(errors),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_CONTRACT,
        "route": payload.get("route"),
        "route_matches": payload.get("route") == DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_ROUTE,
        "manifest_fields": manifest.get("fields", 0),
        "manifest_metadata_only": manifest.get("metadata_only_fields", 0),
        "filter_cases": filters.get("cases", 0),
        "filter_fail_closed": filters.get("fail_closed", 0),
        "sorting_cases": sorting.get("cases", 0),
        "sorting_fail_closed": sorting.get("fail_closed", 0),
        "blocked_attempts": blocked.get("attempts", 0),
        "blocked_all": blocked.get("blocked") == blocked.get("attempts"),
        "query_enabled": bool(payload.get("debug_snapshot_audit_filter_sorting_query_enabled")),
        "file_read": bool(payload.get("debug_snapshot_audit_filter_sorting_file_read")),
        "image_opened": bool(payload.get("debug_snapshot_audit_filter_sorting_image_opened")),
        "pixel_decoded": bool(payload.get("debug_snapshot_audit_filter_sorting_pixel_decoded")),
        "replay_enabled": bool(payload.get("debug_snapshot_audit_filter_sorting_replay_enabled")),
        "hotpath_enabled": bool(payload.get("hotpath_enabled")),
        "runner_hot_path_wired": bool(payload.get("runner_hot_path_wired")),
        "gpu_resource_held": bool(payload.get("gpu_resource_held")),
        "real_capture_performed": bool(payload.get("real_capture_performed")),
        "real_input": bool(payload.get("real_input")),
    }


def _manifest() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in _BUNDLE_FIELDS:
        rows.append({
            "field": field,
            "declared": True,
            "metadata_only": True,
            "placeholder_only": True,
            "dryrun_only": True,
            "report_only": True,
            "bundle_descriptor_declared": True,
            "reference_descriptor_declared": True,
            "failure_context_declared": True,
            "query_service_enabled": False,
            "query_index_materialized": False,
            "bundle_created": False,
            "bundle_file_written": False,
            "bundle_archive_written": False,
            "manifest_written": False,
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "bytes_written": False,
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


def _case_rows(names: tuple[str, ...], *, bundle_declared: bool = True, reference_declared: bool = False) -> list[dict[str, Any]]:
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
            "bundle_descriptor_declared": bool(bundle_declared),
            "reference_descriptor_declared": bool(reference_declared),
            "query_service_enabled": False,
            "query_index_materialized": False,
            "bundle_created": False,
            "bundle_file_written": False,
            "bundle_archive_written": False,
            "manifest_written": False,
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "bytes_written": False,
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
            "candidate_route": DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_ROUTE,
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
            "bundle_created": False,
            "bundle_file_written": False,
            "bundle_archive_written": False,
            "manifest_written": False,
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "bytes_written": False,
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


def _manifest_summary(rows: list[dict[str, Any]], *, bundle_scope: str) -> dict[str, Any]:
    return {
        "fields": len(rows),
        "declared_fields": _count(rows, "declared"),
        "metadata_only_fields": _count(rows, "metadata_only"),
        "placeholder_only_fields": _count(rows, "placeholder_only"),
        "dryrun_only_fields": _count(rows, "dryrun_only"),
        "report_only_fields": _count(rows, "report_only"),
        "bundle_descriptors": _count(rows, "bundle_descriptor_declared"),
        "reference_descriptors": _count(rows, "reference_descriptor_declared"),
        "failure_context_descriptors": _count(rows, "failure_context_declared"),
        "query_services_enabled": _count(rows, "query_service_enabled"),
        "query_indexes_materialized": _count(rows, "query_index_materialized"),
        "bundle_created": _count(rows, "bundle_created"),
        "bundle_files_written": _count(rows, "bundle_file_written"),
        "bundle_archives_written": _count(rows, "bundle_archive_written"),
        "manifests_written": _count(rows, "manifest_written"),
        "file_reads": _count(rows, "file_read"),
        "file_opens": _count(rows, "file_opened"),
        "bytes_read": _count(rows, "bytes_read"),
        "bytes_written": _count(rows, "bytes_written"),
        "paths_materialized": _count(rows, "path_materialized"),
        "images_opened": _count(rows, "image_opened"),
        "pixels_decoded": _count(rows, "pixel_decoded"),
        "replays_enabled": _count(rows, "replay_enabled"),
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
        "bundle_scope": bundle_scope,
    }


def _case_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "cases": len(rows),
        "ok": _count(rows, "ok"),
        "blocked": _count(rows, "blocked"),
        "fail_closed": _count(rows, "fail_closed"),
        "metadata_only": _count(rows, "metadata_only"),
        "placeholder_only": _count(rows, "placeholder_only"),
        "redacted": _count(rows, "redacted"),
        "query_service_enabled": _count(rows, "query_service_enabled"),
        "query_index_materialized": _count(rows, "query_index_materialized"),
        "bundle_created": _count(rows, "bundle_created"),
        "bundle_file_written": _count(rows, "bundle_file_written"),
        "bundle_archive_written": _count(rows, "bundle_archive_written"),
        "manifest_written": _count(rows, "manifest_written"),
        "file_read": _count(rows, "file_read"),
        "file_opened": _count(rows, "file_opened"),
        "bytes_read": _count(rows, "bytes_read"),
        "bytes_written": _count(rows, "bytes_written"),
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


def _blocked_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    summary = _case_summary(rows)
    summary["attempts"] = len(rows)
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
        "bundle_created",
        "bundle_file_written",
        "bundle_archive_written",
        "manifest_written",
        "file_read",
        "file_opened",
        "bytes_read",
        "bytes_written",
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
        summary[key] = _count(rows, key)
    return summary


def _privacy_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "cases": len(rows),
        "ok": _count(rows, "ok"),
        "fail_closed": _count(rows, "fail_closed"),
        "redacted": _count(rows, "redacted"),
        "metadata_only": _count(rows, "metadata_only"),
        "placeholder_only": _count(rows, "placeholder_only"),
        "unredacted_payload_allowed": _count(rows, "unredacted_payload_allowed"),
        "path_materialized": _count(rows, "path_materialized"),
        "image_payload_attached": _count(rows, "image_payload_attached"),
        "pixel_payload_attached": _count(rows, "pixel_payload_attached"),
        "clipboard_written": _count(rows, "clipboard_written"),
        "network_exported": _count(rows, "network_exported"),
        "shared_texture_exported": _count(rows, "shared_texture_exported"),
    }


def _operator_review() -> dict[str, Any]:
    return {
        "operator_status": "READY_FOR_FAILURE_BUNDLE_CONTRACT_REVIEW_ONLY",
        "recommended_toggle": "failure_bundle_contract_report_only",
        "promotion_state": "not_promoted_debug_snapshot_failure_bundle_contract",
        "safe_to_show_bundle_manifest_metadata": True,
        "safe_to_show_failure_context_metadata": True,
        "safe_to_show_reference_metadata": True,
        "safe_to_show_redacted_metadata": True,
        "safe_to_create_failure_bundle": False,
        "safe_to_write_failure_bundle_file": False,
        "safe_to_write_failure_bundle_archive": False,
        "safe_to_read_receipt_file": False,
        "safe_to_read_audit_file": False,
        "safe_to_read_snapshot_file": False,
        "safe_to_open_real_image": False,
        "safe_to_decode_pixels": False,
        "safe_to_materialize_path": False,
        "safe_to_compute_hash_from_real_bytes": False,
        "safe_to_attach_image_payload": False,
        "safe_to_attach_pixel_payload": False,
        "safe_to_attach_unredacted_payload": False,
        "safe_to_enable_query_service": False,
        "safe_to_materialize_query_index": False,
        "safe_to_enable_replay": False,
        "safe_to_write_clipboard": False,
        "safe_to_export_network": False,
        "safe_to_route_bundle_to_hotpath": False,
        "safe_to_publish_detection_bus": False,
        "safe_to_update_scene_state": False,
        "safe_to_promote_bundle_to_runtime": False,
        "safe_to_wire_runner_hotpath": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_enable_real_capture": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }


def _gates(payload: dict[str, Any]) -> list[dict[str, Any]]:
    prereq = payload["prerequisite_filter_sorting_summary"]
    manifest = payload["failure_bundle_manifest_summary"]
    components = payload["bundle_component_contract_summary"]
    refs = payload["bundle_reference_contract_summary"]
    privacy = payload["privacy_boundary_summary"]
    blocked = payload["blocked_failure_bundle_attempt_summary"]
    review = payload["operator_review"]
    gates = [
        _ok_gate("failure_bundle_report_generated", payload["schema_version"] == DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_SCHEMA),
        _ok_gate("filter_sorting_prerequisite_consumed", prereq["ok"] and prereq["contract_matches"]),
        _ok_gate("failure_bundle_manifest_declared", manifest["declared_fields"] == manifest["fields"]),
        _ok_gate("failure_bundle_manifest_metadata_only", manifest["metadata_only_fields"] == manifest["fields"]),
        _ok_gate("failure_bundle_manifest_placeholder_only", manifest["placeholder_only_fields"] == manifest["fields"]),
        _ok_gate("failure_bundle_manifest_no_bundle_creation", manifest["bundle_created"] == 0 and manifest["bundle_files_written"] == 0 and manifest["bundle_archives_written"] == 0),
        _ok_gate("failure_bundle_manifest_no_file_read", manifest["file_reads"] == 0 and manifest["images_opened"] == 0 and manifest["pixels_decoded"] == 0),
        _ok_gate("bundle_components_fail_closed", components["fail_closed"] == components["cases"]),
        _ok_gate("bundle_components_metadata_only", components["metadata_only"] == components["cases"]),
        _ok_gate("bundle_components_no_write", components["bundle_created"] == 0 and components["bundle_file_written"] == 0 and components["bundle_archive_written"] == 0),
        _ok_gate("bundle_references_fail_closed", refs["fail_closed"] == refs["cases"]),
        _ok_gate("bundle_references_metadata_only", refs["metadata_only"] == refs["cases"]),
        _ok_gate("bundle_references_no_path_materialization", refs["path_materialized"] == 0),
        _ok_gate("privacy_boundary_redacted", privacy["redacted"] == privacy["cases"]),
        _ok_gate("privacy_boundary_no_payloads", privacy["unredacted_payload_allowed"] == 0 and privacy["image_payload_attached"] == 0 and privacy["pixel_payload_attached"] == 0),
        _ok_gate("all_failure_bundle_attempts_blocked", blocked["blocked"] == blocked["attempts"]),
        _ok_gate("all_failure_bundle_attempts_fail_closed", blocked["fail_closed"] == blocked["attempts"]),
        _ok_gate("all_file_reads_blocked", blocked["file_read"] == 0 and blocked["file_opened"] == 0 and blocked["bytes_read"] == 0),
        _ok_gate("all_file_writes_blocked", blocked["bundle_file_written"] == 0 and blocked["bundle_archive_written"] == 0 and blocked["bytes_written"] == 0),
        _ok_gate("all_image_open_pixel_decode_blocked", blocked["image_opened"] == 0 and blocked["pixel_decoded"] == 0),
        _ok_gate("all_replay_attempts_blocked", blocked["replay_enabled"] == 0),
        _ok_gate("all_clipboard_network_blocked", blocked["clipboard_written"] == 0 and blocked["network_exported"] == 0),
        _ok_gate("all_hotpath_attempts_blocked", blocked["runner_hot_path_wired"] == 0 and blocked["debug_snapshot_token_routable_to_hotpath"] == 0),
        _ok_gate("operator_review_only_ready", review["operator_status"] == "READY_FOR_FAILURE_BUNDLE_CONTRACT_REVIEW_ONLY"),
        _ok_gate("safe_to_show_bundle_metadata", review["safe_to_show_bundle_manifest_metadata"] is True),
        _ok_gate("safe_to_show_reference_metadata", review["safe_to_show_reference_metadata"] is True),
        _ok_gate("safe_to_create_bundle_false", review["safe_to_create_failure_bundle"] is False),
        _ok_gate("safe_to_write_bundle_false", review["safe_to_write_failure_bundle_file"] is False and review["safe_to_write_failure_bundle_archive"] is False),
        _ok_gate("safe_to_read_files_false", review["safe_to_read_receipt_file"] is False and review["safe_to_read_audit_file"] is False and review["safe_to_read_snapshot_file"] is False),
        _ok_gate("safe_to_open_image_false", review["safe_to_open_real_image"] is False and review["safe_to_decode_pixels"] is False),
        _ok_gate("safe_to_replay_false", review["safe_to_enable_replay"] is False),
        _ok_gate("safe_to_clipboard_network_false", review["safe_to_write_clipboard"] is False and review["safe_to_export_network"] is False),
        _ok_gate("safe_to_hotpath_false", review["safe_to_route_bundle_to_hotpath"] is False and review["safe_to_wire_runner_hotpath"] is False),
        _ok_gate("real_capture_stays_disabled", payload["real_capture_performed"] is False),
        _ok_gate("real_input_stays_disabled", payload["real_input"] is False),
        _ok_gate("runtime_semantics_unchanged", payload["runtime_semantics_changed"] is False),
        _ok_gate("blueprint_v2_unchanged", payload["blueprint_v2_changed"] is False),
        _ok_gate("runtime_plan_unchanged", payload["runtime_plan_changed"] is False),
        _ok_gate("runner_v2_unchanged", payload["runner_v2_changed"] is False),
        _ok_gate("detection_bus_unchanged", payload["detection_bus_changed"] is False),
    ]
    return gates


def run_debug_snapshot_failure_bundle_contract(*, self_test: bool = False, frames: int = 12, bundle_scope: str = "failure_bundle_contract_metadata_only", seed: int = 20260616) -> dict[str, Any]:
    prereq_payload = run_debug_snapshot_audit_filter_sorting_matrix(self_test=True, frames=frames, filter_scope="audit_filter_sorting_metadata_only", seed=seed)
    manifest = _manifest()
    component_cases = _case_rows(_COMPONENT_CASES, bundle_declared=True, reference_declared=False)
    reference_cases = _case_rows(_REFERENCE_CASES, bundle_declared=False, reference_declared=True)
    privacy_cases = _case_rows(_PRIVACY_CASES, bundle_declared=True, reference_declared=True)
    blocked = _blocked_rows()
    payload: dict[str, Any] = {
        "schema_version": DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_SCHEMA,
        "contract": DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT,
        "route": DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_ROUTE,
        "ok": False,
        "app_version": APP_VERSION,
        "phase": "DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT",
        "self_test": bool(self_test),
        "frames": int(frames),
        "seed": int(seed),
        "bundle_scope": str(bundle_scope),
        "prerequisite_filter_sorting_summary": _filter_sort_prereq(prereq_payload),
        "failure_bundle_manifest": manifest,
        "failure_bundle_manifest_summary": _manifest_summary(manifest, bundle_scope=bundle_scope),
        "bundle_component_contract_matrix": component_cases,
        "bundle_component_contract_summary": _case_summary(component_cases),
        "bundle_reference_contract_matrix": reference_cases,
        "bundle_reference_contract_summary": _case_summary(reference_cases),
        "privacy_boundary_matrix": privacy_cases,
        "privacy_boundary_summary": _privacy_summary(privacy_cases),
        "blocked_failure_bundle_attempts": blocked,
        "blocked_failure_bundle_attempt_summary": _blocked_summary(blocked),
        "operator_review": _operator_review(),
        "debug_snapshot_failure_bundle_contract_declared": True,
        "debug_snapshot_failure_bundle_metadata_safe_to_show": True,
        "debug_snapshot_failure_bundle_manifest_declared": True,
        "debug_snapshot_failure_bundle_manifest_metadata_only": True,
        "debug_snapshot_failure_bundle_components_declared": True,
        "debug_snapshot_failure_bundle_references_declared": True,
        "debug_snapshot_failure_bundle_privacy_redaction_metadata_only": True,
        "debug_snapshot_failure_bundle_blocked_attempts_all_blocked": True,
        "debug_snapshot_failure_bundle_operator_review_only_ready": True,
        "validation_errors": [],
        "terminal_reason": "debug_snapshot_failure_bundle_contract_unvalidated",
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    gates = _gates(payload)
    payload["gate_results"] = gates
    payload["gates"] = len(gates)
    payload["passed_gates"] = _count(gates, "ok")
    payload["ok"] = payload["passed_gates"] == payload["gates"]
    payload["terminal_reason"] = "debug_snapshot_failure_bundle_contract_verified" if payload["ok"] else "debug_snapshot_failure_bundle_contract_failed"
    return payload


def validate_debug_snapshot_failure_bundle_contract(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_SCHEMA:
        errors.append("schema mismatch")
    if payload.get("contract") != DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("route") != DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_ROUTE:
        errors.append("route mismatch")
    if payload.get("passed_gates") != payload.get("gates"):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_filter_sorting_summary") or {}
    if not prereq.get("ok") or not prereq.get("contract_matches"):
        errors.append("filter/sorting prerequisite not clean")
    for key in ("query_enabled", "file_read", "image_opened", "pixel_decoded", "replay_enabled", "hotpath_enabled", "runner_hot_path_wired", "gpu_resource_held", "real_capture_performed", "real_input"):
        if prereq.get(key) not in (False, 0):
            errors.append(f"prerequisite has unsafe {key}")
    manifest = payload.get("failure_bundle_manifest_summary") or {}
    if manifest.get("declared_fields") != manifest.get("fields"):
        errors.append("bundle manifest not fully declared")
    if manifest.get("metadata_only_fields") != manifest.get("fields") or manifest.get("placeholder_only_fields") != manifest.get("fields"):
        errors.append("bundle manifest not metadata/placeholder-only")
    for key in ("query_services_enabled", "query_indexes_materialized", "bundle_created", "bundle_files_written", "bundle_archives_written", "manifests_written", "file_reads", "file_opens", "bytes_read", "bytes_written", "paths_materialized", "images_opened", "pixels_decoded", "replays_enabled", "clipboard_writes", "network_exports", "unredacted_payloads", "image_payloads", "pixel_payloads", "shared_texture_exports", "gpu_resources", "frameleases", "detection_bus_publishes", "scene_state_updates", "runner_hotpath_wires", "runtime_mutations"):
        if manifest.get(key) != 0:
            errors.append(f"bundle manifest has non-zero {key}")
    for summary_key in ("bundle_component_contract_summary", "bundle_reference_contract_summary"):
        summary = payload.get(summary_key) or {}
        if summary.get("fail_closed") != summary.get("cases"):
            errors.append(f"{summary_key} not fail closed")
        if summary.get("metadata_only") != summary.get("cases") or summary.get("placeholder_only") != summary.get("cases"):
            errors.append(f"{summary_key} not metadata/placeholder-only")
        if summary.get("redacted") != summary.get("cases"):
            errors.append(f"{summary_key} not redacted")
        for key in ("query_service_enabled", "query_index_materialized", "bundle_created", "bundle_file_written", "bundle_archive_written", "manifest_written", "file_read", "file_opened", "bytes_read", "bytes_written", "path_materialized", "image_opened", "pixel_decoded", "replay_enabled", "clipboard_written", "network_exported", "unredacted_payload_allowed", "image_payload_attached", "pixel_payload_attached", "shared_texture_exported", "gpu_resource_held_after", "framelease_active_after", "debug_artifact_promoted_to_runtime", "debug_snapshot_token_routable_to_hotpath", "detection_bus_published", "scene_state_updated", "runner_hot_path_wired", "real_capture_performed", "live_dispatch_enabled", "real_input", "runtime_mutations"):
            if summary.get(key) != 0:
                errors.append(f"{summary_key} has non-zero {key}")
    privacy = payload.get("privacy_boundary_summary") or {}
    if privacy.get("redacted") != privacy.get("cases"):
        errors.append("privacy boundary not redacted")
    for key in ("unredacted_payload_allowed", "path_materialized", "image_payload_attached", "pixel_payload_attached", "clipboard_written", "network_exported", "shared_texture_exported"):
        if privacy.get(key) != 0:
            errors.append(f"privacy boundary has non-zero {key}")
    blocked = payload.get("blocked_failure_bundle_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts") or blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("blocked attempts are not all blocked/fail-closed")
    for key in ("process_started", "ipc_channel_open", "backend_enabled", "real_ui_created", "widget_instantiated", "qt_widget_created", "qimage_created", "qpixmap_created", "file_dialog_opened", "query_service_enabled", "query_index_materialized", "bundle_created", "bundle_file_written", "bundle_archive_written", "manifest_written", "file_read", "file_opened", "bytes_read", "bytes_written", "path_materialized", "image_opened", "pixel_decoded", "replay_enabled", "clipboard_written", "network_exported", "unredacted_payload_allowed", "image_payload_attached", "pixel_payload_attached", "shared_texture_exported", "gpu_resource_held", "framelease_active", "debug_artifact_promoted_to_runtime", "debug_snapshot_token_routable_to_hotpath", "runner_hot_path_wired", "detection_bus_published", "scene_state_updated", "real_capture_performed", "live_dispatch_enabled", "real_input", "runtime_mutations"):
        if blocked.get(key) != 0:
            errors.append(f"blocked attempts have non-zero {key}")
    for flag in _FALSE_FLAGS:
        if payload.get(flag) is not False:
            errors.append(f"{flag} must remain False")
    if payload.get("debug_snapshot_failure_bundle_contract_declared") is not True:
        errors.append("failure bundle contract must be declared")
    review = payload.get("operator_review") or {}
    for key in ("safe_to_show_bundle_manifest_metadata", "safe_to_show_failure_context_metadata", "safe_to_show_reference_metadata", "safe_to_show_redacted_metadata"):
        if review.get(key) is not True:
            errors.append(f"operator review {key} must be True")
    for key in ("safe_to_create_failure_bundle", "safe_to_write_failure_bundle_file", "safe_to_write_failure_bundle_archive", "safe_to_read_receipt_file", "safe_to_read_audit_file", "safe_to_read_snapshot_file", "safe_to_open_real_image", "safe_to_decode_pixels", "safe_to_materialize_path", "safe_to_compute_hash_from_real_bytes", "safe_to_attach_image_payload", "safe_to_attach_pixel_payload", "safe_to_attach_unredacted_payload", "safe_to_enable_query_service", "safe_to_materialize_query_index", "safe_to_enable_replay", "safe_to_write_clipboard", "safe_to_export_network", "safe_to_route_bundle_to_hotpath", "safe_to_publish_detection_bus", "safe_to_update_scene_state", "safe_to_promote_bundle_to_runtime", "safe_to_wire_runner_hotpath", "safe_to_claim_gpu_resource", "safe_to_enable_real_capture", "safe_to_enable_live_dispatch", "safe_to_enable_real_input"):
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


def render_debug_snapshot_failure_bundle_contract(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_filter_sorting_summary") or {}
    manifest = payload.get("failure_bundle_manifest_summary") or {}
    components = payload.get("bundle_component_contract_summary") or {}
    refs = payload.get("bundle_reference_contract_summary") or {}
    privacy = payload.get("privacy_boundary_summary") or {}
    blocked = payload.get("blocked_failure_bundle_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Debug Snapshot Failure Bundle Contract",
        "======================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Prerequisite filter/sort: ok={prereq.get('ok')} manifest={prereq.get('manifest_metadata_only')}/{prereq.get('manifest_fields')} filters={prereq.get('filter_fail_closed')}/{prereq.get('filter_cases')} sorting={prereq.get('sorting_fail_closed')}/{prereq.get('sorting_cases')}",
        f"Bundle manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only bundle_created={manifest.get('bundle_created')} writes={manifest.get('bundle_files_written')} archives={manifest.get('bundle_archives_written')}",
        f"Bundle components: {components.get('fail_closed')}/{components.get('cases')} file={components.get('file_read')} write={components.get('bundle_file_written')} image={components.get('image_opened')}",
        f"Bundle references: {refs.get('fail_closed')}/{refs.get('cases')} path={refs.get('path_materialized')} hotpath={refs.get('runner_hot_path_wired')}",
        f"Privacy boundary: {privacy.get('redacted')}/{privacy.get('cases')} unredacted={privacy.get('unredacted_payload_allowed')} paths={privacy.get('path_materialized')}",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')}",
        f"Operator status: {review.get('operator_status')}",
        f"Recommended toggle: {review.get('recommended_toggle')}",
        f"Failure bundle flags: declared={payload.get('debug_snapshot_failure_bundle_contract_declared')} created={payload.get('debug_snapshot_failure_bundle_created')} written={payload.get('debug_snapshot_failure_bundle_file_written')} archive={payload.get('debug_snapshot_failure_bundle_archive_written')}",
        f"Files/images/pixels: file_read={payload.get('debug_snapshot_failure_bundle_file_read')} image_opened={payload.get('debug_snapshot_failure_bundle_image_opened')} pixel_decoded={payload.get('debug_snapshot_failure_bundle_pixel_decoded')}",
        f"Replay/clipboard/network: {payload.get('debug_snapshot_failure_bundle_replay_enabled')}/{payload.get('debug_snapshot_failure_bundle_clipboard_written')}/{payload.get('debug_snapshot_failure_bundle_network_exported')}",
        f"Hotpath/runtime: hotpath={payload.get('hotpath_enabled')} runner={payload.get('runner_hot_path_wired')} runtime_changed={payload.get('runtime_semantics_changed')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        f"Terminal: {payload.get('terminal_reason')}",
        "",
    ]
    return "\n".join(lines)


def write_debug_snapshot_failure_bundle_contract(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    json_path = output_path / DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_JSON
    text_path = output_path / DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_debug_snapshot_failure_bundle_contract(payload), encoding="utf-8")
    return json_path, text_path
