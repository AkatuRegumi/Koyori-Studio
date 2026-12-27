from pathlib import Path

from automation_studio.blueprint_v2 import make_headless_color_action_target_demo_project, make_headless_color_action_target_miss_demo_project, save_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.headless_color_action_target import (
    build_headless_color_action_target,
    build_headless_color_action_target_miss,
    check_headless_color_action_target_payload,
    check_headless_color_action_target_miss_payload,
)


def test_headless_color_action_target_project_success(tmp_path: Path) -> None:
    project = make_headless_color_action_target_demo_project()
    project_path = tmp_path / "headless_color_action_target_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_color_action_target(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_color_action_target_payload(payload) == []
    focus = payload["focus"]
    assert payload["ok"] is True
    assert focus["matched"] is True
    assert focus["recognition_center"] == {"x": 370, "y": 213}
    assert focus["target_xy"] == {"x": 370, "y": 213}
    assert focus["input_xy"] == {"x": 370, "y": 213}
    assert focus["input_dry_run"] is True
    assert focus["real_input_enabled"] is False


def test_headless_color_action_target_project_miss_safety(tmp_path: Path) -> None:
    project = make_headless_color_action_target_miss_demo_project()
    project_path = tmp_path / "headless_color_action_target_miss_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_color_action_target_miss(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_color_action_target_miss_payload(payload) == []
    focus = payload["focus"]
    assert payload["ok"] is True
    assert focus["matched"] is False
    assert focus["target_exists"] is False
    assert focus["input_executed"] is False
    assert payload["safe_no_input"] is True
    assert payload["stale_target_reused"] is False
    assert payload["reason"] == "color_match_no_match_no_action_target"


def test_color_match_and_wait_color_have_color_resource_input() -> None:
    registry = default_registry()
    for spec_id in ("vision.color_match", "vision.wait_color_match"):
        spec = registry.get(spec_id)
        color_ports = [p for p in spec.inputs if p.name == "color_points"]
        assert len(color_ports) == 1
        assert color_ports[0].port_type == "color_point_set"
        assert color_ports[0].layer == "resource"
        assert color_ports[0].required is False


def test_headless_color_action_target_project_uses_connected_color_resource(tmp_path: Path) -> None:
    project = make_headless_color_action_target_demo_project()
    color_node = next(node for node in project.nodes if node.id == "color_match")
    # The demo deliberately keeps wrong fallback params; success proves the connected
    # resource.color_point_set drives x/y/color for single-point color_match.
    assert color_node.params["color"] == "#203040"
    assert color_node.params["mock_x"] == 1
    assert any(edge.dst_node == "color_match" and edge.dst_port == "color_points" for edge in project.edges)
    project_path = tmp_path / "headless_color_action_target_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    color_runtime = next(node for node in plan.nodes if node.id == "color_match")
    assert "color_points" in color_runtime.input_bindings
    payload = build_headless_color_action_target(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_color_action_target_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is True
    assert focus["color"] == "#F0AA5A"
    assert focus["recognition_center"] == {"x": 370, "y": 213}
    recognition = payload["recognition"]
    assert recognition["metadata"]["color_point_resource_input_v0_1"] is True


def test_headless_color_miss_project_uses_connected_color_resource(tmp_path: Path) -> None:
    project = make_headless_color_action_target_miss_demo_project()
    color_node = next(node for node in project.nodes if node.id == "color_match")
    # Fallback params would match the synthetic frame; miss proves the resource
    # color point is authoritative when connected.
    assert color_node.params["color"] == "#F0AA5A"
    project_path = tmp_path / "headless_color_action_target_miss_demo.blueprint_v2.json"
    save_blueprint_v2(project, project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_headless_color_action_target_miss(plan=plan, project_root=tmp_path, project_path=project_path, project_name=project.name, output_dir=tmp_path / "runs")
    assert check_headless_color_action_target_miss_payload(payload) == []
    focus = payload["focus"]
    assert focus["matched"] is False
    assert focus["color"] == "#203040"
    assert focus["target_exists"] is False
    assert payload["safe_no_input"] is True
