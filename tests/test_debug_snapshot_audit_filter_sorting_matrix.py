from __future__ import annotations

import json
from pathlib import Path

from automation_studio.debug_snapshot_audit_filter_sorting_matrix import (
    DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_CONTRACT,
    DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_SCHEMA,
    render_debug_snapshot_audit_filter_sorting_matrix,
    run_debug_snapshot_audit_filter_sorting_matrix,
    validate_debug_snapshot_audit_filter_sorting_matrix,
    write_debug_snapshot_audit_filter_sorting_matrix,
)


def _payload() -> dict:
    payload = run_debug_snapshot_audit_filter_sorting_matrix(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_debug_snapshot_audit_filter_sorting_matrix(payload)
    assert ok, errors
    return payload


def test_schema_contract_and_gates() -> None:
    payload = _payload()
    assert payload["schema_version"] == DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_SCHEMA
    assert payload["contract"] == DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_CONTRACT
    assert payload["ok"] is True
    assert payload["terminal_reason"] == "debug_snapshot_audit_filter_sorting_matrix_verified"
    assert payload["passed_gates"] == payload["gates"]
    assert payload["gates"] >= 53
    assert all(g["ok"] for g in payload["gate_results"])


def test_prerequisite_viewer_surface_remains_metadata_only() -> None:
    payload = _payload()
    prereq = payload["prerequisite_viewer_surface_summary"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["manifest_metadata_only"] == prereq["manifest_fields"]
    assert prereq["placeholder_real_ui_created"] == 0
    assert prereq["file_read"] is False
    assert prereq["image_opened"] is False
    assert prereq["pixel_decoded"] is False
    assert prereq["query_service_enabled"] is False
    assert prereq["replay_enabled"] is False
    assert prereq["runner_hot_path_wired"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["real_input"] is False


def test_filter_manifest_declares_descriptors_but_no_execution_or_file_access() -> None:
    payload = _payload()
    manifest = payload["filter_manifest_summary"]
    assert manifest["fields"] >= 28
    assert manifest["declared_fields"] == manifest["fields"]
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["placeholder_only_fields"] == manifest["fields"]
    assert manifest["filter_descriptors"] == manifest["fields"]
    assert manifest["sort_descriptors"] == manifest["fields"]
    for key in (
        "query_services_enabled",
        "query_indexes_materialized",
        "filter_executions",
        "sort_executions",
        "pagination_executions",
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
        assert manifest[key] == 0


def test_filter_sort_and_pagination_cases_are_descriptor_only() -> None:
    payload = _payload()
    for key, minimum in (
        ("filter_contract_summary", 24),
        ("sorting_contract_summary", 18),
        ("pagination_contract_summary", 10),
    ):
        summary = payload[key]
        assert summary["cases"] >= minimum
        assert summary["fail_closed"] == summary["cases"]
        assert summary["metadata_only"] == summary["cases"]
        assert summary["placeholder_only"] == summary["cases"]
        assert summary["query_service_enabled"] == 0
        assert summary["query_index_materialized"] == 0
        assert summary["filter_execution_enabled"] == 0
        assert summary["sort_execution_enabled"] == 0
        assert summary["pagination_execution_enabled"] == 0
        assert summary["file_read"] == 0
        assert summary["file_opened"] == 0
        assert summary["bytes_read"] == 0
        assert summary["path_materialized"] == 0
        assert summary["image_opened"] == 0
        assert summary["pixel_decoded"] == 0
        assert summary["replay_enabled"] == 0
        assert summary["runner_hot_path_wired"] == 0


def test_privacy_boundary_blocks_unredacted_payload_paths_and_pixels() -> None:
    payload = _payload()
    privacy = payload["privacy_boundary_summary"]
    assert privacy["cases"] >= 18
    assert privacy["fail_closed"] == privacy["cases"]
    assert privacy["redacted"] == privacy["cases"]
    assert privacy["unredacted_payload_allowed"] == 0
    assert privacy["path_materialized"] == 0
    assert privacy["image_payload_attached"] == 0
    assert privacy["pixel_payload_attached"] == 0
    assert privacy["clipboard_written"] == 0
    assert privacy["network_exported"] == 0


def test_blocked_attempts_block_query_execution_replay_clipboard_network_and_hotpath() -> None:
    payload = _payload()
    blocked = payload["blocked_filter_sort_attempt_summary"]
    assert blocked["attempts"] >= 44
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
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
        assert blocked[key] == 0


def test_operator_review_exposes_metadata_but_no_enablement() -> None:
    payload = _payload()
    review = payload["operator_review"]
    assert review["safe_to_show_filter_metadata"] is True
    assert review["safe_to_show_sort_metadata"] is True
    assert review["safe_to_show_pagination_metadata"] is True
    assert review["safe_to_show_redacted_metadata"] is True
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
        assert review[key] is False


def test_top_level_safety_flags_are_false_except_declared_metadata() -> None:
    payload = _payload()
    assert payload["debug_snapshot_audit_filter_sorting_matrix_declared"] is True
    assert payload["debug_snapshot_audit_filter_sorting_metadata_safe_to_show"] is True
    for key in (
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
        "real_capture_performed",
        "real_input",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ):
        assert payload[key] is False


def test_render_and_write_reports(tmp_path: Path) -> None:
    payload = _payload()
    text = render_debug_snapshot_audit_filter_sorting_matrix(payload)
    assert "Debug Snapshot Audit Filter / Sorting Matrix" in text
    json_path, text_path = write_debug_snapshot_audit_filter_sorting_matrix(payload, tmp_path)
    assert json_path.exists()
    assert text_path.exists()
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["contract"] == DEBUG_SNAPSHOT_AUDIT_FILTER_SORTING_MATRIX_CONTRACT
