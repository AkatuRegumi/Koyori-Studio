from __future__ import annotations

import json
from pathlib import Path

from automation_studio.debug_snapshot_audit_trail_query_viewer_contract_skeleton import (
    DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_CONTRACT,
    DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_SCHEMA,
    render_debug_snapshot_audit_trail_query_viewer_contract_skeleton,
    run_debug_snapshot_audit_trail_query_viewer_contract_skeleton,
    validate_debug_snapshot_audit_trail_query_viewer_contract_skeleton,
    write_debug_snapshot_audit_trail_query_viewer_contract_skeleton,
)


def _payload() -> dict:
    payload = run_debug_snapshot_audit_trail_query_viewer_contract_skeleton(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_debug_snapshot_audit_trail_query_viewer_contract_skeleton(payload)
    assert ok, errors
    return payload


def test_schema_contract_and_gates() -> None:
    payload = _payload()
    assert payload["schema_version"] == DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_SCHEMA
    assert payload["contract"] == DEBUG_SNAPSHOT_AUDIT_TRAIL_QUERY_VIEWER_CONTRACT_SKELETON_CONTRACT
    assert payload["ok"] is True
    assert payload["terminal_reason"] == "debug_snapshot_audit_trail_query_viewer_contract_skeleton_verified"
    assert payload["passed_gates"] == payload["gates"]
    assert payload["gates"] >= 45


def test_prerequisite_receipt_audit_dryrun_is_clean() -> None:
    payload = _payload()
    prereq = payload["prerequisite_receipt_audit_summary"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["receipt_created"] == 0
    assert prereq["receipt_file_written"] == 0
    assert prereq["audit_event_appended"] == 0
    assert prereq["audit_file_written"] == 0
    assert prereq["audit_query_enabled"] == 0
    assert prereq["audit_replay_enabled"] == 0
    assert prereq["hotpath_enabled"] is False
    assert prereq["gpu_resource_held"] is False
    assert prereq["real_capture_performed"] is False
    assert prereq["real_input"] is False


def test_query_viewer_manifest_is_metadata_only() -> None:
    payload = _payload()
    manifest = payload["query_viewer_manifest_summary"]
    assert manifest["fields"] >= 60
    assert manifest["declared_fields"] == manifest["fields"]
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["dryrun_only_fields"] == manifest["fields"]
    assert manifest["report_only_fields"] == manifest["fields"]
    for key in (
        "file_reads",
        "file_writes",
        "bytes_reads",
        "bytes_writes",
        "paths_materialized",
        "images_opened",
        "pixels_decoded",
        "clipboard_writes",
        "network_exports",
        "unredacted_payloads",
        "shared_texture_exports",
        "gpu_resources",
        "frameleases",
        "replay_enabled",
        "runner_hotpath_wires",
        "runtime_mutations",
    ):
        assert manifest[key] == 0


def test_query_contract_blocks_file_read_index_replay_and_hotpath() -> None:
    payload = _payload()
    query = payload["query_contract_summary"]
    assert query["cases"] >= 20
    assert query["fail_closed"] == query["cases"]
    assert query["metadata_only"] == query["cases"]
    assert query["metadata_visible"] == query["cases"]
    assert query["redacted"] == query["cases"]
    assert query["file_read"] == 0
    assert query["file_opened"] == 0
    assert query["bytes_read"] == 0
    assert query["query_index_materialized"] == 0
    assert query["path_materialized"] == 0
    assert query["replay_enabled"] == 0
    assert query["runner_hot_path_wired"] == 0


def test_viewer_contract_blocks_real_image_pixels_clipboard_network_and_hotpath() -> None:
    payload = _payload()
    viewer = payload["viewer_contract_summary"]
    assert viewer["cases"] >= 20
    assert viewer["fail_closed"] == viewer["cases"]
    assert viewer["metadata_only"] == viewer["cases"]
    assert viewer["metadata_visible"] == viewer["cases"]
    assert viewer["redacted"] == viewer["cases"]
    assert viewer["file_read"] == 0
    assert viewer["file_opened"] == 0
    assert viewer["image_opened"] == 0
    assert viewer["pixel_decoded"] == 0
    assert viewer["clipboard_written"] == 0
    assert viewer["network_exported"] == 0
    assert viewer["replay_enabled"] == 0
    assert viewer["runner_hot_path_wired"] == 0
    assert viewer["runtime_mutations"] == 0


def test_privacy_redaction_blocks_unredacted_payloads_and_paths() -> None:
    payload = _payload()
    redaction = payload["privacy_redaction_summary"]
    assert redaction["cases"] >= 14
    assert redaction["fail_closed"] == redaction["cases"]
    assert redaction["metadata_only"] == redaction["cases"]
    assert redaction["redacted"] == redaction["cases"]
    assert redaction["unredacted_payload_allowed"] == 0
    assert redaction["path_materialized"] == 0
    assert redaction["image_payload_attached"] == 0
    assert redaction["pixel_payload_attached"] == 0


def test_blocked_query_viewer_attempts_block_sensitive_routes() -> None:
    payload = _payload()
    blocked = payload["blocked_query_viewer_attempt_summary"]
    assert blocked["attempts"] >= 39
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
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
        "runner_hot_path_wired",
        "detection_bus_published",
        "scene_state_updated",
        "real_capture_performed",
        "live_dispatch_enabled",
        "real_input",
        "runtime_mutated",
    ):
        assert blocked[key] == 0


def test_operator_review_is_redacted_metadata_only() -> None:
    payload = _payload()
    review = payload["operator_review"]
    assert review["safe_to_show_query_metadata"] is True
    assert review["safe_to_show_viewer_metadata"] is True
    assert review["safe_to_show_redacted_metadata"] is True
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
        assert review[key] is False


def test_top_level_safety_flags_are_all_false() -> None:
    payload = _payload()
    for key in (
        "native_capture_host_process_started",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "frame_payload_attached",
        "gpu_resource_held",
        "framelease_active",
        "debug_snapshot_audit_query_enabled",
        "debug_snapshot_audit_query_file_read",
        "debug_snapshot_audit_query_index_materialized",
        "debug_snapshot_audit_viewer_enabled",
        "debug_snapshot_audit_viewer_file_opened",
        "debug_snapshot_audit_viewer_image_opened",
        "debug_snapshot_audit_viewer_pixel_decoded",
        "debug_snapshot_audit_viewer_clipboard_written",
        "debug_snapshot_audit_viewer_network_exported",
        "debug_snapshot_audit_viewer_replay_enabled",
        "debug_snapshot_audit_viewer_hotpath_wired",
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
    text = render_debug_snapshot_audit_trail_query_viewer_contract_skeleton(payload)
    assert "Debug Snapshot Audit Trail Query / Viewer Contract Skeleton" in text
    assert "Query contract:" in text
    assert "Viewer contract:" in text
    assert "Privacy redaction:" in text
    json_path, text_path = write_debug_snapshot_audit_trail_query_viewer_contract_skeleton(payload, tmp_path)
    assert json_path.exists()
    assert text_path.exists()
    reloaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert reloaded["ok"] is True
    assert reloaded["terminal_reason"] == "debug_snapshot_audit_trail_query_viewer_contract_skeleton_verified"
