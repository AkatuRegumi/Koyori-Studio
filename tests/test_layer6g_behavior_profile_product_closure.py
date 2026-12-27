from __future__ import annotations

from automation_studio.behavior_profile import (
    BEHAVIOR_PROFILE_CONTRACT,
    BEHAVIOR_PROFILE_RESOURCE_TYPE,
    BehaviorProfile,
)
from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    Position,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6g_behavior_profile_product_closure",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _profile_payload() -> dict:
    return {
        "schema_version": "behavior_profile_v0_1",
        "profile_id": "behavior_profile:layer6g",
        "display_name": "Layer6G generic policy",
        "scope": {"scene_id": "arena"},
        "default_candidate_ttl_ms": 900,
        "candidate_rules": [
            {
                "rule_id": "danger_first",
                "conditions": [{"path": "facts.danger", "operator": "truthy"}],
                "candidate": {
                    "intent_kind": "semantic.evade",
                    "semantic_kind": "risk_response",
                    "priority": 100,
                    "utility": 0,
                    "payload": {"reason": "danger_present"},
                },
            },
            {
                "rule_id": "collect_when_available",
                "conditions": [{"path": "facts.loot", "operator": "truthy"}],
                "candidate": {
                    "intent_kind": "semantic.collect",
                    "semantic_kind": "resource_interaction",
                    "priority": 50,
                    "utility": 0,
                },
            },
            {
                "rule_id": "continue_route",
                "conditions": [{"path": "facts.route", "operator": "truthy"}],
                "candidate": {
                    "intent_kind": "semantic.advance",
                    "semantic_kind": "navigation",
                    "priority": 20,
                    "utility": 0,
                },
            },
        ],
    }


def _scene_state() -> dict:
    return {
        "frame_id": "41",
        "fresh": True,
        "observed_at_ms": 1000,
        "expires_at_ms": 5000,
        "coordinate_space": "window_client",
        "facts": {"danger": True, "loot": True, "route": True},
        "perception": {
            "frame_manifest": {
                "frame_id": 41,
                "materialization_id": "run:capture",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
            }
        },
    }


def _project() -> BlueprintV2Project:
    resources = [
        BlueprintV2Resource(
            id="behavior_profile:layer6g",
            resource_type=BEHAVIOR_PROFILE_RESOURCE_TYPE,
            name="Layer6G BehaviorProfile",
            value=_profile_payload(),
            note="",
        )
    ]
    nodes = [
        BlueprintV2Node("start", "core.start", "Start", Position(0, 0)),
        BlueprintV2Node("scene", "data.literal", "Scene", Position(220, 0), {"value": _scene_state()}),
        BlueprintV2Node(
            "bindings",
            "data.literal",
            "Bindings",
            Position(440, 0),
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
                    }
                ]
            },
        ),
        BlueprintV2Node(
            "behavior_resource",
            "resource.behavior_profile",
            "BehaviorProfile",
            Position(440, 220),
            {"resource_id": "behavior_profile:layer6g"},
        ),
        BlueprintV2Node("behavior", "orchestrator.behavior_profile", "Behavior", Position(680, 0), {"now_ms": 1100}),
        BlueprintV2Node("arbiter", "orchestrator.intent_arbiter", "Arbiter", Position(920, 0), {"now_ms": 1100}),
        BlueprintV2Node("goal", "orchestrator.active_goal_lifecycle", "Goal", Position(1160, 0), {"now_ms": 1100}),
        BlueprintV2Node(
            "dispatch",
            "orchestrator.active_goal_dispatch",
            "Dispatch",
            Position(1400, 0),
            {"execute": False, "allow_real_input": False, "now_ms": 1100},
        ),
        BlueprintV2Node("done", "core.log", "Done", Position(1640, 0), {"message": "layer6g bound"}),
    ]
    edges = [
        BlueprintV2Edge("e0", "exec", "start", "success", "scene", "exec_in"),
        BlueprintV2Edge("e1", "exec", "scene", "success", "bindings", "exec_in"),
        BlueprintV2Edge("e2", "exec", "bindings", "success", "behavior", "exec_in"),
        BlueprintV2Edge("e3", "exec", "behavior", "success", "arbiter", "exec_in"),
        BlueprintV2Edge("e4", "exec", "arbiter", "selected", "goal", "exec_in"),
        BlueprintV2Edge("e5", "exec", "goal", "activated", "dispatch", "exec_in"),
        BlueprintV2Edge("e6", "exec", "dispatch", "bound", "done", "exec_in"),
        BlueprintV2Edge("d_scene_behavior", "data", "scene", "value", "behavior", "scene_state"),
        BlueprintV2Edge("r_behavior", "resource", "behavior_resource", "behavior_profile", "behavior", "behavior_profile"),
        BlueprintV2Edge("d_candidates", "data", "behavior", "candidates", "arbiter", "candidates"),
        BlueprintV2Edge("d_fresh", "data", "behavior", "scene_fresh", "arbiter", "scene_fresh"),
        BlueprintV2Edge("d_scene_arbiter", "data", "scene", "value", "arbiter", "scene_state"),
        BlueprintV2Edge("d_intent", "data", "arbiter", "active_intent", "goal", "active_intent"),
        BlueprintV2Edge("d_goal", "data", "goal", "goal_record", "dispatch", "active_goal"),
        BlueprintV2Edge("d_bindings", "data", "bindings", "value", "dispatch", "executor_bindings"),
    ]
    return BlueprintV2Project(
        name="Layer6G BehaviorProfile Product Closure",
        entry_node="start",
        nodes=nodes,
        edges=edges,
        resources=resources,
        settings={"real_input": False},
    )


