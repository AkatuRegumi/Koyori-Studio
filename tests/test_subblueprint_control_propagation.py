from __future__ import annotations

import json
from pathlib import Path

from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.run_control import create_run_control
from automation_studio.subblueprint_control_propagation import (
    SUBBLUEPRINT_CONTROL_PROPAGATION_CONTRACT,
    create_subblueprint_control_propagation_demo,
    render_subblueprint_control_propagation,
    run_subblueprint_control_propagation,
    validate_subblueprint_control_propagation,
    write_subblueprint_control_propagation,
)
from automation_studio.subblueprint_controlled_runner import (
    compile_controlled_subblueprint_project,
    run_subblueprint_controlled_runner,
)


def test_control_propagation_matrix_covers_pause_stop_cancel_and_cleanup(tmp_path: Path) -> None:
    registry = default_registry()
    root = create_subblueprint_control_propagation_demo(tmp_path / "demo")
    result = run_subblueprint_control_propagation(root, registry)

    assert result.contract == SUBBLUEPRINT_CONTROL_PROPAGATION_CONTRACT
    assert result.ok is True
    assert validate_subblueprint_control_propagation(result) == []
    scenarios = {item.name: item for item in result.scenarios}
    assert set(scenarios) == {
        "baseline_success",
        "pause_resume_nested",
        "stop_nested",
        "cancel_leaf",
    }

    pause = scenarios["pause_resume_nested"].result.runtime_result
    pause_events = [item["event"] for item in pause.control_events]
    assert "pause_requested" in pause_events
    assert "pause_wait" in pause_events
    assert "resumed" in pause_events
    assert pause.run_state == "completed"
    assert pause.visited == ["start", "call_middle", "root_success"]

    stop = scenarios["stop_nested"].result.runtime_result
    assert stop.run_state == "stopped"
    assert stop.visited == ["start", "call_middle"]
    assert stop.subblueprint_call_stack_empty is True
    assert stop.subblueprint_call_results[0]["interrupt"] == "stopped"
    assert [
        item["event"]
        for item in stop.subblueprint_call_stack_events
        if item.get("runner_owned")
    ] == ["push", "control_interrupt", "pop"]
    assert "root_failure" not in stop.visited

    cancel = scenarios["cancel_leaf"].result.runtime_result
    assert cancel.run_state == "cancelled"
    assert cancel.visited == ["start", "call_middle"]
    assert cancel.subblueprint_call_stack_empty is True
    assert cancel.subblueprint_call_results[0]["interrupt"] == "cancelled"
    assert any(
        item.get("phase") == "before_node"
        and item.get("interrupt") == "cancelled"
        and str(item.get("parent_project", "")).endswith("leaf.json")
        for item in cancel.subblueprint_control_diagnostics
    )
    assert any(
        item.get("phase") == "call_stack_cleared"
        and item.get("stack") == []
        for item in cancel.subblueprint_control_diagnostics
    )


def test_stop_and_cancel_never_route_parent_failure_branch(tmp_path: Path) -> None:
    registry = default_registry()
    root = create_subblueprint_control_propagation_demo(tmp_path / "demo")
    plan = compile_controlled_subblueprint_project(root, registry)

    for injection, expected_state in (
        ("stop_at_nested_call", "stopped"),
        ("cancel_at_leaf_node", "cancelled"),
    ):
        control = create_run_control(run_id=f"test_{expected_state}")
        result = run_subblueprint_controlled_runner(
            plan,
            registry,
            initial_variable_store={"root_count": 3},
            run_control=control,
            control_injection=injection,
        )
        run = result.runtime_result
        assert result.ok is False
        assert run.ok is False
        assert run.run_state == expected_state
        assert run.visited == ["start", "call_middle"]
        assert "root_failure" not in run.visited
        assert run.subblueprint_call_stack_empty is True
        assert run.subblueprint_control_diagnostics[-1]["phase"] == "call_stack_cleared"
        assert run.subblueprint_control_diagnostics[-1]["stack"] == []


def test_control_propagation_report_roundtrip(tmp_path: Path) -> None:
    registry = default_registry()
    root = create_subblueprint_control_propagation_demo(tmp_path / "demo")
    result = run_subblueprint_control_propagation(root, registry)

    json_path, text_path = write_subblueprint_control_propagation(result, tmp_path / "report")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["default_on"] is False
    assert payload["real_input_enabled"] is False
    assert payload["global_watcher_scheduler_enabled"] is False
    assert len(payload["scenarios"]) == 4
    assert text_path.read_text(encoding="utf-8") == render_subblueprint_control_propagation(result)
