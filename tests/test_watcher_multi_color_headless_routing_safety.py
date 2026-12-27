from pathlib import Path

from automation_studio.blueprint_v2.demo import make_watcher_multi_color_headless_action_target_miss_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.watcher_multi_color_headless_routing import (
    WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_CONTRACT,
    WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_SCHEMA,
    build_watcher_multi_color_headless_action_target_safety,
    check_watcher_multi_color_headless_action_target_safety_payload,
    render_watcher_multi_color_headless_action_target_safety_text,
    write_watcher_multi_color_headless_action_target_safety_report,
)


def _payload(tmp_path: Path, case_filter: str = "all"):
    project = make_watcher_multi_color_headless_action_target_miss_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    return build_watcher_multi_color_headless_action_target_safety(
        plan=plan,
        project_root=tmp_path,
        project_path="watcher_multi_color_headless_action_target_miss_demo.blueprint_v2.json",
        project_name=project.name,
        output_dir=tmp_path,
        case_filter=case_filter,
    )


def test_watcher_multi_color_headless_routing_safety_contract(tmp_path: Path):
    payload = _payload(tmp_path)
    assert payload["schema_version"] == WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_SCHEMA
    assert payload["contract"] == WATCHER_MULTI_COLOR_HEADLESS_ROUTING_SAFETY_CONTRACT
    assert payload["ok"] is True
    assert payload["runtime_routing_enabled"] is True
    assert payload["real_input"] is False
    assert payload["stale_target_reused"] is False
    cases = {case["case"]: case for case in payload["cases"]}
    assert set(cases) == {"hit_success", "miss", "stale", "scope_mismatch"}

    hit = cases["hit_success"]
    assert hit["focus"]["matched_count"] == 3
    assert hit["focus"]["failed_count"] == 0
    assert hit["focus"]["anchor_name"] == "anchor"
    assert hit["focus"]["action_target_xy"] == {"x": 370, "y": 213}
    assert hit["focus"]["input_xy"] == {"x": 370, "y": 213}

    miss = cases["miss"]
    assert miss["focus"]["matched_count"] == 2
    assert miss["focus"]["failed_count"] == 1
    assert miss["reason"] == "watcher_multi_color_no_match_no_action_target"

    for name, reason in {
        "miss": "watcher_multi_color_no_match_no_action_target",
        "stale": "event_stale_or_expired",
        "scope_mismatch": "scope_mismatch",
    }.items():
        case = cases[name]
        assert case["ok"] is True
        assert case["reason"] == reason
        assert case["safe_no_input"] is True
        assert case["safe_no_action_target"] is True
        assert case["focus"]["input_executed"] is False
        assert case["focus"]["action_target_exists"] is False
    assert check_watcher_multi_color_headless_action_target_safety_payload(payload) == []


def test_watcher_multi_color_headless_routing_safety_text_and_write(tmp_path: Path):
    payload = _payload(tmp_path)
    text = render_watcher_multi_color_headless_action_target_safety_text(payload)
    assert "Watcher MultiColor Headless Routing Safety" in text
    assert "case=miss" in text
    assert "matched=2/3 failed=1" in text
    assert "reason=event_stale_or_expired" in text
    assert "stale_target_reused=False" in text
    paths = write_watcher_multi_color_headless_action_target_safety_report(payload, output_dir=tmp_path)
    assert (tmp_path / "watcher_multi_color_headless_routing_safety.json").exists()
    assert (tmp_path / "watcher_multi_color_headless_routing_safety.txt").exists()
    assert set(paths) == {
        "watcher_multi_color_headless_routing_safety.json",
        "watcher_multi_color_headless_routing_safety.txt",
    }


def test_watcher_multi_color_headless_routing_stale_case_filter(tmp_path: Path):
    payload = _payload(tmp_path, case_filter="stale")
    assert payload["ok"] is True
    assert len(payload["cases"]) == 1
    case = payload["cases"][0]
    assert case["case"] == "stale"
    assert case["reason"] == "event_stale_or_expired"
    assert case["safe_no_input"] is True
    assert case["safe_no_action_target"] is True
    assert check_watcher_multi_color_headless_action_target_safety_payload(payload) == []
