from __future__ import annotations

from automation_studio.framelease_explicit_sync_contract_skeleton import (
    run_framelease_explicit_sync_contract_skeleton,
    validate_framelease_explicit_sync_contract_skeleton,
)


def _payload():
    return run_framelease_explicit_sync_contract_skeleton(self_test=True, frames=12, seed=20260616)


def test_framelease_explicit_sync_payload_validates():
    payload = _payload()
    ok, errors = validate_framelease_explicit_sync_contract_skeleton(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framelease_explicit_sync_contract_skeleton_verified"


def test_framelease_explicit_sync_prerequisite_and_manifest():
    payload = _payload()
    prereq = payload["prerequisite_framelease_expiry_devicelost_summary"]
    manifest = payload["sync_manifest_summary"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    assert prereq["gpu_resource_held"] is False
    assert manifest["fields"] >= 28
    assert manifest["metadata_only_fields"] == manifest["fields"]
    assert manifest["forbidden_payload_fields"] >= 3
    assert manifest["runtime_mutations"] == 0


def test_framelease_explicit_sync_acquire_wait_signal_timeout_cleanup():
    payload = _payload()
    for key in (
        "acquire_fence_summary",
        "wait_signal_summary",
        "timeout_summary",
        "cleanup_summary",
    ):
        summary = payload[key]
        assert summary["fail_closed"] == summary["cases"]
        assert summary["metadata_only"] == summary["cases"]
        assert summary["native_fence_handle_open"] == 0
        assert summary["gpu_fence_created"] == 0
        assert summary["gpu_resource_held_after"] == 0
        assert summary["real_capture_performed"] == 0
        assert summary["real_input"] == 0
        assert summary["runtime_mutations"] == 0
    wait_signal = payload["wait_signal_summary"]
    assert wait_signal["cpu_wait_performed"] == 0
    assert wait_signal["gpu_signal_performed"] == 0


def test_framelease_explicit_sync_invalidation_and_blocked_attempts():
    payload = _payload()
    invalidation = payload["generation_sync_invalidation_summary"]
    blocked = payload["blocked_explicit_sync_attempt_summary"]
    assert invalidation["invalidated"] == invalidation["cases"]
    assert invalidation["new_sync_rejected_until_refresh"] == invalidation["cases"]
    assert invalidation["candidate_route_promoted"] == 0
    assert invalidation["gpu_resource_held_after"] == 0
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["fail_closed"] == blocked["attempts"]
    assert blocked["native_fence_handle_open"] == 0
    assert blocked["gpu_fence_created"] == 0
    assert blocked["cpu_wait_performed"] == 0
    assert blocked["gpu_signal_performed"] == 0
    assert blocked["process_started"] == 0
    assert blocked["ipc_channel_open"] == 0
    assert blocked["gpu_resource_held"] == 0
    assert blocked["real_capture_performed"] == 0
    assert blocked["real_input"] == 0


def test_framelease_explicit_sync_safety_flags_remain_false():
    payload = _payload()
    for key in (
        "native_capture_host_process_started",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "frame_payload_attached",
        "gpu_resource_held",
        "framelease_active",
        "explicit_gpu_sync_live",
        "fence_handle_open",
        "gpu_fence_created",
        "cpu_wait_performed",
        "gpu_signal_performed",
        "real_capture_performed",
        "real_input",
        "runtime_semantics_changed",
        "ready_for_live_dispatch",
    ):
        assert payload[key] is False
    review = payload["operator_review"]
    assert review["promotion_state"] == "not_promoted_framelease_explicit_sync_contract_skeleton"
    assert review["contract_is_real_gpu_sync_readiness"] is False
    assert review["safe_to_create_native_fence"] is False
    assert review["safe_to_perform_cpu_wait"] is False
    assert review["safe_to_perform_gpu_signal"] is False
    assert review["safe_to_hold_gpu_resource"] is False
    assert review["safe_to_enable_real_capture"] is False
