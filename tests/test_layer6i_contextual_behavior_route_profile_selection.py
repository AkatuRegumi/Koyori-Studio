from __future__ import annotations

from copy import deepcopy

from automation_studio.architecture_guard import guard_node_specs
from automation_studio.behavior_profile import BEHAVIOR_PROFILE_RESOURCE_TYPE
from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    Position,
)
from automation_studio.decision_profile_stack import (
    DECISION_PROFILE_STACK_CONTRACT,
    DECISION_PROFILE_STACK_OP,
    DECISION_PROFILE_STACK_RESOURCE_TYPE,
    DecisionProfileStack,
    evaluate_contextual_decision_profile_stack,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.port_compatibility import port_allows_new_authoring_edge
from automation_studio.route_profile import ROUTE_PROFILE_RESOURCE_TYPE
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6i_contextual_behavior_route_profile_selection",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _behavior(profile_id: str, scene_id: str, *, priority: int, intent: str) -> dict:
    return {
        "schema_version": "behavior_profile_v0_1",
        "profile_id": profile_id,
        "display_name": profile_id,
        "scope": {"game_id": "fixture", "scene_id": scene_id},
        "default_candidate_ttl_ms": 900,
        "candidate_rules": [
            {
                "rule_id": "act",
                "conditions": [{"path": "facts.ready", "operator": "truthy"}],
                "candidate": {
                    "intent_kind": intent,
                    "semantic_kind": "contextual_behavior",
                    "priority": priority,
                    "utility": 0,
                    "payload": {"source": profile_id},
                },
            }
        ],
    }


def _route(profile_id: str, scene_id: str, x: float, y: float) -> dict:
    return {
        "schema_version": "route_profile_v0_1",
        "profile_id": profile_id,
        "display_name": profile_id,
        "scope": {"game_id": "fixture", "scene_id": scene_id},
        "coordinate_space": "window_client",
        "default_candidate_ttl_ms": 1000,
        "routes": [
            {
                "route_id": f"{scene_id}_route",
                "enabled": True,
                "priority": 10,
                "scope": {"scene_id": scene_id},
                "fallback_route_id": "",
                "recovery_waypoint_ids": [],
                "waypoints": [
                    {
                        "waypoint_id": f"{scene_id}_wp1",
                        "x": x,
                        "y": y,
                        "arrival_radius_px": 12,
                        "intent_kind": "semantic.move_to",
                        "semantic_kind": "navigation",
                        "priority": 30,
                    }
                ],
            }
        ],
    }


def _stack() -> dict:
    return {
        "schema_version": "decision_profile_stack_v0_1",
        "stack_id": "decision_profile_stack:layer6i",
        "display_name": "Layer6I contextual behavior/route stack",
        "scope": {"game_id": "fixture"},
        "selection_mode": "most_specific_per_kind",
        "profile_bindings": [
            {
                "binding_id": "behavior:global",
                "profile_kind": "behavior_profile",
                "profile_resource_id": "behavior:global",
                "scope": {"scene_id": "*"},
                "priority": 0,
                "enabled": True,
            },
            {
                "binding_id": "behavior:arena",
                "profile_kind": "behavior_profile",
                "profile_resource_id": "behavior:arena",
                "scope": {"scene_id": "arena"},
                "priority": 20,
                "enabled": True,
            },
            {
                "binding_id": "behavior:lobby",
                "profile_kind": "behavior_profile",
                "profile_resource_id": "behavior:lobby",
                "scope": {"scene_id": "lobby"},
                "priority": 20,
                "enabled": True,
            },
            {
                "binding_id": "route:arena",
                "profile_kind": "route_profile",
                "profile_resource_id": "route:arena",
                "scope": {"scene_id": "arena"},
                "priority": 20,
                "enabled": True,
            },
            {
                "binding_id": "route:lobby",
                "profile_kind": "route_profile",
                "profile_resource_id": "route:lobby",
                "scope": {"scene_id": "lobby"},
                "priority": 20,
                "enabled": True,
            },
        ],
    }


def _scene(scene_id: str = "arena", *, fresh: bool = True) -> dict:
    return {
        "frame_id": "61",
        "fresh": fresh,
        "observed_at_ms": 1000,
        "expires_at_ms": 5000 if fresh else 900,
        "coordinate_space": "window_client",
        "game_id": "fixture",
        "scene_id": scene_id,
        "facts": {"ready": True},
        "route_progress": {},
        "perception": {
            "frame_manifest": {
                "frame_id": 61,
                "materialization_id": "run:capture",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
            }
        },
    }


def _resources() -> list[BlueprintV2Resource]:
    return [
        BlueprintV2Resource("behavior:global", BEHAVIOR_PROFILE_RESOURCE_TYPE, "global", _behavior("behavior:global", "*", priority=5, intent="semantic.observe"), ""),
        BlueprintV2Resource("behavior:arena", BEHAVIOR_PROFILE_RESOURCE_TYPE, "arena behavior", _behavior("behavior:arena", "arena", priority=100, intent="semantic.evade"), ""),
        BlueprintV2Resource("behavior:lobby", BEHAVIOR_PROFILE_RESOURCE_TYPE, "lobby behavior", _behavior("behavior:lobby", "lobby", priority=40, intent="semantic.interact"), ""),
        BlueprintV2Resource("route:arena", ROUTE_PROFILE_RESOURCE_TYPE, "arena route", _route("route:arena", "arena", 300, 220), ""),
        BlueprintV2Resource("route:lobby", ROUTE_PROFILE_RESOURCE_TYPE, "lobby route", _route("route:lobby", "lobby", 40, 60), ""),
        BlueprintV2Resource("decision_profile_stack:layer6i", DECISION_PROFILE_STACK_RESOURCE_TYPE, "stack", _stack(), ""),
    ]


def _project(scene_id: str = "arena") -> BlueprintV2Project:
    nodes = [
        BlueprintV2Node("start", "core.start", "Start", Position(0, 0)),
        BlueprintV2Node("scene", "data.literal", "Scene", Position(200, 0), {"value": _scene(scene_id)}),
        BlueprintV2Node(
            "bindings",
            "data.literal",
            "Bindings",
            Position(400, 0),
            {
                "value": [
                    {
                        "binding_id": "binding:evade",
                        "intent_kind": "semantic.evade",
                        "executor_ref": "controller.evade",
                        "executor_kind": "stateful_controller",
                        "task_type": "controller",
                        "enabled": True,
                        "dry_run_only": True,
                        "priority": 10,
                    },
                    {
                        "binding_id": "binding:move",
                        "intent_kind": "semantic.move_to",
                        "executor_ref": "controller.move_to",
                        "executor_kind": "stateful_controller",
                        "task_type": "controller",
                        "enabled": True,
                        "dry_run_only": True,
                        "priority": 10,
                    },
                ]
            },
        ),
        BlueprintV2Node("stack_resource", "resource.decision_profile_stack", "Stack", Position(400, 220), {"resource_id": "decision_profile_stack:layer6i"}),
        BlueprintV2Node("stack", "orchestrator.contextual_decision_profile_stack", "Context", Position(650, 0), {"now_ms": 1100}),
        BlueprintV2Node("arbiter", "orchestrator.intent_arbiter", "Arbiter", Position(900, 0), {"now_ms": 1100}),
        BlueprintV2Node("goal", "orchestrator.active_goal_lifecycle", "Goal", Position(1150, 0), {"now_ms": 1100}),
        BlueprintV2Node("dispatch", "orchestrator.active_goal_dispatch", "Dispatch", Position(1400, 0), {"execute": False, "allow_real_input": False, "now_ms": 1100}),
        BlueprintV2Node("done", "core.log", "Done", Position(1650, 0), {"message": "layer6i bound"}),
    ]
    edges = [
        BlueprintV2Edge("e0", "exec", "start", "success", "scene", "exec_in"),
        BlueprintV2Edge("e1", "exec", "scene", "success", "bindings", "exec_in"),
        BlueprintV2Edge("e2", "exec", "bindings", "success", "stack", "exec_in"),
        BlueprintV2Edge("e3", "exec", "stack", "success", "arbiter", "exec_in"),
        BlueprintV2Edge("e4", "exec", "arbiter", "selected", "goal", "exec_in"),
        BlueprintV2Edge("e5", "exec", "goal", "activated", "dispatch", "exec_in"),
        BlueprintV2Edge("e6", "exec", "dispatch", "bound", "done", "exec_in"),
        BlueprintV2Edge("d_scene_stack", "data", "scene", "value", "stack", "scene_state"),
        BlueprintV2Edge("r_stack", "resource", "stack_resource", "decision_profile_stack", "stack", "decision_profile_stack"),
        BlueprintV2Edge("d_candidates", "data", "stack", "candidates", "arbiter", "candidates"),
        BlueprintV2Edge("d_fresh", "data", "stack", "scene_fresh", "arbiter", "scene_fresh"),
        BlueprintV2Edge("d_scene_arbiter", "data", "scene", "value", "arbiter", "scene_state"),
        BlueprintV2Edge("d_intent", "data", "arbiter", "active_intent", "goal", "active_intent"),
        BlueprintV2Edge("d_goal", "data", "goal", "goal_record", "dispatch", "active_goal"),
        BlueprintV2Edge("d_bindings", "data", "bindings", "value", "dispatch", "executor_bindings"),
    ]
    return BlueprintV2Project(
        name="Layer6I Contextual Behavior Route Profile Selection",
        entry_node="start",
        nodes=nodes,
        edges=edges,
        resources=_resources(),
        settings={"real_input": False},
    )


def test_decision_profile_stack_schema_is_data_only_and_rejects_authority():
    parsed = DecisionProfileStack.from_dict(_stack())
    assert parsed.stack_id == "decision_profile_stack:layer6i"
    assert len(parsed.profile_bindings) == 5

    bad = deepcopy(_stack())
    bad["profile_bindings"][0]["controller_id"] = "hidden"
    try:
        DecisionProfileStack.from_dict(bad)
    except ValueError as exc:
        assert "unsupported fields" in str(exc) or "forbidden authority" in str(exc)
    else:
        raise AssertionError("DecisionProfileStack must reject execution authority")


def test_contextual_selection_prefers_specific_behavior_and_matching_route():
    plan = compile_blueprint_v2_to_runtime_plan(_project("arena"), default_registry())
    stack_node = plan.node_map()["stack"]
    payload = stack_node.params["decision_profile_stack_payload"]
    result = evaluate_contextual_decision_profile_stack(_scene("arena"), payload, now_ms=1100)
    assert result["ok"] is True
    selected = {(item["profile_kind"], item["profile_id"]) for item in result["selected_bindings"]}
    assert ("behavior_profile", "behavior:arena") in selected
    assert ("route_profile", "route:arena") in selected
    assert ("behavior_profile", "behavior:global") not in selected
    assert {item["intent_kind"] for item in result["candidates"]} == {"semantic.evade", "semantic.move_to"}

    lobby = compile_blueprint_v2_to_runtime_plan(_project("lobby"), default_registry()).node_map()["stack"].params["decision_profile_stack_payload"]
    lobby_result = evaluate_contextual_decision_profile_stack(_scene("lobby"), lobby, now_ms=1100)
    selected_lobby = {(item["profile_kind"], item["profile_id"]) for item in lobby_result["selected_bindings"]}
    assert ("behavior_profile", "behavior:lobby") in selected_lobby
    assert ("route_profile", "route:lobby") in selected_lobby


def test_standard_compiler_materializes_referenced_profiles_without_execution_authority():
    plan = compile_blueprint_v2_to_runtime_plan(_project(), default_registry())
    node = plan.node_map()["stack"]
    assert node.op == DECISION_PROFILE_STACK_OP
    assert node.params["decision_profile_stack_id"] == "decision_profile_stack:layer6i"
    assert node.params["decision_profile_stack_contract"] == DECISION_PROFILE_STACK_CONTRACT
    compiled = node.params["decision_profile_stack_payload"]["compiled_profile_bindings"]
    assert len(compiled) == 5
    text = repr(compiled)
    assert "controller.evade" not in text
    assert "executor_ref" not in text
    assert "input_backend" not in text
    assert "model_resource_id" not in text


def test_unique_runner_unifies_behavior_and_route_candidates_then_one_arbiter_selects():
    plan = compile_blueprint_v2_to_runtime_plan(_project("arena"), default_registry())
    run = run_minimal_runtime_plan(plan, self_check=True)
    assert run.ok is True
    assert run.visited == ["start", "scene", "bindings", "stack", "arbiter", "goal", "dispatch", "done"]

    evaluation = run.data_outputs["stack"]["evaluation_result"]
    assert evaluation["decision_profile_stack_id"] == "decision_profile_stack:layer6i"
    assert evaluation["candidate_count"] == 2
    assert len(evaluation["selected_bindings"]) == 2
    assert all(item["payload"]["decision_profile_binding_id"] for item in evaluation["candidates"])

    arbitration = run.data_outputs["arbiter"]["arbitration_result"]
    assert arbitration["active_intent"]["intent_kind"] == "semantic.evade"
    assert arbitration["active_intent"]["payload"]["decision_profile_id"] == "behavior:arena"

    dispatch = run.data_outputs["dispatch"]["dispatch_result"]
    assert dispatch["outcome"] == "bound"
    assert dispatch["dispatch_envelope"]["executor_ref"] == "controller.evade"
    assert dispatch["real_input"] is False
    assert dispatch["controller_started"] is False


def test_stale_scene_fails_closed_and_does_not_select_specialized_profiles():
    plan = compile_blueprint_v2_to_runtime_plan(_project("arena"), default_registry())
    payload = plan.node_map()["stack"].params["decision_profile_stack_payload"]
    result = evaluate_contextual_decision_profile_stack(_scene("arena", fresh=False), payload, now_ms=1100)
    assert result["ok"] is True
    assert result["scene_fresh"] is False
    assert result["selected_bindings"] == []
    assert result["candidates"] == []
    assert result["real_input"] is False


def test_layer6i_nodespec_authoring_closure_has_real_consumers_or_terminal_results():
    registry = default_registry()
    spec = registry.get("orchestrator.contextual_decision_profile_stack")
    outputs = {port.name: port for port in spec.outputs}
    assert port_allows_new_authoring_edge(outputs["candidates"]) is True
    assert port_allows_new_authoring_edge(outputs["scene_fresh"]) is True
    assert outputs["evaluation_result"].authoring_role == "receipt_or_result_terminal"
    assert port_allows_new_authoring_edge(outputs["evaluation_result"]) is False
    report = guard_node_specs(registry)
    assert not [item for item in report.errors if item.code == "NODESPEC_OUTPUT_UNCONSUMABLE"]
