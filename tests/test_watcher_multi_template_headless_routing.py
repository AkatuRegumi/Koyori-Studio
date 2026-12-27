from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_multi_template_headless_action_target_demo_project
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.watcher_multi_template_headless_routing import (
    WATCHER_MULTI_TEMPLATE_HEADLESS_ROUTING_CONTRACT,
    WATCHER_MULTI_TEMPLATE_HEADLESS_ROUTING_SCHEMA,
    build_watcher_multi_template_headless_action_target_routing,
    check_watcher_multi_template_headless_action_target_payload,
    render_watcher_multi_template_headless_action_target_text,
    write_watcher_multi_template_headless_action_target_report,
)


def test_watcher_multi_template_headless_routing_contract(tmp_path: Path):
    project = make_watcher_multi_template_headless_action_target_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_watcher_multi_template_headless_action_target_routing(
        plan=plan,
        project_root=tmp_path,
        project_path="watcher_multi_template_headless_action_target_demo.blueprint_v2.json",
        project_name=project.name,
        output_dir=tmp_path,
    )
    assert payload["schema_version"] == WATCHER_MULTI_TEMPLATE_HEADLESS_ROUTING_SCHEMA
    assert payload["contract"] == WATCHER_MULTI_TEMPLATE_HEADLESS_ROUTING_CONTRACT
    assert payload["ok"] is True
    assert payload["runtime_routing_enabled"] is True
    assert payload["fresh_event_consumed"] is True
    assert payload["stale_rejected"] is True
    assert payload["scope_mismatch_rejected"] is True
    assert payload["stale_target_reused"] is False
    focus = payload["focus"]
    assert focus["watcher_matched"] is True
    assert focus["matched_template"] == "target_button"
    assert focus["candidate_count"] == 3
    assert focus["monitor_event_found"] is True
    assert focus["action_target_exists"] is True
    assert focus["input_executed"] is True
    assert focus["input_backend"] == "dry_run"
    assert focus["real_input_enabled"] is False
    assert focus["action_target_xy"] == {"x": 370, "y": 213}
    assert focus["input_xy"] == {"x": 370, "y": 213}
    assert check_watcher_multi_template_headless_action_target_payload(payload) == []


def test_watcher_multi_template_headless_routing_text_and_write(tmp_path: Path):
    project = make_watcher_multi_template_headless_action_target_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    payload = build_watcher_multi_template_headless_action_target_routing(plan=plan, project_root=tmp_path, output_dir=tmp_path)
    text = render_watcher_multi_template_headless_action_target_text(payload)
    assert "Watcher MultiTemplate Headless ActionTarget Routing" in text
    assert "Runtime routing enabled: True" in text
    assert "Selected template: target_button" in text
    assert "stale_target_reused=False" in text
    paths = write_watcher_multi_template_headless_action_target_report(payload, output_dir=tmp_path)
    assert (tmp_path / "watcher_multi_template_headless_routing.json").exists()
    assert (tmp_path / "watcher_multi_template_headless_routing.txt").exists()
    assert set(paths) == {"watcher_multi_template_headless_routing.json", "watcher_multi_template_headless_routing.txt"}
