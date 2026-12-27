from pathlib import Path
import pytest
from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, save_blueprint_v2
from automation_studio.blueprint_v2.models import Position
from automation_studio.nodes import default_registry
from automation_studio.blueprint_execution_budget import analyze_control_flow, analyze_saved_execution_budget, HARD_LIMIT
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, resolve_saved_blueprint_execution_bounds
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan


def loop_graph(cycles=5, outside=3):
    nodes = [BlueprintV2Node("start", "core.start", "Start", Position()),
             BlueprintV2Node("gate", "orchestrator.bounded_cycle_gate", "Loop", Position(), {"max_cycles": cycles}),
             BlueprintV2Node("body", "core.log", "Body", Position(), {"message": "body"})]
    edges = [BlueprintV2Edge("begin", "exec", "start", "success", "gate", "exec_in"),
             BlueprintV2Edge("body", "exec", "gate", "continue", "body", "exec_in"),
             BlueprintV2Edge("back", "exec", "body", "success", "gate", "exec_in")]
    previous, port = "gate", "completed"
    for i in range(outside):
        key = f"outside_{i}"
        nodes.append(BlueprintV2Node(key, "core.log", key, Position(), {"message": key}))
        edges.append(BlueprintV2Edge(f"exit_{i}", "exec", previous, port, key, "exec_in"))
        previous, port = key, "success"
    return BlueprintV2Project(name="Finite Loop", entry_node="start", nodes=nodes, edges=edges)


def test_outside_nodes_are_not_repeated_and_bound_covers_real_runner():
    registry = default_registry()
    small = loop_graph(7, 4)
    report = analyze_control_flow(small)
    result = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(small, registry), max_steps=report.required)
    assert result.ok, result.error
    assert len(result.visited) <= report.required
    large = analyze_control_flow(loop_graph(6000, 500))
    assert 12000 <= large.required < 14000
    assert large.source == "CONSERVATIVE_SCC_CONTROL_FLOW"
    assert "gate" in large.describe() and "循环分量" in large.describe()


def test_two_sequential_loops_and_nested_scc_are_conservative():
    registry = default_registry()
    p = loop_graph(4, 1)
    for n in (BlueprintV2Node("gate2", "orchestrator.bounded_cycle_gate", "Second", Position(), {"max_cycles": 3}),
              BlueprintV2Node("body2", "core.log", "Second body", Position(), {"message": "second"})):
        p.nodes.append(n)
    p.edges += [BlueprintV2Edge("next", "exec", "outside_0", "success", "gate2", "exec_in"),
                BlueprintV2Edge("next_body", "exec", "gate2", "continue", "body2", "exec_in"),
                BlueprintV2Edge("next_back", "exec", "body2", "success", "gate2", "exec_in")]
    for nested in (False, True):
        if nested:
            p.edges = [e for e in p.edges if e.id not in {"back", "begin", "exit_0", "next"}]
            p.edges += [BlueprintV2Edge("begin", "exec", "start", "success", "gate", "exec_in"),
                        BlueprintV2Edge("nested", "exec", "body", "success", "gate2", "exec_in"),
                        BlueprintV2Edge("return", "exec", "gate2", "completed", "gate", "exec_in"),
                        BlueprintV2Edge("exit", "exec", "gate", "completed", "outside_0", "exec_in")]
        report = analyze_control_flow(p)
        result = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(p, registry), max_steps=report.required)
        assert result.ok, result.error
        assert len(result.visited) <= report.required


def test_unbounded_cycle_remains_unknown_with_single_runner_hard_cap():
    p = loop_graph()
    p.nodes = [n for n in p.nodes if n.id != "gate"]
    p.edges = [BlueprintV2Edge("start_body", "exec", "start", "success", "body", "exec_in"),
               BlueprintV2Edge("cycle", "exec", "body", "success", "body", "exec_in")]
    report = analyze_control_flow(p)
    assert report.required == HARD_LIMIT and "UNKNOWN" in report.source
    result = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(p, default_registry()), max_steps=5)
    assert not result.ok


