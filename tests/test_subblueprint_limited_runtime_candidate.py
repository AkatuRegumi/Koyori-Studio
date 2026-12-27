from __future__ import annotations

import json
from pathlib import Path

from automation_studio.nodes import default_registry
from automation_studio.subblueprint_limited_runtime_candidate import (
    SUBBLUEPRINT_LIMITED_RUNTIME_CONTRACT,
    SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS,
    SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS,
    create_subblueprint_limited_runtime_demo,
    render_subblueprint_limited_runtime_candidate,
    run_subblueprint_limited_runtime_candidate,
    run_subblueprint_limited_runtime_matrix,
    validate_subblueprint_limited_runtime_candidate,
    write_subblueprint_limited_runtime_candidate,
)


def test_limited_runtime_matrix_covers_safe_execution_and_fail_closed_guards(tmp_path: Path) -> None:
    result = run_subblueprint_limited_runtime_matrix(tmp_path / "demo", default_registry())
    assert result.contract == SUBBLUEPRINT_LIMITED_RUNTIME_CONTRACT
    assert result.ok is True
    assert result.limited_runtime_candidate_ready is True
    assert validate_subblueprint_limited_runtime_candidate(result, matrix=True) == []
    assert {item.name for item in result.scenarios} == {
        "baseline_safe_runtime",
        "default_off",
        "input_node_rejected",
        "probe_node_rejected",
        "self_check_mode_rejected",
        "real_executor_rejected",
        "allowlist_required",
    }
    assert all(item.passed for item in result.scenarios)
    baseline = next(item for item in result.scenarios if item.name == "baseline_safe_runtime")
    assert baseline.runtime is not None
    assert baseline.runtime.mode == "subblueprint_limited_runtime_candidate"
    assert baseline.runtime.visited == ["start", "call_middle", "root_success"]
    assert baseline.runtime.variable_store["final_done"] is True
    assert baseline.runtime.subblueprint_call_stack_empty is True


def test_limited_runtime_project_gate_is_default_off_and_explicit(tmp_path: Path) -> None:
    root = create_subblueprint_limited_runtime_demo(tmp_path / "demo")
    registry = default_registry()

    blocked = run_subblueprint_limited_runtime_candidate(
        root,
        registry,
        enable_candidate=False,
        initial_variable_store={"root_count": 3},
    )
    assert blocked.ok is False
    assert blocked.scenarios[0].runtime is not None
    assert blocked.scenarios[0].runtime.error == "SUBBLUEPRINT_LIMITED_RUNTIME_CANDIDATE_DISABLED"

    enabled = run_subblueprint_limited_runtime_candidate(
        root,
        registry,
        enable_candidate=True,
        initial_variable_store={"root_count": 3},
    )
    assert enabled.ok is True
    assert enabled.scenarios[0].runtime is not None
    assert enabled.scenarios[0].runtime.mode == "subblueprint_limited_runtime_candidate"


def test_limited_runtime_contract_keeps_dangerous_surfaces_disabled(tmp_path: Path) -> None:
    result = run_subblueprint_limited_runtime_matrix(tmp_path / "demo", default_registry())
    payload = result.to_dict()
    assert payload["default_on"] is False
    assert payload["production_enabled"] is False
    assert payload["real_input_enabled"] is False
    assert payload["real_probe_enabled"] is False
    assert payload["persistent_stack_enabled"] is False
    assert payload["global_watcher_scheduler_enabled"] is False
    assert set(payload["safe_specs"]) == set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_SPECS)
    assert set(payload["safe_ops"]) == set(SUBBLUEPRINT_LIMITED_RUNTIME_SAFE_OPS)
    assert not any(item.startswith("input.") for item in payload["safe_specs"])
    assert not any(item.startswith("vision.") for item in payload["safe_specs"])
    assert not any(item.startswith("watcher.") for item in payload["safe_specs"])
    assert not any(item.startswith("monitor.") for item in payload["safe_specs"])


def test_limited_runtime_report_roundtrip(tmp_path: Path) -> None:
    result = run_subblueprint_limited_runtime_matrix(tmp_path / "demo", default_registry())
    json_path, text_path = write_subblueprint_limited_runtime_candidate(result, tmp_path / "report")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["ok"] is True
    assert payload["limited_runtime_candidate_ready"] is True
    assert len(payload["scenarios"]) == 7
    assert text_path.read_text(encoding="utf-8") == render_subblueprint_limited_runtime_candidate(result)
