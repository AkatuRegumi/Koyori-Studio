from __future__ import annotations

import json
from pathlib import Path

from automation_studio.nodes import default_registry
from automation_studio.subblueprint_runtime_execution_foundation import (
    SUBBLUEPRINT_RUNTIME_FOUNDATION_CONTRACT,
    create_subblueprint_runtime_execution_foundation_demo,
    render_subblueprint_runtime_execution_foundation,
    run_subblueprint_runtime_execution_foundation,
    run_subblueprint_runtime_execution_foundation_matrix,
    validate_subblueprint_runtime_execution_foundation,
    write_subblueprint_runtime_execution_foundation,
)


def test_runtime_foundation_matrix_covers_formal_entry_and_fail_closed_guards(tmp_path: Path) -> None:
    result = run_subblueprint_runtime_execution_foundation_matrix(
        tmp_path / "demo",
        default_registry(),
    )
    assert result.contract == SUBBLUEPRINT_RUNTIME_FOUNDATION_CONTRACT
    assert result.ok is True
    assert result.runtime_foundation_ready is True
    assert validate_subblueprint_runtime_execution_foundation(result, matrix=True) == []
    assert {item.name for item in result.scenarios} == {
        "baseline_formal_runtime",
        "default_off",
        "unsafe_graph_rejected",
        "self_check_mode_rejected",
        "real_executor_rejected",
        "allowlist_required",
        "child_failure_contained",
    }
    assert all(item.passed for item in result.scenarios)

    baseline = next(item for item in result.scenarios if item.name == "baseline_formal_runtime")
    assert baseline.runtime is not None
    assert baseline.runtime.mode == "subblueprint_runtime_execution_foundation"
    assert baseline.runtime.visited == ["start", "call_middle", "root_success"]
    assert baseline.runtime.variable_store["final_done"] is True
    assert baseline.runtime.subblueprint_call_stack_empty is True

    contained = next(item for item in result.scenarios if item.name == "child_failure_contained")
    assert contained.runtime is not None
    assert contained.runtime.visited == ["start", "call_middle", "root_failure"]
    assert contained.runtime.subblueprint_call_stack_empty is True


def test_runtime_foundation_project_gate_is_default_off_and_explicit(tmp_path: Path) -> None:
    root = create_subblueprint_runtime_execution_foundation_demo(tmp_path / "demo")
    registry = default_registry()

    blocked = run_subblueprint_runtime_execution_foundation(
        root,
        registry,
        enable_foundation=False,
        initial_variable_store={"root_count": 3},
    )
    assert blocked.ok is False
    assert blocked.scenarios[0].runtime is not None
    assert blocked.scenarios[0].runtime.error == "SUBBLUEPRINT_RUNTIME_FOUNDATION_DISABLED"

    enabled = run_subblueprint_runtime_execution_foundation(
        root,
        registry,
        enable_foundation=True,
        initial_variable_store={"root_count": 3},
    )
    assert enabled.ok is True
    assert enabled.scenarios[0].runtime is not None
    assert enabled.scenarios[0].runtime.mode == "subblueprint_runtime_execution_foundation"


def test_runtime_foundation_contract_keeps_dangerous_surfaces_disabled(tmp_path: Path) -> None:
    result = run_subblueprint_runtime_execution_foundation_matrix(
        tmp_path / "demo",
        default_registry(),
    )
    payload = result.to_dict()
    assert payload["default_on"] is False
    assert payload["production_default_on"] is False
    assert payload["safe_node_only"] is True
    assert payload["real_input_enabled"] is False
    assert payload["real_probe_enabled"] is False
    assert payload["persistent_stack_enabled"] is False
    assert payload["global_watcher_scheduler_enabled"] is False


def test_runtime_foundation_report_roundtrip(tmp_path: Path) -> None:
    result = run_subblueprint_runtime_execution_foundation_matrix(
        tmp_path / "demo",
        default_registry(),
    )
    json_path, text_path = write_subblueprint_runtime_execution_foundation(
        result,
        tmp_path / "report",
    )
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["runtime_foundation_ready"] is True
    assert len(payload["scenarios"]) == 7
    assert text_path.read_text(encoding="utf-8") == render_subblueprint_runtime_execution_foundation(result)