def test_behavior_profile_schema_is_declarative_and_rejects_execution_authority():
    profile = BehaviorProfile.from_dict(_profile_payload())
    assert profile.profile_id == "behavior_profile:layer6g"
    assert len(profile.candidate_rules) == 3
    assert profile.default_candidate_ttl_ms == 900

    bad = _profile_payload()
    bad["candidate_rules"][0]["candidate"]["executor_ref"] = "controller.hidden"
    try:
        BehaviorProfile.from_dict(bad)
    except ValueError as exc:
        assert "forbidden authority field" in str(exc)
    else:
        raise AssertionError("BehaviorProfile must reject executor authority")


def test_nodespec_exposes_saved_behavior_profile_without_second_runtime():
    registry = default_registry()
    behavior = registry.get("orchestrator.behavior_profile")
    resource = registry.get("resource.behavior_profile")
    assert behavior.runtime is not None
    assert behavior.runtime.op == "declarative_candidate_evaluator"
    assert "no_input" in behavior.capabilities
    assert resource.runtime is None
    assert "not_runtime_node" in resource.capabilities


def test_standard_compiler_lowers_behavior_profile_to_existing_candidate_evaluator():
    project = _project()
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    node = plan.node_map()["behavior"]
    assert node.op == "declarative_candidate_evaluator"
    assert node.params["behavior_profile_id"] == "behavior_profile:layer6g"
    assert node.params["behavior_profile_contract"] == BEHAVIOR_PROFILE_CONTRACT
    assert node.params["default_candidate_ttl_ms"] == 900
    assert [item["rule_id"] for item in node.params["rules"]] == [
        "danger_first",
        "collect_when_available",
        "continue_route",
    ]
    text = repr(node.params)
    assert "controller.evade" not in text
    assert "executor_ref" not in text


def test_unique_runner_behavior_profile_to_arbiter_goal_and_dry_dispatch_binding():
    plan = compile_blueprint_v2_to_runtime_plan(_project(), default_registry())
    run = run_minimal_runtime_plan(plan, self_check=True)
    assert run.ok is True
    assert run.visited == ["start", "scene", "bindings", "behavior", "arbiter", "goal", "dispatch", "done"]

    evaluation = run.data_outputs["behavior"]["evaluation_result"]
    assert evaluation["behavior_profile_id"] == "behavior_profile:layer6g"
    assert len(evaluation["candidates"]) == 3
    assert evaluation["real_input"] is False

    arbitration = run.data_outputs["arbiter"]["arbitration_result"]
    assert arbitration["selected_candidate_id"].startswith("candidate:danger_first")
    assert arbitration["active_intent"]["intent_kind"] == "semantic.evade"

    goal = run.data_outputs["goal"]["goal_record"]
    assert goal["intent_kind"] == "semantic.evade"
    assert goal["state"] == "ACTIVE"

    dispatch = run.data_outputs["dispatch"]["dispatch_result"]
    assert dispatch["outcome"] == "bound"
    assert dispatch["dispatch_envelope"]["executor_ref"] == "controller.evade"
    assert dispatch["real_input"] is False
    assert dispatch["controller_started"] is False


def test_behavior_profile_compiled_rules_remain_revalidation_capable():
    plan = compile_blueprint_v2_to_runtime_plan(_project(), default_registry())
    run = run_minimal_runtime_plan(plan, self_check=True)
    context = run.data_outputs["behavior"]["revalidation_context"]
    assert context["behavior_profile_id"] == "behavior_profile:layer6g"
    assert context["behavior_profile_contract"] == BEHAVIOR_PROFILE_CONTRACT
    assert context["business_intent_names_hardcoded"] is False
    assert [item["rule_id"] for item in context["rules"]] == [
        "danger_first",
        "collect_when_available",
        "continue_route",
    ]
