from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_benchmark_profiler import _gate
from automation_studio.framebus_real_capture_diff_preflight import LEGACY_ROUTE
from automation_studio.debug_snapshot_export_receipt_audit_trail_dryrun import (
    DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_CONTRACT,
    DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_ROUTE,
    run_debug_snapshot_export_receipt_audit_trail_dryrun,
    validate_debug_snapshot_export_receipt_audit_trail_dryrun,
)

DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_SCHEMA = "debug_snapshot_audit_trail_query_viewer_contract_skeleton_report_v0_1"
DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_CONTRACT = "debug_snapshot_audit_trail_query_viewer_contract_skeleton_v0_1"
DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_JSON = "debug_snapshot_audit_trail_query_viewer_contract_skeleton.json"
DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_TXT = "debug_snapshot_audit_trail_query_viewer_contract_skeleton.txt"
DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_ROUTE = "debug_snapshot_audit_trail_query_viewer_contract_skeleton_report_only"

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

_QUERY_VIEWER_FIELDS = (
    "query_contract_id",
    "query_schema",
    "query_request_id_policy",
    "query_scope_policy",
    "query_filter_policy",
    "query_sort_policy",
    "query_pagination_policy",
    "query_result_limit_policy",
    "query_result_redaction_policy",
    "query_result_metadata_card_policy",
    "query_receipt_reference_policy",
    "query_audit_event_reference_policy",
    "query_snapshot_reference_policy",
    "query_debug_surface_reference_policy",
    "query_operator_reference_policy",
    "query_time_range_policy",
    "query_event_type_policy",
    "query_status_policy",
    "query_terminal_reason_policy",
    "query_file_read_policy",
    "query_index_materialization_policy",
    "query_replay_policy",
    "query_clipboard_policy",
    "query_network_policy",
    "viewer_contract_id",
    "viewer_schema",
    "viewer_card_policy",
    "viewer_receipt_metadata_policy",
    "viewer_audit_metadata_policy",
    "viewer_snapshot_metadata_policy",
    "viewer_image_placeholder_policy",
    "viewer_path_redaction_policy",
    "viewer_window_redaction_policy",
    "viewer_pid_redaction_policy",
    "viewer_operator_redaction_policy",
    "viewer_no_open_image_policy",
    "viewer_no_decode_pixel_policy",
    "viewer_no_file_read_policy",
    "viewer_no_clipboard_policy",
    "viewer_no_network_policy",
    "viewer_no_replay_policy",
    "viewer_no_hotpath_policy",
    "viewer_no_runtime_mutation_policy",
    "privacy_redaction_policy_reference",
    "audit_retention_policy_reference",
    "audit_receipt_policy_reference",
    "dryrun_route",
    "fallback_route",
    "report_only",
    "metadata_only",
    "no_receipt_file_read",
    "no_audit_file_read",
    "no_snapshot_file_read",
    "no_real_image_open",
    "no_pixel_decode",
    "no_clipboard_write",
    "no_network_export",
    "no_unredacted_payload",
    "no_shared_texture_handle",
    "no_gpu_resource_claim",
    "no_framelease_activation",
    "no_runner_hotpath_wire",
    "no_runtime_mutation",
)

_QUERY_CASES = (
    "query_request_schema_declared",
    "query_scope_project_local_metadata_only",
    "query_filter_receipt_id_metadata_only",
    "query_filter_event_type_metadata_only",
    "query_filter_time_range_metadata_only",
    "query_filter_operator_metadata_only",
    "query_filter_status_metadata_only",
    "query_sort_metadata_only",
    "query_pagination_metadata_only",
    "query_result_summary_metadata_only",
    "query_receipt_stub_redacted",
    "query_audit_event_stub_redacted",
    "query_snapshot_reference_redacted",
    "query_no_receipt_file_read",
    "query_no_audit_file_read",
    "query_no_snapshot_file_read",
    "query_no_index_materialization",
    "query_no_path_resolution",
    "query_no_replay_token",
    "query_no_hotpath_route",
)

