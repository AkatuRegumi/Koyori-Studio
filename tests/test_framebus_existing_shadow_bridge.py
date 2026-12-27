from automation_studio.framebus_existing_shadow_bridge import (
    run_framebus_existing_shadow_bridge,
    validate_framebus_existing_shadow_bridge,
    render_framebus_existing_shadow_bridge,
    write_framebus_existing_shadow_bridge,
)


def test_existing_shadow_bridge_self_test_contract(tmp_path):
    payload = run_framebus_existing_shadow_bridge(self_test=True, frames=5)
    ok, errors = validate_framebus_existing_shadow_bridge(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framebus_existing_shadow_bridge_verified"
    assert payload["real_input"] is False
    assert payload["ordinary_runner_integration"] is False
    assert payload["ready_for_live_dispatch"] is False
    assert payload["runtime_semantics_changed"] is False
    assert payload["detection_bus_changed"] is False
    json_path, text_path = write_framebus_existing_shadow_bridge(payload, tmp_path)
    assert json_path.exists()
    assert text_path.exists()
    rendered = render_framebus_existing_shadow_bridge(payload)
    assert "FrameBus Existing Watcher/Template Shadow Bridge" in rendered
    assert "watcher.template_match" in rendered


def test_existing_shadow_bridge_consumes_same_latest_frame_per_tick():
    payload = run_framebus_existing_shadow_bridge(self_test=True, frames=4)
    assert all(tick["all_bridge_results_same_frame"] for tick in payload["per_tick"])
    assert all(tick["bridge_count"] == len(payload["bridge_specs"]) for tick in payload["per_tick"])
    assert sorted(int(key) for key in payload["frame_groups"].keys()) == [1, 2, 3, 4]


def test_existing_shadow_bridge_surfaces_and_projection():
    payload = run_framebus_existing_shadow_bridge(self_test=True, frames=3)
    surfaces = {item["existing_surface"] for item in payload["bridge_specs"]}
    assert {"watcher.template_match", "node.template_match", "node.wait_template", "monitor.template_match"}.issubset(surfaces)
    assert payload["bridge_results"]
    assert all(item["matched"] is True for item in payload["bridge_results"])
    assert all(len(item["target_center"]) == 2 for item in payload["bridge_results"])
    assert all(item["coordinate_space"] == "screen" for item in payload["bridge_results"])


def test_existing_shadow_bridge_savings_and_caches():
    payload = run_framebus_existing_shadow_bridge(self_test=True, frames=5)
    savings = payload["savings"]
    stats = payload["bridge_stats"]
    assert savings["baseline_capture_calls"] == 5 * len(payload["bridge_specs"])
    assert savings["shared_capture_calls"] == 5
    assert savings["avoided_capture_calls"] > 0
    assert savings["avoided_rgb_conversions"] > 0
    assert savings["avoided_transform_calls"] > 0
    assert stats["rgb_cache_hits"] > 0
    assert stats["transform_cache_hits"] > 0


def test_existing_shadow_bridge_validation_rejects_runner_or_live_flags():
    payload = run_framebus_existing_shadow_bridge(self_test=True, frames=2)
    payload["ordinary_runner_integration"] = True
    ok, errors = validate_framebus_existing_shadow_bridge(payload)
    assert not ok
    assert any("ordinary_runner_integration" in error for error in errors)
    payload = run_framebus_existing_shadow_bridge(self_test=True, frames=2)
    payload["ready_for_live_dispatch"] = True
    ok, errors = validate_framebus_existing_shadow_bridge(payload)
    assert not ok
    assert any("ready_for_live_dispatch" in error for error in errors)
