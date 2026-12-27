from __future__ import annotations

from automation_studio.architecture_guard import guard_node_specs

from copy import deepcopy

from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    Position,
)
from automation_studio.nodes.port_compatibility import port_allows_new_authoring_edge
from automation_studio.nodes import default_registry
from automation_studio.route_profile import (
    ROUTE_PROFILE_CONTRACT,
    ROUTE_PROFILE_EVALUATOR_OP,
    ROUTE_PROFILE_RESOURCE_TYPE,
    RouteProfile,
    evaluate_route_profile,
)
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6h_route_profile_product_closure",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _profile_payload() -> dict:
    return {
        "schema_version": "route_profile_v0_1",
        "profile_id": "route_profile:layer6h",
        "display_name": "Layer6H fixed-map route policy",
        "scope": {"game_id": "fixture"},
        "coordinate_space": "window_client",
        "default_candidate_ttl_ms": 1200,
        "routes": [
            {
                "route_id": "arena_main",
                "display_name": "Arena main path",
                "enabled": True,
                "priority": 100,
                "scope": {"scene_id": "arena"},
                "fallback_route_id": "arena_fallback",
                "recovery_waypoint_ids": ["arena_recover"],
                "waypoints": [
                    {
                        "waypoint_id": "arena_wp1",
                        "x": 100,
                        "y": 200,
                        "arrival_radius_px": 14,
                        "intent_kind": "semantic.move_to",
                        "semantic_kind": "navigation",
                        "priority": 30,
                    },
                    {
                        "waypoint_id": "arena_wp2",
                        "x": 240,
                        "y": 200,
                        "arrival_radius_px": 14,
                        "intent_kind": "semantic.move_to",
                        "semantic_kind": "navigation",
                        "priority": 30,
                    },
                    {
                        "waypoint_id": "arena_recover",
                        "x": 60,
                        "y": 160,
                        "arrival_radius_px": 18,
                        "intent_kind": "semantic.recover_route",
                        "semantic_kind": "navigation_recovery",
                        "priority": 80,
                    },
                ],
            },
            {
                "route_id": "arena_fallback",
                "enabled": True,
                "priority": 20,
                "scope": {"scene_id": "arena"},
                "fallback_route_id": "",
                "recovery_waypoint_ids": [],
                "waypoints": [
                    {
                        "waypoint_id": "arena_alt1",
                        "x": 90,
                        "y": 260,
                        "arrival_radius_px": 16,
                        "intent_kind": "semantic.move_to",
                        "semantic_kind": "navigation",
                        "priority": 25,
                    }
                ],
            },
            {
                "route_id": "lobby_main",
                "enabled": True,
                "priority": 90,
                "scope": {"scene_id": "lobby"},
                "fallback_route_id": "",
                "recovery_waypoint_ids": [],
                "waypoints": [
                    {
                        "waypoint_id": "lobby_wp1",
                        "x": 30,
                        "y": 40,
                        "arrival_radius_px": 10,
                        "intent_kind": "semantic.move_to",
                        "semantic_kind": "navigation",
                        "priority": 15,
                    }
                ],
            },
        ],
    }


