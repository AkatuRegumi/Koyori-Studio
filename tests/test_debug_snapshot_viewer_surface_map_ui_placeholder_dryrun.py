from __future__ import annotations

import json
from pathlib import Path

from automation_studio.debug_snapshot_viewer_surface_map_ui_placeholder_dryrun import (
    DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_CONTRACT,
    DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_SCHEMA,
    render_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun,
    run_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun,
    validate_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun,
    write_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun,
)


def _payload() -> dict:
    payload = run_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(payload)
    assert ok, errors
    return payload


def test_schema_contract_and_gates() -> None:
    payload = _payload()
    assert payload["schema_version"] == DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_SCHEMA
    assert payload["contract"] == DEBUG_SNAPSHOT_VIEWER_SURFACE_MAP_UI_PLACEHOLDER_DRYRUN_CONTRACT
    assert payload["ok"] is True
    assert payload["terminal_reason"] == "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun_verified"
    assert payload["passed_gates"] == payload["gates"]
    assert payload["gates"] >= 50


def test_prerequisite_query_viewer_contract_is_clean() -> None:
    payload = _payload()
    prereq = payload["prerequisite_query_viewer_summary"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["query_file_read"] == 0
    assert prereq["query_index_materialized"] == 0
    assert prereq["viewer_file_opened"] == 0
    assert prereq["viewer_image_opened"] == 0
    assert prereq["viewer_pixel_decoded"] == 0
    assert prereq["viewer_replay_enabled"] == 0
    assert prereq["hotpath_enabled"] is False
    assert prereq["gpu_resource_held"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["real_input"] is False


def test_surface_manifest_is_metadata_placeholder_only() -> None:
    payload = _payload()
    manifest = payload["surface_manifest_summary"]
    assert manifest["fields"] >= 50
    assert manifest["declared_fields"] == manifest["fields"]
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["placeholder_only_fields"] == manifest["fields"]
    assert manifest["surface_map_entries"] == manifest["fields"]
    assert manifest["ui_placeholders"] == manifest["fields"]
    for key in (
        "real_ui_created",
        "widgets_instantiated",
        "qt_widgets_created",
        "qimages_created",
        "qpixmaps_created",
        "file_dialogs_opened",
        "file_reads",
        "bytes_reads",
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
        assert manifest[key] == 0


def test_placeholder_zones_do_not_create_real_ui_or_read_images() -> None:
    payload = _payload()
    zones = payload["placeholder_zone_summary"]
    assert zones["cases"] >= 20
    assert zones["placeholder_only"] == zones["cases"]
    assert zones["metadata_visible"] == zones["cases"]
    assert zones["redacted"] == zones["cases"]
    assert zones["real_ui_created"] == 0
    assert zones["widget_instantiated"] == 0
    assert zones["qimage_created"] == 0
    assert zones["qpixmap_created"] == 0
    assert zones["file_read"] == 0
    assert zones["image_opened"] == 0
    assert zones["pixel_decoded"] == 0


def test_interaction_guards_block_query_replay_clipboard_network_and_hotpath() -> None:
    payload = _payload()
    interactions = payload["interaction_guard_summary"]
    assert interactions["cases"] >= 27
    assert interactions["blocked"] == interactions["cases"]
    assert interactions["fail_closed"] == interactions["cases"]
    assert interactions["query_service_enabled"] == 0
    assert interactions["query_index_materialized"] == 0
    assert interactions["replay_enabled"] == 0
    assert interactions["clipboard_written"] == 0
    assert interactions["network_exported"] == 0
    assert interactions["detection_bus_published"] == 0
    assert interactions["scene_state_updated"] == 0
    assert interactions["runner_hot_path_wired"] == 0


def test_privacy_boundary_blocks_payloads_and_paths() -> None:
    payload = _payload()
    privacy = payload["privacy_boundary_summary"]
    assert privacy["cases"] >= 16
    assert privacy["fail_closed"] == privacy["cases"]
    assert privacy["metadata_only"] == privacy["cases"]
    assert privacy["redacted"] == privacy["cases"]
    assert privacy["unredacted_payload_allowed"] == 0
    assert privacy["path_materialized"] == 0
    assert privacy["image_payload_attached"] == 0
    assert privacy["pixel_payload_attached"] == 0


def test_blocked_surface_attempts_block_real_ui_file_image_and_runtime_routes() -> None:
    payload = _payload()
    blocked = payload["blocked_surface_attempt_summary"]
    assert blocked["attempts"] >= 46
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
        "runner_hot_path_wired",
        "detection_bus_published",
        "scene_state_updated",
        "real_capture_performed",
        "live_dispatch_enabled",
        "real_input",
        "runtime_mutated",
    ):
        assert blocked[key] == 0


def test_operator_review_is_placeholder_metadata_only() -> None:
    payload = _payload()
    review = payload["operator_review"]
    assert review["safe_to_show_surface_map_placeholder"] is True
    assert review["safe_to_show_ui_placeholder_metadata"] is True
    assert review["safe_to_show_redacted_metadata"] is True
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
        "safe_to_enable_query_service",
        "safe_to_enable_real_viewer",
        "safe_to_enable_replay",
        "safe_to_write_clipboard",
        "safe_to_export_network",
        "safe_to_route_surface_to_hotpath",
        "safe_to_publish_detection_bus",
        "safe_to_update_scene_state",
        "safe_to_wire_runner_hotpath",
        "safe_to_claim_gpu_resource",
        "safe_to_enable_real_capture",
        "safe_to_enable_live_dispatch",
        "safe_to_enable_real_input",
    ):
        assert review[key] is False


def test_top_level_safety_flags_are_all_false_except_placeholder_declared() -> None:
    payload = _payload()
    assert payload["debug_snapshot_viewer_surface_map_ui_placeholder_declared"] is True
    assert payload["debug_snapshot_viewer_surface_map_metadata_safe_to_show"] is True
    for key in (
        "native_capture_host_process_started",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "frame_payload_attached",
        "gpu_resource_held",
        "framelease_active",
        "debug_snapshot_viewer_surface_map_real_ui_created",
        "debug_snapshot_viewer_surface_map_widget_instantiated",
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
        "hotpath_enabled",
        "runner_hot_path_wired",
        "real_capture_performed",
        "real_input",
        "runtime_semantics_changed",
        "ready_for_live_dispatch",
    ):
        assert payload[key] is False


def test_render_and_write_outputs_are_report_only(tmp_path: Path) -> None:
    payload = _payload()
    text = render_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(payload)
    assert "Debug Snapshot Viewer Surface Map / UI Placeholder Dry-run" in text
    assert "Surface manifest:" in text
    assert "Placeholder zones:" in text
    assert "Interaction guards:" in text
    json_path, text_path = write_debug_snapshot_viewer_surface_map_ui_placeholder_dryrun(payload, tmp_path)
    assert json_path.exists()
    assert text_path.exists()
    reloaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert reloaded["ok"] is True
    assert reloaded["terminal_reason"] == "debug_snapshot_viewer_surface_map_ui_placeholder_dryrun_verified"
