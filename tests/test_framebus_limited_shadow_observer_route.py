from automation_studio.framebus_limited_shadow_observer_route import (
    LimitedShadowObserverRoute,
    run_framebus_limited_shadow_observer_route,
    validate_framebus_limited_shadow_observer_route,
)
from automation_studio.framebus_real_service_adapter_dryrun import default_service_adapter_requests


def test_limited_shadow_observer_route_validates_and_preserves_parity():
    payload = run_framebus_limited_shadow_observer_route(self_test=True, frames=5)
    ok, errors = validate_framebus_limited_shadow_observer_route(payload)
    assert ok, errors
    assert payload["observer_stats"]["comparisons"] == 20
    assert payload["observer_stats"]["parity_mismatches"] == 0
    assert all(item["parity"] is True for item in payload["comparisons"])


def test_limited_shadow_observer_specs_are_metadata_only_and_observe_only():
    route = LimitedShadowObserverRoute(default_service_adapter_requests())
    assert len(route.specs) == 4
    for spec in route.specs:
        data = spec.to_dict()
        assert data["observe_only"] is True
        assert data["allow_real_capture"] is False
        assert data["allow_real_input"] is False
        assert data["allow_runner_mutation"] is False
        assert data["allow_detection_bus_mutation"] is False
        assert "payload" not in data


def test_limited_shadow_observer_route_surfaces_all_existing_template_paths():
    payload = run_framebus_limited_shadow_observer_route(self_test=True, frames=3)
    surfaces = payload["comparisons_by_surface"]
    assert surfaces["watcher.template_match"] == 3
    assert surfaces["node.template_match"] == 3
    assert surfaces["node.wait_template"] == 3
    assert surfaces["monitor.template_match"] == 3


def test_limited_shadow_observer_route_preserves_safety_flags():
    payload = run_framebus_limited_shadow_observer_route(self_test=True, frames=2)
    for key in [
        "real_capture_allowed",
        "real_capture_performed",
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "live_window_required",
        "ready_for_live_dispatch",
        "runtime_semantics_changed",
        "blueprint_v2_changed",
        "runtime_plan_changed",
        "runner_v2_changed",
        "detection_bus_changed",
    ]:
        assert payload[key] is False
