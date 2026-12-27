from __future__ import annotations

from automation_studio.framelease_expiry_devicelost_drill import (
    run_framelease_expiry_devicelost_drill,
    validate_framelease_expiry_devicelost_drill,
)


def _payload():
    return run_framelease_expiry_devicelost_drill(self_test=True, frames=12, seed=20260616)


def test_framelease_expiry_devicelost_payload_validates():
    payload = _payload()
    ok, errors = validate_framelease_expiry_devicelost_drill(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framelease_expiry_devicelost_drill_verified"


def test_framelease_expiry_devicelost_prerequisite_and_drills_fail_closed():
    payload = _payload()
    prereq = payload["prerequisite_framelease_contract_skeleton_summary"]
    assert prereq["ok"] is True
    assert prereq["contract_matches"] is True
    expiry = payload["expiry_drill_summary"]
    device = payload["devicelost_drill_summary"]
    assert expiry["cases"] >= 16
    assert expiry["fail_closed"] == expiry["cases"]
    assert expiry["release_recorded"] == expiry["cases"]
    assert expiry["drop_frame"] == expiry["cases"]
    assert device["cases"] >= 16
    assert device["fail_closed"] == device["cases"]
    assert device["legacy_route_preserved"] == device["cases"]
    assert device["device_generation_invalidated"] >= 4


def test_framelease_expiry_devicelost_cleanup_generation_and_blocked_attempts():
    payload = _payload()
    cleanup = payload["cleanup_drill_summary"]
    generation = payload["generation_invalidation_summary"]
    blocked = payload["blocked_expiry_devicelost_attempt_summary"]
    assert cleanup["performed"] == cleanup["cases"]
    assert cleanup["idempotent"] == cleanup["cases"]
    assert generation["invalidated"] == generation["cases"]
    assert generation["candidate_route_promoted"] == 0
    assert blocked["blocked"] == blocked["attempts"]
    assert blocked["process_started"] == 0
    assert blocked["ipc_channel_open"] == 0
    assert blocked["backend_enabled"] == 0
    assert blocked["gpu_resource_held"] == 0
    assert blocked["real_capture_performed"] == 0


def test_framelease_expiry_devicelost_safety_flags_remain_false():
    payload = _payload()
    for key in (
        "native_capture_host_process_started",
        "ipc_channel_open",
        "wgc_backend_enabled",
        "dxgi_backend_enabled",
        "frame_payload_attached",
        "gpu_resource_held",
        "framelease_active",
        "expiry_timer_live",
        "device_lost_watchdog_live",
        "real_capture_performed",
        "real_input",
        "runtime_semantics_changed",
        "ready_for_live_dispatch",
    ):
        assert payload[key] is False
    review = payload["operator_review"]
    assert review["promotion_state"] == "not_promoted_framelease_expiry_devicelost_drill"
    assert review["contract_is_real_gpu_resource_readiness"] is False
    assert review["safe_to_hold_gpu_resource"] is False
    assert review["safe_to_enable_real_capture"] is False
