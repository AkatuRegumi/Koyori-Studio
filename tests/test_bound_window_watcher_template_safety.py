from __future__ import annotations

from automation_studio.blueprint_v2 import make_bound_window_watcher_template_headless_action_target_safety_demo_project
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.bound_window_watcher_template_safety import (
    BOUND_WINDOW_WATCHER_TEMPLATE_PROVIDER_GATE,
    BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_CONTRACT,
    build_bound_window_watcher_template_safety,
    check_bound_window_watcher_template_safety,
)


def _payload(tmp_path, case="all"):
    project = make_bound_window_watcher_template_headless_action_target_safety_demo_project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    return build_bound_window_watcher_template_safety(
        plan=plan,
        project_root=tmp_path,
        project_path="examples/bound_window_watcher_template_headless_action_target_safety_demo.blueprint_v2.json",
        project_name=project.name,
        output_dir=tmp_path / "runs" / "latest",
        case_filter=case,
    )


def test_bound_window_watcher_template_safety_matrix(tmp_path):
    payload = _payload(tmp_path)
    assert payload["contract"] == BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_CONTRACT
    assert payload["provider_gate_contract"] == BOUND_WINDOW_WATCHER_TEMPLATE_PROVIDER_GATE
    assert payload["ok"] is True
    assert payload["stale_target_reused"] is False
    assert payload["real_capture"] is False
    assert payload["real_input"] is False
    assert check_bound_window_watcher_template_safety(payload) == []
    cases = {case["case"]: case for case in payload["cases"]}
    assert set(cases) == {
        "hit_success",
        "miss",
        "stale_event",
        "scope_mismatch",
        "snapshot_generation_stale",
        "hwnd_mismatch",
        "client_rect_conflict",
        "provider_mismatch",
    }
    assert cases["hit_success"]["focus"]["action_target_xy"] == {"x": 370, "y": 272}
    for name in set(cases) - {"hit_success"}:
        assert cases[name]["safe_no_action_target"] is True
        assert cases[name]["safe_no_input"] is True


def test_bound_window_provider_gate_reason_codes(tmp_path):
    expected = {
        "snapshot_generation_stale": "bound_window_snapshot_stale",
        "hwnd_mismatch": "bound_window_snapshot_handle_mismatch",
        "client_rect_conflict": "bound_window_snapshot_client_rect_conflict",
        "provider_mismatch": "bound_headless_provider_mismatch",
    }
    for case, reason in expected.items():
        payload = _payload(tmp_path / case, case)
        assert payload["ok"] is True
        assert payload["cases"][0]["reason"] == reason
        assert payload["cases"][0]["safe_no_action_target"] is True
        assert payload["cases"][0]["safe_no_input"] is True
