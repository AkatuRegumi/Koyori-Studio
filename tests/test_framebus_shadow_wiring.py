from automation_studio.framebus_shadow_wiring import (
    FRAMEBUS_SHADOW_WIRING_CONTRACT,
    FRAMEBUS_SHADOW_WIRING_SCHEMA,
    default_shadow_consumers,
    run_framebus_shadow_wiring,
    validate_framebus_shadow_wiring,
)


def test_framebus_shadow_wiring_contract_and_savings():
    payload = run_framebus_shadow_wiring(self_test=True, frames=5)
    ok, errors = validate_framebus_shadow_wiring(payload)
    assert ok, errors
    assert payload["schema_version"] == FRAMEBUS_SHADOW_WIRING_SCHEMA
    assert payload["contract"] == FRAMEBUS_SHADOW_WIRING_CONTRACT
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    savings = payload["savings"]
    assert savings["baseline_capture_calls"] == 15
    assert savings["shared_capture_calls"] == 5
    assert savings["avoided_capture_calls"] == 10
    assert savings["shared_rgb_conversions"] == 5
    assert savings["avoided_rgb_conversions"] == 10


def test_shadow_consumers_are_template_ocr_yolo_and_share_frames():
    payload = run_framebus_shadow_wiring(self_test=True, frames=4)
    consumers = payload["consumers"]
    assert {item["kind"] for item in consumers} == {"template", "ocr", "yolo"}
    assert len(default_shadow_consumers()) == 3
    assert all(tick["all_consumed_same_frame"] for tick in payload["per_tick"])
    assert all(len(tick["consumers"]) == 3 for tick in payload["per_tick"])
    assert sorted(int(key) for key in payload["frame_groups"].keys()) == [1, 2, 3, 4]


def test_shadow_wiring_safety_flags_stay_disabled():
    payload = run_framebus_shadow_wiring(self_test=True, frames=3)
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
