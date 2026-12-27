from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_multi_color_headless_action_target_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.watcher_multi_color_headless_routing import (
    WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT,
    WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SCHEMA,
    build_watcher_multi_color_headless_action_target_routing,
    check_watcher_multi_color_headless_action_target_payload,
    render_watcher_multi_color_headless_action_target_text,
    write_watcher_multi_color_headless_action_target_report,
)


def _payload(tmp_path: Path):
    project = make_watcher_multi_color_headless_action_target_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    return build_watcher_multi_color_headless_action_target_routing(
        plan=plan,
        project_root=tmp_path,
        project_path="watcher_multi_color_headless_action_target_demo.blueprint_v2.json",
        project_name=project.name,
        output_dir=tmp_path,
    )


def test_watcher_multi_color_headless_routing_contract(tmp_path: Path):
    payload = _payload(tmp_path)
    assert payload["schema_version"] == WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SCHEMA
    assert payload["contract"] == WATCHER_MULTI_COLOR_HEADLESS_ROUTING_CONTRACT
    assert payload["ok"] is True
    assert payload["runtime_routing_enabled"] is True
    assert payload["fresh_event_consumed"] is True
    assert payload["stale_rejected"] is True
    assert payload["scope_mismatch_rejected"] is True
    assert payload["stale_target_reused"] is False
    focus = payload["focus"]
    assert focus["watcher_matched"] is True
    assert focus["resource_input_used"] is True
    assert focus["color_points_resource_id"] == "colors"
    assert focus["match_mode"] == "all"
    assert focus["point_count"] == 3
    assert focus["matched_count"] == 3
    assert focus["failed_count"] == 0
    assert focus["anchor_name"] == "anchor"
    assert focus["anchor_index"] == 0
    assert focus["recognition_center"] == {"x": 370, "y": 213}
    assert focus["anchor_point"] == {"x": 370, "y": 213}
    assert focus["monitor_event_found"] is True
    assert focus["action_target_exists"] is True
    assert focus["input_executed"] is True
    assert focus["input_backend"] == "dry_run"
    assert focus["real_input_enabled"] is False
    assert focus["action_target_xy"] == {"x": 370, "y": 213}
    assert focus["input_xy"] == {"x": 370, "y": 213}
    assert check_watcher_multi_color_headless_action_target_payload(payload) == []


def test_watcher_multi_color_uses_connected_resource(tmp_path: Path):
    project = make_watcher_multi_color_headless_action_target_demo_project()
    watcher = next(node for node in project.nodes if node.id == "watch_multi_color")
    assert "points" not in watcher.params
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    runtime_watcher = next(node for node in plan.nodes if node.id == "watch_multi_color")
    binding = runtime_watcher.input_bindings["color_points"]
    assert (binding.resource_id or binding.source_node) == "colors"
    payload = build_watcher_multi_color_headless_action_target_routing(
        plan=plan,
        project_root=tmp_path,
        output_dir=tmp_path,
    )
    assert payload["ok"] is True
    assert payload["focus"]["resource_input_used"] is True
    assert payload["focus"]["matched_count"] == 3


def test_watcher_multi_color_headless_routing_text_and_write(tmp_path: Path):
    payload = _payload(tmp_path)
    text = render_watcher_multi_color_headless_action_target_text(payload)
    assert "Watcher MultiColor Headless ActionTarget Routing" in text
    assert "Runtime routing enabled: True" in text
    assert "Color resource: id=colors used=True" in text
    assert "MultiColor: mode=all matched=3/3 failed=0" in text
    assert "stale_target_reused=False" in text
    paths = write_watcher_multi_color_headless_action_target_report(payload, output_dir=tmp_path)
    assert (tmp_path / "watcher_multi_color_headless_routing.json").exists()
    assert (tmp_path / "watcher_multi_color_headless_routing.txt").exists()
    assert set(paths) == {
        "watcher_multi_color_headless_routing.json",
        "watcher_multi_color_headless_routing.txt",
    }
