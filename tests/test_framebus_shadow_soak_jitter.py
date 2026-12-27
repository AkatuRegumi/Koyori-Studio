from __future__ import annotations

from automation_studio.framebus_shadow_soak_jitter import (
    FRAMEBUS_SHADOW_SOAK_JITTER_CONTRACT,
    FRAMEBUS_SHADOW_SOAK_JITTER_SCHEMA,
    run_framebus_shadow_soak_jitter,
    validate_framebus_shadow_soak_jitter,
)


def test_framebus_shadow_soak_jitter_self_test_validates():
    payload = run_framebus_shadow_soak_jitter(self_test=True, frames=60, seed=20260616)
    ok, errors = validate_framebus_shadow_soak_jitter(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMEBUS_SHADOW_SOAK_JITTER_SCHEMA
    assert payload["contract"] == FRAMEBUS_SHADOW_SOAK_JITTER_CONTRACT
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framebus_shadow_soak_jitter_verified"


def test_framebus_shadow_soak_jitter_reports_age_jitter_and_cache():
    payload = run_framebus_shadow_soak_jitter(self_test=True, frames=60, seed=20260616)
    age = payload["frame_age_stats"]
    jitter = payload["jitter_stats"]
    cache = payload["cache_stats"]
    assert age["frame_age_ms_min"] >= 0.0
    assert age["frame_age_ms_p95"] < payload["max_age_ms"] * 0.80
    assert age["frame_age_ms_max"] >= age["frame_age_ms_p95"]
    assert jitter["jitter_ms_p95"] >= 0.0
    assert jitter["jitter_ms_max"] >= jitter["jitter_ms_p95"]
    assert cache["rgb_cache_hits"] > 0
    assert cache["transform_cache_hits"] > 0
    assert cache["rgb_cache_hit_ratio"] > 0.0
    assert cache["transform_cache_hit_ratio"] > 0.0


def test_framebus_shadow_soak_jitter_keeps_parity_and_fallback_clean():
    payload = run_framebus_shadow_soak_jitter(self_test=True, frames=60, seed=20260616)
    parity = payload["parity_stats"]
    fallback = payload["fallback_stats"]
    blocked = payload["blocked_toggle_stats"]
    savings = payload["savings_stats"]
    assert parity["parity_mismatches"] == 0
    assert parity["matrix_failed"] == 0
    assert fallback["fallback_legacy_requests"] == 0
    assert fallback["expired_frame_rejections"] >= 1
    assert fallback["backend_generation_mismatch_rejections"] >= 1
    assert fallback["coordinate_space_mismatch_rejections"] >= 1
    assert blocked["blocked_toggle_attempts"] == 3
    assert blocked["blocked_toggle_failures"] == 0
    assert savings["capture_calls_avoided"] > 0
    assert savings["rgb_conversions_avoided"] > 0
    assert savings["transforms_avoided"] > 0


def test_framebus_shadow_soak_jitter_never_enables_runtime_paths():
    payload = run_framebus_shadow_soak_jitter(self_test=True, frames=12, seed=20260616)
    for flag in [
        "real_capture_allowed",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "game_window_required",
        "live_pilot_auto_enabled",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        assert payload[flag] is False
