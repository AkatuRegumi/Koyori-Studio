from automation_studio.framebus_real_service_adapter_dryrun import (
    run_framebus_real_service_adapter_dryrun,
    validate_framebus_real_service_adapter_dryrun,
    render_framebus_real_service_adapter_dryrun,
    write_framebus_real_service_adapter_dryrun,
)


def test_real_service_adapter_dryrun_self_test_contract(tmp_path):
    payload = run_framebus_real_service_adapter_dryrun(self_test=True, frames=5)
    ok, errors = validate_framebus_real_service_adapter_dryrun(payload)
    assert ok, errors
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["terminal_reason"] == "framebus_real_service_adapter_dryrun_verified"
    assert payload["real_capture_allowed"] is False
    assert payload["real_input"] is False
    assert payload["ordinary_runner_integration"] is False
    assert payload["ready_for_live_dispatch"] is False
    assert payload["runtime_semantics_changed"] is False
    assert payload["detection_bus_changed"] is False
    json_path, text_path = write_framebus_real_service_adapter_dryrun(payload, tmp_path)
    assert json_path.exists()
    assert text_path.exists()
    rendered = render_framebus_real_service_adapter_dryrun(payload)
    assert "FrameBus Real Service Adapter Dry-run" in rendered
    assert "watcher_capture_service.template_match_request" in rendered


def test_real_service_adapter_requests_are_routed_without_legacy_fallback():
    payload = run_framebus_real_service_adapter_dryrun(self_test=True, frames=4)
    assert payload["service_requests"]
    assert all(request["route"] == "framebus_service_adapter_shadow" for request in payload["service_requests"])
    assert all(request["allow_real_capture"] is False for request in payload["service_requests"])
    assert all(request["allow_real_input"] is False for request in payload["service_requests"])
    assert payload["service_stats"]["fallback_legacy_requests"] == 0
    assert payload["service_stats"]["routed_requests"] == 4 * len(payload["service_requests"])


def test_real_service_adapter_result_parity_and_shared_frame():
    payload = run_framebus_real_service_adapter_dryrun(self_test=True, frames=3)
    assert all(tick["all_results_same_frame"] for tick in payload["per_tick"])
    assert all(tick["all_requests_routed_to_framebus"] for tick in payload["per_tick"])
    assert all(tick["all_results_parity"] for tick in payload["per_tick"])
    assert all(result["parity_with_legacy_shadow"] for result in payload["service_results"])
    assert sorted(int(key) for key in payload["frame_groups"].keys()) == [1, 2, 3]


def test_real_service_adapter_surfaces_and_entrypoints():
    payload = run_framebus_real_service_adapter_dryrun(self_test=True, frames=2)
    surfaces = {item["existing_surface"] for item in payload["service_requests"]}
    entrypoints = {item["legacy_service_entrypoint"] for item in payload["service_requests"]}
    assert {"watcher.template_match", "node.template_match", "node.wait_template", "monitor.template_match"}.issubset(surfaces)
    assert "watcher_capture_service.template_match_request" in entrypoints
    assert "node_capture_service.template_match_request" in entrypoints
    assert "node_capture_service.wait_template_request" in entrypoints
    assert "monitor_capture_service.template_match_request" in entrypoints


def test_real_service_adapter_savings_and_caches():
    payload = run_framebus_real_service_adapter_dryrun(self_test=True, frames=5)
    savings = payload["savings"]
    stats = payload["service_stats"]
    assert savings["baseline_capture_calls"] == 5 * len(payload["service_requests"])
    assert savings["shared_capture_calls"] == 5
    assert savings["avoided_capture_calls"] > 0
    assert savings["avoided_rgb_conversions"] > 0
    assert savings["avoided_transform_calls"] > 0
    assert stats["rgb_cache_hits"] > 0
    assert stats["transform_cache_hits"] > 0


def test_real_service_adapter_validation_rejects_runner_live_or_real_request_flags():
    payload = run_framebus_real_service_adapter_dryrun(self_test=True, frames=2)
    payload["ordinary_runner_integration"] = True
    ok, errors = validate_framebus_real_service_adapter_dryrun(payload)
    assert not ok
    assert any("ordinary_runner_integration" in error for error in errors)

    payload = run_framebus_real_service_adapter_dryrun(self_test=True, frames=2)
    payload["ready_for_live_dispatch"] = True
    ok, errors = validate_framebus_real_service_adapter_dryrun(payload)
    assert not ok
    assert any("ready_for_live_dispatch" in error for error in errors)

    payload = run_framebus_real_service_adapter_dryrun(self_test=True, frames=2)
    payload["service_requests"][0]["allow_real_capture"] = True
    ok, errors = validate_framebus_real_service_adapter_dryrun(payload)
    assert not ok
    assert any("allow_real_capture" in error or "service requests" in error for error in errors)