def test_explicit_settings_and_request_are_not_overwritten(tmp_path):
    p = loop_graph(100000)
    p.settings["max_steps"] = 777
    path = tmp_path / "p.json"; save_blueprint_v2(p, path)
    assert resolve_saved_blueprint_execution_bounds(CanonicalApplicationRunRequest(path)).max_steps == 777
    assert resolve_saved_blueprint_execution_bounds(CanonicalApplicationRunRequest(path, max_steps=42)).max_steps == 42
    p.settings = {}; save_blueprint_v2(p, path)
    with pytest.raises(ValueError, match="gate") as exc:
        resolve_saved_blueprint_execution_bounds(CanonicalApplicationRunRequest(path))
    assert "100000" in str(exc.value) and "运行配置与预算" in str(exc.value)


def test_child_instance_loop_is_part_of_parent_cycle_and_recursion_rejected(tmp_path):
    from tests.test_subblueprint_product_authoring import completed_child
    from automation_studio.canonical_parent_instance_authoring import plan_canonical_parent_instance_creation, apply_canonical_parent_instance_creation
    registry = default_registry()
    path, child_path = tmp_path/"parent.json", tmp_path/"child.json"
    child = completed_child(registry); save_blueprint_v2(child, child_path)
    p = loop_graph(25, 2); save_blueprint_v2(p, path)
    plan = plan_canonical_parent_instance_creation(p, parent_path=path, child_path=child_path, registry=registry)
    apply_canonical_parent_instance_creation(p, plan)
    p.edges = [e for e in p.edges if e.id not in {"body", "back"}]
    p.edges += [BlueprintV2Edge("child_in", "exec", "gate", "continue", plan.instance.instance_id, "begin"),
                BlueprintV2Edge("child_out", "exec", plan.instance.instance_id, "completed", "gate", "exec_in")]
    report = analyze_saved_execution_budget(p, path)
    result = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(p, registry, source_path=path), max_steps=report.required)
    assert result.ok and len(result.visited) <= report.required


def test_registry_default_cycle_count_is_used_not_an_invented_one_cycle():
    p = loop_graph(1, 200)
    next(n for n in p.nodes if n.id == "gate").params.clear()
    # Long real body makes an incorrect one-cycle assumption observable despite
    # the historical default of 100 and diagnostic overhead allowance.
    p.edges = [e for e in p.edges if e.id != "back"]
    previous = "body"
    for i in range(20):
        key = f"inside_{i}"
        p.nodes.append(BlueprintV2Node(key, "core.log", key, Position(), {"message": key}))
        p.edges.append(BlueprintV2Edge(f"inside_edge_{i}", "exec", previous, "success", key, "exec_in"))
        previous = key
    p.edges.append(BlueprintV2Edge("back", "exec", previous, "success", "gate", "exec_in"))
    report = analyze_control_flow(p)
    result = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(p, default_registry()), max_steps=report.required)
    assert result.ok and len(result.visited) <= report.required


def test_large_acyclic_graph_is_iterative_and_not_charged_as_a_loop():
    p = loop_graph(2, 4000)
    report = analyze_control_flow(p)
    assert 4000 < report.required < 4100
    assert any(r["name"] == "循环外可达节点" and r["steps"] >= 4000 for r in report.contributions)


def test_conditional_paths_inside_loop_are_conservative():
    p = loop_graph(6, 1)
    p.nodes.append(BlueprintV2Node("branch", "logic.branch", "Branch", Position()))
    p.nodes.append(BlueprintV2Node("alternative", "core.log", "Alternative", Position(), {"message": "alternative"}))
    p.edges = [e for e in p.edges if e.id != "body"]
    p.edges += [BlueprintV2Edge("branch_in", "exec", "gate", "continue", "branch", "exec_in"),
                BlueprintV2Edge("yes", "exec", "branch", "true", "body", "exec_in"),
                BlueprintV2Edge("no", "exec", "branch", "false", "alternative", "exec_in"),
                BlueprintV2Edge("alternative_back", "exec", "alternative", "success", "gate", "exec_in")]
    report = analyze_control_flow(p)
    result = run_minimal_runtime_plan(compile_blueprint_v2_to_runtime_plan(p, default_registry()), max_steps=report.required)
    assert result.ok and len(result.visited) <= report.required