def _scene(scene_id: str = "arena", *, progress: dict | None = None) -> dict:
    return {
        "frame_id": "41",
        "fresh": True,
        "observed_at_ms": 1000,
        "expires_at_ms": 5000,
        "coordinate_space": "window_client",
        "game_id": "fixture",
        "scene_id": scene_id,
        "route_progress": deepcopy(progress or {}),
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


def _project(progress: dict | None = None) -> BlueprintV2Project:
    resources = [
        BlueprintV2Resource(
            id="route_profile:layer6h",
            resource_type=ROUTE_PROFILE_RESOURCE_TYPE,
            name="Layer6H RouteProfile",
            value=_profile_payload(),
            note="",
        )
    ]
    nodes = [
        BlueprintV2Node("start", "core.start", "Start", Position(0, 0)),
        BlueprintV2Node("scene", "data.literal", "Scene", Position(220, 0), {"value": _scene(progress=progress)}),
        BlueprintV2Node(
            "bindings",
            "data.literal",
            "Bindings",
            Position(440, 0),
            {
                "value": [
                    {
                        "binding_id": "binding:move",
                        "intent_kind": "semantic.move_to",
                        "executor_ref": "controller.move_to",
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
            "route_resource",
            "resource.route_profile",
            "RouteProfile",
            Position(440, 220),
            {"resource_id": "route_profile:layer6h"},
        ),
        BlueprintV2Node("route", "orchestrator.route_profile", "Route", Position(680, 0), {"now_ms": 1100}),
        BlueprintV2Node("arbiter", "orchestrator.intent_arbiter", "Arbiter", Position(920, 0), {"now_ms": 1100}),
        BlueprintV2Node("goal", "orchestrator.active_goal_lifecycle", "Goal", Position(1160, 0), {"now_ms": 1100}),
        BlueprintV2Node(
            "dispatch",
            "orchestrator.active_goal_dispatch",
            "Dispatch",
            Position(1400, 0),
            {"execute": False, "allow_real_input": False, "now_ms": 1100},
        ),
        BlueprintV2Node("done", "core.log", "Done", Position(1640, 0), {"message": "layer6h bound"}),
    ]
    edges = [
        BlueprintV2Edge("e0", "exec", "start", "success", "scene", "exec_in"),
        BlueprintV2Edge("e1", "exec", "scene", "success", "bindings", "exec_in"),
        BlueprintV2Edge("e2", "exec", "bindings", "success", "route", "exec_in"),
        BlueprintV2Edge("e3", "exec", "route", "success", "arbiter", "exec_in"),
        BlueprintV2Edge("e4", "exec", "arbiter", "selected", "goal", "exec_in"),
        BlueprintV2Edge("e5", "exec", "goal", "activated", "dispatch", "exec_in"),
        BlueprintV2Edge("e6", "exec", "dispatch", "bound", "done", "exec_in"),
        BlueprintV2Edge("d_scene_route", "data", "scene", "value", "route", "scene_state"),
        BlueprintV2Edge("r_route", "resource", "route_resource", "route_profile", "route", "route_profile"),
        BlueprintV2Edge("d_candidates", "data", "route", "candidates", "arbiter", "candidates"),
        BlueprintV2Edge("d_fresh", "data", "route", "scene_fresh", "arbiter", "scene_fresh"),
        BlueprintV2Edge("d_scene_arbiter", "data", "scene", "value", "arbiter", "scene_state"),
        BlueprintV2Edge("d_intent", "data", "arbiter", "active_intent", "goal", "active_intent"),
        BlueprintV2Edge("d_goal", "data", "goal", "goal_record", "dispatch", "active_goal"),
        BlueprintV2Edge("d_bindings", "data", "bindings", "value", "dispatch", "executor_bindings"),
    ]
    return BlueprintV2Project(
        name="Layer6H RouteProfile Product Closure",
        entry_node="start",
        nodes=nodes,
        edges=edges,
        resources=resources,
        settings={"real_input": False},
    )


def test_route_profile_schema_is_data_only_and_rejects_execution_authority():
    profile = RouteProfile.from_dict(_profile_payload())
    assert profile.profile_id == "route_profile:layer6h"
    assert len(profile.routes) == 3
    assert profile.coordinate_space == "window_client"

    bad = _profile_payload()
    bad["routes"][0]["waypoints"][0]["payload"] = {"controller_id": "hidden"}
    try:
        RouteProfile.from_dict(bad)
    except ValueError as exc:
        assert "forbidden authority field" in str(exc)
    else:
        raise AssertionError("RouteProfile must reject controller/input authority")


def test_route_profile_selects_scene_specific_route_progress_fallback_and_recovery():
    profile = _profile_payload()

    arena = evaluate_route_profile(
        _scene("arena", progress={"completed_waypoint_ids": ["arena_wp1"]}),
        profile,
        now_ms=1100,
    )
    assert arena["ok"] is True
    assert arena["selected_route_id"] == "arena_main"
    assert arena["selected_waypoint_id"] == "arena_wp2"
    assert arena["candidates"][0]["target_ref"]["position"] == {"x": 240.0, "y": 200.0}
    assert arena["candidates"][0]["target_bound"] is False

    lobby = evaluate_route_profile(_scene("lobby"), profile, now_ms=1100)
    assert lobby["selected_route_id"] == "lobby_main"
    assert lobby["selected_waypoint_id"] == "lobby_wp1"

    fallback = evaluate_route_profile(
        _scene(
            "arena",
            progress={
                "route_id": "arena_main",
                "completed_waypoint_ids": ["arena_wp1"],
                "blocked_waypoint_ids": ["arena_wp2"],
            },
        ),
        profile,
        now_ms=1100,
    )
    assert fallback["selected_route_id"] == "arena_fallback"
    assert fallback["selected_waypoint_id"] == "arena_alt1"
    assert fallback["fallback_used"] is True

    recovery = evaluate_route_profile(
        _scene("arena", progress={"route_id": "arena_main", "recovery_requested": True}),
        profile,
        now_ms=1100,
    )
    assert recovery["selected_route_id"] == "arena_main"
    assert recovery["selected_waypoint_id"] == "arena_recover"
    assert recovery["candidates"][0]["intent_kind"] == "semantic.recover_route"
    assert recovery["recovery_requested"] is True


def test_nodespec_and_standard_compiler_materialize_saved_route_profile_without_second_runtime():
    registry = default_registry()
    route = registry.get("orchestrator.route_profile")
    resource = registry.get("resource.route_profile")
    assert route.runtime is not None
    assert route.runtime.op == ROUTE_PROFILE_EVALUATOR_OP
    assert "no_input" in route.capabilities
    assert resource.runtime is None
    assert "not_runtime_node" in resource.capabilities

    plan = compile_blueprint_v2_to_runtime_plan(_project(), registry)
    node = plan.node_map()["route"]
    assert node.op == ROUTE_PROFILE_EVALUATOR_OP
    assert node.params["route_profile_id"] == "route_profile:layer6h"
    assert node.params["route_profile_contract"] == ROUTE_PROFILE_CONTRACT
    assert node.params["route_profile_payload"]["routes"][0]["route_id"] == "arena_main"
    text = repr(node.params)
    assert "controller.move_to" not in text
    assert "executor_ref" not in text


def test_unique_runner_route_profile_to_arbiter_goal_and_dry_dispatch_binding():
    plan = compile_blueprint_v2_to_runtime_plan(
        _project(progress={"completed_waypoint_ids": ["arena_wp1"]}),
        default_registry(),
    )
    run = run_minimal_runtime_plan(plan, self_check=True)
    assert run.ok is True
    assert run.visited == ["start", "scene", "bindings", "route", "arbiter", "goal", "dispatch", "done"]

    evaluation = run.data_outputs["route"]["evaluation_result"]
    assert evaluation["route_profile_id"] == "route_profile:layer6h"
    assert evaluation["selected_route_id"] == "arena_main"
    assert evaluation["selected_waypoint_id"] == "arena_wp2"
    assert len(evaluation["candidates"]) == 1
    assert evaluation["real_input"] is False
    assert evaluation["diagnostics"]["route_progress_mutated"] is False
    assert evaluation["diagnostics"]["business_route_names_hardcoded"] is False

    arbitration = run.data_outputs["arbiter"]["arbitration_result"]
    assert arbitration["active_intent"]["intent_kind"] == "semantic.move_to"
    assert arbitration["active_intent"]["payload"]["waypoint_id"] == "arena_wp2"

    goal = run.data_outputs["goal"]["goal_record"]
    assert goal["intent_kind"] == "semantic.move_to"
    assert goal["state"] == "ACTIVE"

    dispatch = run.data_outputs["dispatch"]["dispatch_result"]
    assert dispatch["outcome"] == "bound"
    assert dispatch["dispatch_envelope"]["executor_ref"] == "controller.move_to"
    assert dispatch["real_input"] is False
    assert dispatch["controller_started"] is False


def test_route_profile_revalidation_context_preserves_saved_profile_and_zero_authority():
    plan = compile_blueprint_v2_to_runtime_plan(_project(), default_registry())
    run = run_minimal_runtime_plan(plan, self_check=True)
    context = run.data_outputs["route"]["revalidation_context"]
    assert context["route_profile_id"] == "route_profile:layer6h"
    assert context["route_profile_contract"] == ROUTE_PROFILE_CONTRACT
    assert context["evaluator_op"] == ROUTE_PROFILE_EVALUATOR_OP
    assert context["business_route_names_hardcoded"] is False
    assert context["real_input"] is False
    assert [item["route_id"] for item in context["route_profile_payload"]["routes"]] == [
        "arena_main",
        "arena_fallback",
        "lobby_main",
    ]


def test_route_profile_nodespec_authoring_outputs_close_without_fake_consumers():
    registry = default_registry()
    spec = registry.get("orchestrator.route_profile")
    outputs = {port.name: port for port in spec.outputs}

    evaluation = outputs["evaluation_result"]
    assert evaluation.port_type == "route_profile_candidate_evaluation_result"
    assert evaluation.authoring_role == "receipt_or_result_terminal"
    assert port_allows_new_authoring_edge(evaluation) is False

    revalidation = outputs["revalidation_context"]
    assert revalidation.port_type == "route_profile_revalidation_context"
    assert revalidation.authoring_role == "diagnostic_only"
    assert port_allows_new_authoring_edge(revalidation) is False

    report = guard_node_specs(registry)
    assert not [item for item in report.errors if item.code == "NODESPEC_OUTPUT_UNCONSUMABLE"]
