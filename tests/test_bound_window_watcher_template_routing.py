from __future__ import annotations

from automation_studio.blueprint_v2 import make_bound_window_watcher_template_headless_action_target_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.bound_window_watcher_template_routing import (
    BOUND_MSS_HEADLESS_PROVIDER_ID,
    BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT,
    BOUND_WINDOW_WATCHER_TEMPLATE_TRANSFORM_CONTRACT,
    build_bound_window_watcher_template_headless_routing,
    check_bound_window_watcher_template_headless_routing,
)


def test_bound_window_watcher_template_routes_frame_local_to_screen_dry_run(tmp_path):
    project = make_bound_window_watcher_template_headless_action_target_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_bound_window_watcher_template_headless_routing(
        plan=plan,
        project_root=tmp_path,
        project_path="examples/bound_window_watcher_template_headless_action_target_demo.blueprint_v2.json",
        project_name=project.name,
        output_dir=tmp_path / "runs" / "latest",
    )

    assert payload["contract"] == BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT
    assert payload["transform_contract"] == BOUND_WINDOW_WATCHER_TEMPLATE_TRANSFORM_CONTRACT
    assert payload["provider"] == BOUND_MSS_HEADLESS_PROVIDER_ID
    assert payload["ok"] is True
    assert check_bound_window_watcher_template_headless_routing(payload) == []

    focus = payload["focus"]
    assert focus["frame_local_center"] == {"x": 26, "y": 50}
    assert focus["window_client_center"] == {"x": 58, "y": 74}
    assert focus["screen_center"] == {"x": 370, "y": 272}
    assert focus["action_target_xy"] == {"x": 370, "y": 272}
    assert focus["action_target_space"] == "screen"
    assert focus["input_xy"] == {"x": 370, "y": 272}
    assert focus["input_backend"] == "dry_run"
    assert focus["input_dry_run"] is True
    assert focus["real_input_enabled"] is False
    assert payload["real_capture"] is False
    assert payload["real_input"] is False


def test_bound_window_watcher_template_preserves_bound_provenance(tmp_path):
    project = make_bound_window_watcher_template_headless_action_target_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_bound_window_watcher_template_headless_routing(
        plan=plan,
        project_root=tmp_path,
        output_dir=tmp_path / "runs" / "latest",
    )

    watcher = payload["watcher_result"]
    transform = watcher["bound_window_transform"]
    assert transform["frame_local"] == {"x": 26, "y": 50}
    assert transform["region_origin_window_client"] == {"x": 32, "y": 24}
    assert transform["window_client"] == {"x": 58, "y": 74}
    assert transform["client_origin_screen"] == {"x": 312, "y": 198}
    assert transform["screen"] == {"x": 370, "y": 272}
    assert transform["coordinate_unit"] == "physical_pixel"
    assert transform["dpi_scale_applied"] is False
    assert watcher["capture_source"]["source"] == "bound_mss"
    assert watcher["capture_source"]["provider_id"] == BOUND_MSS_HEADLESS_PROVIDER_ID
    assert watcher["metadata"]["real_capture"] is False
