from pathlib import Path

from automation_studio.blueprint_v2 import make_watcher_vision_headless_audit_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.watcher_vision_headless_audit import (
    WATCHER_VISION_HEADLESS_AUDIT_SCHEMA,
    WATCHER_VISION_HEADLESS_PREFLIGHT_CONTRACT,
    analyze_watcher_monitor_vision_headless_preflight,
    check_watcher_monitor_vision_headless_preflight,
    render_watcher_monitor_vision_headless_preflight_text,
    write_watcher_monitor_vision_headless_preflight_report,
)


def _payload():
    project = make_watcher_vision_headless_audit_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    return analyze_watcher_monitor_vision_headless_preflight(plan, project_path="examples/watcher_vision_headless_audit_demo.blueprint_v2.json")


def test_watcher_vision_headless_audit_contract():
    payload = _payload()
    assert payload["schema_version"] == WATCHER_VISION_HEADLESS_AUDIT_SCHEMA
    assert payload["contract"] == WATCHER_VISION_HEADLESS_PREFLIGHT_CONTRACT
    assert payload["runtime_routing_enabled"] is False
    assert payload["watcher_vision_count"] == 4
    assert payload["monitor_count"] == 2
    assert set(payload["families"]) == {"template_match", "multi_template_match", "color_match", "multi_color_match"}
    assert payload["route_candidate_count"] == 4
    assert payload["blocked_count"] == 0
    assert payload["blocked_nodes"] == []
    assert check_watcher_monitor_vision_headless_preflight(payload) == []


def test_watcher_vision_headless_audit_text_and_write(tmp_path: Path):
    payload = _payload()
    text = render_watcher_monitor_vision_headless_preflight_text(payload)
    assert "Watcher / Monitor Vision Headless Preflight" in text
    assert "runtime routing enabled: False".lower() in text.lower()
    assert "watcher_color_match" in text
    assert "ready=4 blocked=0" in text
    assert "single color watcher consumes resource.color_point_set color_points" in text
    paths = write_watcher_monitor_vision_headless_preflight_report(payload, output_dir=tmp_path)
    assert (tmp_path / "watcher_vision_headless_audit.json").exists()
    assert (tmp_path / "watcher_vision_headless_audit.txt").exists()
    assert set(paths) == {"watcher_vision_headless_audit.json", "watcher_vision_headless_audit.txt"}


def test_audit_only_demo_routes_unavailable_visual_probes_without_input():
    """Missing example assets remain real probe failures, but not unhandled run crashes."""
    from automation_studio.blueprint_v2.serializer import load_blueprint_v2

    root = Path(__file__).resolve().parents[1]
    shipped = load_blueprint_v2(
        root / "examples" / "watcher_vision_headless_audit_demo.blueprint_v2.json"
    )
    for project in (make_watcher_vision_headless_audit_demo_project(), shipped):
        execution_edges = {
            (edge.src_node, edge.src_port, edge.dst_node)
            for edge in project.edges if edge.kind == "exec"
        }
        for watch in ("watch_template", "watch_multi_template", "watch_color", "watch_multi_color"):
            assert (watch, "failure", "log_no_event") in execution_edges
        assert not any(node.spec.startswith("input.") for node in project.nodes)
        plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
        assert plan.meta["compiler"] == "blueprint_v2_to_runtime_plan"
