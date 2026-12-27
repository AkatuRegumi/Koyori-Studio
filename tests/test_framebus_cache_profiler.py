from automation_studio.framebus_cache_profiler import (
    FRAMEBUS_CACHE_PROFILER_CONTRACT,
    FRAMEBUS_CACHE_PROFILER_SCHEMA,
    default_cache_profiler_consumers,
    run_framebus_cache_profiler,
    validate_framebus_cache_profiler,
)


def test_framebus_cache_profiler_contract_savings_and_cache_hits():
    payload = run_framebus_cache_profiler(self_test=True, frames=5)
    ok, errors = validate_framebus_cache_profiler(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMEBUS_CACHE_PROFILER_SCHEMA
    assert payload["contract"] == FRAMEBUS_CACHE_PROFILER_CONTRACT
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    savings = payload["savings"]
    assert savings["consumer_count"] == 5
    assert savings["unique_transform_count"] == 3
    assert savings["baseline_capture_calls"] == 25
    assert savings["shared_capture_calls"] == 5
    assert savings["avoided_capture_calls"] == 20
    assert savings["shared_rgb_conversions"] == 5
    assert savings["avoided_rgb_conversions"] == 20
    assert savings["shared_transform_calls"] == 15
    assert savings["avoided_transform_calls"] == 10
    stats = payload["adapter_stats"]
    assert stats["rgb_cache_hits"] == 20
    assert stats["rgb_cache_misses"] == 5
    assert stats["transform_cache_hits"] == 10
    assert stats["transform_cache_misses"] == 15
    assert stats["rgb_cache_hit_ratio"] > 0.0
    assert stats["transform_cache_hit_ratio"] > 0.0


def test_cache_profiler_consumers_are_template_ocr_yolo_with_duplicates():
    consumers = default_cache_profiler_consumers()
    assert {item.kind for item in consumers} == {"template", "ocr", "yolo"}
    assert len(consumers) == 5
    unique_transform_keys = {item.transform_key_without_frame for item in consumers}
    assert len(unique_transform_keys) == 3
    payload = run_framebus_cache_profiler(self_test=True, frames=4)
    assert all(tick["all_consumed_same_frame"] for tick in payload["per_tick"])
    assert all(tick["consumer_count"] == 5 for tick in payload["per_tick"])
    assert sorted(int(key) for key in payload["frame_groups"].keys()) == [1, 2, 3, 4]


def test_cache_profiler_safety_flags_stay_disabled_and_validation_rejects_live_dispatch():
    payload = run_framebus_cache_profiler(self_test=True, frames=3)
    for key in (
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
    ):
        assert payload[key] is False
    assert payload["preview_holds_hot_payload"] is False
    bad = dict(payload)
    bad["ready_for_live_dispatch"] = True
    ok, errors = validate_framebus_cache_profiler(bad)
    assert not ok
    assert "ready_for_live_dispatch_must_remain_false" in errors
