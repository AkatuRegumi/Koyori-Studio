from __future__ import annotations

import json
from pathlib import Path

from automation_studio.debug_snapshot_failure_bundle_contract import (
    DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT,
    DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_SCHEMA,
    render_debug_snapshot_failure_bundle_contract,
    run_debug_snapshot_failure_bundle_contract,
    validate_debug_snapshot_failure_bundle_contract,
    write_debug_snapshot_failure_bundle_contract,
)


def _payload() -> dict:
    payload = run_debug_snapshot_failure_bundle_contract(self_test=True, frames=12, seed=20260616)
    ok, errors = validate_debug_snapshot_failure_bundle_contract(payload)
    assert ok, errors
    return payload


def test_failure_bundle_contract_validates_and_renders(tmp_path: Path) -> None:
    payload = _payload()
    assert payload["schema_version"] == DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT_SCHEMA
    assert payload["contract"] == DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "debug_snapshot_failure_bundle_contract_verified"
    rendered = render_debug_snapshot_failure_bundle_contract(payload)
    assert "Debug Snapshot Failure Bundle Contract" in rendered
    assert "Bundle manifest" in rendered
    json_path, text_path = write_debug_snapshot_failure_bundle_contract(payload, tmp_path)
    assert json.loads(json_path.read_text(encoding="utf-8"))["contract"] == DEBUG_SNAPSHOT_FAILURE_BUNDLE_CONTRACT
    assert "Failure bundle flags" in text_path.read_text(encoding="utf-8")


def test_prerequisite_filter_sorting_stays_metadata_only() -> None:
    payload = _payload()
    prereq = payload["prerequisite_filter_sorting_summary"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["manifest_metadata_only"] == prereq["manifest_fields"]
    assert prereq["filter_fail_closed"] == prereq["filter_cases"]
    assert prereq["sorting_fail_closed"] == prereq["sorting_cases"]
    for key in (
        "query_enabled",
        "file_read",
        "image_opened",
        "pixel_decoded",
        "replay_enabled",
        "hotpath_enabled",
        "runner_hot_path_wired",
        "gpu_resource_held",
        "real_capture_performed",
        "real_input",
    ):
        assert prereq[key] is False


def test_failure_bundle_manifest_is_metadata_only_and_no_bundle_created() -> None:
    payload = _payload()
    manifest = payload["failure_bundle_manifest_summary"]
    assert manifest["fields"] >= 40
    assert manifest["declared_fields"] == manifest["fields"]
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["placeholder_only_fields"] == manifest["fields"]
    for key in (
        "query_services_enabled",
        "query_indexes_materialized",
        "bundle_created",
        "bundle_files_written",
        "bundle_archives_written",
        "manifests_written",
        "file_reads",
        "file_opens",
        "bytes_read",
        "bytes_written",
        "paths_materialized",
        "images_opened",
        "pixels_decoded",
        "replays_enabled",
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


def test_bundle_components_and_references_are_fail_closed() -> None:
    payload = _payload()
    for key, minimum in (
        ("bundle_component_contract_summary", 22),
        ("bundle_reference_contract_summary", 20),
    ):
        summary = payload[key]
        assert summary["cases"] >= minimum
        assert summary["fail_closed"] == summary["cases"]
        assert summary["metadata_only"] == summary["cases"]
        assert summary["placeholder_only"] == summary["cases"]
        assert summary["redacted"] == summary["cases"]
        for flag in (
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
            assert summary[flag] == 0


def test_privacy_boundary_blocks_paths_payloads_and_texture_handles() -> None:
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
    assert privacy["shared_texture_exported"] == 0


def test_blocked_attempts_block_bundle_creation_file_io_replay_and_hotpath() -> None:
    payload = _payload()
    blocked = payload["blocked_failure_bundle_attempt_summary"]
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
        "runtime_mutations",
    ):
        assert blocked[key] == 0


def test_operator_review_exposes_only_metadata() -> None:
    payload = _payload()
    review = payload["operator_review"]
    assert review["safe_to_show_bundle_manifest_metadata"] is True
    assert review["safe_to_show_failure_context_metadata"] is True
    assert review["safe_to_show_reference_metadata"] is True
    assert review["safe_to_show_redacted_metadata"] is True
    for key in (
        "safe_to_create_failure_bundle",
        "safe_to_write_failure_bundle_file",
        "safe_to_write_failure_bundle_archive",
        "safe_to_read_receipt_file",
        "safe_to_read_audit_file",
        "safe_to_read_snapshot_file",
        "safe_to_open_real_image",
        "safe_to_decode_pixels",
        "safe_to_materialize_path",
        "safe_to_compute_hash_from_real_bytes",
        "safe_to_attach_image_payload",
        "safe_to_attach_pixel_payload",
        "safe_to_attach_unredacted_payload",
        "safe_to_enable_query_service",
        "safe_to_materialize_query_index",
        "safe_to_enable_replay",
        "safe_to_write_clipboard",
        "safe_to_export_network",
        "safe_to_route_bundle_to_hotpath",
        "safe_to_publish_detection_bus",
        "safe_to_update_scene_state",
        "safe_to_promote_bundle_to_runtime",
        "safe_to_wire_runner_hotpath",
        "safe_to_claim_gpu_resource",
        "safe_to_enable_real_capture",
        "safe_to_enable_live_dispatch",
        "safe_to_enable_real_input",
    ):
        assert review[key] is False


def test_top_level_safety_flags_stay_false() -> None:
    payload = _payload()
    assert payload["debug_snapshot_failure_bundle_contract_declared"] is True
    assert payload["debug_snapshot_failure_bundle_metadata_safe_to_show"] is True
    assert payload["debug_snapshot_failure_bundle_manifest_metadata_only"] is True
    for key in (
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
        "frame_payload_attached",
        "gpu_resource_held",
        "framelease_active",
        "hotpath_enabled",
        "runner_hot_path_wired",
        "real_capture_performed",
        "real_input",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ):
        assert payload[key] is False


def test_report_does_not_contain_payload_paths_or_ui_objects() -> None:
    payload = _payload()
    text = json.dumps(payload, sort_keys=True)
    for token in (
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
    ):
        assert token not in text
