from __future__ import annotations

from automation_studio.preview_snapshot_export_guard_debug_surface_dryrun import (
    run_preview_snapshot_export_guard_debug_surface_dryrun,
    validate_preview_snapshot_export_guard_debug_surface_dryrun,
)


def _payload():
    return run_preview_snapshot_export_guard_debug_surface_dryrun(self_test=True, frames=12, seed=20260616)


def test_preview_snapshot_export_guard_payload_validates():
    payload = _payload()
    ok, errors = validate_preview_snapshot_export_guard_debug_surface_dryrun(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "preview_snapshot_export_guard_debug_surface_dryrun_verified"


def test_preview_snapshot_export_guard_prereq_and_manifest():
    payload = _payload()
    split = payload["prerequisite_framebus_capture_preview_hotpath_split_summary"]
    manifest = payload["export_manifest_summary"]
    assert split["ok"] is True
    assert split["contract_matches"] is True
    assert split["preview_pixels"] == 0
    assert split["hotpath_enabled"] == 0
    assert split["hotpath_runner_wired"] == 0
    assert split["gpu_resource_held"] is False
    assert split["real_input"] is False
    assert manifest["fields"] >= 36
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["forbidden_payload_fields"] >= 4
    assert manifest["runtime_mutations"] == 0


def test_preview_snapshot_export_guard_blocks_files_bytes_and_pixels():
    payload = _payload()
    snapshot = payload["snapshot_guard_summary"]
    assert snapshot["cases"] >= 14
    assert snapshot["fail_closed"] == snapshot["cases"]
    assert snapshot["metadata_only"] == snapshot["cases"]
    assert snapshot["snapshot_export_enabled"] == 0
    assert snapshot["snapshot_file_written"] == 0
    assert snapshot["snapshot_bytes_written"] == 0
    assert snapshot["preview_pixel_payload_attached"] == 0
    assert snapshot["debug_surface_image_payload_attached"] == 0
    assert snapshot["shared_texture_exported"] == 0
    assert snapshot["gpu_resource_held_after"] == 0
    assert snapshot["framelease_active_after"] == 0
    assert snapshot["hotpath_enabled"] == 0
    assert snapshot["runner_hot_path_wired"] == 0
    assert snapshot["real_capture_performed"] == 0
    assert snapshot["real_input"] == 0


def test_debug_surface_is_metadata_only_and_not_authoritative():
    payload = _payload()
    debug = payload["debug_surface_summary"]
    assert debug["cases"] >= 12
    assert debug["metadata_visible"] == debug["cases"]
    assert debug["fail_closed"] == debug["cases"]
    assert debug["metadata_only"] == debug["cases"]
    assert debug["debug_surface_image_payload_attached"] == 0
    assert debug["debug_surface_pixel_buffer_attached"] == 0
    assert debug["debug_surface_authoritative"] == 0
    assert debug["preview_pixel_payload_attached"] == 0
    assert debug["snapshot_file_written"] == 0
    assert debug["hotpath_enabled"] == 0
    assert debug["hotpath_runner_wired"] == 0
    assert debug["gpu_resource_held_after"] == 0
    assert debug["real_capture_performed"] == 0
    assert debug["real_input"] == 0
    assert debug["runtime_mutations"] == 0


def test_debug_surface_cannot_contaminate_runner_hotpath():
    payload = _payload()
    contamination = payload["hotpath_contamination_summary"]
    assert contamination["cases"] >= 14
    assert contamination["contamination_blocked"] == contamination["cases"]
    assert contamination["boundary_preserved"] == contamination["cases"]
    assert contamination["metadata_only"] == contamination["cases"]
    assert contamination["debug_artifact_promoted_to_runtime"] == 0
    assert contamination["debug_snapshot_token_routable_to_hotpath"] == 0
    assert contamination["preview_path_authoritative"] == 0
    assert contamination["hotpath_enabled"] == 0
    assert contamination["hotpath_runner_wired"] == 0
    assert contamination["runner_hot_path_wired"] == 0
    assert contamination["frame_payload_attached"] == 0
    assert contamination["gpu_resource_held_after"] == 0
    assert contamination["real_capture_performed"] == 0
    assert contamination["real_input"] == 0


def test_blocked_attempts_and_payload_flags_are_safe():
    payload = _payload()
    blocked = payload["blocked_snapshot_export_attempt_summary"]
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
    for key in (
        "process_started",
        "ipc_channel_open",
        "backend_enabled",
        "snapshot_export_enabled",
        "snapshot_file_written",
        "snapshot_bytes_written",
        "preview_pixel_payload_attached",
        "debug_surface_image_payload_attached",
        "debug_surface_pixel_buffer_attached",
        "shared_texture_exported",
        "native_fence_handle_open",
        "cpu_wait_performed",
        "gpu_signal_performed",
        "gpu_resource_held",
        "framelease_active",
        "debug_surface_authoritative",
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
    for key in (
        "native_capture_host_process_started",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "frame_payload_attached",
        "gpu_resource_held",
        "framelease_active",
        "preview_pixel_payload_attached",
        "preview_snapshot_export_enabled",
        "preview_snapshot_file_written",
        "preview_snapshot_bytes_written",
        "debug_surface_image_payload_attached",
        "debug_surface_pixel_buffer_attached",
        "debug_surface_authoritative",
        "debug_artifact_promoted_to_runtime",
        "debug_snapshot_token_routable_to_hotpath",
        "hotpath_enabled",
        "hotpath_runner_wired",
        "runner_hot_path_wired",
        "real_capture_performed",
        "real_input",
        "runtime_semantics_changed",
        "ready_for_live_dispatch",
    ):
        assert payload[key] is False
    review = payload["operator_review"]
    assert review["promotion_state"] == "not_promoted_preview_snapshot_export_guard_debug_surface_dryrun"
    assert review["safe_to_show_debug_metadata"] is True
    assert review["safe_to_export_snapshot_image"] is False
    assert review["safe_to_write_snapshot_file"] is False
    assert review["safe_to_route_debug_snapshot_to_hotpath"] is False
    assert review["safe_to_promote_debug_artifact_to_runtime"] is False
    assert review["safe_to_enable_real_input"] is False
