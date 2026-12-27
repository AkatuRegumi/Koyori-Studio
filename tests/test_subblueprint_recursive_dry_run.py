from __future__ import annotations

import json
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan, run_minimal_runtime_plan
from automation_studio.subblueprint_recursive_dry_run import (
    SUBBLUEPRINT_RECURSIVE_DRY_RUN_CONTRACT,
    create_subblueprint_recursive_dry_run_demo,
    render_subblueprint_recursive_dry_run,
    run_subblueprint_recursive_dry_run,
    validate_subblueprint_recursive_dry_run,
    write_subblueprint_recursive_dry_run,
)


def _plan(tmp_path: Path):
    root_path = create_subblueprint_recursive_dry_run_demo(tmp_path)
    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(root_path),
        default_registry(),
        source_path=root_path,
        include_subblueprint_call_plan=True,
        subblueprint_max_depth=8,
    )
    return root_path, plan


def test_recursive_dry_run_pushes_nested_frames_and_returns_outputs(tmp_path: Path) -> None:
    _root_path, plan = _plan(tmp_path)
    result = run_subblueprint_recursive_dry_run(
        plan,
        default_registry(),
        parent_store={"root_count": 3, "untouched": "keep"},
    )

    assert result.ok is True
    assert result.contract == SUBBLUEPRINT_RECURSIVE_DRY_RUN_CONTRACT
    assert result.temporary_call_stack_enabled is True
    assert result.persistent_runner_stack_enabled is False
    assert result.real_execution_enabled is False
    assert result.real_input_enabled is False
    assert result.global_watcher_scheduler_enabled is False
    assert result.stack_empty_at_end is True
    assert result.max_observed_stack_depth == 2
    assert result.parent_store_after["final_done"] is True
    assert result.parent_store_after["untouched"] == "keep"
    assert [frame.call_id for frame in result.frames] == ["call_middle", "call_leaf"]
    assert [frame.depth for frame in result.frames] == [0, 1]
    assert all(frame.outcome == "success" for frame in result.frames)
    assert [event.event for event in result.stack_events] == [
        "push",
        "push",
        "return",
        "pop",
        "return",
        "pop",
    ]
    assert "middle.json::call_leaf" in result.node_visits
    assert "leaf.json::set_leaf_done" in result.node_visits
    assert validate_subblueprint_recursive_dry_run(result) == []


def test_recursive_dry_run_unwinds_all_frames_on_leaf_failure(tmp_path: Path) -> None:
    _root_path, plan = _plan(tmp_path)
    result = run_subblueprint_recursive_dry_run(
        plan,
        default_registry(),
        parent_store={"root_count": 2},
        fault_call_id="call_leaf",
    )

    assert result.ok is False
    assert result.stack_empty_at_end is True
    assert "FAULT_INJECTED" in result.error
    assert [frame.call_id for frame in result.frames] == ["call_middle", "call_leaf"]
    assert [frame.outcome for frame in result.frames] == ["failure", "failure"]
    assert [event.event for event in result.stack_events] == [
        "push",
        "push",
        "unwind",
        "pop",
        "unwind",
        "pop",
    ]
    assert validate_subblueprint_recursive_dry_run(result) == []


def test_recursive_dry_run_rejects_nested_frame_at_depth_limit(tmp_path: Path) -> None:
    _root_path, plan = _plan(tmp_path)
    result = run_subblueprint_recursive_dry_run(
        plan,
        default_registry(),
        parent_store={"root_count": 2},
        max_depth=1,
    )

    assert result.ok is False
    assert result.stack_empty_at_end is True
    assert "MAX_DEPTH_EXCEEDED" in result.error
    leaf = next(frame for frame in result.frames if frame.call_id == "call_leaf")
    assert leaf.state == "rejected"
    assert leaf.depth == 1
    assert result.max_observed_stack_depth == 1
    assert validate_subblueprint_recursive_dry_run(result) == []


def test_recursive_dry_run_does_not_enable_official_runner_call_execution(tmp_path: Path) -> None:
    _root_path, plan = _plan(tmp_path)
    official = run_minimal_runtime_plan(plan)
    assert official.ok is False
    assert official.visited == []
    assert "SUBBLUEPRINT_CALL_RUNTIME_DISABLED" in official.error


def test_recursive_dry_run_report_is_serializable(tmp_path: Path) -> None:
    _root_path, plan = _plan(tmp_path)
    result = run_subblueprint_recursive_dry_run(
        plan,
        default_registry(),
        parent_store={"root_count": 1},
    )
    json_path, text_path = write_subblueprint_recursive_dry_run(result, tmp_path / "report")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["contract"] == SUBBLUEPRINT_RECURSIVE_DRY_RUN_CONTRACT
    assert payload["max_observed_stack_depth"] == 2
    assert payload["stack_empty_at_end"] is True
    assert len(payload["frames"]) == 2
    text = text_path.read_text(encoding="utf-8")
    assert "persistent_runner_stack_enabled=False" in text
    assert "real_input_enabled=False" in text
    assert render_subblueprint_recursive_dry_run(result) == text