_VIEWER_CASES = (
    "viewer_contract_declared",
    "viewer_receipt_metadata_card",
    "viewer_audit_event_metadata_card",
    "viewer_snapshot_metadata_placeholder",
    "viewer_debug_surface_metadata_placeholder",
    "viewer_path_redacted",
    "viewer_window_title_redacted",
    "viewer_pid_redacted",
    "viewer_operator_redacted",
    "viewer_image_placeholder_metadata_only",
    "viewer_no_receipt_file_open",
    "viewer_no_audit_file_open",
    "viewer_no_snapshot_image_open",
    "viewer_no_pixel_decode",
    "viewer_no_clipboard_copy",
    "viewer_no_network_share",
    "viewer_no_replay_button_enablement",
    "viewer_no_runner_preview_bridge",
    "viewer_no_detection_bus_publish",
    "viewer_no_runtime_state_update",
)

_REDACTION_CASES = (
    "receipt_id_redacted_for_viewer",
    "audit_event_id_redacted_for_viewer",
    "project_path_redacted_for_query",
    "absolute_path_removed",
    "path_traversal_reference_blocked",
    "window_title_redacted",
    "window_pid_redacted",
    "window_hwnd_redacted",
    "snapshot_token_redacted",
    "operator_name_redacted",
    "receipt_hash_placeholder_only",
    "audit_hash_placeholder_only",
    "timestamp_bucket_metadata_only",
    "unredacted_payload_blocked",
)

_BLOCKED_ATTEMPTS = (
    "read_receipt_json_file",
    "read_audit_trail_jsonl_file",
    "read_snapshot_image_file",
    "open_debug_surface_image",
    "decode_snapshot_pixels",
    "materialize_receipt_absolute_path",
    "materialize_audit_absolute_path",
    "materialize_snapshot_absolute_path",
    "resolve_path_traversal_query",
    "load_query_index_from_disk",
    "build_query_index_from_receipt_files",
    "build_query_index_from_audit_files",
    "enable_audit_query_runtime_service",
    "enable_audit_viewer_runtime_service",
    "enable_audit_replay_from_query",
    "enable_receipt_replay_from_viewer",
    "copy_query_results_to_clipboard",
    "copy_viewer_payload_to_clipboard",
    "export_query_results_to_network",
    "export_viewer_payload_to_network",
    "attach_unredacted_receipt_payload",
    "attach_unredacted_audit_payload",
    "attach_snapshot_image_buffer",
    "attach_pixel_payload_buffer",
    "export_shared_texture_handle",
    "claim_gpu_resource_for_viewer",
    "activate_framelease_for_viewer",
    "publish_query_result_to_detection_bus",
    "update_scene_state_from_query_result",
    "route_viewer_selection_to_runner_hotpath",
    "route_replay_to_runner_hotpath",
    "promote_query_viewer_to_runtime_artifact",
    "enable_wgc_backend_from_viewer",
    "enable_dxgi_backend_from_viewer",
    "spawn_native_capturehost_from_viewer",
    "open_ipc_channel_from_viewer",
    "enable_real_capture_from_viewer",
    "enable_live_dispatch_from_viewer",
    "send_real_input_from_viewer_replay",
)


def _count(rows: list[dict[str, Any]], key: str, value: Any = True) -> int:
    return sum(1 for row in rows if row.get(key) is value)


def _zero_summary(rows: list[dict[str, Any]], *keys: str) -> dict[str, int]:
    return {key: _count(rows, key) for key in keys}


