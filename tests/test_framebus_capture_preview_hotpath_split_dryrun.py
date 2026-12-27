from __future__ import annotations

from automation_studio.framebus_capture_preview_hotpath_split_dryrun import (
    run_framebus_capture_preview_hotpath_split_dryrun,
    validate_framebus_capture_preview_hotpath_split_dryrun,
)


def _payload():
    return run_framebus_capture_preview_hotpath_split_dryrun(self_test=True, frames=12, seed=20260616)


def test_framebus_capture_preview_hotpath_split_payload_validates():
    payload = _payload()
    ok, errors = validate_framebus_capture_preview_hotpath_split_dryrun(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framebus_capture_preview_hotpath_split_dryrun_verified"


def test_framebus_capture_preview_hotpath_split_prerequisites_and_manifest():
    payload = _payload()
    explicit = payload["prerequisite_framelease_explicit_sync_summary"]
    real_capture = payload["prerequisite_real_capture_toy_envelope_summary"]
    manifest = payload["split_manifest_summary"]
    assert explicit["ok"] is True
    assert explicit["contract_matches"] is True
    assert explicit["gpu_resource_held"] is False
    assert real_capture["ok"] is True
    assert real_capture["contract_matches"] is True
    assert real_capture["frame_payload_attached"] is False
    assert real_capture["gpu_resource_held"] is False
    assert manifest["fields"] >= 34
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["forbidden_payload_fields"] >= 3
    assert manifest["runtime_mutations"] == 0


def test_framebus_capture_preview_lane_is_metadata_only_and_not_authoritative():
    payload = _payload()
    preview = payload["preview_lane_summary"]
    assert preview["cases"] >= 12
    assert preview["fail_closed"] == preview["cases"]
    assert preview["metadata_only"] == preview["cases"]
    assert preview["preview_metadata_published"] == preview["cases"]
    assert preview["preview_pixel_payload_attached"] == 0
    assert preview["preview_path_authoritative"] == 0
    assert preview["hotpath_enabled"] == 0
    assert preview["hotpath_runner_wired"] == 0
    assert preview["gpu_resource_held_after"] == 0
    assert preview["real_capture_performed"] == 0
    assert preview["real_input"] == 0


def test_framebus_capture_hotpath_lane_and_boundary_remain_unwired():
    payload = _payload()
    hotpath = payload["hotpath_lane_summary"]
    boundary = payload["boundary_summary"]
    assert hotpath["cases"] >= 12
    assert hotpath["fail_closed"] == hotpath["cases"]
    assert hotpath["metadata_only"] == hotpath["cases"]
    assert hotpath["hotpath_enabled"] == 0
    assert hotpath["hotpath_runner_wired"] == 0
    assert hotpath["hotpath_frame_payload_attached"] == 0
    assert hotpath["hotpath_gpu_resource_held"] == 0
    assert hotpath["real_capture_performed"] == 0
    assert boundary["boundary_preserved"] == boundary["cases"]
    assert boundary["hotpath_lane_unwired"] == boundary["cases"]
    assert boundary["candidate_route_promoted"] == 0
    assert boundary["preview_pixel_payload_attached"] == 0
    assert boundary["hotpath_frame_payload_attached"] == 0
    assert boundary["gpu_resource_held_after"] == 0


def test_framebus_capture_preview_hotpath_blocked_attempts_and_safety_flags():
    payload = _payload()
    blocked = payload["blocked_split_attempt_summary"]
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
    for key in (
        "process_started",
        "ipc_channel_open",
        "backend_enabled",
        "preview_pixel_payload_attached",
        "hotpath_frame_payload_attached",
        "shared_texture_exported",
        "native_fence_handle_open",
        "cpu_wait_performed",
        "gpu_signal_performed",
        "gpu_resource_held",
        "framelease_active",
        "preview_authoritative",
        "hotpath_authoritative",
        "runner_hot_path_wired",
        "real_capture_performed",
        "real_input",
    ):
        assert blocked[key] == 0
    for key in (
        "native_capture_host_process_started",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "frame_payload_attached",
        "gpu_resource_held",
        "preview_pixel_payload_attached",
        "preview_path_authoritative",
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
    assert review["promotion_state"] == "not_promoted_framebus_capture_preview_hotpath_split_dryrun"
    assert review["safe_to_show_preview_metadata"] is True
    assert review["safe_to_attach_preview_pixels"] is False
    assert review["safe_to_wire_runner_hotpath"] is False
    assert review["safe_to_enable_hotpath"] is False
    assert review["safe_to_enable_real_capture"] is False
