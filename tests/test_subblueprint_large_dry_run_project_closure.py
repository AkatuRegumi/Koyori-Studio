from __future__ import annotations

import json
from pathlib import Path

from automation_studio.nodes import default_registry
from automation_studio.subblueprint_large_dry_run_project_closure import (
    SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_CONTRACT,
    create_subblueprint_large_dry_run_project,
    render_subblueprint_large_dry_run_project_closure,
    run_subblueprint_large_dry_run_project_closure,
    run_subblueprint_large_dry_run_project_closure_self_test,
    validate_subblueprint_large_dry_run_project_closure,
    write_subblueprint_large_dry_run_project_closure,
)


def test_large_dry_run_project_closure_self_test(tmp_path: Path) -> None:
    result = run_subblueprint_large_dry_run_project_closure_self_test(
        tmp_path / "fixture",
        default_registry(),
    )
    assert result.contract == SUBBLUEPRINT_LARGE_DRY_RUN_CLOSURE_CONTRACT
    assert result.ok is True
    assert result.large_project_closure_ready is True
    assert validate_subblueprint_large_dry_run_project_closure(result) == []
    assert len(result.manifest) == 8
    assert result.dependency_audit is not None
    assert len(result.dependency_audit.dependencies) == 7
    assert len(result.dependency_audit.calls) == 7
    assert result.runtime_plan_schema_version == 4
    assert result.runtime_plan_root_call_count == 4
    assert {item.name for item in result.scenarios} == {
        "large_success_run_1",
        "large_success_run_2",
        "repeatability_and_source_immutability",
        "deep_failure_contained",
    }
    assert all(item.passed for item in result.scenarios)

    baseline = next(item for item in result.scenarios if item.name == "large_success_run_1")
    assert baseline.runtime is not None
    assert baseline.runtime.visited == [
        "start",
        "call_stage_a",
        "call_stage_b",
        "call_stage_c",
        "call_finalize",
        "root_success",
    ]
    assert baseline.runtime.variable_store["score"] == 35
    assert baseline.runtime.variable_store["final_done"] is True
    assert baseline.runtime.subblueprint_call_stack_empty is True

    failed = next(item for item in result.scenarios if item.name == "deep_failure_contained")
    assert failed.runtime is not None
    assert failed.runtime.visited == ["start", "call_stage_a", "call_stage_b", "root_failure"]
    assert failed.runtime.variable_store["score"] == 12
    assert failed.runtime.variable_store["stage_a_done"] is True
    assert "stage_b_done" not in failed.runtime.variable_store
    assert failed.runtime.subblueprint_call_stack_empty is True


def test_large_closure_general_project_run_and_report(tmp_path: Path) -> None:
    root = create_subblueprint_large_dry_run_project(tmp_path / "project")
    result = run_subblueprint_large_dry_run_project_closure(
        root,
        default_registry(),
        initial_variable_store={"score": 10},
        expected_variable_store={"score": 35, "final_done": True},
        repeat_runs=1,
        failure_call_id="call_leaf_b2",
    )
    assert result.ok is True
    json_path, text_path = write_subblueprint_large_dry_run_project_closure(
        result,
        tmp_path / "report",
    )
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["large_project_closure_ready"] is True
    assert payload["project_count"] == 8
    assert text_path.read_text(encoding="utf-8") == render_subblueprint_large_dry_run_project_closure(result)


def test_large_closure_keeps_dangerous_surfaces_disabled(tmp_path: Path) -> None:
    result = run_subblueprint_large_dry_run_project_closure_self_test(
        tmp_path / "fixture",
        default_registry(),
    )
    payload = result.to_dict()
    assert payload["default_on"] is False
    assert payload["real_input_enabled"] is False
    assert payload["real_probe_enabled"] is False
    assert payload["persistent_stack_enabled"] is False
    assert payload["global_watcher_scheduler_enabled"] is False