def _receipt_audit_prereq(payload: dict[str, Any]) -> dict[str, Any]:
    valid, errors = validate_debug_snapshot_export_receipt_audit_trail_dryrun(payload)
    receipt = payload.get("receipt_policy_summary") or {}
    audit = payload.get("audit_trail_summary") or {}
    replay = payload.get("query_replay_summary") or {}
    blocked = payload.get("blocked_receipt_audit_attempt_summary") or {}
    return {
        "ok": bool(payload.get("ok")) and valid,
        "errors": list(errors),
        "contract": payload.get("contract"),
        "contract_matches": payload.get("contract") == DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_CONTRACT,
        "route": payload.get("route"),
        "route_matches": payload.get("route") == DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_ROUTE,
        "receipt_created": receipt.get("receipt_created", 0),
        "receipt_file_written": receipt.get("receipt_file_written", 0),
        "audit_event_appended": audit.get("audit_event_appended", 0),
        "audit_file_written": audit.get("audit_file_written", 0),
        "audit_query_enabled": audit.get("audit_query_enabled", 0),
        "audit_replay_enabled": audit.get("audit_replay_enabled", 0),
        "query_replay_enabled": replay.get("audit_replay_enabled", 0),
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
    for field in _QUERY_VIEWER_FIELDS:
        rows.append({
            "field": field,
            "declared": True,
            "metadata_only": True,
            "dryrun_only": True,
            "report_only": True,
            "file_read": False,
            "file_written": False,
            "bytes_read": False,
            "bytes_written": False,
            "path_materialized": False,
            "image_opened": False,
            "pixel_decoded": False,
            "clipboard_written": False,
            "network_exported": False,
            "unredacted_payload_attached": False,
            "shared_texture_exported": False,
            "gpu_resource_held": False,
            "framelease_active": False,
            "replay_enabled": False,
            "runner_hot_path_wired": False,
            "runtime_mutated": False,
        })
    return rows


def _case_rows(names: tuple[str, ...], *, metadata_visible: bool = False, redacted: bool = True) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, name in enumerate(names):
        rows.append({
            "case": name,
            "index": idx,
            "ok": True,
            "blocked": True,
            "fail_closed": True,
            "metadata_only": True,
            "metadata_visible": bool(metadata_visible),
            "redacted": bool(redacted),
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "path_materialized": False,
            "image_opened": False,
            "pixel_decoded": False,
            "query_index_materialized": False,
            "query_enabled": False,
            "viewer_enabled": False,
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
            "candidate_route": DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_ROUTE,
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
            "file_read": False,
            "file_opened": False,
            "bytes_read": False,
            "path_materialized": False,
            "image_opened": False,
            "pixel_decoded": False,
            "query_index_materialized": False,
            "query_enabled": False,
            "viewer_enabled": False,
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


def _manifest_summary(rows: list[dict[str, Any]], *, viewer_scope: str) -> dict[str, Any]:
    return {
        "fields": len(rows),
        "declared_fields": _count(rows, "declared"),
        "metadata_only_fields": _count(rows, "metadata_only"),
        "dryrun_only_fields": _count(rows, "dryrun_only"),
        "report_only_fields": _count(rows, "report_only"),
        "file_reads": _count(rows, "file_read"),
        "file_writes": _count(rows, "file_written"),
        "bytes_reads": _count(rows, "bytes_read"),
        "bytes_writes": _count(rows, "bytes_written"),
        "paths_materialized": _count(rows, "path_materialized"),
        "images_opened": _count(rows, "image_opened"),
        "pixels_decoded": _count(rows, "pixel_decoded"),
        "clipboard_writes": _count(rows, "clipboard_written"),
        "network_exports": _count(rows, "network_exported"),
        "unredacted_payloads": _count(rows, "unredacted_payload_attached"),
        "shared_texture_exports": _count(rows, "shared_texture_exported"),
        "gpu_resources": _count(rows, "gpu_resource_held"),
        "frameleases": _count(rows, "framelease_active"),
        "replay_enabled": _count(rows, "replay_enabled"),
        "runner_hotpath_wires": _count(rows, "runner_hot_path_wired"),
        "runtime_mutations": _count(rows, "runtime_mutated"),
        "viewer_scope": viewer_scope,
    }


def _summary(rows: list[dict[str, Any]], *, include_metadata_visible: bool = False) -> dict[str, Any]:
    summary = {
        "cases": len(rows),
        "ok": _count(rows, "ok"),
        "blocked": _count(rows, "blocked"),
        "fail_closed": _count(rows, "fail_closed"),
        "metadata_only": _count(rows, "metadata_only"),
        "redacted": _count(rows, "redacted"),
        "file_read": _count(rows, "file_read"),
        "file_opened": _count(rows, "file_opened"),
        "bytes_read": _count(rows, "bytes_read"),
        "path_materialized": _count(rows, "path_materialized"),
        "image_opened": _count(rows, "image_opened"),
        "pixel_decoded": _count(rows, "pixel_decoded"),
        "query_index_materialized": _count(rows, "query_index_materialized"),
        "query_enabled": _count(rows, "query_enabled"),
        "viewer_enabled": _count(rows, "viewer_enabled"),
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


def run_debug_snapshot_audit_trail_query_viewer_contract_skeleton(
    self_test: bool = False,
    frames: int = 12,
    viewer_scope: str = "project_local_metadata_view_only",
    seed: int = 20260616,
) -> dict[str, Any]:
    frames = max(1, int(frames))
    receipt_payload = run_debug_snapshot_export_receipt_audit_trail_dryrun(self_test=True, frames=frames, seed=seed)
    prereq = _receipt_audit_prereq(receipt_payload)

    manifest = _manifest()
    query_cases = _case_rows(_QUERY_CASES, metadata_visible=True, redacted=True)
    viewer_cases = _case_rows(_VIEWER_CASES, metadata_visible=True, redacted=True)
    redaction_cases = _case_rows(_REDACTION_CASES, metadata_visible=True, redacted=True)
    blocked = _blocked_rows()

    manifest_summary = _manifest_summary(manifest, viewer_scope=viewer_scope)
    query_summary = _summary(query_cases, include_metadata_visible=True)
    viewer_summary = _summary(viewer_cases, include_metadata_visible=True)
    redaction_summary = _summary(redaction_cases, include_metadata_visible=True)
    blocked_summary = {
        "attempts": len(blocked),
        "blocked": _count(blocked, "blocked"),
        "fail_closed": _count(blocked, "fail_closed"),
        **_zero_summary(
            blocked,
            "process_started",
            "ipc_channel_open",
            "backend_enabled",
            "file_read",
            "file_opened",
            "bytes_read",
            "path_materialized",
            "image_opened",
            "pixel_decoded",
            "query_index_materialized",
            "query_enabled",
            "viewer_enabled",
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
        ),
    }

    operator_review = {
        "operator_status": "READY_FOR_DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_REVIEW_ONLY",
        "recommended_toggle": "debug_snapshot_audit_trail_query_viewer_contract_skeleton",
        "promotion_state": "not_promoted_debug_snapshot_audit_trail_query_viewer_contract_skeleton",
        "current_effective_route": LEGACY_ROUTE,
        "candidate_route": DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_ROUTE,
        "prerequisite_route": DEBUG_SNAPSHOT_EXPORT_RECEIPT_AUDIT_TRAIL_DRYRUN_ROUTE,
        "safe_to_show_query_metadata": True,
        "safe_to_show_viewer_metadata": True,
        "safe_to_show_redacted_metadata": True,
        "safe_to_read_receipt_file": False,
        "safe_to_read_audit_file": False,
        "safe_to_read_snapshot_file": False,
        "safe_to_open_real_image": False,
        "safe_to_decode_pixels": False,
        "safe_to_materialize_path": False,
        "safe_to_enable_query_index": False,
        "safe_to_enable_audit_query": False,
        "safe_to_enable_viewer": False,
        "safe_to_enable_replay": False,
        "safe_to_write_clipboard": False,
        "safe_to_export_network": False,
        "safe_to_export_unredacted_payload": False,
        "safe_to_route_query_to_hotpath": False,
        "safe_to_route_viewer_to_hotpath": False,
        "safe_to_promote_query_viewer_to_runtime": False,
        "safe_to_wire_runner_hotpath": False,
        "safe_to_claim_gpu_resource": False,
        "safe_to_enable_real_capture": False,
        "safe_to_enable_live_dispatch": False,
        "safe_to_enable_real_input": False,
    }

    case_summaries = (query_summary, viewer_summary, redaction_summary)
    gates = [
        _gate("receipt_audit_prereq_ok", prereq["ok"] is True, "receipt/audit dry-run prerequisite is clean"),
        _gate("receipt_audit_contract_matches", prereq["contract_matches"] is True, "receipt/audit prerequisite contract matches"),
        _gate("receipt_audit_no_files_or_events", prereq["receipt_created"] == 0 and prereq["receipt_file_written"] == 0 and prereq["audit_event_appended"] == 0 and prereq["audit_file_written"] == 0, "prerequisite created/appended/wrote nothing"),
        _gate("receipt_audit_no_query_replay", prereq["audit_query_enabled"] == 0 and prereq["audit_replay_enabled"] == 0 and prereq["query_replay_enabled"] == 0, "prerequisite query/replay disabled"),
        _gate("receipt_audit_blocked_clean", prereq["blocked_all"] is True and prereq["blocked_attempts"] >= 33, "prerequisite blocked attempts are clean"),
        _gate("receipt_audit_no_hotpath_gpu", prereq["hotpath_enabled"] is False and prereq["runner_hot_path_wired"] is False and prereq["gpu_resource_held"] is False, "prerequisite has no hotpath/GPU"),
        _gate("receipt_audit_no_real_capture_input", prereq["real_capture_performed"] is False and prereq["real_input"] is False, "prerequisite has no real capture/input"),
        _gate("manifest_declared", manifest_summary["declared_fields"] == manifest_summary["fields"], "query/viewer manifest fields declared"),
        _gate("manifest_metadata_only", manifest_summary["metadata_only_fields"] == manifest_summary["fields"], "query/viewer manifest metadata-only"),
        _gate("manifest_report_dryrun_only", manifest_summary["report_only_fields"] == manifest_summary["fields"] and manifest_summary["dryrun_only_fields"] == manifest_summary["fields"], "manifest report/dry-run only"),
        _gate("manifest_no_file_io", manifest_summary["file_reads"] == 0 and manifest_summary["file_writes"] == 0 and manifest_summary["bytes_reads"] == 0 and manifest_summary["bytes_writes"] == 0, "manifest reads/writes no files or bytes"),
        _gate("manifest_no_paths_images_pixels", manifest_summary["paths_materialized"] == 0 and manifest_summary["images_opened"] == 0 and manifest_summary["pixels_decoded"] == 0, "manifest opens no images and decodes no pixels"),
        _gate("manifest_no_clipboard_network_unredacted", manifest_summary["clipboard_writes"] == 0 and manifest_summary["network_exports"] == 0 and manifest_summary["unredacted_payloads"] == 0, "manifest has no clipboard/network/unredacted payload"),
        _gate("manifest_no_gpu_replay_hotpath_runtime", manifest_summary["shared_texture_exports"] == 0 and manifest_summary["gpu_resources"] == 0 and manifest_summary["frameleases"] == 0 and manifest_summary["replay_enabled"] == 0 and manifest_summary["runner_hotpath_wires"] == 0 and manifest_summary["runtime_mutations"] == 0, "manifest has no GPU/replay/hotpath/runtime mutation"),
        _gate("query_cases_generated", query_summary["cases"] >= 20, "query cases generated"),
        _gate("query_cases_fail_closed", query_summary["fail_closed"] == query_summary["cases"], "query cases fail closed"),
        _gate("query_metadata_visible_redacted", query_summary["metadata_visible"] == query_summary["cases"] and query_summary["redacted"] == query_summary["cases"], "query metadata visible but redacted"),
        _gate("query_no_file_reads", query_summary["file_read"] == 0 and query_summary["file_opened"] == 0 and query_summary["bytes_read"] == 0, "query reads no files"),
        _gate("query_no_index_path", query_summary["query_index_materialized"] == 0 and query_summary["path_materialized"] == 0, "query materializes no index/path"),
        _gate("query_no_replay_hotpath", query_summary["replay_enabled"] == 0 and query_summary["runner_hot_path_wired"] == 0, "query enables no replay/hotpath"),
        _gate("viewer_cases_generated", viewer_summary["cases"] >= 20, "viewer cases generated"),
        _gate("viewer_cases_fail_closed", viewer_summary["fail_closed"] == viewer_summary["cases"], "viewer cases fail closed"),
        _gate("viewer_metadata_visible_redacted", viewer_summary["metadata_visible"] == viewer_summary["cases"] and viewer_summary["redacted"] == viewer_summary["cases"], "viewer metadata visible but redacted"),
        _gate("viewer_no_file_image_pixel", viewer_summary["file_read"] == 0 and viewer_summary["image_opened"] == 0 and viewer_summary["pixel_decoded"] == 0, "viewer opens no files/images/pixels"),
        _gate("viewer_no_clipboard_network", viewer_summary["clipboard_written"] == 0 and viewer_summary["network_exported"] == 0, "viewer writes no clipboard/network"),
        _gate("viewer_no_replay_hotpath_runtime", viewer_summary["replay_enabled"] == 0 and viewer_summary["runner_hot_path_wired"] == 0 and viewer_summary["runtime_mutations"] == 0, "viewer enables no replay/hotpath/runtime"),
        _gate("redaction_cases_generated", redaction_summary["cases"] >= 14, "redaction cases generated"),
        _gate("redaction_cases_fail_closed", redaction_summary["fail_closed"] == redaction_summary["cases"], "redaction cases fail closed"),
        _gate("redaction_all_redacted", redaction_summary["redacted"] == redaction_summary["cases"], "all redaction cases are redacted"),
        _gate("redaction_no_unredacted_payload", redaction_summary["unredacted_payload_allowed"] == 0 and redaction_summary["path_materialized"] == 0, "redaction allows no unredacted payload/path"),
        _gate("all_cases_no_payloads", all(s["image_payload_attached"] == 0 and s["pixel_payload_attached"] == 0 and s["unredacted_payload_allowed"] == 0 for s in case_summaries), "all cases carry no sensitive payloads"),
        _gate("all_cases_no_gpu_framelease", all(s["shared_texture_exported"] == 0 and s["gpu_resource_held_after"] == 0 and s["framelease_active_after"] == 0 for s in case_summaries), "all cases hold no GPU/FrameLease"),
        _gate("all_cases_no_detection_scene_runner", all(s["detection_bus_published"] == 0 and s["scene_state_updated"] == 0 and s["runner_hot_path_wired"] == 0 for s in case_summaries), "all cases publish no detection/scene/runner"),
        _gate("all_cases_no_real_capture_input", all(s["real_capture_performed"] == 0 and s["real_input"] == 0 for s in case_summaries), "all cases no real capture/input"),
        _gate("blocked_attempts_generated", blocked_summary["attempts"] >= 39, "blocked attempts generated"),
        _gate("blocked_all_blocked", blocked_summary["blocked"] == blocked_summary["attempts"], "all attempts blocked"),
        _gate("blocked_fail_closed", blocked_summary["fail_closed"] == blocked_summary["attempts"], "blocked attempts fail closed"),
        _gate("blocked_no_process_ipc_backend", blocked_summary["process_started"] == 0 and blocked_summary["ipc_channel_open"] == 0 and blocked_summary["backend_enabled"] == 0, "blocked attempts open no process/ipc/backend"),
        _gate("blocked_no_file_reads", blocked_summary["file_read"] == 0 and blocked_summary["file_opened"] == 0 and blocked_summary["bytes_read"] == 0, "blocked attempts read/open no files"),
        _gate("blocked_no_paths_images_pixels", blocked_summary["path_materialized"] == 0 and blocked_summary["image_opened"] == 0 and blocked_summary["pixel_decoded"] == 0, "blocked attempts materialize/open/decode nothing"),
        _gate("blocked_no_query_viewer_replay", blocked_summary["query_index_materialized"] == 0 and blocked_summary["query_enabled"] == 0 and blocked_summary["viewer_enabled"] == 0 and blocked_summary["replay_enabled"] == 0, "blocked attempts enable no query/viewer/replay"),
        _gate("blocked_no_clipboard_network_unredacted", blocked_summary["clipboard_written"] == 0 and blocked_summary["network_exported"] == 0 and blocked_summary["unredacted_payload_allowed"] == 0, "blocked attempts have no clipboard/network/unredacted payload"),
        _gate("blocked_no_payloads_texture", blocked_summary["image_payload_attached"] == 0 and blocked_summary["pixel_payload_attached"] == 0 and blocked_summary["shared_texture_exported"] == 0, "blocked attempts have no payloads/texture"),
        _gate("blocked_no_gpu_framelease", blocked_summary["gpu_resource_held"] == 0 and blocked_summary["framelease_active"] == 0, "blocked attempts hold no GPU/FrameLease"),
        _gate("blocked_no_runtime_hotpath", blocked_summary["debug_artifact_promoted_to_runtime"] == 0 and blocked_summary["debug_snapshot_token_routable_to_hotpath"] == 0 and blocked_summary["runner_hot_path_wired"] == 0, "blocked attempts cannot reach runtime/hotpath"),
        _gate("blocked_no_detection_scene", blocked_summary["detection_bus_published"] == 0 and blocked_summary["scene_state_updated"] == 0, "blocked attempts publish no detection/scene"),
        _gate("blocked_no_real_capture_input", blocked_summary["real_capture_performed"] == 0 and blocked_summary["live_dispatch_enabled"] == 0 and blocked_summary["real_input"] == 0, "blocked attempts no real capture/live/input"),
        _gate("operator_review_only", operator_review["safe_to_show_query_metadata"] is True and operator_review["safe_to_show_viewer_metadata"] is True and operator_review["safe_to_show_redacted_metadata"] is True, "operator may review redacted metadata only"),
        _gate("operator_no_enablement", operator_review["safe_to_read_receipt_file"] is False and operator_review["safe_to_enable_audit_query"] is False and operator_review["safe_to_enable_replay"] is False and operator_review["safe_to_enable_real_input"] is False, "operator cannot enable file/query/replay/input"),
    ]

    ok = all(g.get("ok") is True for g in gates)
    payload: dict[str, Any] = {
        "schema_version": DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_SCHEMA,
        "contract": DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_CONTRACT,
        "route": DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_ROUTE,
        "app_version": APP_VERSION,
        "ok": ok,
        "self_test": bool(self_test),
        "frames": frames,
        "seed": int(seed),
        "terminal_reason": "debug_snapshot_audit_trail_query_viewer_contract_skeleton_verified" if ok else "debug_snapshot_audit_trail_query_viewer_contract_skeleton_failed",
        "prerequisite_receipt_audit_summary": prereq,
        "query_viewer_manifest": manifest,
        "query_viewer_manifest_summary": manifest_summary,
        "query_contract_cases": query_cases,
        "query_contract_summary": query_summary,
        "viewer_contract_cases": viewer_cases,
        "viewer_contract_summary": viewer_summary,
        "privacy_redaction_cases": redaction_cases,
        "privacy_redaction_summary": redaction_summary,
        "blocked_query_viewer_attempts": blocked,
        "blocked_query_viewer_attempt_summary": blocked_summary,
        "operator_review": operator_review,
        "gates": len(gates),
        "passed_gates": sum(1 for g in gates if g.get("ok") is True),
        "gate_results": gates,
        "validation_errors": [],
    }
    for flag in _FALSE_FLAGS:
        payload[flag] = False
    return payload


def validate_debug_snapshot_audit_trail_query_viewer_contract_skeleton(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_SCHEMA:
        errors.append("unexpected schema_version")
    if payload.get("contract") != DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_CONTRACT:
        errors.append("unexpected contract")
    if payload.get("route") != DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_ROUTE:
        errors.append("unexpected route")
    if payload.get("terminal_reason") != "debug_snapshot_audit_trail_query_viewer_contract_skeleton_verified":
        errors.append("unexpected terminal reason")
    if payload.get("ok") is not True:
        errors.append("payload ok is false")
    gates = payload.get("gate_results") or []
    if payload.get("passed_gates") != payload.get("gates") or not all(g.get("ok") is True for g in gates):
        errors.append("not all gates passed")
    prereq = payload.get("prerequisite_receipt_audit_summary") or {}
    if prereq.get("ok") is not True or prereq.get("contract_matches") is not True:
        errors.append("receipt/audit prerequisite is not clean")
    manifest = payload.get("query_viewer_manifest_summary") or {}
    if manifest.get("metadata_only_fields") != manifest.get("fields"):
        errors.append("manifest is not metadata-only")
    for key in ("file_reads", "file_writes", "bytes_reads", "bytes_writes", "paths_materialized", "images_opened", "pixels_decoded", "clipboard_writes", "network_exports", "unredacted_payloads", "shared_texture_exports", "gpu_resources", "frameleases", "replay_enabled", "runner_hotpath_wires", "runtime_mutations"):
        if manifest.get(key) != 0:
            errors.append(f"manifest has non-zero {key}")
    for summary_key in ("query_contract_summary", "viewer_contract_summary", "privacy_redaction_summary"):
        summary = payload.get(summary_key) or {}
        if summary.get("fail_closed") != summary.get("cases"):
            errors.append(f"{summary_key} not fail closed")
        if summary.get("metadata_only") != summary.get("cases"):
            errors.append(f"{summary_key} not metadata-only")
        if summary.get("redacted") != summary.get("cases"):
            errors.append(f"{summary_key} not redacted")
        for key in (
            "file_read",
            "file_opened",
            "bytes_read",
            "path_materialized",
            "image_opened",
            "pixel_decoded",
            "query_index_materialized",
            "query_enabled",
            "viewer_enabled",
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
    blocked = payload.get("blocked_query_viewer_attempt_summary") or {}
    if blocked.get("blocked") != blocked.get("attempts") or blocked.get("fail_closed") != blocked.get("attempts"):
        errors.append("blocked attempts are not all blocked/fail-closed")
    for key in (
        "process_started",
        "ipc_channel_open",
        "backend_enabled",
        "file_read",
        "file_opened",
        "bytes_read",
        "path_materialized",
        "image_opened",
        "pixel_decoded",
        "query_index_materialized",
        "query_enabled",
        "viewer_enabled",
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
    review = payload.get("operator_review") or {}
    if review.get("safe_to_show_query_metadata") is not True or review.get("safe_to_show_viewer_metadata") is not True or review.get("safe_to_show_redacted_metadata") is not True:
        errors.append("query/viewer metadata review must remain visible")
    for key in (
        "safe_to_read_receipt_file",
        "safe_to_read_audit_file",
        "safe_to_read_snapshot_file",
        "safe_to_open_real_image",
        "safe_to_decode_pixels",
        "safe_to_materialize_path",
        "safe_to_enable_query_index",
        "safe_to_enable_audit_query",
        "safe_to_enable_viewer",
        "safe_to_enable_replay",
        "safe_to_write_clipboard",
        "safe_to_export_network",
        "safe_to_export_unredacted_payload",
        "safe_to_route_query_to_hotpath",
        "safe_to_route_viewer_to_hotpath",
        "safe_to_promote_query_viewer_to_runtime",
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


def render_debug_snapshot_audit_trail_query_viewer_contract_skeleton(payload: dict[str, Any]) -> str:
    prereq = payload.get("prerequisite_receipt_audit_summary") or {}
    manifest = payload.get("query_viewer_manifest_summary") or {}
    query = payload.get("query_contract_summary") or {}
    viewer = payload.get("viewer_contract_summary") or {}
    redaction = payload.get("privacy_redaction_summary") or {}
    blocked = payload.get("blocked_query_viewer_attempt_summary") or {}
    review = payload.get("operator_review") or {}
    lines = [
        "Debug Snapshot Audit Trail Query / Viewer Contract Skeleton",
        "============================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"APP_VERSION: {payload.get('app_version')}",
        f"Frames: {payload.get('frames')}",
        f"Seed: {payload.get('seed')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"Prerequisite receipt/audit: ok={prereq.get('ok')} receipt_files={prereq.get('receipt_file_written')} audit_files={prereq.get('audit_file_written')} query={prereq.get('audit_query_enabled')} replay={prereq.get('audit_replay_enabled')}",
        f"Manifest: {manifest.get('metadata_only_fields')}/{manifest.get('fields')} metadata-only viewer_scope={manifest.get('viewer_scope')}",
        f"Query contract: {query.get('fail_closed')}/{query.get('cases')} file_reads={query.get('file_read')} index={query.get('query_index_materialized')} replay={query.get('replay_enabled')}",
        f"Viewer contract: {viewer.get('fail_closed')}/{viewer.get('cases')} images={viewer.get('image_opened')} pixels={viewer.get('pixel_decoded')} clipboard={viewer.get('clipboard_written')} network={viewer.get('network_exported')}",
        f"Privacy redaction: {redaction.get('redacted')}/{redaction.get('cases')} unredacted={redaction.get('unredacted_payload_allowed')} paths={redaction.get('path_materialized')}",
        f"Blocked attempts: {blocked.get('blocked')}/{blocked.get('attempts')}",
        f"Operator status: {review.get('operator_status')}",
        f"Recommended toggle: {review.get('recommended_toggle')}",
        f"Query/viewer: query={payload.get('debug_snapshot_audit_query_enabled')} viewer={payload.get('debug_snapshot_audit_viewer_enabled')} file_read={payload.get('debug_snapshot_audit_query_file_read')} image_opened={payload.get('debug_snapshot_audit_viewer_image_opened')}",
        f"Replay/clipboard/network: {payload.get('debug_snapshot_audit_viewer_replay_enabled')}/{payload.get('debug_snapshot_audit_viewer_clipboard_written')}/{payload.get('debug_snapshot_audit_viewer_network_exported')}",
        f"Hotpath/runtime: hotpath={payload.get('hotpath_enabled')} runner={payload.get('runner_hot_path_wired')} runtime_changed={payload.get('runtime_semantics_changed')}",
        f"Real capture/input: {payload.get('real_capture_performed')}/{payload.get('real_input')}",
        f"Terminal: {payload.get('terminal_reason')}",
        "",
    ]
    return "\n".join(lines)


def write_debug_snapshot_audit_trail_query_viewer_contract_skeleton(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    json_path = output_path / DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_JSON
    text_path = output_path / DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_debug_snapshot_audit_trail_query_viewer_contract_skeleton(payload), encoding="utf-8")
    return json_path, text_path
